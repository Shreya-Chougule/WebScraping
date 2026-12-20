"""Tenant-safe recipient resolution for Business Operations events.

The legacy notifications table has no verified organization ownership contract,
so this resolver intentionally requires an injected tenant-scoped directory and
dispatcher. It never broadcasts or infers pricing review authority from a role.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

from .authorization import require_context
from .context import TrustedBusinessContext


class NotificationRecipientUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class NotificationRecipient:
    user_id: str
    organization_id: str
    status: str
    role: str
    team_ids: frozenset[str]
    capabilities: frozenset[str]


class NotificationRecipientDirectory(Protocol):
    def get_recipient(self, organization_id: str, user_id: str) -> Mapping[str, Any] | None: ...
    def list_recipients(self, organization_id: str) -> Sequence[Mapping[str, Any]]: ...


class TenantNotificationDispatcher(Protocol):
    def create_notification(self, *, organization_id: str, recipient_user_id: str,
                            title: str, message: str, notif_type: str,
                            link: str | None = None,
                            idempotency_key: str | None = None,
                            event_kind: str | None = None) -> None: ...


class NotificationRecipientResolver:
    """Resolve active, same-organization recipients under an explicit event rule."""

    def __init__(self, directory: NotificationRecipientDirectory) -> None:
        if directory is None:
            raise NotificationRecipientUnavailable("Recipient directory is unavailable.")
        self._directory = directory

    def resolve(
        self,
        *,
        context: TrustedBusinessContext,
        event_kind: str,
        requested_user_ids: Sequence[str] = (),
        team_id: str | None = None,
    ) -> tuple[NotificationRecipient, ...]:
        ctx = require_context(context)
        if team_id is not None and not ctx.can_access_team(team_id):
            raise PermissionError("Notification event is outside verified team scope.")
        if event_kind == "pricing_approval":
            rows = self._directory.list_recipients(ctx.organization_id)
            requested_user_ids = tuple(
                str(row.get("user_id", "")) for row in rows
                if "pricing_approval_review" in (row.get("capabilities") or ())
            )
        elif event_kind == "qualification_review":
            rows = self._directory.list_recipients(ctx.organization_id)
            requested_user_ids = tuple(
                str(row.get("user_id", "")) for row in rows
                if row.get("organization_id") == ctx.organization_id
                and row.get("status") == "active"
                and str(row.get("role", "")).strip().lower() == "admin"
            )
        elif event_kind == "assignment_queue":
            rows = self._directory.list_recipients(ctx.organization_id)
            requested_user_ids = tuple(
                str(row.get("user_id", "")) for row in rows
                if "assignment_queue_review" in (row.get("capabilities") or ())
            )
        elif event_kind == "chat_escalation":
            rows = self._directory.list_recipients(ctx.organization_id)
            requested_user_ids = tuple(
                str(row.get("user_id", "")) for row in rows
                if str(row.get("role", "")).strip().lower() == "admin"
                and "escalation_recipient" in (row.get("capabilities") or ())
            )
        elif event_kind not in {
            "assignment", "reassignment", "follow_up", "escalation",
            "deal_update", "chat_escalation", "qualification_review", "workflow_summary",
        }:
            raise ValueError("Unsupported notification event kind.")

        required_capability = {
            "assignment": "assignment_recipient",
            "reassignment": "assignment_recipient",
            "follow_up": "follow_up_recipient",
            "escalation": "escalation_recipient",
            "chat_escalation": "escalation_recipient",
            "deal_update": "deal_update_recipient",
        }.get(event_kind)

        resolved: dict[str, NotificationRecipient] = {}
        for user_id in requested_user_ids:
            if not isinstance(user_id, str) or not user_id.strip() or user_id in resolved:
                continue
            row = self._directory.get_recipient(ctx.organization_id, user_id)
            if row is None:
                continue
            if row.get("organization_id") != ctx.organization_id or row.get("user_id") != user_id or row.get("status") != "active":
                continue
            if event_kind == "chat_escalation" and str(row.get("role", "")).strip().lower() != "admin":
                continue
            raw_teams = row.get("team_ids") or ()
            if not isinstance(raw_teams, (tuple, list, set, frozenset)):
                raise NotificationRecipientUnavailable("Recipient team membership is malformed.")
            teams = frozenset(str(value) for value in raw_teams)
            if team_id is not None and team_id not in teams:
                continue
            if event_kind in {"assignment_queue", "pricing_approval"}:
                required = "pricing_approval_review" if event_kind == "pricing_approval" else "assignment_queue_review"
                if required not in frozenset(row.get("capabilities") or ()):
                    continue
            elif required_capability and required_capability not in frozenset(row.get("capabilities") or ()):
                continue
            resolved[user_id] = NotificationRecipient(
                user_id=user_id,
                organization_id=ctx.organization_id,
                status="active",
                role=str(row.get("role", "")),
                team_ids=teams,
                capabilities=frozenset(row.get("capabilities") or ()),
            )
        return tuple(resolved.values())

    def authorized_escalation_targets(
        self, *, context: TrustedBusinessContext, recipient_role: str | None = None,
    ) -> tuple[NotificationRecipient, ...]:
        """Return active same-organization recipients
        with the explicit escalation capability. This is selection metadata;
        the persistence RPC independently rechecks the capability.
        """
        ctx = require_context(context)
        allowed_roles = {"admin", "team_manager", "employee"}
        if recipient_role is not None and recipient_role not in allowed_roles:
            raise ValueError("Unsupported escalation recipient role.")
        rows = self._directory.list_recipients(ctx.organization_id)
        requested = []
        for row in rows:
            role = str(row.get("role", "")).strip().lower()
            if (row.get("organization_id") != ctx.organization_id
                    or row.get("status") != "active"
                    or role not in allowed_roles
                    or (recipient_role is not None and role != recipient_role)
                    or "escalation_recipient" not in (row.get("capabilities") or ())):
                continue
            team_values = row.get("team_ids") or ()
            if not isinstance(team_values, (tuple, list, set, frozenset)):
                raise NotificationRecipientUnavailable("Recipient team membership is malformed.")
            teams = frozenset(str(value) for value in team_values)
            if ctx.role == "team_manager" and not (teams & ctx.team_ids):
                continue
            user_id = row.get("user_id")
            if isinstance(user_id, str) and user_id:
                requested.append(user_id)
        resolved = self.resolve(context=ctx, event_kind="escalation", requested_user_ids=requested)
        return tuple(sorted(resolved, key=lambda item: (
            0 if item.role.strip().lower() == "admin" else
            1 if item.role.strip().lower() == "team_manager" else 2, item.user_id,
        ))) if recipient_role is None else tuple(
            item for item in resolved if item.role.strip().lower() == recipient_role
        )


def dispatch_resolved_notification(
    *,
    resolver: NotificationRecipientResolver,
    dispatcher: TenantNotificationDispatcher,
    context: TrustedBusinessContext,
    event_kind: str,
    requested_user_ids: Sequence[str],
    title: str,
    message: str,
    notif_type: str,
    link: str | None = None,
    team_id: str | None = None,
    idempotency_key: str | None = None,
) -> tuple[str, ...]:
    if dispatcher is None:
        raise NotificationRecipientUnavailable("Tenant-scoped notification storage is unavailable.")
    ctx = require_context(context)
    recipients = resolver.resolve(
        context=ctx, event_kind=event_kind,
        requested_user_ids=requested_user_ids, team_id=team_id,
    )
    for recipient in recipients:
        dispatcher.create_notification(
            organization_id=ctx.organization_id,
            recipient_user_id=recipient.user_id,
            title=title,
            message=message,
            notif_type=notif_type,
            link=link,
            idempotency_key=idempotency_key,
            event_kind=event_kind,
        )
    return tuple(recipient.user_id for recipient in recipients)
