"""
AI Assistant / chatbot FastAPI router.

This router is registered under /chat in main.py.
Authentication and organization membership are required for all endpoints.
Organization isolation is enforced: users in org A cannot access org B's conversations.
The provider interface is fail-closed: a production AI provider must be explicitly
configured; without one, responses are "unavailable" rather than fabricated.
"""

from __future__ import annotations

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
    ConversationListResponse,
)
from .provider import get_provider, LocalTestProvider
from .repository import ContextBoundSupabaseChatRepository, InMemoryChatRepository
from .service import ChatAuthorizationError, ChatNotFoundError, ChatService
from .knowledge_adapter import KnowledgeBaseChatRetriever
from .application_retriever import SupabaseOpportunityAssistantRetriever
from ..business_ops.notification_recipients import (
    NotificationRecipientResolver,
    TenantNotificationDispatcher,
)


router = APIRouter(prefix="/chat", tags=["chat"])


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
    return {
        "can_send": role != "viewer",
        "generation_available": bool(provider.is_available),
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
            from ..knowledge.repository import KnowledgeRepository
            from ..knowledge.service import KnowledgeBaseService
            from ..knowledge.storage_service import KnowledgeStorageService
            context = TrustedBusinessContext.from_current_user(current_user)
            client = create_persistent_supabase_client()
            runtime = get_business_operations_runtime(context)
            knowledge_service = KnowledgeBaseService(
                KnowledgeRepository(client), KnowledgeStorageService(client)
            )
            notification_adapter = ContextBoundSupabaseNotifications(client, context)
            resolver = NotificationRecipientResolver(notification_adapter)
            retriever = KnowledgeBaseChatRetriever(knowledge_service, context)
            application_retriever = SupabaseOpportunityAssistantRetriever(
                context=context,
                repository=TrustedSupabaseOpportunityRepository(client, context),
                assignment_service=runtime.service("assignment"),
                runtime=runtime,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Persistent chat dependencies are unavailable.",
            ) from exc
        return ChatService(
            repository=ContextBoundSupabaseChatRepository(client, context),
            knowledge_retriever=retriever,
            provider=get_provider(),
            context=context,
            application_data_retriever=application_retriever,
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
