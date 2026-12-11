from types import SimpleNamespace

import pytest

from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.authorization import (
    BusinessAuthorizationError,
    BusinessPermission,
    require_permission,
    require_mutation_role,
)
from backend.src.business_ops.notification_recipients import (
    NotificationRecipientResolver,
    dispatch_resolved_notification,
)
from backend.src.business_ops.providers import (
    ContextualQualifiedOpportunityProvider,
    ContextualTeamProvider,
    PlatformRegistryCapabilityProvider,
    ProviderUnavailable,
)
from backend.src.business_ops.runtime import (
    BusinessOperationsUnavailable,
    build_scoped_business_operations,
)
from backend.src.business_ops.legacy_runtime import require_synthetic_test_runtime
from backend.src.business_ops.tenant_supabase_repository import (
    RepositoryCapabilityUnavailable,
    TenantScopedSupabaseReadRepository,
)
from backend.src.business_ops.contracts import OrganizationOpportunityReference
from backend.src.business_ops.models import QualifiedOpportunityInfo


def ctx(org="org-a", role="admin", *, user_id="actor", teams=(), members=(), org_teams=()):
    return TrustedBusinessContext(
        user_id=user_id,
        organization_id=org,
        membership_id=f"membership-{org}",
        role=role,
        team_ids=frozenset(teams),
        member_team_ids=frozenset(members),
        organization_team_ids=frozenset(org_teams),
    )


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeQuery:
    def __init__(self, client):
        self.client = client
        self.filters = []
        self.row_limit = None

    def select(self, _columns): return self
    def eq(self, key, value): self.filters.append((key, value)); return self
    def limit(self, value): self.row_limit = value; return self
    def execute(self):
        self.client.queries.append((list(self.filters), self.row_limit))
        rows = [row for row in self.client.rows if all(row.get(k) == v for k, v in self.filters)]
        return FakeResponse(rows[: self.row_limit])


class FakeClient:
    def __init__(self, rows): self.rows, self.queries = rows, []
    def table(self, _name): return FakeQuery(self)


def test_supabase_read_adapter_binds_every_query_to_verified_org():
    client = FakeClient([
        {"id": "same", "organization_id": "org-a", "team_id": "team-a"},
        {"id": "same", "organization_id": "org-b", "team_id": "team-b"},
    ])
    repo = TenantScopedSupabaseReadRepository(
        client=client, table_name="deals", bound_organization_id="org-a",
        select_columns=("id", "organization_id", "team_id"),
        row_authorizer=lambda context, row: context.role == "admin",
    )
    admin = ctx(org_teams=("team-a",))
    assert repo.get(context=admin, record_id="same")["organization_id"] == "org-a"
    assert repo.list(context=admin, filters={})[0]["id"] == "same"
    assert all(("organization_id", "org-a") in filters for filters, _ in client.queries)
    with pytest.raises(PermissionError, match="does not match verified membership"):
        repo.get(context=ctx("org-b"), record_id="same")
    with pytest.raises(ValueError, match="cannot override"):
        repo.list(context=admin, filters={"organization_id": "org-b"})


def test_supabase_adapter_rejects_foreign_team_rows_and_has_no_implicit_writes():
    repo = TenantScopedSupabaseReadRepository(
        client=FakeClient([{"id": "x", "organization_id": "org-a", "team_id": "foreign-team"}]),
        table_name="deals", bound_organization_id="org-a",
        select_columns=("id", "organization_id", "team_id"),
        row_authorizer=lambda _context, _row: True,
    )
    with pytest.raises(RuntimeError, match="team scope"):
        repo.list(context=ctx(org_teams=("team-a",)), filters={})
    with pytest.raises(RepositoryCapabilityUnavailable, match="Atomic tenant update"):
        repo.update_with_history(context=ctx(), record_id="x", record={}, event_type="update", details={})


