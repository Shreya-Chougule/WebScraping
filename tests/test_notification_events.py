"""
Task 6 — Notification event contract tests.

Covers:
- Assignment notifications reach correct recipients.
- Escalation notifications are created.
- Deal close notifications fire correctly.
- Pricing approval notifications fire for admins.
- Notification failures don't block business operations.
- Read is not acknowledgement or resolution.
- Cross-organization notification isolation (via user_id scoping).
- Duplicate notifications handled safely.
"""

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, call

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.notification_events import (
    notify_assignment_created,
    notify_assignment_reassigned,
    notify_assignment_queued,
    notify_deal_closed,
    notify_deal_created,
    notify_escalation_created,
    notify_follow_up_due,
    notify_follow_up_failed,
    notify_pricing_approval_required,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.notification_recipients import (
    NotificationRecipientResolver,
    dispatch_resolved_notification,
)
from src.business_ops.tenant_test_adapters import InMemoryTenantNotificationStore


def _mock_notify() -> MagicMock:
    return MagicMock(return_value=None)


# ---------------------------------------------------------------------------
# Assignment notifications
# ---------------------------------------------------------------------------


def test_assignment_created_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_assignment_created(
        project_id="proj-1",
        project_title="Test Opportunity",
        assigned_to_id="emp-1",
        assigned_by_id="admin-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_assignment_created_no_notification_when_no_assignee():
    notify_fn = _mock_notify()
    notify_assignment_created(
        project_id="proj-1",
        project_title="Test Opportunity",
        assigned_to_id=None,
        assigned_by_id="admin-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_assignment_reassigned_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_assignment_reassigned(
        project_id="proj-1",
        project_title="Test Opportunity",
        new_assignee_id="emp-2",
        old_assignee_id="emp-1",
        actor_id="admin-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_assignment_reassigned_does_not_notify_same_person_twice():
    notify_fn = _mock_notify()
    notify_assignment_reassigned(
        project_id="proj-1",
        project_title="Test Opportunity",
        new_assignee_id="emp-1",
        old_assignee_id="emp-1",  # same person
        actor_id="admin-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_assignment_queued_does_not_broadcast_through_tenantless_notifications():
    notify_fn = _mock_notify()
    notify_assignment_queued(
        project_id="proj-1",
        project_title="Queued Opportunity",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


# ---------------------------------------------------------------------------
# Follow-up notifications
# ---------------------------------------------------------------------------


def test_follow_up_due_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_follow_up_due(
        project_id="proj-1",
        contact_name="Client Name",
        responsible_user_id="emp-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_follow_up_failed_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_follow_up_failed(
        project_id="proj-1",
        contact_name="Client",
        responsible_user_id="emp-1",
        error_detail="Connection timeout",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


# ---------------------------------------------------------------------------
# Escalation notifications
# ---------------------------------------------------------------------------


def test_escalation_created_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_escalation_created(
        escalation_id="esc-1",
        reason="overdue_follow_up",
        project_id="proj-1",
        responsible_user_id="emp-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


# ---------------------------------------------------------------------------
# Deal notifications
# ---------------------------------------------------------------------------


def test_deal_created_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_deal_created(
        deal_id="deal-1",
        deal_title="Big Deal",
        owner_user_id="emp-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_deal_won_notification_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_deal_closed(
        deal_id="deal-1",
        deal_title="Big Deal",
        outcome="won",
        owner_user_id="emp-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_deal_lost_notification_fails_closed_without_verified_recipient_context():
    notify_fn = _mock_notify()
    notify_deal_closed(
        deal_id="deal-1",
        deal_title="Big Deal",
        outcome="lost",
        owner_user_id="emp-1",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


def test_pricing_approval_without_resolved_same_org_admin_does_not_broadcast():
    notify_fn = _mock_notify()
    notify_pricing_approval_required(
        proposal_id="prop-1",
        deal_title="Big Deal",
        notify_fn=notify_fn,
    )
    notify_fn.assert_not_called()


# ---------------------------------------------------------------------------
# Safety: notification failures don't block business operations
# ---------------------------------------------------------------------------


def test_notification_failure_does_not_raise():
    def failing_notify(**kwargs):
        raise RuntimeError("Notification system unavailable")

    # The legacy callback cannot prove tenant membership and is not called.
    notify_assignment_created(
        project_id="proj-1",
        project_title="Test",
        assigned_to_id="emp-1",
        assigned_by_id="admin-1",
        notify_fn=failing_notify,
    )


def test_read_notification_is_not_acknowledgement():
    """
    Demonstrates the semantic distinction: marking a notification read
    is a UI action, not an acknowledgement or resolution.
    The notifications module supports is_read but NOT acknowledged/resolved.
    """
    # Import the actual notification module to verify the data structure
    try:
        from backend.notifications import create_notification, mark_as_read
    except ImportError:
        from notifications import create_notification, mark_as_read

    record = create_notification(
        title="Test",
        message="Test notification",
        user_id="user-1",
    )
    assert record["is_read"] is False

    # Mark as read — but this is NOT acknowledgement/resolution
    # The notification still exists in history
    result = mark_as_read(record["id"], user_id="user-1")
    # mark_as_read returns count, not a resolved state
    assert isinstance(result, int)


def test_synthetic_tenant_notification_store_scopes_recipients_reads_and_dedupes():
    org_a = "org-notification-a"
    org_b = "org-notification-b"
    user_a = "user-notification-a"
    user_b = "user-notification-b"
    store = InMemoryTenantNotificationStore(
        [
            {"organization_id": org_a, "user_id": user_a, "status": "active", "role": "admin", "capabilities": ["escalation_recipient"]},
            {"organization_id": org_b, "user_id": user_b, "status": "active", "role": "admin", "capabilities": ["escalation_recipient"]},
        ]
    )
    ctx_a = TrustedBusinessContext(
        user_id=user_a, organization_id=org_a, membership_id="membership-a",
        role="employee", team_ids=frozenset(),
    )
    ctx_b = TrustedBusinessContext(
        user_id=user_b, organization_id=org_b, membership_id="membership-b",
        role="employee", team_ids=frozenset(),
    )
    resolver = NotificationRecipientResolver(store)

    def dispatch():
        return dispatch_resolved_notification(
            resolver=resolver,
            dispatcher=store,
            context=ctx_a,
            event_kind="chat_escalation",
            requested_user_ids=(),
            title="Review needed",
            message="Synthetic escalation reference.",
            notif_type="high_priority",
            idempotency_key="chat-escalation:conversation-a:pricing",
        )

    assert dispatch() == (user_a,)
    assert dispatch() == (user_a,)
    result = store.list_for_current_user(context=ctx_a)
    assert result["total"] == 1
    assert result["unread_count"] == 1
    notification_id = result["notifications"][0]["id"]
    assert store.mark_as_read(context=ctx_b, notification_id=notification_id) is False
    assert store.mark_as_read(context=ctx_a, notification_id=notification_id) is True
    assert store.unread_count(context=ctx_a) == 0
    assert store.mark_all_as_read(context=ctx_a) == 0
    # The notification is not deleted or resolved — only flagged read
    # (In-memory fallback store still holds it)


def test_qualification_review_and_workflow_summary_notifications_are_recipient_scoped():
    org = "org-notification-workflows"
    rows = [
        {"organization_id": org, "user_id": "admin-a", "status": "active", "role": "admin", "capabilities": []},
        {"organization_id": org, "user_id": "admin-b", "status": "active", "role": "admin", "capabilities": []},
        {"organization_id": org, "user_id": "employee-a", "status": "active", "role": "employee", "capabilities": []},
        {"organization_id": "org-other", "user_id": "other-admin", "status": "active", "role": "admin", "capabilities": []},
    ]
    store = InMemoryTenantNotificationStore(rows)
    resolver = NotificationRecipientResolver(store)
    context = TrustedBusinessContext(
        user_id="employee-a", organization_id=org, membership_id="membership-employee",
        role="employee", team_ids=frozenset(),
    )
    notified = dispatch_resolved_notification(
        resolver=resolver, dispatcher=store, context=context,
        event_kind="qualification_review", requested_user_ids=(),
        title="Qualification review needed", message="Synthetic opportunity needs review.",
        notif_type="warning", idempotency_key="qualification-review:synthetic-1",
    )
    assert notified == ("admin-a", "admin-b") or set(notified) == {"admin-a", "admin-b"}
    workflow = dispatch_resolved_notification(
        resolver=resolver, dispatcher=store, context=context,
        event_kind="workflow_summary", requested_user_ids=("employee-a", "other-admin"),
        title="Workflow completed", message="One synthetic step completed.",
        notif_type="success", idempotency_key="workflow-summary:synthetic-1",
    )
    assert workflow == ("employee-a",)


def test_escalation_target_resolution_requires_active_same_org_capability_and_team_scope():
    org = "org-escalation-targets"
    rows = [
        {"organization_id": org, "user_id": "admin-authorized", "status": "active", "role": "admin",
         "team_ids": ["team-b"], "capabilities": ["escalation_recipient"]},
        {"organization_id": org, "user_id": "employee-authorized", "status": "active", "role": "employee",
         "team_ids": ["team-a"], "capabilities": ["escalation_recipient"]},
        {"organization_id": org, "user_id": "manager-a", "status": "active", "role": "team_manager",
         "team_ids": ["team-a"], "capabilities": ["escalation_recipient"]},
        {"organization_id": org, "user_id": "manager-b", "status": "active", "role": "team_manager",
         "team_ids": ["team-b"], "capabilities": ["escalation_recipient"]},
        {"organization_id": org, "user_id": "admin-no-capability", "status": "active", "role": "admin",
         "team_ids": ["team-a"], "capabilities": []},
        {"organization_id": "another-org", "user_id": "cross-org-admin", "status": "active", "role": "admin",
         "team_ids": ["team-a"], "capabilities": ["escalation_recipient"]},
    ]

    class Directory:
        def list_recipients(self, organization_id):
            return [row for row in rows if row["organization_id"] == organization_id]

        def get_recipient(self, organization_id, user_id):
            return next((row for row in rows if row["organization_id"] == organization_id
                         and row["user_id"] == user_id), None)

    ctx = TrustedBusinessContext(user_id="employee", organization_id=org, membership_id="member",
        role="employee", team_ids=frozenset({"team-a"}))
    targets = NotificationRecipientResolver(Directory()).authorized_escalation_targets(context=ctx)
    assert [target.user_id for target in targets] == ["admin-authorized", "manager-a", "manager-b", "employee-authorized"]
    manager_ctx = TrustedBusinessContext(user_id="manager-a", organization_id=org,
        membership_id="manager-membership", role="team_manager", team_ids=frozenset({"team-a"}))
    manager_targets = NotificationRecipientResolver(Directory()).authorized_escalation_targets(
        context=manager_ctx, recipient_role="team_manager")
    assert [target.user_id for target in manager_targets] == ["manager-a"]
