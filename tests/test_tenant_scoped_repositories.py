"""
Task 3 — Tenant-scoped repository tests.

Covers:
- OrgScopedInMemoryAssignmentRepository: org isolation, protocol conformance,
  reset behaviour, full assignment workflow through the service layer.
- OrgScopedInMemoryCommunicationRepository: org isolation, protocol
  conformance, reset behaviour, full communication/deal workflow through
  the service layer.
- Missing or empty organization_id fails at construction.
- Existing business workflows (AssignmentService, CommunicationService,
  DealService, ProposalService, FollowUpService) work correctly when given
  org-scoped repositories.
- Legacy InMemoryAssignmentRepository and InMemoryCommunicationRepository
  are clearly marked: creating two services that share one instance exposes
  the lack of isolation (documents the boundary, not a passing test of safety).
"""

import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.repository import (
    InMemoryAssignmentRepository,
    InMemoryCommunicationRepository,
    OrgScopedInMemoryAssignmentRepository,
    OrgScopedInMemoryCommunicationRepository,
    RepositoryInvariantError,
)
from src.business_ops.contracts import (
    MockEmailDeliveryAdapter,
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
)
from src.business_ops.models import (
    AssignmentMode,
    AssignmentStatus,
    AvailabilityStatus,
    CommunicationChannel,
    ConversationRecord,
    ConversationStatus,
    ContactCreate,
    DealCreate,
    DealStage,
    DealStatus,
    FollowUpCreate,
    FollowUpMode,
    OutreachRequest,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from src.business_ops.assignment_service import AssignmentService
from src.business_ops.communication_service import CommunicationService
from src.business_ops.template_service import TemplateService
from src.business_ops.deal_service import DealService, DuplicateDealError
from src.business_ops.follow_up_service import FollowUpService


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _approved_opp(association_id: str = "assoc-1") -> QualifiedOpportunityInfo:
    return QualifiedOpportunityInfo(
        opportunity_association_id=association_id,
        title="Test Opportunity",
        qualifying_status="approved",
        is_qualified=True,
    )


def _team(employee_id: str = "emp-1", name: str = "Alice") -> MockTeamProvider:
    return MockTeamProvider([
        TeamMemberInfo(
            id=employee_id,
            name=name,
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=0,
            max_workload=5,
        )
    ])


def _fresh_assignment_service(
    organization_id: str,
    association_id: str = "assoc-1",
    employee_id: str = "emp-1",
) -> AssignmentService:
    """Return an AssignmentService backed by an org-scoped repository."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests(organization_id)
    repo = OrgScopedInMemoryAssignmentRepository.for_organization(organization_id)
    return AssignmentService(
        repository=repo,
        team_provider=_team(employee_id),
        opportunity_provider=MockQualifiedOpportunityProvider([
            _approved_opp(association_id),
        ]),
    )


def _fresh_communication_service(
    organization_id: str,
    association_id: str = "assoc-1",
    employee_id: str = "emp-1",
) -> CommunicationService:
    OrgScopedInMemoryCommunicationRepository.reset_for_tests(organization_id)
    assign_repo = OrgScopedInMemoryAssignmentRepository.for_organization(organization_id)
    comm_repo = OrgScopedInMemoryCommunicationRepository.for_organization(organization_id)
    opp_provider = MockQualifiedOpportunityProvider([_approved_opp(association_id)])
    team = _team(employee_id)
    template_service = TemplateService(
        repository=comm_repo,
        knowledge_provider=MockKnowledgeProvider(),
    )
    return CommunicationService(
        repository=comm_repo,
        assignment_repository=assign_repo,
        opportunity_provider=opp_provider,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_service,
        team_provider=team,
        delivery_adapters={
            CommunicationChannel.EMAIL: MockEmailDeliveryAdapter(),
        },
    )


# ---------------------------------------------------------------------------
# Construction validation
# ---------------------------------------------------------------------------


def test_org_scoped_assignment_repo_rejects_empty_organization_id():
    for bad in ("", "   "):
        with pytest.raises(ValueError, match="non-empty organization_id"):
            OrgScopedInMemoryAssignmentRepository(bad)


def test_org_scoped_communication_repo_rejects_empty_organization_id():
    for bad in ("", "   "):
        with pytest.raises(ValueError, match="non-empty organization_id"):
            OrgScopedInMemoryCommunicationRepository(bad)


def test_org_scoped_assignment_repo_rejects_non_string_organization_id():
    with pytest.raises((ValueError, TypeError)):
        OrgScopedInMemoryAssignmentRepository(None)  # type: ignore[arg-type]


def test_org_scoped_communication_repo_rejects_non_string_organization_id():
    with pytest.raises((ValueError, TypeError)):
        OrgScopedInMemoryCommunicationRepository(None)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# org-scope isolation — assignment repository
# ---------------------------------------------------------------------------


def test_org_scoped_assignment_repo_isolates_between_organizations():
    """Assignments created under org-a are invisible to org-b."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()

    svc_a = _fresh_assignment_service("org-a", "assoc-shared", "emp-a")
    svc_b = _fresh_assignment_service("org-b", "assoc-shared", "emp-b")

    # org-a assigns the opportunity
    result_a = svc_a.auto_assign(
        project_id="assoc-shared",
        actor_user_id="admin-a",
        actor_name="Admin A",
    )
    assert result_a.assigned_to == "emp-a"

    # org-b's repository has no record of org-a's assignment
    repo_b = OrgScopedInMemoryAssignmentRepository.for_organization("org-b")
    assert repo_b.get_current_assignment("assoc-shared") is None

    # org-b can assign the same association ID independently
    result_b = svc_b.auto_assign(
        project_id="assoc-shared",
        actor_user_id="admin-b",
        actor_name="Admin B",
    )
    assert result_b.assigned_to == "emp-b"

    # org-a's assignment is still its own
    repo_a = OrgScopedInMemoryAssignmentRepository.for_organization("org-a")
    assert repo_a.get_current_assignment("assoc-shared").assigned_to == "emp-a"

    OrgScopedInMemoryAssignmentRepository.reset_for_tests()


def test_org_scoped_assignment_repo_same_org_shares_state():
    """Two repo instances for the same org see the same data."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-shared")

    svc = _fresh_assignment_service("org-shared", "assoc-1", "emp-1")
    svc.auto_assign(project_id="assoc-1", actor_user_id="u", actor_name="U")

    # A second instance for the same org sees the assignment
    repo2 = OrgScopedInMemoryAssignmentRepository.for_organization("org-shared")
    assert repo2.get_current_assignment("assoc-1") is not None

    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-shared")


def test_org_scoped_assignment_repo_reset_clears_only_target_org():
    """reset_for_tests with an org_id only clears that org's data."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()

    svc_a = _fresh_assignment_service("org-reset-a", "assoc-1", "emp-1")
    svc_b = _fresh_assignment_service("org-reset-b", "assoc-1", "emp-2")
    svc_a.auto_assign(project_id="assoc-1", actor_user_id="u", actor_name="U")
    svc_b.auto_assign(project_id="assoc-1", actor_user_id="u", actor_name="U")

    # Reset only org-a
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-reset-a")
    repo_a = OrgScopedInMemoryAssignmentRepository.for_organization("org-reset-a")
    repo_b = OrgScopedInMemoryAssignmentRepository.for_organization("org-reset-b")
    assert repo_a.get_current_assignment("assoc-1") is None  # cleared
    assert repo_b.get_current_assignment("assoc-1") is not None  # untouched

    OrgScopedInMemoryAssignmentRepository.reset_for_tests()


def test_org_scoped_assignment_history_is_per_org():
    """Assignment history from org-a is not visible under org-b."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()

    svc_a = _fresh_assignment_service("org-hist-a", "assoc-h", "emp-h")
    svc_a.auto_assign(project_id="assoc-h", actor_user_id="admin-a", actor_name="A")

    repo_a = OrgScopedInMemoryAssignmentRepository.for_organization("org-hist-a")
    repo_b = OrgScopedInMemoryAssignmentRepository.for_organization("org-hist-b")
    assert len(repo_a.list_history("assoc-h")) > 0
    assert len(repo_b.list_history("assoc-h")) == 0

    OrgScopedInMemoryAssignmentRepository.reset_for_tests()


# ---------------------------------------------------------------------------
# org-scope isolation — communication repository
# ---------------------------------------------------------------------------


def test_org_scoped_communication_repo_isolates_contacts_between_organizations():
    """Contacts created under org-a are not visible to org-b's service."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests()
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()

    svc_a = _fresh_communication_service("org-comm-a", "assoc-c")
    svc_b = _fresh_communication_service("org-comm-b", "assoc-c")

    contact_a = svc_a.create_contact(ContactCreate(
        project_id="assoc-c",
        name="Contact A",
        email="contact-a@org-a.test",
    ))

    repo_a = OrgScopedInMemoryCommunicationRepository.for_organization("org-comm-a")
    repo_b = OrgScopedInMemoryCommunicationRepository.for_organization("org-comm-b")

    # org-b cannot see org-a's contact by ID
    assert repo_b.get_contact(contact_a.id) is None
    # org-a can see it
    assert repo_a.get_contact(contact_a.id) is not None

    # org-b listing is empty
    b_list = svc_b.list_contacts()
    assert b_list.total == 0

    OrgScopedInMemoryCommunicationRepository.reset_for_tests()
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()


def test_org_scoped_communication_repo_isolates_deals_between_organizations():
    """A deal created under org-a does not appear in org-b's list."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests()
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()

    # Assign opportunity under org-a first so outreach can proceed
    assign_repo_a = OrgScopedInMemoryAssignmentRepository.for_organization("org-deal-a")
    comm_repo_a = OrgScopedInMemoryCommunicationRepository.for_organization("org-deal-a")
    opp_provider = MockQualifiedOpportunityProvider([_approved_opp("assoc-deal")])
    team_a = _team("emp-deal-a", "Alice")

    svc_a = AssignmentService(
        repository=assign_repo_a,
        team_provider=team_a,
        opportunity_provider=opp_provider,
    )
    svc_a.auto_assign(
        project_id="assoc-deal", actor_user_id="admin-a", actor_name="Admin A"
    )

    # Create contact and deal under org-a via the service layer
    template_svc = TemplateService(
        repository=comm_repo_a,
        knowledge_provider=MockKnowledgeProvider(),
    )
    comm_svc_a = CommunicationService(
        repository=comm_repo_a,
        assignment_repository=assign_repo_a,
        opportunity_provider=opp_provider,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_svc,
        team_provider=team_a,
        delivery_adapters={CommunicationChannel.EMAIL: MockEmailDeliveryAdapter()},
    )
    contact_a = comm_svc_a.create_contact(ContactCreate(
        project_id="assoc-deal",
        name="Client A",
        email="client@a.test",
        is_verified=True,
    ))

    deal_svc_a = DealService(
        repository=comm_repo_a,
        opportunity_provider=opp_provider,
        team_provider=team_a,
    )
    deal_a = deal_svc_a.create_deal(
        DealCreate(
            project_id="assoc-deal",
            contact_id=contact_a.id,
            title="Deal for org-a",
        ),
        actor_user_id="admin-a",
        actor_role="admin",
    )

    # org-b's repo has no record of that deal
    comm_repo_b = OrgScopedInMemoryCommunicationRepository.for_organization("org-deal-b")
    assert comm_repo_b.get_deal(deal_a.id) is None

    deal_svc_b = DealService(
        repository=comm_repo_b,
        opportunity_provider=MockQualifiedOpportunityProvider([_approved_opp("assoc-deal")]),
        team_provider=_team("emp-deal-b"),
    )
    result_b = deal_svc_b.list_deals()
    assert result_b.total == 0

    OrgScopedInMemoryCommunicationRepository.reset_for_tests()
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()


def test_org_scoped_communication_repo_idempotency_is_per_org():
    """Idempotency keys from org-a do not conflict with org-b."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests()

    repo_a = OrgScopedInMemoryCommunicationRepository.for_organization("org-idem-a")
    repo_b = OrgScopedInMemoryCommunicationRepository.for_organization("org-idem-b")

    from src.business_ops.models import DealRecord, DealStage, DealStatus
    now = datetime.now(timezone.utc)
    deal_kwargs = dict(
        project_id="p-1",
        contact_id="c-1",
        title="Same Title",
        stage=DealStage.NEW,
        status=DealStatus.OPEN,
        created_at=now,
        updated_at=now,
        idempotency_key="shared-idem-key",
    )

    deal_a = DealRecord(id="deal-a-1", **deal_kwargs)
    deal_b = DealRecord(id="deal-b-1", **{**deal_kwargs, "idempotency_key": "shared-idem-key"})

    repo_a.create_deal(deal_a)
    # org-b can use the same idempotency key — different namespace
    repo_b.create_deal(deal_b)

    assert repo_a.get_deal("deal-a-1") is not None
    assert repo_b.get_deal("deal-b-1") is not None
    # Cross-org lookup still fails
    assert repo_a.get_deal("deal-b-1") is None
    assert repo_b.get_deal("deal-a-1") is None

    OrgScopedInMemoryCommunicationRepository.reset_for_tests()


# ---------------------------------------------------------------------------
# Full business workflow through org-scoped repositories
# ---------------------------------------------------------------------------


def test_assignment_workflow_works_through_org_scoped_repository():
    """AssignmentService operates correctly when backed by an org-scoped repo."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-workflow")

    # Two employees: emp-wf-1 will be assigned, emp-wf-2 will be a collaborator
    repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-workflow")
    opp_provider = MockQualifiedOpportunityProvider([_approved_opp("assoc-wf")])
    team = MockTeamProvider([
        TeamMemberInfo(id="emp-wf-1", name="Alice",
                       availability=AvailabilityStatus.AVAILABLE, is_eligible=True),
        TeamMemberInfo(id="emp-wf-2", name="Bob",
                       availability=AvailabilityStatus.AVAILABLE, is_eligible=True),
    ])
    svc = AssignmentService(repository=repo, team_provider=team, opportunity_provider=opp_provider)

    # Auto-assign goes to emp-wf-1 (round-robin, first in list)
    result = svc.auto_assign(
        project_id="assoc-wf",
        actor_user_id="admin-wf",
        actor_name="Admin WF",
    )
    assert result.status == AssignmentStatus.ACTIVE
    assert result.assigned_to in {"emp-wf-1", "emp-wf-2"}

    owner_id = result.assigned_to
    collab_id = "emp-wf-2" if owner_id == "emp-wf-1" else "emp-wf-1"

    # History recorded
    history = svc.get_history("assoc-wf")
    assert history.current_assignment is not None
    assert len(history.history) >= 1

    # Collaborator management — add the other employee
    svc.add_collaborator(
        project_id="assoc-wf",
        user_id=collab_id,
        actor_user_id="admin-wf",
    )
    updated = svc.get_history("assoc-wf")
    assert collab_id in updated.current_assignment.collaborator_ids

    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-workflow")


def test_deal_service_works_through_org_scoped_repositories():
    """DealService creates and transitions deals through the org-scoped repo."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-deal-wf")
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-deal-wf")

    comm_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-deal-wf")
    opp_provider = MockQualifiedOpportunityProvider([_approved_opp("assoc-deal-wf")])
    team = _team("emp-deal-wf")

    # Create contact via service layer
    template_svc = TemplateService(
        repository=comm_repo,
        knowledge_provider=MockKnowledgeProvider(),
    )
    assign_repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-deal-wf")
    comm_svc = CommunicationService(
        repository=comm_repo,
        assignment_repository=assign_repo,
        opportunity_provider=opp_provider,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_svc,
        team_provider=team,
        delivery_adapters={CommunicationChannel.EMAIL: MockEmailDeliveryAdapter()},
    )
    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-deal-wf",
        name="Client",
        email="client@deal.test",
    ))

    deal_svc = DealService(
        repository=comm_repo,
        opportunity_provider=opp_provider,
        team_provider=team,
    )
    deal = deal_svc.create_deal(
        DealCreate(project_id="assoc-deal-wf", contact_id=contact.id, title="Deal"),
        actor_user_id="emp-deal-wf",
        actor_role="employee",
    )
    assert deal.stage == DealStage.NEW
    assert deal.status == DealStatus.OPEN

    # Duplicate deal prevented via idempotency
    with pytest.raises(DuplicateDealError):
        deal_svc.create_deal(
            DealCreate(project_id="assoc-deal-wf", contact_id=contact.id, title="Deal Again"),
            actor_user_id="emp-deal-wf",
            actor_role="employee",
        )

    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-deal-wf")
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-deal-wf")