def test_supabase_read_adapter_applies_record_ownership_policy_after_org_filter():
    client = FakeClient([
        {"id": "mine", "organization_id": "org-a", "team_id": None, "assigned_to": "alice"},
        {"id": "theirs", "organization_id": "org-a", "team_id": None, "assigned_to": "bob"},
    ])
    repo = TenantScopedSupabaseReadRepository(
        client=client, table_name="follow_ups", bound_organization_id="org-a",
        select_columns=("id", "organization_id", "team_id", "assigned_to"),
        row_authorizer=lambda context, row: context.role == "admin" or row["assigned_to"] == context.user_id,
    )
    employee = ctx(role="employee", user_id="alice")
    assert repo.get(context=employee, record_id="mine")["id"] == "mine"
    assert repo.get(context=employee, record_id="theirs") is None
    assert [row["id"] for row in repo.list(context=employee, filters={})] == ["mine"]


def test_contextual_team_provider_requires_explicit_eligibility_and_scopes_managers():
    class Memberships:
        def list_active_members(self, organization_id):
            return [
                {"organization_id": organization_id, "user_id": "inside", "status": "active", "role": "employee", "member_team_ids": ["managed"]},
                {"organization_id": "org-b", "user_id": "foreign", "status": "active", "role": "employee", "member_team_ids": ["managed"]},
                {"organization_id": organization_id, "user_id": "outside", "status": "active", "role": "employee", "member_team_ids": ["other"]},
            ]
        def list_active_team_memberships(self, org, user):
            team_id = "managed" if user == "inside" else "other"
            return [{"organization_id": org, "user_id": user, "status": "active", "team_id": team_id, "team_status": "active"}]
    class Eligibility:
        def get_eligibility(self, org, user):
            return {"organization_id": org, "user_id": user, "availability": "available", "is_eligible": True}
    class Workload:
        def get_workload(self, org, user):
            return {"organization_id": org, "user_id": user, "current_workload": 1, "max_workload": 4}
    provider = ContextualTeamProvider(
        context=ctx(role="team_manager", teams=("managed",)),
        membership_directory=Memberships(), eligibility_directory=Eligibility(), workload_directory=Workload(),
    )
    assert [member.id for member in provider.list_members()] == ["inside"]
    assert provider.adjust_workload("inside", 1) is None


def test_contextual_team_provider_does_not_infer_employee_eligibility():
    class Directory:
        def list_active_members(self, org):
            return [{"organization_id": org, "user_id": "e", "status": "active", "role": "employee", "member_team_ids": []}]
        def list_active_team_memberships(self, org, user): return []
    class MissingEligibility:
        def get_eligibility(self, org, user): return {"organization_id": org, "user_id": user}
    class Workload:
        def get_workload(self, org, user): return {"organization_id": org, "user_id": user, "current_workload": 0, "max_workload": 1}
    provider = ContextualTeamProvider(
        context=ctx(), membership_directory=Directory(),
        eligibility_directory=MissingEligibility(), workload_directory=Workload(),
    )
    with pytest.raises(ProviderUnavailable, match="eligibility rules"):
        provider.list_members()


def test_platform_registry_adapter_preserves_manual_only_outreach_capability():
    class Adapter:
        platform_key = "marketplace"
        profile = SimpleNamespace(capabilities=SimpleNamespace(send_messages=SimpleNamespace(value="manual_only")))
    class Registry:
        def get(self, key): return Adapter() if key == "marketplace" else None
    provider = PlatformRegistryCapabilityProvider(Registry())
    decision = provider.supports_capability("marketplace", "send_messages")
    assert decision.support_level == "manual_only"
    assert decision.is_automated is False
    assert provider.supports_capability("unknown", "send_messages").support_level == "unsupported"


