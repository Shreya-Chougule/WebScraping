from dataclasses import dataclass
import sys
from pathlib import Path
from typing import Optional

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.context import TrustedBusinessContext
from auth import CurrentUser
from src.business_ops.contracts import (
    GlobalProjectId,
    OpportunityAssociationId,
    OrganizationOpportunityReference,
)
from src.business_ops.knowledge_adapter import KnowledgeBaseKnowledgeProvider
from src.business_ops.models import (
    CommunicationChannel,
    MessageTemplateCreate,
    TemplateType,
)
from src.business_ops.repository import InMemoryCommunicationRepository
from src.business_ops.template_service import TemplateService
from src.business_ops.tenant_test_adapters import (
    InMemoryTenantScopedOpportunityProvider,
    InMemoryTenantScopedRepository,
)
from backend.src.knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    ProcessingStatus,
)


@dataclass(frozen=True)
class TenantRecord:
    id: str
    organization_id: str
    value: str
    parent_id: Optional[str] = None
    team_id: Optional[str] = None
    assigned_to: Optional[str] = "employee-1"


def context(
    organization_id: str,
    user_id: str = "employee-1",
    *,
    member_team_ids: tuple[str, ...] = (),
):
    return TrustedBusinessContext(
        user_id=user_id,
        organization_id=organization_id,
        membership_id=f"membership-{organization_id}",
        role="employee",
        team_ids=frozenset(),
        member_team_ids=frozenset(member_team_ids),
    )


def test_tenant_repository_get_and_list_are_scoped_to_trusted_organization():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    org_a = context("org-a")
    org_b = context("org-b")
    repository.create_idempotently(
        context=org_a,
        idempotency_key="create-a",
        record=TenantRecord("record-a", "org-a", "a"),
    )
    repository.create_idempotently(
        context=org_b,
        idempotency_key="create-b",
        record=TenantRecord("record-b", "org-b", "b"),
    )

    assert repository.get(context=org_b, record_id="record-a") is None
    assert repository.list(context=org_a, filters={}) == (
        TenantRecord("record-a", "org-a", "a"),
    )
    with pytest.raises(ValueError, match="cannot override organization"):
        repository.list(
            context=org_a,
            filters={"organization_id": "org-b"},
        )


def test_tenant_repository_rejects_mismatched_parent_tenant():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    with pytest.raises(ValueError, match="tenant and identity"):
        repository.create_idempotently(
            context=context("org-a"),
            idempotency_key="create",
            record=TenantRecord("record-b", "org-b", "cross-tenant"),
        )


def test_tenant_idempotency_is_organization_scoped_and_conflicts_fail():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    org_a = context("org-a")
    org_b = context("org-b")
    record_a = TenantRecord("record-a", "org-a", "same")
    record_b = TenantRecord("record-b", "org-b", "same")

    assert repository.create_idempotently(
        context=org_a, idempotency_key="request-1", record=record_a
    ) == record_a
    assert repository.create_idempotently(
        context=org_a, idempotency_key="request-1", record=record_a
    ) == record_a
    assert repository.create_idempotently(
        context=org_b, idempotency_key="request-1", record=record_b
    ) == record_b
    with pytest.raises(ValueError, match="reused"):
        repository.create_idempotently(
            context=org_a,
            idempotency_key="request-1",
            record=TenantRecord("different", "org-a", "different"),
        )


def test_tenant_history_uses_trusted_actor_and_cannot_be_read_cross_tenant():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    org_a = context("org-a", user_id="verified-actor")
    org_b = context("org-b")
    repository.create_idempotently(
        context=org_a,
        idempotency_key="create-a",
        record=TenantRecord("record-a", "org-a", "a", assigned_to="verified-actor"),
    )
    repository.append_history(
        context=org_a,
        record_id="record-a",
        event_type="updated",
        details={
            "actor_user_id": "forged-actor",
            "organization_id": "org-b",
            "value": "changed",
        },
    )

    event = repository.list_history(context=org_a, record_id="record-a")[0]
    assert event["actor_user_id"] == "verified-actor"
    assert event["organization_id"] == "org-a"
    assert event["details"] == {"value": "changed"}
    assert repository.list_history(context=org_b, record_id="record-a") == ()


