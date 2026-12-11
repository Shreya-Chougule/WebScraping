"""
In-memory conversation and message repository for the AI Assistant.

Production persistence requires an approved Supabase schema.
This local/test implementation is organization-scoped.
"""

from __future__ import annotations

import threading
from copy import deepcopy
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from .models import ChatMessage, Conversation
from ..business_ops.context import TrustedBusinessContext


class ChatRepositoryError(RuntimeError):
    pass


class ConversationNotFoundError(ChatRepositoryError):
    pass


class MessageNotFoundError(ChatRepositoryError):
    pass


class _OrgNamespace:
    """Isolated conversation and message state for one organization."""

    def __init__(self) -> None:
        self._conversations: Dict[str, Conversation] = {}
        self._messages: Dict[str, List[ChatMessage]] = {}

    def create_conversation(self, conversation: Conversation) -> Conversation:
        stored = deepcopy(conversation)
        self._conversations[stored.id] = stored
        self._messages[stored.id] = []
        return deepcopy(stored)

    def get_conversation(self, conversation_id: str) -> Optional[Conversation]:
        c = self._conversations.get(conversation_id)
        return deepcopy(c) if c else None

    def list_conversations(
        self, user_id: str, limit: int = 50, offset: int = 0
    ) -> Tuple[List[Conversation], int]:
        rows = [
            deepcopy(c) for c in self._conversations.values()
            if c.user_id == user_id
        ]
        rows.sort(key=lambda c: c.updated_at, reverse=True)
        return rows[offset: offset + limit], len(rows)

    def add_message(self, message: ChatMessage) -> ChatMessage:
        if message.conversation_id not in self._conversations:
            raise ConversationNotFoundError(
                f"Conversation '{message.conversation_id}' not found."
            )
        stored = deepcopy(message)
        self._messages[message.conversation_id].append(stored)
        # Update conversation timestamp
        conv = self._conversations[message.conversation_id]
        self._conversations[conv.id] = deepcopy(
            conv.model_copy(update={"updated_at": message.created_at})
        )
        return deepcopy(stored)

    def list_messages(self, conversation_id: str) -> List[ChatMessage]:
        msgs = self._messages.get(conversation_id)
        if msgs is None:
            raise ConversationNotFoundError(
                f"Conversation '{conversation_id}' not found."
            )
        return [deepcopy(m) for m in msgs]


class InMemoryChatRepository:
    """
    Organization-scoped in-memory chat repository.

    Records for one organization are never visible to another.
    Not durable — data is lost when the process ends.
    Production requires an approved Supabase implementation.
    """

    _registry: Dict[str, _OrgNamespace] = {}
    _lock: threading.Lock = threading.Lock()

    def __init__(self, organization_id: str) -> None:
        if not isinstance(organization_id, str) or not organization_id.strip():
            raise ValueError(
                "InMemoryChatRepository requires a non-empty organization_id."
            )
        self._organization_id = organization_id.strip()
        with InMemoryChatRepository._lock:
            if self._organization_id not in InMemoryChatRepository._registry:
                InMemoryChatRepository._registry[self._organization_id] = _OrgNamespace()
            self._ns: _OrgNamespace = InMemoryChatRepository._registry[self._organization_id]
        self._op_lock = threading.RLock()

    @classmethod
    def for_organization(cls, organization_id: str) -> "InMemoryChatRepository":
        return cls(organization_id)

    @classmethod
    def reset_for_tests(cls, organization_id: Optional[str] = None) -> None:
        with cls._lock:
            if organization_id is None:
                cls._registry.clear()
            elif organization_id in cls._registry:
                cls._registry[organization_id] = _OrgNamespace()

    @property
    def organization_id(self) -> str:
        return self._organization_id

    def create_conversation(self, conversation: Conversation) -> Conversation:
        with self._op_lock:
            return self._ns.create_conversation(conversation)

    def get_conversation(self, conversation_id: str) -> Optional[Conversation]:
        with self._op_lock:
            return self._ns.get_conversation(conversation_id)

    def list_conversations(
        self, user_id: str, limit: int = 50, offset: int = 0
    ) -> Tuple[List[Conversation], int]:
        with self._op_lock:
            return self._ns.list_conversations(user_id, limit, offset)

    def add_message(self, message: ChatMessage) -> ChatMessage:
        with self._op_lock:
            return self._ns.add_message(message)

    def list_messages(self, conversation_id: str) -> List[ChatMessage]:
        with self._op_lock:
            return self._ns.list_messages(conversation_id)