def test_opportunity_provider_requires_org_association_and_approved_status():
    class Associations:
        def get_association(self, *, context, association_id):
            if context.organization_id != "org-a" or association_id != "assoc": return None
            return OrganizationOpportunityReference("assoc", "global", "approved")
    class Details:
        def get_qualified_opportunity(self, *, context, association_id):
            return QualifiedOpportunityInfo(opportunity_association_id=association_id, title="Qualified", qualifying_status="approved")
    provider = ContextualQualifiedOpportunityProvider(context=ctx(), association_reader=Associations(), details_reader=Details())
    assert provider.get_opportunity("assoc").can_be_assigned
    assert provider.get_opportunity("global") is None


def test_notification_recipient_resolution_requires_active_same_org_and_explicit_pricing_capability():
    class Directory:
        rows = {
            "active": {"organization_id": "org-a", "user_id": "active", "status": "active", "role": "admin", "team_ids": [], "capabilities": []},
            "reviewer": {"organization_id": "org-a", "user_id": "reviewer", "status": "active", "role": "employee", "team_ids": [], "capabilities": ["pricing_approval_review"]},
            "inactive": {"organization_id": "org-a", "user_id": "inactive", "status": "inactive", "role": "admin", "team_ids": [], "capabilities": ["pricing_approval_review"]},
            "foreign": {"organization_id": "org-b", "user_id": "foreign", "status": "active", "role": "admin", "team_ids": [], "capabilities": ["pricing_approval_review"]},
        }
        def get_recipient(self, org, user): return self.rows.get(user)
        def list_recipients(self, org): return [row for row in self.rows.values() if row["organization_id"] == org]
    class Dispatcher:
        def __init__(self): self.sent = []
        def create_notification(self, **event): self.sent.append(event)
    resolver = NotificationRecipientResolver(Directory())
    dispatcher = Dispatcher()
    sent = dispatch_resolved_notification(
        resolver=resolver, dispatcher=dispatcher, context=ctx(),
        event_kind="pricing_approval", requested_user_ids=("active", "reviewer", "inactive", "foreign", "reviewer"),
        title="Review", message="Review required", notif_type="high_priority",
    )
    assert sent == ("reviewer",)
    assert len(dispatcher.sent) == 1
    assert dispatcher.sent[0]["organization_id"] == "org-a"


def test_assignment_event_dispatch_uses_verified_resolver_and_scoped_dispatcher():
    from backend.src.business_ops.notification_events import notify_assignment_created

    class Directory:
        def get_recipient(self, org, user):
            return {"organization_id": org, "user_id": user, "status": "active", "role": "employee", "team_ids": [], "capabilities": ["assignment_recipient"]}
        def list_recipients(self, org): return []
    class Dispatcher:
        def __init__(self): self.sent = []
        def create_notification(self, **event): self.sent.append(event)
    dispatcher = Dispatcher()
    notify_assignment_created(
        project_id="association", project_title="Opportunity",
        assigned_to_id="employee", assigned_by_id="admin",
        context=ctx(), recipient_resolver=NotificationRecipientResolver(Directory()),
        notify_fn=dispatcher,
    )
    assert len(dispatcher.sent) == 1
    assert dispatcher.sent[0]["recipient_user_id"] == "employee"
    assert dispatcher.sent[0]["organization_id"] == "org-a"


def test_team_scoped_notification_rejects_foreign_team():
    class Directory:
        def get_recipient(self, org, user):
            return {"organization_id": org, "user_id": user, "status": "active", "role": "employee", "team_ids": ["team-b"], "capabilities": []}
        def list_recipients(self, org): return []
    resolver = NotificationRecipientResolver(Directory())
    with pytest.raises(PermissionError, match="team scope"):
        resolver.resolve(context=ctx(role="team_manager", teams=("team-a",)), event_kind="assignment", requested_user_ids=("user",), team_id="team-b")


