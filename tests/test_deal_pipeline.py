import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from auth import create_access_token
from src.business_ops.contracts import (
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.models import (
    AvailabilityStatus,
    CommunicationChannel,
    ContactCreate,
    ContactRecord,
    DealAssignRequest,
    DealCloseRequest,
    DealCreate,
    DealHoldRequest,
    DealReopenRequest,
    DealResumeRequest,
    DealStage,
    DealStageUpdate,
    DealStatus,
    DealUpdate,
    DealActivityCreate,
    DealNoteCreate,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from src.business_ops.repository import InMemoryAssignmentRepository, InMemoryCommunicationRepository
from src.business_ops.communication_service import CommunicationService
from src.business_ops.template_service import TemplateService
from src.business_ops.deal_service import (
    DealService,
    DealValidationError,
    DuplicateDealError,
    InvalidDealTransitionError,
    UnauthorizedDealActionError,
)
from src.business_ops.router import (
    business_ops_router,
    get_deal_service,
    get_trusted_business_context,
)


def make_token(user_id="admin-1", role="admin"):
    return create_access_token({
        "sub": user_id,
        "email": f"{user_id}@scrapescout.test",
        "role": role,
        "full_name": "Test User",
    })


def build_harness():
    repo = InMemoryCommunicationRepository()
    assign_repo = InMemoryAssignmentRepository()
    opps = MockQualifiedOpportunityProvider(
        opportunities=[
            QualifiedOpportunityInfo(
                opportunity_association_id="proj-1",
                source_project_id="global-proj-1",
                title="Qualified CRM",
                eligibility_status="eligible",
                qualifying_status="approved",
                is_qualified=True,
                client_name="Acme",
            )
        ]
    )
    team = MockTeamProvider(
        members=[
            TeamMemberInfo(
                id="emp-1",
                name="Employee One",
                role="employee",
                availability=AvailabilityStatus.AVAILABLE,
                is_eligible=True,
                current_workload=0,
                max_workload=5,
            ),
            TeamMemberInfo(
                id="emp-2",
                name="Employee Two",
                role="employee",
                availability=AvailabilityStatus.AVAILABLE,
                is_eligible=True,
                current_workload=0,
                max_workload=5,
            ),
            TeamMemberInfo(
                id="emp-ineligible",
                name="Inactive Employee",
                role="employee",
                availability=AvailabilityStatus.UNAVAILABLE,
                is_eligible=False,
                current_workload=0,
                max_workload=5,
            ),
        ]
    )
    service = DealService(repo, opps, team)
    now = datetime.now(timezone.utc)
    contact = repo.create_contact(
        ContactRecord(
            id="contact-acme",
            project_id="proj-1",
            name="Acme Client",
            email="acme@example.com",
            is_verified=True,
            created_at=now,
            updated_at=now,
        )
    )
    app = FastAPI()
    app.include_router(business_ops_router)
    app.dependency_overrides[get_trusted_business_context] = lambda: TrustedBusinessContext(
        user_id="test-admin",
        organization_id="test-org",
        membership_id="test-membership",
        role="admin",
        team_ids=frozenset(),
    )
    app.dependency_overrides[get_deal_service] = lambda: service
    client = TestClient(app)
    return service, repo, opps, team, contact, client


def create_deal(service, contact, owner="emp-1", **overrides):
    payload = DealCreate(
        project_id="proj-1",
        contact_id=contact.id,
        title="Acme CRM Deal",
        description="Qualified opportunity",
        owner_user_id=owner,
        expected_close_at=datetime.now(timezone.utc) + timedelta(days=7),
        next_action="Schedule discovery",
        next_action_due_at=datetime.now(timezone.utc) + timedelta(days=2),
    )
    payload = payload.model_copy(update=overrides)
    return service.create_deal(
        payload,
        actor_user_id="admin-1",
        actor_role="admin",
    )


def test_successful_deal_creation():
    service, repo, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    assert deal.stage == DealStage.NEW
    assert deal.owner_user_id == "emp-1"
    assert deal.project_id == "proj-1"


def test_invalid_opportunity_rejected():
    service, _, _, _, contact, _ = build_harness()
    with pytest.raises(DealValidationError):
        service.create_deal(
            DealCreate(project_id="missing", contact_id=contact.id, title="Bad"),
            actor_user_id="admin-1",
            actor_role="admin",
        )


def test_invalid_client_rejected():
    service, _, _, _, _, _ = build_harness()
    with pytest.raises(DealValidationError):
        service.create_deal(
            DealCreate(project_id="proj-1", contact_id="missing", title="Bad"),
            actor_user_id="admin-1",
            actor_role="admin",
        )


def test_duplicate_active_deal_prevented():
    service, _, _, _, contact, _ = build_harness()
    create_deal(service, contact)
    with pytest.raises(DuplicateDealError):
        create_deal(service, contact)


def test_successful_deal_update():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    updated = service.update_deal(
        deal.id,
        DealUpdate(title="Updated Deal", next_action="Send proposal"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    assert updated.title == "Updated Deal"
    assert updated.next_action == "Send proposal"


def test_successful_stage_transition_and_history():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    updated = service.transition_stage(
        deal.id,
        DealStageUpdate(stage=DealStage.CONTACTED, reason="Initial contact made"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    history = service.repository.list_deal_stage_history(deal.id)
    assert updated.stage == DealStage.CONTACTED
    assert history[-1].from_stage == DealStage.NEW
    assert history[-1].to_stage == DealStage.CONTACTED


def test_nonterminal_deal_stages_do_not_mark_deal_won():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    for stage in (
        DealStage.CONTACTED,
        DealStage.INTERESTED,
        DealStage.QUALIFIED,
        DealStage.DISCOVERY,
        DealStage.PROPOSAL_IN_PROGRESS,
        DealStage.NEGOTIATION,
    ):
        deal = service.transition_stage(
            deal.id,
            DealStageUpdate(stage=stage, reason="Stage progress"),
            actor_user_id="emp-1",
            actor_role="employee",
        )
        assert deal.status == DealStatus.OPEN
        assert deal.stage == stage


def test_invalid_stage_transition_prevented():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    with pytest.raises(InvalidDealTransitionError):
        service.transition_stage(
            deal.id,
            DealStageUpdate(stage=DealStage.NEGOTIATION),
            actor_user_id="emp-1",
            actor_role="employee",
        )


def test_successful_assignment():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact, owner=None)
    updated = service.assign_owner(
        deal.id,
        DealAssignRequest(owner_user_id="emp-1"),
        actor_user_id="admin-1",
        actor_role="admin",
    )
    assert updated.owner_user_id == "emp-1"


def test_successful_reassignment_and_history():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    updated = service.reassign_owner(
        deal.id,
        DealAssignRequest(owner_user_id="emp-2", reason="Workload balance"),
        actor_user_id="admin-1",
        actor_role="admin",
    )
    history = service.get_ownership_history(deal.id)
    assert updated.owner_user_id == "emp-2"
    assert history[-1].from_owner_user_id == "emp-1"
    assert history[-1].to_owner_user_id == "emp-2"


def test_adding_internal_notes():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    note = service.add_note(
        deal.id,
        "Keep this private.",
        actor_user_id="emp-1",
        actor_role="employee",
    )
    assert note.author_user_id == "emp-1"
    assert service.list_notes(deal.id, actor_role="employee")[0].note == "Keep this private."


def test_unauthorized_internal_note_access():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    with pytest.raises(UnauthorizedDealActionError):
        service.add_note(
            deal.id,
            "Private",
            actor_user_id="viewer-1",
            actor_role="viewer",
        )
    with pytest.raises(UnauthorizedDealActionError):
        service.list_notes(deal.id, actor_role="viewer")


def test_deal_activity_history():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    activity = service.add_activity(
        deal.id,
        description="Discovery call scheduled",
        actor_user_id="emp-1",
        actor_role="employee",
        idempotency_key="activity-1",
    )
    activities = service.list_activities(deal.id)
    assert activity.description == "Discovery call scheduled"
    assert len(activities) >= 2


def test_filter_by_stage():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    service.transition_stage(
        deal.id,
        DealStageUpdate(stage=DealStage.CONTACTED),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    result = service.list_deals(stage=DealStage.CONTACTED)
    assert result.total == 1


def test_filter_by_owner():
    service, _, _, _, contact, _ = build_harness()
    create_deal(service, contact)
    result = service.list_deals(owner_user_id="emp-1")
    assert result.total == 1


def test_search_deals():
    service, _, _, _, contact, _ = build_harness()
    create_deal(service, contact)
    result = service.list_deals(search="Acme")
    assert result.total == 1


def test_pagination():
    service, repo, _, _, contact, _ = build_harness()
    for index in range(3):
        payload = DealCreate(
            project_id="proj-1",
            contact_id=contact.id,
            title=f"Deal {index}",
            idempotency_key=f"deal-{index}",
        )
        # Different contacts are needed to allow multiple active deals.
        now = datetime.now(timezone.utc)
        c = repo.create_contact(
            ContactRecord(
                id=f"contact-{index}",
                project_id="proj-1",
                name=f"Client {index}",
                email=f"c{index}@example.com",
                is_verified=True,
                created_at=now,
                updated_at=now,
            )
        )
        payload = payload.model_copy(update={"contact_id": c.id})
        service.create_deal(payload, actor_user_id="admin-1", actor_role="admin")
    result = service.list_deals(limit=2, offset=1)
    assert result.total == 3
    assert len(result.deals) == 2


def test_hold_and_resume():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    held = service.hold_deal(
        deal.id,
        DealHoldRequest(reason="Client needs time"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    assert held.stage == DealStage.ON_HOLD
    resumed = service.resume_deal(
        deal.id,
        DealResumeRequest(reason="Client resumed"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    assert resumed.status == DealStatus.OPEN
    assert resumed.stage == DealStage.NEW


def test_close_as_won():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    closed = service.close_deal(
        deal.id,
        DealCloseRequest(stage="WON"),
        context=TrustedBusinessContext(
            user_id="emp-1",
            organization_id="org-1",
            membership_id="membership-1",
            role="employee",
            team_ids=frozenset(),
        ),
    )
    assert closed.stage == DealStage.WON
    assert closed.status == DealStatus.WON


def test_close_request_rejects_caller_supplied_identity_and_tenant():
    with pytest.raises(ValidationError):
        DealCloseRequest.model_validate(
            {
                "stage": "WON",
                "actor_user_id": "attacker",
                "actor_role": "admin",
                "organization_id": "other-org",
            }
        )


def test_close_as_lost():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    closed = service.close_deal(
        deal.id,
        DealCloseRequest(stage="LOST"),
        context=TrustedBusinessContext(
            user_id="emp-1",
            organization_id="org-1",
            membership_id="membership-1",
            role="employee",
            team_ids=frozenset(),
        ),
    )
    assert closed.stage == DealStage.LOST
    assert closed.status == DealStatus.LOST


def test_reopen_closed_deal_with_authorization_and_reason():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    closed = service.close_deal(
        deal.id,
        DealCloseRequest(stage="LOST"),
        context=TrustedBusinessContext(
            user_id="emp-1",
            organization_id="org-1",
            membership_id="membership-1",
            role="employee",
            team_ids=frozenset(),
        ),
    )
    reopened = service.reopen_deal(
        deal.id,
        DealReopenRequest(reason="New evidence received", stage=DealStage.INTERESTED),
        actor_user_id="admin-1",
        actor_role="admin",
    )
    assert reopened.status == DealStatus.OPEN
    assert reopened.stage == DealStage.INTERESTED


def test_viewer_cannot_modify_deals():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    with pytest.raises(UnauthorizedDealActionError):
        service.update_deal(
            deal.id,
            DealUpdate(title="Forbidden"),
            actor_user_id="viewer-1",
            actor_role="viewer",
        )


def test_duplicate_activity_with_idempotency_key():
    service, _, _, _, contact, _ = build_harness()
    deal = create_deal(service, contact)
    first = service.add_activity(
        deal.id,
        description="Repeated event",
        actor_user_id="emp-1",
        actor_role="employee",
        idempotency_key="repeat-1",
    )
    replay = service.add_activity(
        deal.id,
        description="Repeated event",
        actor_user_id="emp-1",
        actor_role="employee",
        idempotency_key="repeat-1",
    )
    assert replay.id == first.id


def test_router_create_and_note_authorization():
    _, _, _, _, contact, client = build_harness()
    headers = {"Authorization": f"Bearer {make_token('emp-1', 'admin')}"}
    response = client.post(
        "/deals",
        headers=headers,
        json={
            "project_id": "proj-1",
            "contact_id": contact.id,
            "title": "Router Deal",
        },
    )
    assert response.status_code == 201, response.json()
    deal_id = response.json()["id"]
    note = client.post(
        f"/deals/{deal_id}/notes",
        headers=headers,
        json={"note": "Employee private note"},
    )
    assert note.status_code == 200
    viewer = client.get(
        f"/deals/{deal_id}/notes",
        headers={"Authorization": f"Bearer {make_token('viewer-1', 'viewer')}"},
    )
    assert viewer.status_code == 403
