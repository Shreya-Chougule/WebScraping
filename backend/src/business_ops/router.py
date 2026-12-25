"""
Self-contained FastAPI router for Opportunity Assignment Management (Member 4).

Note for Member 1 (Integration Coordinator):
This router is intentionally isolated from `backend/main.py`. To mount it
during integration, register:
    from src.business_ops.router import router as assignments_router
    app.include_router(assignments_router)
"""

from datetime import datetime
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

try:
    # Match the canonical import used by backend.main and the other routers.
    # Import-order-dependent selection can create two dependency function
    # objects, causing FastAPI overrides to miss the dependency this router
    # actually registered.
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
from .context import TrustedBusinessContext
from .authorization import BusinessAuthorizationError
from .communication_service import (
    AutomationPausedError,
    ChannelNotPermittedError,
    CommunicationDispatchDisabledError,
    CommunicationError,
    CommunicationOpportunityNotFoundError,
    CommunicationService,
    ContactNotFoundError,
    ContactOptedOutError,
    ConversationNotFoundError,
    DailyLimitExceededError,
    DeliveryProviderError,
    DuplicateContactError,
    DuplicateOutreachError,
    InvalidCommunicationRequestError,
    MissingAssignedOwnerError,
)
from .models import (
    AssignmentRecommendationResponse,
    AssignmentHistoryResponse,
    AssignmentListResponse,
    AssignmentRecord,
    AssignmentStatus,
    AutoAssignRequest,
    AutomationSettings,
    AutomationSettingsUpdate,
    ApprovedEmailDispatchRequest,
    CommunicationDeliveryReadiness,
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
    InternalReminderRecord,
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
    ProposalCreateRequest,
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
    FollowUpAuthorizationError,
    FollowUpNotFoundError,
    FollowUpService,
)
from .deal_service import DealError, DealService
from .proposal_service import (
    ProposalError,
    ProposalService,
)
from .runtime import BusinessOperationsUnavailable, ScopedBusinessOperations
from .persistent_schedule import SchedulePersistenceUnavailable
from .persistent_schedule import ContextBoundSupabaseScheduleRepository

HTTP_422_STATUS = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


class ScheduleConfigurationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone_name: str = Field(min_length=1, max_length=100)
    frequency: Literal["daily", "weekly", "monthly"]
    time_of_day: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    max_pages: int = Field(ge=1, le=3)
    idempotency_key: str = Field(min_length=8, max_length=128)

def _business_operations_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Business operations persistence and tenant authorization are unavailable.",
    )


def get_trusted_business_context(
    current_user: CurrentUser = Depends(require_authenticated),
) -> TrustedBusinessContext:
    try:
        return TrustedBusinessContext.from_current_user(current_user)
    except (AttributeError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An active organization membership is required.",
        ) from exc


def get_business_operations_runtime(
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
) -> ScopedBusinessOperations:
    """Build the request-scoped services on the configured durable client.

    The router remains independently gated by production route security until
    each operation's hosted authorization and persistence evidence is reviewed.
    A missing client/provider fails closed; there is no in-memory fallback.
    """
    try:
        from .persistent_runtime import build_configured_persistent_business_operations
        from .supabase_factory import create_persistent_supabase_client

        client = create_persistent_supabase_client()
        runtime = build_configured_persistent_business_operations(client=client, context=context)
        if not isinstance(runtime, ScopedBusinessOperations) or runtime.context != context:
            raise BusinessOperationsUnavailable("Persistent runtime did not preserve trusted context.")
        return runtime
    except Exception as exc:
        # Keep database details and credentials out of client responses.
        raise _business_operations_unavailable() from exc


def _runtime_service(runtime: ScopedBusinessOperations, name: str):
    # FastAPI passes a ScopedBusinessOperations instance at request time. A
    # direct call (used by configuration checks) leaves the Depends sentinel
    # in place and must remain a deliberate fail-closed 503.
    if not isinstance(runtime, ScopedBusinessOperations):
        raise _business_operations_unavailable()
    try:
        return runtime.service(name)
    except BusinessOperationsUnavailable as exc:
        raise _business_operations_unavailable() from exc


def get_assignment_service(
    runtime: ScopedBusinessOperations = Depends(get_business_operations_runtime),
) -> AssignmentService:
    return _runtime_service(runtime, "assignment")


def get_template_service(
    runtime: ScopedBusinessOperations = Depends(get_business_operations_runtime),
) -> TemplateService:
    return _runtime_service(runtime, "template")


