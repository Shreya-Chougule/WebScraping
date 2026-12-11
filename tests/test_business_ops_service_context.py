from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import CurrentUser, require_authenticated
from backend.src.business_ops.assignment_service import AssignmentService, OpportunityNotFoundError
from backend.src.business_ops.authorization import BusinessAuthorizationError
from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.models import (
    AvailabilityStatus,
    AssignmentMode,
    AssignmentRecord,
    AssignmentStatus,
    CommunicationChannel,
    ContactCreate,
    ConversationRecord,
    ConversationStatus,
    FollowUpCreate,
    FollowUpMode,
    MessageTemplateCreate,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
    TemplateType,
    DealCreate,
    ProposalCreate,
    DealCloseRequest,
    PricingApprovalRequest,
    PricingApprovalDecision,
    AutomationSettingsUpdate,
    CommunicationMode,
    CommunicationChannel,
    OutreachRequest,
    FollowUpCreate,
    FollowUpMode,
    InboundReplyRequest,
    ProposalActionRequest,
    ProposalVersionCreate,
    PricingRequest,
    PricingLineItemCreate,
    NegotiationCreate,
    CounterofferCreate,
    CounterofferActionRequest,
    DealStageUpdate,
    ProposalUpdate,
    NegotiationCreate,
)
from backend.src.business_ops.repository import (
    OrgScopedInMemoryAssignmentRepository,
    OrgScopedInMemoryCommunicationRepository,
)
from backend.src.business_ops.template_service import TemplateService
from backend.src.business_ops.communication_service import CommunicationService
from backend.src.business_ops.follow_up_service import FollowUpService
from backend.src.business_ops.contracts import MockPlatformCapabilityProvider
from backend.src.business_ops.runtime import build_scoped_business_operations
from backend.src.business_ops.notification_recipients import NotificationRecipientResolver
from backend.src.business_ops.deal_service import DealService
from backend.src.business_ops.proposal_service import ProposalAuthorizationError, ProposalService
from backend.src.business_ops.router import (
    business_ops_router,
    get_business_operations_runtime,
)


class ScopedOpportunityProvider:
    def __init__(self, context, opportunities):
        self.context = context
        self._opportunities = opportunities

    def get_opportunity(self, association_id):
        if self.context.organization_id != "org-a":
            return None
        return self._opportunities.get(str(association_id))


class ScopedTeamProvider:
    def __init__(self, context):
        self.context = context
        self.members = [
            TeamMemberInfo(
                id="employee-a",
                name="Employee A",
                role="employee",
                availability=AvailabilityStatus.AVAILABLE,
                is_eligible=True,
                current_workload=0,
                max_workload=3,
            )
        ]

    def list_members(self):
        return list(self.members)

    def get_member(self, user_id):
        return next((member for member in self.members if member.id == user_id), None)

    def adjust_workload(self, user_id, delta):
        return None


class ScopedKnowledgeProvider:
    def __init__(self, context):
        self.context = context

    def list_approved_knowledge(self):
        return []

    def get_company_profile_context(self):
        return {}


def context(role="admin", user_id="admin-a", organization_id="org-a"):
    return TrustedBusinessContext(
        user_id=user_id,
        organization_id=organization_id,
        membership_id=f"membership-{organization_id}-{user_id}",
        role=role,
        team_ids=frozenset({"team-a"}) if role == "team_manager" else frozenset(),
        member_team_ids=frozenset({"team-a"}) if role == "employee" else frozenset(),
        organization_team_ids=frozenset({"team-a"}) if role == "admin" else frozenset(),
    )


def opportunity():
    return QualifiedOpportunityInfo(
        opportunity_association_id="opp-a",
        title="Approved opportunity",
        qualifying_status="approved",
        is_qualified=True,
    )


def test_assignment_service_uses_trusted_actor_and_scoped_services():
    ctx = context()
    assignments = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    assignments.reset_for_tests("org-a")
    teams = ScopedTeamProvider(ctx)
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})
    service = AssignmentService(assignments, teams, opportunities, context=ctx)

    created = service.manual_assign("opp-a", "employee-a", actor_user_id="forged-actor")

    assert created.assigned_by == ctx.user_id
    assert service.get_history("opp-a").history[-1].actor_user_id == ctx.user_id


