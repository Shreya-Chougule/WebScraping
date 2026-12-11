"""
Isolated Supabase persistence repository for the ScrapeScout Company Knowledge Base.

Manages:
- Knowledge documents (`knowledge_documents`)
- Immutable document versions (`knowledge_document_versions`)
- Append-only review audit events (`knowledge_review_events`)

Security & integrity invariants:
- Uses an injected Supabase client (never reads or exposes credentials).
- Enforces explicit `organization_id` scoping on every read and write.
- Keeps submitted document versions immutable (no overwriting file/content
  metadata, no duplicate version numbers, no auto-approval on submission).
- Never treats pending, processing, failed, rejected, or retired documents/versions
  as approved knowledge.
- Does not create or execute database migrations, buckets, or Storage policies.
"""

from datetime import datetime, timezone
from typing import Any
import uuid

from backend.src.knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeReviewEvent,
    ProcessingStatus,
)
from backend.src.knowledge.storage_service import KnowledgeStorageService


DOCUMENTS_TABLE = "knowledge_documents"
VERSIONS_TABLE = "knowledge_document_versions"
REVIEW_EVENTS_TABLE = "knowledge_review_events"
MAX_DOCUMENT_LIST_LIMIT = 100

REVIEW_VERSION_RPC = "review_knowledge_document_version"
DELETE_UNVERSIONED_DOCUMENT_RPC = "delete_knowledge_document_if_unversioned"

_DUPLICATE_KEY_MARKERS = (
    "23505",
    "duplicate key",
    "unique constraint",
    "uq_knowledge_versions_doc_ver",
    "uq_knowledge_versions_storage_path",
    "already exists",
)

_ALREADY_REVIEWED_MARKERS = (
    "version_already_reviewed",
    "already been reviewed",
    "already reviewed",
    "review conflict",
)

_NOT_FOUND_MARKERS = (
    "document_not_found",
    "version_not_found",
)

_APPROVAL_RULE_MARKERS = (
    "document_retired",
    "processing_not_completed",
)


class KnowledgeRepositoryError(RuntimeError):
    """Base error raised when a Knowledge Base persistence operation fails."""


class KnowledgeNotFoundError(KnowledgeRepositoryError):
    """Raised when a document or version is not found in the organization."""


class KnowledgeConflictError(KnowledgeRepositoryError):
    """Raised when a persistence operation violates a uniqueness or concurrency rule."""


class KnowledgeVersionImmutableError(KnowledgeConflictError):
    """Raised when attempting to overwrite or mutate an immutable version or decision."""


class KnowledgeApprovalRuleError(KnowledgeRepositoryError):
    """Raised when a review/approval action violates Knowledge Base policy."""


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or _has_control_chars(value) or not value.strip():
        raise ValueError(f"Valid {field_name} is required.")
    return value.strip()


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        cleaned = value.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(cleaned)
        except ValueError as exc:
            raise KnowledgeRepositoryError(
                "Repository returned an invalid timestamp."
            ) from exc
    raise KnowledgeRepositoryError("Repository returned an invalid timestamp.")


def _serialize_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _is_duplicate_key_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _DUPLICATE_KEY_MARKERS)


def _matches_any_marker(exc: Exception, markers: tuple[str, ...]) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in markers)


def _row_to_document(row: dict[str, Any], expected_org_id: str) -> KnowledgeDocument:
    if not isinstance(row, dict):
        raise KnowledgeRepositoryError("Repository returned an invalid document row.")

    org_id = str(row.get("organization_id") or "").strip()
    if org_id != expected_org_id:
        raise KnowledgeRepositoryError(
            "Organization isolation mismatch while reading document."
        )

    try:
        status = DocumentStatus(row.get("status", DocumentStatus.ACTIVE.value))
    except ValueError as exc:
        raise KnowledgeRepositoryError("Invalid document status in storage.") from exc

    return KnowledgeDocument(
        id=str(row["id"]),
        organization_id=org_id,
        title=str(row["title"]),
        created_by=str(row["created_by"]),
        status=status,
        description=row.get("description"),
        category=row.get("category"),
        created_at=_parse_datetime(row.get("created_at")),
        updated_at=_parse_datetime(row.get("updated_at")),
    )


