import sys
from pathlib import Path
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from backend.auth import CurrentUser, create_access_token, require_authenticated
from src.business_ops.assignment_service import (
    AssigneeIneligibleError,
    AssigneeUnavailableError,
    AssignmentNotFoundError,
    AssignmentService,
    CollaboratorNotFoundError,
    DuplicateAssignmentError,
    EmployeeNotFoundError,
    InvalidAssignmentActionError,
    OpportunityNotFoundError,
    OpportunityNotQualifiedError,
    WorkloadLimitExceededError,
)
from src.business_ops.contracts import (
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
)
from src.business_ops.models import (
    AssignmentAction,
    AssignmentMode,
    AssignmentRecord,
    AssignmentStatus,
    AvailabilityStatus,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.repository import (
    InMemoryAssignmentRepository,
    RepositoryInvariantError,
    SupabaseAssignmentRepository,
)
from src.business_ops.router import (
    business_ops_router,
    get_trusted_business_context,
    get_assignment_service,
    get_communication_service,
    get_deal_service,
    get_follow_up_service,
    get_proposal_service,
    get_template_service,
    router as assignments_router,
)


@pytest.mark.parametrize(
    "service_provider",
    [
        get_assignment_service,
        get_communication_service,
        get_deal_service,
        get_follow_up_service,
        get_proposal_service,
        get_template_service,
    ],
)
def test_business_operations_service_providers_fail_closed_without_configuration(
    service_provider,
):
    with pytest.raises(HTTPException) as exc_info:
        service_provider()

    assert exc_info.value.status_code == 503


def test_business_operations_router_rejects_missing_membership_before_service_lookup():
    app = FastAPI()
    app.include_router(business_ops_router)
    app.dependency_overrides[require_authenticated] = lambda: CurrentUser(
        id="admin-without-membership",
        email="admin@example.test",
        role="admin",
    )

    response = TestClient(app).get("/assignments")

    assert response.status_code == 403


def test_standalone_assignments_router_requires_membership_before_service_lookup():
    app = FastAPI()
    app.include_router(assignments_router)
    app.dependency_overrides[require_authenticated] = lambda: CurrentUser(
        id="admin-without-membership",
        email="admin@example.test",
        role="admin",
    )

    response = TestClient(app).get("/assignments")

    assert response.status_code == 403


def make_token(user_id: str, role: str = "viewer", full_name: str = "Test User") -> str:
    return create_access_token(
        {
            "sub": user_id,
            "email": f"{user_id}@scrapescout.test",
            "role": role,
            "full_name": full_name,
        }
    )


def build_test_harness(members=None, opportunities=None):
    repo = InMemoryAssignmentRepository()
    team = MockTeamProvider(members=members)
    opps = MockQualifiedOpportunityProvider(opportunities=opportunities)
    service = AssignmentService(
        repository=repo,
        team_provider=team,
        opportunity_provider=opps,
    )
    app = FastAPI()
    app.include_router(assignments_router)
    app.dependency_overrides[get_trusted_business_context] = lambda: TrustedBusinessContext(
        user_id="test-admin",
        organization_id="test-org",
        membership_id="test-membership",
        role="admin",
        team_ids=frozenset(),
    )
    app.dependency_overrides[get_assignment_service] = lambda: service
    return service, repo, team, opps, TestClient(app)


def sample_members():
    return [
        TeamMemberInfo(
            id="emp-1",
            name="Aarav",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=3,
        ),
        TeamMemberInfo(
            id="emp-2",
            name="Diya",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=3,
        ),
        TeamMemberInfo(
            id="emp-3",
            name="Rohan",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=3,
        ),
    ]


def sample_opportunities():
    return [
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-1",
            title="SaaS Dashboard Build",
            eligibility_status="eligible",
            qualifying_status="approved",
            commercial_fit_score=85.0,
            score_band="High",
            is_qualified=True,
        ),
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-2",
            title="AI Workflow Automation",
            eligibility_status="eligible",
            qualifying_status="approved",
            commercial_fit_score=78.0,
            score_band="Medium",
            is_qualified=True,
        ),
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-3",
            title="Fintech API Integration",
            eligibility_status="eligible",
            qualifying_status="approved",
            commercial_fit_score=88.0,
            score_band="High",
            is_qualified=True,
        ),
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-4",
            title="Healthtech Portal",
            eligibility_status="eligible",
            qualifying_status="approved",
            commercial_fit_score=72.0,
            score_band="Medium",
            is_qualified=True,
        ),
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-ineligible",
            title="Unqualified Listing",
            eligibility_status="ineligible",
            qualifying_status="rejected",
            commercial_fit_score=30.0,
            score_band="Poor fit",
            is_qualified=False,
        ),
    ]