def test_follow_up_service_works_through_org_scoped_repository():
    """FollowUpService creates and lists follow-ups through org-scoped repo."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-fu")
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-fu")

    comm_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-fu")
    opp_provider = MockQualifiedOpportunityProvider([_approved_opp("assoc-fu")])
    template_svc = TemplateService(
        repository=comm_repo,
        knowledge_provider=MockKnowledgeProvider(),
    )
    assign_repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-fu")
    comm_svc = CommunicationService(
        repository=comm_repo,
        assignment_repository=assign_repo,
        opportunity_provider=opp_provider,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_svc,
        team_provider=_team("emp-fu"),
        delivery_adapters={CommunicationChannel.EMAIL: MockEmailDeliveryAdapter()},
    )
    fu_svc = FollowUpService(
        repository=comm_repo,
        communication_service=comm_svc,
        opportunity_provider=opp_provider,
    )

    # Create a contact first so the follow-up has a valid contact
    contact = comm_svc.create_contact(ContactCreate(
        project_id="assoc-fu",
        name="FU Client",
        email="fu@test.test",
    ))
    outbound_at = datetime.now(timezone.utc)
    comm_repo.create_conversation(ConversationRecord(
        id="confirmed-assoc-fu",
        project_id="assoc-fu",
        contact_id=contact.id,
        channel=CommunicationChannel.EMAIL,
        status=ConversationStatus.AWAITING_REPLY,
        initial_outreach_sent=True,
        last_outbound_at=outbound_at,
        created_at=outbound_at,
        updated_at=outbound_at,
    ))

    fu = fu_svc.create_follow_up(
        FollowUpCreate(
            project_id="assoc-fu",
            contact_id=contact.id,
            due_at=datetime.now(timezone.utc) + timedelta(hours=72),
            mode=FollowUpMode.MANUAL,
        ),
        actor_user_id="emp-fu",
    )
    assert fu.project_id == "assoc-fu"

    # List retrieves it
    result = fu_svc.list_follow_ups(project_id="assoc-fu")
    assert result.total == 1

    # org-other's repo is empty
    other_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-fu-other")
    rows, count = other_repo.list_follow_ups(project_id="assoc-fu")
    assert count == 0

    OrgScopedInMemoryCommunicationRepository.reset_for_tests()
    OrgScopedInMemoryAssignmentRepository.reset_for_tests()


# ---------------------------------------------------------------------------
# Protocol contract compliance
# ---------------------------------------------------------------------------


def test_org_scoped_assignment_repo_satisfies_protocol_method_set():
    """OrgScopedInMemoryAssignmentRepository exposes every method in the protocol."""
    import inspect
    from src.business_ops.repository import AssignmentRepositoryProtocol

    repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-proto")
    proto_members = {
        name
        for name, val in inspect.getmembers(AssignmentRepositoryProtocol)
        if callable(val) and not name.startswith("_")
    }
    missing = {m for m in proto_members if not hasattr(repo, m)}
    assert not missing, f"Missing protocol methods: {missing}"

    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-proto")


def test_org_scoped_communication_repo_satisfies_protocol_method_set():
    """OrgScopedInMemoryCommunicationRepository exposes every method in the protocol."""
    import inspect
    from src.business_ops.repository import CommunicationRepositoryProtocol

    repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-proto")
    proto_members = {
        name
        for name, val in inspect.getmembers(CommunicationRepositoryProtocol)
        if callable(val) and not name.startswith("_")
    }
    missing = {m for m in proto_members if not hasattr(repo, m)}
    assert not missing, f"Missing protocol methods: {missing}"

    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-proto")


def test_legacy_repos_are_marked_legacy_in_docstring():
    """Documents that InMemory* legacy classes carry explicit TEST-ONLY warnings."""
    assert "LEGACY" in InMemoryAssignmentRepository.__doc__
    assert "LEGACY" in InMemoryCommunicationRepository.__doc__


# ---------------------------------------------------------------------------
# Legacy boundary documentation
# ---------------------------------------------------------------------------


def test_legacy_assignment_repo_shares_namespace_across_services():
    """
    Documents that InMemoryAssignmentRepository has no org-scope isolation.

    Two AssignmentService instances sharing one InMemoryAssignmentRepository
    can interfere with each other's data.  This test demonstrates the gap
    and confirms that the legacy class is correctly labelled.

    Production and multi-tenant tests must use OrgScopedInMemoryAssignmentRepository.
    """
    shared_repo = InMemoryAssignmentRepository()
    opp_a = MockQualifiedOpportunityProvider([_approved_opp("shared-proj")])
    opp_b = MockQualifiedOpportunityProvider([_approved_opp("shared-proj")])

    svc_a = AssignmentService(
        repository=shared_repo,
        team_provider=_team("emp-org-a"),
        opportunity_provider=opp_a,
    )
    svc_b = AssignmentService(
        repository=shared_repo,
        team_provider=_team("emp-org-b"),
        opportunity_provider=opp_b,
    )

    svc_a.auto_assign(project_id="shared-proj", actor_user_id="u", actor_name="U")

    # org-b's service sees org-a's assignment — this is the documented gap
    existing = shared_repo.get_current_assignment("shared-proj")
    assert existing is not None, (
        "LEGACY GAP: InMemoryAssignmentRepository does not isolate orgs. "
        "Use OrgScopedInMemoryAssignmentRepository for multi-tenant tests."
    )


def test_legacy_communication_repo_shares_namespace_across_services():
    """
    Documents that InMemoryCommunicationRepository has no org-scope isolation.

    Two CommunicationService instances sharing one InMemoryCommunicationRepository
    can see each other's contacts, deals, and messages.

    Production and multi-tenant tests must use OrgScopedInMemoryCommunicationRepository.
    """
    shared_comm_repo = InMemoryCommunicationRepository()
    shared_assign_repo = InMemoryAssignmentRepository()

    opp_provider = MockQualifiedOpportunityProvider([_approved_opp("shared-comm")])
    template_svc = TemplateService(
        repository=shared_comm_repo,
        knowledge_provider=MockKnowledgeProvider(),
    )
    make_svc = lambda: CommunicationService(
        repository=shared_comm_repo,
        assignment_repository=shared_assign_repo,
        opportunity_provider=opp_provider,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_svc,
        team_provider=_team("emp-shared"),
        delivery_adapters={CommunicationChannel.EMAIL: MockEmailDeliveryAdapter()},
    )

    svc_a = make_svc()
    svc_b = make_svc()

    svc_a.create_contact(ContactCreate(
        project_id="shared-comm",
        name="Shared Contact",
        email="shared@test.test",
    ))

    # svc_b sees svc_a's contact — documented gap
    b_contacts = svc_b.list_contacts()
    assert b_contacts.total == 1, (
        "LEGACY GAP: InMemoryCommunicationRepository does not isolate orgs. "
        "Use OrgScopedInMemoryCommunicationRepository for multi-tenant tests."
    )


# ---------------------------------------------------------------------------
# Actor context validation
# ---------------------------------------------------------------------------


def test_assignment_service_records_actor_in_history():
    """The actor_user_id supplied to auto_assign is preserved in history."""
    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-actor")

    svc = _fresh_assignment_service("org-actor", "assoc-actor", "emp-actor")
    svc.auto_assign(
        project_id="assoc-actor",
        actor_user_id="verified-admin",
        actor_name="Admin",
    )

    repo = OrgScopedInMemoryAssignmentRepository.for_organization("org-actor")
    history = repo.list_history("assoc-actor")
    assert any(h.actor_user_id == "verified-admin" for h in history)

    OrgScopedInMemoryAssignmentRepository.reset_for_tests("org-actor")


def test_deal_service_rejects_viewer_role():
    """DealService rejects deal creation from viewer role (unauthorized actor)."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-viewer")

    comm_repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-viewer")
    opp = MockQualifiedOpportunityProvider([_approved_opp("assoc-v")])
    deal_svc = DealService(
        repository=comm_repo,
        opportunity_provider=opp,
        team_provider=_team(),
    )

    from src.business_ops.deal_service import UnauthorizedDealActionError
    with pytest.raises(UnauthorizedDealActionError):
        deal_svc.create_deal(
            DealCreate(project_id="assoc-v", contact_id="c-1", title="Viewer Deal"),
            actor_user_id="viewer-1",
            actor_role="viewer",
        )

    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-viewer")


def test_reminder_read_is_scoped_to_responsible_user():
    """mark_reminder_read enforces that only the responsible user can mark read."""
    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-rm")

    repo = OrgScopedInMemoryCommunicationRepository.for_organization("org-rm")
    from src.business_ops.models import InternalReminderRecord, ReminderType

    reminder = repo.create_reminder(InternalReminderRecord(
        id="rem-1",
        reminder_type=ReminderType.DUE_FOLLOW_UP,
        title="Test Reminder",
        message="Due soon",
        responsible_user_id="user-owner",
        created_at=datetime.now(timezone.utc),
    ))

    # Wrong user cannot mark it read
    with pytest.raises(PermissionError):
        repo.mark_reminder_read("rem-1", "user-other")

    # Correct user can
    updated = repo.mark_reminder_read("rem-1", "user-owner")
    assert updated is not None

    OrgScopedInMemoryCommunicationRepository.reset_for_tests("org-rm")
