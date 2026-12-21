"""
AI Assistant / chatbot FastAPI router.

This router is registered under /chat in main.py.
Authentication and organization membership are required for all endpoints.
Organization isolation is enforced: users in org A cannot access org B's conversations.
The provider interface is fail-closed: a production AI provider must be explicitly
configured; without one, responses are "unavailable" rather than fabricated.
"""

from __future__ import annotations

import os
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

try:
    from backend.auth import CurrentUser, get_auth_mode, get_environment, require_authenticated
except ImportError:
    from auth import CurrentUser, get_auth_mode, get_environment, require_authenticated  # type: ignore[no-redef]

from .models import (
    ChatRequest,
    ChatResponse,
    ConversationDetailResponse,
    ConversationDeleteResponse,
    ConversationListResponse,
    ConversationRenameRequest,
)
from .provider import get_provider, LocalTestProvider
from .repository import ContextBoundSupabaseChatRepository, InMemoryChatRepository
from .service import (
    ChatAuthorizationError,
    ChatIdempotencyConflictError,
    ChatNotFoundError,
    ChatService,
)
from ..agent.registry import build_agent_action_registry
from ..agent.runtime import AgentRuntime
from .knowledge_adapter import KnowledgeBaseChatRetriever
from .application_retriever import SupabaseOpportunityAssistantRetriever
from ..business_ops.notification_recipients import (
    NotificationRecipientResolver,
    TenantNotificationDispatcher,
)


router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger(__name__)


def _require_chat_member(current_user: CurrentUser) -> tuple[str, str, str]:
    """
    Validate that the user has an active organization membership.
    Returns (organization_id, user_id, role).
    """
    org_id = current_user.organization_id
    mem_id = current_user.membership_id
    if (
        not isinstance(current_user.id, str)
        or not current_user.id.strip()
        or not isinstance(org_id, str)
        or not org_id.strip()
        or not isinstance(mem_id, str)
        or not mem_id.strip()
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An active organization membership is required.",
        )
    role = current_user.role.strip().lower().replace(" ", "_")
    if role not in {"admin", "employee", "team_manager", "viewer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chat access is not authorized.",
        )
    return org_id, current_user.id, role


@router.get("/status")
def chat_status(current_user: CurrentUser = Depends(require_authenticated)):
    """Report assistant permissions and provider readiness without exposing config."""
    _, _, role = _require_chat_member(current_user)
    provider = get_provider()
    reason_code = getattr(
        provider, "reason_code",
        "configured_unverified" if provider.is_available else "provider_unavailable",
    )
    safe_reason_messages = {
        "configured_unverified": "External answer generation is configured; availability is confirmed only when a request succeeds.",
        "provider_not_selected": "External answer generation is not enabled in the server configuration.",
        "unsupported_provider": "The configured answer provider is not supported.",
        "missing_api_key": "The server provider credential is missing.",
        "external_processing_disabled": "External processing is disabled by server policy; local company-data retrieval remains available.",
        "user_prompt_not_allowed": "Server policy does not allow user prompts to be processed externally.",
        "invalid_model_id": "The configured model identifier is invalid.",
        "invalid_provider_configuration": "The provider configuration contains an invalid setting.",
        "provider_unavailable": "External answer generation is unavailable; authorized local retrieval may still work.",
    }
    return {
        "can_send": role != "viewer",
        "generation_available": bool(provider.is_available),
        "generation_reason_code": reason_code,
        "generation_status_message": safe_reason_messages.get(
            reason_code, "External answer generation is unavailable; authorized local retrieval may still work."
        ),
        "external_processing_consent_required": bool(
            getattr(provider, "requires_external_processing_consent", False)
        ),
    }


def get_chat_notification_resolver() -> NotificationRecipientResolver | None:
    """No recipient directory is configured until tenant-owned storage exists."""
    return None


def get_chat_notification_dispatcher() -> TenantNotificationDispatcher | None:
    """No production notification dispatcher is configured."""
    return None


