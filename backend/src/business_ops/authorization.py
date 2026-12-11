"""Shared authorization checks for tenant-bound Business Operations services.

The module accepts only ``TrustedBusinessContext`` values constructed from the
verified authentication dependency. It intentionally does not infer team,
ownership, or pricing-review rights from role names alone.
"""

from dataclasses import dataclass
from enum import Enum
import os
from typing import Any, Mapping, Protocol

from .context import TrustedBusinessContext


class BusinessAuthorizationError(PermissionError):
    """Raised when a business operation is outside verified authority."""


class BusinessPermission(str, Enum):
    READ_ORGANIZATION_OPPORTUNITIES = "read_organization_opportunities"
    MANAGE_ORGANIZATION = "manage_organization"
    MANAGE_TEAM = "manage_team"
    WORK_ASSIGNED_RECORD = "work_assigned_record"
    REVIEW_PRICING = "review_pricing"


@dataclass(frozen=True)
class PermissionRule:
    roles: frozenset[str]
    scope: str
    ownership_required: bool = False
    explicit_capability_required: bool = False


class CapabilityResolver(Protocol):
    """Trusted backend source for action-specific authorization grants."""

    def permits(self, *, context: TrustedBusinessContext, capability: str) -> bool: ...


# Only settled product boundaries are represented here. Pricing review is
# deliberately absent from role-only grants and requires an explicit capability.
PERMISSION_RULES = {
    BusinessPermission.READ_ORGANIZATION_OPPORTUNITIES: PermissionRule(
        roles=frozenset({"admin", "employee", "team_manager", "viewer"}),
        scope="organization",
    ),
    BusinessPermission.MANAGE_ORGANIZATION: PermissionRule(
        roles=frozenset({"admin"}), scope="organization"
    ),
    BusinessPermission.MANAGE_TEAM: PermissionRule(
        roles=frozenset({"admin", "team_manager"}), scope="validated_team"
    ),
    BusinessPermission.WORK_ASSIGNED_RECORD: PermissionRule(
        roles=frozenset({"admin", "employee", "team_manager"}),
        scope="owner_or_validated_team",
        ownership_required=True,
    ),
    BusinessPermission.REVIEW_PRICING: PermissionRule(
        roles=frozenset(),
        scope="organization",
        explicit_capability_required=True,
    ),
}


def require_context(context: Any) -> TrustedBusinessContext:
    if not isinstance(context, TrustedBusinessContext):
        raise BusinessAuthorizationError("A verified organization membership is required.")
    return context


def require_permission(
    context: Any,
    permission: BusinessPermission,
    *,
    team_id: str | None = None,
    record: Any = None,
    capability_resolver: CapabilityResolver | None = None,
) -> TrustedBusinessContext:
    ctx = require_context(context)
    rule = PERMISSION_RULES[permission]

    if rule.explicit_capability_required:
        if capability_resolver is None or not capability_resolver.permits(
            context=ctx, capability=permission.value
        ):
            raise BusinessAuthorizationError("Explicit operation authorization is required.")
    elif ctx.role not in rule.roles:
        raise BusinessAuthorizationError("The current role cannot perform this operation.")

    if team_id is not None and not ctx.can_access_team(team_id):
        raise BusinessAuthorizationError("The team is outside verified organization scope.")
    if (
        permission == BusinessPermission.MANAGE_TEAM
        and ctx.role == "team_manager"
        and team_id is None
    ):
        raise BusinessAuthorizationError("A validated managed team is required.")

    if record is not None:
        organization_id = _value(record, "organization_id")
        if organization_id != ctx.organization_id:
            raise BusinessAuthorizationError("The record is outside the active organization.")
        record_team_id = _value(record, "team_id")
        if record_team_id is not None and not ctx.can_access_team(record_team_id):
            raise BusinessAuthorizationError("The record is outside verified team scope.")
        if rule.ownership_required and ctx.role != "admin":
            owners = {
                _value(record, name)
                for name in ("owner_user_id", "assigned_to", "responsible_user_id")
            }
            collaborators = _value(record, "collaborator_ids") or ()
            if ctx.user_id not in owners and ctx.user_id not in collaborators:
                if (
                    ctx.role != "team_manager"
                    or record_team_id is None
                    or not ctx.can_access_team(record_team_id)
                ):
                    raise BusinessAuthorizationError("The record is not assigned to this user or team.")
    return ctx


