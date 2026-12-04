"""
Mocked unit tests for backend.src.knowledge.repository.

All Supabase table interactions are mocked in-memory; no live Supabase
connection, migrations, buckets, or Storage policies are touched.
"""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.src.knowledge.document_processor import PDF_CONTENT_TYPE
from backend.src.knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    ProcessingStatus,
)
from backend.src.knowledge.repository import (
    DOCUMENTS_TABLE,
    REVIEW_EVENTS_TABLE,
    VERSIONS_TABLE,
    KnowledgeApprovalRuleError,
    KnowledgeConflictError,
    KnowledgeNotFoundError,
    KnowledgeRepository,
    KnowledgeRepositoryError,
    KnowledgeVersionImmutableError,
)
from backend.src.knowledge.storage_service import KnowledgeStorageService


class FakeTableQuery:
    """In-memory PostgREST-like query builder for mocked Supabase tests."""

    def __init__(self, store: dict[str, list[dict]], table_name: str):
        self._store = store
        self._table_name = table_name
        self._op = "select"
        self._payload = None
        self._filters: list[tuple[str, object]] = []
        self._order_col: str | None = None
        self._order_desc: bool = False

    def select(self, *_args, **_kwargs):
        self._op = "select"
        return self

    def insert(self, payload: dict):
        self._op = "insert"
        self._payload = deepcopy(payload)
        return self

    def update(self, payload: dict):
        self._op = "update"
        self._payload = deepcopy(payload)
        return self

    def eq(self, column: str, value: object):
        self._filters.append((column, value))
        return self

    def order(self, column: str, desc: bool = False):
        self._order_col = column
        self._order_desc = desc
        return self

    def _matches(self, row: dict) -> bool:
        return all(row.get(col) == val for col, val in self._filters)

    def execute(self):
        rows = self._store.setdefault(self._table_name, [])

        if self._op == "insert":
            record = deepcopy(self._payload)
            if any(existing.get("id") == record.get("id") for existing in rows):
                raise RuntimeError(
                    "duplicate key value violates unique constraint (23505)"
                )
            rows.append(record)
            return SimpleNamespace(data=[deepcopy(record)])

        if self._op == "select":
            matched = [deepcopy(r) for r in rows if self._matches(r)]
            if self._order_col:
                matched.sort(
                    key=lambda r: (
                        r.get(self._order_col) is None,
                        r.get(self._order_col),
                    ),
                    reverse=self._order_desc,
                )
            return SimpleNamespace(data=matched)

        if self._op == "update":
            updated = []
            for row in rows:
                if self._matches(row):
                    row.update(deepcopy(self._payload))
                    updated.append(deepcopy(row))
            return SimpleNamespace(data=updated)

        raise AssertionError(f"Unsupported operation: {self._op}")


class FakeSupabaseClient:
    """In-memory mock Supabase client supporting .table(...)."""

    def __init__(self):
        self.store: dict[str, list[dict]] = {
            DOCUMENTS_TABLE: [],
            VERSIONS_TABLE: [],
            REVIEW_EVENTS_TABLE: [],
        }
        self.queries: list[tuple[str, FakeTableQuery]] = []

    def table(self, table_name: str) -> FakeTableQuery:
        query = FakeTableQuery(self.store, table_name)
        self.queries.append((table_name, query))
        return query


def make_document(
    doc_id: str = "doc-1",
    org_id: str = "org-alpha",
    title: str = "Company Capabilities Overview",
    category: str | None = "services",
    created_by: str = "user-1",
    status: DocumentStatus = DocumentStatus.ACTIVE,
) -> KnowledgeDocument:
    return KnowledgeDocument(
        id=doc_id,
        organization_id=org_id,
        title=title,
        created_by=created_by,
        status=status,
        description="Official company service overview",
        category=category,
    )