def test_assignment_requires_explicit_organization_association_approval():
    pending = QualifiedOpportunityInfo(
        opportunity_association_id="assoc-pending",
        source_project_id="global-project-7",
        title="Pending qualification",
        eligibility_status="eligible",
        is_qualified=True,
    )
    approved = pending.model_copy(update={"qualifying_status": "approved"})

    assert pending.opportunity_association_id == "assoc-pending"
    assert pending.source_project_id == "global-project-7"
    assert not pending.can_be_assigned
    assert approved.can_be_assigned


# ============================================================
# SERVICE-LEVEL TESTS
# ============================================================


def test_manual_assignment_success():
    service, repo, team, _, _ = build_test_harness(
        sample_members(), sample_opportunities()
    )

    record = service.manual_assign(
        "proj-1",
        "emp-2",
        actor_user_id="admin-1",
        actor_name="Admin User",
        reason="Domain expertise match",
    )

    assert record.project_id == "proj-1"
    assert record.assigned_to == "emp-2"
    assert record.assigned_to_name == "Diya"
    assert record.assigned_by == "admin-1"
    assert record.assignment_mode == AssignmentMode.MANUAL
    assert record.status == AssignmentStatus.ACTIVE
    assert record.is_current is True
    assert team.get_member("emp-2").current_workload == 1

    history = repo.list_history("proj-1")
    assert len(history) == 1
    assert history[0].action == AssignmentAction.MANUAL_ASSIGNED
    assert history[0].to_user_id == "emp-2"
    assert history[0].actor_user_id == "admin-1"


def test_round_robin_assignment_rotates_and_wraps():
    service, _, team, _, _ = build_test_harness(
        sample_members(), sample_opportunities()
    )

    r1 = service.auto_assign("proj-1")
    r2 = service.auto_assign("proj-2")
    r3 = service.auto_assign("proj-3")
    r4 = service.auto_assign("proj-4")

    assert [r1.assigned_to, r2.assigned_to, r3.assigned_to, r4.assigned_to] == [
        "emp-1",
        "emp-2",
        "emp-3",
        "emp-1",
    ]
    assert all(r.assignment_mode == AssignmentMode.ROUND_ROBIN for r in (r1, r2, r3, r4))
    assert team.get_member("emp-1").current_workload == 2
    assert team.get_member("emp-2").current_workload == 1
    assert team.get_member("emp-3").current_workload == 1


def test_auto_assign_skips_unavailable_busy_on_leave_and_ineligible():
    members = [
        TeamMemberInfo(
            id="emp-busy",
            name="Busy Dev",
            availability=AvailabilityStatus.BUSY,
            is_eligible=True,
            current_workload=0,
            max_workload=5,
        ),
        TeamMemberInfo(
            id="emp-unavail",
            name="Unavailable Dev",
            availability=AvailabilityStatus.UNAVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=5,
        ),
        TeamMemberInfo(
            id="emp-leave",
            name="On Leave Dev",
            availability=AvailabilityStatus.ON_LEAVE,
            is_eligible=True,
            current_workload=0,
            max_workload=5,
        ),
        TeamMemberInfo(
            id="emp-ineligible",
            name="Viewer Account",
            role="viewer",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=False,
            current_workload=0,
            max_workload=5,
        ),
        TeamMemberInfo(
            id="emp-ok",
            name="Available Dev",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=5,
        ),
    ]
    service, _, _, _, _ = build_test_harness(members, sample_opportunities())

    record = service.auto_assign("proj-1")
    assert record.assigned_to == "emp-ok"
    assert record.status == AssignmentStatus.ACTIVE

    # Manual assign to busy/unavailable/on_leave/ineligible must also be blocked.
    with pytest.raises(AssigneeUnavailableError):
        service.manual_assign("proj-2", "emp-busy")
    with pytest.raises(AssigneeUnavailableError):
        service.manual_assign("proj-2", "emp-unavail")
    with pytest.raises(AssigneeUnavailableError):
        service.manual_assign("proj-2", "emp-leave")
    with pytest.raises(AssigneeIneligibleError):
        service.manual_assign("proj-2", "emp-ineligible")


