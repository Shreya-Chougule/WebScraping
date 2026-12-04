"""
Self-contained FastAPI router for Opportunity Assignment Management (Member 4).

Note for Member 1 (Integration Coordinator):
This router is intentionally isolated from `backend/main.py`. To mount it
during integration, register:
    from src.business_ops.router import router as assignments_router
    app.include_router(assignments_router)
"""

import sys
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status

if "auth" in sys.modules:
    from auth import CurrentUser, require_admin, require_authenticated
else:
    try:
        from backend.auth import CurrentUser, require_admin, require_authenticated
    except ImportError:
        from auth import CurrentUser, require_admin, require_authenticated

from .assignment_service import (
    AssigneeIneligibleError,
    AssigneeUnavailableError,
    AssignmentError,
    AssignmentNotFoundError,
    AssignmentService,
    CollaboratorNotFoundError,
    DuplicateAssignmentError,
    EmployeeNotFoundError,
    InvalidAssignmentActionError,
    OpportunityNotFoundError,
    OpportunityNotQualifiedError,
    WorkloadLimitExceededError,
)
from .communication_service import (
    AutomationPausedError,
    ChannelNotPermittedError,
    CommunicationError,
    CommunicationOpportunityNotFoundError,
    CommunicationService,
    ContactNotFoundError,
    ContactOptedOutError,
    ConversationNotFoundError,
    DailyLimitExceededError,
    DuplicateContactError,
    DuplicateOutreachError,
    InvalidCommunicationRequestError,
    MissingAssignedOwnerError,
)
from .contracts import (
    KnowledgeProvider,
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
    PlatformCapabilityProvider,
    QualifiedOpportunityProvider,
    TeamProvider,
)
from .models import (
    AssignmentHistoryResponse,
    AssignmentListResponse,
    AssignmentRecord,
    AssignmentStatus,
    AutoAssignRequest,
    AutomationSettings,
    AutomationSettingsUpdate,
    CollaboratorAddRequest,
    CollaboratorMutationResponse,
    ContactCreate,
    ContactListResponse,
    ContactRecord,
    ContactUpdate,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationStatus,
    InboundReplyRequest,
    ManualAssignRequest,
    MessageTemplateCreate,
    MessageTemplateRecord,
    MessageTemplateUpdate,
    OpportunityAutomationOverride,
    OpportunityAutomationOverrideUpdate,
    OutreachRequest,
    OutreachResponse,
    ReassignRequest,
    SendMessageRequest,
    TemplateListResponse,
    TemplatePreviewRequest,
    TemplatePreviewResponse,
    TemplateType,
    FollowUpCreate,
    FollowUpScheduleRequest,
    FollowUpApproveRequest,
    FollowUpCancelRequest,
    FollowUpRecord,
    FollowUpListResponse,
    FollowUpStatus,
    FollowUpConfig,
    FollowUpConfigUpdate,
    InternalReminderListResponse,
    EscalationCreate,
    EscalationRecord,
    EscalationListResponse,
    EscalationActionRequest,
    DealCreate,
    DealUpdate,
    DealRecord,
    DealListResponse,
    DealHistoryResponse,
    DealStageUpdate,
    DealCloseRequest,
    DealReopenRequest,
    DealHoldRequest,
    DealResumeRequest,
    DealAssignRequest,
    DealActivity,
    DealActivityCreate,
    DealNote,
    DealNoteCreate,
    DealStage,
    DealStatus,
    DealOwnershipHistoryEntry,
    ProposalCreate,
    ProposalUpdate,
    ProposalRecord,
    ProposalListResponse,
    ProposalVersionCreate,
    ProposalVersionListResponse,
    ProposalActionRequest,
    ProposalRejectRequest,
    PricingRequest,
    PricingSummary,
    PricingApprovalRecord,
    PricingApprovalRequest,
    PricingApprovalDecision,
    NegotiationCreate,
    NegotiationUpdate,
    NegotiationRecord,
    NegotiationListResponse,
    CounterofferCreate,
    CounterofferRecord,
    CounterofferActionRequest,
    CounterofferReviseRequest,
    ProposalAuditRecord,
)
from .repository import (
    InMemoryAssignmentRepository,
    InMemoryCommunicationRepository,
)
from .template_service import (
    DuplicateTemplateError,
    InvalidTemplatePlaceholderError,
    MissingApprovedKnowledgeError,
    MissingTemplatePlaceholderError,
    TemplateError,
    TemplateNotFoundError,
    TemplateService,
)
from .follow_up_service import (
    FollowUpError,
    FollowUpService,
)
from .deal_service import DealError, DealService
from .proposal_service import (
    ProposalError,
    ProposalService,
)

HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)

_default_repository = InMemoryAssignmentRepository()
_default_comm_repository = InMemoryCommunicationRepository()
_default_team_provider: TeamProvider = MockTeamProvider()
_default_opportunity_provider: QualifiedOpportunityProvider = (
    MockQualifiedOpportunityProvider()
)
_default_knowledge_provider: KnowledgeProvider = MockKnowledgeProvider()
_default_platform_capability_provider: PlatformCapabilityProvider = (
    MockPlatformCapabilityProvider()
)

_default_service = AssignmentService(
    repository=_default_repository,
    team_provider=_default_team_provider,
    opportunity_provider=_default_opportunity_provider,
)
_default_template_service = TemplateService(
    repository=_default_comm_repository,
    knowledge_provider=_default_knowledge_provider,
    opportunity_provider=_default_opportunity_provider,
    team_provider=_default_team_provider,
)
_default_communication_service = CommunicationService(
    repository=_default_comm_repository,
    assignment_repository=_default_repository,
    opportunity_provider=_default_opportunity_provider,
    platform_capability_provider=_default_platform_capability_provider,
    template_service=_default_template_service,
    team_provider=_default_team_provider,
)
_default_follow_up_service = FollowUpService(
    repository=_default_comm_repository,
    communication_service=_default_communication_service,
    opportunity_provider=_default_opportunity_provider,
)
_default_communication_service.follow_up_service = _default_follow_up_service
_default_deal_service = DealService(
    repository=_default_comm_repository,
    opportunity_provider=_default_opportunity_provider,
    team_provider=_default_team_provider,
)
_default_proposal_service = ProposalService(
    repository=_default_comm_repository,
    deal_service=_default_deal_service,
    deal_repository=_default_comm_repository,
)


def get_assignment_service() -> AssignmentService:
    """FastAPI dependency provider for AssignmentService (overridable in tests)."""
    return _default_service


def get_template_service() -> TemplateService:
    """FastAPI dependency provider for TemplateService (overridable in tests)."""
    return _default_template_service


def get_communication_service() -> CommunicationService:
    """FastAPI dependency provider for CommunicationService (overridable in tests)."""
    return _default_communication_service


def get_follow_up_service() -> FollowUpService:
    """FastAPI dependency provider for follow-up automation (overridable in tests)."""
    return _default_follow_up_service


def get_deal_service() -> DealService:
    """FastAPI dependency provider for deal pipeline management."""
    return _default_deal_service


def get_proposal_service() -> ProposalService:
    """FastAPI dependency provider for proposal and negotiation management."""
    return _default_proposal_service


def _translate_service_error(exc: AssignmentError) -> HTTPException:
    if isinstance(
        exc,
        (
            OpportunityNotFoundError,
            EmployeeNotFoundError,
            AssignmentNotFoundError,
            CollaboratorNotFoundError,
        ),
    ):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    if isinstance(
        exc,
        (
            DuplicateAssignmentError,
            AssigneeUnavailableError,
            WorkloadLimitExceededError,
        ),
    ):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    if isinstance(exc, OpportunityNotQualifiedError):
        return HTTPException(
            status_code=HTTP_422_STATUS,
            detail=str(exc),
        )
    if isinstance(exc, (AssigneeIneligibleError, InvalidAssignmentActionError)):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=str(exc),
    )


router = APIRouter(prefix="/assignments", tags=["assignments"])


@router.post(
    "/auto-assign/{project_id}",
    response_model=AssignmentRecord,
    status_code=status.HTTP_201_CREATED,
)
def auto_assign_opportunity(
    project_id: str,
    payload: Optional[AutoAssignRequest] = Body(default=None),
    current_user: CurrentUser = Depends(require_authenticated),
    service: AssignmentService = Depends(get_assignment_service),
):
    """
    Automatically assign a qualified opportunity via round-robin, or place it
    into the shared queue when no eligible employee is available.
    """
    try:
        return service.auto_assign(
            project_id=project_id,
            actor_user_id=current_user.id,
            actor_name=current_user.full_name,
            reason=payload.reason if payload else None,
        )
    except AssignmentError as exc:
        raise _translate_service_error(exc) from exc