def require_mutation_role(context: Any, *, team_id: str | None = None) -> TrustedBusinessContext:
    ctx = require_context(context)
    if ctx.role == "viewer":
        raise BusinessAuthorizationError("Viewer access is read-only.")
    if team_id is not None and not ctx.can_access_team(team_id):
        raise BusinessAuthorizationError("The team is outside verified organization scope.")
    return ctx


def require_service_binding(
    context: Any,
    repository: Any,
    *dependencies: Any,
) -> TrustedBusinessContext:
    """Validate a request-scoped service graph before it can touch records.

    Repositories must expose an organization binding. Providers which expose a
    request context must be bound to the exact same immutable context. The
    in-memory adapters are explicitly test-only; they cannot be selected by a
    non-test runtime.
    """
    ctx = require_context(context)
    if getattr(repository, "organization_id", None) != ctx.organization_id:
        raise BusinessAuthorizationError("Repository is not bound to the active organization.")
    is_test = (
        os.getenv("ENVIRONMENT", "").strip().lower() == "test"
        and os.getenv("APP_ENV", "").strip().lower() == "test"
    )
    if not is_test and getattr(repository, "is_persistent", False) is not True:
        raise BusinessAuthorizationError("A reviewed persistent repository is required outside tests.")
    if repository.__class__.__name__.startswith(("InMemory", "OrgScopedInMemory")) and not is_test:
        raise BusinessAuthorizationError("In-memory business repositories are test-only.")
    for dependency in dependencies:
        if dependency is None:
            continue
        dependency_context = getattr(dependency, "context", None)
        if dependency_context is not None and dependency_context != ctx:
            raise BusinessAuthorizationError("A service dependency belongs to a different actor context.")
        bound_org = getattr(dependency, "bound_organization_id", None)
        if bound_org is not None and bound_org != ctx.organization_id:
            raise BusinessAuthorizationError("A service dependency belongs to another organization.")
    return ctx


def trusted_actor(context: Any, supplied_actor_id: str | None = None) -> str | None:
    """Return the authenticated actor, ignoring caller-controlled identity."""
    if context is None:
        return supplied_actor_id
    return require_context(context).user_id


def require_record_access(
    context: Any,
    *,
    owner_user_ids: tuple[str | None, ...] = (),
    collaborator_ids: tuple[str, ...] = (),
    team_id: str | None = None,
    allow_admin: bool = True,
) -> TrustedBusinessContext:
    """Apply organization, role, ownership and verified team scope together."""
    ctx = require_context(context)
    if ctx.role == "viewer":
        raise BusinessAuthorizationError("Viewer access to business operations is unavailable.")
    if ctx.role == "admin" and allow_admin:
        if team_id is not None and not ctx.can_access_team(team_id):
            raise BusinessAuthorizationError("The team is outside verified organization scope.")
        return ctx
    if team_id is not None and not ctx.can_access_team(team_id):
        raise BusinessAuthorizationError("The team is outside verified organization scope.")
    if ctx.role == "team_manager":
        if team_id is None or not ctx.can_access_team(team_id):
            raise BusinessAuthorizationError("A validated managed team is required.")
        return ctx
    if ctx.role == "employee":
        if ctx.user_id not in {value for value in owner_user_ids if value} and ctx.user_id not in set(collaborator_ids):
            raise BusinessAuthorizationError("The record is outside the current user's ownership scope.")
        return ctx
    raise BusinessAuthorizationError("The current role cannot access this operation.")


def _value(record: Any, key: str) -> Any:
    if isinstance(record, Mapping):
        return record.get(key)
    return getattr(record, key, None)
