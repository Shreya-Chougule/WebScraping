"""
Pydantic schemas and domain enums for Member 4 Opportunity Assignment Management.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
import re
from typing import Dict, List, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class AvailabilityStatus(str, Enum):
    """Supported employee availability states (README/plan.md §6.3)."""

    AVAILABLE = "available"
    BUSY = "busy"
    UNAVAILABLE = "unavailable"
    ON_LEAVE = "on_leave"


class AssignmentMode(str, Enum):
    """How an assignment record was created."""

    MANUAL = "manual"
    ROUND_ROBIN = "round_robin"
    REASSIGNED = "reassigned"
    SHARED_QUEUE = "shared_queue"


class AssignmentStatus(str, Enum):
    """Lifecycle state of an assignment record."""

    ACTIVE = "active"
    QUEUED = "queued"
    REASSIGNED = "reassigned"
    RELEASED = "released"


class AssignmentAction(str, Enum):
    """Audit event types recorded in assignment history."""

    MANUAL_ASSIGNED = "manual_assigned"
    AUTO_ASSIGNED = "auto_assigned"
    QUEUED = "queued"
    REASSIGNED = "reassigned"
    COLLABORATOR_ADDED = "collaborator_added"
    COLLABORATOR_REMOVED = "collaborator_removed"


class TeamMemberInfo(BaseModel):
    """
    Normalized team member contract consumed from Member 1's TeamProvider.
    """

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    email: Optional[str] = None
    role: str = Field(default="employee", min_length=1)
    availability: AvailabilityStatus = AvailabilityStatus.AVAILABLE
    is_eligible: bool = True
    current_workload: int = Field(default=0, ge=0)
    max_workload: int = Field(default=5, ge=0)
    # None means skills have not been recorded. An empty list means an
    # administrator verified that no skills are currently recorded.
    skills: Optional[List[str]] = Field(default=None, max_length=30)

    model_config = ConfigDict(from_attributes=True)

    @property
    def has_capacity(self) -> bool:
        return self.current_workload < self.max_workload

    @property
    def is_available_for_auto_assignment(self) -> bool:
        return (
            self.is_eligible
            and self.availability == AvailabilityStatus.AVAILABLE
            and self.has_capacity
        )

    @field_validator("skills")
    @classmethod
    def validate_skills(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return None
        normalized = []
        seen = set()
        for skill in value:
            if not isinstance(skill, str):
                raise ValueError("Employee skills must be text values.")
            clean = " ".join(skill.split())
            if not clean or len(clean) > 60 or any(ord(ch) < 32 for ch in clean):
                raise ValueError("Employee skill entries must contain 1 to 60 printable characters.")
            key = clean.casefold()
            if key not in seen:
                seen.add(key)
                normalized.append(clean)
        return normalized


class QualifiedOpportunityInfo(BaseModel):
    """
    Normalized organization-owned opportunity association consumed by Member
    4. The legacy `project_id` input alias means the association ID only; a
    shared/global project ID belongs in `source_project_id`.
    """

    opportunity_association_id: str = Field(
        min_length=1,
        validation_alias=AliasChoices("opportunity_association_id", "project_id"),
    )
    source_project_id: Optional[str] = Field(default=None, min_length=1)
    title: str = Field(min_length=1)
    eligibility_status: str = Field(default="eligible", min_length=1)
    qualifying_status: str = Field(default="pending", min_length=1)
    commercial_fit_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    score_band: Optional[str] = None
    source_name: Optional[str] = None
    client_name: Optional[str] = None
    contact_info: Optional[str] = None
    required_technologies: List[str] = Field(default_factory=list, max_length=50)
    is_qualified: bool = True

    model_config = ConfigDict(from_attributes=True)

    @property
    def can_be_assigned(self) -> bool:
        return (
            self.is_qualified
            and self.qualifying_status.strip().lower() == "approved"
        )


class AssignmentRecommendationCandidate(BaseModel):
    employee_id: str
    employee_name: str
    availability: AvailabilityStatus
    current_workload: int = Field(ge=0)
    capacity: int = Field(ge=0)
    skill_fit: Literal["matched", "partial", "no_match", "unknown"]
    matched_skills: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    skill_match_percent: Optional[float] = Field(default=None, ge=0, le=100)
    explanation: str


class AssignmentRecommendationResponse(BaseModel):
    opportunity_id: str
    required_skills: List[str] = Field(default_factory=list)
    status: Literal["recommended", "no_eligible_employee", "insufficient_skill_evidence", "no_verified_match"]
    candidates: List[AssignmentRecommendationCandidate] = Field(default_factory=list)
    explanation: str


class AssignmentRecord(BaseModel):
    """Persistent assignment or shared-queue entry for an opportunity."""

    id: str
    project_id: str
    assigned_to: Optional[str] = None
    assigned_to_name: Optional[str] = None
    assigned_by: Optional[str] = None
    assigned_by_name: Optional[str] = None
    assignment_mode: AssignmentMode
    status: AssignmentStatus
    is_current: bool = True
    collaborator_ids: List[str] = Field(default_factory=list)
    reason: Optional[str] = None
    assigned_at: datetime
    ended_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class AssignmentHistoryEntry(BaseModel):
    """Immutable audit log entry for assignment & collaborator changes."""

    id: str
    assignment_id: Optional[str] = None
    project_id: str
    action: AssignmentAction
    from_user_id: Optional[str] = None
    to_user_id: Optional[str] = None
    actor_user_id: Optional[str] = None
    details: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ============================================================
# API REQUEST & RESPONSE SCHEMAS
# ============================================================


class AutoAssignRequest(BaseModel):
    """Optional parameters for automatic round-robin assignment."""

    reason: Optional[str] = Field(default=None, max_length=500)


class ManualAssignRequest(BaseModel):
    """Request body for manually assigning an opportunity to a team member."""

    assignee_id: str = Field(min_length=1)
    reason: Optional[str] = Field(default=None, max_length=500)


class ReassignRequest(BaseModel):
    """Request body for admin reassignment of an opportunity."""

    new_assignee_id: str = Field(min_length=1)
    reason: Optional[str] = Field(default=None, max_length=500)


class CollaboratorAddRequest(BaseModel):
    """Request body for adding a collaborator to an opportunity."""

    user_id: str = Field(min_length=1)


class AssignmentListResponse(BaseModel):
    """Paginated list of assignments and queue counts."""

    assignments: List[AssignmentRecord]
    total: int
    active_count: int
    queued_count: int


class AssignmentHistoryResponse(BaseModel):
    """Current assignment and complete history for a single opportunity."""

    project_id: str
    current_assignment: Optional[AssignmentRecord] = None
    assignments: List[AssignmentRecord]
    history: List[AssignmentHistoryEntry]


class CollaboratorMutationResponse(BaseModel):
    """Response after adding or removing an opportunity collaborator."""

    project_id: str
    assignment_id: str
    collaborator_ids: List[str]
    message: str


# ============================================================
# OUTREACH & COMMUNICATION MODELS (PROMPT 3)
# ============================================================

_EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

ALLOWED_TEMPLATE_PLACEHOLDERS = frozenset(
    {
        "client_name",
        "project_title",
        "company_name",
        "service_description",
        "budget",
        "platform_name",
        "owner_name",
    }
)


class CommunicationChannel(str, Enum):
    """Supported outbound/inbound communication channels."""

    PLATFORM = "platform"
    EMAIL = "email"
    MANUAL = "manual"


class CommunicationMode(str, Enum):
    """Execution mode for outreach & messaging."""

    AUTOMATIC = "automatic"
    MANUAL = "manual"


class ConversationStatus(str, Enum):
    """Lifecycle status of a client conversation thread."""

    OPEN = "open"
    AWAITING_REPLY = "awaiting_reply"
    REPLIED = "replied"
    DECLINED = "declined"
    OPTED_OUT = "opted_out"
    CLOSED = "closed"


class MessageDirection(str, Enum):
    """Direction of an external client communication."""

    OUTBOUND = "outbound"
    INBOUND = "inbound"


class MessageKind(str, Enum):
    """Classification of messages within a client conversation."""

    INTRODUCTION = "introduction"
    PROPOSAL_COVER = "proposal_cover"
    FOLLOW_UP = "follow_up"
    INTERESTED_RESPONSE = "interested_response"
    MANUAL_LOG = "manual_log"
    CLIENT_REPLY = "client_reply"


class DeliveryStatus(str, Enum):
    """Delivery and manual-fallback status of a message."""

    DRAFT = "draft"
    DRY_RUN_SENT = "dry_run_sent"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"
    MANUAL_PENDING = "manual_pending"
    MANUAL_SENT = "manual_sent"
    RECEIVED = "received"


class TemplateType(str, Enum):
    """Supported configurable message template categories."""

    INTRODUCTION = "introduction"
    PROPOSAL_COVER = "proposal_cover"
    FOLLOW_UP = "follow_up"
    INTERESTED_RESPONSE = "interested_response"


class ApprovedKnowledgeEntry(BaseModel):
    """
    Approved and active company knowledge entry supplied by Member 3's
    KnowledgeService (or MockKnowledgeProvider until merged).
    """

    id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    version_number: int = Field(default=1, ge=1)
    title: str = Field(min_length=1)
    category: str = Field(default="service", min_length=1)
    content: str = Field(min_length=1)
    metadata: Dict[str, str] = Field(default_factory=dict)
    is_approved: bool = True
    is_active: bool = True

    model_config = ConfigDict(from_attributes=True)


class PlatformCapabilityDecision(BaseModel):
    """Result of evaluating whether a platform supports a communication capability."""

    platform_key: str
    capability_name: str
    support_level: Literal[
        "official_api", "authorized_provider", "manual_only", "unsupported"
    ]
    is_automated: bool
    reason: str


class DeliveryResult(BaseModel):
    """Dry-run or manual-fallback result returned by outbound adapters."""

    delivered: bool
    delivery_status: DeliveryStatus
    external_message_id: Optional[str] = None
    detail: str
    is_dry_run: bool = True


# ============================================================
# CONTACT SCHEMAS
# ============================================================


class ContactCreate(BaseModel):
    """
    Create a contact associated with an opportunity.

    `is_verified` defaults to False: scraped contact details must never be
    treated as legitimate automatically without verification.
    """

    project_id: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=200)
    email: Optional[str] = Field(default=None, max_length=254)
    platform_handle: Optional[str] = Field(default=None, max_length=200)
    platform_key: Optional[str] = Field(default=None, max_length=100)
    source_name: Optional[str] = Field(default=None, max_length=120)
    is_verified: bool = False
    opted_out: bool = False

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            return None
        if not _EMAIL_REGEX.match(cleaned):
            raise ValueError("Invalid email address format.")
        return cleaned


class ContactUpdate(BaseModel):
    """Partially update a contact's verification, handle, email, or opt-out."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    email: Optional[str] = Field(default=None, max_length=254)
    platform_handle: Optional[str] = Field(default=None, max_length=200)
    platform_key: Optional[str] = Field(default=None, max_length=100)
    source_name: Optional[str] = Field(default=None, max_length=120)
    is_verified: Optional[bool] = None
    opted_out: Optional[bool] = None

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not cleaned:
            return None
        if not _EMAIL_REGEX.match(cleaned):
            raise ValueError("Invalid email address format.")
        return cleaned