def make_version(
    version_id: str = "ver-1",
    doc_id: str = "doc-1",
    org_id: str = "org-alpha",
    version_number: int = 1,
    filename: str = "capabilities.pdf",
    processing_status: ProcessingStatus = ProcessingStatus.PENDING,
    approval_status: ApprovalStatus = ApprovalStatus.PENDING,
    extracted_data: dict | None = None,
) -> KnowledgeDocumentVersion:
    path = KnowledgeStorageService.build_storage_path(
        org_id, doc_id, version_id, filename
    )
    return KnowledgeDocumentVersion(
        id=version_id,
        document_id=doc_id,
        organization_id=org_id,
        version_number=version_number,
        storage_path=path,
        original_filename=filename,
        content_type=PDF_CONTENT_TYPE,
        file_size_bytes=2048,
        sha256="a" * 64,
        uploaded_by="employee-1",
        processing_status=processing_status,
        approval_status=approval_status,
        extracted_data=extracted_data,
    )


# ============================================================
# INITIALIZATION & VALIDATION
# ============================================================


def test_repository_requires_valid_supabase_client():
    with pytest.raises(ValueError, match="Supabase client"):
        KnowledgeRepository(None)

    with pytest.raises(ValueError, match="Supabase client"):
        KnowledgeRepository(object())


@pytest.mark.parametrize("bad_org", ["", "   ", "\n", "org\x00id", None, 123])
def test_repository_rejects_invalid_organization_id_everywhere(bad_org):
    repo = KnowledgeRepository(FakeSupabaseClient())

    with pytest.raises(ValueError, match="organization_id"):
        repo.get_document(bad_org, "doc-1")

    with pytest.raises(ValueError, match="organization_id"):
        repo.list_documents_by_organization(bad_org)

    with pytest.raises(ValueError, match="organization_id"):
        repo.get_version(bad_org, "ver-1")

    with pytest.raises(ValueError, match="organization_id"):
        repo.list_version_history(bad_org, "doc-1")

    with pytest.raises(ValueError, match="organization_id"):
        repo.list_review_events(bad_org)

    with pytest.raises(ValueError, match="organization_id"):
        repo.list_approved_versions(bad_org)


# ============================================================
# DOCUMENT CRUD & ORGANIZATION ISOLATION
# ============================================================


def test_create_retrieve_and_list_documents_by_organization():
    client = FakeSupabaseClient()
    repo = KnowledgeRepository(client)

    doc_a1 = repo.create_document(
        "org-alpha",
        make_document("doc-a1", "org-alpha", "SaaS Capabilities", category="services"),
    )
    repo.create_document(
        "org-alpha",
        make_document("doc-a2", "org-alpha", "AI Case Studies", category="portfolio"),
    )
    repo.create_document(
        "org-beta",
        make_document("doc-b1", "org-beta", "Other Org Doc", category="services"),
    )

    fetched = repo.get_document("org-alpha", "doc-a1")
    assert fetched is not None
    assert fetched.id == doc_a1.id
    assert fetched.organization_id == "org-alpha"
    assert fetched.status == DocumentStatus.ACTIVE

    # Cross-organization isolation
    assert repo.get_document("org-beta", "doc-a1") is None

    alpha_docs = repo.list_documents_by_organization("org-alpha")
    assert {d.id for d in alpha_docs} == {"doc-a1", "doc-a2"}

    alpha_services = repo.list_documents_by_organization(
        "org-alpha", category="services"
    )
    assert [d.id for d in alpha_services] == ["doc-a1"]

    beta_docs = repo.list_documents_by_organization("org-beta")
    assert [d.id for d in beta_docs] == ["doc-b1"]


def test_create_document_rejects_org_mismatch_and_duplicate_id():
    repo = KnowledgeRepository(FakeSupabaseClient())

    with pytest.raises(ValueError, match="organization_id"):
        repo.create_document("org-beta", make_document("doc-1", "org-alpha"))

    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    with pytest.raises(KnowledgeConflictError, match="already exists"):
        repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))


def test_retire_document_enforces_organization_and_hides_from_default_listing():
    repo = KnowledgeRepository(FakeSupabaseClient())
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))

    # Another org cannot retire org-alpha's document
    with pytest.raises(KnowledgeNotFoundError):
        repo.retire_document("org-beta", "doc-1")

    retired = repo.retire_document("org-alpha", "doc-1")
    assert retired.status == DocumentStatus.RETIRED

    assert repo.list_documents_by_organization("org-alpha") == []
    all_docs = repo.list_documents_by_organization("org-alpha", include_retired=True)
    assert [d.id for d in all_docs] == ["doc-1"]


