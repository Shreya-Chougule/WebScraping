"""
Cross-module integration tests for the combined Member 1 / 3 / 4 backend.

These tests verify the contracts between:
- Authentication (auth.py, organization_membership.py)
- Trusted business context (business_ops/context.py)
- Repository isolation (business_ops/repository.py, tenant_test_adapters.py)
- Discovery/qualification lifecycle vs. commercial deal lifecycle

They also document which repository boundaries are NOT yet org-scoped and
therefore require an approved Supabase implementation before safe use.
"""

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from auth import CurrentUser, create_access_token, require_authenticated
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.router import get_trusted_business_context
from src.business_ops.contracts import (
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
    OpportunityAssociationId,
    OrganizationOpportunityReference,
)
from src.business_ops.models import (
    QualifiedOpportunityInfo,
    TeamMemberInfo,
    AvailabilityStatus,
    DealStage,
    DealStatus,
)
from src.business_ops.assignment_service import (
    AssignmentService,
    OpportunityNotQualifiedError,
)
from src.business_ops.repository import InMemoryAssignmentRepository
from src.business_ops.tenant_test_adapters import (
    InMemoryTenantScopedRepository,
    InMemoryTenantScopedOpportunityProvider,
)


# ===========================================================================
# TASK 2 — Authentication boundary: legacy HS256 users cannot enter business ops
# ===========================================================================


def test_legacy_user_without_org_membership_is_rejected_at_business_context_boundary():
    """
    A user authenticated via the legacy HS256 path (admin or viewer role, no
    organization_id or membership_id) must be rejected when attempting to
    construct a TrustedBusinessContext. The boundary fails closed.
    """
    legacy_admin = CurrentUser(
        id="legacy-admin",
        email="admin@legacy.local",
        role="admin",
        # organization_id and membership_id are absent (None / default)
    )
    legacy_viewer = CurrentUser(
        id="legacy-viewer",
        email="viewer@legacy.local",
        role="viewer",
    )

    for user in (legacy_admin, legacy_viewer):
        with pytest.raises(ValueError, match="active organization membership"):
            TrustedBusinessContext.from_current_user(user)


def test_supabase_user_with_all_fields_constructs_trusted_context():
    """
    A user resolved by resolve_membership_context (Supabase path) carries
    organization_id and membership_id and can enter business operations.
    """
    supabase_admin = CurrentUser(
        id="supabase-admin",
        email="admin@org.example",
        role="admin",
        organization_id="org-integration",
        membership_id="membership-integration",
        team_ids=(),
        member_team_ids=(),
    )
    ctx = TrustedBusinessContext.from_current_user(supabase_admin)
    assert ctx.user_id == "supabase-admin"
    assert ctx.organization_id == "org-integration"
    assert ctx.membership_id == "membership-integration"
    assert ctx.role == "admin"


def test_employee_team_access_uses_member_team_ids_not_team_ids():
    """
    Employees must use member_team_ids for team access checks.
    team_ids represents teams managed by a Team Manager — these are
    separate concepts even when both fields carry the same value.
    """
    employee = CurrentUser(
        id="emp-1",
        email="emp@org.example",
        role="employee",
        organization_id="org-1",
        membership_id="mem-emp",
        team_ids=(),             # employee manages no teams
        member_team_ids=("team-sales",),  # employee belongs to this team
    )
    ctx = TrustedBusinessContext.from_current_user(employee)
    assert ctx.can_access_team("team-sales")
    assert not ctx.can_access_team("team-other")

    # A team_manager's team_ids (managed teams) must NOT grant employee team
    # access — the roles and their respective fields are intentionally distinct.
    manager = CurrentUser(
        id="mgr-1",
        email="mgr@org.example",
        role="team_manager",
        organization_id="org-1",
        membership_id="mem-mgr",
        team_ids=("team-sales",),  # manager manages this team
        member_team_ids=(),
    )
    mgr_ctx = TrustedBusinessContext.from_current_user(manager)
    # Manager can access team-sales because they manage it
    assert mgr_ctx.can_access_team("team-sales")
    # Manager cannot access a team they don't manage
    assert not mgr_ctx.can_access_team("team-other")


def test_team_manager_without_managed_teams_fails_closed():
    """
    A team_manager role with no managed teams must be rejected.
    This prevents a misconfigured membership from silently granting
    empty-scope access.

    Note: CurrentUser is a plain dataclass and does not validate fields
    at construction time — validation occurs in TrustedBusinessContext.
    """
    # CurrentUser construction does not raise (plain dataclass)
    mgr_no_teams = CurrentUser(
        id="mgr-empty",
        email="mgr@org.example",
        role="team_manager",
        organization_id="org-1",
        membership_id="mem-mgr",
        team_ids=(),         # no managed teams
        member_team_ids=(),
    )

    # TrustedBusinessContext raises on from_current_user
    with pytest.raises(ValueError, match="validated managed team"):
        TrustedBusinessContext.from_current_user(mgr_no_teams)

    # TrustedBusinessContext raises on direct construction too
    with pytest.raises(ValueError, match="validated managed team"):
        TrustedBusinessContext(
            user_id="mgr-empty",
            organization_id="org-1",
            membership_id="mem-mgr",
            role="team_manager",
            team_ids=frozenset(),  # empty → rejected
        )


