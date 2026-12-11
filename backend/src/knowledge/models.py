
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any


class UserRole(str, Enum):
    ADMIN = "admin"
    EMPLOYEE = "employee"
    TEAM_MANAGER = "team_manager"
    VIEWER = "viewer"


class DocumentStatus(str, Enum):
    ACTIVE = "active"
    RETIRED = "retired"


class ProcessingStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class KnowledgeDocument:
    id: str
    organization_id: str
    title: str
    created_by: str
    status: DocumentStatus = DocumentStatus.ACTIVE
    description: str | None = None
    category: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class KnowledgeDocumentVersion:
    id: str
    document_id: str
    organization_id: str
    version_number: int
    storage_path: str
    original_filename: str
    content_type: str
    file_size_bytes: int
    sha256: str
    uploaded_by: str
    processing_status: ProcessingStatus = ProcessingStatus.PENDING
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    extracted_data: dict[str, Any] | None = None
    processing_error: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    uploaded_at: datetime | None = None
    review_notes: str | None = None


@dataclass(frozen=True)
class KnowledgeReviewEvent:
    id: str
    document_id: str
    version_id: str
    organization_id: str
    actor_id: str
    action: str
    created_at: datetime
    notes: str | None = None