def test_tenant_update_and_delete_keep_trusted_append_only_history():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    org_a = context("org-a", user_id="trusted-user")
    org_b = context("org-b")
    original = TenantRecord("record-a", "org-a", "before", assigned_to="trusted-user")
    repository.create_idempotently(
        context=org_a, idempotency_key="create-a", record=original
    )

    updated = repository.update_with_history(
        context=org_a,
        record_id="record-a",
        record=TenantRecord("record-a", "org-a", "after", assigned_to="trusted-user"),
        event_type="updated",
        details={"organization_id": "org-b", "actor_user_id": "forged"},
    )
    assert updated.value == "after"
    assert repository.get(context=org_b, record_id="record-a") is None

    assert repository.delete_with_history(
        context=TrustedBusinessContext(
            user_id="admin", organization_id="org-a", membership_id="membership-admin",
            role="admin", team_ids=frozenset(),
        ),
        record_id="record-a",
        event_type="deleted",
        details={"reason": "test"},
    )
    assert repository.get(context=org_a, record_id="record-a") is None
    events = repository.list_history(context=org_a, record_id="record-a")
    assert [event["event_type"] for event in events] == ["updated", "deleted"]
    assert [event["actor_user_id"] for event in events] == ["trusted-user", "admin"]
    assert all(event["organization_id"] == "org-a" for event in events)
    assert repository.list_history(context=org_b, record_id="record-a") == ()
    with pytest.raises(ValueError, match="deleted"):
        repository.create_idempotently(
            context=org_a, idempotency_key="create-a", record=original
        )


def test_child_create_rejects_parent_not_visible_in_trusted_organization():
    parents = InMemoryTenantScopedRepository[TenantRecord]()
    children = InMemoryTenantScopedRepository[TenantRecord]()
    org_a = context("org-a")
    org_b = context("org-b")
    parents.create_idempotently(
        context=org_a,
        idempotency_key="parent-a",
        record=TenantRecord("parent-a", "org-a", "parent"),
    )

    with pytest.raises(LookupError, match="active organization"):
        children.create_child_idempotently(
            context=org_b,
            parent_repository=parents,
            parent_record_id="parent-a",
            parent_field="parent_id",
            idempotency_key="child-b",
            record=TenantRecord("child-b", "org-b", "child"),
        )
    assert children.get(context=org_b, record_id="child-b") is None


def test_child_create_rejects_record_that_references_a_different_parent():
    parents = InMemoryTenantScopedRepository[TenantRecord]()
    children = InMemoryTenantScopedRepository[TenantRecord]()
    org_a = context("org-a")
    for parent_id in ("parent-a", "parent-b"):
        parents.create_idempotently(
            context=org_a,
            idempotency_key=f"create-{parent_id}",
            record=TenantRecord(parent_id, "org-a", "parent"),
        )

    with pytest.raises(ValueError, match="must match the visible parent"):
        children.create_child_idempotently(
            context=org_a,
            parent_repository=parents,
            parent_record_id="parent-a",
            parent_field="parent_id",
            idempotency_key="child-a",
            record=TenantRecord(
                "child-a", "org-a", "child", parent_id="parent-b"
            ),
        )
    assert children.get(context=org_a, record_id="child-a") is None


def test_team_manager_repository_access_is_limited_to_validated_teams():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    admin = TrustedBusinessContext(
        user_id="admin",
        organization_id="org-a",
        membership_id="membership-admin",
        role="admin",
        team_ids=frozenset(),
        organization_team_ids=frozenset({"team-a", "team-b"}),
    )
    manager = TrustedBusinessContext(
        user_id="manager",
        organization_id="org-a",
        membership_id="membership-manager",
        role="team_manager",
        team_ids=frozenset({"team-a"}),
    )
    for record_id, team_id in (("record-a", "team-a"), ("record-b", "team-b")):
        repository.create_idempotently(
            context=admin,
            idempotency_key=f"create-{record_id}",
            record=TenantRecord(record_id, "org-a", record_id, team_id=team_id, assigned_to="employee-1"),
        )

    assert repository.get(context=manager, record_id="record-a") is not None
    assert repository.get(context=manager, record_id="record-b") is None
    assert tuple(row.id for row in repository.list(context=manager, filters={})) == (
        "record-a",
    )
    with pytest.raises(PermissionError, match="outside the validated team scope"):
        repository.list(
            context=manager,
            filters={"team_id": "team-b"},
        )
    with pytest.raises(LookupError, match="active organization"):
        repository.update_with_history(
            context=manager,
            record_id="record-b",
            record=TenantRecord(
                "record-b", "org-a", "moved", team_id="team-a"
            ),
            event_type="updated",
            details={},
        )
    assert repository.list_history(
        context=manager, record_id="record-b"
    ) == ()


def test_team_manager_context_requires_validated_managed_team():
    with pytest.raises(ValueError, match="validated managed team"):
        TrustedBusinessContext(
            user_id="manager",
            organization_id="org-a",
            membership_id="membership-a",
            role="team_manager",
            team_ids=frozenset(),
        )


def test_current_user_team_scopes_remain_distinct_by_role():
    manager = TrustedBusinessContext.from_current_user(
        CurrentUser(
            id="manager",
            email="manager@example.test",
            role="team_manager",
            organization_id="org-a",
            membership_id="membership-manager",
            team_ids=("managed-team",),
            member_team_ids=("member-team",),
        )
    )
    employee = TrustedBusinessContext.from_current_user(
        CurrentUser(
            id="employee",
            email="employee@example.test",
            role="employee",
            organization_id="org-a",
            membership_id="membership-employee",
            member_team_ids=("member-team",),
        )
    )

    assert manager.can_access_team("managed-team")
    assert not manager.can_access_team("member-team")
    assert employee.can_access_team("member-team")
    assert not employee.can_access_team("managed-team")