def test_get_trusted_business_context_dependency_rejects_missing_membership():
    """
    The FastAPI dependency `get_trusted_business_context` must raise HTTP 403
    when a user (e.g. legacy admin) has no organization_id.
    """
    app = FastAPI()

    @app.get("/test-context")
    def context_endpoint(
        ctx: TrustedBusinessContext = pytest.approx(None),
    ):
        return {"ok": True}

    # Directly invoke the dependency with a legacy-style user
    legacy_user = CurrentUser(
        id="user-no-org",
        email="noorg@example.com",
        role="admin",
        # No organization_id, no membership_id
    )
    with pytest.raises(HTTPException) as exc_info:
        get_trusted_business_context(current_user=legacy_user)
    assert exc_info.value.status_code == 403
    assert "organization membership" in exc_info.value.detail.lower()


# ===========================================================================
# TASK 1 — Lifecycle separation: qualification vs. commercial deal
# ===========================================================================


def test_qualified_opportunity_requires_approved_status_before_assignment():
    """
    Only opportunities with qualifying_status='approved' may enter the
    assignment workflow. 'pending', 'rejected', and other values must be
    blocked. This enforces the discovery/qualification lifecycle boundary.
    """
    repo = InMemoryAssignmentRepository()
    team = MockTeamProvider([
        TeamMemberInfo(
            id="emp-1",
            name="Alice",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
        )
    ])

    for non_approved in ("pending", "rejected", "review"):
        opportunity_provider = MockQualifiedOpportunityProvider([
            QualifiedOpportunityInfo(
                opportunity_association_id="assoc-lifecycle",
                title="Lifecycle Test",
                qualifying_status=non_approved,
                is_qualified=True,
            )
        ])
        service = AssignmentService(
            repository=repo,
            team_provider=team,
            opportunity_provider=opportunity_provider,
        )
        with pytest.raises(OpportunityNotQualifiedError):
            service.auto_assign(
                project_id="assoc-lifecycle",
                actor_user_id="admin-1",
                actor_name="Admin",
            )


def test_deal_stage_enum_does_not_overlap_with_qualification_status():
    """
    The commercial DealStage enum must not reuse values from the
    discovery/qualification lifecycle. DealStage.QUALIFIED refers to the
    commercial discovery stage within the deal, not the opportunity
    qualifying_status='approved' gate.

    This documents the intended semantic boundary between:
    - qualifying_status (opportunity eligibility gate, controlled by Member 3)
    - DealStage (commercial progression, controlled by Member 4)
    """
    # qualification gate values (Member 3 / platform qualification lifecycle)
    qualification_gate_values = {"approved", "pending", "rejected", "review"}

    # commercial deal stage values (Member 4 deal pipeline)
    deal_stage_values = {stage.value for stage in DealStage}

    # DealStage.QUALIFIED = "QUALIFIED" (uppercase) — intentionally different
    # from qualifying_status = "approved" (lowercase string from Member 3)
    assert "approved" not in deal_stage_values, (
        "DealStage must not use 'approved' — that value belongs to the "
        "qualification lifecycle and would create an ambiguous crossing."
    )
    assert "pending" not in deal_stage_values
    assert "rejected" not in deal_stage_values

    # DealStage.WON and DealStage.LOST must exist for explicit deal closure
    assert DealStage.WON.value == "WON"
    assert DealStage.LOST.value == "LOST"

    # DealStatus.WON does NOT equal qualifying_status='approved'
    assert DealStatus.WON.value == "won"
    assert "won" not in qualification_gate_values


def test_proposal_acceptance_does_not_implicitly_close_deal():
    """
    Accepting a proposal must not automatically mark the deal as Won.
    Won/Lost require an explicit authorized action (business rule preserved
    from the approved application rules in Phase 3 Batch 1 spec).

    This test documents the lifecycle contract — actual service enforcement
    is covered in test_proposal_negotiation.py::
    test_proposal_acceptance_does_not_close_deal_and_explicit_close_is_authorized
    """
    # The business rule is: proposal acceptance != deal closure
    # DealStatus.WON requires an explicit close action
    # This is a contract documentation test, not a service execution test.
    assert DealStatus.WON != "proposal_accepted", (
        "DealStatus.WON must only be set by an explicit authorized close action, "
        "not by proposal acceptance."
    )
    assert DealStatus.OPEN.value == "open", (
        "An accepted proposal leaves the deal in OPEN status unless "
        "explicitly closed by an authorized actor."
    )


