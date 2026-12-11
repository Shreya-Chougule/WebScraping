"""
Isolated orchestration service for the ScrapeScout Company Knowledge Base.

Coordinates:
- Document validation and PDF/DOCX text extraction (`document_processor.py`)
- Private organization-scoped Storage operations (`storage_service.py`)
- Organization-scoped immutable version persistence and review audit logging
  (`repository.py`)

Security & workflow invariants:
- Organization ownership is ALWAYS derived from the trusted `organization_id`
  argument passed by the caller/backend dependency—never from document payloads.
- Every uploaded document version begins in `ProcessingStatus.PENDING` and
  `ApprovalStatus.PENDING`.
- Processing failures are safely recorded as `ProcessingStatus.FAILED` while
  keeping `ApprovalStatus.PENDING` (never approved).
- Pending, processing, failed, rejected, and retired versions are never exposed
  as approved company knowledge.
- Uploaded document content is tagged strictly as data (never system instructions).
- Never exposes service-role credentials or raw SDK errors.
"""

from dataclasses import dataclass
from typing import Any
import uuid

from backend.src.knowledge.document_processor import (
    PDF_CONTENT_TYPE,
    DocumentProcessingError,
    calculate_sha256,
    extract_docx_text,
    extract_pdf_text,
    validate_document,
)
from backend.src.knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeReviewEvent,
    ProcessingStatus,
    UserRole,
)
from backend.src.knowledge.repository import (
    KnowledgeApprovalRuleError,
    KnowledgeNotFoundError,
    KnowledgeRepository,
    KnowledgeRepositoryError,
)
from backend.src.knowledge.storage_service import (
    KnowledgeStorageError,
    KnowledgeStorageService,
)


_INSTRUCTION_OVERRIDE_MARKERS = (
    "ignore previous instructions",
    "ignore all previous instructions",
    "override security rules",
    "bypass platform restrictions",
    "auto-approve",
    "system prompt:",
)

_SAFE_PROCESSING_ERROR_MESSAGES = frozenset(
    {
        "Encrypted PDF files are not supported.",
        "PDF extraction requires the pypdf package.",
        "Could not extract text from the PDF.",
        "DOCX extraction requires the python-docx package.",
        "Could not extract text from the DOCX.",
        "No extractable text was found in the document.",
    }
)


class KnowledgeServiceError(RuntimeError):
    """Base error raised by the Knowledge Base service layer."""


class KnowledgeAuthorizationError(KnowledgeServiceError):
    """Raised when an actor lacks permission for a Knowledge Base action."""


def _sanitize_processing_error(exc: Exception) -> str:
    """Return a strictly sanitized extraction error message."""
    if isinstance(exc, DocumentProcessingError):
        message = str(exc).strip()
        if message in _SAFE_PROCESSING_ERROR_MESSAGES:
            return message
    return "Document text extraction failed."


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or _has_control_chars(value) or not value.strip():
        raise ValueError(f"Valid {field_name} is required.")
    return value.strip()


def _require_admin_role(actor_role: UserRole | str) -> None:
    """Require an explicit Administrator role supplied by the backend dependency."""
    if isinstance(actor_role, UserRole):
        normalized = actor_role
    elif isinstance(actor_role, str):
        try:
            normalized = UserRole(actor_role.strip().lower())
        except ValueError as exc:
            raise KnowledgeAuthorizationError(
                "Administrator role is required for this Knowledge Base action."
            ) from exc
    else:
        raise KnowledgeAuthorizationError(
            "Administrator role is required for this Knowledge Base action."
        )

    if normalized != UserRole.ADMIN:
        raise KnowledgeAuthorizationError(
            "Administrator role is required for this Knowledge Base action."
        )


def _contains_instruction_like_text(text: str) -> bool:
    """Flag document text containing prompt/instruction-override phrasing."""
    lower = text.lower()
    return any(marker in lower for marker in _INSTRUCTION_OVERRIDE_MARKERS)


def _build_extracted_data_payload(
    *,
    extracted_text: str,
    content_type: str,
    sha256: str,
) -> dict[str, Any]:
    """Wrap extracted text in a data-only structured payload for review."""
    return {
        "data_source": "uploaded_company_document",
        "is_system_instruction": False,
        "content_type": content_type,
        "sha256": sha256,
        "extracted_text": extracted_text,
        "character_count": len(extracted_text),
        "word_count": len(extracted_text.split()),
        "contains_instruction_like_text": _contains_instruction_like_text(
            extracted_text
        ),
    }