def test_workload_limits_are_respected():
    members = [
        TeamMemberInfo(
            id="emp-1",
            name="Near Cap",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=2,
            max_workload=3,
        ),
        TeamMemberInfo(
            id="emp-2",
            name="At Cap",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=3,
            max_workload=3,
        ),
    ]
    service, _, team, _, _ = build_test_harness(members, sample_opportunities())

    # emp-1 takes proj-1 (workload becomes 3/3)
    r1 = service.auto_assign("proj-1")
    assert r1.assigned_to == "emp-1"
    assert team.get_member("emp-1").current_workload == 3

    # Manual assign to at-cap emp-2 fails with WorkloadLimitExceededError
    with pytest.raises(WorkloadLimitExceededError):
        service.manual_assign("proj-2", "emp-2")

    # Auto assign for proj-2 now has nobody under cap -> goes to shared queue
    r2 = service.auto_assign("proj-2")
    assert r2.status == AssignmentStatus.QUEUED
    assert r2.assignment_mode == AssignmentMode.SHARED_QUEUE
    assert r2.assigned_to is None


def test_shared_queue_when_no_eligible_employee_and_recovery_when_available():
    members = [
        TeamMemberInfo(
            id="emp-1",
            name="On Leave",
            availability=AvailabilityStatus.ON_LEAVE,
            is_eligible=True,
            current_workload=0,
            max_workload=3,
        )
    ]
    service, repo, team, _, _ = build_test_harness(members, sample_opportunities())

    queued = service.auto_assign("proj-1", actor_user_id="sys-1")
    assert queued.status == AssignmentStatus.QUEUED
    assert queued.assignment_mode == AssignmentMode.SHARED_QUEUE
    assert queued.assigned_to is None
    assert queued.is_current is True

    # Calling auto_assign again while still nobody available prevents duplicate queue rows
    with pytest.raises(DuplicateAssignmentError):
        service.auto_assign("proj-1")

    # Once emp-1 returns to AVAILABLE, auto_assign picks proj-1 up from the shared queue
    team.upsert_member(
        TeamMemberInfo(
            id="emp-1",
            name="Back Available",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=3,
        )
    )
    assigned = service.auto_assign("proj-1")
    assert assigned.status == AssignmentStatus.ACTIVE
    assert assigned.assigned_to == "emp-1"

    all_records = repo.list_project_assignments("proj-1")
    assert len(all_records) == 2
    assert sum(1 for r in all_records if r.is_current) == 1


def test_reassignment_preserves_history_and_updates_workloads():
    service, repo, team, _, _ = build_test_harness(
        sample_members(), sample_opportunities()
    )

    first = service.manual_assign("proj-1", "emp-1", actor_user_id="admin-1")
    assert team.get_member("emp-1").current_workload == 1

    reassigned = service.reassign(
        "proj-1",
        "emp-2",
        actor_user_id="admin-1",
        reason="Balancing load",
    )

    assert reassigned.assigned_to == "emp-2"
    assert reassigned.assignment_mode == AssignmentMode.REASSIGNED
    assert reassigned.status == AssignmentStatus.ACTIVE
    assert reassigned.is_current is True
    assert team.get_member("emp-1").current_workload == 0
    assert team.get_member("emp-2").current_workload == 1

    project_records = repo.list_project_assignments("proj-1")
    assert len(project_records) == 2
    old_row = next(r for r in project_records if r.id == first.id)
    assert old_row.is_current is False
    assert old_row.status == AssignmentStatus.REASSIGNED
    assert old_row.ended_at is not None

    history = service.get_history("proj-1")
    assert history.current_assignment.id == reassigned.id
    assert [e.action for e in history.history] == [
        AssignmentAction.REASSIGNED,
        AssignmentAction.MANUAL_ASSIGNED,
    ]
    assert history.history[0].from_user_id == "emp-1"
    assert history.history[0].to_user_id == "emp-2"