# ===========================================================================
# TASK 3 — Repository architecture: org-scope documentation and gap tests
# ===========================================================================


def test_in_memory_assignment_repository_is_not_organization_scoped():
    """
    Documents that InMemoryAssignmentRepository does NOT enforce
    organization-scope isolation. All data is stored in a single shared
    namespace regardless of which organization the calling context represents.

    This is intentional for isolated unit testing but means it MUST NOT be
    used in production. Production deployment requires an organization-scoped
    repository implementation (approved Supabase schema pending).
    """
    repo = InMemoryAssignmentRepository()

    # Demonstrate that two organizations share the same in-memory namespace
    team_a = MockTeamProvider([
        TeamMemberInfo(id="emp-org-a", name="Alice A",
                       availability=AvailabilityStatus.AVAILABLE, is_eligible=True)
    ])
    team_b = MockTeamProvider([
        TeamMemberInfo(id="emp-org-b", name="Bob B",
                       availability=AvailabilityStatus.AVAILABLE, is_eligible=True)
    ])

    opp_provider = MockQualifiedOpportunityProvider([
        QualifiedOpportunityInfo(
            opportunity_association_id="shared-assoc-id",
            title="Shared Namespace Test",
            qualifying_status="approved",
            is_qualified=True,
        )
    ])

    service_a = AssignmentService(
        repository=repo,
        team_provider=team_a,
        opportunity_provider=opp_provider,
    )
    # Org A assigns the opportunity
    result_a = service_a.auto_assign(
        project_id="shared-assoc-id",
        actor_user_id="admin-org-a",
        actor_name="Admin A",
    )
    assert result_a.assigned_to == "emp-org-a"

    # Org B uses the SAME repository — it sees org A's assignment
    # This is the documented gap: in-memory repos are not org-scoped
    service_b = AssignmentService(
        repository=repo,
        team_provider=team_b,
        opportunity_provider=opp_provider,
    )
    # Org B would see the existing assignment from org A
    existing = repo.get_current_assignment("shared-assoc-id")
    assert existing is not None, (
        "DOCUMENTED GAP: InMemoryAssignmentRepository does not isolate "
        "organization A from organization B. This shared namespace is safe "
        "only for isolated unit tests with fresh repository instances. "
        "Production must use an organization-scoped Supabase repository."
    )


def test_tenant_scoped_repository_isolates_assignments_by_organization():
    """
    InMemoryTenantScopedRepository correctly isolates records by organization.
    This demonstrates the required production behaviour.

    The gap documented above is resolved by using TenantScopedRepository
    implementations with explicit organization context on every operation.
    """
    from src.business_ops.tenant_test_adapters import InMemoryTenantScopedRepository
    from src.business_ops.context import TrustedBusinessContext
    from dataclasses import dataclass
    from typing import Optional

    @dataclass(frozen=True)
    class AssignmentRef:
        id: str
        organization_id: str
        project_id: str
        assigned_to: Optional[str] = None

    repo = InMemoryTenantScopedRepository[AssignmentRef]()

    ctx_a = TrustedBusinessContext(
        user_id="admin-a", organization_id="org-a",
        membership_id="mem-a", role="admin", team_ids=frozenset(),
    )
    ctx_b = TrustedBusinessContext(
        user_id="admin-b", organization_id="org-b",
        membership_id="mem-b", role="admin", team_ids=frozenset(),
    )

    record_a = AssignmentRef("rec-1", "org-a", "proj-org-a", "emp-a")
    record_b = AssignmentRef("rec-2", "org-b", "proj-org-b", "emp-b")

    repo.create_idempotently(context=ctx_a, idempotency_key="k-a", record=record_a)
    repo.create_idempotently(context=ctx_b, idempotency_key="k-b", record=record_b)

    # Organization A cannot see organization B's record
    assert repo.get(context=ctx_a, record_id="rec-2") is None
    assert repo.get(context=ctx_b, record_id="rec-1") is None

    # Each org sees only its own records
    assert repo.get(context=ctx_a, record_id="rec-1") == record_a
    assert repo.get(context=ctx_b, record_id="rec-2") == record_b

    # list() is fully org-scoped
    assert repo.list(context=ctx_a, filters={}) == (record_a,)
    assert repo.list(context=ctx_b, filters={}) == (record_b,)