def test_assignment_service_dispatches_only_to_resolved_active_same_org_recipient():
    ctx = context()
    assignments = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    assignments.reset_for_tests("org-a")
    teams = ScopedTeamProvider(ctx)
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})

    class Directory:
        def get_recipient(self, organization_id, user_id):
            return {
                "organization_id": organization_id,
                "user_id": user_id,
                "status": "active",
                "role": "employee",
                "team_ids": ["team-a"],
                "capabilities": ["assignment_recipient"],
            }

        def list_recipients(self, organization_id):
            return []

    class Dispatcher:
        def __init__(self):
            self.events = []

        def create_notification(self, **event):
            self.events.append(event)

    dispatcher = Dispatcher()
    service = AssignmentService(
        assignments,
        teams,
        opportunities,
        context=ctx,
        recipient_resolver=NotificationRecipientResolver(Directory()),
        notification_dispatcher=dispatcher,
    )
    service.manual_assign("opp-a", "employee-a")
    assert len(dispatcher.events) == 1
    assert dispatcher.events[0]["organization_id"] == ctx.organization_id
    assert dispatcher.events[0]["recipient_user_id"] == "employee-a"


def test_assignment_service_rejects_viewer_mutation_and_cross_org_repository():
    viewer = context(role="viewer", user_id="viewer-a")
    repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    teams = ScopedTeamProvider(viewer)
    opps = ScopedOpportunityProvider(viewer, {"opp-a": opportunity()})
    service = AssignmentService(repo, teams, opps, context=viewer)
    with pytest.raises(BusinessAuthorizationError):
        service.manual_assign("opp-a", "employee-a")
    assert service.list_assignments().assignments == []

    other_org = context(organization_id="org-b")
    with pytest.raises(BusinessAuthorizationError):
        AssignmentService(repo, ScopedTeamProvider(other_org), ScopedOpportunityProvider(other_org, {}), context=other_org)


def test_template_service_uses_trusted_actor_and_denies_employee_mutation():
    ctx = context()
    repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-a")
    repo.reset_for_tests("org-a")
    knowledge = ScopedKnowledgeProvider(ctx)
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})
    service = TemplateService(repo, knowledge, opportunities, context=ctx)
    created = service.create_template(
        MessageTemplateCreate(
            name="Intro",
            template_type=TemplateType.INTRODUCTION,
            body_template="Hello {client_name}",
            is_active=True,
        ),
        actor_user_id="forged-actor",
    )
    assert created.created_by == ctx.user_id

    employee = context(role="employee", user_id="employee-a")
    employee_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-a")
    employee_service = TemplateService(
        employee_repo,
        ScopedKnowledgeProvider(employee),
        ScopedOpportunityProvider(employee, {"opp-a": opportunity()}),
        context=employee,
    )
    with pytest.raises(BusinessAuthorizationError):
        employee_service.create_template(
            MessageTemplateCreate(
                name="Unauthorized",
                template_type=TemplateType.INTRODUCTION,
                body_template="Hello {client_name}",
            )
        )


