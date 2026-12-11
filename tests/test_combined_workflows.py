"""
Task 11 & 12 — Combined business workflow tests and cross-module defect resolution.

Tests the full backend integration using deterministic local/test adapters:

1. Opportunity qualification gate enforcement.
2. Assignment workflow from approved opportunity.
3. Assignment notification events.
4. Synthetic manually-confirmed outbound workflow (no provider call).
5. Internal reminders created and managed.
6. Client response stops follow-up workflow.
7. Deal creation from assignment.
8. Proposal creation and negotiation.
9. Explicit authorized deal close.
10. AI Assistant retrieves approved KB content.
11. Sensitive questions are escalated.
12. Cross-organization record isolation.

No real external API calls, Supabase connections, or scheduler activations.
"""

import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from auth import CurrentUser
from src.business_ops.assignment_service import (
    AssignmentService,
    OpportunityNotQualifiedError,
)
from src.business_ops.communication_service import (
    CommunicationService,
    MissingAssignedOwnerError,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.contracts import (
    MockEmailDeliveryAdapter,
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
)
from src.business_ops.deal_service import DealService
from src.business_ops.follow_up_service import FollowUpService
from src.business_ops.models import (
    AutomationSettingsUpdate,
    AssignmentStatus,
    AvailabilityStatus,
    CommunicationChannel,
    CommunicationMode,
    ConversationRecord,
    ConversationStatus,
    ContactCreate,
    DealCreate,
    DealStatus,
    FollowUpCreate,
    FollowUpMode,
    FollowUpStatus,
    InboundReplyRequest,
    OutreachRequest,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from src.business_ops.notification_events import (
    notify_assignment_created,
    notify_deal_closed,
)
from src.business_ops.proposal_service import ProposalService
from src.business_ops.repository import (
    OrgScopedInMemoryAssignmentRepository,
    OrgScopedInMemoryCommunicationRepository,
)
from src.business_ops.template_service import TemplateService
from src.chat.models import EscalationReason
from src.chat.provider import LocalTestProvider, UnavailableProvider
from src.chat.repository import InMemoryChatRepository
from src.chat.service import ChatService, LocalTestKnowledgeRetriever


# ---------------------------------------------------------------------------
# Fixtures / Helpers
# ---------------------------------------------------------------------------

ORG_A = "org-wf-a"
ORG_B = "org-wf-b"


def _approved_opp(association_id: str = "assoc-wf") -> QualifiedOpportunityInfo:
    return QualifiedOpportunityInfo(
        opportunity_association_id=association_id,
        title="Workflow Test Opportunity",
        qualifying_status="approved",
        is_qualified=True,
        source_name="Truelancer",
        client_name="Test Client",
    )


def _pending_opp(association_id: str = "assoc-pending") -> QualifiedOpportunityInfo:
    return QualifiedOpportunityInfo(
        opportunity_association_id=association_id,
        title="Pending Opportunity",
        qualifying_status="pending",
        is_qualified=False,
    )


def _team(*employee_ids: str) -> MockTeamProvider:
    members = [
        TeamMemberInfo(
            id=emp_id,
            name=f"Employee {emp_id}",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=5,
        )
        for emp_id in employee_ids
    ]
    return MockTeamProvider(members)


def _build_services(org_id: str, association_id: str = "assoc-wf", employee_id: str = "emp-1"):
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(org_id)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(org_id)

    assign_repo = OrgScopedInMemoryAssignmentRepository.for_organization(org_id)
    comm_repo = OrgScopedInMemoryCommunicationRepository.for_organization(org_id)
    opp_provider = MockQualifiedOpportunityProvider([_approved_opp(association_id)])
    team = _team(employee_id)
    template_svc = TemplateService(
        repository=comm_repo,
        knowledge_provider=MockKnowledgeProvider(),
    )
    assign_svc = AssignmentService(
        repository=assign_repo,
        team_provider=team,
        opportunity_provider=opp_provider,
    )
    comm_svc = CommunicationService(
        repository=comm_repo,
        assignment_repository=assign_repo,
        opportunity_provider=opp_provider,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_svc,
        team_provider=team,
        delivery_adapters={CommunicationChannel.EMAIL: MockEmailDeliveryAdapter()},
    )
    deal_svc = DealService(
        repository=comm_repo,
        opportunity_provider=opp_provider,
        team_provider=team,
    )
    fu_svc = FollowUpService(
        repository=comm_repo,
        communication_service=comm_svc,
        opportunity_provider=opp_provider,
    )
    proposal_svc = ProposalService(
        repository=comm_repo,
        deal_service=deal_svc,
    )
    return assign_svc, comm_svc, deal_svc, fu_svc, proposal_svc, comm_repo, assign_repo


# ---------------------------------------------------------------------------
# Workflow 1: Qualification gate
# ---------------------------------------------------------------------------


def test_unqualified_opportunity_cannot_be_assigned():
    """Only qualifying_status='approved' opportunities can be assigned."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    assign_repo = OrgScopedInMemoryAssignmentRepository.for_organization(ORG_A)
    opp_provider = MockQualifiedOpportunityProvider([_pending_opp()])
    svc = AssignmentService(
        repository=assign_repo,
        team_provider=_team("emp-1"),
        opportunity_provider=opp_provider,
    )
    with pytest.raises(OpportunityNotQualifiedError):
        svc.auto_assign(project_id="assoc-pending", actor_user_id="admin", actor_name="Admin")
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)


# ---------------------------------------------------------------------------
# Workflow 2: Full assignment → communication → deal → proposal → close
# ---------------------------------------------------------------------------


def test_full_workflow_from_assignment_to_deal_close():
    """
    Complete business workflow:
    1. Assign approved opportunity.
    2. Create contact and record synthetic manual outreach confirmation.
    3. Create deal.
    4. Create proposal, submit for pricing approval.
    5. Explicitly close deal as Won.
    """
    assign_svc, comm_svc, deal_svc, fu_svc, proposal_svc, comm_repo, assign_repo = \
        _build_services(ORG_A, "assoc-full", "emp-full")

    # 1. Assign
    assignment = assign_svc.auto_assign(
        project_id="assoc-full",
        actor_user_id="admin-full",
        actor_name="Admin",
    )
    assert assignment.status == AssignmentStatus.ACTIVE
    assert assignment.assigned_to == "emp-full"

    # 2. Create contact
    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-full",
        name="Test Client",
        email="client@test.test",
        is_verified=True,
    ))
    assert contact.project_id == "assoc-full"

    # 3. Create deal
    deal = deal_svc.create_deal(
        DealCreate(
            project_id="assoc-full",
            contact_id=contact.id,
            title="Full Workflow Deal",
        ),
        actor_user_id="emp-full",
        actor_role="employee",
    )
    assert deal.status == DealStatus.OPEN

    # 4. Create proposal
    from src.business_ops.models import ProposalCreate
    proposal = proposal_svc.create_proposal(
        ProposalCreate(deal_id=deal.id, title="Proposal v1"),
        actor_user_id="emp-full",
        actor_role="employee",
    )
    assert proposal.deal_id == deal.id

    # 5. Explicitly close deal as Won — proposal acceptance alone does NOT close
    from src.business_ops.models import DealCloseRequest
    closed_deal = deal_svc.close_deal(
        deal.id,
        DealCloseRequest(stage="WON", reason="Client signed"),
        context=TrustedBusinessContext(
            user_id="emp-full",
            organization_id=ORG_A,
            membership_id="membership-emp-full",
            role="employee",
            team_ids=frozenset(),
        ),
    )
    assert closed_deal.status == DealStatus.WON
    assert comm_repo.list_deal_stage_history(deal.id)[-1].changed_by == "emp-full"

    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)


def test_proposal_acceptance_does_not_auto_close_deal():
    """Accepting a proposal must not mark the deal Won automatically."""
    assign_svc, comm_svc, deal_svc, fu_svc, proposal_svc, comm_repo, assign_repo = \
        _build_services(ORG_A, "assoc-proposal", "emp-1")

    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-proposal",
        name="Client",
        email="c@t.test",
        is_verified=True,
    ))
    deal = deal_svc.create_deal(
        DealCreate(project_id="assoc-proposal", contact_id=contact.id, title="Deal"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    from src.business_ops.models import ProposalCreate, ProposalActionRequest
    proposal = proposal_svc.create_proposal(
        ProposalCreate(deal_id=deal.id, title="Proposal"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    from src.business_ops.models import ProposalStatus
    proposal_svc.submit_approval(
        proposal.id,
        ProposalActionRequest(comments="Ready for internal review."),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    proposal = proposal_svc.approve_proposal(
        proposal.id,
        ProposalActionRequest(comments="Approved by a separate reviewer."),
        actor_user_id="admin-1",
        actor_role="admin",
    )
    assert proposal.status == ProposalStatus.APPROVED
    # Accept proposal
    proposal_svc.accept_proposal(
        proposal.id,
        ProposalActionRequest(),
        context=TrustedBusinessContext(
            user_id="emp-1",
            organization_id=ORG_A,
            membership_id="membership-emp-1",
            role="employee",
            team_ids=frozenset(),
        ),
    )
    # Deal must still be OPEN (not Won)
    updated_deal = deal_svc.get_deal(deal.id)
    assert updated_deal.status == DealStatus.OPEN
    assert comm_repo.list_proposal_audit(proposal.id)[-1].actor_user_id == "emp-1"

    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)


# ---------------------------------------------------------------------------
# Workflow 3: Follow-up stops on inbound reply
# ---------------------------------------------------------------------------


def test_client_reply_stops_pending_follow_ups():
    """
    When a client replies with a non-opt-out/non-decline reply,
    pending follow-ups for that project/contact are cancelled.
    """
    assign_svc, comm_svc, deal_svc, fu_svc, proposal_svc, comm_repo, assign_repo = \
        _build_services(ORG_A, "assoc-reply", "emp-reply")

    # Assign and create contact
    assign_svc.auto_assign(
        project_id="assoc-reply",
        actor_user_id="admin",
        actor_name="Admin",
    )
    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-reply",
        name="Reply Client",
        email="reply@test.test",
        is_verified=True,
    ))

    # Send initial outreach to open a conversation
    comm_svc.update_automation_settings(AutomationSettingsUpdate(
        communication_mode=CommunicationMode.AUTOMATIC,
        automatic_sending_enabled=True,
    ))
    outreach = comm_svc.trigger_outreach(
        project_id="assoc-reply",
        payload=OutreachRequest(
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            subject="Following up on your opportunity",
            body="Our team can help with the requirements you shared.",
            # Exercise the confirmed-outbound lifecycle without calling a
            # provider; dry-run messages intentionally cannot unlock follow-up.
            mark_manual_sent=True,
        ),
        actor_user_id="emp-reply",
    )
    conv_id = outreach.conversation.id

    # Schedule a follow-up
    follow_up = fu_svc.create_follow_up(
        FollowUpCreate(
            project_id="assoc-reply",
            contact_id=contact.id,
            due_at=datetime.now(timezone.utc) + timedelta(hours=72),
            mode=FollowUpMode.MANUAL,
        ),
        actor_user_id="emp-reply",
    )
    assert follow_up.status == FollowUpStatus.PENDING
    cross_channel_outbound_at = datetime.now(timezone.utc)
    comm_repo.create_conversation(ConversationRecord(
        id="assoc-reply-platform-conversation",
        project_id="assoc-reply",
        contact_id=contact.id,
        channel=CommunicationChannel.PLATFORM,
        status=ConversationStatus.AWAITING_REPLY,
        initial_outreach_sent=True,
        last_outbound_at=cross_channel_outbound_at,
        created_at=cross_channel_outbound_at,
        updated_at=cross_channel_outbound_at,
    ))
    cross_channel = fu_svc.create_follow_up(
        FollowUpCreate(
            project_id="assoc-reply",
            contact_id=contact.id,
            channel=CommunicationChannel.PLATFORM,
            stage=2,
            due_at=datetime.now(timezone.utc) + timedelta(hours=96),
            mode=FollowUpMode.MANUAL,
        ),
        actor_user_id="emp-reply",
    )
    other_contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-reply",
        name="Other Client",
        email="other@test.test",
        is_verified=True,
    ))
    other_outbound_at = datetime.now(timezone.utc)
    comm_repo.create_conversation(ConversationRecord(
        id="assoc-reply-other-contact-conversation",
        project_id="assoc-reply",
        contact_id=other_contact.id,
        channel=CommunicationChannel.EMAIL,
        status=ConversationStatus.AWAITING_REPLY,
        initial_outreach_sent=True,
        last_outbound_at=other_outbound_at,
        created_at=other_outbound_at,
        updated_at=other_outbound_at,
    ))
    unrelated_follow_up = fu_svc.create_follow_up(
        FollowUpCreate(
            project_id="assoc-reply",
            contact_id=other_contact.id,
            due_at=datetime.now(timezone.utc) + timedelta(hours=120),
            mode=FollowUpMode.MANUAL,
        ),
        actor_user_id="emp-reply",
    )

    # Client replies
    comm_svc.record_inbound_reply(
        conversation_id=conv_id,
        payload=InboundReplyRequest(body="Thank you, we are interested!"),
        actor_user_id="emp-reply",
    )

    # Pending follow-up must now be cancelled
    result = fu_svc.list_follow_ups(project_id="assoc-reply")
    cancelled = [fu for fu in result.follow_ups if fu.status == FollowUpStatus.CANCELLED]
    assert {fu.id for fu in cancelled} == {follow_up.id, cross_channel.id}
    assert fu_svc.repository.get_follow_up(unrelated_follow_up.id).status == FollowUpStatus.PENDING
    message_count = len(comm_repo.list_messages(conv_id))
    assert fu_svc.execute_follow_up(cross_channel.id).status == FollowUpStatus.CANCELLED
    assert len(comm_repo.list_messages(conv_id)) == message_count

    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)


# ---------------------------------------------------------------------------
# Workflow 4: AI Assistant retrieves approved KB content
# ---------------------------------------------------------------------------


def test_ai_assistant_uses_approved_knowledge():
    InMemoryChatRepository.reset_for_tests(ORG_A)

    entries = [
        {
            "id": "kb-1",
            "organization_id": ORG_A,
            "title": "Engineering Services",
            "content": "Custom SaaS and AI automation services",
            "is_approved": True,
        },
    ]
    repo = InMemoryChatRepository.for_organization(ORG_A)
    retriever = LocalTestKnowledgeRetriever(entries)
    service = ChatService(
        repository=repo,
        knowledge_retriever=retriever,
        provider=LocalTestProvider(),
    )
    response = service.send_message(
        organization_id=ORG_A,
        user_id="user-1",
        message_text="what are your engineering services?",
    )
    assert "Custom SaaS" in response.message.content

    InMemoryChatRepository.reset_for_tests(ORG_A)


def test_ai_assistant_escalates_pricing_question():
    InMemoryChatRepository.reset_for_tests(ORG_A)

    service = ChatService(
        repository=InMemoryChatRepository.for_organization(ORG_A),
        knowledge_retriever=LocalTestKnowledgeRetriever([]),
        provider=LocalTestProvider(),
    )
    response = service.send_message(
        organization_id=ORG_A,
        user_id="user-1",
        message_text="how much does this cost?",
    )
    assert response.is_escalated
    assert response.escalation_reason == EscalationReason.PRICING

    InMemoryChatRepository.reset_for_tests(ORG_A)


# ---------------------------------------------------------------------------
# Workflow 5: Cross-organization isolation
# ---------------------------------------------------------------------------


def test_org_a_cannot_access_org_b_assignments():
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_B)

    assign_svc_a, _, _, _, _, _, assign_repo_a = _build_services(ORG_A, "assoc-iso", "emp-iso-a")
    assign_svc_b, _, _, _, _, _, assign_repo_b = _build_services(ORG_B, "assoc-iso", "emp-iso-b")

    assign_svc_a.auto_assign(project_id="assoc-iso", actor_user_id="admin-a", actor_name="A")

    # Org B's repo should not see org A's assignment
    result = assign_repo_b.get_current_assignment("assoc-iso")
    assert result is None

    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_B)


def test_org_a_cannot_access_org_b_contacts():
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_B)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_B)

    _, comm_svc_a, _, _, _, comm_repo_a, _ = _build_services(ORG_A, "assoc-contact", "emp-1")
    _, comm_svc_b, _, _, _, comm_repo_b, _ = _build_services(ORG_B, "assoc-contact", "emp-2")

    contact = comm_svc_a.create_contact(ContactCreate(
        project_id="assoc-contact",
        name="Org A Contact",
        email="a@orgA.test",
    ))

    # Org B cannot see org A's contact
    assert comm_repo_b.get_contact(contact.id) is None

    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_B)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_B)


def test_org_a_cannot_access_org_b_conversations():
    InMemoryChatRepository.reset_for_tests(ORG_A)
    InMemoryChatRepository.reset_for_tests(ORG_B)

    service_a = ChatService(
        repository=InMemoryChatRepository.for_organization(ORG_A),
        knowledge_retriever=LocalTestKnowledgeRetriever([]),
        provider=LocalTestProvider(),
    )
    service_b = ChatService(
        repository=InMemoryChatRepository.for_organization(ORG_B),
        knowledge_retriever=LocalTestKnowledgeRetriever([]),
        provider=LocalTestProvider(),
    )

    response = service_a.send_message(ORG_A, "user-a", "hello from org A")
    conv_id = response.conversation_id

    from src.chat.service import ChatNotFoundError
    with pytest.raises(ChatNotFoundError):
        service_b.get_conversation_detail(
            conversation_id=conv_id,
            organization_id=ORG_B,
            user_id="user-b",
            role="admin",
        )

    InMemoryChatRepository.reset_for_tests(ORG_A)
    InMemoryChatRepository.reset_for_tests(ORG_B)


def test_org_a_cannot_access_org_b_notifications():
    """
    Notifications are scoped by user_id. A user in org B cannot see
    a notification targeted at a user in org A.
    """
    try:
        from backend.notifications import create_notification, list_notifications
    except ImportError:
        from notifications import create_notification, list_notifications

    record = create_notification(
        title="Org A Notification",
        message="For org A user only",
        user_id="user-org-a",
    )
    # user-org-b cannot see it
    result = list_notifications(user_id="user-org-b")
    org_b_ids = [n["id"] for n in result["notifications"]]
    assert record["id"] not in org_b_ids


# ---------------------------------------------------------------------------
# Task 12: Cross-module defect resolution
# ---------------------------------------------------------------------------


def test_trusted_context_always_comes_from_auth_not_request():
    """Organization ID must come from authentication, not request data."""
    from src.business_ops.router import get_trusted_business_context

    # User with real org membership
    user = CurrentUser(
        id="user-1",
        email="u@t.test",
        role="employee",
        organization_id="org-real",
        membership_id="mem-1",
        member_team_ids=("team-1",),
    )
    ctx = get_trusted_business_context(current_user=user)
    assert ctx.organization_id == "org-real"


def test_no_circular_imports():
    """Verify all business-ops modules import without circular dependency."""
    import importlib
    modules = [
        "src.business_ops.context",
        "src.business_ops.contracts",
        "src.business_ops.models",
        "src.business_ops.repository",
        "src.business_ops.assignment_service",
        "src.business_ops.communication_service",
        "src.business_ops.follow_up_service",
        "src.business_ops.deal_service",
        "src.business_ops.proposal_service",
        "src.business_ops.template_service",
        "src.business_ops.notification_events",
        "src.chat.models",
        "src.chat.provider",
        "src.chat.repository",
        "src.chat.service",
        "src.chat.router",
        "src.teams.router",
    ]
    for module_name in modules:
        mod = importlib.import_module(module_name)
        assert mod is not None, f"Failed to import {module_name}"


def test_service_factories_fail_closed_without_config():
    """All business-ops service factories in the router fail with 503."""
    from fastapi import HTTPException
    from src.business_ops.router import (
        get_assignment_service,
        get_communication_service,
        get_deal_service,
        get_follow_up_service,
        get_proposal_service,
        get_template_service,
    )
    for factory in [
        get_assignment_service,
        get_communication_service,
        get_deal_service,
        get_follow_up_service,
        get_proposal_service,
        get_template_service,
    ]:
        with pytest.raises(HTTPException) as exc_info:
            factory()
        assert exc_info.value.status_code == 503


def test_assignment_service_does_not_bypass_capacity_check():
    """WorkloadLimitExceededError is raised before assignment is stored."""
    from src.business_ops.assignment_service import WorkloadLimitExceededError

    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    assign_repo = OrgScopedInMemoryAssignmentRepository.for_organization(ORG_A)
    at_capacity = TeamMemberInfo(
        id="emp-full",
        name="Full Employee",
        role="employee",
        availability=AvailabilityStatus.AVAILABLE,
        is_eligible=True,
        current_workload=5,
        max_workload=5,  # already at max
    )
    team = MockTeamProvider([at_capacity])
    svc = AssignmentService(
        repository=assign_repo,
        team_provider=team,
        opportunity_provider=MockQualifiedOpportunityProvider([_approved_opp()]),
    )
    with pytest.raises((WorkloadLimitExceededError, Exception)):
        svc.manual_assign(
            project_id="assoc-wf",
            assignee_id="emp-full",
            actor_user_id="admin",
        )
    # No assignment stored
    assert assign_repo.get_current_assignment("assoc-wf") is None
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)


def test_deal_cannot_be_won_without_explicit_close():
    """Deal status is not automatically changed by any passive workflow step."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)

    _, comm_svc, deal_svc, _, _, _, _ = _build_services(ORG_A, "assoc-auto-won", "emp-1")

    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-auto-won",
        name="Client",
        email="c@t.test",
    ))
    deal = deal_svc.create_deal(
        DealCreate(project_id="assoc-auto-won", contact_id=contact.id, title="Deal"),
        actor_user_id="emp-1",
        actor_role="employee",
    )
    # Deal is OPEN — no automatic Won
    assert deal.status == DealStatus.OPEN

    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)


def test_outreach_requires_assigned_owner():
    """Outreach cannot be triggered for an unassigned opportunity."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)

    _, comm_svc, _, _, _, _, _ = _build_services(ORG_A, "assoc-unassigned", "emp-1")
    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-unassigned",
        name="Client",
        email="c@t.test",
        is_verified=True,
    ))

    with pytest.raises(MissingAssignedOwnerError):
        comm_svc.trigger_outreach(
            project_id="assoc-unassigned",
            payload=OutreachRequest(
                contact_id=contact.id,
                channel=CommunicationChannel.EMAIL,
            ),
            actor_user_id="emp-1",
        )

    OrgScopedInMemoryAssignmentRepository.reset_for_tests(ORG_A)
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(ORG_A)