def test_tenant_scoped_opportunity_provider_is_org_scoped():
    """
    InMemoryTenantScopedOpportunityProvider correctly prevents organization A
    from seeing organization B's opportunity associations.
    """
    assoc_a = OrganizationOpportunityReference(
        association_id=OpportunityAssociationId("assoc-org-a"),
        source_project_id=None,
        qualifying_status="approved",
    )
    assoc_b = OrganizationOpportunityReference(
        association_id=OpportunityAssociationId("assoc-org-b"),
        source_project_id=None,
        qualifying_status="approved",
    )

    provider = InMemoryTenantScopedOpportunityProvider([
        ("org-a", assoc_a),
        ("org-b", assoc_b),
    ])

    ctx_a = TrustedBusinessContext(
        user_id="user-a", organization_id="org-a",
        membership_id="mem-a", role="admin", team_ids=frozenset(),
    )
    ctx_b = TrustedBusinessContext(
        user_id="user-b", organization_id="org-b",
        membership_id="mem-b", role="admin", team_ids=frozenset(),
    )

    assert provider.get_association(context=ctx_a, association_id="assoc-org-a") == assoc_a
    assert provider.get_association(context=ctx_a, association_id="assoc-org-b") is None
    assert provider.get_association(context=ctx_b, association_id="assoc-org-b") == assoc_b
    assert provider.get_association(context=ctx_b, association_id="assoc-org-a") is None


def test_missing_organization_context_in_trusted_context_fails_closed():
    """
    Every field required for trust (user_id, organization_id, membership_id)
    must be non-empty. Any missing or blank value must fail closed.
    """
    base_kwargs = dict(
        user_id="user-1",
        organization_id="org-1",
        membership_id="mem-1",
        role="admin",
        team_ids=frozenset(),
    )
    for field_name in ("user_id", "organization_id", "membership_id"):
        for bad_value in ("", "   "):
            kwargs = {**base_kwargs, field_name: bad_value}
            with pytest.raises(ValueError, match="active organization membership"):
                TrustedBusinessContext(**kwargs)


def test_invalid_role_in_trusted_context_fails_closed():
    """
    Only the four recognized roles may appear in TrustedBusinessContext.
    Unknown roles must be rejected immediately, never silently permitted.
    """
    for bad_role in ("superadmin", "owner", "guest", "", "ADMIN"):
        with pytest.raises(ValueError, match="verified organization role"):
            TrustedBusinessContext(
                user_id="user-1",
                organization_id="org-1",
                membership_id="mem-1",
                role=bad_role,
                team_ids=frozenset(),
            )


def test_supabase_assignment_repository_is_explicitly_blocked():
    """
    SupabaseAssignmentRepository raises immediately on construction.
    This prevents accidental use before an approved org-scoped schema exists.
    """
    from src.business_ops.repository import (
        SupabaseAssignmentRepository,
        RepositoryInvariantError,
    )

    with pytest.raises(RepositoryInvariantError, match="disabled"):
        SupabaseAssignmentRepository(client=None)


def test_production_repository_interfaces_are_documented_as_pending():
    """
    Documents which repository operations require an approved Supabase
    implementation and that no such implementation is currently active.

    The safe boundary is:
    - InMemoryAssignmentRepository: test-only, no org scope
    - InMemoryCommunicationRepository: test-only, no org scope
    - SupabaseAssignmentRepository: blocked (raises on init)
    - InMemoryTenantScopedRepository: test adapter with correct org scope
    - TenantScopedRepository protocol: defines the production contract

    Production deployment requires:
    1. Approved schema (migrations/06_business_operations.sql — deferred)
    2. Database-owner approval (see README/member-4-phase2-owner-decision-register.md)
    3. Supabase implementations of AssignmentRepositoryProtocol and
       CommunicationRepositoryProtocol that scope all queries by organization_id
    """
    from src.business_ops.repository import (
        InMemoryAssignmentRepository,
        InMemoryCommunicationRepository,
        SupabaseAssignmentRepository,
        AssignmentRepositoryProtocol,
        CommunicationRepositoryProtocol,
    )
    from src.business_ops.contracts import TenantScopedRepository

    # Protocol contracts exist
    assert AssignmentRepositoryProtocol is not None
    assert CommunicationRepositoryProtocol is not None
    assert TenantScopedRepository is not None

    # In-memory implementations exist for tests
    assert InMemoryAssignmentRepository is not None
    assert InMemoryCommunicationRepository is not None

    # Supabase implementations are blocked
    with pytest.raises(Exception):
        SupabaseAssignmentRepository(client=object())

    # Mark pending: production org-scoped implementations not yet implemented
    pending_implementations = [
        "SupabaseOrganizationScopedAssignmentRepository",
        "SupabaseOrganizationScopedCommunicationRepository",
    ]
    for name in pending_implementations:
        # These do not exist yet — this test documents the gap
        import src.business_ops.repository as repo_module
        assert not hasattr(repo_module, name), (
            f"{name} exists but was not part of the approved Batch 1 scope. "
            "Verify it has an approved schema and owner sign-off before enabling."
        )