def test_communication_and_follow_up_services_share_trusted_tenant_and_actor():
    ctx = context()
    assignment_repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    assignment_repo.reset_for_tests("org-a")
    communication_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-a")
    communication_repo.reset_for_tests("org-a")
    teams = ScopedTeamProvider(ctx)
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})
    AssignmentService(assignment_repo, teams, opportunities, context=ctx).manual_assign(
        "opp-a", "employee-a"
    )
    template_service = TemplateService(
        communication_repo, ScopedKnowledgeProvider(ctx), opportunities, context=ctx
    )
    communication = CommunicationService(
        communication_repo,
        assignment_repo,
        opportunities,
        MockPlatformCapabilityProvider(),
        template_service,
        team_provider=teams,
        context=ctx,
    )
    follow_ups = FollowUpService(
        communication_repo, communication, opportunities, context=ctx
    )

    contact = communication.create_contact(
        ContactCreate(project_id="opp-a", name="Client", is_verified=True)
    )
    now = datetime.now(timezone.utc)
    communication_repo.create_conversation(
        ConversationRecord(
            id="conversation-a",
            project_id="opp-a",
            contact_id=contact.id,
            owner_user_id="employee-a",
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.AWAITING_REPLY,
            initial_outreach_sent=True,
            last_outbound_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    created = follow_ups.create_follow_up(
        FollowUpCreate(
            project_id="opp-a",
            contact_id=contact.id,
            due_at=now,
            mode=FollowUpMode.MANUAL,
            channel=CommunicationChannel.EMAIL,
            body="Synthetic follow-up",
        ),
        actor_user_id="forged-actor",
    )
    assert created.history[0].actor_user_id == ctx.user_id
    cancelled = follow_ups.cancel_follow_up(created.id, actor_user_id="forged-actor")
    assert cancelled.history[-1].actor_user_id == ctx.user_id


def test_employee_cannot_work_another_employees_opportunity():
    admin = context()
    assignment_repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    assignment_repo.reset_for_tests("org-a")
    communication_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-a")
    communication_repo.reset_for_tests("org-a")
    admin_opportunities = ScopedOpportunityProvider(admin, {"opp-a": opportunity()})
    AssignmentService(assignment_repo, ScopedTeamProvider(admin), admin_opportunities, context=admin).manual_assign(
        "opp-a", "employee-a"
    )

    employee = context(role="employee", user_id="employee-b")
    opportunities = ScopedOpportunityProvider(employee, {"opp-a": opportunity()})
    template = TemplateService(
        communication_repo, ScopedKnowledgeProvider(employee), opportunities, context=employee
    )
    communication = CommunicationService(
        communication_repo, assignment_repo, opportunities,
        MockPlatformCapabilityProvider(), template,
        team_provider=ScopedTeamProvider(employee), context=employee,
    )
    with pytest.raises(BusinessAuthorizationError):
        communication.create_contact(ContactCreate(project_id="opp-a", name="Client"))


def test_team_manager_cannot_reassign_unmanaged_owner_record():
    manager = context(role="team_manager", user_id="manager-a")
    repository = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    repository.reset_for_tests("org-a")
    now = datetime.now(timezone.utc)
    repository.transition_current_assignment(
        project_id="opp-a",
        new_record=AssignmentRecord(
            id="assignment-unmanaged",
            project_id="opp-a",
            assigned_to="employee-outside-team",
            assignment_mode=AssignmentMode.MANUAL,
            status=AssignmentStatus.ACTIVE,
            assigned_at=now,
        ),
    )
    service = AssignmentService(
        repository,
        ScopedTeamProvider(manager),
        ScopedOpportunityProvider(manager, {"opp-a": opportunity()}),
        context=manager,
    )
    with pytest.raises(BusinessAuthorizationError):
        service.reassign("opp-a", "employee-a", actor_user_id="forged-actor")


def test_overlapping_opportunity_identifier_does_not_cross_organization():
    org_a = context()
    repo_a = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    repo_a.reset_for_tests("org-a")
    AssignmentService(
        repo_a,
        ScopedTeamProvider(org_a),
        ScopedOpportunityProvider(org_a, {"opp-a": opportunity()}),
        context=org_a,
    ).manual_assign("opp-a", "employee-a")

    org_b = context(user_id="admin-b", organization_id="org-b")
    repo_b = OrgScopedInMemoryAssignmentRepository.for_organization("org-b")
    repo_b.reset_for_tests("org-b")
    service_b = AssignmentService(
        repo_b,
        ScopedTeamProvider(org_b),
        ScopedOpportunityProvider(org_b, {}),
        context=org_b,
    )
    with pytest.raises(OpportunityNotFoundError):
        service_b.get_history("opp-a")


def test_follow_up_rejects_mismatched_scoped_repository():
    ctx = context()
    assignments = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    communication_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-a")
    other_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-b")
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})
    template = TemplateService(communication_repo, ScopedKnowledgeProvider(ctx), opportunities, context=ctx)
    communication = CommunicationService(
        communication_repo, assignments, opportunities, MockPlatformCapabilityProvider(), template,
        team_provider=ScopedTeamProvider(ctx), context=ctx,
    )
    with pytest.raises(BusinessAuthorizationError):
        FollowUpService(other_repo, communication, opportunities, context=ctx)


def test_runtime_builds_scoped_core_service_group_with_shared_repository():
    ctx = context()
    assignment_repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    communication_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-a")
    teams = ScopedTeamProvider(ctx)
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})
    template = TemplateService(
        communication_repo, ScopedKnowledgeProvider(ctx), opportunities, context=ctx
    )

    def build(_ctx):
        return AssignmentService(assignment_repo, teams, opportunities, context=_ctx)

    communication_instances = {}

    def build_communication(_ctx):
        if "service" not in communication_instances:
            communication_instances["service"] = CommunicationService(
            communication_repo, assignment_repo, opportunities,
            MockPlatformCapabilityProvider(), template,
            team_provider=teams, context=_ctx,
            )
        return communication_instances["service"]

    def build_follow_up(_ctx):
        communication = build_communication(_ctx)
        return FollowUpService(communication_repo, communication, opportunities, context=_ctx)

    operations = build_scoped_business_operations(
        context=ctx,
        factories={
            "assignment": build,
            "communication": build_communication,
            "follow_up": build_follow_up,
            "template": lambda _ctx: template,
        },
    )
    assert operations.service("assignment").context is ctx
    assert operations.service("communication").repository is operations.service("follow_up").repository