class ContextBoundSupabaseChatRepository:
    """Durable chat adapter enforcing verified organization and user ownership.

    Writes use ``append_assistant_message`` so exact approved Knowledge Base
    versions are revalidated transactionally. Application source references are
    stored in the existing message metadata JSON and checked against the bound
    organization's opportunity associations.
    """

    is_persistent = True

    def __init__(self, client, context: TrustedBusinessContext) -> None:
        if not isinstance(context, TrustedBusinessContext):
            raise ValueError("Verified organization membership context is required.")
        if not callable(getattr(client, "table", None)) or not callable(getattr(client, "rpc", None)):
            raise ValueError("An injected Supabase-compatible client is required.")
        self._client = client
        self.context = context
        self._organization_id = context.organization_id
        self.organization_id = context.organization_id
        self.bound_organization_id = context.organization_id

    def _rows(self, response) -> list[dict]:
        rows = getattr(response, "data", None)
        if getattr(response, "error", None) is not None or not isinstance(rows, list):
            raise ChatRepositoryError("Persistent conversation storage is unavailable.")
        if any(not isinstance(row, dict) or row.get("organization_id") != self._organization_id for row in rows):
            raise ChatRepositoryError("Database returned a conversation outside the bound organization.")
        return rows

    def _conversation(self, row: dict) -> Conversation:
        return Conversation(
            id=str(row["id"]), organization_id=self._organization_id,
            user_id=str(row["user_id"]), title=row.get("title"),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    def create_conversation(self, conversation: Conversation) -> Conversation:
        if conversation.organization_id != self._organization_id or conversation.user_id != self.context.user_id:
            raise PermissionError("Conversation owner and organization must come from verified context.")
        try:
            response = self._client.rpc("create_assistant_conversation", {
                "p_organization_id": self._organization_id,
                "p_user_id": self.context.user_id,
                "p_conversation_id": conversation.id,
                "p_title": conversation.title or "Conversation",
            }).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("conversation RPC failed")
            row = getattr(response, "data", None)
            if isinstance(row, list):
                row = row[0] if len(row) == 1 else None
            if not isinstance(row, dict) or row.get("organization_id") != self._organization_id:
                raise RuntimeError("invalid conversation RPC response")
            return self._conversation(row)
        except Exception as exc:
            raise ChatRepositoryError("Persistent conversation creation failed.") from exc

    def get_conversation(self, conversation_id: str) -> Optional[Conversation]:
        query = (self._client.table("assistant_conversations").select("*")
                 .eq("organization_id", self._organization_id)
                 .eq("id", conversation_id)
                 .eq("user_id", self.context.user_id))
        rows = self._rows(query.limit(1).execute())
        return self._conversation(rows[0]) if rows else None

    def list_conversations(self, user_id: str, limit: int = 50, offset: int = 0) -> Tuple[List[Conversation], int]:
        if user_id != self.context.user_id:
            raise PermissionError("Conversation listing identity must match verified context.")
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid conversation page window.")
        response = (self._client.table("assistant_conversations").select("*", count="exact")
            .eq("organization_id", self._organization_id).eq("user_id", self.context.user_id)
            .order("updated_at", desc=True).range(offset, offset + limit - 1).execute())
        rows = self._rows(response)
        return [self._conversation(row) for row in rows], getattr(response, "count", None) or len(rows)

    def add_message(self, message: ChatMessage) -> ChatMessage:
        conversation = self.get_conversation(message.conversation_id)
        if conversation is None or conversation.user_id != self.context.user_id:
            raise ConversationNotFoundError("Conversation was not found.")
        if message.role.value not in {"user", "assistant"}:
            raise PermissionError("Only conversation participants can append user or assistant messages.")
        source_ids = list(dict.fromkeys(message.knowledge_source_ids))
        application_source_ids = list(dict.fromkeys(message.application_source_ids))
        sources = []
        if source_ids:
            versions = self._rows(self._client.table("knowledge_document_versions")
                .select("id,organization_id,document_id,processing_status,approval_status")
                .eq("organization_id", self._organization_id).in_("id", source_ids).execute())
            version_by_id = {str(row["id"]): row for row in versions}
            if set(version_by_id) != set(source_ids):
                raise PermissionError("Every chat source must be an organization-owned document version.")
            document_ids = list({str(row["document_id"]) for row in versions})
            documents = self._rows(self._client.table("knowledge_documents")
                .select("id,organization_id,status").eq("organization_id", self._organization_id)
                .in_("id", document_ids).execute())
            docs = {str(row["id"]): row for row in documents}
            for source_id in source_ids:
                version = version_by_id[source_id]
                document = docs.get(str(version["document_id"]))
                if (version.get("processing_status") != "completed" or version.get("approval_status") != "approved"
                    or document is None or document.get("status") != "active"):
                    raise PermissionError("Only active, processed, approved knowledge versions may be stored as sources.")
                sources.append({"document_id": str(version["document_id"]), "version_id": source_id})
        if application_source_ids:
            application_rows = self._rows(self._client.table(
                "organization_opportunity_associations"
            ).select("id,organization_id").eq(
                "organization_id", self._organization_id
            ).in_("id", application_source_ids).execute())
            if {str(row.get("id")) for row in application_rows} != set(application_source_ids):
                raise PermissionError("Every assistant application source must be organization-owned.")
        metadata = {"is_escalated": message.is_escalated,
                    "escalation_reason": message.escalation_reason.value if message.escalation_reason else None,
                    "application_source_ids": application_source_ids}
        try:
            response = self._client.rpc("append_assistant_message", {
                "p_organization_id": self._organization_id,
                "p_user_id": self.context.user_id,
                "p_conversation_id": message.conversation_id,
                "p_role": message.role.value,
                "p_content": message.content,
                "p_idempotency_key": message.id,
                "p_sources": sources,
                "p_metadata": metadata,
            }).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("message RPC failed")
            row = getattr(response, "data", None)
            if isinstance(row, list):
                row = row[0] if len(row) == 1 else None
            if not isinstance(row, dict) or row.get("organization_id") != self._organization_id:
                raise RuntimeError("invalid message RPC response")
            return self._message(row, source_ids)
        except Exception as exc:
            raise ChatRepositoryError("Persistent message append failed.") from exc

    def list_messages(self, conversation_id: str) -> List[ChatMessage]:
        conversation = self.get_conversation(conversation_id)
        if conversation is None:
            raise ConversationNotFoundError("Conversation was not found.")
        rows = self._rows(self._client.table("assistant_messages").select("*")
            .eq("organization_id", self._organization_id).eq("conversation_id", conversation_id)
            .eq("user_id", conversation.user_id).order("created_at", desc=False).execute())
        sources = self._rows(self._client.table("assistant_message_sources").select(
            "organization_id,message_id,document_version_id"
        ).eq("organization_id", self._organization_id).in_("message_id", [row["id"] for row in rows]).execute()) if rows else []
        by_message: dict[str, list[str]] = {}
        for source in sources:
            by_message.setdefault(str(source["message_id"]), []).append(str(source["document_version_id"]))
        return [self._message(row, by_message.get(str(row["id"]), [])) for row in rows]

    @staticmethod
    def _message(row: dict, source_ids: list[str] | None = None) -> ChatMessage:
        from .models import EscalationReason, MessageRole
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        escalation = metadata.get("escalation_reason")
        return ChatMessage(
            id=str(row["id"]), conversation_id=str(row["conversation_id"]),
            role=MessageRole(row["role"]), content=row["content"],
            knowledge_source_ids=source_ids or [], is_escalated=bool(metadata.get("is_escalated")),
            application_source_ids=[
                str(value) for value in metadata.get("application_source_ids", [])
                if isinstance(value, str)
            ],
            escalation_reason=EscalationReason(escalation) if escalation else None,
            created_at=row["created_at"],
        )