@dataclass(frozen=True)
class UploadVersionResult:
    """Outcome of creating/uploading and processing a document version."""

    document: KnowledgeDocument
    version: KnowledgeDocumentVersion


class KnowledgeBaseService:
    """Coordinates validation, extraction, private Storage, and persistence."""

    def __init__(
        self,
        repository: KnowledgeRepository,
        storage_service: KnowledgeStorageService,
        max_file_size: int | None = None,
    ):
        if repository is None:
            raise ValueError("A KnowledgeRepository instance is required.")
        if storage_service is None:
            raise ValueError("A KnowledgeStorageService instance is required.")

        self._repository = repository
        self._storage = storage_service
        self._max_file_size = max_file_size

    def _record_failed_or_raise(
        self,
        *,
        organization_id: str,
        version_id: str,
        safe_error: str,
        fallback_exception_message: str,
        cause: Exception,
    ) -> KnowledgeDocumentVersion:
        """
        Persist ProcessingStatus.FAILED through the repository.

        If the database is unavailable and the failure status cannot be
        persisted, raise a sanitized KnowledgeServiceError instead of
        falsely reporting the version as FAILED.
        """
        try:
            return self._repository.record_processing_result(
                organization_id=organization_id,
                version_id=version_id,
                processing_status=ProcessingStatus.FAILED,
                processing_error=safe_error,
            )
        except Exception:
            raise KnowledgeServiceError(fallback_exception_message) from cause

    # ============================================================
    # DOCUMENT CREATION & VERSION UPLOAD + PROCESSING
    # ============================================================

    def create_document(
        self,
        *,
        organization_id: str,
        actor_id: str,
        title: str,
        description: str | None = None,
        category: str | None = None,
    ) -> KnowledgeDocument:
        """
        Create a new KnowledgeDocument strictly bound to the trusted
        `organization_id` supplied by the backend dependency.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        creator_id = _require_non_empty(actor_id, "actor_id")
        clean_title = _require_non_empty(title, "title")
        clean_description = (
            description.strip()
            if isinstance(description, str) and description.strip()
            else None
        )
        clean_category = (
            category.strip()
            if isinstance(category, str) and category.strip()
            else None
        )

        document = KnowledgeDocument(
            id=str(uuid.uuid4()),
            organization_id=org_id,
            title=clean_title,
            created_by=creator_id,
            status=DocumentStatus.ACTIVE,
            description=clean_description,
            category=clean_category,
        )
        return self._repository.create_document(org_id, document)

    def upload_document_version(
        self,
        *,
        organization_id: str,
        document_id: str,
        actor_id: str,
        filename: str,
        file_bytes: bytes,
        max_file_size: int | None = None,
    ) -> KnowledgeDocumentVersion:
        """
        Validate, upload, persist, and extract text for a new immutable version.

        Lifecycle enforced:
        1. Verify the parent document exists in `organization_id` and is ACTIVE.
        2. Validate filename, size, magic bytes, and content type before Storage.
        3. Upload immutable bytes to `<org>/<doc>/<version>/<filename>` (`upsert=false`).
        4. Persist version strictly as `ProcessingStatus.PENDING` and
           `ApprovalStatus.PENDING` (rolling back Storage object if DB write fails).
        5. Transition to `PROCESSING`, extract PDF/DOCX text, and persist either
           `COMPLETED` (with extracted_data) or `FAILED` (with sanitized error).
        6. Approval remains `ApprovalStatus.PENDING` in all cases; never auto-approved.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")
        uploader_id = _require_non_empty(actor_id, "actor_id")

        parent_doc = self._repository.get_document(org_id, doc_id)
        if parent_doc is None:
            raise KnowledgeNotFoundError(
                "Knowledge document was not found in this organization."
            )
        if parent_doc.status == DocumentStatus.RETIRED:
            raise KnowledgeApprovalRuleError(
                "Cannot upload a new version for a retired document."
            )

        effective_max_size = (
            max_file_size if max_file_size is not None else self._max_file_size
        )
        content_type = validate_document(
            filename=filename,
            file_bytes=file_bytes,
            max_file_size=effective_max_size,
        )

        sha256 = calculate_sha256(file_bytes)
        file_size_bytes = len(file_bytes)
        version_number = self._repository.get_next_version_number(org_id, doc_id)
        version_id = str(uuid.uuid4())
        storage_path = self._storage.build_storage_path(
            organization_id=org_id,
            document_id=doc_id,
            version_id=version_id,
            filename=filename,
        )

        # Upload immutable object to private bucket before persisting version metadata
        self._storage.upload_document(
            storage_path=storage_path,
            file_bytes=file_bytes,
            content_type=content_type,
            organization_id=org_id,
        )

        initial_version = KnowledgeDocumentVersion(
            id=version_id,
            document_id=doc_id,
            organization_id=org_id,
            version_number=version_number,
            storage_path=storage_path,
            original_filename=filename,
            content_type=content_type,
            file_size_bytes=file_size_bytes,
            sha256=sha256,
            uploaded_by=uploader_id,
            processing_status=ProcessingStatus.PENDING,
            approval_status=ApprovalStatus.PENDING,
        )

        try:
            persisted_version = self._repository.create_version(
                org_id,
                initial_version,
            )
        except Exception:
            # Best-effort cleanup of uploaded Storage object to avoid orphans
            try:
                self._storage.delete_document(
                    storage_path,
                    organization_id=org_id,
                )
            except KnowledgeStorageError:
                pass
            raise

        # Transition version to PROCESSING through the repository's supported method.
        # If this status update fails, attempt to persist FAILED so the version is
        # not left in an unclear state; if the database is unavailable and FAILED
        # cannot be persisted, raise a sanitized error without fabricating FAILED.
        try:
            self._repository.record_processing_result(
                organization_id=org_id,
                version_id=persisted_version.id,
                processing_status=ProcessingStatus.PROCESSING,
            )
        except Exception as exc:
            return self._record_failed_or_raise(
                organization_id=org_id,
                version_id=persisted_version.id,
                safe_error="Could not start document processing.",
                fallback_exception_message=(
                    "Could not update document processing status."
                ),
                cause=exc,
            )

        # Extract text separately from completion persistence so extraction errors
        # and database persistence errors are handled accurately.
        try:
            if content_type == PDF_CONTENT_TYPE:
                extracted_text = extract_pdf_text(file_bytes)
            else:
                extracted_text = extract_docx_text(file_bytes)

            if not isinstance(extracted_text, str) or not extracted_text.strip():
                raise DocumentProcessingError(
                    "No extractable text was found in the document."
                )

            extracted_data = _build_extracted_data_payload(
                extracted_text=extracted_text.strip(),
                content_type=content_type,
                sha256=sha256,
            )
        except Exception as exc:
            return self._record_failed_or_raise(
                organization_id=org_id,
                version_id=persisted_version.id,
                safe_error=_sanitize_processing_error(exc),
                fallback_exception_message=(
                    "Could not persist document processing failure status."
                ),
                cause=exc,
            )

        try:
            return self._repository.record_processing_result(
                organization_id=org_id,
                version_id=persisted_version.id,
                processing_status=ProcessingStatus.COMPLETED,
                extracted_data=extracted_data,
            )
        except Exception as exc:
            return self._record_failed_or_raise(
                organization_id=org_id,
                version_id=persisted_version.id,
                safe_error="Could not save extracted document data.",
                fallback_exception_message=(
                    "Could not persist document processing completion status."
                ),
                cause=exc,
            )

    def create_document_and_upload_version(
        self,
        *,
        organization_id: str,
        actor_id: str,
        title: str,
        filename: str,
        file_bytes: bytes,
        description: str | None = None,
        category: str | None = None,
        max_file_size: int | None = None,
    ) -> UploadVersionResult:
        """
        Validate the file first, create a new KnowledgeDocument, and upload
        and process its initial immutable version (v1).
        """
        effective_max_size = (
            max_file_size if max_file_size is not None else self._max_file_size
        )
        # Validate file up front so invalid uploads never create empty documents
        validate_document(
            filename=filename,
            file_bytes=file_bytes,
            max_file_size=effective_max_size,
        )

        document = self.create_document(
            organization_id=organization_id,
            actor_id=actor_id,
            title=title,
            description=description,
            category=category,
        )
        try:
            version = self.upload_document_version(
                organization_id=document.organization_id,
                document_id=document.id,
                actor_id=actor_id,
                filename=filename,
                file_bytes=file_bytes,
                max_file_size=effective_max_size,
            )
        except Exception:
            # Atomically clean up ONLY this newly created document if no
            # initial version was persisted. Never deletes unrelated or
            # already-versioned documents, and never masks the original error.
            try:
                self._repository.delete_document_if_unversioned(
                    organization_id=document.organization_id,
                    document_id=document.id,
                    actor_id=actor_id,
                )
            except KnowledgeRepositoryError:
                pass
            raise

        return UploadVersionResult(document=document, version=version)

    # ============================================================
    # ADMIN REVIEW & LIFECYCLE WORKFLOW
    # ============================================================

    def approve_version(
        self,
        *,
        organization_id: str,
        document_id: str,
        version_id: str,
        actor_id: str,
        actor_role: UserRole | str,
        notes: str | None = None,
    ) -> tuple[KnowledgeDocumentVersion, KnowledgeReviewEvent]:
        """Approve a completed version (Administrator only)."""
        _require_admin_role(actor_role)
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.record_approval(
            organization_id=org_id,
            document_id=document_id,
            version_id=version_id,
            actor_id=actor_id,
            notes=notes,
        )

    def reject_version(
        self,
        *,
        organization_id: str,
        document_id: str,
        version_id: str,
        actor_id: str,
        actor_role: UserRole | str,
        notes: str,
    ) -> tuple[KnowledgeDocumentVersion, KnowledgeReviewEvent]:
        """Reject a pending version with required notes (Administrator only)."""
        _require_admin_role(actor_role)
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.record_rejection(
            organization_id=org_id,
            document_id=document_id,
            version_id=version_id,
            actor_id=actor_id,
            notes=notes,
        )

    def retire_document(
        self,
        *,
        organization_id: str,
        document_id: str,
        actor_role: UserRole | str,
    ) -> KnowledgeDocument:
        """Retire a document so its versions are excluded from approved knowledge."""
        _require_admin_role(actor_role)
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.retire_document(org_id, document_id)

    # ============================================================
    # ORGANIZATION-SCOPED RETRIEVAL & DOWNLOAD
    # ============================================================

    def get_document(
        self,
        organization_id: str,
        document_id: str,
    ) -> KnowledgeDocument | None:
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.get_document(org_id, document_id)

    def list_documents(
        self,
        organization_id: str,
        *,
        status: DocumentStatus | None = None,
        category: str | None = None,
        include_retired: bool = False,
        limit: int | None = None,
    ) -> list[KnowledgeDocument]:
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.list_documents_by_organization(
            organization_id=org_id,
            status=status,
            category=category,
            include_retired=include_retired,
            limit=limit,
        )

    def get_version_history(
        self,
        organization_id: str,
        document_id: str,
    ) -> list[KnowledgeDocumentVersion]:
        """Return version history after confirming organization document ownership."""
        org_id = _require_non_empty(organization_id, "organization_id")
        doc_id = _require_non_empty(document_id, "document_id")

        document = self._repository.get_document(org_id, doc_id)
        if document is None:
            raise KnowledgeNotFoundError(
                "Knowledge document was not found in this organization."
            )
        return self._repository.list_version_history(org_id, doc_id)

    def list_review_events(
        self,
        organization_id: str,
        *,
        document_id: str | None = None,
        version_id: str | None = None,
    ) -> list[KnowledgeReviewEvent]:
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.list_review_events(
            organization_id=org_id,
            document_id=document_id,
            version_id=version_id,
        )

    def download_version_file(
        self,
        organization_id: str,
        version_id: str,
    ) -> tuple[KnowledgeDocumentVersion, bytes]:
        """Download raw file bytes for a version owned by `organization_id`."""
        org_id = _require_non_empty(organization_id, "organization_id")
        ver_id = _require_non_empty(version_id, "version_id")

        version = self._repository.get_version(org_id, ver_id)
        if version is None:
            raise KnowledgeNotFoundError(
                "Document version was not found in this organization."
            )

        file_bytes = self._storage.download_document(
            version.storage_path,
            organization_id=org_id,
        )
        return version, file_bytes

    def list_approved_knowledge(
        self,
        organization_id: str,
        *,
        document_id: str | None = None,
        category: str | None = None,
    ) -> list[KnowledgeDocumentVersion]:
        """
        Return ONLY approved, completed versions of active documents for
        `organization_id`. Never includes pending, failed, rejected, or retired items.
        """
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.list_approved_versions(
            organization_id=org_id,
            document_id=document_id,
            category=category,
        )

    def get_latest_approved_knowledge(
        self,
        organization_id: str,
        document_id: str,
    ) -> KnowledgeDocumentVersion | None:
        org_id = _require_non_empty(organization_id, "organization_id")
        return self._repository.get_latest_approved_version(
            organization_id=org_id,
            document_id=document_id,
        )