def _build_six_service_runtime(ctx=None, *, capability=True, create_records=True):
    ctx = ctx or context()
    assignments = OrgScopedInMemoryAssignmentRepository.for_organization(ctx.organization_id)
    communication_repo = OrgScopedInMemoryCommunicationRepository.for_organization(ctx.organization_id)
    assignments.reset_for_tests(ctx.organization_id)
    communication_repo.reset_for_tests(ctx.organization_id)
    teams = ScopedTeamProvider(ctx)
    opportunities = ScopedOpportunityProvider(ctx, {"opp-a": opportunity()})
    knowledge = ScopedKnowledgeProvider(ctx)
    class EmptyNotificationDirectory:
        def get_recipient(self, organization_id, user_id):
            return None
        def list_recipients(self, organization_id):
            return []
    class NotificationDispatcher:
        def __init__(self):
            self.events = []
        def create_notification(self, **event):
            self.events.append(event)
    recipient_resolver = NotificationRecipientResolver(EmptyNotificationDirectory())
    notification_dispatcher = NotificationDispatcher()
    template = TemplateService(communication_repo, knowledge, opportunities, teams, context=ctx)
    assignment = AssignmentService(
        assignments, teams, opportunities, context=ctx,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )
    assignment.manual_assign("opp-a", "employee-a")
    communication = CommunicationService(
        communication_repo, assignments, opportunities, MockPlatformCapabilityProvider(),
        template, team_provider=teams, context=ctx,
    )
    follow_up = FollowUpService(
        communication_repo, communication, opportunities, context=ctx,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )
    deal = DealService(
        communication_repo, opportunities, teams, context=ctx,
        assignment_repository=assignments,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )

    class PricingCapabilities:
        def permits(self, *, context, capability):
            return capability == "review_pricing" and capability_enabled

    capability_enabled = capability
    proposal = ProposalService(
        communication_repo, deal, context=ctx,
        pricing_capability_resolver=PricingCapabilities(),
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )

    def factories(_ctx):
        return {
            "assignment": lambda __ctx: assignment,
            "communication": lambda __ctx: communication,
            "follow_up": lambda __ctx: follow_up,
            "template": lambda __ctx: template,
            "deal": lambda __ctx: deal,
            "proposal": lambda __ctx: proposal,
        }

    runtime = build_scoped_business_operations(context=ctx, factories=factories(ctx))
    contact = communication.create_contact(ContactCreate(
        project_id="opp-a", name="Synthetic Client", email="client@example.test",
        is_verified=True,
    ))
    deal_record = None
    proposal_record = None
    if create_records:
        deal_record = deal.create_deal(
            DealCreate(project_id="opp-a", contact_id=contact.id, title="Scoped Deal"),
            actor_user_id="forged-actor", actor_role="viewer",
        )
        proposal_record = proposal.create_proposal(
            ProposalCreate(deal_id=deal_record.id, title="Scoped Proposal"),
            actor_user_id="forged-actor", actor_role="viewer",
        )
    return runtime, assignments, communication_repo, teams, opportunities, contact, deal_record, proposal_record, notification_dispatcher


def test_six_service_runtime_executes_assignment_communication_deal_and_proposal_with_trusted_actor():
    ctx = context()
    runtime, _, _, _, _, contact, deal, proposal, dispatcher = _build_six_service_runtime(ctx)
    assert set(runtime.services) == {"assignment", "communication", "follow_up", "template", "deal", "proposal"}
    assert deal.owner_user_id == "employee-a"
    assert deal.created_by == ctx.user_id
    assert proposal.created_by == ctx.user_id
    assert runtime.service("proposal").deal_service is runtime.service("deal")
    assert runtime.service("deal").repository.get_contact(contact.id) is not None
    assert dispatcher.events == []