def get_chat_service(
    current_user: CurrentUser = Depends(require_authenticated),
    recipient_resolver: NotificationRecipientResolver | None = Depends(get_chat_notification_resolver),
    notification_dispatcher: TenantNotificationDispatcher | None = Depends(get_chat_notification_dispatcher),
) -> ChatService:
    """
    Build a tenant-bound service from the authenticated organization context.

    Supabase mode uses durable conversation storage and approved, tenant-scoped
    Knowledge Base retrieval. The AI provider remains explicitly unavailable
    unless a separately approved provider is configured.
    """
    try:
        environment = get_environment()
        auth_mode = get_auth_mode()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat service is unavailable.",
        ) from exc
    if auth_mode == "supabase":
        _require_chat_member(current_user)
        try:
            # Use this router's canonical package namespace. Importing the same
            # context as ``backend.src...`` while the application loads
            # ``src.chat.router`` creates a second class identity and causes
            # valid contexts to fail the persistent repository's type check.
            from ..business_ops.context import TrustedBusinessContext
            from ..business_ops.notification_recipients import NotificationRecipientResolver
            from ..business_ops.router import get_business_operations_runtime
            from ..business_ops.persistent_notifications import ContextBoundSupabaseNotifications
            from ..business_ops.supabase_factory import create_persistent_supabase_client
            from ..platforms.opportunity_repository import TrustedSupabaseOpportunityRepository
            from ..platforms.registry import build_default_platform_registry
            from ..platforms.repository import PlatformRepository
            from ..agent.domain_actions import AgentDomainActions
            from ..agent.automation import AutomationRepository
            from ..agent.automation_actions import AgentAutomationActions
            from ..agent.planning import GeminiActionPlanningBoundary, GeminiFunctionCallingPlannerTransport
            from ..knowledge.repository import KnowledgeRepository
            from ..knowledge.service import KnowledgeBaseService
            from ..knowledge.storage_service import KnowledgeStorageService
            context = TrustedBusinessContext.from_current_user(current_user)
            client = create_persistent_supabase_client()
            runtime = get_business_operations_runtime(context)
            automation_repository = AutomationRepository(client)
            opportunity_repository = TrustedSupabaseOpportunityRepository(client, context)
            knowledge_service = KnowledgeBaseService(
                KnowledgeRepository(client), KnowledgeStorageService(client)
            )
            notification_adapter = ContextBoundSupabaseNotifications(client, context)
            resolver = NotificationRecipientResolver(notification_adapter)
            retriever = KnowledgeBaseChatRetriever(knowledge_service, context)
            application_retriever = SupabaseOpportunityAssistantRetriever(
                context=context,
                repository=opportunity_repository,
                assignment_service=runtime.service("assignment"),
                runtime=runtime,
                notification_repository=notification_adapter,
                timezone_provider=lambda: automation_repository.get_settings(context.organization_id),
            )
            platform_outcome_repository = (
                PlatformRepository(client)
                if os.getenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false").strip().lower() == "true"
                else None
            )
            domain_actions = AgentDomainActions(
                context=context,
                opportunity_repository=opportunity_repository,
                assignment_service=runtime.service("assignment"),
                communication_service=runtime.service("communication"),
                follow_up_service=runtime.service("follow_up"),
                template_service=runtime.service("template"),
                deal_service=runtime.service("deal"),
                proposal_service=runtime.service("proposal"),
                knowledge_retriever=retriever,
                notification_repository=notification_adapter,
                platform_registry=build_default_platform_registry(),
                platform_outcome_repository=platform_outcome_repository,
            )
            automation_actions = AgentAutomationActions(automation_repository, context)
            action_registry = build_agent_action_registry(
                application_retriever, domain_actions=domain_actions, automation_actions=automation_actions,
            )
            gemini_provider = get_provider()
            gemini_planning = GeminiActionPlanningBoundary(
                GeminiFunctionCallingPlannerTransport(gemini_provider),
                enabled=os.getenv("GEMINI_ACTION_PLANNING_ENABLED", "true").strip().lower() == "true",
                allow_external_data=bool(getattr(gemini_provider, "allow_external_data", False)),
                allowed_data_classes=frozenset(
                    getattr(gemini_provider, "allowed_external_data_classes", frozenset())
                ),
            )
            communication_service = runtime.service("communication")
            agent_runtime = AgentRuntime(
                action_registry,
                feature_gates={
                    **{
                        name: os.getenv(name, "false").strip().lower() == "true"
                        for name in (
                        "QUALIFICATION_ATOMIC_RPC_ENABLED",
                        "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED",
                        "SCHEDULER_ENABLED",
                        "AGENT_AUTOMATION_WORKER_ENABLED",
                        "AGENT_ACTION_PERSISTENCE_ENABLED",
                        "AGENT_WORKFLOW_PERSISTENCE_ENABLED",
                        "PLATFORM_OUTCOME_LEDGER_ENABLED",
                        "BUSINESS_REMINDER_RESOLUTION_ENABLED",
                        "BUSINESS_FOLLOW_UP_EDIT_ENABLED",
                        )
                    },
                    "EXTERNAL_EMAIL_DISPATCH_ENABLED": bool(
                        getattr(communication_service, "external_dispatch_enabled", False)
                    ),
                },
                # The planner receives only the confirmed current prompt and
                # code-owned action metadata. Backend policy remains authoritative.
                planning_provider=gemini_planning if gemini_planning.is_available else None,
            )
            if os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() == "true":
                from ..agent.persistence import AgentExecutionCoordinator, AgentExecutionRepository
                repository = AgentExecutionRepository(client)
                agent_runtime.execution_coordinator = AgentExecutionCoordinator(
                    repository, action_registry, agent_runtime.policy, agent_runtime.executor
                )
                if os.getenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "false").strip().lower() == "true":
                    from ..agent.workflows import AgentWorkflowCoordinator, WorkflowPlanner
                    agent_runtime.workflow_planner = WorkflowPlanner(action_registry)
                    completion_event_publisher = None
                    if os.getenv("AGENT_AUTOMATION_EVENT_LEDGER_ENABLED", "false").strip().lower() == "true":
                        from ..agent.automation import AutomationRepository
                        completion_event_publisher = AutomationRepository(client).publish_workflow_completed
                    agent_runtime.workflow_coordinator = AgentWorkflowCoordinator(
                        repository, agent_runtime.execution_coordinator, agent_runtime.workflow_planner,
                        completion_event_publisher=completion_event_publisher,
                    )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Persistent chat dependencies are unavailable.",
            ) from exc
        return ChatService(
            repository=ContextBoundSupabaseChatRepository(client, context),
            knowledge_retriever=retriever,
            provider=gemini_provider,
            context=context,
            application_data_retriever=application_retriever,
            agent_runtime=agent_runtime,
            recipient_resolver=resolver,
            notification_dispatcher=notification_adapter,
            local_only_retrieval=True,
        )

    if environment not in {"development", "test"} or auth_mode != "legacy":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat persistence and approved retrieval are not enabled for this environment.",
        )

    organization_id, _, _ = _require_chat_member(current_user)
    try:
        from backend.src.business_ops.context import TrustedBusinessContext
        from backend.src.knowledge.router import get_knowledge_service

        context = TrustedBusinessContext.from_current_user(current_user)
        knowledge_service = get_knowledge_service()
        retriever = KnowledgeBaseChatRetriever(knowledge_service, context)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Approved organization knowledge is unavailable.",
        ) from exc

    repo = InMemoryChatRepository.for_organization(organization_id)
    # Import here to avoid circular imports at module load time
    try:
        from backend.src.chat.provider import get_provider as _get_provider
    except ImportError:
        from src.chat.provider import get_provider as _get_provider  # type: ignore[no-redef]

    return ChatService(
        repository=repo,
        knowledge_retriever=retriever,
        provider=_get_provider(),
        context=context,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )


@router.post("", response_model=ChatResponse, status_code=status.HTTP_200_OK)
def send_chat_message(
    payload: ChatRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ChatService = Depends(get_chat_service),
) -> ChatResponse:
    """
    Send a message to the AI assistant.

    - Organization ID is derived from the authenticated user's membership,
      never from the request body.
    - Pricing, legal, deadline, payment and scope questions are escalated.
    - Private application and Knowledge Base questions use trusted local retrieval.
    - Gemini, when enabled, receives only the confirmed current prompt after DLP.
    """
    organization_id, user_id, role = _require_chat_member(current_user)
    if role == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewer access is read-only.",
        )
    try:
        return service.send_message(
            organization_id=organization_id,
            user_id=user_id,
            message_text=payload.message,
            conversation_id=payload.conversation_id,
            role=role,
            external_processing_consent=payload.external_processing_consent,
            idempotency_key=payload.idempotency_key,
        )
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ChatAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ChatIdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        cause = exc.__cause__ or exc.__context__
        # Log only exception class names. Provider URLs, database payloads,
        # prompts, tokens, and record contents must not enter routine logs.
        logger.error(
            "assistant_chat_request_failed error_type=%s cause_type=%s",
            type(exc).__name__,
            type(cause).__name__ if cause is not None else "none",
        )
        cause_chain = []
        pending = [exc]
        seen = set()
        while pending and len(cause_chain) < 8:
            item = pending.pop(0)
            if id(item) in seen:
                continue
            seen.add(id(item))
            cause_chain.append(item)
            for linked in (item.__cause__, item.__context__):
                if linked is not None and id(linked) not in seen:
                    pending.append(linked)
        timed_out = any(
            type(item).__name__.casefold() in {
                "timeouterror", "readtimeout", "connecttimeout", "timeoutexception",
            }
            for item in cause_chain
        )
        raise HTTPException(
            status_code=(status.HTTP_504_GATEWAY_TIMEOUT if timed_out else status.HTTP_503_SERVICE_UNAVAILABLE),
            detail=(
                "The assistant took too long to reach an authorized data service. "
                "Your message may have been saved; retrying the same prompt is safe."
                if timed_out else
                "Authorized assistant data services are temporarily unavailable. "
                "Your message may have been saved; retrying the same prompt is safe."
            ),
        ) from exc


