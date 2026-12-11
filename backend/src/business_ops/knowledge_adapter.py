"""Organization-bound adapter for approved Knowledge Base versions."""

from typing import Protocol

from ..knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    ProcessingStatus,
)

from .context import TrustedBusinessContext
from .models import ApprovedKnowledgeEntry


class ApprovedKnowledgeService(Protocol):
    def list_approved_knowledge(
        self, organization_id: str
    ) -> list[KnowledgeDocumentVersion]:
        ...

    def get_document(
        self, organization_id: str, document_id: str
    ) -> KnowledgeDocument | None:
        ...


class KnowledgeProviderInvariantError(RuntimeError):
    """Raised when the Knowledge Base returns inconsistent tenant/version data."""


class KnowledgeBaseKnowledgeProvider:
    """Expose approved text while retaining the exact approved version ID."""

    def __init__(
        self,
        service: ApprovedKnowledgeService,
        context: TrustedBusinessContext,
    ) -> None:
        self._service = service
        self._context = context

    @property
    def context(self) -> TrustedBusinessContext:
        return self._context

    def list_approved_knowledge(self) -> list[ApprovedKnowledgeEntry]:
        organization_id = self._context.organization_id
        entries = []
        for version in self._service.list_approved_knowledge(organization_id):
            if version.organization_id != organization_id:
                raise KnowledgeProviderInvariantError(
                    "Knowledge version organization does not match trusted context."
                )
            if (
                version.approval_status != ApprovalStatus.APPROVED
                or version.processing_status != ProcessingStatus.COMPLETED
            ):
                continue

            document = self._service.get_document(
                organization_id, version.document_id
            )
            if document is None:
                raise KnowledgeProviderInvariantError(
                    "Approved Knowledge Base version has no visible parent document."
                )
            if (
                document.organization_id != organization_id
                or document.status != DocumentStatus.ACTIVE
            ):
                continue

            extracted_data = version.extracted_data
            content = (
                extracted_data.get("extracted_text")
                if isinstance(extracted_data, dict)
                else None
            )
            if not isinstance(content, str) or not content.strip():
                raise KnowledgeProviderInvariantError(
                    "Approved Knowledge Base version has no validated extracted text."
                )
            entries.append(
                ApprovedKnowledgeEntry(
                    id=version.id,
                    document_id=version.document_id,
                    version_number=version.version_number,
                    title=document.title,
                    category=document.category or "uncategorized",
                    content=content,
                    is_approved=True,
                    is_active=True,
                )
            )
        return entries

    def get_company_profile_context(self) -> dict[str, str]:
        service_entries = [
            entry.content
            for entry in self.list_approved_knowledge()
            if entry.category == "service"
        ]
        if not service_entries:
            return {}
        return {"service_description": "; ".join(service_entries)}