def test_context_bound_deal_methods_ignore_caller_role_and_deny_unowned_employee():
    ctx = context()
    runtime, assignments, repository, teams, opportunities, _, deal, _, _ = _build_six_service_runtime(ctx)
    employee = context(role="employee", user_id="employee-b")
    employee_team = ScopedTeamProvider(employee)
    employee_opportunities = ScopedOpportunityProvider(employee, {"opp-a": opportunity()})
    service = DealService(
        repository, employee_opportunities, employee_team, context=employee,
        assignment_repository=assignments,
    )
    with pytest.raises(BusinessAuthorizationError):
        service.close_deal(
            deal.id,
            DealCloseRequest(stage="WON", reason="spoof"),
            context=ctx,
        )
    assert runtime.service("deal").get_deal(deal.id).status.value == "open"


def test_context_bound_deal_rejects_viewer_and_team_manager_outside_verified_team():
    ctx = context()
    _, assignments, repository, _, _, _, deal, _, _ = _build_six_service_runtime(ctx)
    viewer = context(role="viewer", user_id="viewer-a")
    viewer_service = DealService(
        repository, ScopedOpportunityProvider(viewer, {"opp-a": opportunity()}),
        ScopedTeamProvider(viewer), context=viewer, assignment_repository=assignments,
    )
    with pytest.raises(BusinessAuthorizationError):
        viewer_service.get_deal(deal.id)

    manager = context(role="team_manager", user_id="manager-a")
    manager_service = DealService(
        repository, ScopedOpportunityProvider(manager, {"opp-a": opportunity()}),
        ScopedTeamProvider(manager), context=manager, assignment_repository=assignments,
    )
    # The assigned employee appears in the manager's team scope, but the
    # current AssignmentRecord contains no opportunity-to-team ownership key.
    with pytest.raises(BusinessAuthorizationError, match="managed-team scope"):
        manager_service.get_deal(deal.id)

    current = assignments.get_current_assignment("opp-a")
    assignments.transition_current_assignment(
        project_id="opp-a",
        new_record=current.model_copy(update={"id": "assignment-outsider", "assigned_to": "outside-team", "collaborator_ids": []}),
        close_status=AssignmentStatus.RELEASED,
    )
    manager_service = DealService(
        repository, ScopedOpportunityProvider(manager, {"opp-a": opportunity()}),
        ScopedTeamProvider(manager), context=manager, assignment_repository=assignments,
    )
    with pytest.raises(BusinessAuthorizationError):
        manager_service.get_deal(deal.id)


def test_deal_collaborator_read_does_not_grant_proposal_or_commercial_mutation_authority():
    admin = context()
    _, assignments, repository, _, _, _, deal, proposal, _ = _build_six_service_runtime(admin)
    assignments.add_collaborator("opp-a", "employee-b", added_by=admin.user_id)
    collaborator = context(role="employee", user_id="employee-b")
    collaborator_deal = DealService(
        repository, ScopedOpportunityProvider(collaborator, {"opp-a": opportunity()}),
        ScopedTeamProvider(collaborator), context=collaborator,
        assignment_repository=assignments,
    )
    collaborator_proposals = ProposalService(
        repository, collaborator_deal, context=collaborator,
    )
    assert collaborator_proposals.get_proposal(proposal.id).id == proposal.id
    with pytest.raises(BusinessAuthorizationError):
        collaborator_proposals.update_proposal(
            proposal.id, ProposalUpdate(title="forged commercial change"), actor_role="admin"
        )
    with pytest.raises(BusinessAuthorizationError):
        collaborator_proposals.create_negotiation(
            proposal.id, NegotiationCreate(feedback="unapproved"), actor_role="admin"
        )