@router.post(
    "/{project_id}/assign",
    response_model=AssignmentRecord,
    status_code=status.HTTP_201_CREATED,
)
def manual_assign_opportunity(
    project_id: str,
    payload: ManualAssignRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: AssignmentService = Depends(get_assignment_service),
):
    """Manually assign an unassigned or queued opportunity to a team member."""
    try:
        return service.manual_assign(
            project_id=project_id,
            assignee_id=payload.assignee_id,
            actor_user_id=current_user.id,
            actor_name=current_user.full_name,
            reason=payload.reason,
        )
    except AssignmentError as exc:
        raise _translate_service_error(exc) from exc


@router.post(
    "/{project_id}/reassign",
    response_model=AssignmentRecord,
)
def reassign_opportunity(
    project_id: str,
    payload: ReassignRequest,
    current_user: CurrentUser = Depends(require_admin),
    service: AssignmentService = Depends(get_assignment_service),
):
    """Admin-only reassignment preserving previous ownership and history."""
    try:
        return service.reassign(
            project_id=project_id,
            new_assignee_id=payload.new_assignee_id,
            actor_user_id=current_user.id,
            actor_name=current_user.full_name,
            reason=payload.reason,
        )
    except AssignmentError as exc:
        raise _translate_service_error(exc) from exc


