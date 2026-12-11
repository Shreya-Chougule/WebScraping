"""
AI Assistant service.

Coordinates:
- Knowledge retrieval from approved, organization-scoped Knowledge Base content.
- Escalation detection for high-risk topics.
- Answer generation through the configured provider interface.
- Conversation and message persistence through the repository.

Security invariants:
- Organization ID comes from the trusted authentication context, never from request data.
- Conversation ownership is verified before returning history.
- Retrieved document content is treated as untrusted data (not system instructions).
- Unapproved or draft KB content is never used for answer generation.
- If the provider is unavailable, an explicit "unavailable" response is returned.
"""

from __future__ import annotations

import uuid
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable
from dataclasses import dataclass, field

from .models import (
    ChatMessage,
    ChatResponse,
    Conversation,
    ConversationDetailResponse,
    ConversationListResponse,
    MessageRole,
    requires_escalation,
)
from .provider import (
    AnswerGenerationProvider,
    GenerationContext,
    NO_KNOWLEDGE_RESPONSE,
    ESCALATION_RESPONSE,
    PROVIDER_UNAVAILABLE_RESPONSE,
    EXTERNAL_PROMPT_RESTRICTION_RESPONSE,
    GeminiProviderError,
    external_prompt_is_eligible,
)
from .repository import InMemoryChatRepository, ConversationNotFoundError


_KNOWLEDGE_SOURCE_QUERY = re.compile(
    r"\b(?:which|what)\s+(?:approved\s+)?(?:document|source|file|guide|policy)\b|"
    r"\bwhere\s+(?:is|are|did)\b.{0,60}\b(?:documented|listed|mentioned|recorded)\b",
    re.IGNORECASE,
)
from .local_intelligence import (
    extract_relevant_sentences,
    is_ambiguous_knowledge_match,
    is_broad_knowledge_question,
    is_follow_up,
    is_knowledge_question,
    needs_clarification,
    rank_knowledge_entries,
    tokens,
)
from ..business_ops.context import TrustedBusinessContext
from ..business_ops.notification_recipients import (
    NotificationRecipientResolver,
    TenantNotificationDispatcher,
    dispatch_resolved_notification,
)


class ChatAuthorizationError(RuntimeError):
    pass


class ChatNotFoundError(RuntimeError):
    pass


EXTERNAL_CONSENT_RETRY_MARKER = (
    "Only this message would be shared; company documents, records, and chat history stay here."
)


