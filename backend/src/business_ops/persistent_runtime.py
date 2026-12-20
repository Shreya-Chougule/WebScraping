"""Request-scoped persistent application and Business Operations runtimes.

The factories build the real service graph over organization-bound durable
repositories. The application must pass verified membership context; when no
client is injected, the fail-closed Supabase factory creates the configured
server client. This module does not register routers or activate production
routes, which remain gated pending hosted Task 2 validation.
"""

from dataclasses import dataclass
from functools import wraps
from inspect import signature
import os
from typing import Any

from ..chat.repository import ContextBoundSupabaseChatRepository
from ..platforms.opportunity_repository import TrustedSupabaseOpportunityRepository
from backend.organization_membership import SupabaseOrganizationMembershipRepository
from ..knowledge.repository import KnowledgeRepository

from .authorization import require_context
from .context import TrustedBusinessContext
from .persistent_notifications import ContextBoundSupabaseNotifications
from .persistent_schedule import ContextBoundSupabaseScheduleRepository
from .persistent_contacts_templates import PersistentContactsTemplatesRepository
from .persistent_followups import PersistentFollowUpRPCAdapter
from .tenant_persistence import ContextBoundSupabaseAssignmentRepository
from .persistent_business_repository import PersistentBusinessRepository
from .assignment_service import AssignmentService
from .communication_service import CommunicationService
from .template_service import TemplateService
from .follow_up_service import FollowUpService
from .deal_service import DealService
from .proposal_service import ProposalService
from .models import CommunicationChannel
from .providers import (
    ContextualQualifiedOpportunityProvider,
    ContextualTeamProvider,
    PlatformRegistryCapabilityProvider,
    SupabaseBusinessDirectory,
    SupabasePricingCapabilityResolver,
    SupabaseQualifiedOpportunitySource,
    configured_email_delivery_adapters,
)
from .notification_recipients import NotificationRecipientResolver
from .notification_events import dispatch_resolved_notification
from .knowledge_adapter import KnowledgeBaseKnowledgeProvider


class ContextBoundKnowledgeRepository:
    """Bind the legacy organization-argument KB repository to verified context.

    The underlying repository keeps its established service contract. This
    facade prevents a persistent runtime caller from substituting another
    organization or actor while retaining that contract.
    """

    is_persistent = True
    _ADMIN_ONLY = frozenset({"retire_document", "record_approval", "record_rejection"})
    _MUTATIONS = frozenset({"create_document", "create_version", "retire_document",
        "delete_document_if_unversioned", "record_processing_result", "record_approval", "record_rejection"})

    def __init__(self, repository: KnowledgeRepository, context: TrustedBusinessContext) -> None:
        self._repository = repository
        self.context = require_context(context)
        self.organization_id = self.context.organization_id
        self.bound_organization_id = self.context.organization_id

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        operation = getattr(self._repository, name)
        if not callable(operation):
            return operation
        operation_signature = signature(operation)

        @wraps(operation)
        def tenant_bound(*args: Any, **kwargs: Any):
            bound = operation_signature.bind(*args, **kwargs)
            bound.apply_defaults()
            if bound.arguments.get("organization_id") != self.organization_id:
                raise PermissionError("Knowledge Base organization must match verified membership.")
            if name in self._MUTATIONS and self.context.role not in {"admin", "employee"}:
                raise PermissionError("The verified role cannot mutate Knowledge Base records.")
            if name in self._ADMIN_ONLY and self.context.role != "admin":
                raise PermissionError("Knowledge Base review and retirement require an Admin.")
            for field in ("actor_id",):
                if field in bound.arguments and bound.arguments[field] != self.context.user_id:
                    raise PermissionError("Knowledge Base actor must match verified identity.")
            for field in ("document", "version"):
                entity = bound.arguments.get(field)
                actor_field = "created_by" if field == "document" else "uploaded_by"
                actor_id = getattr(entity, actor_field, None)
                if actor_id is not None and actor_id != self.context.user_id:
                    raise PermissionError("Knowledge Base actor must match verified identity.")
            result = operation(*args, **kwargs)
            values = result if isinstance(result, (list, tuple)) else (result,)
            for value in values:
                record_org = getattr(value, "organization_id", self.organization_id)
                if record_org != self.organization_id:
                    raise RuntimeError("Knowledge Base returned a record outside verified membership.")
            return result

        return tenant_bound


