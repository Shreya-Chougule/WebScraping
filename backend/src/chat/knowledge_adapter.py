"""Adapt the existing approved Knowledge Base provider to chat retrieval."""

from __future__ import annotations

from typing import Any

from ..business_ops.knowledge_adapter import KnowledgeBaseKnowledgeProvider
from ..business_ops.knowledge_adapter import ApprovedKnowledgeService
from ..business_ops.context import TrustedBusinessContext
from .local_intelligence import rank_knowledge_entries


class KnowledgeBaseChatRetriever:
    """Return relevant, approved exact versions for one trusted organization."""

    def __init__(self, service: ApprovedKnowledgeService, context: TrustedBusinessContext):
        self._context = context
        self.context = context
        self.bound_organization_id = context.organization_id
        self._provider = KnowledgeBaseKnowledgeProvider(service, context)

    def retrieve_relevant(
        self, organization_id: str, query: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        """Rank active approved versions with local lexical/semantic-like matching."""
        if organization_id != self._context.organization_id:
            raise ValueError("Knowledge retrieval organization does not match trusted context.")
        if not isinstance(limit, int) or limit < 1:
            return []
        entries = self._as_records(self._provider.list_approved_knowledge())
        return rank_knowledge_entries(
            query, entries, limit=limit, organization_id=organization_id
        )

    def retrieve_by_version_ids(
        self, organization_id: str, version_ids: list[str], limit: int = 5
    ) -> list[dict[str, Any]]:
        """Hydrate only still-approved, active versions in this organization."""
        if organization_id != self._context.organization_id:
            raise ValueError("Knowledge retrieval organization does not match trusted context.")
        if not version_ids or limit < 1:
            return []
        wanted = {str(value) for value in version_ids if value}
        return [
            entry for entry in self._as_records(self._provider.list_approved_knowledge())
            if entry["id"] in wanted
        ][:limit]

    def list_approved(self, organization_id: str) -> list[dict[str, Any]]:
        """Return approved document metadata for local inventory/no-match wording."""
        if organization_id != self._context.organization_id:
            raise ValueError("Knowledge retrieval organization does not match trusted context.")
        return self._as_records(self._provider.list_approved_knowledge())

    def _as_records(self, entries) -> list[dict[str, Any]]:
        return [
            {
                "id": entry.id,  # exact approved version ID; never the parent document ID
                "document_id": entry.document_id,
                "version_number": entry.version_number,
                "organization_id": self._context.organization_id,
                "title": entry.title,
                "category": entry.category,
                "content": entry.content,
                "is_approved": entry.is_approved,
                "is_active": entry.is_active,
                "href": f"/settings/knowledge?documentId={entry.document_id}&versionId={entry.id}",
            }
            for entry in entries
            if entry.is_approved and entry.is_active
        ]
