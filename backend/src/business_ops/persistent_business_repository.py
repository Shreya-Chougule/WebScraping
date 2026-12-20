"""Organization-bound PostgREST repository for communication and commercial data.

All writes go through the reviewed SECURITY DEFINER RPCs. Reads always carry an
organization predicate and reject any response containing a foreign tenant row.
Operations without a candidate-schema RPC fail explicitly; they never fall
back to an in-memory repository.
"""
from __future__ import annotations

from datetime import date
import hashlib
import json
from typing import Any, Mapping, Optional

from .authorization import BusinessAuthorizationError, require_context
from .context import TrustedBusinessContext
from .models import (
    CommunicationChannel, ContactRecord, ConversationRecord, ConversationStatus,
    DeliveryStatus, DealRecord, DealStage, DealStatus, EscalationRecord,
    FollowUpRecord, FollowUpHistoryEntry, FollowUpAction, FollowUpStatus,
    AutomationSettings, OpportunityAutomationOverride, FollowUpConfig,
    InternalReminderRecord, MessageDirection,
    MessageKind, MessageRecord, MessageTemplateRecord, NegotiationRecord,
    PricingApprovalRecord, PricingApprovalStatus, PricingLineItemRecord,
    ProposalAuditRecord, ProposalMilestone, ProposalRecord, ProposalStatus, ProposalVersionRecord,
    CounterofferRecord, TemplateType,
)
from .persistent_contacts_templates import PersistentContactsTemplatesRepository
from .persistent_followups import PersistentFollowUpRPCAdapter