@dataclass(frozen=True)
class ScopedPersistenceAdapters:
    context: TrustedBusinessContext
    membership: SupabaseOrganizationMembershipRepository
    knowledge: ContextBoundKnowledgeRepository
    opportunity: TrustedSupabaseOpportunityRepository
    assignment: ContextBoundSupabaseAssignmentRepository
    notifications: ContextBoundSupabaseNotifications
    chat: ContextBoundSupabaseChatRepository
    schedule: ContextBoundSupabaseScheduleRepository
    contacts_templates: PersistentContactsTemplatesRepository
    follow_up_rpcs: PersistentFollowUpRPCAdapter
    business: PersistentBusinessRepository


def build_scoped_persistence_adapters(
    *, client: Any, context: TrustedBusinessContext
) -> ScopedPersistenceAdapters:
    """Construct supported adapters with the exact same verified context."""
    trusted = require_context(context)
    adapters = ScopedPersistenceAdapters(
        context=trusted,
        membership=SupabaseOrganizationMembershipRepository(client),
        knowledge=ContextBoundKnowledgeRepository(KnowledgeRepository(client), trusted),
        opportunity=TrustedSupabaseOpportunityRepository(client, trusted),
        assignment=ContextBoundSupabaseAssignmentRepository(client, trusted),
        notifications=ContextBoundSupabaseNotifications(client, trusted),
        chat=ContextBoundSupabaseChatRepository(client, trusted),
        schedule=ContextBoundSupabaseScheduleRepository(client, trusted),
        contacts_templates=PersistentContactsTemplatesRepository(client=client, context=trusted),
        follow_up_rpcs=PersistentFollowUpRPCAdapter(
            client=client, bound_organization_id=trusted.organization_id
        ),
        business=PersistentBusinessRepository(client=client, context=trusted),
    )
    for adapter in (adapters.opportunity, adapters.assignment, adapters.notifications,
                    adapters.chat, adapters.schedule, adapters.contacts_templates,
                    adapters.follow_up_rpcs, adapters.business, adapters.knowledge):
        adapter_context = getattr(adapter, "context", None)
        if (adapter_context is not None and adapter_context != trusted) or (
            getattr(adapter, "bound_organization_id", None) != trusted.organization_id
        ):
            raise ValueError("Persistent adapters must share the exact verified tenant context.")
    return adapters


@dataclass(frozen=True)
class PersistentApplicationRuntime:
    """Single request-scoped aggregation for all implemented durable adapters.

    The factory does not enable routes. The same injected server client and
    verified membership context are shared across repository construction.
    """
    context: TrustedBusinessContext
    adapters: ScopedPersistenceAdapters
    business_operations: Any


def build_persistent_application_runtime(
    *, client: Any = None, context: TrustedBusinessContext,
    team_provider: Any, opportunity_provider: Any, knowledge_provider: Any,
    platform_capability_provider: Any, recipient_resolver: Any,
    notification_dispatcher: Any, pricing_capability_resolver: Any,
    delivery_adapters: Any = None,
) -> PersistentApplicationRuntime:
    ctx = require_context(context)
    if client is None:
        from .supabase_factory import create_persistent_supabase_client
        client = create_persistent_supabase_client()
    adapters = build_scoped_persistence_adapters(client=client, context=ctx)
    operations = build_persistent_business_operations(
        client=client, context=ctx, team_provider=team_provider,
        opportunity_provider=opportunity_provider, knowledge_provider=knowledge_provider,
        platform_capability_provider=platform_capability_provider,
        recipient_resolver=recipient_resolver, notification_dispatcher=notification_dispatcher,
        pricing_capability_resolver=pricing_capability_resolver,
        delivery_adapters=delivery_adapters,
    )
    required = (adapters.membership, adapters.opportunity, adapters.assignment,
        adapters.notifications, adapters.chat, adapters.schedule, adapters.contacts_templates,
        adapters.follow_up_rpcs, adapters.business, adapters.knowledge)
    if any(getattr(adapter, "is_persistent", False) is not True for adapter in required):
        raise RuntimeError("A required persistent repository is unavailable; memory fallback is disabled.")
    return PersistentApplicationRuntime(ctx, adapters, operations)


