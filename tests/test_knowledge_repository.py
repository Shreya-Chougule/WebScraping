"""
Mocked unit tests for backend.src.knowledge.repository.

All Supabase table interactions are mocked in-memory; no live Supabase
connection, migrations, buckets, or Storage policies are touched.
"""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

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
    DELETE_UNVERSIONED_DOCUMENT_RPC,
    DOCUMENTS_TABLE,
    REVIEW_EVENTS_TABLE,
    REVIEW_VERSION_RPC,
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
        self._limit: int | None = None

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

    def limit(self, value: int):
        self._limit = value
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
            if self._table_name == DOCUMENTS_TABLE:
                record.setdefault("status", DocumentStatus.ACTIVE.value)
                record.setdefault("updated_at", record.get("created_at"))
            if self._table_name == VERSIONS_TABLE:
                record.setdefault("processing_status", ProcessingStatus.PENDING.value)
                record.setdefault("approval_status", ApprovalStatus.PENDING.value)
                record.setdefault("extracted_data", None)
                record.setdefault("processing_error", None)
                record.setdefault("approved_by", None)
                record.setdefault("approved_at", None)
                record.setdefault("review_notes", None)
                if any(
                    existing.get("document_id") == record.get("document_id")
                    and existing.get("version_number") == record.get("version_number")
                    for existing in rows
                ):
                    raise RuntimeError(
                        "duplicate key value violates unique constraint "
                        '"uq_knowledge_versions_doc_ver" (23505)'
                    )
                if any(
                    existing.get("storage_path") == record.get("storage_path")
                    for existing in rows
                ):
                    raise RuntimeError(
                        "duplicate key value violates unique constraint "
                        '"uq_knowledge_versions_storage_path" (23505)'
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
            if self._limit is not None:
                matched = matched[:self._limit]
            return SimpleNamespace(data=matched)

        if self._op == "update":
            updated = []
            for row in rows:
                if self._matches(row):
                    row.update(deepcopy(self._payload))
                    updated.append(deepcopy(row))
            return SimpleNamespace(data=updated)

        raise AssertionError(f"Unsupported operation: {self._op}")


class FakeRpcCall:
    """Simulates atomic PostgreSQL RPC execution with transaction rollback."""

    def __init__(self, client: "FakeSupabaseClient", fn_name: str, params: dict):
        self._client = client
        self._fn_name = fn_name
        self._params = deepcopy(params)

    def execute(self):
        self._client.rpc_calls.append((self._fn_name, deepcopy(self._params)))
        snapshot = deepcopy(self._client.store)
        try:
            if self._fn_name == REVIEW_VERSION_RPC:
                return SimpleNamespace(data=self._exec_review_rpc())
            if self._fn_name == DELETE_UNVERSIONED_DOCUMENT_RPC:
                return SimpleNamespace(data=self._exec_delete_unversioned_rpc())
            raise RuntimeError(f"Unknown RPC function: {self._fn_name}")
        except Exception:
            # Transactional rollback on any error inside the RPC
            self._client.store = snapshot
            raise

    def _exec_review_rpc(self) -> dict:
        org_id = self._params["p_organization_id"]
        doc_id = self._params["p_document_id"]
        ver_id = self._params["p_version_id"]
        actor_id = self._params["p_actor_id"]
        decision = self._params["p_decision"]
        notes = self._params.get("p_notes")
        event_id = self._params["p_event_id"]

        docs = self._client.store[DOCUMENTS_TABLE]
        doc = next(
            (d for d in docs if d["id"] == doc_id and d["organization_id"] == org_id),
            None,
        )
        if doc is None:
            raise RuntimeError("DOCUMENT_NOT_FOUND: document not found")
        if doc["status"] == DocumentStatus.RETIRED.value:
            raise RuntimeError("DOCUMENT_RETIRED: document is retired")

        versions = self._client.store[VERSIONS_TABLE]
        ver = next(
            (
                v
                for v in versions
                if v["id"] == ver_id
                and v["document_id"] == doc_id
                and v["organization_id"] == org_id
            ),
            None,
        )
        if ver is None:
            raise RuntimeError("VERSION_NOT_FOUND: version not found")
        if ver["approval_status"] != ApprovalStatus.PENDING.value:
            raise RuntimeError("VERSION_ALREADY_REVIEWED: review decision already recorded")
        if (
            decision == ApprovalStatus.APPROVED.value
            and ver["processing_status"] != ProcessingStatus.COMPLETED.value
        ):
            raise RuntimeError("PROCESSING_NOT_COMPLETED: processing not completed")

        decided_at = datetime.now(timezone.utc).isoformat()
        ver["approval_status"] = decision
        ver["approved_by"] = actor_id if decision == ApprovalStatus.APPROVED.value else None
        ver["approved_at"] = decided_at if decision == ApprovalStatus.APPROVED.value else None
        ver["review_notes"] = notes

        if self._client.fail_review_event_insert:
            raise RuntimeError("Simulated review event insert failure inside transaction")

        event_row = {
            "id": event_id,
            "document_id": doc_id,
            "version_id": ver_id,
            "organization_id": org_id,
            "actor_id": actor_id,
            "action": decision,
            "created_at": decided_at,
            "notes": notes,
        }
        self._client.store[REVIEW_EVENTS_TABLE].append(event_row)
        return {"version": deepcopy(ver), "review_event": deepcopy(event_row)}

    def _exec_delete_unversioned_rpc(self) -> bool:
        org_id = self._params["p_organization_id"]
        doc_id = self._params["p_document_id"]
        actor_id = self._params["p_actor_id"]
        docs = self._client.store[DOCUMENTS_TABLE]
        versions = self._client.store[VERSIONS_TABLE]

        target_index = next(
            (
                idx
                for idx, d in enumerate(docs)
                if d["id"] == doc_id
                and d["organization_id"] == org_id
                and d["created_by"] == actor_id
            ),
            None,
        )
        if target_index is None:
            return False

        has_versions = any(
            v["document_id"] == doc_id and v["organization_id"] == org_id
            for v in versions
        )
        if has_versions:
            return False

        docs.pop(target_index)
        return True


class FakeSupabaseClient:
    """In-memory mock Supabase client supporting .table(...) and transactional .rpc(...)."""

    def __init__(self):
        self.store: dict[str, list[dict]] = {
            DOCUMENTS_TABLE: [],
            VERSIONS_TABLE: [],
            REVIEW_EVENTS_TABLE: [],
        }
        self.queries: list[tuple[str, FakeTableQuery]] = []
        self.rpc_calls: list[tuple[str, dict]] = []
        self.fail_review_event_insert: bool = False

    def table(self, table_name: str) -> FakeTableQuery:
        query = FakeTableQuery(self.store, table_name)
        self.queries.append((table_name, query))
        return query

    def rpc(self, fn_name: str, params: dict) -> FakeRpcCall:
        return FakeRpcCall(self, fn_name, params)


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

    limited_docs = repo.list_documents_by_organization("org-alpha", limit=1)
    assert len(limited_docs) == 1

    alpha_services = repo.list_documents_by_organization(
        "org-alpha", category="services"
    )
    assert [d.id for d in alpha_services] == ["doc-a1"]

    beta_docs = repo.list_documents_by_organization("org-beta")
    assert [d.id for d in beta_docs] == ["doc-b1"]

    with pytest.raises(ValueError):
        repo.list_documents_by_organization("org-alpha", limit=101)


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


def test_repository_inserts_cannot_set_document_retirement_or_version_review_state():
    client = FakeSupabaseClient()
    repo = KnowledgeRepository(client)

    with pytest.raises(KnowledgeApprovalRuleError, match="start active"):
        repo.create_document(
            "org-alpha",
            make_document("retired-at-insert", "org-alpha", status=DocumentStatus.RETIRED),
        )

    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    document_payload = client.queries[-1][1]._payload
    assert "status" not in document_payload
    assert "updated_at" not in document_payload

    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))
    version_payload = client.queries[-1][1]._payload
    assert "approval_status" not in version_payload
    assert "approved_by" not in version_payload
    assert "approved_at" not in version_payload
    assert "processing_status" not in version_payload
    assert "extracted_data" not in version_payload

    with pytest.raises(KnowledgeApprovalRuleError, match="pending processing"):
        repo.create_version(
            "org-alpha",
            make_version(
                "ver-completed",
                "doc-1",
                "org-alpha",
                2,
                processing_status=ProcessingStatus.COMPLETED,
            ),
        )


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
        ),
    )
    repo.record_processing_result(
        "org-alpha",
        "ver-ret",
        ProcessingStatus.COMPLETED,
        extracted_data={"text": "Old content"},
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


# ============================================================
# PR #2 SAFEGUARDS: ATOMIC RPC, CONCURRENCY, DB UNIQUENESS, ATOMIC CLEANUP
# ============================================================


def test_review_decision_uses_atomic_rpc_and_rolls_back_on_event_insert_failure():
    client = FakeSupabaseClient()
    repo = KnowledgeRepository(client)
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))
    repo.record_processing_result(
        "org-alpha", "ver-1", ProcessingStatus.COMPLETED, extracted_data={"ok": True}
    )

    # Simulate failure inserting the review audit event inside the DB transaction
    client.fail_review_event_insert = True
    with pytest.raises(KnowledgeRepositoryError, match="Could not record the review decision"):
        repo.record_approval("org-alpha", "doc-1", "ver-1", "admin-1")

    # Transaction rolled back: version MUST still be PENDING and zero review events exist
    version_after = repo.get_version("org-alpha", "ver-1")
    assert version_after is not None
    assert version_after.approval_status == ApprovalStatus.PENDING
    assert version_after.approved_by is None
    assert repo.list_review_events("org-alpha", document_id="doc-1") == []
    assert client.rpc_calls[-1][0] == REVIEW_VERSION_RPC