def _row_to_version(
    row: dict[str, Any],
    expected_org_id: str,
) -> KnowledgeDocumentVersion:
    if not isinstance(row, dict):
        raise KnowledgeRepositoryError("Repository returned an invalid version row.")

    org_id = str(row.get("organization_id") or "").strip()
    if org_id != expected_org_id:
        raise KnowledgeRepositoryError(
            "Organization isolation mismatch while reading document version."
        )

    try:
        processing_status = ProcessingStatus(
            row.get("processing_status", ProcessingStatus.PENDING.value)
        )
        approval_status = ApprovalStatus(
            row.get("approval_status", ApprovalStatus.PENDING.value)
        )
    except ValueError as exc:
        raise KnowledgeRepositoryError(
            "Invalid version status in storage."
        ) from exc

    return KnowledgeDocumentVersion(
        id=str(row["id"]),
        document_id=str(row["document_id"]),
        organization_id=org_id,
        version_number=int(row["version_number"]),
        storage_path=str(row["storage_path"]),
        original_filename=str(row["original_filename"]),
        content_type=str(row["content_type"]),
        file_size_bytes=int(row["file_size_bytes"]),
        sha256=str(row["sha256"]),
        uploaded_by=str(row["uploaded_by"]),
        processing_status=processing_status,
        approval_status=approval_status,
        extracted_data=row.get("extracted_data"),
        processing_error=row.get("processing_error"),
        approved_by=row.get("approved_by"),
        approved_at=_parse_datetime(row.get("approved_at")),
        uploaded_at=_parse_datetime(row.get("uploaded_at")),
        review_notes=row.get("review_notes"),
    )


def _row_to_review_event(
    row: dict[str, Any],
    expected_org_id: str,
) -> KnowledgeReviewEvent:
    if not isinstance(row, dict):
        raise KnowledgeRepositoryError("Repository returned an invalid review row.")

    org_id = str(row.get("organization_id") or "").strip()
    if org_id != expected_org_id:
        raise KnowledgeRepositoryError(
            "Organization isolation mismatch while reading review event."
        )

    created_at = _parse_datetime(row.get("created_at"))
    if created_at is None:
        raise KnowledgeRepositoryError("Review event is missing created_at timestamp.")

    return KnowledgeReviewEvent(
        id=str(row["id"]),
        document_id=str(row["document_id"]),
        version_id=str(row["version_id"]),
        organization_id=org_id,
        actor_id=str(row["actor_id"]),
        action=str(row["action"]),
        created_at=created_at,
        notes=row.get("notes"),
    )