# ============================================================
# VERSION CREATION, IMMUTABILITY & VERSION HISTORY
# ============================================================


def test_create_versions_and_retrieve_ordered_version_history():
    repo = KnowledgeRepository(FakeSupabaseClient())
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))

    assert repo.get_next_version_number("org-alpha", "doc-1") == 1

    v1 = repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))
    assert v1.version_number == 1
    assert v1.approval_status == ApprovalStatus.PENDING
    assert repo.get_next_version_number("org-alpha", "doc-1") == 2

    v2 = repo.create_version(
        "org-alpha",
        make_version("ver-2", "doc-1", "org-alpha", 2, filename="capabilities_v2.pdf"),
    )
    assert v2.version_number == 2

    history = repo.list_version_history("org-alpha", "doc-1")
    assert [v.version_number for v in history] == [1, 2]
    assert [v.id for v in history] == ["ver-1", "ver-2"]

    # Cross-org cannot see version or history
    assert repo.get_version("org-beta", "ver-1") is None
    assert repo.list_version_history("org-beta", "doc-1") == []


def test_create_version_prevents_overwriting_and_blocks_auto_approval():
    repo = KnowledgeRepository(FakeSupabaseClient())
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))

    # Cannot submit a version already marked APPROVED or REJECTED
    with pytest.raises(KnowledgeApprovalRuleError, match="pending approval"):
        repo.create_version(
            "org-alpha",
            make_version(
                "ver-auto",
                "doc-1",
                "org-alpha",
                1,
                approval_status=ApprovalStatus.APPROVED,
            ),
        )

    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))

    # Duplicate version_number must be rejected (immutability)
    with pytest.raises(KnowledgeVersionImmutableError, match="cannot be overwritten"):
        repo.create_version("org-alpha", make_version("ver-1-dup", "doc-1", "org-alpha", 1))

    # Cross-org version submission or cross-org storage path must be rejected
    with pytest.raises(ValueError, match="organization"):
        repo.create_version("org-beta", make_version("ver-2", "doc-1", "org-alpha", 2))

    bad_path_version = KnowledgeDocumentVersion(
        id="ver-bad-path",
        document_id="doc-1",
        organization_id="org-alpha",
        version_number=2,
        storage_path="org-beta/doc-1/ver-bad-path/file.pdf",
        original_filename="file.pdf",
        content_type=PDF_CONTENT_TYPE,
        file_size_bytes=512,
        sha256="b" * 64,
        uploaded_by="employee-1",
    )
    with pytest.raises(ValueError, match="organization"):
        repo.create_version("org-alpha", bad_path_version)


def test_create_version_rejected_for_missing_or_retired_parent_document():
    repo = KnowledgeRepository(FakeSupabaseClient())

    with pytest.raises(KnowledgeNotFoundError):
        repo.create_version("org-alpha", make_version("ver-1", "missing-doc", "org-alpha", 1))

    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    repo.retire_document("org-alpha", "doc-1")

    with pytest.raises(KnowledgeApprovalRuleError, match="retired"):
        repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))


def test_record_processing_result_respects_immutability():
    repo = KnowledgeRepository(FakeSupabaseClient())
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))

    completed = repo.record_processing_result(
        organization_id="org-alpha",
        version_id="ver-1",
        processing_status=ProcessingStatus.COMPLETED,
        extracted_data={"text": "Custom SaaS Development"},
    )
    assert completed.processing_status == ProcessingStatus.COMPLETED
    assert completed.extracted_data == {"text": "Custom SaaS Development"}
    assert completed.approval_status == ApprovalStatus.PENDING
    # Immutable file metadata untouched
    assert completed.sha256 == "a" * 64
    assert completed.version_number == 1

    # Once finalized (COMPLETED), processing result cannot be overwritten
    with pytest.raises(KnowledgeVersionImmutableError):
        repo.record_processing_result(
            organization_id="org-alpha",
            version_id="ver-1",
            processing_status=ProcessingStatus.FAILED,
            processing_error="Cannot overwrite completed version",
        )


# ============================================================
# REVIEW EVENTS (APPROVAL & REJECTION) & APPROVED-ONLY INVARIANT
# ============================================================