def test_runtime_factory_rejects_unbound_and_mismatched_services():
    class Service:
        def __init__(self, organization_id, context=None, repository=None):
            self.bound_organization_id = organization_id
            self.context = context
            self.repository = repository
    class Repo:
        bound_organization_id = "org-a"
    repository = Repo()
    # This fixture exercises the supported four-service core only. The six-
    # service runtime requires the stricter shared deal/proposal graph and is
    # covered by test_business_ops_service_context.py.
    names = {"assignment", "communication", "follow_up", "template"}
    factories = {name: (lambda _ctx: Service("org-a", _ctx)) for name in names}
    communication = Service("org-a", ctx(), repository)
    follow_up = Service("org-a", ctx(), repository)
    follow_up.communication_service = communication
    factories["communication"] = lambda _ctx: communication
    factories["follow_up"] = lambda _ctx: follow_up
    runtime = build_scoped_business_operations(context=ctx(), factories=factories)
    assert runtime.service("assignment").bound_organization_id == "org-a"

    factories["assignment"] = lambda _ctx: Service("org-b", _ctx)
    with pytest.raises(BusinessOperationsUnavailable, match="not bound"):
        build_scoped_business_operations(context=ctx(), factories=factories)


def test_runtime_factory_requires_communication_and_follow_up_shared_repository():
    class Service:
        def __init__(self, context):
            self.bound_organization_id = "org-a"
            self.context = context
            self.repository = SimpleNamespace(bound_organization_id="org-a")
    names = {"assignment", "communication", "follow_up", "deal", "proposal", "template"}
    with pytest.raises(BusinessOperationsUnavailable, match="share the same scoped repository"):
        build_scoped_business_operations(
            context=ctx(), factories={name: lambda _ctx: Service(_ctx) for name in names}
        )


def test_legacy_business_operations_runtime_requires_both_test_environment_flags(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("APP_ENV", "test")
    require_synthetic_test_runtime()
    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(RuntimeError, match="restricted to synthetic tests"):
        require_synthetic_test_runtime()
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("APP_ENV", "test")
    with pytest.raises(RuntimeError, match="restricted to synthetic tests"):
        require_synthetic_test_runtime()


def test_operation_authorization_separates_owner_collaborator_and_team_scope():
    record = {"organization_id": "org-a", "team_id": "team-a", "owner_user_id": "owner", "collaborator_ids": []}
    employee = ctx(user_id="employee", role="employee", members=("team-a",))
    with pytest.raises(BusinessAuthorizationError, match="not assigned"):
        require_permission(employee, BusinessPermission.WORK_ASSIGNED_RECORD, record=record)
    owner = ctx(user_id="owner", role="employee", members=("team-a",))
    require_permission(owner, BusinessPermission.WORK_ASSIGNED_RECORD, record=record)
    manager = ctx(user_id="manager", role="team_manager", teams=("team-a",))
    require_permission(manager, BusinessPermission.WORK_ASSIGNED_RECORD, record=record)
    foreign_admin = ctx(role="admin", org_teams=("team-b",))
    with pytest.raises(BusinessAuthorizationError, match="team scope"):
        require_permission(foreign_admin, BusinessPermission.WORK_ASSIGNED_RECORD, record=record)


def test_viewer_and_manager_scope_are_checked_for_mutations():
    with pytest.raises(BusinessAuthorizationError, match="read-only"):
        require_mutation_role(ctx(role="viewer"))
    manager = ctx(role="team_manager", teams=("team-a",))
    with pytest.raises(BusinessAuthorizationError, match="managed team"):
        require_permission(manager, BusinessPermission.MANAGE_TEAM)
    require_permission(manager, BusinessPermission.MANAGE_TEAM, team_id="team-a")


def test_pricing_permission_requires_injected_authoritative_capability_resolver():
    with pytest.raises(BusinessAuthorizationError, match="Explicit operation authorization"):
        require_permission(ctx(role="admin"), BusinessPermission.REVIEW_PRICING)
    class Resolver:
        def permits(self, *, context, capability):
            return context.organization_id == "org-a" and capability == "review_pricing"
    require_permission(ctx(role="employee"), BusinessPermission.REVIEW_PRICING, capability_resolver=Resolver())