def test_proposal_pricing_requires_explicit_capability_and_prevents_self_approval():
    ctx = context()
    runtime, assignments, repository, _, opportunities, _, deal, proposal, dispatcher = _build_six_service_runtime(ctx, capability=True)
    proposal_service = runtime.service("proposal")
    approval = proposal_service.submit_pricing_approval(
        proposal.id,
        PricingApprovalRequest(),
        actor_user_id="forged-requester", actor_role="viewer",
    )
    assert approval.requested_by == ctx.user_id
    with pytest.raises(BusinessAuthorizationError):
        proposal_service.approve_pricing(
            proposal.id,
            PricingApprovalDecision(),
            actor_user_id="forged-reviewer", actor_role="viewer",
        )

    reviewer = context(user_id="reviewer-a")
    reviewer_deal = DealService(
        repository, ScopedOpportunityProvider(reviewer, {"opp-a": opportunity()}),
        ScopedTeamProvider(reviewer), context=reviewer, assignment_repository=assignments,
    )
    denied_reviewer_proposal = ProposalService(
        repository, reviewer_deal, context=reviewer,
        pricing_capability_resolver=type("Denied", (), {"permits": lambda self, **kw: False})(),
    )
    with pytest.raises(BusinessAuthorizationError):
        denied_reviewer_proposal.approve_pricing(proposal.id, PricingApprovalDecision())
    reviewer_proposal = ProposalService(
        repository, reviewer_deal, context=reviewer,
        pricing_capability_resolver=type("Allowed", (), {"permits": lambda self, **kw: True})(),
    )
    approved = reviewer_proposal.approve_pricing(
        proposal.id, PricingApprovalDecision(),
        actor_user_id="forged", actor_role="viewer",
    )
    assert approved.status.value == "APPROVED"
    assert approved.approver_id == reviewer.user_id


def test_only_admin_can_mark_persisted_proposal_ready_for_sharing():
    admin_ctx = context()
    runtime, assignments, repository, _, _, _, _, proposal, _ = _build_six_service_runtime(admin_ctx)
    employee_ctx = context(role="employee", user_id="employee-a")
    employee_deal = DealService(
        repository, ScopedOpportunityProvider(employee_ctx, {"opp-a": opportunity()}),
        ScopedTeamProvider(employee_ctx), context=employee_ctx,
        assignment_repository=assignments,
    )
    employee_proposals = ProposalService(
        repository, employee_deal, context=employee_ctx,
    )
    with pytest.raises(ProposalAuthorizationError, match="organization Admin"):
        employee_proposals.mark_ready(proposal.id, ProposalActionRequest())