def test_collaborator_addition_and_removal():
    service, repo, _, _, _ = build_test_harness(
        sample_members(), sample_opportunities()
    )

    service.manual_assign("proj-1", "emp-1", actor_user_id="admin-1")

    with pytest.raises(InvalidAssignmentActionError):
        service.add_collaborator("proj-1", "emp-1", actor_user_id="admin-1")

    after_add = service.add_collaborator("proj-1", "emp-2", actor_user_id="admin-1")
    assert after_add.collaborator_ids == ["emp-2"]

    with pytest.raises(DuplicateAssignmentError):
        service.add_collaborator("proj-1", "emp-2", actor_user_id="admin-1")

    after_remove = service.remove_collaborator("proj-1", "emp-2", actor_user_id="admin-1")
    assert after_remove.collaborator_ids == []

    with pytest.raises(CollaboratorNotFoundError):
        service.remove_collaborator("proj-1", "emp-2", actor_user_id="admin-1")

    actions = [entry.action for entry in repo.list_history("proj-1")]
    assert AssignmentAction.COLLABORATOR_ADDED in actions
    assert AssignmentAction.COLLABORATOR_REMOVED in actions


def test_duplicate_assignment_and_multiple_current_owner_prevention():
    service, repo, _, _, _ = build_test_harness(
        sample_members(), sample_opportunities()
    )

    service.manual_assign("proj-1", "emp-1", actor_user_id="admin-1")

    with pytest.raises(DuplicateAssignmentError):
        service.manual_assign("proj-1", "emp-2", actor_user_id="admin-1")

    with pytest.raises(DuplicateAssignmentError):
        service.auto_assign("proj-1", actor_user_id="admin-1")

    with pytest.raises(DuplicateAssignmentError):
        service.reassign("proj-1", "emp-1", actor_user_id="admin-1")

    # Direct repository safeguard blocks inserting a second current owner without closing the first.
    rogue_record = AssignmentRecord(
        id="rogue-1",
        project_id="proj-1",
        assigned_to="emp-2",
        assignment_mode=AssignmentMode.MANUAL,
        status=AssignmentStatus.ACTIVE,
        is_current=True,
        assigned_at=repo.get_current_assignment("proj-1").assigned_at,
    )
    with pytest.raises(RepositoryInvariantError):
        repo.transition_current_assignment("proj-1", rogue_record, close_status=None)


def test_invalid_project_or_employee_handling():
    service, _, _, _, _ = build_test_harness(
        sample_members(), sample_opportunities()
    )

    with pytest.raises(OpportunityNotFoundError):
        service.auto_assign("missing-project")

    with pytest.raises(OpportunityNotQualifiedError):
        service.auto_assign("proj-ineligible")

    with pytest.raises(EmployeeNotFoundError):
        service.manual_assign("proj-1", "nonexistent-emp")

    with pytest.raises(AssignmentNotFoundError):
        service.reassign("proj-1", "emp-1", actor_user_id="admin-1")

    with pytest.raises(OpportunityNotFoundError):
        service.get_history("missing-project")


# ============================================================
# ROUTER / HTTP ENDPOINT TESTS
# ============================================================


def test_router_endpoints_end_to_end_and_rbac():
    _, _, _, _, client = build_test_harness(sample_members(), sample_opportunities())
    admin_headers = {"Authorization": f"Bearer {make_token('admin-1', 'admin', 'Admin')}"}
    viewer_headers = {"Authorization": f"Bearer {make_token('viewer-1', 'viewer', 'Viewer')}"}

    # Auto-assign proj-1
    res1 = client.post("/assignments/auto-assign/proj-1", headers=viewer_headers)
    assert res1.status_code == 201
    assert res1.json()["assigned_to"] == "emp-1"

    # Duplicate auto-assign -> 409 Conflict
    res_dup = client.post("/assignments/auto-assign/proj-1", headers=viewer_headers)
    assert res_dup.status_code == 409

    # Non-admin reassignment -> 403 Forbidden
    res_forbidden = client.post(
        "/assignments/proj-1/reassign",
        headers=viewer_headers,
        json={"new_assignee_id": "emp-2", "reason": "Unauthorized attempt"},
    )
    assert res_forbidden.status_code == 403

    # Admin reassignment -> 200 OK
    res_reassign = client.post(
        "/assignments/proj-1/reassign",
        headers=admin_headers,
        json={"new_assignee_id": "emp-2", "reason": "Admin rebalance"},
    )
    assert res_reassign.status_code == 200
    assert res_reassign.json()["assigned_to"] == "emp-2"
    assert res_reassign.json()["assignment_mode"] == "reassigned"

    # Add collaborator
    res_collab_add = client.post(
        "/assignments/proj-1/collaborators",
        headers=viewer_headers,
        json={"user_id": "emp-3"},
    )
    assert res_collab_add.status_code == 201
    assert res_collab_add.json()["collaborator_ids"] == ["emp-3"]

    # Remove collaborator
    res_collab_del = client.delete(
        "/assignments/proj-1/collaborators/emp-3",
        headers=viewer_headers,
    )
    assert res_collab_del.status_code == 200
    assert res_collab_del.json()["collaborator_ids"] == []

    # List assignments
    res_list = client.get("/assignments", headers=viewer_headers)
    assert res_list.status_code == 200
    list_body = res_list.json()
    assert list_body["total"] == 1
    assert list_body["active_count"] == 1
    assert list_body["queued_count"] == 0

    # History endpoint
    res_hist = client.get("/assignments/proj-1/history", headers=viewer_headers)
    assert res_hist.status_code == 200
    hist_body = res_hist.json()
    assert hist_body["project_id"] == "proj-1"
    assert hist_body["current_assignment"]["assigned_to"] == "emp-2"
    assert len(hist_body["assignments"]) == 2
    assert len(hist_body["history"]) == 4