class ContactRecord(BaseModel):
    """Persistent contact record linked to a project/opportunity."""

    id: str
    project_id: str
    name: str
    email: Optional[str] = None
    platform_handle: Optional[str] = None
    platform_key: Optional[str] = None
    source_name: Optional[str] = None
    is_verified: bool = False
    opted_out: bool = False
    opted_out_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ContactListResponse(BaseModel):
    """List of contacts."""

    contacts: List[ContactRecord]
    total: int


# ============================================================
# AUTOMATION SETTINGS & PER-OPPORTUNITY OVERRIDES
# ============================================================


class AutomationSettings(BaseModel):
    """
    Global communication automation configuration.

    Safe defaults: `communication_mode="manual"` and
    `automatic_sending_enabled=False` until explicitly enabled.
    """

    communication_mode: CommunicationMode = CommunicationMode.MANUAL
    automatic_sending_enabled: bool = False
    global_paused: bool = False
    permitted_channels: List[CommunicationChannel] = Field(
        default_factory=lambda: [
            CommunicationChannel.MANUAL,
            CommunicationChannel.EMAIL,
            CommunicationChannel.PLATFORM,
        ]
    )
    daily_sending_limit: int = Field(default=20, ge=0, le=5000)
    updated_by: Optional[str] = None
    updated_at: datetime