@router.get("/conversations", response_model=ConversationListResponse)
def list_conversations(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    service: ChatService = Depends(get_chat_service),
) -> ConversationListResponse:
    """List AI assistant conversations belonging to the current user."""
    organization_id, user_id, _ = _require_chat_member(current_user)
    try:
        return service.list_conversations(
            organization_id=organization_id,
            user_id=user_id,
            limit=limit,
            offset=offset,
        )
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation was not found.") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat service is unavailable.",
        ) from exc


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation(
    conversation_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ChatService = Depends(get_chat_service),
) -> ConversationDetailResponse:
    """
    Retrieve a conversation and its full message history.

    Non-admin users can only access their own conversations.
    Admins can access any conversation in their organization.
    Cross-organization access is blocked.
    """
    organization_id, user_id, role = _require_chat_member(current_user)
    try:
        return service.get_conversation_detail(
            conversation_id=conversation_id,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ChatAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat service is unavailable.",
        ) from exc


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    payload: ConversationRenameRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ChatService = Depends(get_chat_service),
):
    """Rename only a conversation owned by the authenticated member."""
    organization_id, user_id, role = _require_chat_member(current_user)
    if role == "viewer":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This role cannot change conversation history.")
    try:
        conversation = service.rename_conversation(
            conversation_id=conversation_id,
            title=payload.title,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
        return {"conversation": conversation}
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation was not found.") from exc
    except ChatAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Conversation could not be renamed.") from exc


@router.delete("/conversations/{conversation_id}", response_model=ConversationDeleteResponse)
def delete_conversation(
    conversation_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    service: ChatService = Depends(get_chat_service),
) -> ConversationDeleteResponse:
    """Permanently delete the caller's chat and source-reference rows only."""
    organization_id, user_id, role = _require_chat_member(current_user)
    if role == "viewer":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This role cannot change conversation history.")
    try:
        service.delete_conversation(
            conversation_id=conversation_id,
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
        return ConversationDeleteResponse(deleted=True, conversation_id=conversation_id)
    except ChatNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation was not found.") from exc
    except ChatAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Conversation could not be deleted.") from exc