def test_concurrent_approval_and_rejection_only_first_succeeds_and_second_conflicts():
    client = FakeSupabaseClient()
    repo = KnowledgeRepository(client)
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))
    repo.record_processing_result(
        "org-alpha", "ver-1", ProcessingStatus.COMPLETED, extracted_data={"ok": True}
    )

    # First reviewer approves while PENDING -> succeeds
    approved, event = repo.record_approval("org-alpha", "doc-1", "ver-1", "admin-1")
    assert approved.approval_status == ApprovalStatus.APPROVED
    assert event.actor_id == "admin-1"

    # Second concurrent reviewer attempts approval or rejection -> conflict error
    with pytest.raises(KnowledgeConflictError) as approve_exc:
        repo.record_approval("org-alpha", "doc-1", "ver-1", "admin-2")
    assert isinstance(approve_exc.value, KnowledgeVersionImmutableError)

    with pytest.raises(KnowledgeConflictError) as reject_exc:
        repo.record_rejection(
            "org-alpha", "doc-1", "ver-1", "admin-2", notes="Concurrent rejection"
        )
    assert isinstance(reject_exc.value, KnowledgeVersionImmutableError)

    # Only the first review event was recorded and approval stayed owned by admin-1
    events = repo.list_review_events("org-alpha", document_id="doc-1")
    assert len(events) == 1
    assert events[0].actor_id == "admin-1"
    current = repo.get_version("org-alpha", "ver-1")
    assert current is not None and current.approved_by == "admin-1"