class AutomationSettingsUpdate(BaseModel):
    """Update global communication automation controls."""

    communication_mode: Optional[CommunicationMode] = None
    automatic_sending_enabled: Optional[bool] = None
    global_paused: Optional[bool] = None
    permitted_channels: Optional[List[CommunicationChannel]] = None
    daily_sending_limit: Optional[int] = Field(default=None, ge=0, le=5000)


class OpportunityAutomationOverride(BaseModel):
    """Per-opportunity automation pause and mode/channel overrides."""

    project_id: str
    is_paused: bool = False
    mode_override: Optional[CommunicationMode] = None
    permitted_channels_override: Optional[List[CommunicationChannel]] = None
    reason: Optional[str] = None
    updated_by: Optional[str] = None
    updated_at: datetime


class OpportunityAutomationOverrideUpdate(BaseModel):
    """Request body for per-opportunity pause or mode override."""

    is_paused: Optional[bool] = None
    mode_override: Optional[CommunicationMode] = None
    permitted_channels_override: Optional[List[CommunicationChannel]] = None
    reason: Optional[str] = Field(default=None, max_length=500)


# ============================================================
# MESSAGE TEMPLATE SCHEMAS
# ============================================================


class TemplateVersionRecord(BaseModel):
    """Historical snapshot of a template version."""

    version_number: int = Field(ge=1)
    subject_template: Optional[str] = None
    body_template: str
    placeholders: List[str] = Field(default_factory=list)
    knowledge_version_ids: List[str] = Field(default_factory=list)
    updated_by: Optional[str] = None
    updated_at: datetime
    change_note: Optional[str] = None


class MessageTemplateCreate(BaseModel):
    """Create a configurable communication template."""

    name: str = Field(min_length=1, max_length=150)
    template_type: TemplateType
    channel: Optional[CommunicationChannel] = None
    subject_template: Optional[str] = Field(default=None, max_length=300)
    body_template: str = Field(min_length=1)
    requires_approved_knowledge: bool = True
    is_active: bool = True


