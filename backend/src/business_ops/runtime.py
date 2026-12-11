"""Request-scoped Business Operations service wiring with tenant assertions.

The production router remains unavailable. This factory is the required wiring
boundary for future activation and rejects process-global or tenantless services.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .authorization import BusinessAuthorizationError, require_context
from .context import TrustedBusinessContext


class BusinessOperationsUnavailable(RuntimeError):
    """Required persistence or tenant-scoped service wiring is unavailable."""


@dataclass(frozen=True)
class ScopedBusinessOperations:
    context: TrustedBusinessContext
    services: Mapping[str, Any]

    def service(self, name: str) -> Any:
        service = self.services.get(name)
        if service is None:
            raise BusinessOperationsUnavailable("The requested service is unavailable.")
        _assert_service(service, self.context)
        return service


def build_scoped_business_operations(
    *,
    context: TrustedBusinessContext,
    factories: Mapping[str, Callable[[TrustedBusinessContext], Any]],
) -> ScopedBusinessOperations:
    """Build a complete request-local service set; never reuse global instances."""
    ctx = require_context(context)
    core = {"assignment", "communication", "follow_up", "template"}
    complete = core | {"deal", "proposal"}
    requested = set(factories)
    if requested not in (core, complete):
        raise BusinessOperationsUnavailable("A complete authorized service group is required.")
    services: dict[str, Any] = {}
    for name in sorted(requested):
        factory = factories[name]
        if not callable(factory):
            raise BusinessOperationsUnavailable("A tenant-scoped service factory is invalid.")
        service = factory(ctx)
        _assert_service(service, ctx)
        services[name] = service

    communication_repo = getattr(services["communication"], "repository", None)
    follow_up_repo = getattr(services["follow_up"], "repository", None)
    if communication_repo is None or follow_up_repo is not communication_repo:
        raise BusinessOperationsUnavailable(
            "Communication and follow-up services must share the same scoped repository."
        )
    communication = services["communication"]
    follow_up = services["follow_up"]
    if getattr(follow_up, "communication_service", None) is not communication:
        raise BusinessOperationsUnavailable(
            "Follow-up execution and communication must share one request-scoped service."
        )
    bind_follow_up = getattr(communication, "bind_follow_up_service", None)
    if callable(bind_follow_up):
        bind_follow_up(follow_up)
    if requested == complete:
        assignment = services["assignment"]
        template = services["template"]
        deal = services["deal"]
        proposal = services["proposal"]
        repository = getattr(communication, "repository", None)
        if any(getattr(service, "repository", None) is not repository for service in (follow_up, template, deal, proposal)):
            raise BusinessOperationsUnavailable(
                "Communication, follow-up, template, deal, and proposal services must share one tenant-scoped repository."
            )
        assignment_repository = getattr(assignment, "repository", None)
        if (
            getattr(communication, "assignment_repository", None) is not assignment_repository
            or getattr(deal, "assignment_repository", None) is not assignment_repository
        ):
            raise BusinessOperationsUnavailable(
                "Assignment, communication, and deal services must share the same scoped assignment repository."
            )
        if getattr(proposal, "deal_service", None) is not deal:
            raise BusinessOperationsUnavailable(
                "ProposalService must use the DealService from this request-scoped runtime."
            )
        if getattr(proposal, "pricing_capability_resolver", None) is None:
            raise BusinessOperationsUnavailable(
                "An explicit pricing-review capability resolver is required for the complete runtime."
            )
        notification_services = (assignment, follow_up, deal, proposal)
        resolver = getattr(assignment, "recipient_resolver", None)
        dispatcher = getattr(assignment, "notification_dispatcher", None)
        if resolver is None or dispatcher is None:
            raise BusinessOperationsUnavailable(
                "A tenant-scoped notification resolver and dispatcher are required for the complete runtime."
            )
        if any(
            getattr(service, "recipient_resolver", None) is not resolver
            or getattr(service, "notification_dispatcher", None) is not dispatcher
            for service in notification_services
        ):
            raise BusinessOperationsUnavailable(
                "All notification-producing services must share the same scoped resolver and dispatcher."
            )
    return ScopedBusinessOperations(context=ctx, services=services)


def _assert_bound(resource: Any, organization_id: str) -> None:
    if resource is None:
        raise BusinessOperationsUnavailable("A tenant-scoped resource is unavailable.")
    bound = getattr(resource, "bound_organization_id", None)
    if bound is None:
        bound = getattr(resource, "organization_id", None)
    if bound != organization_id:
        raise BusinessOperationsUnavailable(
            "Service or repository is not bound to the verified organization."
        )
    repository = getattr(resource, "repository", None)
    if repository is not None and repository is not resource:
        _assert_bound(repository, organization_id)


def _assert_service(service: Any, context: TrustedBusinessContext) -> None:
    if getattr(service, "context", None) != context:
        raise BusinessOperationsUnavailable(
            "Service is not bound to the exact verified actor and membership context."
        )
    _assert_bound(service, context.organization_id)
    for name, dependency in vars(service).items():
        if dependency is None:
            continue
        if name.endswith("_repository") or name == "repository":
            _assert_bound(dependency, context.organization_id)
        elif name.endswith("_provider"):
            # Platform capability metadata is a global, read-only registry and
            # contains no tenant or actor data. All data-bearing providers must
            # remain bound to the exact request context or tenant.
            if name == "platform_capability_provider":
                continue
            dependency_context = getattr(dependency, "context", None)
            bound_org = getattr(dependency, "bound_organization_id", None)
            if dependency_context != context and bound_org != context.organization_id:
                raise BusinessOperationsUnavailable(
                    "Provider is not bound to the verified actor or organization."
                )