@router.post(
    "/{project_id}/collaborators",
    response_model=CollaboratorMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_opportunity_collaborator(
    project_id: str,
    payload: CollaboratorAddRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: AssignmentService = Depends(get_assignment_service),
):
    """Add an assisting collaborator to an assigned opportunity."""
    try:
        updated = service.add_collaborator(
            project_id=project_id,
            user_id=payload.user_id,
            actor_user_id=current_user.id,
        )
        return CollaboratorMutationResponse(
            project_id=project_id,
            assignment_id=updated.id,
            collaborator_ids=updated.collaborator_ids,
            message=f"Collaborator '{payload.user_id}' added.",
        )
    except AssignmentError as exc:
        raise _translate_service_error(exc) from exc


@router.delete(
    "/{project_id}/collaborators/{user_id}",
    response_model=CollaboratorMutationResponse,
)
def remove_opportunity_collaborator(
    project_id: str,
    user_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: AssignmentService = Depends(get_assignment_service),
):
    """Remove a collaborator from an opportunity while preserving history."""
    try:
        updated = service.remove_collaborator(
            project_id=project_id,
            user_id=user_id,
            actor_user_id=current_user.id,
        )
        return CollaboratorMutationResponse(
            project_id=project_id,
            assignment_id=updated.id,
            collaborator_ids=updated.collaborator_ids,
            message=f"Collaborator '{user_id}' removed.",
        )
    except AssignmentError as exc:
        raise _translate_service_error(exc) from exc


@router.get(
    "",
    response_model=AssignmentListResponse,
)
def list_assignments(
    project_id: Optional[str] = None,
    assigned_to: Optional[str] = None,
    assignment_status: Optional[AssignmentStatus] = Query(
        default=None, alias="status"
    ),
    queued_only: bool = False,
    current_only: bool = True,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: AssignmentService = Depends(get_assignment_service),
):
    """List current/historical assignments and shared queue items."""
    return service.list_assignments(
        project_id=project_id,
        assigned_to=assigned_to,
        status=assignment_status,
        queued_only=queued_only,
        current_only=current_only,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{project_id}/history",
    response_model=AssignmentHistoryResponse,
)
def get_assignment_history(
    project_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: AssignmentService = Depends(get_assignment_service),
):
    """Retrieve current assignment, past snapshots, and full audit history."""
    try:
        return service.get_history(project_id)
    except AssignmentError as exc:
        raise _translate_service_error(exc) from exc


# ============================================================
# ERROR TRANSLATION FOR TEMPLATES & COMMUNICATIONS (PROMPT 3)
# ============================================================


def _translate_template_error(exc: TemplateError) -> HTTPException:
    if isinstance(exc, TemplateNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    if isinstance(exc, DuplicateTemplateError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    if isinstance(
        exc,
        (
            InvalidTemplatePlaceholderError,
            MissingTemplatePlaceholderError,
            MissingApprovedKnowledgeError,
        ),
    ):
        return HTTPException(
            status_code=HTTP_422_STATUS,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=str(exc),
    )


def _translate_communication_error(exc: CommunicationError) -> HTTPException:
    if isinstance(
        exc,
        (
            CommunicationOpportunityNotFoundError,
            ContactNotFoundError,
            ConversationNotFoundError,
        ),
    ):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    if isinstance(
        exc,
        (
            DuplicateContactError,
            DuplicateOutreachError,
            MissingAssignedOwnerError,
            ContactOptedOutError,
            AutomationPausedError,
        ),
    ):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    if isinstance(exc, DailyLimitExceededError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        )
    if isinstance(exc, ChannelNotPermittedError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=str(exc),
    )


# ============================================================
# CONTACT ROUTER
# ============================================================

contacts_router = APIRouter(prefix="/contacts", tags=["contacts"])


@contacts_router.get(
    "",
    response_model=ContactListResponse,
)
def list_contacts(
    project_id: Optional[str] = None,
    verified_only: bool = False,
    opted_out: Optional[bool] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """List opportunity contacts with optional verification/opt-out filters."""
    return service.list_contacts(
        project_id=project_id,
        verified_only=verified_only,
        opted_out=opted_out,
        limit=limit,
        offset=offset,
    )


@contacts_router.post(
    "",
    response_model=ContactRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_contact(
    payload: ContactCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Create a contact for an opportunity (`is_verified` defaults to False)."""
    try:
        return service.create_contact(payload)
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


@contacts_router.patch(
    "/{contact_id}",
    response_model=ContactRecord,
)
def update_contact(
    contact_id: str,
    payload: ContactUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Update contact details, verification status, or opt-out status."""
    try:
        return service.update_contact(contact_id, payload)
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


# ============================================================
# COMMUNICATIONS & OUTREACH ROUTER
# ============================================================

communications_router = APIRouter(
    prefix="/communications", tags=["communications"]
)


@communications_router.get(
    "/conversations",
    response_model=ConversationListResponse,
)
def list_conversations(
    project_id: Optional[str] = None,
    owner_user_id: Optional[str] = None,
    conv_status: Optional[ConversationStatus] = Query(
        default=None, alias="status"
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """List client conversation threads."""
    return service.list_conversations(
        project_id=project_id,
        owner_user_id=owner_user_id,
        status=conv_status,
        limit=limit,
        offset=offset,
    )


@communications_router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
)
def get_conversation_detail(
    conversation_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Retrieve a conversation thread and its ordered client message history."""
    try:
        return service.get_conversation_detail(conversation_id)
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


@communications_router.post(
    "/outreach/{project_id}",
    response_model=OutreachResponse,
    status_code=status.HTTP_201_CREATED,
)
def trigger_outreach(
    project_id: str,
    payload: OutreachRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """
    Initiate outreach for an assigned opportunity. External sending stays in
    dry-run/mock mode and respects pauses, modes, capabilities, and limits.
    """
    try:
        return service.trigger_outreach(
            project_id=project_id,
            payload=payload,
            actor_user_id=current_user.id,
        )
    except TemplateError as exc:
        raise _translate_template_error(exc) from exc
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


@communications_router.post(
    "/conversations/{conversation_id}/messages",
    response_model=OutreachResponse,
    status_code=status.HTTP_201_CREATED,
)
def send_conversation_message(
    conversation_id: str,
    payload: SendMessageRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Send an outbound follow-on message or log a manual client communication."""
    try:
        return service.send_conversation_message(
            conversation_id=conversation_id,
            payload=payload,
            actor_user_id=current_user.id,
        )
    except TemplateError as exc:
        raise _translate_template_error(exc) from exc
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


@communications_router.post(
    "/conversations/{conversation_id}/replies",
    response_model=OutreachResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_inbound_reply(
    conversation_id: str,
    payload: InboundReplyRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Record an inbound client reply and update opt-out/decline states."""
    try:
        return service.record_inbound_reply(
            conversation_id=conversation_id,
            payload=payload,
            actor_user_id=current_user.id,
        )
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


# ============================================================
# AUTOMATION SETTINGS ROUTER
# ============================================================

automation_router = APIRouter(prefix="/automation", tags=["automation"])


@automation_router.get(
    "/settings",
    response_model=AutomationSettings,
)
def get_automation_settings(
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Retrieve current global communication automation settings."""
    return service.get_automation_settings()


@automation_router.put(
    "/settings",
    response_model=AutomationSettings,
)
def update_automation_settings(
    payload: AutomationSettingsUpdate,
    current_user: CurrentUser = Depends(require_admin),
    service: CommunicationService = Depends(get_communication_service),
):
    """Admin-only update of global communication mode, channels, and limits."""
    try:
        return service.update_automation_settings(
            payload, actor_user_id=current_user.id
        )
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


@automation_router.post(
    "/pause",
    response_model=AutomationSettings,
)
def pause_global_automation(
    current_user: CurrentUser = Depends(require_admin),
    service: CommunicationService = Depends(get_communication_service),
):
    """Admin-only global pause for all automated outreach."""
    return service.pause_global(actor_user_id=current_user.id)


@automation_router.post(
    "/resume",
    response_model=AutomationSettings,
)
def resume_global_automation(
    current_user: CurrentUser = Depends(require_admin),
    service: CommunicationService = Depends(get_communication_service),
):
    """Admin-only global resume for automated outreach."""
    return service.resume_global(actor_user_id=current_user.id)


@automation_router.put(
    "/opportunities/{project_id}",
    response_model=OpportunityAutomationOverride,
)
def set_opportunity_automation_override(
    project_id: str,
    payload: OpportunityAutomationOverrideUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Configure per-opportunity pause, mode override, or permitted channels."""
    try:
        return service.set_opportunity_override(
            project_id=project_id,
            payload=payload,
            actor_user_id=current_user.id,
        )
    except CommunicationError as exc:
        raise _translate_communication_error(exc) from exc


# ============================================================
# MESSAGE TEMPLATES ROUTER
# ============================================================

templates_router = APIRouter(prefix="/templates", tags=["templates"])


@templates_router.get(
    "",
    response_model=TemplateListResponse,
)
def list_templates(
    template_type: Optional[TemplateType] = None,
    active_only: bool = False,
    current_user: CurrentUser = Depends(require_authenticated),
    service: TemplateService = Depends(get_template_service),
):
    """List configurable message templates."""
    templates = service.list_templates(
        template_type=template_type, active_only=active_only
    )
    return TemplateListResponse(templates=templates, total=len(templates))


@templates_router.post(
    "",
    response_model=MessageTemplateRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_template(
    payload: MessageTemplateCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: TemplateService = Depends(get_template_service),
):
    """Create a configurable message template with placeholder validation."""
    try:
        return service.create_template(payload, actor_user_id=current_user.id)
    except TemplateError as exc:
        raise _translate_template_error(exc) from exc


@templates_router.patch(
    "/{template_id}",
    response_model=MessageTemplateRecord,
)
def update_template(
    template_id: str,
    payload: MessageTemplateUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: TemplateService = Depends(get_template_service),
):
    """Update a template and record a new version snapshot."""
    try:
        return service.update_template(
            template_id, payload, actor_user_id=current_user.id
        )
    except TemplateError as exc:
        raise _translate_template_error(exc) from exc


@templates_router.post(
    "/{template_id}/preview",
    response_model=TemplatePreviewResponse,
)
def preview_template(
    template_id: str,
    payload: TemplatePreviewRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: TemplateService = Depends(get_template_service),
):
    """Preview a rendered template grounded in approved company knowledge."""
    try:
        return service.preview_template(template_id, payload)
    except TemplateError as exc:
        raise _translate_template_error(exc) from exc


follow_ups_router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])


def _translate_follow_up_error(exc: FollowUpError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


@follow_ups_router.post("", response_model=FollowUpRecord, status_code=status.HTTP_201_CREATED)
def create_follow_up(
    payload: FollowUpCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.create_follow_up(payload, actor_user_id=current_user.id)
    except FollowUpError as exc:
        raise _translate_follow_up_error(exc) from exc


@follow_ups_router.get("", response_model=FollowUpListResponse)
def list_follow_ups(
    project_id: Optional[str] = None,
    contact_id: Optional[str] = None,
    status_filter: Optional[FollowUpStatus] = Query(default=None, alias="status"),
    overdue_only: bool = False,
    upcoming_only: bool = False,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    return service.list_follow_ups(
        project_id=project_id,
        contact_id=contact_id,
        status=status_filter,
        overdue_only=overdue_only,
        upcoming_only=upcoming_only,
        limit=limit,
        offset=offset,
    )


@follow_ups_router.post("/{follow_up_id}/approve", response_model=FollowUpRecord)
def approve_follow_up(
    follow_up_id: str,
    payload: FollowUpApproveRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.approve_follow_up(
            follow_up_id,
            payload,
            actor_user_id=current_user.id,
        )
    except FollowUpError as exc:
        raise _translate_follow_up_error(exc) from exc


@follow_ups_router.post("/{follow_up_id}/cancel", response_model=FollowUpRecord)
def cancel_follow_up(
    follow_up_id: str,
    payload: FollowUpCancelRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.cancel_follow_up(
            follow_up_id,
            payload,
            actor_user_id=current_user.id,
        )
    except FollowUpError as exc:
        raise _translate_follow_up_error(exc) from exc


@follow_ups_router.post("/execute-due", response_model=FollowUpListResponse)
def execute_due_follow_ups(
    current_user: CurrentUser = Depends(require_admin),
    service: FollowUpService = Depends(get_follow_up_service),
):
    return service.execute_due_follow_ups()


@follow_ups_router.get("/reminders", response_model=InternalReminderListResponse)
def list_internal_reminders(
    unread_only: bool = False,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    return service.list_reminders(
        responsible_user_id=current_user.id,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )


escalations_router = APIRouter(prefix="/escalations", tags=["escalations"])


@escalations_router.post("", response_model=EscalationRecord, status_code=status.HTTP_201_CREATED)
def create_escalation(
    payload: EscalationCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.create_escalation(payload)
    except FollowUpError as exc:
        raise _translate_follow_up_error(exc) from exc


@escalations_router.get("", response_model=EscalationListResponse)
def list_escalations(
    project_id: Optional[str] = None,
    active_only: bool = False,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    rows, total = service.repository.list_escalations(
        project_id=project_id,
        active_only=active_only,
        limit=limit,
        offset=offset,
    )
    return EscalationListResponse(escalations=rows, total=total)


@escalations_router.post("/{escalation_id}/acknowledge", response_model=EscalationRecord)
def acknowledge_escalation(
    escalation_id: str,
    payload: EscalationActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    return service.acknowledge_escalation(
        escalation_id,
        payload,
        actor_user_id=current_user.id,
    )


@escalations_router.post("/{escalation_id}/resolve", response_model=EscalationRecord)
def resolve_escalation(
    escalation_id: str,
    payload: EscalationActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    return service.resolve_escalation(
        escalation_id,
        payload,
        actor_user_id=current_user.id,
    )


deals_router = APIRouter(prefix="/deals", tags=["deals"])


def _translate_deal_error(exc: DealError) -> HTTPException:
    from .deal_service import (
        DealNotFoundError,
        DuplicateDealError,
        InvalidDealTransitionError,
        UnauthorizedDealActionError,
    )

    if isinstance(exc, DealNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DuplicateDealError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, UnauthorizedDealActionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (InvalidDealTransitionError,)):
        return HTTPException(status_code=HTTP_422_STATUS, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@deals_router.post("", response_model=DealRecord, status_code=status.HTTP_201_CREATED)
def create_deal(
    payload: DealCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.create_deal(
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("", response_model=DealListResponse)
def list_deals(
    current_user: CurrentUser = Depends(require_authenticated),
    owner_user_id: Optional[str] = None,
    stage: Optional[DealStage] = None,
    status_filter: Optional[DealStatus] = Query(default=None, alias="status"),
    open_only: bool = False,
    closed_only: bool = False,
    won_only: bool = False,
    lost_only: bool = False,
    on_hold_only: bool = False,
    overdue_next_action: bool = False,
    closing_soon: bool = False,
    search: Optional[str] = None,
    client_search: Optional[str] = None,
    project_id: Optional[str] = None,
    created_from: Optional[datetime] = None,
    created_to: Optional[datetime] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    my_deals: bool = False,
    service: DealService = Depends(get_deal_service),
):
    if my_deals:
        owner_user_id = current_user.id
    return service.list_deals(
        owner_user_id=owner_user_id,
        stage=stage,
        status=status_filter,
        open_only=open_only,
        closed_only=closed_only,
        won_only=won_only,
        lost_only=lost_only,
        on_hold_only=on_hold_only,
        overdue_next_action=overdue_next_action,
        closing_soon=closing_soon,
        search=search,
        client_search=client_search,
        project_id=project_id,
        created_from=created_from,
        created_to=created_to,
        limit=limit,
        offset=offset,
    )


@deals_router.get("/{deal_id}", response_model=DealRecord)
def get_deal(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.get_deal(deal_id)
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.patch("/{deal_id}", response_model=DealRecord)
def update_deal(
    deal_id: str,
    payload: DealUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.update_deal(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/history", response_model=DealHistoryResponse)
def get_deal_history(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.get_history(deal_id, actor_role=current_user.role)
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.patch("/{deal_id}/stage", response_model=DealRecord)
def transition_deal_stage(
    deal_id: str,
    payload: DealStageUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.transition_stage(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/hold", response_model=DealRecord)
def hold_deal(
    deal_id: str,
    payload: DealHoldRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.hold_deal(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/resume", response_model=DealRecord)
def resume_deal(
    deal_id: str,
    payload: DealResumeRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.resume_deal(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/reopen", response_model=DealRecord)
def reopen_deal(
    deal_id: str,
    payload: DealReopenRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.reopen_deal(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/close", response_model=DealRecord)
def close_deal(
    deal_id: str,
    payload: DealCloseRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.close_deal(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/assign", response_model=DealRecord)
def assign_deal(
    deal_id: str,
    payload: DealAssignRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.assign_owner(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/reassign", response_model=DealRecord)
def reassign_deal(
    deal_id: str,
    payload: DealAssignRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.reassign_owner(
            deal_id,
            payload,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/ownership-history")
def get_deal_ownership_history(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return {"ownership_history": service.get_ownership_history(deal_id)}
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/activities")
def get_deal_activities(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return {"activities": service.list_activities(deal_id)}
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/activities", response_model=DealActivity)
def add_deal_activity(
    deal_id: str,
    payload: DealActivityCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.add_activity(
            deal_id,
            description=payload.description,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            metadata=payload.metadata,
            idempotency_key=payload.idempotency_key,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/notes", response_model=DealNote)
def add_deal_note(
    deal_id: str,
    payload: DealNoteCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.add_note(
            deal_id,
            payload.note,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
        )
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/notes")
def get_deal_notes(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return {"notes": service.list_notes(deal_id, actor_role=current_user.role)}
    except DealError as exc:
        raise _translate_deal_error(exc) from exc


proposals_router = APIRouter(tags=["proposals"])


def _translate_proposal_error(exc: ProposalError) -> HTTPException:
    from .proposal_service import (
        CounterofferNotFoundError,
        DuplicateProposalError,
        InvalidProposalStateError,
        NegotiationNotFoundError,
        ProposalAuthorizationError,
        ProposalNotFoundError,
    )
    if isinstance(exc, ProposalNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (NegotiationNotFoundError, CounterofferNotFoundError)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DuplicateProposalError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ProposalAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, InvalidProposalStateError):
        return HTTPException(status_code=HTTP_422_STATUS, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@proposals_router.post("/deals/{deal_id}/proposals", response_model=ProposalRecord, status_code=status.HTTP_201_CREATED)
def create_proposal(
    deal_id: str,
    payload: ProposalCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    payload = payload.model_copy(update={"deal_id": deal_id})
    try:
        return service.create_proposal(payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/deals/{deal_id}/proposals", response_model=ProposalListResponse)
def list_deal_proposals(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    return service.list_proposals(deal_id)


@proposals_router.get("/proposals/{proposal_id}", response_model=ProposalRecord)
def get_proposal(
    proposal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.get_proposal(proposal_id)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.patch("/proposals/{proposal_id}", response_model=ProposalRecord)
def update_proposal(
    proposal_id: str,
    payload: ProposalUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.update_proposal(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/proposals/{proposal_id}/versions", response_model=ProposalVersionListResponse)
def list_proposal_versions(
    proposal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    return service.list_versions(proposal_id)


@proposals_router.post("/proposals/{proposal_id}/versions")
def create_proposal_version(
    proposal_id: str,
    payload: ProposalVersionCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.create_version(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/submit-approval", response_model=ProposalRecord)
def submit_proposal_approval(
    proposal_id: str,
    payload: ProposalActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.submit_approval(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/approve", response_model=ProposalRecord)
def approve_proposal(
    proposal_id: str,
    payload: ProposalActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.approve_proposal(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/reject", response_model=ProposalRecord)
def reject_proposal(
    proposal_id: str,
    payload: ProposalRejectRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.reject_proposal(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/mark-ready", response_model=ProposalRecord)
def mark_proposal_ready(
    proposal_id: str,
    payload: ProposalActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.mark_ready(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/record-sharing", response_model=ProposalRecord)
def record_proposal_sharing(
    proposal_id: str,
    payload: ProposalActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.record_sharing(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/accept", response_model=ProposalRecord)
def accept_proposal(
    proposal_id: str,
    payload: ProposalActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.accept_proposal(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/decline", response_model=ProposalRecord)
def decline_proposal(
    proposal_id: str,
    payload: ProposalRejectRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.decline_proposal(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/withdraw", response_model=ProposalRecord)
def withdraw_proposal(
    proposal_id: str,
    payload: ProposalActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.withdraw_proposal(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/proposals/{proposal_id}/pricing", response_model=PricingSummary)
def get_proposal_pricing(
    proposal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    return service.get_pricing(proposal_id)


@proposals_router.put("/proposals/{proposal_id}/pricing", response_model=PricingSummary)
def put_proposal_pricing(
    proposal_id: str,
    payload: PricingRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.put_pricing(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/pricing/submit-approval", response_model=PricingApprovalRecord)
def submit_pricing_approval(
    proposal_id: str,
    payload: PricingApprovalRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.submit_pricing_approval(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/pricing/approve", response_model=PricingApprovalRecord)
def approve_pricing(
    proposal_id: str,
    payload: PricingApprovalDecision,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.approve_pricing(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/pricing/reject", response_model=PricingApprovalRecord)
def reject_pricing(
    proposal_id: str,
    payload: PricingApprovalDecision,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.reject_pricing(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/negotiations", response_model=NegotiationRecord)
def create_negotiation(
    proposal_id: str,
    payload: NegotiationCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.create_negotiation(proposal_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/proposals/{proposal_id}/negotiations", response_model=NegotiationListResponse)
def list_negotiations(
    proposal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    return service.list_negotiations(proposal_id, actor_role=current_user.role)


@proposals_router.get("/negotiations/{negotiation_id}", response_model=NegotiationRecord)
def get_negotiation(
    negotiation_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.get_negotiation(negotiation_id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.patch("/negotiations/{negotiation_id}", response_model=NegotiationRecord)
def update_negotiation(
    negotiation_id: str,
    payload: NegotiationUpdate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.update_negotiation(negotiation_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/negotiations/{negotiation_id}/counteroffers", response_model=CounterofferRecord)
def create_counteroffer(
    negotiation_id: str,
    payload: CounterofferCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.create_counteroffer(negotiation_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/negotiations/{negotiation_id}/counteroffers")
def list_counteroffers(
    negotiation_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return {"counteroffers": service.list_counteroffers(negotiation_id)}
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/counteroffers/{counteroffer_id}/accept", response_model=CounterofferRecord)
def accept_counteroffer(
    counteroffer_id: str,
    payload: CounterofferActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.accept_counteroffer(counteroffer_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/counteroffers/{counteroffer_id}/reject", response_model=CounterofferRecord)
def reject_counteroffer(
    counteroffer_id: str,
    payload: CounterofferActionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.reject_counteroffer(counteroffer_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/counteroffers/{counteroffer_id}/revise", response_model=CounterofferRecord)
def revise_counteroffer(
    counteroffer_id: str,
    payload: CounterofferReviseRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.revise_counteroffer(counteroffer_id, payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/proposals/{proposal_id}/audit")
def list_proposal_audit(
    proposal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return {"audit": service.list_audit(proposal_id, actor_role=current_user.role)}
    except ProposalError as exc:
        raise _translate_proposal_error(exc) from exc


# Combined router for Member 1 convenience when mounting all Member 4 routes.
business_ops_router = APIRouter()
business_ops_router.include_router(router)
business_ops_router.include_router(contacts_router)
business_ops_router.include_router(communications_router)
business_ops_router.include_router(automation_router)
business_ops_router.include_router(templates_router)
business_ops_router.include_router(follow_ups_router)
business_ops_router.include_router(escalations_router)
business_ops_router.include_router(deals_router)
business_ops_router.include_router(proposals_router)
