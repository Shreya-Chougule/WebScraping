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
import json
from datetime import datetime, timezone, timedelta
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
from .repository import InMemoryChatRepository, ConversationNotFoundError, ChatRepositoryError


_KNOWLEDGE_SOURCE_QUERY = re.compile(
    r"\b(?:which|what)\s+(?:approved\s+)?(?:document|source|file|guide|policy)\b|"
    r"\bwhere\s+(?:is|are|did)\b.{0,60}\b(?:documented|listed|mentioned|recorded)\b",
    re.IGNORECASE,
)


def _provider_failure_message(exc: GeminiProviderError) -> tuple[str, str]:
    """Convert sanitized provider codes to actionable user-facing failures."""
    responses = {
        "rate_limited": ("The external answer service is rate limited. Your message is saved; try again later.", "rate_limited"),
        "timeout": ("The external answer service took too long to respond. Your message is saved; retrying this turn is safe.", "unavailable"),
        "authentication_failed": ("The server could not authenticate with its configured answer service. An administrator should review provider access.", "unavailable"),
        "model_unavailable": ("The configured answer model is unavailable. An administrator should verify the model setting.", "unavailable"),
        "upstream_server_error": ("The external answer service is temporarily unavailable. Your message is saved; try again shortly.", "unavailable"),
        "invalid_response": ("The external answer service returned an unusable response. Your message is saved; retrying later is safe.", "unavailable"),
    }
    return responses.get(exc.code, (PROVIDER_UNAVAILABLE_RESPONSE, "unavailable"))
from .local_intelligence import (
    analyze_query,
    application_search_query,
    contextualize_query,
    extract_relevant_sentences,
    is_ambiguous_knowledge_match,
    is_broad_knowledge_question,
    is_follow_up,
    is_knowledge_question,
    needs_clarification,
    entity_matches_text,
    entity_specific_missing_evidence,
    local_smalltalk_reply,
    requested_entities,
    rank_knowledge_entries,
    requested_entity,
    requested_fields,
    tokens,
)
from ..business_ops.context import TrustedBusinessContext
from ..agent.models import AgentActionPlan
from ..agent.runtime import AgentRuntime
from ..business_ops.notification_recipients import (
    NotificationRecipientResolver,
    TenantNotificationDispatcher,
    dispatch_resolved_notification,
)


class ChatAuthorizationError(RuntimeError):
    pass


class ChatNotFoundError(RuntimeError):
    pass


class ChatIdempotencyConflictError(RuntimeError):
    pass


