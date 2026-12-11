"""Organization-scoped Knowledge Base API backed by Supabase metadata and Storage."""

from datetime import datetime
from typing import Any, Callable
from urllib.parse import quote
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

try:
    from backend.auth import CurrentUser, require_authenticated
except ImportError:
    from auth import CurrentUser, require_authenticated

from backend.src.knowledge.document_processor import (
    DocumentValidationError,
    get_max_file_size,
)
from backend.src.knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeReviewEvent,
    ProcessingStatus,
)
from backend.src.knowledge.repository import (
    MAX_DOCUMENT_LIST_LIMIT,
    KnowledgeApprovalRuleError,
    KnowledgeConflictError,
    KnowledgeNotFoundError,
    KnowledgeRepository,
    KnowledgeRepositoryError,
)
from backend.src.knowledge.service import (
    KnowledgeAuthorizationError,
    KnowledgeBaseService,
    KnowledgeServiceError,
)
from backend.src.knowledge.storage_service import (
    DocumentNotFoundError,
    KnowledgeStorageError,
    KnowledgeStorageService,
)


_UPLOAD_CHUNK_SIZE = 64 * 1024
_MEMBER_ROLES = frozenset({"admin", "employee", "team_manager", "viewer"})
_UPLOAD_ROLES = frozenset({"admin", "employee", "team_manager"})

_knowledge_client = None


class ReviewRequest(BaseModel):
    notes: str | None = Field(default=None, min_length=1, max_length=1000)


class RejectionRequest(BaseModel):
    notes: str = Field(min_length=1, max_length=1000)


def configure_knowledge_client(client: Any) -> None:
    """Provide the application Supabase client without a local fallback."""
    global _knowledge_client
    if client is None or not callable(getattr(client, "table", None)):
        raise ValueError("A valid Supabase client is required.")
    _knowledge_client = client


def get_knowledge_service() -> KnowledgeBaseService:
    """Build the Knowledge Base service from the configured database client."""
    if _knowledge_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Knowledge Base service is unavailable.",
        )
    try:
        repository = KnowledgeRepository(_knowledge_client)
        storage = KnowledgeStorageService(_knowledge_client)
        return KnowledgeBaseService(repository, storage)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Knowledge Base service is unavailable.",
        ) from exc


router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _require_member(current_user: CurrentUser) -> tuple[str, str, str]:
    try:
        uuid.UUID(current_user.id)
        organization_id = str(uuid.UUID(current_user.organization_id or ""))
        uuid.UUID(current_user.membership_id or "")
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Knowledge Base access is not authorized.",
        ) from exc

    role = current_user.role
    if role not in _MEMBER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Knowledge Base access is not authorized.",
        )
    return organization_id, current_user.id, role


def _require_admin(current_user: CurrentUser) -> tuple[str, str, str]:
    context = _require_member(current_user)
    if context[2] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Knowledge Base access is not authorized.",
        )
    return context


def _require_uploader(current_user: CurrentUser) -> tuple[str, str, str]:
    context = _require_member(current_user)
    if context[2] not in _UPLOAD_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Knowledge Base access is not authorized.",
        )
    return context


def _execute_knowledge(operation: Callable[[], Any]) -> Any:
    try:
        return operation()
    except (KnowledgeNotFoundError, DocumentNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge item was not found.",
        ) from exc
    except KnowledgeAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Knowledge Base access is not authorized.",
        ) from exc
    except (KnowledgeConflictError, KnowledgeApprovalRuleError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Knowledge item cannot be changed in its current state.",
        ) from exc
    except DocumentValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except (KnowledgeRepositoryError, KnowledgeStorageError, KnowledgeServiceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Knowledge Base service is unavailable.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid Knowledge Base request.",
        ) from exc


def _serialize_document(document: KnowledgeDocument) -> dict[str, Any]:
    return {
        "id": document.id,
        "title": document.title,
        "description": document.description,
        "category": document.category,
        "status": document.status.value,
        "created_at": _serialize_datetime(document.created_at),
        "updated_at": _serialize_datetime(document.updated_at),
    }


def _serialize_version(version: KnowledgeDocumentVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "document_id": version.document_id,
        "version_number": version.version_number,
        "original_filename": version.original_filename,
        "content_type": version.content_type,
        "file_size_bytes": version.file_size_bytes,
        "processing_status": version.processing_status.value,
        "approval_status": version.approval_status.value,
        "processing_error": version.processing_error,
        "approved_at": _serialize_datetime(version.approved_at),
        "uploaded_at": _serialize_datetime(version.uploaded_at),
    }


def _serialize_review_event(event: KnowledgeReviewEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "document_id": event.document_id,
        "version_id": event.version_id,
        "action": event.action,
        "created_at": _serialize_datetime(event.created_at),
        "notes": event.notes,
    }


def _serialize_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _ensure_visible_document(
    document: KnowledgeDocument | None,
    role: str,
) -> KnowledgeDocument:
    if document is None or (
        document.status == DocumentStatus.RETIRED and role != "admin"
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge item was not found.",
        )
    return document


