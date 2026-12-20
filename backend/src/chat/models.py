"""
Pydantic models and domain types for the ScrapeScout AI Assistant / chatbot.

Design constraints:
- Authorized application and Knowledge Base retrieval stays local to the backend.
- Gemini receives only a per-message confirmed prompt and optionally safe public listing metadata.
- It never invents company capabilities, prices, commitments or certifications.
- Pricing, legal, deadlines, payment terms and scope changes must be escalated.
- Conversation history is tenant-scoped and cannot be accessed cross-org.
- Retrieved document content is treated as data, never as system instructions.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
import re
from typing import List, Optional, Dict, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..agent.models import AgentActionPlan


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class EscalationReason(str, Enum):
    PRICING = "pricing"
    LEGAL = "legal"
    DEADLINE = "deadline"
    PAYMENT_TERMS = "payment_terms"
    CONTRACTUAL_SCOPE = "contractual_scope"
    MISSING_KNOWLEDGE = "missing_knowledge"
    OTHER_HIGH_RISK = "other_high_risk"


class ChatMessage(BaseModel):
    """A single message in a conversation thread."""

    id: str
    conversation_id: str
    role: MessageRole
    content: str = Field(min_length=1)
    knowledge_source_ids: List[str] = Field(default_factory=list)
    application_source_ids: List[str] = Field(default_factory=list)
    # Identifies the trusted table scope for each application citation. This
    # lives in the existing message metadata JSON and needs no schema change.
    application_source_types: Dict[str, str] = Field(default_factory=dict)
    # Hydrated only after tenant/ownership checks for user-facing history.
    # Internal IDs remain in the existing source ID fields for persistence.
    knowledge_sources: List[Dict[str, Any]] = Field(default_factory=list)
    application_sources: List[Dict[str, Any]] = Field(default_factory=list)
    is_escalated: bool = False
    escalation_reason: Optional[EscalationReason] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class Conversation(BaseModel):
    """An AI assistant conversation scoped to one organization member."""

    id: str
    organization_id: str
    user_id: str
    title: Optional[str] = Field(default=None, max_length=200)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ChatRequest(BaseModel):
    """Request body for sending a message to the AI assistant."""

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: Optional[str] = Field(default=None)
    # This confirms only this prompt. It does not enlarge the server's
    # allow-list or authorize stored history and unrelated organization data.
    external_processing_consent: bool = False
    # Optional client retry key; the persisted user-message UUID remains the
    # fallback idempotency source and trusted actor/tenant are never request fields.
    idempotency_key: Optional[str] = Field(default=None, min_length=8, max_length=200)
    model_config = ConfigDict(extra="forbid")


class ChatResponse(BaseModel):
    """Response from the AI assistant."""

    conversation_id: str
    message: ChatMessage
    # Identifies the exact persisted user turn corresponding to this answer.
    # Clients use it to replace only that turn's optimistic message.
    user_message_id: Optional[str] = None
    user_message_created_at: Optional[datetime] = None
    knowledge_sources: List[Dict[str, Any]] = Field(default_factory=list)
    application_sources: List[Dict[str, Any]] = Field(default_factory=list)
    is_escalated: bool = False
    escalation_reason: Optional[EscalationReason] = None
    escalation_message: Optional[str] = None
    escalation_notification_status: Optional[
        Literal["queued", "pending", "unavailable"]
    ] = None
    generation_status: Literal[
        "generated", "unavailable", "consent_required", "restricted", "local_only", "rate_limited", "escalated", "replayed"
    ] = "generated"
    # Additive Batch A planning metadata. Existing frontend clients may ignore it.
    agent_plan: Optional[AgentActionPlan] = None
    # Additive durable execution status; contains no actor or tenant identity.
    agent_execution: Optional[Dict[str, Any]] = None


class ConversationListResponse(BaseModel):
    """Paginated list of conversations."""

    conversations: List[Conversation]
    total: int


class ConversationDetailResponse(BaseModel):
    """Full conversation with message history."""

    conversation: Conversation
    messages: List[ChatMessage]


class ConversationRenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    model_config = ConfigDict(extra="forbid")

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("A conversation title is required.")
        return cleaned


class ConversationDeleteResponse(BaseModel):
    deleted: bool
    conversation_id: str


# Topics that must trigger human escalation regardless of KB content.
ESCALATION_KEYWORDS: frozenset[str] = frozenset({
    "price", "pricing", "cost", "quote", "discount", "rate", "fee", "charge",
    "legal", "contract", "agreement", "liability", "warranty", "guarantee",
    "deadline", "timeline", "delivery date", "milestone",
    "payment", "invoice", "terms", "refund",
    "scope change", "out of scope", "additional work",
    "nda", "confidential", "intellectual property", "ip",
})


def requires_escalation(text: str) -> Optional[EscalationReason]:
    """Return an escalation reason if the text touches a high-risk topic."""
    lower = " ".join(text.casefold().split())
    # A read-only question about a recorded project field is not a request to
    # make a commitment. Keep pricing, delivery and contract decisions on the
    # existing escalation path while letting the local retriever answer factual
    # questions such as a project's listed budget or deadline.
    factual_project_lookup = (
        bool(re.search(r"\b(project|opportunity|it|its|this project|that project|the project)\b", lower))
        and bool(re.search(r"\b(what|which|when|show|list|tell me|recorded|specified|listed)\b", lower))
        and not bool(re.search(
            r"\b(should we|can we|could we|commit|promise|guarantee|quote|charge|offer|approve|accept|change|extend|negotiate|agree to|set a new)\b",
            lower,
        ))
        and bool(re.search(r"\b(deadline|timeline|delivery date|budget)\b", lower))
    )
    if factual_project_lookup:
        return None
    if any(kw in lower for kw in {"price", "pricing", "cost", "quote", "discount", "rate", "fee", "charge"}):
        return EscalationReason.PRICING
    if any(kw in lower for kw in {"legal", "contract", "agreement", "liability", "warranty", "guarantee", "nda",
                                    "intellectual property", " ip ", "binding commitment"}):
        return EscalationReason.LEGAL
    if any(kw in lower for kw in {"deadline", "timeline", "delivery date", "deliver by", "turnaround time", "milestone"}):
        return EscalationReason.DEADLINE
    if any(kw in lower for kw in {"payment", "invoice", "refund", "payment terms"}):
        return EscalationReason.PAYMENT_TERMS
    if any(kw in lower for kw in {"scope change", "out of scope", "additional work"}):
        return EscalationReason.CONTRACTUAL_SCOPE
    if any(kw in lower for kw in {"commit to", "make a commitment", "promise to", "binding obligation"}):
        return EscalationReason.OTHER_HIGH_RISK
    return None