def test_router_error_status_codes():
    _, _, _, _, client = build_test_harness(sample_members(), sample_opportunities())
    headers = {"Authorization": f"Bearer {make_token('admin-1', 'admin')}"}

    assert client.post("/assignments/auto-assign/does-not-exist", headers=headers).status_code == 404
    assert client.post("/assignments/auto-assign/proj-ineligible", headers=headers).status_code == 422
    assert (
        client.post(
            "/assignments/proj-1/assign",
            headers=headers,
            json={"assignee_id": "unknown-user"},
        ).status_code
        == 404
    )
    assert client.get("/assignments/unknown/history", headers=headers).status_code == 404


def test_router_manual_assign_queued_filter_and_guest_rejection():
    members = [
        TeamMemberInfo(
            id="emp-1",
            name="Aarav",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=1,
        )
    ]
    _, _, _, _, client = build_test_harness(members, sample_opportunities())
    viewer_headers = {"Authorization": f"Bearer {make_token('viewer-1', 'viewer')}"}

    # Unauthenticated guest is rejected with 401
    assert client.get("/assignments").status_code == 401

    # Manual assign proj-1 to emp-1 -> 201 Created
    res_manual = client.post(
        "/assignments/proj-1/assign",
        headers=viewer_headers,
        json={"assignee_id": "emp-1", "reason": "Direct assignment"},
    )
    assert res_manual.status_code == 201
    assert res_manual.json()["assignment_mode"] == "manual"
    assert res_manual.json()["assigned_to"] == "emp-1"

    # emp-1 is now at max_workload (1/1), so auto-assigning proj-2 queues it
    res_queued = client.post("/assignments/auto-assign/proj-2", headers=viewer_headers)
    assert res_queued.status_code == 201
    assert res_queued.json()["status"] == "queued"
    assert res_queued.json()["assignment_mode"] == "shared_queue"

    # Filter queued_only=true returns only proj-2
    res_queue_list = client.get(
        "/assignments?queued_only=true",
        headers=viewer_headers,
    )
    assert res_queue_list.status_code == 200
    body = res_queue_list.json()
    assert body["total"] == 1
    assert body["active_count"] == 1
    assert body["queued_count"] == 1
    assert body["assignments"][0]["project_id"] == "proj-2"


# ============================================================
# SUPABASE REPOSITORY ADAPTER UNIT TEST (MOCKED CLIENT)
# ============================================================


def test_unscoped_supabase_assignment_adapter_fails_closed():
    class FakeSupabaseClient:
        def table(self, name):
            raise AssertionError("The disabled adapter must not query Supabase.")

    with pytest.raises(RepositoryInvariantError, match="tenant-scoped schema"):
        SupabaseAssignmentRepository(FakeSupabaseClient())


def test_member4_business_operations_migration_is_explicitly_deferred():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "06_business_operations.sql"
    )
    migration = migration_path.read_text(encoding="utf-8").lower()

    assert "deferred / do not apply" in migration
    assert "member4_business_operations_migration_not_approved" in migration
    assert "organization_id" not in migration or "deferred" in migration
    assert "grant all" in migration