class MessageTemplateUpdate(BaseModel):
    """Update a template (creates a new version snapshot)."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    template_type: Optional[TemplateType] = None
    channel: Optional[CommunicationChannel] = None
    subject_template: Optional[str] = Field(default=None, max_length=300)
    body_template: Optional[str] = Field(default=None, min_length=1)
    requires_approved_knowledge: Optional[bool] = None
    is_active: Optional[bool] = None
    change_note: Optional[str] = Field(default=None, max_length=300)


class MessageTemplateRecord(BaseModel):
    """Stored message template with version history."""

    id: str
    name: str
    template_type: TemplateType
    channel: Optional[CommunicationChannel] = None
    subject_template: Optional[str] = None
    body_template: str
    placeholders: List[str] = Field(default_factory=list)
    version: int = 1
    version_history: List[TemplateVersionRecord] = Field(default_factory=list)
    knowledge_version_ids: List[str] = Field(default_factory=list)
    requires_approved_knowledge: bool = True
    is_active: bool = True
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class TemplatePreviewRequest(BaseModel):
    """Preview/render request with placeholder context."""

    context: Dict[str, str] = Field(default_factory=dict)
    project_id: Optional[str] = None
    contact_id: Optional[str] = None


class TemplatePreviewResponse(BaseModel):
    """Rendered template preview grounded in approved company knowledge."""

    template_id: str
    version: int
    rendered_subject: Optional[str] = None
    rendered_body: str
    placeholders_used: List[str] = Field(default_factory=list)
    knowledge_entry_ids: List[str] = Field(default_factory=list)


class TemplateListResponse(BaseModel):
    """List of templates."""

    templates: List[MessageTemplateRecord]
    total: int


# ============================================================
# CONVERSATION & MESSAGE SCHEMAS
# ============================================================


class MessageRecord(BaseModel):
    """External client communication record (distinct from internal notifications)."""

    id: str
    conversation_id: str
    project_id: str
    contact_id: str
    direction: MessageDirection
    message_kind: MessageKind
    channel: CommunicationChannel
    audience: Literal["external_client"] = "external_client"
    template_id: Optional[str] = None
    template_version: Optional[int] = None
    subject: Optional[str] = None
    body: str
    context: Dict[str, str] = Field(default_factory=dict)
    sender_user_id: Optional[str] = None
    delivery_status: DeliveryStatus
    idempotency_key: Optional[str] = None
    external_message_id: Optional[str] = None
    knowledge_entry_ids: List[str] = Field(default_factory=list)
    requires_manual_action: bool = False
    manual_action_reason: Optional[str] = None
    error_detail: Optional[str] = None
    sent_at: Optional[datetime] = None
    created_at: datetime


class ConversationRecord(BaseModel):
    """Opportunity client conversation linked to the assigned owner."""

    id: str
    project_id: str
    contact_id: str
    owner_user_id: Optional[str] = None
    channel: CommunicationChannel
    status: ConversationStatus = ConversationStatus.OPEN
    initial_outreach_sent: bool = False
    last_outbound_at: Optional[datetime] = None
    last_inbound_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(BaseModel):
    """Conversation thread along with ordered message history."""

    conversation: ConversationRecord
    contact: Optional[ContactRecord] = None
    messages: List[MessageRecord] = Field(default_factory=list)


class ConversationListResponse(BaseModel):
    """Paginated list of conversations."""

    conversations: List[ConversationRecord]
    total: int


class OutreachRequest(BaseModel):
    """Trigger initial outreach for an assigned opportunity."""

    contact_id: Optional[str] = None
    channel: CommunicationChannel = CommunicationChannel.EMAIL
    template_id: Optional[str] = None
    subject: Optional[str] = Field(default=None, max_length=300)
    body: Optional[str] = None
    context: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    mark_manual_sent: bool = False
    draft_only: bool = False


class CommunicationDeliveryReadiness(BaseModel):
    """Sanitized delivery capabilities; never includes provider credentials."""

    provider_configured: bool
    external_dispatch_enabled: bool
    email_channel_permitted: bool
    organization_automatic_mode: bool
    global_paused: bool
    reviewed_admin_send_available: bool
    automatic_email_available: bool
    status: Literal["ready", "provider_missing", "dispatch_disabled", "paused", "channel_restricted"]
    message: str


class ApprovedEmailDispatchRequest(BaseModel):
    """Explicitly confirmed dispatch of one saved email draft."""

    confirmed: bool
    idempotency_key: str = Field(min_length=16, max_length=200)
    model_config = ConfigDict(extra="forbid")


class SendMessageRequest(BaseModel):
    """Send an outbound follow-on message or log a manual message."""

    channel: Optional[CommunicationChannel] = None
    message_kind: MessageKind = MessageKind.MANUAL_LOG
    template_id: Optional[str] = None
    subject: Optional[str] = Field(default=None, max_length=300)
    body: Optional[str] = None
    context: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    mark_manual_sent: bool = False


class InboundReplyRequest(BaseModel):
    """Record an inbound reply from a client."""

    body: str = Field(min_length=1)
    channel: Optional[CommunicationChannel] = None
    is_opt_out: bool = False
    is_decline: bool = False
    external_message_id: Optional[str] = Field(default=None, max_length=200)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class OutreachResponse(BaseModel):
    """Combined conversation and message output after outreach/message dispatch."""

    conversation: ConversationRecord
    message: MessageRecord
    idempotent_replay: bool = False


# ============================================================
# FOLLOW-UP AUTOMATION, REMINDER & ESCALATION MODELS (PROMPT 4)
# ============================================================


class FollowUpStatus(str, Enum):
    PENDING = "pending"
    DUE = "due"
    SENT = "sent"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    FAILED = "failed"


class FollowUpMode(str, Enum):
    AUTOMATIC = "automatic"
    MANUAL = "manual"


class FollowUpAction(str, Enum):
    CREATED = "created"
    APPROVED = "approved"
    SCHEDULED = "scheduled"
    DUE = "due"
    SENT = "sent"
    FAILED = "failed"
    RETRY_SCHEDULED = "retry_scheduled"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    EXECUTION_LOCKED = "execution_locked"
    EXECUTION_UNLOCKED = "execution_unlocked"
    UPDATED = "updated"


class ReminderType(str, Enum):
    DUE_FOLLOW_UP = "due_follow_up"
    OVERDUE_FOLLOW_UP = "overdue_follow_up"
    CLIENT_REPLY = "client_reply"
    FAILED_DELIVERY = "failed_delivery"
    PENDING_APPROVAL = "pending_manual_approval"
    OPPORTUNITY_ATTENTION = "opportunity_attention"


class EscalationReason(str, Enum):
    OVERDUE_FOLLOW_UP = "overdue_follow_up"
    REPEATED_DELIVERY_FAILURE = "repeated_delivery_failure"
    UNASSIGNED_OPPORTUNITY = "unassigned_opportunity"
    CLIENT_RESPONSE_ATTENTION = "client_response_attention"
    LONG_INACTIVE_OPPORTUNITY = "long_inactive_opportunity"


class EscalationSeverity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EscalationStatus(str, Enum):
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class FollowUpCreate(BaseModel):
    project_id: str = Field(min_length=1)
    contact_id: str = Field(min_length=1)
    due_at: Optional[datetime] = None
    interval_hours: Optional[int] = Field(default=None, ge=0, le=8760)
    stage: int = Field(default=1, ge=1, le=100)
    mode: FollowUpMode = FollowUpMode.MANUAL
    channel: CommunicationChannel = CommunicationChannel.EMAIL
    template_id: Optional[str] = None
    subject: Optional[str] = Field(default=None, max_length=300)
    body: Optional[str] = None
    context: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    max_retries: int = Field(default=3, ge=0, le=20)


class FollowUpScheduleRequest(BaseModel):
    project_id: str = Field(min_length=1)
    contact_id: str = Field(min_length=1)
    due_at: datetime
    stage: int = Field(default=1, ge=1, le=100)
    mode: FollowUpMode = FollowUpMode.AUTOMATIC
    channel: CommunicationChannel = CommunicationChannel.EMAIL
    template_id: Optional[str] = None
    subject: Optional[str] = Field(default=None, max_length=300)
    body: Optional[str] = None
    context: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    max_retries: int = Field(default=3, ge=0, le=20)


class FollowUpApproveRequest(BaseModel):
    execute: bool = False
    model_config = ConfigDict(extra="forbid")


class FollowUpCancelRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    model_config = ConfigDict(extra="forbid")


class FollowUpHistoryEntry(BaseModel):
    id: str
    follow_up_id: str
    action: FollowUpAction
    actor_user_id: Optional[str] = None
    details: Optional[str] = None
    created_at: datetime


class FollowUpRecord(BaseModel):
    id: str
    project_id: str
    contact_id: str
    conversation_id: Optional[str] = None
    stage: int = 1
    mode: FollowUpMode = FollowUpMode.MANUAL
    status: FollowUpStatus = FollowUpStatus.PENDING
    due_at: datetime
    channel: CommunicationChannel = CommunicationChannel.EMAIL
    template_id: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None
    context: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    execution_started_at: Optional[datetime] = None
    sent_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    retry_count: int = 0
    max_retries: int = 3
    last_error: Optional[str] = None
    external_message_id: Optional[str] = None
    history: List[FollowUpHistoryEntry] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FollowUpListResponse(BaseModel):
    follow_ups: List[FollowUpRecord]
    total: int


class FollowUpConfig(BaseModel):
    project_id: str
    enabled: bool = True
    mode: FollowUpMode = FollowUpMode.MANUAL
    interval_hours: List[int] = Field(default_factory=lambda: [72, 120, 168])
    max_retries: int = Field(default=3, ge=0, le=20)
    updated_by: Optional[str] = None
    updated_at: datetime


class FollowUpConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    mode: Optional[FollowUpMode] = None
    interval_hours: Optional[List[int]] = None
    max_retries: Optional[int] = Field(default=None, ge=0, le=20)


class InternalReminderRecord(BaseModel):
    id: str
    reminder_type: ReminderType
    title: str
    message: str
    project_id: Optional[str] = None
    contact_id: Optional[str] = None
    follow_up_id: Optional[str] = None
    escalation_id: Optional[str] = None
    responsible_user_id: Optional[str] = None
    is_read: bool = False
    is_resolved: bool = False
    resolved_at: Optional[datetime] = None
    resolution: Optional[str] = None
    due_at: Optional[datetime] = None
    created_at: datetime


class InternalReminderListResponse(BaseModel):
    reminders: List[InternalReminderRecord]
    total: int


class EscalationCreate(BaseModel):
    reason: EscalationReason
    severity: EscalationSeverity = EscalationSeverity.MEDIUM
    recipient_role: Optional[str] = Field(default=None, pattern="^(admin|team_manager|employee)$")
    responsible_user_id: Optional[str] = None
    project_id: Optional[str] = None
    contact_id: Optional[str] = None
    follow_up_id: Optional[str] = None
    details: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class EscalationRecord(BaseModel):
    id: str
    reason: EscalationReason
    severity: EscalationSeverity
    responsible_user_id: Optional[str] = None
    project_id: Optional[str] = None
    contact_id: Optional[str] = None
    follow_up_id: Optional[str] = None
    status: EscalationStatus = EscalationStatus.ACTIVE
    details: Optional[str] = None
    acknowledged_by: Optional[str] = None
    acknowledged_at: Optional[datetime] = None
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None
    resolution: Optional[str] = None
    history: List[Dict[str, str]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class EscalationActionRequest(BaseModel):
    resolution: Optional[str] = Field(default=None, max_length=1000)
    model_config = ConfigDict(extra="forbid")


class EscalationListResponse(BaseModel):
    escalations: List[EscalationRecord]
    total: int


# ============================================================
# DEAL PIPELINE MODELS (PROMPT 5)
# ============================================================


class DealStage(str, Enum):
    NEW = "NEW"
    CONTACTED = "CONTACTED"
    INTERESTED = "INTERESTED"
    QUALIFIED = "QUALIFIED"
    DISCOVERY = "DISCOVERY"
    PROPOSAL_IN_PROGRESS = "PROPOSAL_IN_PROGRESS"
    NEGOTIATION = "NEGOTIATION"
    WON = "WON"
    LOST = "LOST"
    ON_HOLD = "ON_HOLD"


class DealStatus(str, Enum):
    OPEN = "open"
    ON_HOLD = "on_hold"
    WON = "won"
    LOST = "lost"


class DealActivityType(str, Enum):
    CREATED = "deal_created"
    UPDATED = "deal_updated"
    STAGE_CHANGED = "stage_changed"
    OWNER_ASSIGNED = "owner_assigned"
    OWNER_REASSIGNED = "owner_reassigned"
    NOTE_ADDED = "internal_note_added"
    NEXT_ACTION_UPDATED = "next_action_updated"
    ON_HOLD = "deal_put_on_hold"
    RESUMED = "deal_resumed"
    WON = "deal_won"
    LOST = "deal_lost"
    REOPENED = "deal_reopened"


class DealCreate(BaseModel):
    project_id: str = Field(min_length=1)
    contact_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    owner_user_id: Optional[str] = None
    expected_close_at: Optional[datetime] = None
    internal_notes: Optional[str] = Field(default=None, max_length=4000)
    next_action: Optional[str] = Field(default=None, max_length=500)
    next_action_due_at: Optional[datetime] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class DealUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    expected_close_at: Optional[datetime] = None
    next_action: Optional[str] = Field(default=None, max_length=500)
    next_action_due_at: Optional[datetime] = None


class DealStageUpdate(BaseModel):
    stage: DealStage
    reason: Optional[str] = Field(default=None, max_length=500)


class DealCloseRequest(BaseModel):
    stage: Literal["WON", "LOST"]
    reason: Optional[str] = Field(default=None, max_length=500)
    model_config = ConfigDict(extra="forbid")


class DealReopenRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    stage: DealStage = DealStage.NEW


class DealAssignRequest(BaseModel):
    owner_user_id: str = Field(min_length=1)
    reason: Optional[str] = Field(default=None, max_length=500)


class DealHoldRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class DealResumeRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class DealStageHistoryEntry(BaseModel):
    id: str
    deal_id: str
    from_stage: Optional[DealStage]
    to_stage: DealStage
    changed_by: Optional[str] = None
    reason: Optional[str] = None
    changed_at: datetime


class DealOwnershipHistoryEntry(BaseModel):
    id: str
    deal_id: str
    from_owner_user_id: Optional[str] = None
    to_owner_user_id: str
    changed_by: Optional[str] = None
    reason: Optional[str] = None
    changed_at: datetime


class DealActivity(BaseModel):
    id: str
    deal_id: str
    activity_type: DealActivityType
    description: str
    actor_user_id: Optional[str] = None
    metadata: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = None
    created_at: datetime


class DealNote(BaseModel):
    id: str
    deal_id: str
    author_user_id: str
    note: str
    created_at: datetime


class DealRecord(BaseModel):
    id: str
    project_id: str
    contact_id: str
    conversation_id: Optional[str] = None
    title: str
    description: Optional[str] = None
    owner_user_id: Optional[str] = None
    status: DealStatus = DealStatus.OPEN
    stage: DealStage = DealStage.NEW
    previous_stage: Optional[DealStage] = None
    expected_close_at: Optional[datetime] = None
    next_action: Optional[str] = None
    next_action_due_at: Optional[datetime] = None
    internal_notes: Optional[str] = None
    idempotency_key: Optional[str] = None
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    closed_at: Optional[datetime] = None


class DealListResponse(BaseModel):
    deals: List[DealRecord]
    total: int


class DealHistoryResponse(BaseModel):
    stages: List[DealStageHistoryEntry] = Field(default_factory=list)
    ownership: List[DealOwnershipHistoryEntry] = Field(default_factory=list)
    activities: List[DealActivity] = Field(default_factory=list)
    notes: List[DealNote] = Field(default_factory=list)


class DealActivityCreate(BaseModel):
    description: str = Field(min_length=1, max_length=1000)
    metadata: Dict[str, str] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class DealNoteCreate(BaseModel):
    note: str = Field(min_length=1, max_length=4000)


# ============================================================
# PROPOSAL, PRICING & NEGOTIATION MODELS (PROMPT 6)
# ============================================================


class ProposalStatus(str, Enum):
    DRAFT = "DRAFT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    READY_FOR_CLIENT = "READY_FOR_CLIENT"
    SHARED = "SHARED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    EXPIRED = "EXPIRED"


class PricingType(str, Enum):
    FIXED = "fixed"
    HOURLY = "hourly"
    MILESTONE = "milestone"
    CUSTOM = "custom"


class PricingApprovalStatus(str, Enum):
    NOT_SUBMITTED = "NOT_SUBMITTED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"


class NegotiationStatus(str, Enum):
    OPEN = "OPEN"
    CLIENT_FEEDBACK_RECEIVED = "CLIENT_FEEDBACK_RECEIVED"
    COUNTEROFFER_SUBMITTED = "COUNTEROFFER_SUBMITTED"
    UNDER_INTERNAL_REVIEW = "UNDER_INTERNAL_REVIEW"
    AGREED = "AGREED"
    REJECTED = "REJECTED"
    CLOSED = "CLOSED"


class CounterofferStatus(str, Enum):
    PENDING_REVIEW = "PENDING_REVIEW"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    REVISED = "REVISED"
    WITHDRAWN = "WITHDRAWN"


class ProposalMilestone(BaseModel):
    """A proposal checkpoint supplied by an authorized human, never inferred."""

    title: str = Field(min_length=1, max_length=200)
    deliverable: Optional[str] = Field(default=None, max_length=1000)
    target_date: Optional[date] = None
    model_config = ConfigDict(extra="forbid")


class ProposalCreate(BaseModel):
    deal_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    scope_of_work: Optional[str] = Field(default=None, max_length=4000)
    objectives: Optional[str] = Field(default=None, max_length=4000)
    deliverables: Optional[str] = Field(default=None, max_length=4000)
    milestones: List[ProposalMilestone] = Field(default_factory=list, max_length=30)
    assumptions: Optional[str] = Field(default=None, max_length=4000)
    exclusions: Optional[str] = Field(default=None, max_length=4000)
    estimated_timeline: Optional[str] = Field(default=None, max_length=500)
    payment_terms: Optional[str] = Field(default=None, max_length=1000)
    valid_until: Optional[datetime] = None
    currency: str = Field(default="USD", min_length=3, max_length=3)
    pricing_type: PricingType = PricingType.FIXED
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class ProposalCreateRequest(ProposalCreate):
    """HTTP body for a proposal nested under a deal resource.

    The deal ID is supplied by the trusted route path. A body may omit it;
    if supplied by an older client, the router overwrites it with the path ID.
    Service callers continue to use the stricter ``ProposalCreate`` contract.
    """

    deal_id: Optional[str] = None


class ProposalUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    scope_of_work: Optional[str] = Field(default=None, max_length=4000)
    objectives: Optional[str] = Field(default=None, max_length=4000)
    deliverables: Optional[str] = Field(default=None, max_length=4000)
    milestones: Optional[List[ProposalMilestone]] = Field(default=None, max_length=30)
    assumptions: Optional[str] = Field(default=None, max_length=4000)
    exclusions: Optional[str] = Field(default=None, max_length=4000)
    estimated_timeline: Optional[str] = Field(default=None, max_length=500)
    payment_terms: Optional[str] = Field(default=None, max_length=1000)
    valid_until: Optional[datetime] = None
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    pricing_type: Optional[PricingType] = None
    revision_reason: Optional[str] = Field(default=None, max_length=500)


class ProposalRecord(BaseModel):
    id: str
    deal_id: str
    contact_id: str
    project_id: str
    title: str
    description: Optional[str] = None
    scope_of_work: Optional[str] = None
    objectives: Optional[str] = None
    deliverables: Optional[str] = None
    milestones: List[ProposalMilestone] = Field(default_factory=list, max_length=30)
    assumptions: Optional[str] = None
    exclusions: Optional[str] = None
    estimated_timeline: Optional[str] = None
    payment_terms: Optional[str] = None
    valid_until: Optional[datetime] = None
    currency: str = "USD"
    pricing_type: PricingType = PricingType.FIXED
    current_version: int = 1
    status: ProposalStatus = ProposalStatus.DRAFT
    pricing_status: PricingApprovalStatus = PricingApprovalStatus.NOT_SUBMITTED
    created_by: Optional[str] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    shared_at: Optional[datetime] = None
    accepted_at: Optional[datetime] = None
    rejected_at: Optional[datetime] = None
    withdrawn_at: Optional[datetime] = None
    expired_at: Optional[datetime] = None
    idempotency_key: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ProposalVersionRecord(BaseModel):
    id: str
    proposal_id: str
    version: int = Field(ge=1)
    snapshot: Dict[str, str] = Field(default_factory=dict)
    revision_reason: Optional[str] = None
    created_by: Optional[str] = None
    created_at: datetime
    previous_version: Optional[int] = None


class ProposalVersionCreate(BaseModel):
    revision_reason: str = Field(min_length=1, max_length=500)
    snapshot: Optional[Dict[str, str]] = None


class ProposalActionRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)
    comments: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)
    model_config = ConfigDict(extra="forbid")


class ProposalRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class ProposalListResponse(BaseModel):
    proposals: List[ProposalRecord]
    total: int


class ProposalVersionListResponse(BaseModel):
    versions: List[ProposalVersionRecord]
    total: int


class PricingLineItemCreate(BaseModel):
    item_name: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)
    quantity: Decimal = Field(default=Decimal("1"), gt=0)
    unit: str = Field(default="unit", min_length=1, max_length=50)
    unit_price: Decimal = Field(default=Decimal("0"), ge=0)
    discount_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    tax_rate: Decimal = Field(default=Decimal("0"), ge=0, le=100)


class PricingLineItemUpdate(BaseModel):
    item_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)
    quantity: Optional[Decimal] = Field(default=None, gt=0)
    unit: Optional[str] = Field(default=None, min_length=1, max_length=50)
    unit_price: Optional[Decimal] = Field(default=None, ge=0)
    discount_percent: Optional[Decimal] = Field(default=None, ge=0, le=100)
    tax_rate: Optional[Decimal] = Field(default=None, ge=0, le=100)


class PricingLineItemRecord(BaseModel):
    id: str
    proposal_id: str
    version: int = 1
    item_name: str
    description: Optional[str] = None
    quantity: Decimal
    unit: str
    unit_price: Decimal
    discount_percent: Decimal
    tax_rate: Decimal
    subtotal: Decimal
    discount_amount: Decimal
    taxable_amount: Decimal
    tax_amount: Decimal
    final_line_total: Decimal


class PricingRequest(BaseModel):
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    pricing_type: Optional[PricingType] = None
    line_items: List[PricingLineItemCreate] = Field(default_factory=list)


class PricingSummary(BaseModel):
    proposal_id: str
    version: int
    currency: str
    pricing_type: PricingType
    line_items: List[PricingLineItemRecord] = Field(default_factory=list)
    subtotal: Decimal = Decimal("0")
    total_discounts: Decimal = Decimal("0")
    taxable_amount: Decimal = Decimal("0")
    tax_amount: Decimal = Decimal("0")
    final_total: Decimal = Decimal("0")


class PricingApprovalRecord(BaseModel):
    id: str
    proposal_id: str
    version: int
    status: PricingApprovalStatus
    approver_id: Optional[str] = None
    requested_by: Optional[str] = None
    comments: Optional[str] = None
    created_at: datetime
    decided_at: Optional[datetime] = None


class PricingApprovalRequest(BaseModel):
    comments: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class PricingApprovalDecision(BaseModel):
    comments: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class NegotiationCreate(BaseModel):
    proposal_version: Optional[int] = None
    feedback: Optional[str] = Field(default=None, max_length=4000)
    requested_scope_changes: Optional[str] = Field(default=None, max_length=4000)
    requested_price_change: Optional[Decimal] = Field(default=None, ge=0)
    requested_timeline_change: Optional[str] = Field(default=None, max_length=1000)
    payment_term_requests: Optional[str] = Field(default=None, max_length=1000)
    internal_notes: Optional[str] = Field(default=None, max_length=4000)
    counteroffer_details: Optional[str] = Field(default=None, max_length=4000)
    status: NegotiationStatus = NegotiationStatus.OPEN
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class NegotiationUpdate(BaseModel):
    feedback: Optional[str] = Field(default=None, max_length=4000)
    requested_scope_changes: Optional[str] = Field(default=None, max_length=4000)
    requested_price_change: Optional[Decimal] = Field(default=None, ge=0)
    requested_timeline_change: Optional[str] = Field(default=None, max_length=1000)
    payment_term_requests: Optional[str] = Field(default=None, max_length=1000)
    internal_notes: Optional[str] = Field(default=None, max_length=4000)
    counteroffer_details: Optional[str] = Field(default=None, max_length=4000)
    status: Optional[NegotiationStatus] = None


class NegotiationRecord(BaseModel):
    id: str
    proposal_id: str
    proposal_version: int
    round_number: int
    feedback: Optional[str] = None
    requested_scope_changes: Optional[str] = None
    requested_price_change: Optional[Decimal] = None
    requested_timeline_change: Optional[str] = None
    payment_term_requests: Optional[str] = None
    internal_notes: Optional[str] = None
    counteroffer_details: Optional[str] = None
    status: NegotiationStatus = NegotiationStatus.OPEN
    created_by: Optional[str] = None
    idempotency_key: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class NegotiationListResponse(BaseModel):
    negotiations: List[NegotiationRecord]
    total: int


class CounterofferCreate(BaseModel):
    original_amount: Decimal = Field(ge=0)
    counteroffer_amount: Optional[Decimal] = Field(default=None, ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    requested_scope_changes: Optional[str] = Field(default=None, max_length=4000)
    requested_timeline_changes: Optional[str] = Field(default=None, max_length=1000)
    payment_term_changes: Optional[str] = Field(default=None, max_length=1000)
    reason: Optional[str] = Field(default=None, max_length=1000)
    submitted_by_party: str = Field(default="client", min_length=1, max_length=50)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class CounterofferRecord(BaseModel):
    id: str
    negotiation_id: str
    proposal_id: str
    proposal_version: int
    original_amount: Decimal
    counteroffer_amount: Optional[Decimal] = None
    currency: str
    requested_scope_changes: Optional[str] = None
    requested_timeline_changes: Optional[str] = None
    payment_term_changes: Optional[str] = None
    reason: Optional[str] = None
    submitted_by_party: str
    status: CounterofferStatus = CounterofferStatus.PENDING_REVIEW
    review_comments: Optional[str] = None
    decision_maker: Optional[str] = None
    decision_at: Optional[datetime] = None
    predecessor_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    # Trusted actor who submitted the counteroffer, used to prevent self-review.
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class CounterofferActionRequest(BaseModel):
    comments: Optional[str] = Field(default=None, max_length=1000)
    idempotency_key: Optional[str] = Field(default=None, max_length=200)


class CounterofferReviseRequest(BaseModel):
    counteroffer_amount: Optional[Decimal] = Field(default=None, ge=0)
    requested_scope_changes: Optional[str] = Field(default=None, max_length=4000)
    requested_timeline_changes: Optional[str] = Field(default=None, max_length=1000)
    payment_term_changes: Optional[str] = Field(default=None, max_length=1000)
    reason: Optional[str] = Field(default=None, max_length=1000)


class ProposalAuditRecord(BaseModel):
    id: str
    entity_type: str
    entity_id: str
    proposal_id: Optional[str] = None
    event_type: str
    actor_user_id: Optional[str] = None
    description: str
    metadata: Dict[str, str] = Field(default_factory=dict)
    created_at: datetime