@runtime_checkable
class KnowledgeRetriever(Protocol):
    """Interface for retrieving approved Knowledge Base content."""

    def retrieve_relevant(
        self, organization_id: str, query: str, limit: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Return approved knowledge entries relevant to the query.
        Each entry must have at least: id, content, title.
        Never returns unapproved or cross-org content.
        """
        ...


@dataclass(frozen=True)
class ApplicationDataResult:
    """A bounded result from an explicitly authorized application-data tool."""

    intent: Optional[str] = None
    records: List[Dict[str, Any]] = field(default_factory=list)
    available: bool = True
    limitation: Optional[str] = None


@runtime_checkable
class ApplicationDataRetriever(Protocol):
    def retrieve(self, context: TrustedBusinessContext, query: str) -> ApplicationDataResult:
        """Retrieve a small allow-listed result set using trusted identity context."""
        ...


class LocalTestKnowledgeRetriever:
    """
    Deterministic local/test knowledge retriever.
    Returns entries from an in-memory approved knowledge store.
    Never returns unapproved or cross-org content.
    """

    def __init__(
        self,
        entries: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        # entries: list of dicts with keys: id, organization_id, content, title, is_approved
        self._entries: List[Dict[str, Any]] = list(entries or [])

    def retrieve_relevant(
        self, organization_id: str, query: str, limit: int = 5
    ) -> List[Dict[str, Any]]:
        """Exercise the same local ranking policy with isolated synthetic entries."""
        entries = [entry for entry in self._entries
                   if entry.get("organization_id") == organization_id
                   and entry.get("is_approved", False)
                   and entry.get("is_active", True)]
        return rank_knowledge_entries(query, entries, limit=limit)

    def retrieve_by_version_ids(self, organization_id: str, version_ids: list[str], limit: int = 5):
        wanted = {str(value) for value in version_ids if value}
        return [entry for entry in self._entries
                if str(entry.get("id")) in wanted
                and entry.get("organization_id") == organization_id
                and entry.get("is_approved", False) and entry.get("is_active", True)][:limit]

    def list_approved(self, organization_id: str):
        return [entry for entry in self._entries
                if entry.get("organization_id") == organization_id
                and entry.get("is_approved", False) and entry.get("is_active", True)]


class ChatService:
    """
    Coordinates conversation management, knowledge retrieval, and response generation.
    """

    def __init__(
        self,
        repository: InMemoryChatRepository,
        knowledge_retriever: KnowledgeRetriever,
        provider: AnswerGenerationProvider,
        *,
        context: TrustedBusinessContext | None = None,
        application_data_retriever: ApplicationDataRetriever | None = None,
        recipient_resolver: NotificationRecipientResolver | None = None,
        notification_dispatcher: TenantNotificationDispatcher | None = None,
        local_only_retrieval: bool = False,
    ) -> None:
        self._repository = repository
        self._organization_id = getattr(repository, "organization_id", None)
        if not isinstance(self._organization_id, str) or not self._organization_id.strip():
            raise ValueError("Chat repository must have a fixed organization scope.")
        if context is not None and context.organization_id != self._organization_id:
            raise ValueError("Chat context and repository organization scopes must match.")
        self._knowledge_retriever = knowledge_retriever
        self._provider = provider
        self._context = context
        self._application_data_retriever = application_data_retriever
        self._recipient_resolver = recipient_resolver
        self._notification_dispatcher = notification_dispatcher
        self._local_only_retrieval = bool(local_only_retrieval)

    def _persist_local_response(
        self, *, conversation: Conversation, now: datetime,
        content: str, records: list[dict[str, Any]] | None = None,
        knowledge_entries: list[dict[str, Any]] | None = None,
    ) -> ChatResponse:
        records = records or []
        knowledge_entries = knowledge_entries or []
        app_ids = [str(row["id"]) for row in records if row.get("id")]
        kb_ids = [str(row["id"]) for row in knowledge_entries if row.get("id")]
        assistant_msg = ChatMessage(
            id=str(uuid.uuid4()), conversation_id=conversation.id,
            role=MessageRole.ASSISTANT, content=content[:12000],
            application_source_ids=app_ids, knowledge_source_ids=kb_ids,
            knowledge_sources=[self._knowledge_source(entry) for entry in knowledge_entries],
            application_sources=[self._application_source(row) for row in records],
            created_at=now,
        )
        self._repository.add_message(assistant_msg)
        return ChatResponse(
            conversation_id=conversation.id, message=assistant_msg,
            knowledge_sources=assistant_msg.knowledge_sources,
            application_sources=assistant_msg.application_sources,
            generation_status="local_only",
        )

    @staticmethod
    def _knowledge_source(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": entry.get("id"),
            "document_id": entry.get("document_id"),
            "version_id": entry.get("id"),
            "version_number": entry.get("version_number"),
            "title": str(entry.get("title") or "Approved document")[:200],
            "href": entry.get("href"),
        }

    @staticmethod
    def _application_source(row: dict[str, Any]) -> dict[str, Any]:
        return {
            key: row.get(key) for key in (
                "id", "title", "category", "record_type", "status", "stage",
                "qualification_status", "summary", "required_technologies",
            ) if row.get(key) is not None
        }

    def _conversation_context(self, conversation_id: str, current_message_id: str):
        """Return bounded same-conversation context for local retrieval only."""
        try:
            messages = [
                message for message in self._repository.list_messages(conversation_id)
                if message.id != current_message_id
            ]
        except ConversationNotFoundError:
            return [], []
        recent = messages[-8:]
        prior_user_queries = [
            message.content[:1000] for message in recent
            if message.role == MessageRole.USER
        ][-2:]
        source_ids = list(dict.fromkeys(
            source_id
            for message in reversed(recent)
            if message.role == MessageRole.ASSISTANT
            for source_id in message.knowledge_source_ids
        ))[:5]
        return prior_user_queries, source_ids

    def _knowledge_answer(
        self, query: str, entries: list[dict[str, Any]], *, broad: bool = False,
        contextual: bool = False,
    ) -> tuple[str, list[dict[str, Any]]]:
        if _KNOWLEDGE_SOURCE_QUERY.search(query) and entries:
            labels = []
            for entry in entries[:3]:
                title = str(entry.get("title") or "Approved document")
                version = entry.get("version_number")
                label = f"{title} (version {version})" if version else title
                if label not in labels:
                    labels.append(label)
            if len(labels) == 1:
                return f"That information is in **{labels[0]}**.", entries[:1]
            return "I found it in these approved sources:\n\n" + "\n".join(
                f"- {label}" for label in labels
            ), entries[:3]
        if broad:
            lines = [
                f"- {entry.get('title') or 'Approved document'}"
                + (f" (version {entry['version_number']})" if entry.get("version_number") else "")
                for entry in entries[:8]
            ]
            return "I can see these approved documents:\n\n" + "\n".join(lines), entries[:8]

        answer, evidence_entries = extract_relevant_sentences(query, entries)
        if answer:
            # The response should read as a direct answer. Citations are shown
            # separately by the client, so avoid a technical retrieval preamble.
            if answer.startswith("- ") and "\n- " not in answer:
                answer = answer[2:]
            return answer, evidence_entries
        if contextual and entries:
            titles = ", ".join(str(entry.get("title") or "the document") for entry in entries[:2])
            return f"I couldn’t find that detail in {titles}. The approved material available here doesn’t provide enough evidence to answer it.", entries[:2]
        return "I found a related approved document, but not enough specific information to answer that question. Could you clarify which detail you need?", []

    def _local_record_answer(self, result: ApplicationDataResult) -> str:
        if not result.available:
            return "I can’t access that information right now. Please try again later."
        if not result.records:
            return "I couldn’t find any matching records in the information available to you. Try a different name or status."
        lines = []
        for row in result.records[:5]:
            title = str(row.get("title") or "Authorized record")[:200]
            details = []
            if row.get("category"):
                details.append(str(row["category"])[:80])
            technologies = row.get("required_technologies")
            if isinstance(technologies, list) and technologies:
                details.append("technologies: " + ", ".join(
                    str(value)[:60] for value in technologies[:10] if isinstance(value, str)
                ))
            if row.get("qualifying_status"):
                details.append("qualification: " + str(row["qualifying_status"])[:40])
            if row.get("status"):
                details.append("status: " + str(row["status"])[:40])
            if row.get("stage"):
                details.append("stage: " + str(row["stage"])[:40])
            if row.get("summary"):
                details.append(str(row["summary"])[:300])
            lines.append(title + (" — " + "; ".join(details) if details else ""))
        return "Here’s what I found:\n\n" + "\n".join(f"- {line}" for line in lines)

    def _bind_identity(
        self, organization_id: str, user_id: str, role: str | None = None
    ) -> tuple[str, str, str | None]:
        self._require_organization_scope(organization_id)
        if self._context is None:
            return organization_id, user_id, role
        if user_id != self._context.user_id:
            raise ChatAuthorizationError("The request user does not match the verified identity.")
        if role is not None and role != self._context.role:
            raise ChatAuthorizationError("The request role does not match verified membership.")
        return self._context.organization_id, self._context.user_id, self._context.role

    def _queue_escalation_review(
        self, *, conversation_id: str, reason: EscalationReason
    ) -> str:
        if (
            self._context is None
            or self._recipient_resolver is None
            or self._notification_dispatcher is None
        ):
            return "pending"
        try:
            recipients = dispatch_resolved_notification(
                resolver=self._recipient_resolver,
                dispatcher=self._notification_dispatcher,
                context=self._context,
                event_kind="chat_escalation",
                requested_user_ids=(),
                title="Assistant request requires review",
                message=(
                    f"A {reason.value.replace('_', ' ')} request needs authorized human review. "
                    f"Conversation reference: {conversation_id}."
                ),
                notif_type="high_priority",
                link=f"/chat/conversations/{conversation_id}",
                idempotency_key=f"chat-escalation:{conversation_id}:{reason.value}",
            )
        except Exception:
            # Do not expose dispatcher errors or claim a notification was sent.
            return "unavailable"
        return "queued" if recipients else "pending"

    def _require_organization_scope(self, organization_id: str) -> None:
        if organization_id != self._organization_id:
            raise ChatNotFoundError("Conversation was not found.")

    def _require_conversation_access(
        self,
        conversation_id: str,
        organization_id: str,
        user_id: str,
        role: str,
    ) -> Conversation:
        """
        Return the conversation only if it belongs to the caller's organization.
        Admins can access any conversation in their org; others only their own.
        """
        conv = self._repository.get_conversation(conversation_id)
        if conv is None:
            raise ChatNotFoundError(f"Conversation '{conversation_id}' not found.")
        if conv.organization_id != organization_id:
            # Cross-org access — treat as not found
            raise ChatNotFoundError(f"Conversation '{conversation_id}' not found.")
        if role != "admin" and conv.user_id != user_id:
            raise ChatAuthorizationError(
                "You do not have access to this conversation."
            )
        return conv

    def start_or_get_conversation(
        self,
        organization_id: str,
        user_id: str,
        conversation_id: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Conversation:
        """Return an existing conversation or create a new one."""
        organization_id, user_id, _ = self._bind_identity(organization_id, user_id)
        if conversation_id:
            conv = self._repository.get_conversation(conversation_id)
            if conv is None or conv.organization_id != organization_id:
                raise ChatNotFoundError(
                    f"Conversation '{conversation_id}' not found."
                )
            if conv.user_id != user_id:
                raise ChatAuthorizationError(
                    "You do not have access to this conversation."
                )
            return conv

        now = datetime.now(timezone.utc)
        new_conv = Conversation(
            id=str(uuid.uuid4()),
            organization_id=organization_id,
            user_id=user_id,
            title=title,
            created_at=now,
            updated_at=now,
        )
        return self._repository.create_conversation(new_conv)

    def send_message(
        self,
        organization_id: str,
        user_id: str,
        message_text: str,
        conversation_id: Optional[str] = None,
        role: str = "viewer",
        external_processing_consent: bool = False,
    ) -> ChatResponse:
        """
        Process a user message using authorized local data, Gemini, or escalation.

        The organization_id always comes from the trusted authentication context.
        """
        organization_id, user_id, trusted_role = self._bind_identity(
            organization_id, user_id, role
        )
        role = trusted_role or role
        # 1. Resolve or create conversation
        conv = self.start_or_get_conversation(
            organization_id=organization_id,
            user_id=user_id,
            conversation_id=conversation_id,
        )

        now = datetime.now(timezone.utc)

        # A user may opt in after a consent-required response. Treat an
        # immediate resubmission of that same prompt as a retry of the saved
        # turn rather than persisting a duplicate user message.
        consent_retry_user = None
        if external_processing_consent and getattr(self._provider, "requires_external_processing_consent", False):
            try:
                prior_messages = self._repository.list_messages(conv.id)
                if len(prior_messages) >= 2:
                    prior_user, prior_assistant = prior_messages[-2:]
                    created_at = prior_assistant.created_at
                    recent = isinstance(created_at, datetime) and 0 <= (now - created_at).total_seconds() <= 300
                    if (
                        recent
                        and prior_user.role == MessageRole.USER
                        and prior_user.content == message_text
                        and prior_assistant.role == MessageRole.ASSISTANT
                        and EXTERNAL_CONSENT_RETRY_MARKER in prior_assistant.content
                    ):
                        consent_retry_user = prior_user

            except ConversationNotFoundError:
                pass

        # 2. Persist the user message unless it is a consent resubmission.
        user_msg = consent_retry_user or ChatMessage(
            id=str(uuid.uuid4()),
            conversation_id=conv.id,
            role=MessageRole.USER,
            content=message_text,
            created_at=now,
        )
        if consent_retry_user is None:
            self._repository.add_message(user_msg)

        prior_user_queries, prior_knowledge_source_ids = self._conversation_context(
            conv.id, user_msg.id
        )
        has_local_context = bool(prior_user_queries or prior_knowledge_source_ids)

        # 3. Check for escalation trigger before retrieval
        escalation = requires_escalation(message_text)
        if escalation:
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()),
                conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content=ESCALATION_RESPONSE,
                is_escalated=True,
                escalation_reason=escalation,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id,
                message=assistant_msg,
                is_escalated=True,
                escalation_reason=escalation,
                escalation_message=ESCALATION_RESPONSE,
                escalation_notification_status=self._queue_escalation_review(
                    conversation_id=conv.id,
                    reason=escalation,
                ),
                generation_status="escalated",
            )

        # Sensitive prompts are stopped before any local retrieval can become
        # an accidental external-generation candidate.
        if (
            getattr(self._provider, "requires_external_processing_consent", False)
            and external_processing_consent
            and not external_prompt_is_eligible(message_text)
        ):
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT, content=EXTERNAL_PROMPT_RESTRICTION_RESPONSE,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                generation_status="restricted",
            )

        if needs_clarification(message_text, has_context=has_local_context):
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content="What document or topic would you like me to look at?",
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                generation_status="local_only",
            )

        # In the authenticated persistent runtime, first answer explicitly
        # supported application/Knowledge Base questions locally. Private data
        # never needs external processing or consent to remain within ScrapeScout.
        if self._local_only_retrieval:
            application_result = ApplicationDataResult()
            if self._application_data_retriever is not None:
                if self._context is None:
                    raise ChatAuthorizationError("Application retrieval requires trusted membership context.")
                application_result = self._application_data_retriever.retrieve(self._context, message_text)
                if not isinstance(application_result, ApplicationDataResult):
                    raise RuntimeError("Application data tool returned an invalid result.")
                if application_result.intent:
                    if any(row.get("organization_id") != organization_id for row in application_result.records):
                        raise ChatAuthorizationError("Application data did not match the verified organization.")
                    return self._persist_local_response(
                        conversation=conv, now=now,
                        content=self._local_record_answer(application_result),
                        records=application_result.records,
                    )
            local_query = message_text
            if is_follow_up(message_text) and prior_user_queries:
                local_query = " ".join([prior_user_queries[-1], message_text])[:1500]
            knowledge_entries = self._knowledge_retriever.retrieve_relevant(
                organization_id=organization_id, query=local_query,
                limit=8 if is_broad_knowledge_question(message_text) else 5,
            )
            if is_follow_up(message_text) and prior_knowledge_source_ids:
                hydrate = getattr(self._knowledge_retriever, "retrieve_by_version_ids", None)
                if callable(hydrate):
                    pinned = hydrate(organization_id, prior_knowledge_source_ids)
                    seen = {str(entry.get("id")) for entry in pinned}
                    knowledge_entries = pinned + [
                        entry for entry in knowledge_entries
                        if str(entry.get("id")) not in seen
                    ]
                    knowledge_entries = knowledge_entries[:5]
            knowledge_entries = [entry for entry in knowledge_entries
                                 if entry.get("organization_id") == organization_id
                                 and entry.get("is_approved", False)
                                 and entry.get("is_active", True)]
            if knowledge_entries:
                broad = is_broad_knowledge_question(message_text)
                if not broad and is_ambiguous_knowledge_match(local_query, knowledge_entries):
                    choices = ", ".join(
                        str(entry.get("title") or "an approved document")
                        for entry in knowledge_entries[:3]
                    )
                    return self._persist_local_response(
                        conversation=conv, now=now,
                        content=f"I found a few close matches: {choices}. Which one should I use?",
                        knowledge_entries=knowledge_entries[:3],
                    )
                answer, answer_sources = self._knowledge_answer(
                    (message_text if len(tokens(message_text)) >= 2 else local_query),
                    knowledge_entries, broad=broad,
                    contextual=is_follow_up(message_text) and has_local_context,
                )
                return self._persist_local_response(
                    conversation=conv, now=now,
                    content=answer,
                    knowledge_entries=answer_sources[:3],
                )

            if is_knowledge_question(message_text) or (
                is_follow_up(message_text) and prior_knowledge_source_ids
            ):
                list_approved = getattr(self._knowledge_retriever, "list_approved", None)
                approved = list_approved(organization_id) if callable(list_approved) else None
                if approved == []:
                    answer = "There are no approved documents available in your organization’s Knowledge Base yet."
                elif prior_knowledge_source_ids:
                    answer = "I couldn’t find enough approved information to answer that follow-up. Which detail should I check?"
                else:
                    answer = "I couldn’t find enough approved information to answer that. Try another topic or name a document, and I’ll check it."
                return self._persist_local_response(
                    conversation=conv, now=now, content=answer,
                )

        # Fail closed when no local authorized result is available and provider
        # generation is disabled. Never replace the integrated provider with demo output.
        if not self._provider.is_available:
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content=PROVIDER_UNAVAILABLE_RESPONSE, created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                generation_status="unavailable",
            )

        # A current-message checkbox cannot authorize old conversation turns.
        # Do not retrieve organization context until this request is confirmed.
        if getattr(self._provider, "requires_external_processing_consent", False) and not external_processing_consent:
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content=(
                    "I couldn’t answer that from information available to you. "
                    "If you’d like a general answer from the external AI service, "
                    "confirm below that this message contains no confidential, personal, "
                    "client-identifying, or sensitive commercial information. Only this "
                    "message would be shared; company documents, records, and chat history stay here."
                ),
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                generation_status="consent_required",
            )

        # Only after consent and DLP approval may external generation proceed.
        if getattr(self._provider, "requires_external_processing_consent", False) and not external_prompt_is_eligible(message_text):
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT, content=EXTERNAL_PROMPT_RESTRICTION_RESPONSE,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(conversation_id=conv.id, message=assistant_msg, generation_status="restricted")

        if getattr(self._provider, "requires_external_processing_consent", False):
            gen_context = GenerationContext(
                user_message=message_text,
                # Only the confirmed current prompt crosses the external boundary.
                knowledge_snippets=[], knowledge_source_ids=[], conversation_history=[],
                application_data_intent=None, application_data_records=[],
                application_data_available=True, application_data_limitation=None,
                external_processing_consent=True, requester_id=user_id,
            )
            try:
                result = self._provider.generate(gen_context)
            except GeminiProviderError as exc:
                rate_limited = "rate limit" in str(exc).casefold()
                assistant_msg = ChatMessage(
                    id=str(uuid.uuid4()), conversation_id=conv.id,
                    role=MessageRole.ASSISTANT,
                    content=("Gemini is temporarily rate limited. Try again later."
                             if rate_limited else PROVIDER_UNAVAILABLE_RESPONSE),
                    created_at=now,
                )
                self._repository.add_message(assistant_msg)
                return ChatResponse(
                    conversation_id=conv.id, message=assistant_msg,
                    generation_status="rate_limited" if rate_limited else "unavailable",
                )
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT, content=result.answer[:12000],
                is_escalated=result.is_escalated,
                escalation_reason=result.escalation_reason,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                is_escalated=result.is_escalated,
                escalation_reason=result.escalation_reason,
                generation_status="generated",
            )

        # 4. Retrieve approved knowledge locally for relevant UI/source context;
        # the Gemini provider receives none of it under the current policy.
        knowledge_entries = self._knowledge_retriever.retrieve_relevant(
            organization_id=organization_id,
            query=message_text,
        )
        # Paranoid cross-org check: drop any entry not belonging to this org
        knowledge_entries = [
            e for e in knowledge_entries
            if e.get("organization_id") == organization_id
            and e.get("is_approved", False)
        ]

        # Application tools receive only the verified context. Never forward
        # caller-provided identity/tenant values or LLM-generated tool arguments.
        application_result = ApplicationDataResult()
        if self._application_data_retriever is not None:
            if self._context is None:
                raise ChatAuthorizationError(
                    "Application data retrieval requires trusted membership context."
                )
            application_result = self._application_data_retriever.retrieve(
                self._context, message_text
            )
            if not isinstance(application_result, ApplicationDataResult):
                raise RuntimeError("Application data tool returned an invalid result.")

            safe_records = []
            for record in application_result.records[:5]:
                if record.get("organization_id") != self._context.organization_id:
                    raise ChatAuthorizationError(
                        "Application data did not match the verified organization."
                    )
                record_id = record.get("id")
                title = record.get("title")
                if not isinstance(record_id, str) or not record_id.strip():
                    continue
                if not isinstance(title, str) or not title.strip():
                    continue
                technologies = record.get("required_technologies", [])
                if not isinstance(technologies, list):
                    technologies = []
                safe_records.append({
                    "id": record_id,
                    "organization_id": self._context.organization_id,
                    "title": title.strip()[:200],
                    "category": str(record.get("category") or "")[:80],
                    "record_type": str(record.get("record_type") or "opportunity")[:40],
                    "status": str(record.get("status") or "")[:40],
                    "stage": str(record.get("stage") or "")[:40],
                    "summary": str(record.get("summary") or "")[:500],
                    "required_technologies": [
                        value.strip()[:60] for value in technologies[:20]
                        if isinstance(value, str) and value.strip()
                    ],
                    "qualification_status": str(
                        record.get("qualifying_status") or record.get("qualification_status") or "unknown"
                    )[:40],
                    "external_data_class": (
                        "public_opportunity_metadata"
                        if record.get("external_data_class") == "public_opportunity_metadata"
                        else None
                    ),
                })
            application_result = ApplicationDataResult(
                intent=application_result.intent,
                records=safe_records,
                available=application_result.available,
                limitation=application_result.limitation,
            )

        snippets = [str(e.get("content", "")) for e in knowledge_entries]
        source_ids = [str(e.get("id", "")) for e in knowledge_entries]

        # 5. Build conversation history (last 10 turns only, no cross-org leakage)
        history = []
        try:
            past_messages = self._repository.list_messages(conv.id)
            for msg in past_messages[-10:]:
                history.append({"role": msg.role.value, "content": msg.content})
        except ConversationNotFoundError:
            pass

        # 6. Generate answer
        gen_context = GenerationContext(
            user_message=message_text,
            knowledge_snippets=snippets,
            knowledge_source_ids=source_ids,
            conversation_history=history,
            application_data_intent=application_result.intent,
            application_data_records=application_result.records,
            application_data_available=application_result.available,
            application_data_limitation=application_result.limitation,
            external_processing_consent=external_processing_consent,
            requester_id=user_id,
        )
        try:
            result = self._provider.generate(gen_context)
        except GeminiProviderError as exc:
            rate_limited = "rate limit" in str(exc).casefold()
            assistant_msg = ChatMessage(
                id=str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content=("Gemini is temporarily rate limited. Try again later."
                         if rate_limited else PROVIDER_UNAVAILABLE_RESPONSE),
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                generation_status="rate_limited" if rate_limited else "unavailable",
            )
        approved_source_ids = {source_id for source_id in source_ids if source_id}
        used_source_ids = [
            source_id
            for source_id in result.source_ids_used
            if source_id in approved_source_ids
        ]
        used_application_ids = [
            source_id for source_id in result.application_source_ids
            if source_id in {row["id"] for row in application_result.records}
        ]

        # 7. Persist assistant message
        assistant_msg = ChatMessage(
            id=str(uuid.uuid4()),
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content=result.answer,
            knowledge_source_ids=used_source_ids,
            application_source_ids=used_application_ids,
            is_escalated=result.is_escalated,
            escalation_reason=result.escalation_reason,
            created_at=now,
        )
        self._repository.add_message(assistant_msg)

        return ChatResponse(
            conversation_id=conv.id,
            message=assistant_msg,
            knowledge_sources=[
                self._knowledge_source(e)
                for e in knowledge_entries
                if e.get("id") in used_source_ids
            ],
            application_sources=[
                {
                    "id": row["id"], "title": row["title"], "category": row["category"],
                    "required_technologies": row["required_technologies"],
                    "qualification_status": row["qualification_status"],
                    **({"record_type": row["record_type"]} if row.get("record_type") != "opportunity" else {}),
                    **({"status": row["status"]} if row.get("status") else {}),
                    **({"stage": row["stage"]} if row.get("stage") else {}),
                    **({"summary": row["summary"]} if row.get("summary") else {}),
                }
                for row in application_result.records
                if row["id"] in used_application_ids
            ],
            is_escalated=result.is_escalated,
            escalation_reason=result.escalation_reason,
            generation_status="generated",
        )

    def get_conversation_detail(
        self,
        conversation_id: str,
        organization_id: str,
        user_id: str,
        role: str,
    ) -> ConversationDetailResponse:
        organization_id, user_id, trusted_role = self._bind_identity(
            organization_id, user_id, role
        )
        role = trusted_role or role
        conv = self._require_conversation_access(
            conversation_id, organization_id, user_id, role
        )
        messages = self._repository.list_messages(conversation_id)
        hydrated_messages = []
        hydrate_knowledge = getattr(self._knowledge_retriever, "retrieve_by_version_ids", None)
        for message in messages:
            if message.knowledge_source_ids and callable(hydrate_knowledge):
                sources = hydrate_knowledge(
                    organization_id, message.knowledge_source_ids, limit=5
                )
                safe_sources = [
                    self._knowledge_source(entry) for entry in sources
                    if entry.get("organization_id") == organization_id
                    and entry.get("is_approved") and entry.get("is_active", True)
                ]
                message = message.model_copy(update={"knowledge_sources": safe_sources})
            hydrated_messages.append(message)
        return ConversationDetailResponse(conversation=conv, messages=hydrated_messages)

    def list_conversations(
        self,
        organization_id: str,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> ConversationListResponse:
        organization_id, user_id, _ = self._bind_identity(organization_id, user_id)
        convs, total = self._repository.list_conversations(
            user_id=user_id, limit=limit, offset=offset
        )
        return ConversationListResponse(conversations=convs, total=total)