def test_employee_repository_access_is_limited_to_validated_member_teams():
    repository = InMemoryTenantScopedRepository[TenantRecord]()
    admin = TrustedBusinessContext(
        user_id="admin",
        organization_id="org-a",
        membership_id="membership-admin",
        role="admin",
        team_ids=frozenset(),
        organization_team_ids=frozenset({"team-a", "team-b"}),
    )
    employee = context("org-a", member_team_ids=("team-a",))
    for record_id, team_id in (("record-a", "team-a"), ("record-b", "team-b")):
        repository.create_idempotently(
            context=admin,
            idempotency_key=f"create-{record_id}",
            record=TenantRecord(record_id, "org-a", record_id, team_id=team_id, assigned_to="employee-1"),
        )

    assert repository.get(context=employee, record_id="record-a") is not None
    assert repository.get(context=employee, record_id="record-b") is None
    with pytest.raises(PermissionError, match="outside the validated team scope"):
        repository.list(context=employee, filters={"team_id": "team-b"})


def test_opportunity_provider_scopes_association_not_source_project():
    association = OrganizationOpportunityReference(
        association_id=OpportunityAssociationId("association-a"),
        source_project_id=GlobalProjectId("global-project"),
        qualifying_status="approved",
    )
    provider = InMemoryTenantScopedOpportunityProvider(
        [("org-a", association)]
    )

    assert provider.get_association(
        context=context("org-a"),
        association_id="association-a",
    ) == association
    assert provider.get_association(
        context=context("org-b"),
        association_id="association-a",
    ) is None
    assert provider.get_association(
        context=context("org-a"),
        association_id="global-project",
    ) is None


def test_knowledge_adapter_preserves_exact_approved_version_and_tenant():
    version = KnowledgeDocumentVersion(
        id="version-uuid-2",
        document_id="document-uuid",
        organization_id="org-a",
        version_number=2,
        storage_path="org-a/document/version/file.pdf",
        original_filename="services.pdf",
        content_type="application/pdf",
        file_size_bytes=100,
        sha256="a" * 64,
        uploaded_by="member-a",
        processing_status=ProcessingStatus.COMPLETED,
        approval_status=ApprovalStatus.APPROVED,
        extracted_data={"extracted_text": "Approved service details."},
    )
    document = KnowledgeDocument(
        id="document-uuid",
        organization_id="org-a",
        title="Services",
        category="service",
        created_by="member-a",
        status=DocumentStatus.ACTIVE,
    )

    class KnowledgeServiceFake:
        def list_approved_knowledge(self, organization_id):
            assert organization_id == "org-a"
            return [version]

        def get_document(self, organization_id, document_id):
            assert organization_id == "org-a"
            assert document_id == "document-uuid"
            return document

    provider = KnowledgeBaseKnowledgeProvider(
        KnowledgeServiceFake(), context("org-a")
    )
    entries = provider.list_approved_knowledge()
    assert len(entries) == 1
    assert entries[0].id == "version-uuid-2"
    assert entries[0].document_id == "document-uuid"
    assert entries[0].version_number == 2
    assert entries[0].content == "Approved service details."
    assert provider.get_company_profile_context() == {
        "service_description": "Approved service details."
    }
    templates = TemplateService(
        repository=InMemoryCommunicationRepository(),
        knowledge_provider=provider,
    )
    template = templates.create_template(
        MessageTemplateCreate(
            name="Approved service statement",
            template_type=TemplateType.INTRODUCTION,
            channel=CommunicationChannel.EMAIL,
            body_template="{service_description}",
        )
    )
    rendered = templates.render_template(template.id)
    assert rendered[2] == "Approved service details."
    assert rendered[3] == ["version-uuid-2"]


def test_knowledge_adapter_rejects_cross_organization_version():
    version = KnowledgeDocumentVersion(
        id="version-uuid",
        document_id="document-uuid",
        organization_id="org-b",
        version_number=1,
        storage_path="org-b/document/version/file.pdf",
        original_filename="services.pdf",
        content_type="application/pdf",
        file_size_bytes=100,
        sha256="b" * 64,
        uploaded_by="member-b",
        processing_status=ProcessingStatus.COMPLETED,
        approval_status=ApprovalStatus.APPROVED,
        extracted_data={"extracted_text": "Other tenant."},
    )

    class KnowledgeServiceFake:
        def list_approved_knowledge(self, _organization_id):
            return [version]

        def get_document(self, _organization_id, _document_id):
            raise AssertionError("Cross-tenant document lookup must not occur.")

    provider = KnowledgeBaseKnowledgeProvider(
        KnowledgeServiceFake(), context("org-a")
    )
    with pytest.raises(RuntimeError, match="does not match trusted context"):
        provider.list_approved_knowledge()