def test_database_unique_constraint_protects_version_number_even_under_race():
    client = FakeSupabaseClient()
    repo = KnowledgeRepository(client)
    repo.create_document("org-alpha", make_document("doc-1", "org-alpha"))
    repo.create_version("org-alpha", make_version("ver-1", "doc-1", "org-alpha", 1))

    # Simulate a race where the read-before-insert check returns [] right before
    # another worker inserts version 1, so the DB UNIQUE(document_id, version_number)
    # constraint must catch the duplicate on INSERT.
    with patch.object(repo, "list_version_history", return_value=[]):
        with pytest.raises(KnowledgeConflictError) as exc_info:
            repo.create_version(
                "org-alpha",
                make_version("ver-1-raced", "doc-1", "org-alpha", 1, filename="race.pdf"),
            )

    assert isinstance(exc_info.value, KnowledgeVersionImmutableError)
    assert len(client.store[VERSIONS_TABLE]) == 1


def test_delete_document_if_unversioned_is_atomic_and_respects_org_and_versions():
    client = FakeSupabaseClient()
    repo = KnowledgeRepository(client)

    repo.create_document("org-alpha", make_document("doc-empty", "org-alpha"))
    repo.create_document("org-alpha", make_document("doc-keep", "org-alpha"))
    repo.create_document("org-alpha", make_document("doc-versioned", "org-alpha"))
    repo.create_version(
        "org-alpha", make_version("ver-1", "doc-versioned", "org-alpha", 1)
    )
    repo.create_document("org-beta", make_document("doc-beta-empty", "org-beta"))

    # Cross-org cleanup must NOT delete org-alpha's document
    assert repo.delete_document_if_unversioned(
        "org-beta", "doc-empty", "user-1"
    ) is False
    assert repo.get_document("org-alpha", "doc-empty") is not None

    assert repo.delete_document_if_unversioned(
        "org-alpha", "doc-empty", "other-user"
    ) is False
    assert repo.get_document("org-alpha", "doc-empty") is not None

    # Versioned document must NOT be deleted
    assert repo.delete_document_if_unversioned(
        "org-alpha", "doc-versioned", "user-1"
    ) is False
    assert repo.get_document("org-alpha", "doc-versioned") is not None

    # Unversioned document in the owning org IS atomically deleted via RPC
    assert repo.delete_document_if_unversioned(
        "org-alpha", "doc-empty", "user-1"
    ) is True
    assert client.rpc_calls[-1] == (
        DELETE_UNVERSIONED_DOCUMENT_RPC,
        {
            "p_organization_id": "org-alpha",
            "p_document_id": "doc-empty",
            "p_actor_id": "user-1",
        },
    )
    assert repo.get_document("org-alpha", "doc-empty") is None

    # Unrelated documents remain completely intact
    assert repo.get_document("org-alpha", "doc-keep") is not None
    assert repo.get_document("org-alpha", "doc-versioned") is not None
    assert repo.get_document("org-beta", "doc-beta-empty") is not None