class KnowledgeRepository:
    """Organization-scoped persistence layer for Knowledge Base entities."""

    is_persistent = True

    def __init__(self, supabase_client: Any):
        if supabase_client is None or not hasattr(supabase_client, "table"):
            raise ValueError(
                "A valid Supabase client with table support is required."
            )
        self._client = supabase_client

    # ============================================================
    # DOCUMENT OPERATIONS
    # ============================================================

    def create_document(
        self,
        organization_id: str,
        document: KnowledgeDocument,
    ) -> KnowledgeDocument:
        """Persist a new KnowledgeDocument scoped to the given organization."""
        org_id = _require_non_empty(organization_id, "organization_id")

        if not isinstance(document, KnowledgeDocument):
            raise ValueError("A KnowledgeDocument instance is required.")

        doc_id = _require_non_empty(document.id, "document.id")
        doc_org_id = _require_non_empty(
            document.organization_id,
            "document.organization_id",
        )
        if doc_org_id != org_id:
            raise ValueError(
                "Document organization_id does not match the requested organization."
            )

        title = _require_non_empty(document.title, "document.title")
        created_by = _require_non_empty(document.created_by, "document.created_by")
        if document.status != DocumentStatus.ACTIVE:
            raise KnowledgeApprovalRuleError(
                "New knowledge documents must start active."
            )

        created_at = document.created_at or datetime.now(timezone.utc)

        payload = {
            "id": doc_id,
            "organization_id": org_id,
            "title": title,
            "created_by": created_by,
            "description": document.description,
            "category": document.category,
            "created_at": _serialize_datetime(created_at),
        }

        try:
            response = (
                self._client.table(DOCUMENTS_TABLE)
                .insert(payload)
                .execute()
            )
        except Exception as exc:
            if _is_duplicate_key_error(exc):
                raise KnowledgeConflictError(
                    "A knowledge document with this ID already exists."
                ) from exc
            raise KnowledgeRepositoryError(
                "Could not create the knowledge document."
            ) from exc

        rows = getattr(response, "data", None) or []
        if not rows:
            raise KnowledgeRepositoryError(
                "Document creation returned no persisted record."
            )

        return _row_to_document(rows[0], org_id)

    def get_document(
        self,
        organization_id: str,
        document_id: str,
    ) -> KnowledgeDocument | None:
        """Retrieve a single document scoped strictly to organization_id."""
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")

        try:
            response = (
                self._client.table(DOCUMENTS_TABLE)
                .select("*")
                .eq("organization_id", org_id)
                .eq("id", doc_id)
                .execute()
            )
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not retrieve the knowledge document."
            ) from exc

        rows = getattr(response, "data", None) or []
        if not rows:
            return None

        return _row_to_document(rows[0], org_id)

    def list_documents_by_organization(
        self,
        organization_id: str,
        status: DocumentStatus | None = None,
        category: str | None = None,
        include_retired: bool = False,
        limit: int | None = None,
    ) -> list[KnowledgeDocument]:
        """List all knowledge documents belonging to one organization."""
        org_id = _require_non_empty(organization_id, "organization_id")
        if limit is not None and (
            not isinstance(limit, int)
            or isinstance(limit, bool)
            or limit < 1
            or limit > MAX_DOCUMENT_LIST_LIMIT
        ):
            raise ValueError(
                f"limit must be between 1 and {MAX_DOCUMENT_LIST_LIMIT}."
            )

        try:
            query = (
                self._client.table(DOCUMENTS_TABLE)
                .select("*")
                .eq("organization_id", org_id)
            )
            if status is not None:
                query = query.eq("status", status.value)
            elif not include_retired:
                query = query.eq("status", DocumentStatus.ACTIVE.value)

            if category is not None and category.strip():
                query = query.eq("category", category.strip())

            query = query.order("created_at", desc=True)
            if limit is not None:
                query = query.limit(limit)
            response = query.execute()
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not list knowledge documents."
            ) from exc

        rows = getattr(response, "data", None) or []
        documents = [_row_to_document(row, org_id) for row in rows]

        # Defense-in-depth post-filtering
        if status is not None:
            documents = [doc for doc in documents if doc.status == status]
        elif not include_retired:
            documents = [
                doc for doc in documents if doc.status == DocumentStatus.ACTIVE
            ]

        if category is not None and category.strip():
            target_category = category.strip()
            documents = [
                doc for doc in documents if doc.category == target_category
            ]

        return documents

    def retire_document(
        self,
        organization_id: str,
        document_id: str,
    ) -> KnowledgeDocument:
        """
        Retire an organization's knowledge document.

        Retired documents and all of their versions are immediately excluded
        from approved knowledge retrieval.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")

        existing = self.get_document(org_id, doc_id)
        if existing is None:
            raise KnowledgeNotFoundError("Knowledge document was not found.")

        updated_at = datetime.now(timezone.utc)

        try:
            response = (
                self._client.table(DOCUMENTS_TABLE)
                .update(
                    {
                        "status": DocumentStatus.RETIRED.value,
                        "updated_at": _serialize_datetime(updated_at),
                    }
                )
                .eq("organization_id", org_id)
                .eq("id", doc_id)
                .execute()
            )
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not retire the knowledge document."
            ) from exc

        rows = getattr(response, "data", None) or []
        if not rows:
            raise KnowledgeNotFoundError("Knowledge document was not found.")

        return _row_to_document(rows[0], org_id)

    def delete_document_if_unversioned(
        self,
        organization_id: str,
        document_id: str,
        actor_id: str,
    ) -> bool:
        """
        Atomically delete a newly created document ONLY if it belongs to
        `organization_id`, was created by the active `actor_id`, and has zero
        persisted versions.

        Delegates to a PostgreSQL RPC function (`delete_knowledge_document_if_unversioned`)
        so checking for versions and deleting the document execute atomically
        inside one database transaction without a check-then-delete race.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")
        user_id = _require_non_empty(actor_id, "actor_id")

        if not hasattr(self._client, "rpc"):
            raise KnowledgeRepositoryError(
                "Atomic cleanup requires a Supabase client with RPC support."
            )

        try:
            response = (
                self._client.rpc(
                    DELETE_UNVERSIONED_DOCUMENT_RPC,
                    {
                        "p_organization_id": org_id,
                        "p_document_id": doc_id,
                        "p_actor_id": user_id,
                    },
                )
                .execute()
            )
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not clean up the unversioned knowledge document."
            ) from exc

        data = getattr(response, "data", None)
        if isinstance(data, bool):
            return data
        if isinstance(data, list) and data and isinstance(data[0], bool):
            return data[0]
        if isinstance(data, dict) and isinstance(data.get("deleted"), bool):
            return data["deleted"]

        raise KnowledgeRepositoryError(
            "Atomic cleanup RPC returned an invalid response."
        )

    # ============================================================
    # DOCUMENT VERSION OPERATIONS (IMMUTABLE SUBMISSIONS)
    # ============================================================

    def get_next_version_number(
        self,
        organization_id: str,
        document_id: str,
    ) -> int:
        """Return the next sequential version number for an organization's document."""
        history = self.list_version_history(organization_id, document_id)
        if not history:
            return 1
        return max(item.version_number for item in history) + 1

    def create_version(
        self,
        organization_id: str,
        version: KnowledgeDocumentVersion,
    ) -> KnowledgeDocumentVersion:
        """
        Create a new immutable document version.

        Enforces:
        - Organization scoping on the version, parent document, and storage path.
        - Parent document exists and is ACTIVE (cannot add versions to retired docs).
        - New versions always enter as ApprovalStatus.PENDING (never auto-approved).
        - Existing version numbers cannot be overwritten.
        """
        org_id = _require_non_empty(organization_id, "organization_id")

        if not isinstance(version, KnowledgeDocumentVersion):
            raise ValueError("A KnowledgeDocumentVersion instance is required.")

        version_id = _require_non_empty(version.id, "version.id")
        doc_id = _require_non_empty(version.document_id, "version.document_id")
        ver_org_id = _require_non_empty(
            version.organization_id,
            "version.organization_id",
        )
        if ver_org_id != org_id:
            raise ValueError(
                "Version organization_id does not match the requested organization."
            )

        if (
            not isinstance(version.version_number, int)
            or isinstance(version.version_number, bool)
            or version.version_number < 1
        ):
            raise ValueError("version_number must be a positive integer.")

        if (
            not isinstance(version.file_size_bytes, int)
            or isinstance(version.file_size_bytes, bool)
            or version.file_size_bytes <= 0
        ):
            raise ValueError("file_size_bytes must be a positive integer.")

        validated_path = KnowledgeStorageService.validate_storage_path(
            version.storage_path,
            organization_id=org_id,
        )
        original_filename = _require_non_empty(
            version.original_filename,
            "version.original_filename",
        )
        content_type = _require_non_empty(
            version.content_type,
            "version.content_type",
        )
        sha256 = _require_non_empty(version.sha256, "version.sha256")
        uploaded_by = _require_non_empty(
            version.uploaded_by,
            "version.uploaded_by",
        )

        # Never allow submitted versions to bypass admin review.
        if version.approval_status != ApprovalStatus.PENDING:
            raise KnowledgeApprovalRuleError(
                "Newly submitted document versions must start with pending approval."
            )
        if version.processing_status != ProcessingStatus.PENDING:
            raise KnowledgeApprovalRuleError(
                "Newly submitted document versions must start pending processing."
            )

        parent_doc = self.get_document(org_id, doc_id)
        if parent_doc is None:
            raise KnowledgeNotFoundError(
                "Parent knowledge document was not found in this organization."
            )
        if parent_doc.status == DocumentStatus.RETIRED:
            raise KnowledgeApprovalRuleError(
                "Cannot submit a new version for a retired document."
            )

        existing_versions = self.list_version_history(org_id, doc_id)
        if any(
            existing.version_number == version.version_number
            or existing.id == version_id
            for existing in existing_versions
        ):
            raise KnowledgeVersionImmutableError(
                "Document version already exists and cannot be overwritten."
            )

        uploaded_at = version.uploaded_at or datetime.now(timezone.utc)

        payload = {
            "id": version_id,
            "document_id": doc_id,
            "organization_id": org_id,
            "version_number": version.version_number,
            "storage_path": validated_path,
            "original_filename": original_filename,
            "content_type": content_type,
            "file_size_bytes": version.file_size_bytes,
            "sha256": sha256,
            "uploaded_by": uploaded_by,
            "uploaded_at": _serialize_datetime(uploaded_at),
        }

        try:
            response = (
                self._client.table(VERSIONS_TABLE)
                .insert(payload)
                .execute()
            )
        except Exception as exc:
            if _is_duplicate_key_error(exc):
                raise KnowledgeVersionImmutableError(
                    "Document version already exists and cannot be overwritten."
                ) from exc
            raise KnowledgeRepositoryError(
                "Could not create the document version."
            ) from exc

        rows = getattr(response, "data", None) or []
        if not rows:
            raise KnowledgeRepositoryError(
                "Version creation returned no persisted record."
            )

        return _row_to_version(rows[0], org_id)

    def get_version(
        self,
        organization_id: str,
        version_id: str,
    ) -> KnowledgeDocumentVersion | None:
        """Retrieve one document version scoped strictly to organization_id."""
        org_id = _require_non_empty(organization_id, "organization_id")
        ver_id = _require_non_empty(version_id, "version_id")

        try:
            response = (
                self._client.table(VERSIONS_TABLE)
                .select("*")
                .eq("organization_id", org_id)
                .eq("id", ver_id)
                .execute()
            )
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not retrieve the document version."
            ) from exc

        rows = getattr(response, "data", None) or []
        if not rows:
            return None

        return _row_to_version(rows[0], org_id)

    def list_version_history(
        self,
        organization_id: str,
        document_id: str,
    ) -> list[KnowledgeDocumentVersion]:
        """Return all versions for a document in ascending version_number order."""
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")

        try:
            response = (
                self._client.table(VERSIONS_TABLE)
                .select("*")
                .eq("organization_id", org_id)
                .eq("document_id", doc_id)
                .order("version_number", desc=False)
                .execute()
            )
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not retrieve document version history."
            ) from exc

        rows = getattr(response, "data", None) or []
        versions = [_row_to_version(row, org_id) for row in rows]
        versions.sort(key=lambda item: item.version_number)
        return versions

    def record_processing_result(
        self,
        organization_id: str,
        version_id: str,
        processing_status: ProcessingStatus,
        extracted_data: dict[str, Any] | None = None,
        processing_error: str | None = None,
    ) -> KnowledgeDocumentVersion:
        """
        Record extraction outcome for a pending/processing version without
        mutating immutable file metadata or approval status.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        ver_id = _require_non_empty(version_id, "version_id")

        if processing_status not in (
            ProcessingStatus.PROCESSING,
            ProcessingStatus.COMPLETED,
            ProcessingStatus.FAILED,
        ):
            raise ValueError(
                "processing_status must be processing, completed, or failed."
            )

        existing = self.get_version(org_id, ver_id)
        if existing is None:
            raise KnowledgeNotFoundError("Document version was not found.")

        if existing.approval_status != ApprovalStatus.PENDING:
            raise KnowledgeVersionImmutableError(
                "Cannot modify processing output after a review decision."
            )

        if existing.processing_status in (
            ProcessingStatus.COMPLETED,
            ProcessingStatus.FAILED,
        ):
            raise KnowledgeVersionImmutableError(
                "Processing result for this document version is already finalized."
            )

        if processing_status == ProcessingStatus.COMPLETED and extracted_data is None:
            raise ValueError(
                "extracted_data is required when marking processing as completed."
            )

        if processing_status == ProcessingStatus.FAILED and (
            not isinstance(processing_error, str) or not processing_error.strip()
        ):
            raise ValueError(
                "processing_error is required when marking processing as failed."
            )

        update_payload = {
            "processing_status": processing_status.value,
            "extracted_data": (
                extracted_data
                if processing_status == ProcessingStatus.COMPLETED
                else None
            ),
            "processing_error": (
                processing_error.strip()
                if processing_status == ProcessingStatus.FAILED
                and isinstance(processing_error, str)
                else None
            ),
        }

        try:
            response = (
                self._client.table(VERSIONS_TABLE)
                .update(update_payload)
                .eq("organization_id", org_id)
                .eq("id", ver_id)
                .eq("approval_status", ApprovalStatus.PENDING.value)
                .execute()
            )
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not record document processing result."
            ) from exc

        rows = getattr(response, "data", None) or []
        if not rows:
            raise KnowledgeVersionImmutableError(
                "Document version could not be updated because it is no longer pending."
            )

        return _row_to_version(rows[0], org_id)

    # ============================================================
    # REVIEW DECISIONS & AUDIT HISTORY (ATOMIC TRANSACTIONAL RPC)
    # ============================================================

    def _record_review_decision(
        self,
        organization_id: str,
        document_id: str,
        version_id: str,
        actor_id: str,
        decision: ApprovalStatus,
        notes: str | None = None,
    ) -> tuple[KnowledgeDocumentVersion, KnowledgeReviewEvent]:
        """
        Atomically transition a PENDING version to APPROVED or REJECTED and
        insert its KnowledgeReviewEvent inside a single PostgreSQL RPC transaction.

        Concurrency protection:
        The RPC updates the version ONLY when `approval_status = 'pending'`.
        Concurrent or duplicate review attempts raise KnowledgeVersionImmutableError
        (subclass of KnowledgeConflictError) with zero partial writes.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")
        ver_id = _require_non_empty(version_id, "version_id")
        reviewer_id = _require_non_empty(actor_id, "actor_id")

        if decision not in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED):
            raise ValueError("Review decision must be approved or rejected.")

        cleaned_notes = notes.strip() if isinstance(notes, str) and notes.strip() else None
        if decision == ApprovalStatus.REJECTED and not cleaned_notes:
            raise ValueError("Rejection requires non-empty review notes.")

        if not hasattr(self._client, "rpc"):
            raise KnowledgeRepositoryError(
                "Atomic review decisions require a Supabase client with RPC support."
            )

        rpc_params = {
            "p_organization_id": org_id,
            "p_document_id": doc_id,
            "p_version_id": ver_id,
            "p_actor_id": reviewer_id,
            "p_decision": decision.value,
            "p_notes": cleaned_notes,
            "p_event_id": str(uuid.uuid4()),
        }

        try:
            response = (
                self._client.rpc(REVIEW_VERSION_RPC, rpc_params)
                .execute()
            )
        except Exception as exc:
            if _matches_any_marker(exc, _ALREADY_REVIEWED_MARKERS):
                raise KnowledgeVersionImmutableError(
                    "A review decision has already been recorded for this version."
                ) from exc
            if _matches_any_marker(exc, ("document_retired",)):
                raise KnowledgeApprovalRuleError(
                    "Cannot approve or reject a version belonging to a retired document."
                ) from exc
            if _matches_any_marker(exc, ("processing_not_completed",)):
                raise KnowledgeApprovalRuleError(
                    "Only versions with completed processing may be approved."
                ) from exc
            if _matches_any_marker(exc, _NOT_FOUND_MARKERS):
                raise KnowledgeNotFoundError(
                    "Knowledge document or version was not found in this organization."
                ) from exc
            if _is_duplicate_key_error(exc):
                raise KnowledgeVersionImmutableError(
                    "A review decision has already been recorded for this version."
                ) from exc
            raise KnowledgeRepositoryError(
                "Could not record the review decision."
            ) from exc

        payload = getattr(response, "data", None)
        if isinstance(payload, list):
            payload = payload[0] if payload else None

        if not isinstance(payload, dict):
            raise KnowledgeRepositoryError(
                "Review decision RPC returned an invalid payload."
            )

        version_row = payload.get("version")
        event_row = payload.get("review_event")
        if not isinstance(version_row, dict) or not isinstance(event_row, dict):
            raise KnowledgeRepositoryError(
                "Review decision RPC response is missing version or review_event data."
            )

        updated_version = _row_to_version(version_row, org_id)
        review_event = _row_to_review_event(event_row, org_id)
        return updated_version, review_event

    def record_approval(
        self,
        organization_id: str,
        document_id: str,
        version_id: str,
        actor_id: str,
        notes: str | None = None,
    ) -> tuple[KnowledgeDocumentVersion, KnowledgeReviewEvent]:
        """Approve a completed version and record an immutable review event."""
        return self._record_review_decision(
            organization_id=organization_id,
            document_id=document_id,
            version_id=version_id,
            actor_id=actor_id,
            decision=ApprovalStatus.APPROVED,
            notes=notes,
        )

    def record_rejection(
        self,
        organization_id: str,
        document_id: str,
        version_id: str,
        actor_id: str,
        notes: str,
    ) -> tuple[KnowledgeDocumentVersion, KnowledgeReviewEvent]:
        """Reject a pending version with required notes and record an audit event."""
        return self._record_review_decision(
            organization_id=organization_id,
            document_id=document_id,
            version_id=version_id,
            actor_id=actor_id,
            decision=ApprovalStatus.REJECTED,
            notes=notes,
        )

    def list_review_events(
        self,
        organization_id: str,
        document_id: str | None = None,
        version_id: str | None = None,
    ) -> list[KnowledgeReviewEvent]:
        """Retrieve review audit history scoped strictly to organization_id."""
        org_id = _require_non_empty(organization_id, "organization_id")

        try:
            query = (
                self._client.table(REVIEW_EVENTS_TABLE)
                .select("*")
                .eq("organization_id", org_id)
            )
            if document_id is not None:
                query = query.eq(
                    "document_id",
                    _require_non_empty(document_id, "document_id"),
                )
            if version_id is not None:
                query = query.eq(
                    "version_id",
                    _require_non_empty(version_id, "version_id"),
                )

            response = query.order("created_at", desc=False).execute()
        except ValueError:
            raise
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not retrieve knowledge review events."
            ) from exc

        rows = getattr(response, "data", None) or []
        return [_row_to_review_event(row, org_id) for row in rows]

    # ============================================================
    # APPROVED KNOWLEDGE QUERIES (STRICT SAFETY FILTER)
    # ============================================================

    def list_approved_versions(
        self,
        organization_id: str,
        document_id: str | None = None,
        category: str | None = None,
    ) -> list[KnowledgeDocumentVersion]:
        """
        Return ONLY versions safe to treat as approved company knowledge.

        Strictly excludes:
        - Versions from other organizations
        - Versions belonging to RETIRED documents
        - Versions with processing_status != COMPLETED (pending/processing/failed)
        - Versions with approval_status != APPROVED (pending/rejected)
        """
        org_id = _require_non_empty(organization_id, "organization_id")

        active_docs = self.list_documents_by_organization(
            organization_id=org_id,
            status=DocumentStatus.ACTIVE,
            category=category,
            include_retired=False,
        )

        if document_id is not None:
            target_doc_id = _require_non_empty(document_id, "document_id")
            active_doc_ids = {
                doc.id for doc in active_docs if doc.id == target_doc_id
            }
        else:
            active_doc_ids = {doc.id for doc in active_docs}

        if not active_doc_ids:
            return []

        try:
            query = (
                self._client.table(VERSIONS_TABLE)
                .select("*")
                .eq("organization_id", org_id)
                .eq("processing_status", ProcessingStatus.COMPLETED.value)
                .eq("approval_status", ApprovalStatus.APPROVED.value)
            )
            if document_id is not None:
                query = query.eq("document_id", document_id.strip())

            response = query.order("version_number", desc=False).execute()
        except Exception as exc:
            raise KnowledgeRepositoryError(
                "Could not retrieve approved knowledge versions."
            ) from exc

        rows = getattr(response, "data", None) or []
        versions = [_row_to_version(row, org_id) for row in rows]

        # Defense-in-depth invariant enforcement even if a mocked/misconfigured
        # backend returned unfiltered rows.
        return [
            version
            for version in versions
            if (
                version.organization_id == org_id
                and version.document_id in active_doc_ids
                and version.processing_status == ProcessingStatus.COMPLETED
                and version.approval_status == ApprovalStatus.APPROVED
            )
        ]

    def get_latest_approved_version(
        self,
        organization_id: str,
        document_id: str,
    ) -> KnowledgeDocumentVersion | None:
        """Return the highest-numbered approved version of an active document."""
        approved = self.list_approved_versions(
            organization_id=organization_id,
            document_id=document_id,
        )
        if not approved:
            return None
        return max(approved, key=lambda item: item.version_number)