def build_persistent_business_operations(
    *,
    client: Any = None,
    context: TrustedBusinessContext,
    team_provider: Any,
    opportunity_provider: Any,
    knowledge_provider: Any,
    platform_capability_provider: Any,
    recipient_resolver: Any,
    notification_dispatcher: Any,
    pricing_capability_resolver: Any,
    delivery_adapters: Any = None,
    external_dispatch_enabled: bool = False,
):
    """Build the actual six-service graph on durable, organization-bound repositories.

    Providers are explicit because their authoritative source and business rules
    are separately injected. No synthetic repository or provider is selected by
    this factory.
    """
    from .runtime import build_scoped_business_operations

    ctx = require_context(context)
    if client is None:
        from .supabase_factory import create_persistent_supabase_client
        client = create_persistent_supabase_client()
    repo = PersistentBusinessRepository(client=client, context=ctx)
    assignments = ContextBoundSupabaseAssignmentRepository(client, ctx)
    templates = TemplateService(repo, knowledge_provider, opportunity_provider,
                                team_provider, context=ctx)
    communication = CommunicationService(
        repo, assignments, opportunity_provider, platform_capability_provider,
        templates, team_provider, delivery_adapters, context=ctx,
        external_dispatch_enabled=external_dispatch_enabled,
    )
    follow_up = FollowUpService(
        repo, communication, opportunity_provider, delivery_adapters,
        context=ctx, recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )
    assignment = AssignmentService(
        assignments, team_provider, opportunity_provider, context=ctx,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )
    deal = DealService(
        repo, opportunity_provider, team_provider, context=ctx,
        assignment_repository=assignments, recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )
    proposal = ProposalService(
        repo, deal, context=ctx, pricing_capability_resolver=pricing_capability_resolver,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
    )
    operations = build_scoped_business_operations(context=ctx, factories={
        "assignment": lambda _ctx: assignment,
        "communication": lambda _ctx: communication,
        "follow_up": lambda _ctx: follow_up,
        "template": lambda _ctx: templates,
        "deal": lambda _ctx: deal,
        "proposal": lambda _ctx: proposal,
    })
    if not getattr(repo, "is_persistent", False) or not getattr(assignments, "is_persistent", False):
        raise RuntimeError("Persistent business repositories are required; memory fallback is disabled.")
    return operations


def build_configured_persistent_business_operations(
    *, client: Any, context: TrustedBusinessContext,
):
    """Build the production service graph from reviewed Supabase sources.

    This constructor wires durable, organization-bound providers. Email delivery
    is supplied only when Resend is explicitly configured; a second feature gate
    remains required before the communication service will dispatch anything.
    """
    ctx = require_context(context)
    directory = SupabaseBusinessDirectory(client)
    opportunity_repository = TrustedSupabaseOpportunityRepository(client, ctx)
    opportunity_source = SupabaseQualifiedOpportunitySource(opportunity_repository, ctx)
    team_provider = ContextualTeamProvider(
        context=ctx, membership_directory=directory,
        eligibility_directory=directory, workload_directory=directory,
    )
    opportunity_provider = ContextualQualifiedOpportunityProvider(
        context=ctx, association_reader=opportunity_source,
        details_reader=opportunity_source,
    )
    knowledge_provider = KnowledgeBaseKnowledgeProvider(KnowledgeRepository(client), ctx)
    from ..platforms.registry import build_default_platform_registry
    platform_capability_provider = PlatformRegistryCapabilityProvider(build_default_platform_registry())
    notification_adapter = ContextBoundSupabaseNotifications(client, ctx)
    recipient_resolver = NotificationRecipientResolver(notification_adapter)

    def notification_dispatcher(**kwargs: Any):
        return dispatch_resolved_notification(
            resolver=recipient_resolver, dispatcher=notification_adapter, **kwargs
        )

    pricing_capability_resolver = SupabasePricingCapabilityResolver(client, ctx)
    delivery_adapters = configured_email_delivery_adapters()
    external_dispatch_enabled = (
        os.getenv("EXTERNAL_EMAIL_DISPATCH_ENABLED", "false").strip().casefold() == "true"
        and CommunicationChannel.EMAIL in delivery_adapters
    )
    return build_persistent_business_operations(
        client=client, context=ctx,
        team_provider=team_provider,
        opportunity_provider=opportunity_provider,
        knowledge_provider=knowledge_provider,
        platform_capability_provider=platform_capability_provider,
        recipient_resolver=recipient_resolver,
        notification_dispatcher=notification_dispatcher,
        pricing_capability_resolver=pricing_capability_resolver,
        delivery_adapters=delivery_adapters,
        external_dispatch_enabled=external_dispatch_enabled,
    )