def test_delete_document_if_unversioned_sanitizes_rpc_errors():
    mock_client = MagicMock()
    secret = "sb-service-role-cleanup-secret"
    mock_client.rpc.return_value.execute.side_effect = RuntimeError(
        f"RPC error key={secret}"
    )

    repo = KnowledgeRepository(mock_client)
    with pytest.raises(KnowledgeRepositoryError) as exc_info:
        repo.delete_document_if_unversioned("org-alpha", "doc-1", "user-1")

    assert secret not in str(exc_info.value)
    assert "Could not clean up the unversioned knowledge document." in str(exc_info.value)


def test_proposed_sql_and_storage_policy_files_meet_security_safeguards():
    proposals_dir = (
        Path(__file__).resolve().parents[1]
        / "backend"
        / "src"
        / "knowledge"
        / "proposals"
    )
    migration_sql = (proposals_dir / "06_company_knowledge_base.sql").read_text(
        encoding="utf-8"
    )
    storage_sql = (proposals_dir / "storage_company_knowledge_policies.sql").read_text(
        encoding="utf-8"
    )
    normalized_migration_sql = " ".join(migration_sql.lower().split())
    normalized_storage_sql = " ".join(storage_sql.lower().split())

    # All three tables + non-redundant unique constraints + matching composite FKs
    assert "public.knowledge_documents" in migration_sql
    assert "public.knowledge_document_versions" in migration_sql
    assert "public.knowledge_review_events" in migration_sql
    assert "UNIQUE (id, organization_id)" in migration_sql
    assert "FOREIGN KEY (document_id, organization_id)" in migration_sql
    assert "UNIQUE (document_id, version_number)" in migration_sql
    assert "UNIQUE (organization_id, document_id, version_number)" not in migration_sql
    assert "UNIQUE (id, document_id, organization_id)" in migration_sql
    assert "FOREIGN KEY (version_id, document_id, organization_id)" in migration_sql

    # RPC security safeguards: safe search_path + service_role execute only
    assert "public.review_knowledge_document_version" in migration_sql
    assert "public.delete_knowledge_document_if_unversioned" in migration_sql
    assert "SET search_path = ''" in migration_sql
    assert migration_sql.count("SECURITY DEFINER") == 2
    assert "CREATE OR REPLACE FUNCTION" not in migration_sql
    assert "CREATE TABLE IF NOT EXISTS public.knowledge_" not in migration_sql
    assert "knowledge_object_name_collision" in migration_sql
    assert "least-privileged" in migration_sql
    assert "REVOKE ALL ON FUNCTION public.review_knowledge_document_version" in migration_sql
    assert "GRANT EXECUTE ON FUNCTION public.review_knowledge_document_version" in migration_sql
    assert "TO service_role;" in migration_sql
    assert "AND v.approval_status = 'pending'" in migration_sql
    assert "m.status = 'active'" in migration_sql
    assert "m.role = 'admin'" in migration_sql
    assert "d.created_by = p_actor_id" in migration_sql
    assert "public.organization_memberships(organization_id, user_id)" in migration_sql
    assert "GRANT UPDATE (processing_status, extracted_data, processing_error)" in migration_sql
    assert "approval_status" not in migration_sql[
        migration_sql.index("GRANT UPDATE (processing_status") :
        migration_sql.index("ON TABLE public.knowledge_document_versions")
    ]
    assert "GRANT SELECT ON TABLE public.knowledge_review_events TO service_role" in migration_sql
    assert "GRANT INSERT" not in migration_sql[
        migration_sql.index("public.knowledge_review_events TO service_role;") :
        migration_sql.index("CREATE FUNCTION public.prevent_knowledge_review_event_mutation")
    ]
    assert "UUID, UUID, UUID\n) TO service_role;" in migration_sql
    assert "knowledge_membership_composite_key_required" in migration_sql
    assert "GRANT INSERT" in migration_sql
    assert "approval_status" not in normalized_migration_sql[
        normalized_migration_sql.index(
            "grant insert ( id, document_id, organization_id, version_number"
        ) :
        normalized_migration_sql.index(
            ") on table public.knowledge_document_versions to service_role"
        )
    ]

    # Private Storage bucket & service_role-only immutable policies (no UPDATE policy)
    assert "'company-knowledge'" in storage_sql
    assert "FALSE," in storage_sql
    assert "FOR UPDATE" not in storage_sql
    assert "TO service_role" in storage_sql
    assert "TO anon" not in storage_sql
    assert "TO authenticated" not in storage_sql
    assert "ON CONFLICT (id) DO NOTHING" in storage_sql
    assert "on conflict (id) do update" not in normalized_storage_sql
    assert "company_knowledge_policy_name_collision" in normalized_storage_sql
    assert "DROP POLICY" not in normalized_storage_sql
    assert normalized_storage_sql.count(
        "split_part(name, '/', 4) = trim(split_part(name, '/', 4))"
    ) == 3