def get_communication_service(
    runtime: ScopedBusinessOperations = Depends(get_business_operations_runtime),
) -> CommunicationService:
    return _runtime_service(runtime, "communication")


def get_follow_up_service(
    runtime: ScopedBusinessOperations = Depends(get_business_operations_runtime),
) -> FollowUpService:
    return _runtime_service(runtime, "follow_up")


def get_deal_service(
    runtime: ScopedBusinessOperations = Depends(get_business_operations_runtime),
) -> DealService:
    return _runtime_service(runtime, "deal")


def get_proposal_service(
    runtime: ScopedBusinessOperations = Depends(get_business_operations_runtime),
) -> ProposalService:
    return _runtime_service(runtime, "proposal")


def _translate_service_error(exc: AssignmentError) -> HTTPException:
    if isinstance(exc, BusinessAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The requested operation is not authorized.")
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


router = APIRouter(
    prefix="/assignments",
    tags=["assignments"],
    dependencies=[Depends(get_trusted_business_context)],
)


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
    except (AssignmentError, BusinessAuthorizationError) as exc:
        raise _translate_service_error(exc) from exc


@router.get(
    "/{project_id}/recommendations",
    response_model=AssignmentRecommendationResponse,
)
def recommend_opportunity_assignees(
    project_id: str,
    service: AssignmentService = Depends(get_assignment_service),
):
    """Return evidence-based employee recommendations without changing ownership."""
    try:
        if service.context is not None and service.context.role not in {"admin", "team_manager"}:
            raise BusinessAuthorizationError("Employee recommendations require Admin or Team Manager authority.")
        return service.recommend_assignees(project_id)
    except (AssignmentError, BusinessAuthorizationError) as exc:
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
    except (AssignmentError, BusinessAuthorizationError) as exc:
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
    except (AssignmentError, BusinessAuthorizationError) as exc:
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
    except (AssignmentError, BusinessAuthorizationError) as exc:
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
    except (AssignmentError, BusinessAuthorizationError) as exc:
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
    except (AssignmentError, BusinessAuthorizationError) as exc:
        raise _translate_service_error(exc) from exc


# ============================================================
# ERROR TRANSLATION FOR TEMPLATES & COMMUNICATIONS (PROMPT 3)
# ============================================================


def _translate_template_error(exc: TemplateError) -> HTTPException:
    if isinstance(exc, BusinessAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The requested operation is not authorized.")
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
    if isinstance(exc, BusinessAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The requested operation is not authorized.")
    if isinstance(exc, DeliveryProviderError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Message delivery could not be confirmed. Check the communication history before retrying.")
    if isinstance(exc, CommunicationDispatchDisabledError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email delivery is not enabled for this organization and server.")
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

contacts_router = APIRouter(
    prefix="/contacts",
    tags=["contacts"],
    dependencies=[Depends(get_trusted_business_context)],
)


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
    except (CommunicationError, BusinessAuthorizationError) as exc:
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
    except (CommunicationError, BusinessAuthorizationError) as exc:
        raise _translate_communication_error(exc) from exc


# ============================================================
# COMMUNICATIONS & OUTREACH ROUTER
# ============================================================

communications_router = APIRouter(
    prefix="/communications",
    tags=["communications"],
    dependencies=[Depends(get_trusted_business_context)],
)


@communications_router.get("/delivery-status", response_model=CommunicationDeliveryReadiness)
def get_email_delivery_status(
    current_user: CurrentUser = Depends(require_authenticated),
    service: CommunicationService = Depends(get_communication_service),
):
    """Report sanitized email delivery capability without provider details."""
    try:
        return service.delivery_readiness()
    except (CommunicationError, BusinessAuthorizationError) as exc:
        raise _translate_communication_error(exc) from exc


@communications_router.post(
    "/conversations/{conversation_id}/drafts/{draft_message_id}/dispatch",
    response_model=OutreachResponse,
)
def dispatch_reviewed_email_draft(
    conversation_id: str,
    draft_message_id: str,
    payload: ApprovedEmailDispatchRequest,
    current_user: CurrentUser = Depends(require_admin),
    service: CommunicationService = Depends(get_communication_service),
):
    """Explicitly dispatch one saved email draft after an Admin confirmation."""
    try:
        return service.dispatch_reviewed_email_draft(
            conversation_id, draft_message_id, confirmed=payload.confirmed,
            idempotency_key=payload.idempotency_key, actor_user_id=current_user.id,
        )
    except (CommunicationError, BusinessAuthorizationError) as exc:
        raise _translate_communication_error(exc) from exc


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
    try:
        return service.list_conversations(
            project_id=project_id,
            owner_user_id=owner_user_id,
            status=conv_status,
            limit=limit,
            offset=offset,
        )
    except (CommunicationError, BusinessAuthorizationError) as exc:
        raise _translate_communication_error(exc) from exc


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
    except (CommunicationError, BusinessAuthorizationError) as exc:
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
    except (TemplateError, BusinessAuthorizationError) as exc:
        raise _translate_template_error(exc) from exc
    except (CommunicationError, BusinessAuthorizationError) as exc:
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
    except (TemplateError, BusinessAuthorizationError) as exc:
        raise _translate_template_error(exc) from exc
    except (CommunicationError, BusinessAuthorizationError) as exc:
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
    except (CommunicationError, BusinessAuthorizationError) as exc:
        raise _translate_communication_error(exc) from exc


# ============================================================
# AUTOMATION SETTINGS ROUTER
# ============================================================

automation_router = APIRouter(
    prefix="/automation",
    tags=["automation"],
    dependencies=[Depends(get_trusted_business_context)],
)

schedule_configuration_router = APIRouter(tags=["organization schedule configuration"])


def get_schedule_configuration_repository(
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
) -> ContextBoundSupabaseScheduleRepository:
    """Build the caller's tenant-bound schedule repository directly.

    Schedule preferences are persistence configuration, not a member of the
    Business Operations service graph. Keeping this dependency separate also
    avoids constructing unrelated business services for a settings read.
    """
    try:
        from .supabase_factory import create_persistent_supabase_client

        repository = ContextBoundSupabaseScheduleRepository(
            create_persistent_supabase_client(), context
        )
        if repository.bound_organization_id != context.organization_id:
            raise ValueError("Schedule repository tenant binding mismatch.")
        return repository
    except Exception as exc:
        raise _business_operations_unavailable() from exc


@schedule_configuration_router.get("/schedule-config")
def get_schedule_configuration(
    repository: ContextBoundSupabaseScheduleRepository = Depends(get_schedule_configuration_repository),
):
    """Read the caller's organization-bound schedule preferences only."""
    try:
        configuration = repository.get()
        return {"schedule_configuration": configuration, "execution_enabled": False}
    except SchedulePersistenceUnavailable as exc:
        raise _business_operations_unavailable() from exc


@schedule_configuration_router.put("/schedule-config")
def update_schedule_configuration(
    payload: ScheduleConfigurationUpdate,
    repository: ContextBoundSupabaseScheduleRepository = Depends(get_schedule_configuration_repository),
):
    """Save Admin-owned schedule preferences without enabling a worker."""
    if repository.context.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required.")
    if len(set(payload.weekdays)) != len(payload.weekdays) or any(day < 0 or day > 6 for day in payload.weekdays):
        raise HTTPException(status_code=422, detail="Weekdays must be unique values from 0 through 6.")
    if payload.frequency == "weekly" and not payload.weekdays:
        raise HTTPException(status_code=422, detail="Choose at least one weekday for a weekly schedule preference.")
    try:
        ZoneInfo(payload.timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="A valid IANA timezone is required.") from exc
    configuration = {
        "frequency": payload.frequency,
        "time_of_day": payload.time_of_day,
        "weekdays": payload.weekdays,
        "max_pages": payload.max_pages,
    }
    try:
        saved = repository.save(
            timezone_name=payload.timezone_name,
            configuration=configuration,
            enabled=False,
            idempotency_key=payload.idempotency_key,
        )
        return {"schedule_configuration": saved, "execution_enabled": False}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Administrator access required.") from exc
    except (SchedulePersistenceUnavailable, ValueError) as exc:
        raise _business_operations_unavailable() from exc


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
    except (CommunicationError, BusinessAuthorizationError) as exc:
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
    except (CommunicationError, BusinessAuthorizationError) as exc:
        raise _translate_communication_error(exc) from exc


# ============================================================
# MESSAGE TEMPLATES ROUTER
# ============================================================

templates_router = APIRouter(
    prefix="/templates",
    tags=["templates"],
    dependencies=[Depends(get_trusted_business_context)],
)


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
    except (TemplateError, BusinessAuthorizationError) as exc:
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
    except (TemplateError, BusinessAuthorizationError) as exc:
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
    except (TemplateError, BusinessAuthorizationError) as exc:
        raise _translate_template_error(exc) from exc


follow_ups_router = APIRouter(
    prefix="/follow-ups",
    tags=["follow-ups"],
    dependencies=[Depends(get_trusted_business_context)],
)


def _translate_follow_up_error(exc: FollowUpError) -> HTTPException:
    if isinstance(exc, BusinessAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The requested operation is not authorized.")
    if isinstance(exc, FollowUpAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, FollowUpNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


@follow_ups_router.post("", response_model=FollowUpRecord, status_code=status.HTTP_201_CREATED)
def create_follow_up(
    payload: FollowUpCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.create_follow_up(payload, actor_user_id=current_user.id)
    except (FollowUpError, BusinessAuthorizationError) as exc:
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


@follow_ups_router.get("/config/{project_id}")
def get_follow_up_configuration(
    project_id: str,
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
    service: FollowUpService = Depends(get_follow_up_service),
):
    """Read the existing per-opportunity follow-up configuration for Admins."""
    if context.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required.")
    try:
        configuration = service.get_config(project_id)
        return {
            "configuration": configuration,
            "stop_conditions": [
                "organization or opportunity automation is paused",
                "opportunity is unavailable or closed",
                "contact is missing, unverified, or opted out",
                "the conversation has a reply, decline, opt-out, or closed status",
            ],
            "external_execution_enabled": False,
        }
    except (FollowUpError, BusinessAuthorizationError) as exc:
        raise _translate_follow_up_error(exc) from exc


@follow_ups_router.put("/config/{project_id}")
def update_follow_up_configuration(
    project_id: str,
    payload: FollowUpConfigUpdate,
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
    service: FollowUpService = Depends(get_follow_up_service),
):
    """Save existing Admin-owned per-opportunity follow-up policy settings."""
    if context.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required.")
    if not payload.model_dump(exclude_unset=True):
        raise HTTPException(status_code=422, detail="Provide at least one follow-up setting to change.")
    try:
        configuration = service.update_config(
            project_id, payload, actor_user_id=context.user_id,
        )
        return {
            "configuration": configuration,
            "external_execution_enabled": False,
        }
    except (FollowUpError, BusinessAuthorizationError) as exc:
        raise _translate_follow_up_error(exc) from exc


@follow_ups_router.post("/{follow_up_id}/approve", response_model=FollowUpRecord)
def approve_follow_up(
    follow_up_id: str,
    payload: FollowUpApproveRequest,
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
    service: FollowUpService = Depends(get_follow_up_service),
):
    if payload.execute:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="External follow-up execution is disabled; approval may only record a non-executing state.",
        )
    try:
        return service.approve_follow_up(
            follow_up_id,
            payload,
            context=context,
        )
    except (FollowUpError, BusinessAuthorizationError) as exc:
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
    except (FollowUpError, BusinessAuthorizationError) as exc:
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


@follow_ups_router.patch(
    "/reminders/{reminder_id}/read",
    response_model=InternalReminderRecord,
)
def mark_internal_reminder_read(
    reminder_id: str,
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.mark_reminder_read(reminder_id, context=context)
    except (FollowUpError, BusinessAuthorizationError) as exc:
        raise _translate_follow_up_error(exc) from exc


escalations_router = APIRouter(
    prefix="/escalations",
    tags=["escalations"],
    dependencies=[Depends(get_trusted_business_context)],
)


@escalations_router.post("", response_model=EscalationRecord, status_code=status.HTTP_201_CREATED)
def create_escalation(
    payload: EscalationCreate,
    current_user: CurrentUser = Depends(require_authenticated),
    service: FollowUpService = Depends(get_follow_up_service),
):
    try:
        return service.create_escalation(payload)
    except (FollowUpError, BusinessAuthorizationError) as exc:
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


deals_router = APIRouter(
    prefix="/deals",
    tags=["deals"],
    dependencies=[Depends(get_trusted_business_context)],
)


def _translate_deal_error(exc: DealError) -> HTTPException:
    from .deal_service import (
        DealNotFoundError,
        DuplicateDealError,
        InvalidDealTransitionError,
        UnauthorizedDealActionError,
    )

    if isinstance(exc, BusinessAuthorizationError) or isinstance(exc, UnauthorizedDealActionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The requested operation is not authorized.")
    if isinstance(exc, DealNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, DuplicateDealError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, UnauthorizedDealActionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (InvalidDealTransitionError,)):
        return HTTPException(status_code=HTTP_422_STATUS, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@deals_router.get("/pipeline/stages")
def list_deal_pipeline_stages(
    current_user: CurrentUser = Depends(require_authenticated),
):
    """Expose the canonical deal stage order and transition categories."""
    open_stages = DealService.STAGE_ORDER
    stage_rows = []
    for stage in DealStage:
        if stage == DealStage.ON_HOLD:
            category = "paused"
        elif stage in {DealStage.WON, DealStage.LOST}:
            category = "closed"
        else:
            category = "open"
        stage_rows.append({"stage": stage.value, "category": category})
    return {
        "stages": stage_rows,
        "open_stage_order": [stage.value for stage in open_stages],
    }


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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/history", response_model=DealHistoryResponse)
def get_deal_history(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.get_history(deal_id, actor_role=current_user.role)
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.post("/{deal_id}/close", response_model=DealRecord)
def close_deal(
    deal_id: str,
    payload: DealCloseRequest,
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
    service: DealService = Depends(get_deal_service),
):
    try:
        return service.close_deal(
            deal_id,
            payload,
            context=context,
        )
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/ownership-history")
def get_deal_ownership_history(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return {"ownership_history": service.get_ownership_history(deal_id)}
    except (DealError, BusinessAuthorizationError) as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/activities")
def get_deal_activities(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return {"activities": service.list_activities(deal_id)}
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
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
    except (DealError, BusinessAuthorizationError) as exc:
        raise _translate_deal_error(exc) from exc


@deals_router.get("/{deal_id}/notes")
def get_deal_notes(
    deal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: DealService = Depends(get_deal_service),
):
    try:
        return {"notes": service.list_notes(deal_id, actor_role=current_user.role)}
    except (DealError, BusinessAuthorizationError) as exc:
        raise _translate_deal_error(exc) from exc


proposals_router = APIRouter(
    tags=["proposals"],
    dependencies=[Depends(get_trusted_business_context)],
)


def _translate_proposal_error(exc: ProposalError) -> HTTPException:
    from .proposal_service import (
        CounterofferNotFoundError,
        DuplicateProposalError,
        InvalidProposalStateError,
        NegotiationNotFoundError,
        ProposalAuthorizationError,
        ProposalNotFoundError,
    )
    if isinstance(exc, BusinessAuthorizationError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The requested operation is not authorized.")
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
    payload: ProposalCreateRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    # The nested resource path is authoritative. Do not require clients to
    # duplicate it in JSON, and never allow a body field to redirect the write.
    payload = ProposalCreate(
        deal_id=deal_id,
        **payload.model_dump(exclude={"deal_id"}),
    )
    try:
        return service.create_proposal(payload, actor_user_id=current_user.id, actor_role=current_user.role)
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.post("/proposals/{proposal_id}/accept", response_model=ProposalRecord)
def accept_proposal(
    proposal_id: str,
    payload: ProposalActionRequest,
    context: TrustedBusinessContext = Depends(get_trusted_business_context),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return service.accept_proposal(proposal_id, payload, context=context)
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/negotiations/{negotiation_id}/counteroffers")
def list_counteroffers(
    negotiation_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return {"counteroffers": service.list_counteroffers(negotiation_id)}
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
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
    except (ProposalError, BusinessAuthorizationError) as exc:
        raise _translate_proposal_error(exc) from exc


@proposals_router.get("/proposals/{proposal_id}/audit")
def list_proposal_audit(
    proposal_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ProposalService = Depends(get_proposal_service),
):
    try:
        return {"audit": service.list_audit(proposal_id, actor_role=current_user.role)}
    except (ProposalError, BusinessAuthorizationError) as exc:
        raise _translate_proposal_error(exc) from exc


# Combined router for Member 1 convenience when mounting all Member 4 routes.
business_ops_router = APIRouter(
    dependencies=[Depends(get_trusted_business_context)]
)
business_ops_router.include_router(router)
business_ops_router.include_router(contacts_router)
business_ops_router.include_router(communications_router)
business_ops_router.include_router(automation_router)
business_ops_router.include_router(schedule_configuration_router)
business_ops_router.include_router(templates_router)
business_ops_router.include_router(follow_ups_router)
business_ops_router.include_router(escalations_router)
business_ops_router.include_router(deals_router)
business_ops_router.include_router(proposals_router)
