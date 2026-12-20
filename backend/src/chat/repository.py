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

    def rename_conversation(self, conversation_id: str, user_id: str, title: str) -> Optional[Conversation]:
        conversation = self._conversations.get(conversation_id)
        if conversation is None or conversation.user_id != user_id:
            return None
        updated = conversation.model_copy(update={
            "title": title,
            "updated_at": datetime.now(timezone.utc),
        })
        self._conversations[conversation_id] = updated
        return deepcopy(updated)

    def delete_conversation(self, conversation_id: str, user_id: str) -> bool:
        conversation = self._conversations.get(conversation_id)
        if conversation is None or conversation.user_id != user_id:
            return False
        self._conversations.pop(conversation_id, None)
        self._messages.pop(conversation_id, None)
        return True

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
        title = conv.title
        if message.role.value == "user" and title in {None, "Conversation", "New conversation", "Saved conversation"}:
            title = " ".join(message.content.split())[:80] or "Conversation"
        self._conversations[conv.id] = deepcopy(
            conv.model_copy(update={"updated_at": message.created_at, "title": title})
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

    def rename_conversation(self, conversation_id: str, user_id: str, title: str) -> Optional[Conversation]:
        with InMemoryChatRepository._lock:
            return self._ns.rename_conversation(conversation_id, user_id, title)

    def delete_conversation(self, conversation_id: str, user_id: str) -> bool:
        with InMemoryChatRepository._lock:
            return self._ns.delete_conversation(conversation_id, user_id)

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
    stored in the existing message metadata JSON and checked against the exact
    organization/actor scope appropriate to each source type.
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

    def rename_conversation(self, conversation_id: str, user_id: str, title: str) -> Optional[Conversation]:
        if user_id != self.context.user_id:
            raise PermissionError("Conversation owner must match verified context.")
        try:
            response = self._client.rpc("rename_assistant_conversation", {
                "p_organization_id": self._organization_id,
                "p_user_id": self.context.user_id,
                "p_conversation_id": conversation_id,
                "p_title": title,
            }).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("conversation rename RPC failed")
            row = getattr(response, "data", None)
            if isinstance(row, list):
                row = row[0] if len(row) == 1 else None
            if not isinstance(row, dict) or row.get("organization_id") != self._organization_id:
                return None
            return self._conversation(row)
        except Exception as exc:
            raise ChatRepositoryError("Persistent conversation rename failed.") from exc

    def delete_conversation(self, conversation_id: str, user_id: str) -> bool:
        if user_id != self.context.user_id:
            raise PermissionError("Conversation owner must match verified context.")
        try:
            response = self._client.rpc("delete_assistant_conversation", {
                "p_organization_id": self._organization_id,
                "p_user_id": self.context.user_id,
                "p_conversation_id": conversation_id,
            }).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("conversation delete RPC failed")
            value = getattr(response, "data", None)
            if isinstance(value, list):
                value = value[0] if len(value) == 1 else None
            if isinstance(value, dict):
                value = value.get("delete_assistant_conversation")
            return value is True
        except Exception as exc:
            raise ChatRepositoryError("Persistent conversation deletion failed.") from exc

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
        application_source_types = dict(message.application_source_types or {})
        if set(application_source_types) - set(application_source_ids):
            raise PermissionError("Application source metadata does not match the cited records.")
        # Messages written before typed references were introduced contain
        # only association IDs. Keep that exact legacy interpretation.
        for source_id in application_source_ids:
            application_source_types.setdefault(source_id, "opportunity")
        if application_source_ids:
            self._validate_application_sources(application_source_ids, application_source_types)
        metadata = {"is_escalated": message.is_escalated,
                    "escalation_reason": message.escalation_reason.value if message.escalation_reason else None,
                    "application_source_ids": application_source_ids,
                    "application_source_types": application_source_types}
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

    def _validate_application_sources(self, source_ids: list[str], source_types: dict[str, str]) -> None:
        allowed_types = {"opportunity", "private_intake", "notification", "employee"}
        if set(source_types.values()) - allowed_types:
            raise PermissionError("An assistant application source type is not supported.")

        def query_ids(table: str, selected: str, id_column: str, ids: list[str], filters: tuple[tuple[str, str], ...] = ()) -> set[str]:
            if not ids:
                return set()
            query = self._client.table(table).select(selected).eq("organization_id", self._organization_id)
            for column, value in filters:
                query = query.eq(column, value)
            rows = self._rows(query.in_(id_column, ids).execute())
            return {str(row.get(id_column)) for row in rows if row.get(id_column) is not None}

        grouped: dict[str, list[str]] = {}
        for source_id in source_ids:
            grouped.setdefault(source_types[source_id], []).append(source_id)
        validated_by_type: dict[str, set[str]] = {}

        opportunity_ids = grouped.get("opportunity", [])
        validated_by_type["opportunity"] = query_ids(
            "organization_opportunity_associations", "id,organization_id", "id", opportunity_ids,
        )

        intake_ids = grouped.get("private_intake", [])
        if intake_ids:
            if self.context.role == "viewer":
                raise PermissionError("Private intake sources are not available to this role.")
            intake_filters = () if self.context.role == "admin" else (("submitted_by", self.context.user_id),)
            validated_by_type["private_intake"] = query_ids(
                "manual_opportunity_intakes", "id,organization_id,submitted_by", "id", intake_ids,
                intake_filters,
            )

        notification_ids = grouped.get("notification", [])
        if notification_ids:
            validated_by_type["notification"] = query_ids(
                "business_notification_recipients",
                "event_id,organization_id,user_id", "event_id", notification_ids,
                (("user_id", self.context.user_id),),
            )

        employee_ids = grouped.get("employee", [])
        if employee_ids:
            if self.context.role == "viewer":
                raise PermissionError("Employee records are not available to this role.")
            memberships = query_ids(
                "organization_memberships", "user_id,organization_id,status,role", "user_id", employee_ids,
                (("status", "active"), ("role", "employee")),
            )
            if self.context.role == "employee":
                memberships &= {self.context.user_id}
            elif self.context.role == "team_manager":
                team_rows = self._rows(self._client.table("team_memberships").select(
                    "organization_id,team_id,user_id,status"
                ).eq("organization_id", self._organization_id).eq("status", "active")
                 .in_("user_id", list(memberships)).execute()) if memberships else []
                team_ids = {str(row.get("team_id")) for row in team_rows
                            if row.get("user_id") in memberships and row.get("team_id")}
                visible_teams = self._rows(self._client.table("teams").select(
                    "id,organization_id,status"
                ).eq("organization_id", self._organization_id).eq("status", "active")
                 .in_("id", list(team_ids & set(self.context.team_ids))).execute()) if team_ids & set(self.context.team_ids) else []
                valid_team_ids = {str(row.get("id")) for row in visible_teams}
                memberships &= {
                    str(row.get("user_id")) for row in team_rows
                    if row.get("team_id") in valid_team_ids
                }
            validated_by_type["employee"] = memberships

        if any(
            validated_by_type.get(source_type, set()) != set(ids)
            for source_type, ids in grouped.items()
        ):
            raise PermissionError("Every assistant application source must be accessible in the active organization and role scope.")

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
            application_source_types={
                str(key): str(value)
                for key, value in metadata.get("application_source_types", {}).items()
                if isinstance(key, str) and isinstance(value, str)
            } if isinstance(metadata.get("application_source_types"), dict) else {},
            escalation_reason=EscalationReason(escalation) if escalation else None,
            created_at=row["created_at"],
        )