def _chat_request_id(kind: str, organization_id: str, user_id: str, conversation_id: str, key: str) -> str:
    material = "\0".join(("scrapescout-chat-v1", kind, organization_id, user_id, conversation_id, key))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, material))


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
    total_count: Optional[int] = None
    grouped_counts: Optional[dict[str, int]] = None
    summary_text: Optional[str] = None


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
        agent_runtime: AgentRuntime | None = None,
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
        self._agent_runtime = agent_runtime

    def _persist_local_response(
        self, *, conversation: Conversation, now: datetime,
        content: str, records: list[dict[str, Any]] | None = None,
        knowledge_entries: list[dict[str, Any]] | None = None,
        agent_plan: AgentActionPlan | None = None,
        agent_execution: dict[str, Any] | None = None,
        response_message_id: str | None = None,
        user_message_id: str | None = None,
        user_message_created_at: datetime | None = None,
        generation_status: str = "local_only",
    ) -> ChatResponse:
        records = records or []
        knowledge_entries = knowledge_entries or []
        app_ids = [str(row["id"]) for row in records if row.get("id")]
        app_types = {
            str(row["id"]): self._application_source_type(row)
            for row in records if row.get("id")
        }
        kb_ids = [str(row["id"]) for row in knowledge_entries if row.get("id")]
        assistant_msg = ChatMessage(
            id=response_message_id or str(uuid.uuid4()), conversation_id=conversation.id,
            role=MessageRole.ASSISTANT, content=content[:12000],
            application_source_ids=app_ids, knowledge_source_ids=kb_ids,
            application_source_types=app_types,
            knowledge_sources=[self._knowledge_source(entry) for entry in knowledge_entries],
            application_sources=[self._application_source(row) for row in records],
            created_at=now,
        )
        self._repository.add_message(assistant_msg)
        return ChatResponse(
            conversation_id=conversation.id, message=assistant_msg,
            user_message_id=user_message_id,
            user_message_created_at=user_message_created_at,
            knowledge_sources=assistant_msg.knowledge_sources,
            application_sources=assistant_msg.application_sources,
            generation_status=generation_status,
            agent_plan=agent_plan,
            agent_execution=agent_execution,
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

    @staticmethod
    def _application_source_type(row: dict[str, Any]) -> str:
        record_type = str(row.get("record_type") or "").casefold()
        if record_type == "private_intake":
            return "private_intake"
        if record_type == "notification":
            return "notification"
        if record_type in {"employee", "team_member"}:
            return "employee"
        # Assignments, follow-ups, deals and proposals are cited by their
        # organization-scoped opportunity association ID.
        return "opportunity"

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
        ][-1:]
        # Context belongs to the immediately preceding assistant turn only.
        # Older source IDs must not outlive a topic switch or a no-match answer.
        last_assistant = next(
            (message for message in reversed(recent) if message.role == MessageRole.ASSISTANT),
            None,
        )
        source_ids = list(dict.fromkeys(last_assistant.knowledge_source_ids))[:5] if last_assistant else []
        application_source_ids = (
            list(dict.fromkeys(last_assistant.application_source_ids))[:5]
            if last_assistant else []
        )
        application_source_types = (
            dict(last_assistant.application_source_types) if last_assistant else {}
        )
        return prior_user_queries, source_ids, application_source_ids, application_source_types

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

        entities = requested_entities(query)
        matched_entries = [
            entry for entry in entries
            if not entities or any(
                entity_matches_text(
                    terms, f"{entry.get('title') or ''} {entry.get('content') or ''}"
                )
                for _, terms in entities
            )
        ]
        answer, evidence_entries = extract_relevant_sentences(query, matched_entries)
        plan = analyze_query(query)
        requested = plan.fields or ((plan.field,) if plan.field else ())
        evidence_labels = {
            "technology": ("technology details", r"\b(?:technolog(?:y|ies)|tech(?:nical)?\s+stack|stack|frameworks?|program(?:ming)?\s+languages?|tools?|python|react|postgres(?:ql)?|javascript|typescript|node|java|django|flask|fastapi|ruby|rails|golang|rust|swift|kotlin|mysql|sqlite|mongodb|redis|aws|azure|gcp|docker|kubernetes|graphql|rest\s+api)\b"),
            "reference": ("a reference code", r"\b(?:reference\s+(?:code|number|id)|project\s+code|identifier)\b"),
            "budget": ("a budget", r"\b(?:budget|price|pricing|cost|fee|currency|amount|rate|\$|?)\b"),
            "deadline": ("a deadline", r"\b(?:deadline|due\s+date|delivery\s+date|closing\s+date|timeline|due\s+by)\b"),
            "assignment": ("assignment details", r"\b(?:assigned\s+to|assignment|owner|responsible\s+employee)\b"),
            "qualification_reason": ("a saved review reason", r"\b(?:eligibility|qualification|decision|reason|rejected|review)\b"),
            "qualification_score": ("a qualification score", r"\b(?:score|scoring|priority|rank|ranking)\b"),
            "qualification_status": ("a qualification status", r"\b(?:qualification\s+status|qualified|pending\s+review|disqualified)\b"),
            "priority": ("a priority", r"\bpriority\b"),
            "status": ("a status", r"\b(?:status|stage|approved|qualified|pending|rejected|closed|open)\b"),
            "contact": ("contact details", r"\b(?:contact|client contact|point of contact)\b"),
            "employee": ("employee details", r"\b(?:employee|team member|staff member)\b"),
            "availability": ("availability information", r"\b(?:availability|workload|capacity)\b"),
            "category": ("a project category", r"\b(?:category|project\s+type|type\s+of\s+project)\b"),
        }
        if answer:
            # Source details are rendered separately by the assistant UI.
            if answer.startswith("- ") and "\n- " not in answer:
                answer = answer[2:]
            missing = [
                evidence_labels[field][0]
                for field in requested
                if field in evidence_labels
                and not re.search(evidence_labels[field][1], answer, re.I)
            ]
            if missing and entities:
                answer += (
                    "\n\nThe approved information I found doesn't include "
                    + " or ".join(missing)
                    + f" for {entities[0][0]}."
                )
            return answer, evidence_entries

        if entities and entries and not matched_entries:
            return (
                f"I couldn't find an approved source matching {entities[0][0]}. "
                "Please check the name or tell me which document to use."
            ), []
        missing_evidence = (
            entity_specific_missing_evidence(query)
            if matched_entries and len(requested) <= 1 else None
        )
        if missing_evidence:
            # An absence statement is allowed only after finding an approved
            # source that actually matches the requested entity.
            return missing_evidence, matched_entries[:1]
        if entities and matched_entries and requested:
            missing = [
                evidence_labels[field][0]
                for field in requested if field in evidence_labels
            ]
            if missing:
                detail = missing[0] if len(missing) == 1 else " and ".join(missing)
                return (
                    f"I couldn't find {detail} for {entities[0][0]} in the approved "
                    "information available to you."
                ), matched_entries[:1]
        if contextual and matched_entries and plan.field in {"budget", "deadline", "technology", "reference"}:
            requested_detail = evidence_labels[plan.field][0]
            title = str(matched_entries[0].get("title") or "the approved document")
            return (
                f"I couldn't find {requested_detail} in **{title}**. "
                "The approved information available here doesn't include it."
            ), matched_entries[:1]
        if contextual and matched_entries:
            titles = ", ".join(
                str(entry.get("title") or "the document") for entry in matched_entries[:2]
            )
            return (
                f"I couldn't find that detail in {titles}. "
                "The approved material available here doesn't provide enough evidence to answer it."
            ), matched_entries[:2]
        if entries:
            return (
                "I found approved information, but it doesn't answer that specific question. "
                "Could you clarify what detail you need?"
            ), []
        return (
            "I couldn't find an approved document with matching information. "
            "Try a different name or topic, or tell me which document to check."
        ), []

    def _local_record_answer(self, result: ApplicationDataResult, query: str = "") -> str:
        plan = analyze_query(query)
        if not result.available:
            return result.limitation or "I can't access that information right now. Please try again later."
        if result.summary_text:
            return result.summary_text
        if not result.records and plan.mode != "count":
            if plan.entity_label:
                return f"I couldn't find a matching record for {plan.entity_label} in the information available to you."
            if result.limitation:
                return result.limitation
            return "I couldn't find any matching records in the information available to you. Try a different name or status."

        records = result.records
        if plan.mode == "count":
            if result.grouped_counts is not None:
                labels = {"approved": "Approved", "pending": "Pending", "rejected": "Rejected"}
                counts = result.grouped_counts
                return "Qualification status counts:\n\n" + "\n".join(
                    f"- **{labels.get(status, status.title())}:** {int(counts.get(status, 0))}"
                    for status in ("approved", "pending", "rejected")
                )
            count = result.total_count if result.total_count is not None else len(records)
            scope = plan.status or ("approved" if re.search(r"\bapproved\b", query, re.I) else "matching")
            if result.intent == "follow_ups" and re.search(r"\b(overdue|past due|late)\b", query, re.I):
                scope = "overdue"
            noun = {
                "opportunities": "opportunities", "opportunity_search": "opportunities",
                "contacts": "project contacts", "teams": "employees",
                "notifications": "notifications", "follow_ups": "follow-ups",
                "communications": "conversations", "deals": "deals",
                "proposals": "proposals", "assignments": "assignments",
            }.get(result.intent or "", str(result.intent or "records").replace("_", " "))
            if count == 1:
                noun = {
                    "opportunities": "opportunity", "opportunity_search": "opportunity",
                    "contacts": "project contact", "teams": "employee",
                    "notifications": "notification", "follow_ups": "follow-up",
                    "communications": "conversation", "deals": "deal",
                    "proposals": "proposal", "assignments": "assignment",
                }.get(result.intent or "", noun)
            if result.intent == "notifications" and re.search(r"\b(unread|not read)\b", query, re.I):
                scope = "unread"
            answer = f"There {'is' if count == 1 else 'are'} {count} {scope} {noun}."
            if result.intent == "follow_ups" and re.search(
                r"\b(which|what)\b.{0,60}\b(opportunit\w*|projects?|deals?)\b.{0,50}\b(related|associated|for)\b",
                query, re.I,
            ):
                titles = list(dict.fromkeys(
                    str(row.get("title") or "").strip()
                    for row in records if str(row.get("title") or "").strip()
                ))
                if titles:
                    answer += "\n\nRelated opportunities:\n" + "\n".join(
                        f"- {title[:200]}" for title in titles[:10]
                    )
            return answer + (f" {result.limitation}" if result.limitation else "")

        field_labels = {
            "budget": "Budget",
            "deadline": "Deadline",
            "technology": "Technologies",
            "assignment": "Responsible employee",
            "qualification_reason": "Review reason",
            "qualification_score": "Recorded qualification score",
            "qualification_status": "Qualification status",
            "eligibility_status": "Eligibility status",
            "priority": "Priority",
            "status": "Status",
            "contact": "Project contact",
            "employee": "Employee",
            "availability": "Availability and workload",
            "category": "Project category",
        }

        def field_value(row: dict[str, Any], field_name: str) -> str | None:
            if field_name == "budget":
                amount, currency = row.get("budget"), row.get("currency")
                if amount in (None, ""):
                    return None
                amount_text = str(amount).strip()
                currency_text = str(currency or "").strip()
                if currency_text and currency_text.casefold() not in amount_text.casefold():
                    return f"{currency_text} {amount_text}"
                return amount_text
            if field_name == "deadline":
                return str(row.get("deadline") or "").strip() or None
            if field_name == "category":
                value = row.get("category") or row.get("project_type")
                return str(value or "").strip() or None
            if field_name == "technology":
                technologies = row.get("required_technologies")
                if isinstance(technologies, (list, tuple, set)):
                    value = ", ".join(str(item) for item in technologies if item)
                    return value or None
                if isinstance(technologies, str):
                    return technologies.strip() or None
                return None
            if field_name == "assignment":
                assigned = str(row.get("assigned_to_name") or "").strip()
                if assigned:
                    return assigned
                if row.get("assignment_lookup_available") is False:
                    return "Assignment information is unavailable because no authoritative assignment result was returned."
                if row.get("assignment_lookup_available") is True:
                    return "No responsible employee is currently assigned."
                if str(row.get("status") or "").casefold() in {"queued", "unassigned"}:
                    return "No responsible employee is assigned; this opportunity is in the shared queue."
                return "Assignment information is unavailable; no current assignment state was returned."
            if field_name == "contact":
                contacts = row.get("contact_names")
                if isinstance(contacts, list):
                    values = []
                    for contact in contacts[:10]:
                        if not isinstance(contact, dict) or not contact.get("name"):
                            continue
                        value = str(contact["name"])[:160]
                        if contact.get("verified"):
                            value += " (verified)"
                        if contact.get("opted_out"):
                            value += " (opted out of outreach)"
                        values.append(value)
                    return ", ".join(values) or None
                return None
            if field_name == "employee":
                return str(row.get("employee_name") or "").strip() or None
            if field_name == "availability":
                availability = str(row.get("availability") or "").strip()
                if not availability:
                    return None
                workload = row.get("current_workload")
                capacity = row.get("max_workload")
                status = "available for assignment" if row.get("is_available_for_auto_assignment") else availability
                if workload is not None and capacity is not None:
                    return f"{status}; workload {workload} of {capacity}"
                return status
            if field_name == "qualification_reason":
                reason = row.get("qualification_reason")
                if isinstance(reason, str) and reason.lstrip().startswith("{"):
                    try:
                        reason = json.loads(reason)
                    except (json.JSONDecodeError, TypeError):
                        pass
                if isinstance(reason, dict):
                    eligibility = reason.get("eligibility") or {}
                    qualification = reason.get("qualification") or {}
                    pieces = qualification.get("reasons") if isinstance(qualification, dict) else None
                    if not pieces and isinstance(eligibility, dict):
                        pieces = eligibility.get("reasons")
                    if isinstance(pieces, list):
                        return "; ".join(str(piece) for piece in pieces if piece) or None
                if isinstance(reason, str):
                    return reason.strip() or None
                return None
            if field_name == "qualification_score":
                score = row.get("qualification_score")
                if score is None:
                    return None
                return f"{score} points"
            if field_name == "qualification_status":
                return str(row.get("qualifying_status") or row.get("qualification_status") or "").strip() or None
            if field_name == "eligibility_status":
                return str(row.get("eligibility_status") or "").strip() or None
            if field_name == "priority":
                return str(row.get("priority") or "").strip() or None
            if field_name == "status":
                return str(
                    row.get("status") or row.get("stage")
                    or row.get("qualifying_status") or row.get("qualification_status") or ""
                ).strip() or None
            return None

        requested = plan.fields or ((plan.field,) if plan.field else ())
        # A priority question may also ask for the numeric score, but do not
        # imply that the two measures are interchangeable.
        labels = [field for field in requested if field in field_labels]
        if labels:
            def display(row: dict[str, Any], field_name: str) -> str:
                value = field_value(row, field_name)
                if value is not None:
                    if field_name == "qualification_score" and row.get("priority"):
                        value += f", {row['priority']} priority"
                    return value
                return f"No {field_labels[field_name].casefold()} is recorded."

            selected = records[:plan.result_limit]
            if plan.mode == "compare" and len(selected) >= 2:
                header = "| Project | " + " | ".join(field_labels[field] for field in labels) + " |"
                separator = "|---|" + "|".join("---" for _ in labels) + "|"
                rows = [
                    "| " + str(row.get("title") or "This record").replace("|", "\\|")[:200]
                    + " | " + " | ".join(display(row, field).replace("|", "\\|") for field in labels) + " |"
                    for row in selected
                ]
                answer = "\n".join([header, separator, *rows])
            elif len(labels) == 1:
                field_name = labels[0]
                lines = []
                for row in selected:
                    title = str(row.get("title") or "This record")[:200]
                    if row.get("record_type") == "private_intake":
                        title += " (private intake; not yet assignable)"
                    lines.append(f"- **{title}:** {display(row, field_name)}")
                if plan.entity_label and len(lines) == 1:
                    answer = lines[0][2:]
                elif len(selected) == 1:
                    title = str(selected[0].get("title") or "This record")[:200]
                    if selected[0].get("record_type") == "private_intake":
                        title += " (private intake; not yet assignable)"
                    answer = f"**{title}**\n\n- **{field_labels[field_name]}:** {display(selected[0], field_name)}"
                else:
                    answer = f"Here are the {field_labels[field_name].casefold()} details I found:\n\n" + "\n".join(lines)
            elif len(selected) == 1:
                title = str(selected[0].get("title") or "This record")[:200]
                if selected[0].get("record_type") == "private_intake":
                    title += " (private intake; not yet assignable)"
                details = "\n".join(
                    f"- **{field_labels[field]}:** {display(selected[0], field)}"
                    for field in labels
                )
                answer = f"**{title}**\n\n{details}"
            else:
                lines = []
                for row in selected:
                    title = str(row.get("title") or "This record")[:200]
                    if row.get("record_type") == "private_intake":
                        title += " (private intake; not yet assignable)"
                    values = "; ".join(
                        f"{field_labels[field]}: {display(row, field)}" for field in labels
                    )
                    lines.append(f"- **{title}:** {values}")
                answer = "Here are the requested project details:\n\n" + "\n".join(lines)
            return answer + (f"\n\n{result.limitation}" if result.limitation else "")

        lines = []
        selected = records[:plan.result_limit]
        for row in selected:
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
            lines.append(title + (" - " + "; ".join(details) if details else ""))
        latest = bool(re.search(r"\b(latest|newest|most recent|recently|recent)\b", query, re.I))
        lead = f"Here are the {len(lines)} latest matching projects:" if latest else "Here's what I found:"
        answer = lead + "\n\n" + "\n".join(f"- {line}" for line in lines)
        return answer + (f"\n\n{result.limitation}" if result.limitation else "")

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
        conversation_id_if_new: str | None = None,
    ) -> Conversation:
        """Return an existing conversation or create a new one."""
        organization_id, user_id, _ = self._bind_identity(organization_id, user_id)
        # A deterministic id lets a client safely retry a request whose first
        # response was lost. Resolve that conversation before trying to create
        # it again; otherwise a retry could collide with the saved row.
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

        if conversation_id_if_new:
            existing = self._repository.get_conversation(conversation_id_if_new)
            if existing is not None:
                if existing.organization_id != organization_id:
                    raise ChatNotFoundError(
                        f"Conversation '{conversation_id_if_new}' not found."
                    )
                if existing.user_id != user_id:
                    raise ChatAuthorizationError(
                        "You do not have access to this conversation."
                    )
                return existing

        now = datetime.now(timezone.utc)
        new_conv = Conversation(
            id=conversation_id_if_new or str(uuid.uuid4()),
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
        idempotency_key: str | None = None,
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
        deterministic_new_conversation_id = (
            _chat_request_id("conversation", organization_id, user_id, "new", idempotency_key)
            if idempotency_key and not conversation_id else None
        )
        conv = self.start_or_get_conversation(
            organization_id=organization_id,
            user_id=user_id,
            conversation_id=conversation_id,
            conversation_id_if_new=deterministic_new_conversation_id,
        )

        assistant_message_id = (
            _chat_request_id("assistant", organization_id, user_id, conv.id, idempotency_key)
            if idempotency_key else None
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
            id=(
                _chat_request_id("user", organization_id, user_id, conv.id, idempotency_key)
                if idempotency_key else str(uuid.uuid4())
            ),
            conversation_id=conv.id,
            role=MessageRole.USER,
            content=message_text,
            created_at=now,
        )
        if consent_retry_user is None:
            if idempotency_key:
                prior_messages = self._repository.list_messages(conv.id)
                existing_user = next((item for item in prior_messages if item.id == user_msg.id), None)
                if existing_user is not None:
                    if existing_user.content != message_text:
                        raise ChatIdempotencyConflictError(
                            "This retry key was already used for a different message. Start a new message to continue."
                        )
                    user_msg = existing_user
                    user_index = prior_messages.index(existing_user)
                    prior_assistant = next(
                        (item for item in prior_messages[user_index + 1:] if item.role == MessageRole.ASSISTANT),
                        None,
                    )
                    if prior_assistant is not None:
                        try:
                            detail = self.get_conversation_detail(
                                conv.id, organization_id, user_id, role
                            )
                            prior_assistant = next(
                                (item for item in detail.messages if item.id == prior_assistant.id),
                                prior_assistant,
                            )
                        except Exception:
                            pass
                        return ChatResponse(
                            conversation_id=conv.id,
                            message=prior_assistant,
                            user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                            knowledge_sources=prior_assistant.knowledge_sources,
                            application_sources=prior_assistant.application_sources,
                            is_escalated=prior_assistant.is_escalated,
                            escalation_reason=prior_assistant.escalation_reason,
                            generation_status="replayed",
                        )
                else:
                    self._repository.add_message(user_msg)
            else:
                self._repository.add_message(user_msg)

        user_timestamp = user_msg.created_at
        if user_timestamp.tzinfo is None:
            user_timestamp = user_timestamp.replace(tzinfo=timezone.utc)

        now = max(
            datetime.now(timezone.utc),
            user_timestamp + timedelta(milliseconds=1),
        )

        def persist_local_response(**values):
            values.setdefault("user_message_created_at", user_msg.created_at)
            values.setdefault("response_message_id", assistant_message_id)
            values.setdefault("user_message_id", user_msg.id)
            return self._persist_local_response(**values)

        (prior_user_queries, prior_knowledge_source_ids,
         prior_application_source_ids, prior_application_source_types) = self._conversation_context(
            conv.id, user_msg.id
        )
        # A prior user query is not evidence that its entity was found. Only
        # sources attached to the immediately preceding assistant answer may
        # ground a follow-up; otherwise standalone organization questions can
        # accidentally inherit an old or nonexistent project.
        has_local_context = bool(prior_knowledge_source_ids or prior_application_source_ids)
        contextual_application_follow_up = (
            has_local_context
            and not requested_entity(message_text)
            and is_follow_up(message_text)
        )

        # 3. Build the deterministic query shape before escalation. Escalation
        # used to run first and treated any mention of a deadline as a proposed
        # commitment. That incorrectly intercepted multi-field factual follow-ups
        # (for example, "Give me its budget, technologies, qualification status
        # and deadline together"). A structured lookup may read current saved
        # commercial facts; it must not change or approve them.
        pre_escalation_plan = analyze_query(message_text)

        from .context_budget import comparison_direction, compare_budgets

        direction = comparison_direction(message_text)
        if (
            self._local_only_retrieval
            and direction
            and prior_user_queries
            and analyze_query(prior_user_queries[-1]).intent == "opportunities"
        ):
            ids = list(dict.fromkeys(prior_application_source_ids))[:5]
            retriever = self._application_data_retriever
            content = "I could not verify the previous projects for comparison."
            records = []
            try:
                resolve_titles = getattr(retriever, "resolve_source_titles", None)
                retrieve_pinned = getattr(retriever, "retrieve_with_context", None)
                if ids and self._context is not None and callable(resolve_titles) and callable(retrieve_pinned):
                    try:
                        titles = resolve_titles(
                            self._context, ids, source_types=prior_application_source_types
                        )
                    except TypeError:
                        titles = resolve_titles(self._context, ids)
                    if len(titles) == len(ids):
                        result = retrieve_pinned(
                            self._context, "Show 5 opportunities with budgets", ids
                        )
                        if isinstance(result, ApplicationDataResult) and result.available:
                            content, records = compare_budgets(
                                result.records, ids, organization_id, direction
                            )
            except Exception:
                content = "I could not safely retrieve the comparison records. Please retry."
                records = []

            return persist_local_response(
                conversation=conv, now=now, content=content, records=records
            )

        requested_record_fields = set(pre_escalation_plan.fields)
        # A terse field-only question (for example, "Deadline?") is a
        # follow-up only when the immediately preceding assistant answer
        # actually cited an authorized record. This keeps standalone field
        # requests from inheriting stale topics while supporting natural chat.
        field_only_follow_up = bool(
            has_local_context
            and requested_record_fields
            and not pre_escalation_plan.entities
            and len(tokens(message_text)) <= 2
            and pre_escalation_plan.intent in {None, "opportunities"}
        )
        contextual_application_follow_up = (
            contextual_application_follow_up or field_only_follow_up
        )
        has_record_anchor = bool(pre_escalation_plan.entities) or (
            (pre_escalation_plan.previous_reference or field_only_follow_up)
            and bool(prior_application_source_ids or prior_knowledge_source_ids)
        ) or (
            pre_escalation_plan.mode == "compare"
            and pre_escalation_plan.intent == "opportunities"
        ) or (
            pre_escalation_plan.intent == "opportunities"
            and len(application_search_query(message_text).split()) >= 3
        ) or is_knowledge_question(message_text)
        factual_retrieval_language = bool(re.search(
            r"\b(what|which|when|where|show|list|tell|give|get|provide|compare|"
            r"recorded|specified|listed|currently|how many)\b",
            message_text, re.I,
        ))
        commitment_or_change_language = bool(re.search(
            r"\b(should we|can we|could we|commit|promise|guarantee|quote|charge|offer|"
            r"approve|accept|change|update|modify|revise|extend|negotiate|agree to|"
            r"set a new|move the deadline|raise|lower|increase|decrease|reduce|waive|"
            r"recommend|recommendation|advise|fair price|what should we charge)\b",
            message_text, re.I,
        ))
        factual_record_attribute_lookup = (
            bool(requested_record_fields)
            and (factual_retrieval_language or field_only_follow_up)
            and not commitment_or_change_language
            and (has_record_anchor or pre_escalation_plan.mode in {"list", "count"})
        )
        escalation = (
            None if factual_record_attribute_lookup
            else requires_escalation(message_text)
        )
        if escalation:
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()),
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
                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                is_escalated=True,
                escalation_reason=escalation,
                escalation_message=ESCALATION_RESPONSE,
                escalation_notification_status=self._queue_escalation_review(
                    conversation_id=conv.id,
                    reason=escalation,
                ),
                generation_status="escalated",
            )

        # Small talk and generic help are answered locally before optional
        # Gemini planning/generation so they never trigger external consent.
        if not has_local_context:
            local_reply = local_smalltalk_reply(message_text)
            if local_reply:
                return persist_local_response(
                    conversation=conv, now=now, content=local_reply,
                    generation_status="local_only",
                )

        if needs_clarification(message_text, has_context=has_local_context) and (
            not pre_escalation_plan.intent or pre_escalation_plan.clarification_requirement
        ):
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content="What document or topic would you like me to look at?",
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                generation_status="local_only",
            )

        # Explicit business commands pass through the closed action registry.
        # Only registered, verified read handlers can execute in Batch A; all
        # other recognized actions return a truthful plan and make no changes.
        explicit_action_instruction = bool(re.search(
            r"\b(evaluate|reevaluate|re-evaluate|assign|reassign|prepare|draft|"
            r"schedule|cancel|send|create|update|change|approve|enable|pause|resume|"
            r"execute|run discovery|discover|fetch)\b",
            message_text, re.I,
        )) or bool(re.search(
            r"\b(?:qualify|score)\s+(?:(?:all|these|those|the|this|pending|approved)\s+)?"
            r"(?:projects?|opportunit(?:y|ies)|leads?|them)\b",
            message_text, re.I,
        ))
        factual_local_request = bool(
            pre_escalation_plan.intent
            or (requested_record_fields and factual_retrieval_language)
            or is_knowledge_question(message_text)
        )
        # Preserve the registered read-only action path for a plain scoped
        # opportunity list (including a simple status filter). Rich structured
        # queries stay on the query planner/retriever path so their filters,
        # ordering, and field projection are not lost in the coarser action
        # schema.
        simple_registered_opportunity_read = bool(
            pre_escalation_plan.intent == "opportunities"
            and pre_escalation_plan.mode == "list"
            and not pre_escalation_plan.entities
            and not pre_escalation_plan.fields
            and pre_escalation_plan.minimum_budget is None
            and pre_escalation_plan.maximum_budget is None
            and pre_escalation_plan.currency is None
            and not pre_escalation_plan.technologies
            and pre_escalation_plan.category is None
            and pre_escalation_plan.assignment_state is None
            and pre_escalation_plan.date_window is None
            and pre_escalation_plan.sort_field is None
            and pre_escalation_plan.group_by is None
        )
        from ..agent.read_intent import protected_read_action

        protected_action = protected_read_action(message_text)
        preserve_precise_local_lookup = (
            not protected_action
            and not explicit_action_instruction
            and (
                contextual_application_follow_up
                or (
                    factual_local_request
                    and not simple_registered_opportunity_read
                )
            )
        )
        if (
            self._local_only_retrieval
            and self._agent_runtime is not None
            and (
                not factual_local_request
                or explicit_action_instruction
                or simple_registered_opportunity_read
                or protected_action is not None
                # When an explicitly consented, prompt-only Gemini planner is
                # actually configured, let it select a registered tool before
                # local query planning. No retrieved application or KB data is
                # included in that request. If planning is unavailable, factual
                # records continue through the deterministic scoped retriever.
                or (
                    external_processing_consent
                    and getattr(self._agent_runtime, "planning_provider", None) is not None
                )
            )
        ):
            if self._context is None:
                raise ChatAuthorizationError("Agent routing requires trusted membership context.")
            agent_turn = self._agent_runtime.handle(
                message=message_text,
                context=self._context,
                external_processing_consent=external_processing_consent,
                idempotency_key=idempotency_key or user_msg.id,
                prefer_scoped_retrieval=preserve_precise_local_lookup,
            )
            if agent_turn is not None:
                if agent_turn.intent:
                    app_result = ApplicationDataResult(
                        intent=agent_turn.intent,
                        records=list(agent_turn.records),
                        available=agent_turn.available,
                        limitation=agent_turn.limitation,
                    )
                    answer = self._local_record_answer(app_result, message_text)
                    return persist_local_response(
                        conversation=conv, now=now, content=answer,
                        records=list(agent_turn.records), agent_plan=agent_turn.plan,
                        agent_execution=agent_turn.execution,
                    )
                return persist_local_response(
                    conversation=conv, now=now, content=agent_turn.message,
                    agent_plan=agent_turn.plan, agent_execution=agent_turn.execution,
                    generation_status=agent_turn.generation_status,
                )

        # Private application and Knowledge Base data remain local. A shared
        # deterministic query plan resolves follow-up references before either
        # retriever runs, and field requests are answered only from matching
        # authorized evidence.
        if self._local_only_retrieval:
            prior_application_titles: list[str] = []
            title_resolver = getattr(self._application_data_retriever, "resolve_source_titles", None)
            if prior_application_source_ids and callable(title_resolver) and self._context is not None:
                try:
                    try:
                        prior_application_titles = title_resolver(
                            self._context, prior_application_source_ids,
                            source_types=prior_application_source_types,
                        )
                    except TypeError:
                        prior_application_titles = title_resolver(self._context, prior_application_source_ids)
                except Exception:
                    # If source hydration fails, never infer an entity from an
                    # unverified conversation record. The user can clarify it.
                    prior_application_titles = []
            if (
                contextual_application_follow_up
                and len(prior_application_titles) > 1
                and not re.search(r"\b(compare|both|those two|these two|the two)\b", message_text, re.I)
                and not re.search(r"\b(first|former|second|latter)\s+(?:one|project)?\b", message_text, re.I)
            ):
                choices = ", ".join(prior_application_titles[:3])
                return persist_local_response(
                    conversation=conv, now=now,
                    content=f"Which project do you mean: {choices}?",
                )
            application_query = contextualize_query(
                message_text, prior_user_queries, prior_application_titles,
                allow_contextual_field=field_only_follow_up,
            )
            local_query = contextualize_query(message_text, prior_user_queries)
            query_plan = analyze_query(application_query)
            application_result = ApplicationDataResult()
            if self._application_data_retriever is not None:
                if self._context is None:
                    raise ChatAuthorizationError("Application retrieval requires trusted membership context.")
                pinned_ids = prior_application_source_ids if contextual_application_follow_up else []
                retrieve_with_context = getattr(
                    self._application_data_retriever, "retrieve_with_context", None
                )
                if pinned_ids and callable(retrieve_with_context):
                    application_result = retrieve_with_context(
                        self._context, application_query, pinned_ids
                    )
                else:
                    application_result = self._application_data_retriever.retrieve(
                        self._context, application_query
                    )
                if not isinstance(application_result, ApplicationDataResult):
                    raise RuntimeError("Application data tool returned an invalid result.")
                if application_result.intent and any(
                    row.get("organization_id") != organization_id
                    for row in application_result.records
                ):
                    raise ChatAuthorizationError("Application data did not match the verified organization.")

            def has_requested_application_value() -> bool:
                requested = query_plan.fields or ((query_plan.field,) if query_plan.field else ())
                if not requested:
                    return False
                field_keys = {
                    "budget": "budget", "deadline": "deadline",
                    "technology": "required_technologies", "assignment": "assigned_to_name",
                    "qualification_reason": "qualification_reason",
                    "qualification_score": "qualification_score", "priority": "priority",
                    "qualification_status": "qualifying_status", "status": "status",
                    "contact": "contact_names", "employee": "employee_name",
                    "availability": "availability",
                    "category": "category",
                }
                keys = [field_keys[field] for field in requested if field in field_keys]
                return any(
                    row.get(key) not in (None, "", [])
                    for row in application_result.records for key in keys
                )

            # Application lists/counts and explicitly requested structured
            # fields are direct answers. A named project overview is allowed to
            # search approved KB content first, which often has richer context.
            direct_empty_query = bool(
                application_result.intent
                and application_result.available
                and (
                    query_plan.mode == "count"
                    or application_result.grouped_counts is not None
                    or application_result.summary_text is not None
                    or (
                        query_plan.mode == "list"
                        and query_plan.intent in {"opportunities", "teams"}
                        and not query_plan.entities
                    )
                )
            )
            if application_result.intent and (
                application_result.records
                or application_result.summary_text
                or direct_empty_query
            ):
                app_is_direct_request = (
                    bool(application_result.summary_text)
                    or application_result.grouped_counts is not None
                    or query_plan.mode in {"count", "compare"}
                    or (query_plan.mode == "list" and not query_plan.entity_terms)
                    or (query_plan.field and has_requested_application_value())
                    or application_result.intent != "opportunity_search"
                )
                if app_is_direct_request:
                    if query_plan.entity_terms and query_plan.mode == "single" and len(application_result.records) > 1:
                        choices = ", ".join(
                            str(row.get("title") or "a matching record")
                            for row in application_result.records[:3]
                        )
                        return persist_local_response(
                            conversation=conv, now=now,
                            content=f"I found more than one matching record ({choices}). Which one do you mean?",
                            records=application_result.records[:3],
                        )
                    return persist_local_response(
                        conversation=conv, now=now,
                        content=self._local_record_answer(application_result, application_query),
                        records=(
                            [] if query_plan.mode == "count" or application_result.summary_text
                            else application_result.records
                        ),
                    )

            knowledge_entries = self._knowledge_retriever.retrieve_relevant(
                organization_id=organization_id, query=local_query,
                limit=8 if is_broad_knowledge_question(message_text) else 5,
            )
            if contextual_application_follow_up and prior_knowledge_source_ids:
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
                    return persist_local_response(
                        conversation=conv, now=now,
                        content=f"I found a few close matches: {choices}. Which one should I use?",
                        knowledge_entries=knowledge_entries[:3],
                    )
                answer, answer_sources = self._knowledge_answer(
                    local_query, knowledge_entries, broad=broad,
                    contextual=contextual_application_follow_up,
                )
                # If local application records contain the requested field,
                # prefer that authoritative structured value over a less
                # specific document passage.
                if not has_requested_application_value():
                    return persist_local_response(
                        conversation=conv, now=now,
                        content=answer,
                        knowledge_entries=answer_sources[:3],
                    )
                return persist_local_response(
                    conversation=conv, now=now,
                    content=self._local_record_answer(application_result, application_query),
                    records=application_result.records,
                )

            # An unavailable application service must not prevent an
            # independently authorized local Knowledge Base answer. Defer the
            # service error until after local document retrieval; if no
            # approved source answers the request, preserve the truthful
            # unavailable state instead of turning it into an empty result.
            if application_result.intent and not application_result.available:
                return persist_local_response(
                    conversation=conv,
                    now=now,
                    content=application_result.limitation or (
                        "I couldn’t retrieve that authorized business information just now. Please retry shortly."
                    ),
                    generation_status="unavailable",
                )

            if application_result.intent:
                if application_result.records:
                    return persist_local_response(
                        conversation=conv, now=now,
                        content=self._local_record_answer(application_result, application_query),
                        records=application_result.records,
                    )
                # A missing-field answer is factual only after the named entity
                # was actually found in an approved source. Empty retrieval
                # means the entity itself was not found, not that its field is
                # confirmed absent.
                answer = self._local_record_answer(application_result, application_query)
                return persist_local_response(
                    conversation=conv, now=now, content=answer,
                )

            # A specific entity/field lookup is a private retrieval request,
            # even when it matches no approved document. Do not route it to
            # the external-generation consent flow, which could imply that
            # private records may be searched externally. Also distinguish
            # “no matching source” from a field confirmed absent on a record.
            if query_plan.entity_terms and query_plan.fields:
                entities = query_plan.entities
                label = entities[0][0] if entities else "that record"
                return persist_local_response(
                    conversation=conv,
                    now=now,
                    content=(
                        f"I couldn't find an approved record or document matching {label}, "
                        "so I can't verify the requested information."
                    ),
                )

            if is_knowledge_question(message_text) or (
                contextual_application_follow_up and prior_knowledge_source_ids
            ):
                list_approved = getattr(self._knowledge_retriever, "list_approved", None)
                approved = list_approved(organization_id) if callable(list_approved) else None
                if approved == []:
                    answer = "There are no approved documents available in your organization’s Knowledge Base yet."
                elif prior_knowledge_source_ids:
                    answer = "I couldn’t find enough approved information to answer that follow-up. Which detail should I check?"
                else:
                    answer = "I couldn’t find enough approved information to answer that. Try another topic or name a document, and I’ll check it."
                return persist_local_response(
                    conversation=conv, now=now, content=answer,
                )

        # Fail closed when no local authorized result is available and provider
        # generation is disabled. Never replace the integrated provider with demo output.
        if not self._provider.is_available:
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content=PROVIDER_UNAVAILABLE_RESPONSE, created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                generation_status="unavailable",
            )

        # A current-message checkbox cannot authorize old conversation turns.
        # Do not retrieve organization context until this request is confirmed.
        if getattr(self._provider, "requires_external_processing_consent", False) and not external_processing_consent:
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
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
                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                generation_status="consent_required",
            )

        # Only after consent and DLP approval may external generation proceed.
        if getattr(self._provider, "requires_external_processing_consent", False) and not external_prompt_is_eligible(message_text):
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT, content=EXTERNAL_PROMPT_RESTRICTION_RESPONSE,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(conversation_id=conv.id, message=assistant_msg,
                                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at, generation_status="restricted")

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
                failure_message, failure_status = _provider_failure_message(exc)
                assistant_msg = ChatMessage(
                    id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
                    role=MessageRole.ASSISTANT,
                    content=failure_message,
                    created_at=now,
                )
                self._repository.add_message(assistant_msg)
                return ChatResponse(
                    conversation_id=conv.id, message=assistant_msg,
                    user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                    generation_status=failure_status,
                )
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT, content=result.answer[:12000],
                is_escalated=result.is_escalated,
                escalation_reason=result.escalation_reason,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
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
            if application_result.intent and not application_result.available:
                assistant_msg = ChatMessage(
                    id=assistant_message_id or str(uuid.uuid4()),
                    conversation_id=conv.id,
                    role=MessageRole.ASSISTANT,
                    content=application_result.limitation or (
                        "I couldn’t retrieve that authorized business information just now. Please retry shortly."
                    ),
                    created_at=now,
                )
                self._repository.add_message(assistant_msg)
                return ChatResponse(
                    conversation_id=conv.id, message=assistant_msg,
                    user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                    generation_status="unavailable",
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
            failure_message, failure_status = _provider_failure_message(exc)
            assistant_msg = ChatMessage(
                id=assistant_message_id or str(uuid.uuid4()), conversation_id=conv.id,
                role=MessageRole.ASSISTANT,
                content=failure_message,
                created_at=now,
            )
            self._repository.add_message(assistant_msg)
            return ChatResponse(
                conversation_id=conv.id, message=assistant_msg,
                user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
                generation_status=failure_status,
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
        used_application_records = [
            row for row in application_result.records if row.get("id") in used_application_ids
        ]
        application_source_types = {
            str(row["id"]): self._application_source_type(row)
            for row in used_application_records if row.get("id")
        }
        application_sources = [self._application_source(row) for row in used_application_records]

        # 7. Persist assistant message
        assistant_msg = ChatMessage(
            id=assistant_message_id or str(uuid.uuid4()),
            conversation_id=conv.id,
            role=MessageRole.ASSISTANT,
            content=result.answer,
            knowledge_source_ids=used_source_ids,
            application_source_ids=used_application_ids,
            application_source_types=application_source_types,
            application_sources=application_sources,
            is_escalated=result.is_escalated,
            escalation_reason=result.escalation_reason,
            created_at=now,
        )
        self._repository.add_message(assistant_msg)

        return ChatResponse(
            conversation_id=conv.id,
            message=assistant_msg,
            user_message_id=user_msg.id, user_message_created_at=user_msg.created_at,
            knowledge_sources=[
                self._knowledge_source(e)
                for e in knowledge_entries
                if e.get("id") in used_source_ids
            ],
            application_sources=application_sources,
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
        hydrate_application = getattr(self._application_data_retriever, "resolve_source_records", None)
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
            if message.application_source_ids and callable(hydrate_application) and self._context is not None:
                try:
                    application_sources = hydrate_application(
                        self._context, message.application_source_ids,
                        source_types=message.application_source_types,
                    )
                except Exception:
                    application_sources = []
                message = message.model_copy(update={"application_sources": application_sources})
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

    def rename_conversation(
        self, conversation_id: str, title: str,
        organization_id: str, user_id: str, role: str,
    ) -> Conversation:
        organization_id, user_id, trusted_role = self._bind_identity(
            organization_id, user_id, role
        )
        if trusted_role == "viewer":
            raise ChatAuthorizationError("This role cannot change conversation history.")
        conversation = self._repository.get_conversation(conversation_id)
        if conversation is None or conversation.organization_id != organization_id:
            raise ChatNotFoundError("Conversation was not found.")
        # Conversation management is always owner-scoped, including for Admins.
        if conversation.user_id != user_id:
            raise ChatNotFoundError("Conversation was not found.")
        rename = getattr(self._repository, "rename_conversation", None)
        if not callable(rename):
            raise ChatRepositoryError("Conversation renaming is unavailable.")
        updated = rename(conversation_id, user_id, title)
        if updated is None:
            raise ChatNotFoundError("Conversation was not found.")
        return updated

    def delete_conversation(
        self, conversation_id: str,
        organization_id: str, user_id: str, role: str,
    ) -> bool:
        organization_id, user_id, trusted_role = self._bind_identity(
            organization_id, user_id, role
        )
        if trusted_role == "viewer":
            raise ChatAuthorizationError("This role cannot change conversation history.")
        conversation = self._repository.get_conversation(conversation_id)
        if conversation is None or conversation.organization_id != organization_id:
            raise ChatNotFoundError("Conversation was not found.")
        if conversation.user_id != user_id:
            raise ChatNotFoundError("Conversation was not found.")
        delete = getattr(self._repository, "delete_conversation", None)
        if not callable(delete):
            raise ChatRepositoryError("Conversation deletion is unavailable.")
        if not delete(conversation_id, user_id):
            raise ChatNotFoundError("Conversation was not found.")
        return True