class PersistentBusinessRepository(PersistentContactsTemplatesRepository):
    # decide_business_counteroffer atomically updates the counteroffer,
    # negotiation state, and immutable proposal audit history.
    counteroffer_decisions_are_atomic = True
    counteroffer_creation_is_atomic = True
    proposal_revisions_are_atomic = True

    """Persistent repository slice shared by request-scoped business services."""

    def __init__(self, *, client: Any, context: TrustedBusinessContext) -> None:
        super().__init__(client=client, context=context)
        self.follow_up_rpcs = PersistentFollowUpRPCAdapter(
            client=client, bound_organization_id=self.organization_id)

    def _rows(self, table: str, *, filters: Mapping[str, Any], order: str = "created_at",
              desc: bool = True, limit: Optional[int] = None, offset: int = 0) -> list[dict[str, Any]]:
        query = self.client.table(table).select("*", count="exact").eq(
            "organization_id", self.organization_id
        )
        for key, value in filters.items():
            if value is not None:
                query = query.eq(key, value)
        query = query.order(order, desc=desc)
        if limit is not None:
            if limit < 1 or offset < 0:
                raise ValueError("Persistence pagination is invalid.")
            query = query.range(offset, offset + limit - 1)
        return self._query(query.execute())

    def _one(self, table: str, record_id: str) -> Optional[dict[str, Any]]:
        rows = self._rows(table, filters={"id": record_id}, limit=1)
        return rows[0] if rows else None

    def _required_rpc(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return self._rpc_one(name, args)

    def _actor_args(self) -> dict[str, Any]:
        return {"p_organization_id": self.organization_id, "p_actor_id": self.context.user_id}

    @staticmethod
    def _conversation(row: Mapping[str, Any]) -> ConversationRecord:
        data = row.get("data") or {}
        return ConversationRecord(
            id=str(row["id"]), project_id=str(row["opportunity_id"]),
            contact_id=str(row["contact_id"]), owner_user_id=str(row["owner_user_id"]),
            channel=CommunicationChannel(row["channel"]), status=ConversationStatus(row["status"]),
            initial_outreach_sent=bool(data.get("initial_outreach_sent", False)),
            last_outbound_at=data.get("last_outbound_at"), last_inbound_at=data.get("last_inbound_at"),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    @staticmethod
    def _message(row: Mapping[str, Any]) -> MessageRecord:
        data = row.get("data") or {}
        return MessageRecord(
            id=str(row["id"]), conversation_id=str(row["conversation_id"]),
            project_id=str(data["opportunity_id"]), contact_id=str(data["contact_id"]),
            direction=MessageDirection(row["direction"]),
            message_kind=MessageKind(row["kind"]), channel=CommunicationChannel(data["channel"]),
            template_id=data.get("template_id"), template_version=data.get("template_version"),
            subject=data.get("subject"), body=str(row["body"]),
            context={str(key): str(value) for key, value in (data.get("context") or {}).items()
                     if isinstance(key, str) and isinstance(value, str)},
            sender_user_id=str(row["actor_id"]) if row.get("actor_id") else None,
            delivery_status=DeliveryStatus(row["delivery_status"]),
            idempotency_key=row.get("idempotency_key"),
            external_message_id=row.get("provider_message_id"),
            knowledge_entry_ids=list(data.get("knowledge_entry_ids") or []),
            requires_manual_action=bool(data.get("requires_manual_action", False)),
            manual_action_reason=data.get("manual_action_reason"), error_detail=data.get("error_detail"),
            sent_at=data.get("sent_at"), created_at=row["created_at"],
        )

    def get_conversation(self, conversation_id: str) -> Optional[ConversationRecord]:
        row = self._one("business_conversations", conversation_id)
        return self._conversation(row) if row else None

    def get_conversation_by_project_and_contact(self, project_id: str, contact_id: str,
                                                channel: Optional[CommunicationChannel] = None):
        rows = self._rows("business_conversations", filters={"opportunity_id": project_id,
            "contact_id": contact_id, "channel": channel.value if channel else None}, limit=1)
        return self._conversation(rows[0]) if rows else None

    def list_conversations(self, *, project_id: Optional[str] = None, owner_user_id: Optional[str] = None,
                           status: Optional[ConversationStatus] = None, limit: int = 50, offset: int = 0):
        self._assert_role({"admin", "employee", "team_manager", "viewer"})
        if self.context.role == "employee":
            owner_user_id = self.context.user_id
        rows = self._rows("business_conversations", filters={"opportunity_id": project_id,
            "owner_user_id": owner_user_id, "status": status.value if status else None},
            limit=limit, offset=offset)
        return [self._conversation(row) for row in rows], len(rows)

    def create_conversation(self, conversation: ConversationRecord) -> ConversationRecord:
        self._assert_role({"admin", "employee"})
        row = self._required_rpc("open_business_conversation", {
            **self._actor_args(), "p_opportunity_id": conversation.project_id,
            "p_contact_id": conversation.contact_id, "p_channel": conversation.channel.value,
        })
        return self._conversation(row)

    def update_conversation(self, conversation: ConversationRecord) -> ConversationRecord:
        """Persist a conversation projection through the scoped transition RPC.

        The service role intentionally has no direct UPDATE grant on this
        tenant table. The function validates owner/admin authority and derives
        message timestamps from the durable message rows.
        """
        current = self.get_conversation(conversation.id)
        if current is None:
            raise RuntimeError("Conversation is unavailable in the active organization.")
        if current.owner_user_id != self.context.user_id and self.context.role != "admin":
            raise BusinessAuthorizationError(
                "Only the conversation owner or an administrator may update it."
            )
        if (conversation.project_id != current.project_id
                or conversation.contact_id != current.contact_id
                or conversation.channel != current.channel
                or conversation.owner_user_id != current.owner_user_id):
            raise RuntimeError("Conversation identity and ownership are immutable in this operation.")
        if current.initial_outreach_sent and not conversation.initial_outreach_sent:
            raise RuntimeError("Confirmed initial outreach state cannot be reversed.")
        row = self._required_rpc("transition_business_conversation", {
            **self._actor_args(),
            "p_conversation_id": conversation.id,
            "p_target_status": conversation.status.value,
            "p_initial_outreach_sent": conversation.initial_outreach_sent,
        })
        return self._conversation(row)

    def find_message_by_idempotency_key(self, project_id: str, idempotency_key: str,
                                        channel: Optional[CommunicationChannel] = None):
        rows = self._rows("business_messages", filters={"idempotency_key": idempotency_key})
        row = next((item for item in rows if (item.get("data") or {}).get("opportunity_id") == project_id
                    and (channel is None or (item.get("data") or {}).get("channel") == channel.value)), None)
        return self._message(row) if row else None

    def has_initial_outreach(self, project_id: str, contact_id: str,
                             channel: Optional[CommunicationChannel] = None) -> bool:
        rows = self._rows("business_messages", filters={"direction": "outbound"})
        return any((row.get("data") or {}).get("opportunity_id") == project_id
                   and (row.get("data") or {}).get("contact_id") == contact_id
                   and (channel is None or (row.get("data") or {}).get("channel") == channel.value)
                   and (row.get("data") or {}).get("message_kind") != MessageKind.FOLLOW_UP.value
                   for row in rows)

    def create_message(self, message: MessageRecord) -> MessageRecord:
        self._assert_role({"admin", "employee"})
        row = self._required_rpc("append_business_message", {
            **self._actor_args(), "p_conversation_id": message.conversation_id,
            "p_message_id": message.id, "p_direction": message.direction.value,
            "p_kind": message.message_kind.value, "p_delivery_status": message.delivery_status.value,
            "p_idempotency_key": message.idempotency_key or message.id,
            "p_data": {"opportunity_id": message.project_id, "contact_id": message.contact_id,
                "channel": message.channel.value, "body": message.body, "subject": message.subject,
                "context": message.context,
                "template_id": message.template_id, "template_version": message.template_version,
                "knowledge_entry_ids": message.knowledge_entry_ids,
                "requires_manual_action": message.requires_manual_action,
                "manual_action_reason": message.manual_action_reason, "error_detail": message.error_detail,
                "sent_at": message.sent_at.isoformat() if message.sent_at else None,
                "external_message_id": message.external_message_id,
                "message_kind": message.message_kind.value},
        })
        return self._message(row)

    def list_messages(self, conversation_id: str) -> list[MessageRecord]:
        if self.get_conversation(conversation_id) is None:
            return []
        rows = self._rows("business_messages", filters={"conversation_id": conversation_id},
                          order="created_at", desc=False)
        return [self._message(row) for row in rows]

    def count_outbound_sent_on_date(self, target_date: date) -> int:
        rows = self._rows("business_messages", filters={"direction": "outbound"})
        return sum(1 for row in rows if row.get("delivery_status") in {"sent", "delivered", "dry_run_sent", "manual_sent"}
                   and row["created_at"].date() == target_date)

    @staticmethod
    def _follow_up(row: Mapping[str, Any], history: Optional[list[Mapping[str, Any]]] = None) -> FollowUpRecord:
        data = row.get("data") or {}
        raw_status = data.get("lifecycle_status") or row.get("status")
        status = {"approved": "due", "completed": "sent", "cancelled": "cancelled", "failed": "failed"}.get(raw_status, raw_status)
        return FollowUpRecord(
            id=str(row["id"]), project_id=str(row["opportunity_id"]), contact_id=str(row["contact_id"]),
            conversation_id=str(row["conversation_id"]), stage=int(data.get("stage", 1)),
            mode=data.get("mode", "manual"), status=FollowUpStatus(status), due_at=row["due_at"],
            channel=data.get("channel", "email"), template_id=data.get("template_id"),
            subject=data.get("subject"), body=data.get("body"), context=data.get("context") or {},
            idempotency_key=row.get("idempotency_key"), approved_by=data.get("approved_by"),
            approved_at=data.get("approved_at"), execution_started_at=data.get("execution_started_at"),
            sent_at=data.get("sent_at"), cancelled_at=data.get("cancelled_at"),
            retry_count=int(data.get("retry_count", 0)), max_retries=int(data.get("max_retries", 3)),
            last_error=data.get("last_error"), external_message_id=data.get("external_message_id"),
            history=[FollowUpHistoryEntry(
                id=str(item["id"]), follow_up_id=str(row["id"]),
                action=FollowUpAction({"claimed": "due"}.get(item["action"], item["action"])),
                actor_user_id=str(item["actor_id"]) if item.get("actor_id") else None,
                details=((item.get("after_state") or {}).get("reason") or
                         (item.get("after_state") or {}).get("failure") or
                         ("Pending manual follow-up updated." if item.get("action") == "updated" else None)),
                created_at=item["created_at"],
            ) for item in history or []], created_at=row["created_at"], updated_at=row["updated_at"],
        )

    def _follow_up_history(self, follow_up_id: str) -> list[dict[str, Any]]:
        return self._rows("business_follow_up_history", filters={"follow_up_id": follow_up_id},
                          order="created_at", desc=False)

    def get_follow_up(self, follow_up_id: str):
        row = self._one("business_follow_ups", follow_up_id)
        return self._follow_up(row, self._follow_up_history(follow_up_id)) if row else None

    def find_follow_up_by_idempotency_key(self, project_id: str, idempotency_key: str):
        rows = self._rows("business_follow_ups", filters={"opportunity_id": project_id,
            "idempotency_key": idempotency_key}, limit=1)
        return self._follow_up(rows[0], self._follow_up_history(str(rows[0]["id"]))) if rows else None

    def list_follow_ups(self, *, project_id: Optional[str] = None, contact_id: Optional[str] = None,
                        status: Optional[FollowUpStatus] = None, overdue_only: bool = False,
                        upcoming_only: bool = False, limit: int = 100, offset: int = 0):
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Follow-up pagination is invalid.")
        filters = {"opportunity_id": project_id, "contact_id": contact_id,
                   "status": None}
        # Persisted state has a database lifecycle_status in JSON because the
        # existing relational status also drives transactional worker claims.
        # Fetch within the tenant, then apply the API enum mapping consistently.
        rows = self._rows("business_follow_ups", filters=filters, order="due_at", desc=False)
        records = [self._follow_up(row, self._follow_up_history(str(row["id"]))) for row in rows]
        if status is not None:
            records = [item for item in records if item.status == status]
        if overdue_only:
            from datetime import datetime, timezone
            records = [item for item in records if item.due_at < datetime.now(timezone.utc)]
        if upcoming_only:
            from datetime import datetime, timezone
            records = [item for item in records if item.due_at >= datetime.now(timezone.utc)]
        records.sort(key=lambda item: item.due_at)
        total = len(records)
        return records[offset:offset + limit], total

    def update_follow_up(self, _follow_up: FollowUpRecord):
        prior = self.get_follow_up(_follow_up.id)
        if prior is None:
            raise RuntimeError("Follow-up is unavailable in the active organization.")
        next_status = _follow_up.status.value
        actions = {"due": "claim", "sent": "sent", "failed": "fail",
                   "cancelled": "cancel", "skipped": "skip"}
        action = actions.get(next_status)
        if action is None or next_status == prior.status.value:
            if next_status == prior.status.value:
                return prior
            raise RuntimeError("Follow-up state has no approved persistence transition.")
        confirmed_message_id = None
        if action == "sent":
            candidates = self.list_messages(prior.conversation_id or "")
            confirmed_message_id = next((item.id for item in reversed(candidates)
                if item.direction == MessageDirection.OUTBOUND and item.message_kind == MessageKind.FOLLOW_UP
                and item.delivery_status in {DeliveryStatus.SENT, DeliveryStatus.DELIVERED, DeliveryStatus.MANUAL_SENT}), None)
            if confirmed_message_id is None:
                raise RuntimeError("A confirmed outbound follow-up message is required.")
        row = self.follow_up_rpcs.transition_follow_up(context=self.context,
            follow_up_id=prior.id, action=action,
            idempotency_key=f"follow-up:{prior.id}:{next_status}:{_follow_up.updated_at.isoformat()}",
            reason=_follow_up.last_error, confirmed_follow_up_message_id=confirmed_message_id,
            failure=_follow_up.last_error)
        return self._follow_up(row)

    def update_follow_up_task(self, follow_up: FollowUpRecord, *, expected_updated_at,
                              data_patch: Mapping[str, Any], idempotency_key: str):
        row = self.follow_up_rpcs.update_follow_up_task(
            context=self.context, follow_up_id=follow_up.id,
            expected_updated_at=expected_updated_at.isoformat(),
            due_at=follow_up.due_at.isoformat(), data_patch=data_patch,
            idempotency_key=idempotency_key,
        )
        return self._follow_up(row, self._follow_up_history(str(row["id"])))

    def create_follow_up(self, follow_up: FollowUpRecord):
        if not follow_up.conversation_id or not follow_up.idempotency_key:
            raise ValueError("A conversation and idempotency key are required.")
        messages = self.list_messages(follow_up.conversation_id)
        confirmed = next((message for message in reversed(messages)
            if message.direction == MessageDirection.OUTBOUND
            and message.delivery_status in {DeliveryStatus.SENT, DeliveryStatus.DELIVERED, DeliveryStatus.MANUAL_SENT}), None)
        if confirmed is None:
            raise RuntimeError("A confirmed prior outbound message is required for follow-up creation.")
        row = self.follow_up_rpcs.create_follow_up(context=self.context, follow_up_id=follow_up.id,
            opportunity_id=follow_up.project_id, contact_id=follow_up.contact_id,
            conversation_id=follow_up.conversation_id, confirmed_outbound_message_id=confirmed.id,
            due_at=follow_up.due_at.isoformat(), idempotency_key=follow_up.idempotency_key,
            data={"stage": follow_up.stage, "mode": follow_up.mode.value,
                "channel": follow_up.channel.value, "template_id": follow_up.template_id,
                "subject": follow_up.subject, "body": follow_up.body, "context": follow_up.context,
                "max_retries": follow_up.max_retries})
        return self._follow_up(row)

    def create_reminder(self, reminder: InternalReminderRecord) -> InternalReminderRecord:
        """Persist an organization-scoped reminder through its audited RPC."""
        self._assert_role({"admin", "employee"})
        if not reminder.project_id or not reminder.responsible_user_id:
            raise ValueError("A tenant-scoped reminder requires an opportunity and recipient.")
        row = self.follow_up_rpcs.create_reminder(
            context=self.context,
            reminder_id=reminder.id,
            opportunity_id=reminder.project_id,
            recipient_id=reminder.responsible_user_id,
            reminder_type=reminder.reminder_type.value,
            data={
                "title": reminder.title,
                "message": reminder.message,
                "contact_id": reminder.contact_id,
                "follow_up_id": reminder.follow_up_id,
                "escalation_id": reminder.escalation_id,
                "due_at": reminder.due_at.isoformat() if reminder.due_at else None,
            },
            idempotency_key=f"reminder:{self.organization_id}:{reminder.id}",
        )
        return InternalReminderRecord(
            id=str(row["id"]), reminder_type=row["reminder_type"],
            title=str((row.get("data") or {}).get("title", "")),
            message=str((row.get("data") or {}).get("message", "")),
            project_id=str(row["opportunity_id"]),
            responsible_user_id=str(row["recipient_user_id"]),
            contact_id=(row.get("data") or {}).get("contact_id"),
            follow_up_id=(row.get("data") or {}).get("follow_up_id"),
            escalation_id=(row.get("data") or {}).get("escalation_id"),
            is_read=row.get("status") == "acknowledged",
            due_at=(row.get("data") or {}).get("due_at"),
            created_at=row["created_at"],
        )

    def get_reminder(self, reminder_id: str) -> Optional[InternalReminderRecord]:
        row = self._one("business_reminders", reminder_id)
        if row is None:
            return None
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot access internal reminders.")
        if self.context.role == "employee" and row.get("recipient_user_id") != self.context.user_id:
            return None
        data = row.get("data") or {}
        return InternalReminderRecord(
            id=str(row["id"]), reminder_type=row["reminder_type"],
            title=str(data.get("title", "")), message=str(data.get("message", "")),
            project_id=str(row["opportunity_id"]) if row.get("opportunity_id") else None,
            responsible_user_id=str(row["recipient_user_id"]) if row.get("recipient_user_id") else None,
            contact_id=data.get("contact_id"), follow_up_id=data.get("follow_up_id"),
            escalation_id=data.get("escalation_id"), is_read=row.get("status") == "acknowledged",
            due_at=data.get("due_at"), created_at=row["created_at"],
        )

    def list_reminders(self, *, responsible_user_id=None, unread_only=False, limit=100, offset=0):
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot access internal reminders.")
        if self.context.role == "team_manager":
            raise PermissionError("Team Manager reminder scope is unavailable in the persisted schema.")
        if self.context.role not in {"admin", "employee"}:
            raise PermissionError("The current role cannot access internal reminders.")
        if self.context.role == "employee":
            if responsible_user_id not in {None, self.context.user_id}:
                raise PermissionError("Employees can only list their own reminders.")
            recipient = self.context.user_id
        else:
            recipient = responsible_user_id
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Reminder pagination is invalid.")
        rows = self._rows("business_reminders", filters={"recipient_user_id": recipient,
            "status": "pending" if unread_only else None}, order="created_at", desc=True,
            limit=limit, offset=offset)
        records = [InternalReminderRecord(id=str(row["id"]), reminder_type=row["reminder_type"],
            title=str((row.get("data") or {}).get("title", "")),
            message=str((row.get("data") or {}).get("message", "")),
            project_id=str(row["opportunity_id"]) if row.get("opportunity_id") else None,
            responsible_user_id=str(row["recipient_user_id"]), is_read=row.get("status") == "acknowledged",
            is_resolved=row.get("status") == "resolved", resolved_at=row.get("resolved_at"),
            resolution=(row.get("data") or {}).get("resolution"),
            contact_id=(row.get("data") or {}).get("contact_id"),
            follow_up_id=(row.get("data") or {}).get("follow_up_id"),
            escalation_id=(row.get("data") or {}).get("escalation_id"),
            due_at=(row.get("data") or {}).get("due_at"),
            created_at=row["created_at"]) for row in rows]
        return records, len(records)

    def mark_reminder_read(self, reminder_id: str, responsible_user_id: str):
        if responsible_user_id != self.context.user_id:
            raise PermissionError("Only the authenticated reminder recipient may acknowledge it.")
        row = self.follow_up_rpcs.acknowledge_reminder(context=self.context,
            reminder_id=reminder_id, idempotency_key=f"reminder-ack:{reminder_id}:{self.context.user_id}")
        return InternalReminderRecord(id=str(row["id"]), reminder_type=row["reminder_type"],
            title=str((row.get("data") or {}).get("title", "")),
            message=str((row.get("data") or {}).get("message", "")),
            project_id=str(row["opportunity_id"]) if row.get("opportunity_id") else None,
            responsible_user_id=str(row["recipient_user_id"]),
            is_read=row.get("status") in {"acknowledged", "resolved"},
            is_resolved=row.get("status") == "resolved", resolved_at=row.get("resolved_at"),
            resolution=(row.get("data") or {}).get("resolution"),
            due_at=(row.get("data") or {}).get("due_at"),
            created_at=row["created_at"])

    def resolve_reminder(self, reminder_id: str, responsible_user_id: str,
                         resolution: str, idempotency_key: str):
        if responsible_user_id != self.context.user_id:
            raise PermissionError("Only the authenticated reminder recipient may resolve it.")
        row = self.follow_up_rpcs.resolve_reminder(context=self.context,
            reminder_id=reminder_id, resolution=resolution,
            idempotency_key=idempotency_key)
        return InternalReminderRecord(id=str(row["id"]), reminder_type=row["reminder_type"],
            title=str((row.get("data") or {}).get("title", "")),
            message=str((row.get("data") or {}).get("message", "")),
            project_id=str(row["opportunity_id"]) if row.get("opportunity_id") else None,
            responsible_user_id=str(row["recipient_user_id"]), is_read=True,
            is_resolved=row.get("status") == "resolved", resolved_at=row.get("resolved_at"),
            resolution=(row.get("data") or {}).get("resolution"),
            due_at=(row.get("data") or {}).get("due_at"),
            created_at=row["created_at"])

    def create_escalation(self, escalation: EscalationRecord):
        if not escalation.project_id or not escalation.responsible_user_id:
            raise ValueError("Escalation requires a verified opportunity and recipient.")
        row = self.follow_up_rpcs.create_escalation(context=self.context,
            escalation_id=escalation.id, opportunity_id=escalation.project_id,
            contact_id=escalation.contact_id, follow_up_id=escalation.follow_up_id,
            recipient_id=escalation.responsible_user_id,
            data={"reason": escalation.reason.value, "severity": escalation.severity.value,
                "details": escalation.details},
            idempotency_key=f"escalation:{self.organization_id}:{escalation.id}")
        return self._escalation(row)

    @staticmethod
    def _escalation(row, history=None):
        data = row.get("data") or {}
        status = row.get("status", "active")
        if data.get("acknowledged_at") and status == "active":
            status = "acknowledged"
        return EscalationRecord(id=str(row["id"]), reason=data.get("reason"),
            severity=data.get("severity", "medium"), responsible_user_id=str(row["recipient_user_id"])
            if row.get("recipient_user_id") else None, project_id=str(row["opportunity_id"])
            if row.get("opportunity_id") else None, contact_id=data.get("contact_id"),
            follow_up_id=data.get("follow_up_id"), status=status,
            details=data.get("details"), acknowledged_by=data.get("acknowledged_by"),
            acknowledged_at=data.get("acknowledged_at"),
            resolved_by=str(row["resolved_by"]) if row.get("resolved_by") else None,
            resolved_at=row.get("resolved_at"),
            resolution=row.get("resolution") or data.get("resolution"),
            history=[{"action": item.get("action", ""),
                "actor_id": str(item["actor_id"]) if item.get("actor_id") else "",
                "created_at": item["created_at"].isoformat() if hasattr(item.get("created_at"), "isoformat")
                    else str(item.get("created_at", ""))} for item in history or []],
            idempotency_key=row.get("idempotency_key"), created_at=row["created_at"],
            updated_at=row.get("resolved_at") or row["created_at"])

    def _escalation_history(self, escalation_id: str):
        return self._rows("business_escalation_history", filters={"escalation_id": escalation_id},
                          order="created_at", desc=False)

    def get_escalation(self, escalation_id: str):
        if self.context.role == "team_manager":
            raise PermissionError("Team Manager escalation scope is unavailable in the persisted schema.")
        row = self._one("business_escalations", escalation_id)
        if row is None:
            return None
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot access escalation records.")
        if self.context.role == "employee" and row.get("recipient_user_id") != self.context.user_id:
            return None
        return self._escalation(row, self._escalation_history(escalation_id))

    def list_escalations(self, *, project_id=None, active_only=False, limit=100, offset=0):
        if self.context.role == "team_manager":
            raise PermissionError("Team Manager escalation scope is unavailable in the persisted schema.")
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot access escalation records.")
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError("Escalation pagination is invalid.")
        recipient = self.context.user_id if self.context.role == "employee" else None
        rows = self._rows("business_escalations", filters={"opportunity_id": project_id,
            "status": "active" if active_only else None, "recipient_user_id": recipient},
            order="created_at", desc=True)
        total = len(rows)
        return [self._escalation(row, self._escalation_history(str(row["id"])))
                for row in rows[offset:offset + limit]], total

    def update_escalation(self, escalation: EscalationRecord):
        action = "resolved" if escalation.status.value in {"resolved", "dismissed"} else "acknowledged"
        row = self.follow_up_rpcs.transition_escalation(context=self.context,
            escalation_id=escalation.id, action=action,
            resolution=escalation.resolution if action == "resolved" else None,
            idempotency_key=f"escalation:{escalation.id}:{action}:{self.context.user_id}")
        return self._escalation(row, self._escalation_history(escalation.id))

    @staticmethod
    def _deal(row: Mapping[str, Any]) -> DealRecord:
        data = row.get("data") or {}
        return DealRecord(id=str(row["id"]), project_id=str(row["opportunity_id"]),
            contact_id=str(row["contact_id"]), title=str(data.get("title", "")),
            description=data.get("description"), owner_user_id=str(row["owner_user_id"]),
            status=DealStatus(row["status"]), stage=DealStage(row["stage"]),
            previous_stage=data.get("previous_stage"), expected_close_at=data.get("expected_close_at"),
            next_action=data.get("next_action"), next_action_due_at=data.get("next_action_due_at"),
            internal_notes=data.get("internal_notes"), idempotency_key=row.get("idempotency_key"),
            created_by=str(data.get("created_by")) if data.get("created_by") else None,
            created_at=row["created_at"], updated_at=row["updated_at"], closed_at=row.get("closed_at"))

    def get_deal(self, deal_id: str):
        row = self._one("business_deals", deal_id)
        return self._deal(row) if row else None

    def list_deals(self, *, owner_user_id=None, stage=None, status=None, open_only=False,
                   closed_only=False, won_only=False, lost_only=False, on_hold_only=False,
                   overdue_next_action=False, closing_soon=False, search=None, client_search=None,
                   project_id=None, created_from=None, created_to=None, limit=50, offset=0):
        filters = {"owner_user_id": self.context.user_id if self.context.role == "employee" else owner_user_id,
                   "stage": stage.value if stage else None, "status": status.value if status else None,
                   "opportunity_id": project_id}
        rows = self._rows("business_deals", filters=filters, limit=limit, offset=offset)
        records = [self._deal(row) for row in rows]
        if open_only: records = [x for x in records if x.status in {DealStatus.OPEN, DealStatus.ON_HOLD}]
        if closed_only: records = [x for x in records if x.status in {DealStatus.WON, DealStatus.LOST}]
        if won_only: records = [x for x in records if x.status == DealStatus.WON]
        if lost_only: records = [x for x in records if x.status == DealStatus.LOST]
        if on_hold_only: records = [x for x in records if x.status == DealStatus.ON_HOLD]
        return records, len(records)

    def create_deal(self, deal: DealRecord):
        self._assert_role({"admin", "employee"})
        row = self._required_rpc("create_business_deal_details", {**self._actor_args(),
            "p_opportunity_id": deal.project_id, "p_contact_id": deal.contact_id,
            "p_idempotency_key": deal.idempotency_key or deal.id,
            "p_data": {"title": deal.title, "description": deal.description,
                "expected_close_at": deal.expected_close_at.isoformat() if deal.expected_close_at else None,
                "next_action": deal.next_action, "next_action_due_at": deal.next_action_due_at.isoformat()
                if deal.next_action_due_at else None, "internal_notes": deal.internal_notes,
                "created_by": self.context.user_id,
                "requested_owner_user_id": deal.owner_user_id}})
        return self._deal(row)

    def update_deal(self, _deal: DealRecord):
        current = self.get_deal(_deal.id)
        if current is None:
            raise RuntimeError("Deal is unavailable in the active organization.")
        if current.owner_user_id != _deal.owner_user_id:
            row = self._required_rpc("reassign_business_deal_owner", {
                **self._actor_args(), "p_deal_id": _deal.id,
                "p_new_owner_id": _deal.owner_user_id,
                "p_reason": "Authorized deal ownership reassignment",
                "p_idempotency_key": f"deal-owner:{self.organization_id}:{_deal.id}:{_deal.owner_user_id}:{self.context.user_id}",
            })
            return self._deal(row)
        if current.status in {DealStatus.OPEN, DealStatus.ON_HOLD} and _deal.status in {DealStatus.WON, DealStatus.LOST}:
            return self.close_deal_atomic(_deal.id, _deal.status.value, _deal.internal_notes or "Explicitly closed")
        if current.status in {DealStatus.WON, DealStatus.LOST} and _deal.status == DealStatus.OPEN:
            return self.reopen_deal_atomic(_deal.id, _deal.stage.value,
                str((_deal.model_extra or {}).get("reopen_reason", "Authorized reopening")))
        if current.status != _deal.status and _deal.status in {DealStatus.ON_HOLD, DealStatus.OPEN}:
            return self.set_deal_hold_atomic(_deal.id, _deal.status == DealStatus.ON_HOLD,
                str((_deal.model_extra or {}).get("hold_reason", "")))
        if current.stage != _deal.stage:
            return self.transition_deal_stage_atomic(_deal.id, _deal.stage.value, "Stage transition")
        data = {}
        for field in ("title", "description", "expected_close_at", "next_action", "next_action_due_at", "internal_notes"):
            value = getattr(_deal, field)
            data[field] = value.isoformat() if hasattr(value, "isoformat") else value
        row = self._required_rpc("update_business_deal_details", {
            **self._actor_args(), "p_deal_id": _deal.id, "p_data": data,
            "p_idempotency_key": f"deal-update:{self.organization_id}:{_deal.id}:{_deal.updated_at.isoformat()}:{self.context.user_id}",
        })
        return self._deal(row)

    def transition_deal_stage_atomic(self, deal_id: str, target_stage: str, reason: str = ""):
        key = f"deal-stage:{self.organization_id}:{deal_id}:{target_stage}:{self.context.user_id}"
        row = self._required_rpc("transition_business_deal_stage", {
            **self._actor_args(), "p_deal_id": deal_id, "p_target_stage": target_stage,
            "p_idempotency_key": key})
        return self._deal(row)

    def set_deal_hold_atomic(self, deal_id: str, hold: bool, reason: str = ""):
        key = f"deal-hold:{self.organization_id}:{deal_id}:{int(hold)}:{self.context.user_id}"
        row = self._required_rpc("set_business_deal_hold", {
            **self._actor_args(), "p_deal_id": deal_id, "p_hold": hold,
            "p_reason": reason, "p_idempotency_key": key})
        return self._deal(row)

    def close_deal_atomic(self, deal_id: str, outcome: str, reason: str):
        row = self._required_rpc("close_business_deal_record", {
            **self._actor_args(), "p_deal_id": deal_id, "p_outcome": outcome,
            "p_reason": reason, "p_idempotency_key": f"deal-close:{self.organization_id}:{deal_id}:{outcome}:{self.context.user_id}"})
        return self._deal(row)

    def reopen_deal_atomic(self, deal_id: str, target_stage: str, reason: str):
        row = self._required_rpc("reopen_business_deal", {
            **self._actor_args(), "p_deal_id": deal_id, "p_target_stage": target_stage,
            "p_reason": reason, "p_idempotency_key": f"deal-reopen:{self.organization_id}:{deal_id}:{target_stage}:{self.context.user_id}"})
        return self._deal(row)

    def _deal_transition(self, deal_id: str, rpc: str, params: dict[str, Any]) -> DealRecord:
        row = self._required_rpc(rpc, {**self._actor_args(), "p_deal_id": deal_id, **params})
        return self._deal(row)

    def find_deal_by_idempotency_key(self, key: str):
        rows = self._rows("business_deals", filters={"idempotency_key": key}, limit=1)
        return self._deal(rows[0]) if rows else None

    def find_active_deal(self, project_id: str, contact_id: str):
        rows = self._rows("business_deals", filters={"opportunity_id": project_id,
            "contact_id": contact_id}, limit=10)
        row = next((x for x in rows if x.get("status") in {"open", "on_hold"}), None)
        return self._deal(row) if row else None

    def add_deal_note(self, note):
        row = self._required_rpc("add_business_deal_note", {**self._actor_args(),
            "p_deal_id": note.deal_id, "p_body": note.note,
            "p_idempotency_key": f"deal-note:{note.id}"})
        from .models import DealNote
        return DealNote(id=str(row["id"]), deal_id=str(row["deal_id"]),
            author_user_id=str(row["actor_id"]), note=str(row["body"]), created_at=row["created_at"])

    def list_deal_notes(self, deal_id: str):
        if self.get_deal(deal_id) is None:
            return []
        rows = self._rows("business_deal_notes", filters={"deal_id": deal_id},
                          order="created_at", desc=False)
        from .models import DealNote
        return [DealNote(id=str(row["id"]), deal_id=str(row["deal_id"]),
            author_user_id=str(row["actor_id"]), note=str(row["body"]), created_at=row["created_at"])
            for row in rows]

    def add_deal_activity(self, activity):
        # State-changing candidate RPCs append activity in the same transaction.
        # Confirm that durable event instead of issuing a second, non-atomic write.
        rows = self._rows("business_deal_activities", filters={"deal_id": activity.deal_id,
            "activity_type": activity.activity_type.value}, order="created_at", desc=True)
        row = next((item for item in rows if item.get("actor_id") == self.context.user_id), None)
        if row is None:
            raise RuntimeError("Activity write requires a transactional domain RPC.")
        from .models import DealActivity
        data = row.get("data") or {}
        return DealActivity(id=str(row["id"]), deal_id=str(row["deal_id"]),
            activity_type=row["activity_type"], description=str(data.get("description") or row["activity_type"].replace("_", " ")),
            actor_user_id=str(row["actor_id"]), metadata={str(k): str(v) for k, v in data.items()},
            created_at=row["created_at"])

    def list_deal_activities(self, deal_id: str):
        if self.get_deal(deal_id) is None:
            return []
        rows = self._rows("business_deal_activities", filters={"deal_id": deal_id},
                          order="created_at", desc=False)
        from .models import DealActivity
        return [DealActivity(id=str(row["id"]), deal_id=str(row["deal_id"]),
            activity_type=row["activity_type"],
            description=str((row.get("data") or {}).get("description") or row["activity_type"].replace("_", " ")),
            actor_user_id=str(row["actor_id"]),
            metadata={str(k): str(v) for k, v in (row.get("data") or {}).items()},
            created_at=row["created_at"]) for row in rows]

    def add_deal_stage_history(self, entry):
        expected = "closed" if entry.to_stage in {DealStage.WON, DealStage.LOST} else (
            "reopened" if entry.from_stage in {DealStage.WON, DealStage.LOST} else "stage_changed")
        rows = self._rows("business_deal_history", filters={"deal_id": entry.deal_id,
            "action": expected}, order="created_at", desc=True)
        row = next((item for item in rows if item.get("actor_id") == self.context.user_id), None)
        if row is None:
            raise RuntimeError("Stage history must be written by an atomic deal RPC.")
        before, after = row.get("before_state") or {}, row.get("after_state") or {}
        from .models import DealStageHistoryEntry
        return DealStageHistoryEntry(id=str(row["id"]), deal_id=str(row["deal_id"]),
            from_stage=before.get("stage"), to_stage=after.get("stage"),
            changed_by=str(row["actor_id"]), reason=row.get("reason"), changed_at=row["created_at"])

    def list_deal_stage_history(self, deal_id: str):
        rows = self._rows("business_deal_history", filters={"deal_id": deal_id},
                          order="created_at", desc=False)
        from .models import DealStageHistoryEntry
        result = []
        for row in rows:
            before, after = row.get("before_state") or {}, row.get("after_state") or {}
            if "stage" not in after:
                continue
            result.append(DealStageHistoryEntry(id=str(row["id"]), deal_id=str(row["deal_id"]),
                from_stage=before.get("stage"), to_stage=after.get("stage"),
                changed_by=str(row["actor_id"]), reason=after.get("closure_reason"),
                changed_at=row["created_at"]))
        return result

    def add_deal_ownership_history(self, _entry):
        deal = self.get_deal(_entry.deal_id)
        if (deal is None or _entry.from_owner_user_id is not None
                or deal.owner_user_id != _entry.to_owner_user_id):
            raise RuntimeError("Ownership history requires an approved atomic ownership-change RPC.")
        rows = self._rows("business_deal_history", filters={"deal_id": _entry.deal_id,
            "action": "created"}, limit=1)
        if not rows or rows[0].get("actor_id") != self.context.user_id:
            raise RuntimeError("Initial ownership must be established by the deal creation RPC.")
        from .models import DealOwnershipHistoryEntry
        return DealOwnershipHistoryEntry(id=str(rows[0]["id"]), deal_id=_entry.deal_id,
            from_owner_user_id=None, to_owner_user_id=deal.owner_user_id,
            changed_by=str(rows[0]["actor_id"]), reason="Initial assigned owner",
            changed_at=rows[0]["created_at"])

    def list_deal_ownership_history(self, deal_id: str):
        rows = self._rows("business_deal_history", filters={"deal_id": deal_id}, order="created_at", desc=False)
        from .models import DealOwnershipHistoryEntry
        result = []
        for row in rows:
            after = row.get("after_state") or {}
            if row.get("action") == "created" and after.get("owner_user_id"):
                result.append(DealOwnershipHistoryEntry(id=str(row["id"]), deal_id=str(deal_id),
                    from_owner_user_id=None, to_owner_user_id=str(after["owner_user_id"]),
                    changed_by=str(row["actor_id"]), reason="Initial assigned owner",
                    changed_at=row["created_at"]))
                continue
            if row.get("action") not in {"owner_assigned", "owner_reassigned"}:
                continue
            result.append(DealOwnershipHistoryEntry(id=str(row["id"]), deal_id=str(deal_id),
                from_owner_user_id=(row.get("before_state") or {}).get("owner_user_id"),
                to_owner_user_id=str(after.get("owner_user_id", "")), changed_by=str(row["actor_id"]),
                reason=after.get("_reason"),
                changed_at=row["created_at"]))
        return result

    def _proposal(self, row: Mapping[str, Any]) -> ProposalRecord:
        data = row.get("data") or {}
        deal = self._one("business_deals", str(row["deal_id"]))
        if deal is None:
            raise RuntimeError("Persistent proposal relationship is unavailable.")
        values = {key: data.get(key) for key in (
            "title", "description", "scope_of_work", "objectives", "deliverables", "assumptions",
            "exclusions", "estimated_timeline", "payment_terms", "valid_until")}
        values["milestones"] = [ProposalMilestone.model_validate(item) for item in (data.get("milestones") or [])]
        return ProposalRecord(id=str(row["id"]), deal_id=str(row["deal_id"]),
            project_id=str(deal["opportunity_id"]), contact_id=str(deal["contact_id"]),
            currency=str(row["currency"]).strip(), current_version=int(row["current_version"]),
            status=ProposalStatus(row["status"]),
            pricing_status=PricingApprovalStatus(str(row["pricing_status"]).upper()),
            created_by=str(row["created_by"]) if row.get("created_by") else None,
            approved_by=data.get("approved_by"), approved_at=data.get("approved_at"),
            shared_at=data.get("shared_at"), accepted_at=data.get("accepted_at"),
            rejected_at=data.get("rejected_at"), withdrawn_at=data.get("withdrawn_at"),
            expired_at=data.get("expired_at"),
            idempotency_key=row.get("idempotency_key"), created_at=row["created_at"],
            updated_at=row["updated_at"], **values,
            pricing_type=data.get("pricing_type", "fixed"))

    def get_proposal(self, proposal_id: str):
        row = self._one("business_proposals", proposal_id)
        return self._proposal(row) if row else None

    def list_proposals(self, deal_id: str):
        rows = self._rows("business_proposals", filters={"deal_id": deal_id})
        return [self._proposal(row) for row in rows]

    def find_proposal_by_idempotency_key(self, deal_id: str, idempotency_key: str):
        rows = self._rows("business_proposals", filters={"idempotency_key": idempotency_key}, limit=2)
        row = next((item for item in rows if item.get("deal_id") == deal_id), None)
        return self._proposal(row) if row else None

    def find_active_proposal(self, deal_id: str):
        rows = self.list_proposals(deal_id)
        return next((row for row in rows if row.status not in {
            ProposalStatus.REJECTED, ProposalStatus.WITHDRAWN, ProposalStatus.EXPIRED}), None)

    def create_proposal(self, proposal: ProposalRecord):
        snapshot = {key: value for key, value in {
            "title": proposal.title, "description": proposal.description,
            "scope_of_work": proposal.scope_of_work, "objectives": proposal.objectives,
            "deliverables": proposal.deliverables,
            "milestones": [item.model_dump(mode="json") for item in proposal.milestones],
            "assumptions": proposal.assumptions, "exclusions": proposal.exclusions,
            "estimated_timeline": proposal.estimated_timeline, "payment_terms": proposal.payment_terms,
            "valid_until": proposal.valid_until.isoformat() if proposal.valid_until else None,
            "pricing_type": proposal.pricing_type.value}.items() if value is not None}
        row = self._required_rpc("create_business_proposal", {
            **self._actor_args(), "p_deal_id": proposal.deal_id, "p_currency": proposal.currency,
            "p_snapshot": snapshot, "p_idempotency_key": proposal.idempotency_key or proposal.id,
        })
        return self._proposal(row)

    def add_proposal_version(self, version: ProposalVersionRecord):
        existing = self._rows("business_proposal_versions", filters={"proposal_id": version.proposal_id,
            "version": version.version}, limit=1)
        if existing:
            stored = self._version(existing[0])
            # update_proposal() uses revise_business_proposal, which creates
            # the version snapshot, updates the proposal, and writes history
            # atomically. The database snapshot is authoritative and uses the
            # candidate schema's JSON projection (currency is a separate
            # column and optional text can be null). Do not compare it against
            # the service's richer in-memory projection after that RPC.
            if stored.created_by != version.created_by:
                raise RuntimeError("Proposal version conflicts with the existing immutable version.")
            return stored
        row = self._required_rpc("create_business_proposal_version", {
            **self._actor_args(), "p_proposal_id": version.proposal_id,
            "p_snapshot": version.snapshot,
            "p_idempotency_key": f"{version.proposal_id}:version:{version.version}",
        })
        return self._version(row)

    @staticmethod
    def _version(row):
        # PostgREST returns the immutable JSON snapshot exactly as stored by
        # the transactional RPC. Older candidate rows can omit optional
        # proposal text fields or persist them as JSON null; the public model
        # deliberately exposes a string-only snapshot, so normalize those
        # optional values at the adapter boundary without changing the stored
        # historical record.
        raw_snapshot = row.get("snapshot") or {}
        snapshot = {
            str(key): "" if value is None else str(value)
            for key, value in raw_snapshot.items()
        } if isinstance(raw_snapshot, Mapping) else {}
        return ProposalVersionRecord(id=str(row["id"]), proposal_id=str(row["proposal_id"]),
            version=int(row["version"]), snapshot=snapshot,
            created_by=str(row["created_by"]) if row.get("created_by") else None,
            created_at=row["created_at"])

    def list_proposal_versions(self, proposal_id: str):
        rows = self._rows("business_proposal_versions", filters={"proposal_id": proposal_id},
                          order="version", desc=False)
        return [self._version(row) for row in rows]

    def revise_proposal(self, proposal: ProposalRecord, version: ProposalVersionRecord):
        """Apply the version and proposal snapshot in one reviewed transaction."""
        current = self.get_proposal(proposal.id)
        if current is None:
            raise RuntimeError("Persistent proposal was not found in the active organization.")
        if current.current_version >= version.version:
            prior = next((row for row in self.list_proposal_versions(proposal.id)
                         if row.version == version.version), None)
            expected = {str(key): "" if value is None else str(value)
                        for key, value in self._proposal_data(proposal).items()}
            if prior and prior.created_by == version.created_by and prior.snapshot == expected:
                return current
            raise RuntimeError("Proposal revision conflicts with the existing version history.")
        if current.current_version != version.previous_version:
            raise RuntimeError("Proposal version changed; reload before revising it.")
        row = self._required_rpc("revise_business_proposal", {
            **self._actor_args(), "p_proposal_id": proposal.id,
            "p_expected_version": version.previous_version,
            "p_snapshot": self._proposal_data(proposal), "p_currency": proposal.currency,
            "p_idempotency_key": f"{proposal.id}:version:{version.version}",
        })
        return self._proposal(row)

    def update_proposal(self, proposal: ProposalRecord):
        current = self.get_proposal(proposal.id)
        if current is None:
            raise RuntimeError("Persistent proposal was not found in the active organization.")
        if proposal.status != current.status:
            if proposal.status == ProposalStatus.SHARED:
                row = self._required_rpc("record_business_proposal_share", {
                    **self._actor_args(), "p_proposal_id": proposal.id,
                    "p_reason": "Sharing recorded without external delivery",
                    "p_idempotency_key": f"proposal:{proposal.id}:shared:{self.context.user_id}:{proposal.updated_at.isoformat()}",
                })
                return self._proposal(row)
            if proposal.status == ProposalStatus.EXPIRED:
                row = self._required_rpc("expire_business_proposal", {
                    **self._actor_args(), "p_proposal_id": proposal.id,
                    "p_reason": "Proposal validity period elapsed",
                    "p_idempotency_key": f"proposal:{proposal.id}:expired:{self.context.user_id}:{proposal.updated_at.isoformat()}",
                })
                return self._proposal(row)
            action = {
                ProposalStatus.PENDING_APPROVAL: "submit", ProposalStatus.APPROVED: "approve",
                ProposalStatus.REJECTED: "reject", ProposalStatus.READY_FOR_CLIENT: "ready",
                ProposalStatus.ACCEPTED: "accept", ProposalStatus.WITHDRAWN: "withdraw",
            }.get(proposal.status)
            if action is None:
                raise RuntimeError("Proposal transition has no candidate-schema RPC.")
            row = self._required_rpc("transition_business_proposal", {
                **self._actor_args(), "p_proposal_id": proposal.id, "p_action": action,
                "p_reason": None, "p_idempotency_key": f"proposal:{proposal.id}:{action}:{proposal.updated_at.isoformat()}",
            })
            return self._proposal(row)
        if proposal.current_version != current.current_version:
            row = self._required_rpc("revise_business_proposal", {
                **self._actor_args(), "p_proposal_id": proposal.id,
                "p_expected_version": current.current_version,
                "p_snapshot": self._proposal_data(proposal), "p_currency": proposal.currency,
                "p_idempotency_key": f"{proposal.id}:version:{current.current_version + 1}",
            })
            return self._proposal(row)
        proposed_values = proposal.model_dump(mode="json", exclude={"updated_at"})
        current_values = current.model_dump(mode="json", exclude={"updated_at"})
        if proposed_values == current_values:
            # Pricing approval RPCs atomically update the state. The service's
            # follow-up update is a confirmation step, not a second mutation.
            return current
        row = self._required_rpc("update_business_proposal_details", {
            **self._actor_args(), "p_proposal_id": proposal.id,
            "p_expected_version": current.current_version,
            "p_data": self._proposal_data(proposal), "p_currency": proposal.currency,
            "p_idempotency_key": f"proposal-details:{self.organization_id}:{proposal.id}:{proposal.updated_at.isoformat()}:{self.context.user_id}",
        })
        return self._proposal(row)

    def transition_proposal_atomic(self, proposal_id: str, action: str, reason: str | None,
                                   idempotency_key: str) -> ProposalRecord:
        if action not in {"submit", "approve", "reject", "ready"} or not idempotency_key.strip():
            raise ValueError("A supported proposal review action and idempotency key are required.")
        row = self._required_rpc("transition_business_proposal", {
            **self._actor_args(), "p_proposal_id": proposal_id, "p_action": action,
            "p_reason": reason, "p_idempotency_key": idempotency_key,
        })
        return self._proposal(row)

    @staticmethod
    def _proposal_data(proposal: ProposalRecord) -> dict[str, Any]:
        return {"title": proposal.title, "description": proposal.description,
            "scope_of_work": proposal.scope_of_work, "objectives": proposal.objectives,
            "deliverables": proposal.deliverables,
            "milestones": [item.model_dump(mode="json") for item in proposal.milestones],
            "assumptions": proposal.assumptions, "exclusions": proposal.exclusions,
            "estimated_timeline": proposal.estimated_timeline, "payment_terms": proposal.payment_terms,
            "valid_until": proposal.valid_until.isoformat() if proposal.valid_until else None,
            "pricing_type": proposal.pricing_type.value}

    def list_pricing_lines(self, proposal_id: str, version: Optional[int] = None):
        filters = {"proposal_id": proposal_id, "version": version}
        rows = self._rows("business_pricing_lines", filters=filters, order="id", desc=False)
        from decimal import Decimal
        result = []
        for row in rows:
            quantity, price = Decimal(str(row["quantity"])), Decimal(str(row["unit_price"]))
            discount, tax = Decimal(str(row["discount_percent"])), Decimal(str(row["tax_rate"]))
            subtotal = quantity * price
            discount_amount = subtotal * discount / Decimal(100)
            taxable = subtotal - discount_amount
            tax_amount = taxable * tax / Decimal(100)
            extra = row.get("line_data") or {}
            result.append(PricingLineItemRecord(id=str(row["id"]), proposal_id=str(row["proposal_id"]),
                version=int(row["version"]), item_name=row["item_name"], description=extra.get("description"),
                quantity=quantity, unit=extra.get("unit", "unit"), unit_price=price,
                discount_percent=discount, tax_rate=tax, subtotal=subtotal,
                discount_amount=discount_amount, taxable_amount=taxable, tax_amount=tax_amount,
                final_line_total=taxable + tax_amount))
        return result

    def replace_pricing_lines(self, proposal_id: str, version: int, lines: list[PricingLineItemRecord]):
        proposal = self.get_proposal(proposal_id)
        if proposal is None:
            raise RuntimeError("Proposal is unavailable in the active organization.")
        return self.save_pricing_draft_atomic(
            proposal_id, version, proposal.currency, proposal.pricing_type.value, lines
        )

    def save_pricing_draft_atomic(
        self, proposal_id: str, version: int, currency: str, pricing_type: str,
        lines: list[PricingLineItemRecord],
    ):
        self._assert_role({"admin", "employee"})
        payload = [{"item_name": line.item_name, "quantity": str(line.quantity),
            "unit_price": str(line.unit_price), "discount_percent": str(line.discount_percent),
            "tax_rate": str(line.tax_rate), "description": line.description, "unit": line.unit}
            for line in lines]
        currency = currency.strip().upper()
        canonical = json.dumps({"version": version, "currency": currency,
            "pricing_type": pricing_type, "lines": payload}, sort_keys=True, separators=(",", ":"))
        key = "pricing:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        response = self.client.rpc("replace_business_pricing_lines", {
            **self._actor_args(), "p_proposal_id": proposal_id, "p_version": version,
            "p_currency": currency, "p_pricing_type": pricing_type,
            "p_lines": payload, "p_idempotency_key": key,
        }).execute()
        rows = self._query(response)
        return self.list_pricing_lines(proposal_id, version) if rows or not payload else rows

    def list_pricing_approvals(self, proposal_id: str):
        rows = self._rows("business_pricing_approvals", filters={"proposal_id": proposal_id})
        return [PricingApprovalRecord(id=str(row["id"]), proposal_id=str(row["proposal_id"]),
            version=int(row["version"]), status={"pending": PricingApprovalStatus.PENDING_APPROVAL,
                "approved": PricingApprovalStatus.APPROVED, "rejected": PricingApprovalStatus.REJECTED}[row["decision"]],
            approver_id=str(row["reviewer_id"]) if row.get("reviewer_id") else None,
            requested_by=str(row["requested_by"]) if row.get("requested_by") else None,
            comments=row.get("reason"), created_at=row["created_at"], decided_at=row.get("decided_at")) for row in rows]

    def add_pricing_approval(self, approval: PricingApprovalRecord):
        if approval.status == PricingApprovalStatus.PENDING_APPROVAL:
            row = self._required_rpc("request_business_pricing_approval", {
                **self._actor_args(), "p_proposal_id": approval.proposal_id,
                "p_reason": approval.comments,
                "p_idempotency_key": f"pricing-approval:{self.organization_id}:{approval.proposal_id}:{approval.version}:{self.context.user_id}",
            })
        else:
            row = self._required_rpc("decide_business_pricing", {
                "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
                "p_approval_id": approval.id,
                "p_decision": "approved" if approval.status == PricingApprovalStatus.APPROVED else "rejected",
                "p_reason": approval.comments,
            })
        return PricingApprovalRecord(id=str(row["id"]), proposal_id=str(row["proposal_id"]),
            version=int(row["version"]), status={"pending": PricingApprovalStatus.PENDING_APPROVAL,
                "approved": PricingApprovalStatus.APPROVED, "rejected": PricingApprovalStatus.REJECTED}[row["decision"]],
            approver_id=str(row["reviewer_id"]) if row.get("reviewer_id") else None,
            requested_by=str(row["requested_by"]) if row.get("requested_by") else None,
            comments=row.get("reason"), created_at=row["created_at"], decided_at=row.get("decided_at"))

    def create_negotiation(self, negotiation: NegotiationRecord):
        row = self._required_rpc("create_business_negotiation", {
            **self._actor_args(), "p_proposal_id": negotiation.proposal_id,
            "p_data": {"proposal_version": negotiation.proposal_version,
                "round_number": negotiation.round_number, "feedback": negotiation.feedback,
                "requested_scope_changes": negotiation.requested_scope_changes,
                "requested_price_change": str(negotiation.requested_price_change) if negotiation.requested_price_change is not None else None,
                "requested_timeline_change": negotiation.requested_timeline_change,
                "payment_term_requests": negotiation.payment_term_requests,
                "internal_notes": negotiation.internal_notes,
                "counteroffer_details": negotiation.counteroffer_details},
            "p_idempotency_key": negotiation.idempotency_key or negotiation.id,
        })
        return self._negotiation(row)

    @staticmethod
    def _negotiation(row):
        data = row.get("data") or {}
        return NegotiationRecord(id=str(row["id"]), proposal_id=str(row["proposal_id"]),
            proposal_version=int(data.get("proposal_version", 1)), round_number=int(data.get("round_number", 1)),
            feedback=data.get("feedback"), requested_scope_changes=data.get("requested_scope_changes"),
            requested_price_change=data.get("requested_price_change"),
            requested_timeline_change=data.get("requested_timeline_change"),
            payment_term_requests=data.get("payment_term_requests"), internal_notes=data.get("internal_notes"),
            counteroffer_details=data.get("counteroffer_details"), status=row.get("status", "OPEN"),
            created_by=str(row["created_by"]) if row.get("created_by") else None,
            idempotency_key=row.get("idempotency_key"), created_at=row["created_at"], updated_at=row["updated_at"])

    def list_negotiations(self, proposal_id: str):
        return [self._negotiation(row) for row in self._rows("business_negotiations",
            filters={"proposal_id": proposal_id}, order="created_at", desc=False)]

    def get_negotiation(self, negotiation_id: str):
        row = self._one("business_negotiations", negotiation_id)
        return self._negotiation(row) if row else None

    def update_negotiation(self, negotiation: NegotiationRecord):
        if self.get_negotiation(negotiation.id) is None:
            raise RuntimeError("Negotiation is unavailable in the active organization.")
        data = {"proposal_version": negotiation.proposal_version, "round_number": negotiation.round_number,
            "feedback": negotiation.feedback, "requested_scope_changes": negotiation.requested_scope_changes,
            "requested_price_change": str(negotiation.requested_price_change)
                if negotiation.requested_price_change is not None else None,
            "requested_timeline_change": negotiation.requested_timeline_change,
            "payment_term_requests": negotiation.payment_term_requests,
            "internal_notes": negotiation.internal_notes, "counteroffer_details": negotiation.counteroffer_details}
        row = self._required_rpc("update_business_negotiation", {
            **self._actor_args(), "p_negotiation_id": negotiation.id, "p_data": data,
            "p_idempotency_key": f"negotiation-update:{self.organization_id}:{negotiation.id}:{negotiation.updated_at.isoformat()}:{self.context.user_id}",
        })
        return self._negotiation(row)

    @staticmethod
    def _counteroffer(row: Mapping[str, Any]) -> CounterofferRecord:
        from decimal import Decimal
        data = row.get("data") or {}
        return CounterofferRecord(id=str(row["id"]), negotiation_id=str(row["negotiation_id"]),
            proposal_id=str(data.get("proposal_id", "")), proposal_version=int(data.get("proposal_version", 1)),
            original_amount=Decimal(str(data.get("original_amount", "0"))),
            counteroffer_amount=Decimal(str(data["counteroffer_amount"]))
                if data.get("counteroffer_amount") is not None else None,
            currency=str(data.get("currency", "USD")),
            requested_scope_changes=data.get("requested_scope_changes"),
            requested_timeline_changes=data.get("requested_timeline_changes"),
            payment_term_changes=data.get("payment_term_changes"), reason=data.get("reason"),
            submitted_by_party=str(data.get("submitted_by_party", "client")),
            status=row.get("status", "PENDING_REVIEW"), review_comments=data.get("review_comments"),
            decision_maker=str(data["decision_maker"]) if data.get("decision_maker") else None,
            decision_at=data.get("decision_at"), predecessor_id=data.get("predecessor_id"),
            idempotency_key=row.get("idempotency_key"),
            created_by=str(row["created_by"]) if row.get("created_by") else None,
            created_at=row["created_at"],
            updated_at=row.get("updated_at") or row["created_at"])

    def _counteroffer_with_negotiation(self, row: Mapping[str, Any]):
        negotiation = self.get_negotiation(str(row["negotiation_id"]))
        if negotiation is None:
            raise RuntimeError("Counteroffer negotiation is unavailable in the active organization.")
        return self._counteroffer({**row, "data": {**(row.get("data") or {}),
            "proposal_id": negotiation.proposal_id, "proposal_version": negotiation.proposal_version}})

    def create_counteroffer(self, counteroffer: CounterofferRecord):
        if counteroffer.predecessor_id:
            return self.revise_counteroffer_atomic(counteroffer.predecessor_id, counteroffer)
        data = {"proposal_version": counteroffer.proposal_version, "original_amount": str(counteroffer.original_amount),
            "counteroffer_amount": str(counteroffer.counteroffer_amount) if counteroffer.counteroffer_amount is not None else None,
            "currency": counteroffer.currency, "requested_scope_changes": counteroffer.requested_scope_changes,
            "requested_timeline_changes": counteroffer.requested_timeline_changes,
            "payment_term_changes": counteroffer.payment_term_changes, "reason": counteroffer.reason,
            "submitted_by_party": counteroffer.submitted_by_party,
            "created_by": counteroffer.created_by}
        row = self._required_rpc("create_business_counteroffer", {
            **self._actor_args(), "p_negotiation_id": counteroffer.negotiation_id,
            "p_data": data, "p_idempotency_key": counteroffer.idempotency_key or counteroffer.id,
        })
        return self._counteroffer_with_negotiation(row)

    def get_counteroffer(self, counteroffer_id: str):
        row = self._one("business_counteroffers", counteroffer_id)
        return self._counteroffer_with_negotiation(row) if row else None

    def list_counteroffers(self, negotiation_id: str):
        if self.get_negotiation(negotiation_id) is None:
            return []
        rows = self._rows("business_counteroffers", filters={"negotiation_id": negotiation_id},
                          order="created_at", desc=False)
        return [self._counteroffer_with_negotiation(row) for row in rows]

    def update_counteroffer(self, counteroffer: CounterofferRecord):
        prior = self.get_counteroffer(counteroffer.id)
        if prior is None:
            raise RuntimeError("Counteroffer is unavailable in the active organization.")
        action = counteroffer.status.value.lower()
        if action == "revised":
            return counteroffer
        if action not in {"accepted", "rejected"}:
            raise RuntimeError("Counteroffer state requires an approved atomic decision.")
        row = self._required_rpc("decide_business_counteroffer", {
            **self._actor_args(), "p_counteroffer_id": counteroffer.id,
            "p_action": action, "p_reason": counteroffer.review_comments,
            "p_idempotency_key": counteroffer.idempotency_key or
                f"counteroffer:{self.organization_id}:{counteroffer.id}:{action}:{self.context.user_id}",
        })
        return self._counteroffer_with_negotiation(row)

    def revise_counteroffer_atomic(self, predecessor_id: str, revised: CounterofferRecord):
        if self.get_counteroffer(predecessor_id) is None:
            raise RuntimeError("Counteroffer is unavailable in the active organization.")
        data = {"proposal_version": revised.proposal_version, "original_amount": str(revised.original_amount),
            "counteroffer_amount": str(revised.counteroffer_amount) if revised.counteroffer_amount is not None else None,
            "currency": revised.currency, "requested_scope_changes": revised.requested_scope_changes,
            "requested_timeline_changes": revised.requested_timeline_changes,
            "payment_term_changes": revised.payment_term_changes, "reason": revised.reason,
            "submitted_by_party": revised.submitted_by_party}
        key = f"counteroffer-revision:{self.organization_id}:{predecessor_id}:{self.context.user_id}:{revised.created_at.isoformat()}"
        row = self._required_rpc("revise_business_counteroffer", {
            **self._actor_args(), "p_counteroffer_id": predecessor_id,
            "p_data": data, "p_reason": revised.reason, "p_idempotency_key": key,
        })
        return self._counteroffer_with_negotiation(row)

    @staticmethod
    def _proposal_audit(row: Mapping[str, Any]) -> ProposalAuditRecord:
        state = row.get("after_state") or {}
        action = row.get("action", "")
        event = {
            "created": "proposal_created", "version_created": "proposal_version_created",
            "pricing_replaced": "pricing_updated", "pricing_requested": "pricing_approval_submitted",
            "pricing_approved": "pricing_approved", "pricing_rejected": "pricing_rejected",
            "negotiation_created": "negotiation_round_created", "submit": "proposal_submitted_for_approval",
            "negotiation_updated": "negotiation_updated", "counteroffer_created": "counteroffer_created",
            "counteroffer_accepted": "counteroffer_accepted", "counteroffer_rejected": "counteroffer_rejected",
            "counteroffer_revised": "counteroffer_revised", "details_updated": "proposal_edited",
            "shared": "proposal_sharing_recorded", "expired": "proposal_expired",
            "approve": "proposal_approved", "reject": "proposal_rejected", "ready": "proposal_marked_ready",
            "accept": "proposal_accepted", "withdraw": "proposal_withdrawn",
        }.get(action, action)
        entity_type = "pricing" if action.startswith("pricing_") else (
            "negotiation" if action.startswith("negotiation_") else "proposal")
        return ProposalAuditRecord(id=str(row["id"]), entity_type=entity_type,
            entity_id=str(state.get("id") or row["proposal_id"]), proposal_id=str(row["proposal_id"]),
            event_type=event, actor_user_id=str(row["actor_id"]) if row.get("actor_id") else None,
            description=event.replace("_", " ").capitalize(),
            metadata={"action": action}, created_at=row["created_at"])

    def add_proposal_audit(self, audit: ProposalAuditRecord):
        action = {
            "proposal_created": "created", "proposal_version_created": "version_created",
            "pricing_updated": "pricing_replaced", "pricing_approval_submitted": "pricing_requested",
            "pricing_approved": "pricing_approved", "pricing_rejected": "pricing_rejected",
            "negotiation_round_created": "negotiation_created",
            "proposal_submitted_for_approval": "submit", "proposal_approved": "approve",
            "proposal_rejected": "reject", "proposal_marked_ready": "ready",
            "proposal_accepted": "accept", "proposal_withdrawn": "withdraw",
            "proposal_edited": "details_updated", "proposal_sharing_recorded": "shared",
            "proposal_expired": "expired", "negotiation_updated": "negotiation_updated",
            "counteroffer_created": "counteroffer_created", "counteroffer_accepted": "counteroffer_accepted",
            "counteroffer_rejected": "counteroffer_rejected", "counteroffer_revised": "counteroffer_revised",
        }.get(audit.event_type)
        if action is None:
            raise RuntimeError("Proposal audit event must be appended by an atomic domain RPC.")
        rows = self._rows("business_proposal_audit", filters={"proposal_id": audit.proposal_id,
            "action": action}, order="created_at", desc=True)
        match = next((row for row in rows if row.get("actor_id") == self.context.user_id), None)
        if match is None:
            raise RuntimeError("The domain operation did not persist its audit event.")
        return self._proposal_audit(match)

    def list_proposal_audit(self, proposal_id: Optional[str] = None):
        rows = self._rows("business_proposal_audit", filters={"proposal_id": proposal_id},
                          order="created_at", desc=False)
        return [self._proposal_audit(row) for row in rows]

    def __getattr__(self, name: str):
        if name.startswith(("create_", "update_", "save_", "add_", "remove_", "replace_", "transition_", "close_", "reopen_", "set_", "request_", "decide_")):
            raise RuntimeError(f"Persistent operation {name} requires an implemented candidate-schema RPC.")
        raise AttributeError(name)