def test_record_approval_and_rejection_events_and_audit_history():
    repo = KnowledgeRepository(FakeSupabaseClient())
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))

    # v1: processed -> approved
    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))
    repo.record_processing_result(
        "org-alpha",
        "ver-1",
        ProcessingStatus.COMPLETED,
        extracted_data={"summary": "Verified services"},
    )

    approved_v1, approval_event = repo.record_approval(
        organization_id="org-alpha",
        document_id="doc-1",
        version_id="ver-1",
        actor_id="admin-1",
        notes="Reviewed and verified against official deck.",
    )
    assert approved_v1.approval_status == ApprovalStatus.APPROVED
    assert approved_v1.approved_by == "admin-1"
    assert approved_v1.approved_at is not None
    assert approval_event.action == "approved"
    assert approval_event.actor_id == "admin-1"
    assert approval_event.organization_id == "org-alpha"

    # Re-reviewing an already approved version is blocked (immutable decision)
    with pytest.raises(KnowledgeVersionImmutableError):
        repo.record_rejection(
            "org-alpha", "doc-1", "ver-1", "admin-1", notes="Late rejection"
        )

    # v2: rejected with required notes
    repo.create_version("org-alpha", make_version("ver-2", "doc-1", "org-alpha", 2))
    with pytest.raises(ValueError, match="review notes"):
        repo.record_rejection("org-alpha", "doc-1", "ver-2", "admin-1", notes="   ")

    rejected_v2, rejection_event = repo.record_rejection(
        organization_id="org-alpha",
        document_id="doc-1",
        version_id="ver-2",
        actor_id="admin-1",
        notes="Contains unverified compliance certification claim.",
    )
    assert rejected_v2.approval_status == ApprovalStatus.REJECTED
    assert rejected_v2.approved_by is None
    assert rejected_v2.approved_at is None
    assert rejection_event.action == "rejected"

    # Audit history contains both events in order, isolated by org
    events = repo.list_review_events("org-alpha", document_id="doc-1")
    assert [e.action for e in events] == ["approved", "rejected"]
    assert repo.list_review_events("org-beta", document_id="doc-1") == []


def test_cannot_approve_pending_processing_failed_or_retired_versions():
    repo = KnowledgeRepository(FakeSupabaseClient())
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))

    # Pending processing
    repo.create_version("org-alpha", make_version("ver-pending", "doc-1", "org-alpha", 1))
    with pytest.raises(KnowledgeApprovalRuleError, match="completed processing"):
        repo.record_approval("org-alpha", "doc-1", "ver-pending", "admin-1")

    # Failed processing
    repo.create_version("org-alpha", make_version("ver-failed", "doc-1", "org-alpha", 2))
    repo.record_processing_result(
        "org-alpha",
        "ver-failed",
        ProcessingStatus.FAILED,
        processing_error="Encrypted PDF",
    )
    with pytest.raises(KnowledgeApprovalRuleError, match="completed processing"):
        repo.record_approval("org-alpha", "doc-1", "ver-failed", "admin-1")

    # Retired parent document cannot be approved
    repo.create_document("org-alpha", make_document("doc-retired", "org-alpha"))
    repo.create_version(
        "org-alpha",
        make_version(
            "ver-ret",
            "doc-retired",
            "org-alpha",
            1,
            processing_status=ProcessingStatus.COMPLETED,
            extracted_data={"text": "Old content"},
        ),
    )
    repo.retire_document("org-alpha", "doc-retired")
    with pytest.raises(KnowledgeApprovalRuleError, match="retired"):
        repo.record_approval("org-alpha", "doc-retired", "ver-ret", "admin-1")