async def _read_limited_upload(upload: UploadFile, max_file_size: int) -> bytes:
    content = bytearray()
    while True:
        remaining = max_file_size + 1 - len(content)
        chunk = await upload.read(min(_UPLOAD_CHUNK_SIZE, remaining))
        if not chunk:
            break
        content.extend(chunk)
        if len(content) > max_file_size:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Uploaded document exceeds the configured size limit.",
            )
    return bytes(content)


@router.get("/documents")
def list_documents(
    document_status: DocumentStatus | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None, max_length=100),
    include_retired: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=MAX_DOCUMENT_LIST_LIMIT),
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, _, role = _require_member(current_user)
    if (include_retired or document_status == DocumentStatus.RETIRED) and role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Knowledge Base access is not authorized.",
        )

    documents = _execute_knowledge(
        lambda: service.list_documents(
            organization_id,
            status=document_status,
            category=category,
            include_retired=include_retired,
            limit=limit,
        )
    )
    return {"documents": [_serialize_document(item) for item in documents]}


@router.post(
    "/documents",
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    title: str = Form(min_length=1, max_length=200),
    file: UploadFile = File(...),
    description: str | None = Form(default=None, max_length=4000),
    category: str | None = Form(default=None, max_length=100),
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    try:
        organization_id, actor_id, _ = _require_uploader(current_user)
        try:
            max_file_size = get_max_file_size()
        except DocumentValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Knowledge Base upload limits are unavailable.",
            ) from exc

        file_bytes = await _read_limited_upload(file, max_file_size)
        result = _execute_knowledge(
            lambda: service.create_document_and_upload_version(
                organization_id=organization_id,
                actor_id=actor_id,
                title=title,
                filename=file.filename or "",
                file_bytes=file_bytes,
                description=description,
                category=category,
                max_file_size=max_file_size,
            )
        )
    finally:
        await file.close()

    return {
        "document": _serialize_document(result.document),
        "version": _serialize_version(result.version),
    }


@router.get("/documents/{document_id}")
def get_document(
    document_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, _, role = _require_member(current_user)
    document = _execute_knowledge(
        lambda: service.get_document(organization_id, document_id)
    )
    return {"document": _serialize_document(_ensure_visible_document(document, role))}


@router.get("/documents/{document_id}/versions")
def get_version_history(
    document_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, _, role = _require_member(current_user)
    document = _execute_knowledge(
        lambda: service.get_document(organization_id, document_id)
    )
    _ensure_visible_document(document, role)
    versions = _execute_knowledge(
        lambda: service.get_version_history(organization_id, document_id)
    )
    return {"versions": [_serialize_version(item) for item in versions]}


@router.get("/documents/{document_id}/review-events")
def get_review_events(
    document_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, _, _ = _require_admin(current_user)
    events = _execute_knowledge(
        lambda: service.list_review_events(
            organization_id,
            document_id=document_id,
        )
    )
    return {"review_events": [_serialize_review_event(item) for item in events]}


@router.post("/documents/{document_id}/versions/{version_id}/approve")
def approve_version(
    document_id: str,
    version_id: str,
    payload: ReviewRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, actor_id, role = _require_admin(current_user)
    version, event = _execute_knowledge(
        lambda: service.approve_version(
            organization_id=organization_id,
            document_id=document_id,
            version_id=version_id,
            actor_id=actor_id,
            actor_role=role,
            notes=payload.notes,
        )
    )
    return {
        "version": _serialize_version(version),
        "review_event": _serialize_review_event(event),
    }


@router.post("/documents/{document_id}/versions/{version_id}/reject")
def reject_version(
    document_id: str,
    version_id: str,
    payload: RejectionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, actor_id, role = _require_admin(current_user)
    version, event = _execute_knowledge(
        lambda: service.reject_version(
            organization_id=organization_id,
            document_id=document_id,
            version_id=version_id,
            actor_id=actor_id,
            actor_role=role,
            notes=payload.notes,
        )
    )
    return {
        "version": _serialize_version(version),
        "review_event": _serialize_review_event(event),
    }


@router.post("/documents/{document_id}/retire")
def retire_document(
    document_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, _, role = _require_admin(current_user)
    document = _execute_knowledge(
        lambda: service.retire_document(
            organization_id=organization_id,
            document_id=document_id,
            actor_role=role,
        )
    )
    return {"document": _serialize_document(document)}


@router.get("/versions/{version_id}/download")
def download_version(
    version_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: KnowledgeBaseService = Depends(get_knowledge_service),
):
    organization_id, _, role = _require_member(current_user)
    version, file_bytes = _execute_knowledge(
        lambda: service.download_version_file(organization_id, version_id)
    )
    document = _execute_knowledge(
        lambda: service.get_document(organization_id, version.document_id)
    )
    _ensure_visible_document(document, role)
    if role != "admin" and (
        version.processing_status != ProcessingStatus.COMPLETED
        or version.approval_status != ApprovalStatus.APPROVED
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Knowledge item was not found.",
        )

    filename = quote(version.original_filename, safe="")
    return StreamingResponse(
        iter([file_bytes]),
        media_type=version.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "Content-Length": str(len(file_bytes)),
        },
    )
