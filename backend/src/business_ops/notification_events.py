"""
Notification event contracts for business operations.

Bridges Member 4 business events (assignment, follow-up, escalation) to
the Member 1 notification system in notifications.py.

Design:
- All notification creation is best-effort (safe_notify pattern).
- Notifications are tenant-scoped via user_id.
- An in-memory fallback is used when Supabase is unavailable.
- Do not block business operations on notification failures.
- Read is not acknowledgement or resolution.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from .context import TrustedBusinessContext
from .notification_recipients import (
    NotificationRecipientResolver,
    TenantNotificationDispatcher,
    dispatch_resolved_notification,
)

logger = logging.getLogger("scrapescout.business_ops.notifications")

# Notification type strings aligned with the existing notification schema.
NOTIF_INFO = "info"
NOTIF_SUCCESS = "success"
NOTIF_WARNING = "warning"
NOTIF_HIGH = "high_priority"


def _safe_notify(
    *,
    title: str,
    message: str,
    notif_type: str = NOTIF_INFO,
    user_id: Optional[str] = None,
    link: Optional[str] = None,
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
    event_kind: Optional[str] = None,
    team_id: Optional[str] = None,
) -> None:
    """
    Fire-and-forget notification that never raises.
    Uses provided notify_fn if supplied, otherwise falls back to the
    global safe_notify from notifications.py.
    """
    if context is None or recipient_resolver is None or event_kind is None:
        # Legacy notification storage has no tenant ownership contract. A user
        # ID by itself is insufficient evidence of active same-org membership.
        logger.info("Business-ops notification skipped without verified recipient resolution.")
        return
    if notify_fn is None:
        logger.info("Business-ops notification skipped without tenant-scoped persistence.")
        return
    try:
        dispatch_resolved_notification(
            resolver=recipient_resolver,
            dispatcher=notify_fn,  # type: ignore[arg-type]
            context=context,
            event_kind=event_kind,
            requested_user_ids=(user_id,) if user_id else (),
            title=title,
            message=message,
            notif_type=notif_type,
            link=link,
            team_id=team_id,
        )
    except Exception as exc:
        logger.warning("Business-ops notification was safely suppressed: %s", type(exc).__name__)


# ============================================================
# ASSIGNMENT EVENTS
# ============================================================


def notify_assignment_created(
    *,
    project_id: str,
    project_title: str,
    assigned_to_id: Optional[str],
    assigned_by_id: Optional[str],
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
    team_id: Optional[str] = None,
) -> None:
    """Notify the assignee when they receive a new opportunity assignment."""
    if not assigned_to_id:
        return
    _safe_notify(
        title="New Opportunity Assigned",
        message=f"You have been assigned opportunity '{project_title}' (ref: {project_id}).",
        notif_type=NOTIF_INFO,
        user_id=assigned_to_id,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="assignment",
        team_id=team_id,
    )


def notify_assignment_reassigned(
    *,
    project_id: str,
    project_title: str,
    new_assignee_id: Optional[str],
    old_assignee_id: Optional[str],
    actor_id: Optional[str],
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
    team_id: Optional[str] = None,
) -> None:
    """Notify both old and new assignees on reassignment."""
    if new_assignee_id:
        _safe_notify(
            title="Opportunity Reassigned to You",
            message=(
                f"Opportunity '{project_title}' (ref: {project_id}) "
                "has been reassigned to you."
            ),
            notif_type=NOTIF_INFO,
            user_id=new_assignee_id,
            notify_fn=notify_fn,
            client=client,
            context=context,
            recipient_resolver=recipient_resolver,
            event_kind="reassignment",
            team_id=team_id,
        )
    if old_assignee_id and old_assignee_id != new_assignee_id:
        _safe_notify(
            title="Opportunity Reassigned",
            message=(
                f"Opportunity '{project_title}' (ref: {project_id}) "
                "has been reassigned away from you."
            ),
            notif_type=NOTIF_WARNING,
            user_id=old_assignee_id,
            notify_fn=notify_fn,
            client=client,
            context=context,
            recipient_resolver=recipient_resolver,
            event_kind="reassignment",
            team_id=team_id,
        )


def notify_assignment_queued(
    *,
    project_id: str,
    project_title: str,
    actor_id: Optional[str] = None,
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
    team_id: Optional[str] = None,
) -> None:
    """Do not broadcast queue events through the tenantless legacy table.

    Queue recipients must first be resolved from active organization
    membership and delivered through a tenant-scoped notification contract.
    """
    _safe_notify(
        title="Opportunity Queued",
        message=(
            f"Opportunity '{project_title}' (ref: {project_id}) "
            "has been added to the shared assignment queue."
        ),
        notif_type=NOTIF_WARNING,
        user_id=None,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="assignment_queue",
        team_id=team_id,
    )


# ============================================================
# FOLLOW-UP AND REMINDER EVENTS
# ============================================================


def notify_follow_up_due(
    *,
    project_id: str,
    contact_name: str,
    responsible_user_id: Optional[str],
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
) -> None:
    """Internal reminder: a client follow-up is now due."""
    _safe_notify(
        title="Follow-up Due",
        message=f"A follow-up with '{contact_name}' for opportunity {project_id} is now due.",
        notif_type=NOTIF_HIGH,
        user_id=responsible_user_id,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="follow_up",
    )


def notify_follow_up_failed(
    *,
    project_id: str,
    contact_name: str,
    responsible_user_id: Optional[str],
    error_detail: Optional[str] = None,
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
) -> None:
    """Internal reminder: a follow-up delivery failed."""
    _safe_notify(
        title="Follow-up Delivery Failed",
        message=(
            f"Follow-up with '{contact_name}' for opportunity {project_id} failed. "
            f"{error_detail or 'Manual follow-up may be required.'}"
        ),
        notif_type=NOTIF_HIGH,
        user_id=responsible_user_id,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="follow_up",
    )


# ============================================================
# ESCALATION EVENTS
# ============================================================


def notify_escalation_created(
    *,
    escalation_id: str,
    reason: str,
    project_id: Optional[str],
    responsible_user_id: Optional[str],
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
    team_id: Optional[str] = None,
) -> None:
    """Alert when a new escalation is created."""
    _safe_notify(
        title="New Escalation",
        message=(
            f"Escalation created: {reason}."
            + (f" (opportunity: {project_id})" if project_id else "")
        ),
        notif_type=NOTIF_HIGH,
        user_id=responsible_user_id,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="escalation",
        team_id=team_id,
    )


# ============================================================
# DEAL AND PROPOSAL EVENTS
# ============================================================


def notify_deal_created(
    *,
    deal_id: str,
    deal_title: str,
    owner_user_id: Optional[str],
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
) -> None:
    """Notify the deal owner when a new deal is created."""
    if not owner_user_id:
        return
    _safe_notify(
        title="Deal Created",
        message=f"A new deal '{deal_title}' has been created and assigned to you.",
        notif_type=NOTIF_SUCCESS,
        user_id=owner_user_id,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="deal_update",
    )


def notify_deal_closed(
    *,
    deal_id: str,
    deal_title: str,
    outcome: str,  # "won" or "lost"
    owner_user_id: Optional[str],
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
) -> None:
    """Notify on explicit deal close (Won or Lost)."""
    notif_type = NOTIF_SUCCESS if outcome == "won" else NOTIF_WARNING
    _safe_notify(
        title=f"Deal {'Won' if outcome == 'won' else 'Lost'}",
        message=f"Deal '{deal_title}' has been marked as {outcome.upper()}.",
        notif_type=notif_type,
        user_id=owner_user_id,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="deal_update",
    )


def notify_pricing_approval_required(
    *,
    proposal_id: str,
    deal_title: str,
    actor_user_id: Optional[str] = None,
    notify_fn: Optional[Callable[..., Any]] = None,
    client: Any = None,
    context: Optional[TrustedBusinessContext] = None,
    recipient_resolver: Optional[NotificationRecipientResolver] = None,
) -> None:
    """Fail closed until active same-organization Admins can be resolved."""
    _safe_notify(
        title="Pricing Approval Required",
        message=(
            f"Proposal for deal '{deal_title}' requires human approval of pricing "
            f"(proposal: {proposal_id})."
        ),
        notif_type=NOTIF_HIGH,
        notify_fn=notify_fn,
        client=client,
        context=context,
        recipient_resolver=recipient_resolver,
        event_kind="pricing_approval",
    )