def test_six_service_synthetic_workflow_keeps_reply_pricing_and_deal_transitions_separate():
    ctx = context()
    runtime, assignments, repository, teams, opportunities, contact, _, _, dispatcher = _build_six_service_runtime(
        ctx, create_records=False
    )
    communication = runtime.service("communication")
    follow_up = runtime.service("follow_up")
    deal_service = runtime.service("deal")
    proposal_service = runtime.service("proposal")

    communication.update_automation_settings(AutomationSettingsUpdate(
        communication_mode=CommunicationMode.AUTOMATIC,
        automatic_sending_enabled=True,
        global_paused=False,
    ))
    outbound = communication.trigger_outreach(
        "opp-a",
        OutreachRequest(
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            body="Synthetic manual-confirmation test message.",
            # This test exercises the confirmed-outbound follow-up lifecycle.
            # The service records a synthetic manual confirmation; no provider
            # is called and no external communication is sent.
            mark_manual_sent=True,
            idempotency_key="synthetic-workflow-outbound",
        ),
    )
    assert outbound.message.delivery_status.value == "manual_sent"
    assert outbound.conversation.last_outbound_at is not None

    scheduled = follow_up.create_follow_up(FollowUpCreate(
        project_id="opp-a", contact_id=contact.id,
        mode=FollowUpMode.MANUAL, channel=CommunicationChannel.EMAIL,
        body="Synthetic follow-up", idempotency_key="synthetic-follow-up",
    ), actor_user_id="forged")
    assert scheduled.history[0].actor_user_id == ctx.user_id
    inbound = communication.record_inbound_reply(
        outbound.conversation.id,
        InboundReplyRequest(body="Thanks, we will review."),
        actor_user_id="forged",
    )
    assert inbound.conversation.status.value == "replied"
    assert follow_up.repository.get_follow_up(scheduled.id).status.value == "cancelled"

    deal = deal_service.create_deal(
        DealCreate(project_id="opp-a", contact_id=contact.id, title="Workflow deal"),
        actor_user_id="forged", actor_role="viewer",
    )
    deal_service.transition_stage(deal.id, DealStageUpdate(stage="CONTACTED"), actor_role="viewer")
    deal_service.transition_stage(deal.id, DealStageUpdate(stage="INTERESTED"), actor_role="viewer")
    proposal = proposal_service.create_proposal(
        ProposalCreate(deal_id=deal.id, title="Workflow proposal"), actor_role="viewer"
    )
    version = proposal_service.create_version(
        proposal.id, ProposalVersionCreate(revision_reason="Reviewed scope"), actor_user_id="forged"
    )
    assert version.created_by == ctx.user_id
    proposal_service.put_pricing(
        proposal.id,
        PricingRequest(line_items=[PricingLineItemCreate(item_name="Delivery", quantity="1", unit_price="100")]),
        actor_role="viewer",
    )
    approval = proposal_service.submit_pricing_approval(
        proposal.id, PricingApprovalRequest(), actor_role="viewer"
    )

    reviewer = context(user_id="pricing-reviewer")
    reviewer_deal = DealService(
        repository, ScopedOpportunityProvider(reviewer, {"opp-a": opportunity()}),
        ScopedTeamProvider(reviewer), context=reviewer, assignment_repository=assignments,
    )
    reviewer_proposal = ProposalService(
        repository, reviewer_deal, context=reviewer,
        pricing_capability_resolver=type("Allowed", (), {"permits": lambda self, **kw: True})(),
    )
    decided = reviewer_proposal.approve_pricing(proposal.id, PricingApprovalDecision())
    assert decided.requested_by == ctx.user_id
    assert decided.approver_id == reviewer.user_id
    assert proposal_service.submit_approval(proposal.id, ProposalActionRequest()).status.value == "PENDING_APPROVAL"
    approved_proposal = reviewer_proposal.approve_proposal(proposal.id, ProposalActionRequest())
    assert approved_proposal.approved_by == reviewer.user_id
    proposal_service.mark_ready(proposal.id, ProposalActionRequest())
    proposal_service.record_sharing(proposal.id, ProposalActionRequest())
    negotiation = proposal_service.create_negotiation(
        proposal.id, NegotiationCreate(feedback="Synthetic client feedback"), actor_user_id="forged"
    )
    counteroffer = proposal_service.create_counteroffer(
        negotiation.id,
        CounterofferCreate(original_amount="100", counteroffer_amount="95", submitted_by_party="client"),
        actor_user_id="forged",
    )
    with pytest.raises(BusinessAuthorizationError, match="independent pricing reviewer"):
        proposal_service.accept_counteroffer(counteroffer.id, CounterofferActionRequest(), actor_user_id="forged")
    reviewer_proposal.accept_counteroffer(counteroffer.id, CounterofferActionRequest())
    accepted = proposal_service.accept_proposal(proposal.id, ProposalActionRequest(), context=ctx)
    assert accepted.status.value == "ACCEPTED"
    assert deal_service.get_deal(deal.id).status.value == "open"
    closed = deal_service.close_deal(
        deal.id, DealCloseRequest(stage="WON", reason="Explicit human decision"), context=ctx
    )
    assert closed.status.value == "won"
    assert closed.created_by == ctx.user_id
    assert repository.list_deal_stage_history(deal.id)[-1].changed_by == ctx.user_id
    assert proposal_service.list_audit(proposal.id)
    assert dispatcher.events == []


def test_business_operations_router_uses_a_context_bound_scoped_runtime():
    ctx = context()
    runtime, *_ = _build_six_service_runtime(ctx, create_records=False)
    current_user = CurrentUser(
        id=ctx.user_id,
        email="admin@example.test",
        role=ctx.role,
        organization_id=ctx.organization_id,
        membership_id=ctx.membership_id,
        team_ids=tuple(ctx.team_ids),
        member_team_ids=tuple(ctx.member_team_ids),
        organization_team_ids=tuple(ctx.organization_team_ids),
    )
    app = FastAPI()
    app.include_router(business_ops_router)
    app.dependency_overrides[require_authenticated] = lambda: current_user
    app.dependency_overrides[get_business_operations_runtime] = lambda: runtime
    client = TestClient(app)

    response = client.get("/assignments", params={"project_id": "opp-a"})

    assert response.status_code == 200
    assert response.json()["total"] >= 1


def test_business_operations_router_fails_closed_without_runtime():
    ctx = context()
    current_user = CurrentUser(
        id=ctx.user_id,
        email="admin@example.test",
        role=ctx.role,
        organization_id=ctx.organization_id,
        membership_id=ctx.membership_id,
        team_ids=tuple(ctx.team_ids),
        member_team_ids=tuple(ctx.member_team_ids),
        organization_team_ids=tuple(ctx.organization_team_ids),
    )
    app = FastAPI()
    app.include_router(business_ops_router)
    app.dependency_overrides[require_authenticated] = lambda: current_user

    response = TestClient(app).get("/assignments")

    assert response.status_code == 503
    assert "tenant authorization" in response.json()["detail"]
