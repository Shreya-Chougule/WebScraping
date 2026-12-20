from pathlib import Path
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.assignment_service import AssignmentService
from src.business_ops.contracts import MockQualifiedOpportunityProvider, MockTeamProvider
from src.business_ops.models import (
    AssignmentMode,
    AssignmentStatus,
    AvailabilityStatus,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.providers import ContextualTeamProvider
from src.business_ops.repository import InMemoryAssignmentRepository
from src.business_ops.router import (
    get_assignment_service,
    get_trusted_business_context,
    router as assignment_router,
)


def _employee(user_id: str, skills, *, workload: int = 0, capacity: int = 5, availability="available"):
    return TeamMemberInfo(
        id=user_id,
        name=user_id.title(),
        role="employee",
        availability=AvailabilityStatus(availability),
        is_eligible=capacity > 0,
        current_workload=workload,
        max_workload=capacity,
        skills=skills,
    )


def _service(required_technologies=None, employees=None):
    opportunity = QualifiedOpportunityInfo(
        opportunity_association_id="association-1",
        title="Synthetic approved project",
        eligibility_status="eligible",
        qualifying_status="approved",
        required_technologies=required_technologies or [],
    )
    return AssignmentService(
        InMemoryAssignmentRepository(),
        MockTeamProvider(employees or []),
        MockQualifiedOpportunityProvider([opportunity]),
    )


def test_recommendation_ranks_verified_skill_coverage_then_workload():
    service = _service(
        ["Python", "React"],
        [
            _employee("partial", ["python"]),
            _employee("full-busy", ["Python", "React"], workload=3),
            _employee("full-light", ["python", "react"], workload=1),
            _employee("unconfigured", None),
            _employee("unrelated", ["Go"]),
            _employee("unavailable", ["Python", "React"], availability="unavailable"),
        ],
    )

    result = service.recommend_assignees("association-1")

    assert result.status == "recommended"
    assert [candidate.employee_id for candidate in result.candidates] == [
        "full-light", "full-busy", "partial", "unconfigured", "unrelated"
    ]
    assert result.candidates[0].skill_match_percent == 100
    assert result.candidates[2].missing_skills == ["React"]
    assert result.candidates[3].skill_fit == "unknown"
    assert result.candidates[3].skill_match_percent is None


def test_automatic_assignment_selects_complete_verified_match():
    service = _service(
        ["Python", "React"],
        [_employee("partial", ["Python"]), _employee("match", ["Python", "React"])],
    )

    result = service.auto_assign("association-1")

    assert result.status == AssignmentStatus.ACTIVE
    assert result.assigned_to == "match"
    assert result.assignment_mode == AssignmentMode.ROUND_ROBIN
    assert "verified employee skills cover all recorded" in result.reason


def test_known_requirements_without_complete_skill_evidence_are_queued_not_guessed():
    service = _service(
        ["Python", "React"],
        [_employee("partial", ["Python"]), _employee("unknown", None)],
    )

    recommendation = service.recommend_assignees("association-1")
    assigned = service.auto_assign("association-1")

    assert recommendation.status == "insufficient_skill_evidence"
    assert assigned.status == AssignmentStatus.QUEUED
    assert assigned.assigned_to is None
    assert "verified complete match" in assigned.reason


def test_all_known_partial_skill_profiles_return_no_verified_match():
    service = _service(
        ["Python", "React"],
        [_employee("partial-a", ["Python"]), _employee("partial-b", ["React"])],
    )
    result = service.recommend_assignees("association-1")
    assert result.status == "no_verified_match"
    assert all(candidate.skill_fit == "partial" for candidate in result.candidates)
    assert all(candidate.skill_match_percent == 50 for candidate in result.candidates)


def test_missing_project_requirements_return_unknown_skill_fit_not_a_suitability_score():
    service = _service(None, [_employee("employee", ["Python"])])

    result = service.recommend_assignees("association-1")

    assert result.status == "insufficient_skill_evidence"
    assert result.candidates[0].skill_fit == "unknown"
    assert result.candidates[0].skill_match_percent is None
    assert "requirements are missing" in result.explanation


def test_skill_list_validation_normalizes_duplicates_and_rejects_invalid_values():
    normalized = _employee("employee", [" Python ", "python", "React"])
    assert normalized.skills == ["Python", "React"]
    with pytest.raises(ValueError):
        _employee("bad", ["\n"])


def test_persistent_team_provider_preserves_only_verified_organization_skills():
    context = TrustedBusinessContext(
        user_id="admin-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )

    class Memberships:
        def list_active_members(self, organization_id):
            assert organization_id == "org-1"
            return [{"organization_id": "org-1", "user_id": "employee-1", "role": "employee",
                     "status": "active", "full_name": "Employee", "member_team_ids": []}]

        def list_active_team_memberships(self, organization_id, user_id):
            assert (organization_id, user_id) == ("org-1", "employee-1")
            return []

    class Eligibility:
        def get_eligibility(self, organization_id, user_id):
            return {"organization_id": organization_id, "user_id": user_id,
                    "availability": "available", "is_eligible": True,
                    "skills": ["Python", "React"]}

    class Workload:
        def get_workload(self, organization_id, user_id):
            return {"organization_id": organization_id, "user_id": user_id,
                    "current_workload": 1, "max_workload": 4}

    provider = ContextualTeamProvider(
        context=context, membership_directory=Memberships(),
        eligibility_directory=Eligibility(), workload_directory=Workload(),
    )
    assert provider.list_members()[0].skills == ["Python", "React"]


def test_assignment_recommendation_api_returns_scored_evidence_without_mutating_owner():
    service = _service(["Python"], [_employee("employee-1", ["Python"])])
    admin = TrustedBusinessContext(
        user_id="admin-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    service.context = admin
    app = FastAPI()
    app.include_router(assignment_router)
    app.dependency_overrides[get_trusted_business_context] = lambda: admin
    app.dependency_overrides[get_assignment_service] = lambda: service

    response = TestClient(app).get("/assignments/association-1/recommendations")

    assert response.status_code == 200
    assert response.json()["status"] == "recommended"
    assert response.json()["candidates"][0]["employee_id"] == "employee-1"
    assert response.json()["candidates"][0]["skill_match_percent"] == 100
    assert service.repository.get_current_assignment("association-1") is None