def test_approved_knowledge_strictly_excludes_pending_rejected_failed_retired_and_other_orgs():
    repo = KnowledgeRepository(FakeSupabaseClient())

    # Active document in org-alpha with mixed versions
    repo.create_document("org-alpha", make_document("doc-active", "org-alpha"))

    # v1: COMPLETED + APPROVED -> MUST appear
    repo.create_version("org-alpha", make_version("ver-approved", "doc-active", "org-alpha", 1))
    repo.record_processing_result(
        "org-alpha", "ver-approved", ProcessingStatus.COMPLETED, extracted_data={"ok": True}
    )
    repo.record_approval("org-alpha", "doc-active", "ver-approved", "admin-1")

    # v2: PENDING processing + PENDING approval -> MUST NOT appear
    repo.create_version("org-alpha", make_version("ver-pending", "doc-active", "org-alpha", 2))

    # v3: FAILED processing -> MUST NOT appear
    repo.create_version("org-alpha", make_version("ver-failed", "doc-active", "org-alpha", 3))
    repo.record_processing_result(
        "org-alpha", "ver-failed", ProcessingStatus.FAILED, processing_error="Corrupt file"
    )

    # v4: COMPLETED + REJECTED -> MUST NOT appear
    repo.create_version("org-alpha", make_version("ver-rejected", "doc-active", "org-alpha", 4))
    repo.record_processing_result(
        "org-alpha", "ver-rejected", ProcessingStatus.COMPLETED, extracted_data={"ok": False}
    )
    repo.record_rejection("org-alpha", "doc-active", "ver-rejected", "admin-1", notes="Outdated")

    # Retired document in org-alpha whose version WAS previously approved -> MUST NOT appear
    repo.create_document("org-alpha", make_document("doc-old", "org-alpha"))
    repo.create_version("org-alpha", make_version("ver-old-approved", "doc-old", "org-alpha", 1))
    repo.record_processing_result(
        "org-alpha", "ver-old-approved", ProcessingStatus.COMPLETED, extracted_data={"old": True}
    )
    repo.record_approval("org-alpha", "doc-old", "ver-old-approved", "admin-1")
    repo.retire_document("org-alpha", "doc-old")

    # Active approved document in org-beta -> MUST NOT appear for org-alpha
    repo.create_document("org-beta", make_document("doc-beta", "org-beta"))
    repo.create_version("org-beta", make_version("ver-beta", "doc-beta", "org-beta", 1))
    repo.record_processing_result(
        "org-beta", "ver-beta", ProcessingStatus.COMPLETED, extracted_data={"beta": True}
    )
    repo.record_approval("org-beta", "doc-beta", "ver-beta", "admin-beta")

    approved_alpha = repo.list_approved_versions("org-alpha")
    assert [v.id for v in approved_alpha] == ["ver-approved"]

    latest = repo.get_latest_approved_version("org-alpha", "doc-active")
    assert latest is not None and latest.id == "ver-approved"
    assert repo.get_latest_approved_version("org-alpha", "doc-old") is None

    # Retiring doc-active immediately removes it from approved knowledge
    repo.retire_document("org-alpha", "doc-active")
    assert repo.list_approved_versions("org-alpha") == []
    assert repo.get_latest_approved_version("org-alpha", "doc-active") is None


# ============================================================
# DEFENSE-IN-DEPTH & CREDENTIAL-SAFE ERROR HANDLING
# ============================================================


def test_repository_rejects_cross_org_row_returned_by_misconfigured_client():
    mock_client = MagicMock()
    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.execute.return_value = SimpleNamespace(
        data=[
            {
                "id": "doc-1",
                "organization_id": "org-other",
                "title": "Leaked Doc",
                "created_by": "u1",
                "status": "active",
            }
        ]
    )
    mock_client.table.return_value = query

    repo = KnowledgeRepository(mock_client)
    with pytest.raises(KnowledgeRepositoryError, match="Organization isolation mismatch"):
        repo.get_document("org-alpha", "doc-1")


def test_repository_sanitizes_sdk_errors_without_leaking_credentials():
    mock_client = MagicMock()
    secret = "sb-service-role-secret-jwt-12345"
    query = MagicMock()
    query.select.return_value = query
    query.eq.return_value = query
    query.order.return_value = query
    query.execute.side_effect = RuntimeError(f"PostgREST failed apiKey={secret}")
    mock_client.table.return_value = query

    repo = KnowledgeRepository(mock_client)
    with pytest.raises(KnowledgeRepositoryError) as exc_info:
        repo.list_documents_by_organization("org-alpha")

    assert secret not in str(exc_info.value)
    assert "Could not list knowledge documents." in str(exc_info.value)
