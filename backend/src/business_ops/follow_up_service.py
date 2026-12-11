"""Follow-up scheduling, reminders, escalation, and safe execution."""

from datetime import datetime, timedelta, timezone
import threading
import uuid
from typing import Dict, List, Optional

from .models import (
    AutomationSettings,
    CommunicationChannel,
    CommunicationMode,
    ConversationRecord,
    ConversationStatus,
    DeliveryStatus,
    EscalationActionRequest,
    EscalationCreate,
    EscalationReason,
    EscalationRecord,
    EscalationSeverity,
    EscalationStatus,
    FollowUpApproveRequest,
    FollowUpCancelRequest,
    FollowUpConfig,
    FollowUpConfigUpdate,
    FollowUpCreate,
    FollowUpHistoryEntry,
    FollowUpListResponse,
    FollowUpAction,
    FollowUpMode,
    FollowUpRecord,
    FollowUpScheduleRequest,
    FollowUpStatus,
    InternalReminderListResponse,
    InternalReminderRecord,
    ReminderType,
    SendMessageRequest,
)
from .repository import CommunicationRepositoryProtocol, RepositoryInvariantError
from .contracts import (
    association_id_from_legacy_project_field,
    OutboundDeliveryAdapter,
    QualifiedOpportunityProvider,
)
from .context import TrustedBusinessContext
from .legacy_runtime import require_synthetic_test_runtime
from .authorization import BusinessAuthorizationError, require_service_binding, trusted_actor
from .notification_recipients import NotificationRecipientResolver, TenantNotificationDispatcher, dispatch_resolved_notification


class FollowUpError(Exception):
    pass


class FollowUpNotFoundError(FollowUpError):
    pass


class FollowUpBlockedError(FollowUpError):
    pass


class FollowUpAuthorizationError(FollowUpError):
    pass


class FollowUpService:
    def __init__(
        self,
        repository: CommunicationRepositoryProtocol,
        communication_service,
        opportunity_provider: QualifiedOpportunityProvider,
        delivery_adapters: Optional[Dict] = None,
        *,
        context: Optional[TrustedBusinessContext] = None,
        recipient_resolver: Optional[NotificationRecipientResolver] = None,
        notification_dispatcher: Optional[TenantNotificationDispatcher] = None,
    ) -> None:
        if context is None:
            require_synthetic_test_runtime()
        else:
            require_service_binding(context, repository, communication_service, opportunity_provider)
            if getattr(communication_service, "context", None) != context or getattr(opportunity_provider, "context", None) != context:
                raise BusinessAuthorizationError("Follow-up dependencies must use the exact trusted context.")
            if getattr(communication_service, "repository", None) is not repository:
                raise BusinessAuthorizationError("Follow-up and communication services must share one repository.")
        self.context = context
        self.repository = repository
        self.communication_service = communication_service
        self.opportunity_provider = opportunity_provider
        self.delivery_adapters = delivery_adapters or {}
        self.recipient_resolver = recipient_resolver
        self.notification_dispatcher = notification_dispatcher
        self._lock = threading.RLock()
        bind = getattr(communication_service, "bind_follow_up_service", None)
        if callable(bind):
            bind(self)

    @property
    def bound_organization_id(self) -> Optional[str]:
        return self.context.organization_id if self.context is not None else None

    def _actor(self, actor_user_id: Optional[str]) -> Optional[str]:
        return trusted_actor(self.context, actor_user_id)

    def _authorize_project(self, project_id: str, *, mutation: bool = False, admin_only: bool = False) -> None:
        if self.context is None:
            return
        if admin_only and self.context.role != "admin":
            raise FollowUpAuthorizationError("Organization Admin authority is required.")
        self.communication_service._authorize_project(project_id, mutation=mutation)

    def _authorize_follow_up(self, record: FollowUpRecord, *, mutation: bool = False) -> None:
        self._authorize_project(record.project_id, mutation=mutation)
        contact = self.repository.get_contact(record.contact_id)
        conversation = self.repository.get_conversation(record.conversation_id) if record.conversation_id else None
        if contact is None or contact.project_id != record.project_id:
            raise FollowUpNotFoundError("Follow-up relationship is unavailable in the active organization.")
        if conversation is not None and (conversation.project_id != record.project_id or conversation.contact_id != record.contact_id):
            raise FollowUpNotFoundError("Follow-up conversation relationship is invalid.")

    def _authorize_escalation(self, escalation: EscalationRecord, *, mutation: bool = False) -> None:
        if self.context is None:
            return
        if not escalation.project_id:
            raise FollowUpAuthorizationError("Escalation has no verified organization opportunity.")
        self._authorize_project(escalation.project_id, mutation=mutation)
        if escalation.contact_id:
            contact = self.repository.get_contact(escalation.contact_id)
            if contact is None or contact.project_id != escalation.project_id:
                raise FollowUpAuthorizationError("Escalation contact relationship is invalid.")
        if escalation.follow_up_id:
            follow_up = self.repository.get_follow_up(escalation.follow_up_id)
            if follow_up is None or follow_up.project_id != escalation.project_id:
                raise FollowUpAuthorizationError("Escalation follow-up relationship is invalid.")
        if self.context.role == "employee" and escalation.responsible_user_id != self.context.user_id:
            raise FollowUpAuthorizationError("Escalation is outside the current employee's responsibility.")

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _notify(
        self,
        title: str,
        message: str,
        reminder_type: ReminderType,
        *,
        project_id: Optional[str] = None,
        contact_id: Optional[str] = None,
        follow_up_id: Optional[str] = None,
        escalation_id: Optional[str] = None,
        responsible_user_id: Optional[str] = None,
        link: Optional[str] = None,
    ) -> InternalReminderRecord:
        if self.context is not None and self.recipient_resolver is not None and self.notification_dispatcher is not None:
            assignment = self.communication_service.assignment_repository.get_current_assignment(project_id) if project_id else None
            recipient_ids = (responsible_user_id or (assignment.assigned_to if assignment else None),)
            recipient_ids = tuple(value for value in recipient_ids if value)
            event_kind = "escalation" if escalation_id else "follow_up"
            try:
                dispatch_resolved_notification(
                    resolver=self.recipient_resolver,
                    dispatcher=self.notification_dispatcher,
                    context=self.context,
                    event_kind=event_kind,
                    requested_user_ids=recipient_ids,
                    title=title,
                    message=message,
                    notif_type=reminder_type.value,
                    link=link,
                )
            except Exception:
                # The scoped reminder is retained; absent authorized delivery
                # never falls back to a tenantless broadcast.
                pass
        now = datetime.now(timezone.utc)
        reminder = InternalReminderRecord(
            id=str(uuid.uuid4()),
            reminder_type=reminder_type,
            title=title,
            message=message,
            project_id=project_id,
            contact_id=contact_id,
            follow_up_id=follow_up_id,
            escalation_id=escalation_id,
            responsible_user_id=responsible_user_id,
            created_at=now,
        )
        stored = self.repository.create_reminder(reminder)
        # Legacy notifications have no organization ownership contract. Keep
        # the internal reminder record only; dispatch requires the explicit
        # tenant-scoped recipient resolver and dispatcher contract.
        return stored

    def get_config(self, project_id: str) -> Optional[FollowUpConfig]:
        self._authorize_project(project_id)
        return self.repository.get_follow_up_config(project_id)

    def update_config(
        self,
        project_id: str,
        payload: FollowUpConfigUpdate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> FollowUpConfig:
        actor_user_id = self._actor(actor_user_id)
        self._authorize_project(project_id, mutation=True, admin_only=True)
        existing = self.repository.get_follow_up_config(project_id)
        now = datetime.now(timezone.utc)
        updates = payload.model_dump(exclude_unset=True)
        if existing is None:
            existing = FollowUpConfig(
                project_id=project_id,
                enabled=True,
                mode=FollowUpMode.MANUAL,
                interval_hours=[72, 120, 168],
                max_retries=3,
                updated_at=now,
            )
        if "enabled" in updates:
            existing = existing.model_copy(update={"enabled": updates["enabled"]})
        if "mode" in updates:
            existing = existing.model_copy(update={"mode": updates["mode"]})
        if "interval_hours" in updates:
            intervals = updates["interval_hours"]
            if not intervals or any(value < 1 for value in intervals):
                raise FollowUpError("Follow-up intervals must contain positive hour values.")
            existing = existing.model_copy(update={"interval_hours": intervals})
        if "max_retries" in updates:
            existing = existing.model_copy(update={"max_retries": updates["max_retries"]})
        existing = existing.model_copy(
            update={"updated_by": actor_user_id, "updated_at": now}
        )
        return self.repository.save_follow_up_config(existing)

    def _stop_reason(self, project_id: str, contact_id: str) -> Optional[str]:
        settings = self.repository.get_automation_settings()
        override = self.repository.get_opportunity_override(project_id)
        contact = self.repository.get_contact(contact_id)
        contact_conversations: List[ConversationRecord] = []
        for channel in CommunicationChannel:
            conversation = self.repository.get_conversation_by_project_and_contact(
                project_id, contact_id, channel
            )
            if conversation is not None:
                contact_conversations.append(conversation)
        opportunity = self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(project_id)
        )

        if settings.global_paused:
            return "Global communication automation is paused."
        if override is not None and override.is_paused:
            return f"Opportunity '{project_id}' is paused."
        if opportunity is None:
            return f"Opportunity '{project_id}' was not found."
        if not opportunity.can_be_assigned:
            return f"Opportunity '{project_id}' is closed or inactive."
        if contact is None:
            return f"Contact '{contact_id}' was not found."
        if contact.opted_out or not contact.is_verified:
            return "Contact is opted out or ineligible."
        stopped_conversation = next(
            (
                row
                for row in contact_conversations
                if row.status
                in {
                    ConversationStatus.REPLIED,
                    ConversationStatus.DECLINED,
                    ConversationStatus.OPTED_OUT,
                    ConversationStatus.CLOSED,
                }
            ),
            None,
        )
        if stopped_conversation is not None:
            return f"Client conversation is '{stopped_conversation.status.value}'."
        return None

    def create_follow_up(
        self,
        payload: FollowUpCreate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> FollowUpRecord:
        actor_user_id = self._actor(actor_user_id)
        self._authorize_project(payload.project_id, mutation=True)
        with self._lock:
            now = datetime.now(timezone.utc)
            if payload.idempotency_key:
                existing = self.repository.find_follow_up_by_idempotency_key(
                    payload.project_id, payload.idempotency_key
                )
                if existing is not None:
                    return existing
            due_at = self._utc(payload.due_at) if payload.due_at else now + timedelta(
                hours=payload.interval_hours if payload.interval_hours is not None else 72
            )
            conversation = self.repository.get_conversation_by_project_and_contact(
                payload.project_id, payload.contact_id, payload.channel
            )
            if (
                conversation is None
                or not conversation.initial_outreach_sent
                or conversation.last_outbound_at is None
                or conversation.status
                in {
                    ConversationStatus.REPLIED,
                    ConversationStatus.DECLINED,
                    ConversationStatus.OPTED_OUT,
                    ConversationStatus.CLOSED,
                }
            ):
                raise FollowUpBlockedError(
                    "A follow-up requires a confirmed outbound communication "
                    "for this contact and channel."
                )
            if self.context is not None and conversation.contact_id != payload.contact_id:
                raise FollowUpBlockedError("Follow-up contact does not match the verified conversation.")
            record = FollowUpRecord(
                id=str(uuid.uuid4()),
                project_id=payload.project_id,
                contact_id=payload.contact_id,
                conversation_id=conversation.id if conversation else None,
                stage=payload.stage,
                mode=payload.mode,
                status=FollowUpStatus.PENDING,
                due_at=due_at,
                channel=payload.channel,
                template_id=payload.template_id,
                subject=payload.subject,
                body=payload.body,
                context=payload.context,
                idempotency_key=payload.idempotency_key,
                max_retries=payload.max_retries,
                created_at=now,
                updated_at=now,
            )
            try:
                record = self.repository.create_follow_up(record)
            except RepositoryInvariantError as exc:
                raise FollowUpError(str(exc)) from exc

            history = FollowUpHistoryEntry(
                id=str(uuid.uuid4()),
                follow_up_id=record.id,
                action=FollowUpAction.CREATED,
                actor_user_id=actor_user_id,
                details=f"Scheduled for stage {record.stage}.",
                created_at=now,
            )
            record = record.model_copy(
                update={"history": [history], "updated_at": now}
            )
            record = self.repository.update_follow_up(record)
            if record.mode == FollowUpMode.MANUAL:
                self._notify(
                    "Follow-up awaiting approval",
                    f"Manual follow-up stage {record.stage} is pending approval.",
                    ReminderType.PENDING_APPROVAL,
                    project_id=record.project_id,
                    contact_id=record.contact_id,
                    follow_up_id=record.id,
                    responsible_user_id=actor_user_id,
                )
            return record

    schedule_follow_up = create_follow_up

    def approve_follow_up(
        self,
        follow_up_id: str,
        payload: FollowUpApproveRequest,
        *,
        context: TrustedBusinessContext,
    ) -> FollowUpRecord:
        if self.context is not None and context != self.context:
            raise FollowUpAuthorizationError("Caller context does not match the service identity.")
        if context.role not in {"admin", "employee"}:
            raise FollowUpAuthorizationError(
                "Only an authorized employee or administrator can approve follow-ups."
            )
        record = self.repository.get_follow_up(follow_up_id)
        if record is None:
            raise FollowUpNotFoundError(f"Follow-up '{follow_up_id}' was not found.")
        self._authorize_follow_up(record, mutation=True)
        now = datetime.now(timezone.utc)
        record = record.model_copy(update={
            "approved_by": context.user_id,
            "approved_at": now,
            "updated_at": now,
            "history": record.history + [FollowUpHistoryEntry(
                id=str(uuid.uuid4()),
                follow_up_id=record.id,
                action=FollowUpAction.APPROVED,
                actor_user_id=context.user_id,
                created_at=now,
            )],
        })
        record = self.repository.update_follow_up(record)
        if payload.execute:
            return self.execute_follow_up(follow_up_id, actor_user_id=context.user_id)
        return record

    def cancel_follow_up(
        self,
        follow_up_id: str,
        payload: Optional[FollowUpCancelRequest] = None,
        *,
        actor_user_id: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> FollowUpRecord:
        actor_user_id = self._actor(actor_user_id)
        record = self.repository.get_follow_up(follow_up_id)
        if record is None:
            raise FollowUpNotFoundError(f"Follow-up '{follow_up_id}' was not found.")
        self._authorize_follow_up(record, mutation=True)
        now = datetime.now(timezone.utc)
        final_reason = (
            payload.reason if payload else reason or "Cancelled by authorized employee."
        )
        record = record.model_copy(update={
            "status": FollowUpStatus.CANCELLED,
            "cancelled_at": now,
            "updated_at": now,
            "history": record.history + [FollowUpHistoryEntry(
                id=str(uuid.uuid4()),
                follow_up_id=record.id,
                action=FollowUpAction.CANCELLED,
                actor_user_id=actor_user_id,
                details=final_reason,
                created_at=now,
            )],
        })
        return self.repository.update_follow_up(record)

    def cancel_project_follow_ups(
        self,
        project_id: str,
        reason: str,
        *,
        contact_id: Optional[str] = None,
        actor_user_id: Optional[str] = None,
    ) -> int:
        """Cancel active follow-ups for an opportunity or one replied contact.

        When a client replies, all that contact's channels stop. Unrelated
        contacts on the same opportunity keep their own follow-up schedules.
        """
        self._authorize_project(project_id, mutation=True)
        actor_user_id = self._actor(actor_user_id)
        rows, _ = self.repository.list_follow_ups(
            project_id=project_id,
            contact_id=contact_id,
        )
        if self.context is not None and contact_id is not None:
            contact = self.repository.get_contact(contact_id)
            if contact is None or contact.project_id != project_id:
                raise FollowUpNotFoundError("Contact is outside the active opportunity.")
        changed = 0
        for row in rows:
            if row.status in {FollowUpStatus.PENDING, FollowUpStatus.DUE, FollowUpStatus.FAILED}:
                self.cancel_follow_up(row.id, reason=reason, actor_user_id=actor_user_id)
                changed += 1
        return changed

    def list_follow_ups(
        self,
        *,
        project_id: Optional[str] = None,
        contact_id: Optional[str] = None,
        status: Optional[FollowUpStatus] = None,
        overdue_only: bool = False,
        upcoming_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> FollowUpListResponse:
        if self.context is not None and project_id is not None:
            self._authorize_project(project_id)
        rows, total = self.repository.list_follow_ups(
            project_id=project_id,
            contact_id=contact_id,
            status=status,
            overdue_only=overdue_only,
            upcoming_only=upcoming_only,
            limit=limit,
            offset=offset,
        )
        if self.context is not None:
            visible = []
            for row in rows:
                try:
                    self._authorize_follow_up(row)
                except (BusinessAuthorizationError, FollowUpNotFoundError, FollowUpAuthorizationError):
                    continue
                visible.append(row)
            rows, total = visible, len(visible)
        return FollowUpListResponse(follow_ups=rows, total=total)

    def execute_follow_up(
        self,
        follow_up_id: str,
        *,
        actor_user_id: Optional[str] = None,
    ) -> FollowUpRecord:
        actor_user_id = self._actor(actor_user_id)
        with self._lock:
            record = self.repository.get_follow_up(follow_up_id)
            if record is None:
                raise FollowUpNotFoundError(f"Follow-up '{follow_up_id}' was not found.")
            self._authorize_follow_up(record, mutation=True)
            if record.status in {FollowUpStatus.SENT, FollowUpStatus.CANCELLED, FollowUpStatus.SKIPPED}:
                return record

            now = datetime.now(timezone.utc)
            stop_reason = self._stop_reason(record.project_id, record.contact_id)
            if stop_reason:
                record = record.model_copy(update={
                    "status": FollowUpStatus.CANCELLED,
                    "cancelled_at": now,
                    "last_error": stop_reason,
                    "updated_at": now,
                })
                record = self.repository.update_follow_up(record)
                return record

            settings = self.repository.get_automation_settings()
            override = self.repository.get_opportunity_override(record.project_id)
            effective_mode = (
                override.mode_override
                if override and override.mode_override is not None
                else settings.communication_mode
            )
            if record.mode == FollowUpMode.MANUAL:
                if record.approved_at is None:
                    raise FollowUpBlockedError("Manual follow-up requires employee approval.")
            elif (
                effective_mode != CommunicationMode.AUTOMATIC
                or not settings.automatic_sending_enabled
            ):
                return record

            if record.execution_started_at is not None:
                elapsed = now - self._utc(record.execution_started_at)
                if elapsed.total_seconds() < 300:
                    raise FollowUpBlockedError("Follow-up execution is already in progress.")

            record = record.model_copy(update={
                "execution_started_at": now,
                "status": FollowUpStatus.DUE,
                "updated_at": now,
            })
            record = self.repository.update_follow_up(record)

            conversation = self.repository.get_conversation_by_project_and_contact(
                record.project_id, record.contact_id, record.channel
            )
            if conversation is None:
                record = record.model_copy(update={
                    "status": FollowUpStatus.FAILED,
                    "last_error": "Client conversation was not found.",
                    "execution_started_at": None,
                    "retry_count": record.retry_count + 1,
                    "updated_at": datetime.now(timezone.utc),
                })
                self.repository.update_follow_up(record)
                self._notify(
                    "Follow-up delivery failed",
                    record.last_error,
                    ReminderType.FAILED_DELIVERY,
                    project_id=record.project_id,
                    contact_id=record.contact_id,
                    follow_up_id=record.id,
                )
                return record

            try:
                response = self.communication_service.send_conversation_message(
                    conversation.id,
                    SendMessageRequest(
                        channel=conversation.channel,
                        message_kind="follow_up",
                        template_id=record.template_id,
                        subject=record.subject,
                        body=record.body,
                        context=record.context,
                        idempotency_key=record.idempotency_key,
                        mark_manual_sent=record.mode == FollowUpMode.MANUAL,
                    ),
                    actor_user_id=actor_user_id,
                )
                message_status = response.message.delivery_status
                if not response.message.sent_at and message_status not in {
                    DeliveryStatus.DRY_RUN_SENT,
                    DeliveryStatus.SENT,
                    DeliveryStatus.DELIVERED,
                    DeliveryStatus.MANUAL_SENT,
                }:
                    raise FollowUpBlockedError(
                        response.message.manual_action_reason or "Delivery requires manual handling."
                    )
                completed = datetime.now(timezone.utc)
                record = record.model_copy(update={
                    "status": FollowUpStatus.SENT,
                    "sent_at": completed,
                    "execution_started_at": None,
                    "last_error": None,
                    "external_message_id": response.message.external_message_id,
                    "updated_at": completed,
                })
                record = record.model_copy(update={
                    "history": record.history + [FollowUpHistoryEntry(
                        id=str(uuid.uuid4()),
                        follow_up_id=record.id,
                        action=FollowUpAction.SENT,
                        actor_user_id=actor_user_id,
                        created_at=completed,
                    )],
                })
                return self.repository.update_follow_up(record)
            except Exception as exc:
                completed = datetime.now(timezone.utc)
                retry_count = record.retry_count + 1
                record = record.model_copy(update={
                    "status": FollowUpStatus.FAILED,
                    "retry_count": retry_count,
                    "execution_started_at": None,
                    "last_error": str(exc),
                    "updated_at": completed,
                })
                record = self.repository.update_follow_up(record)
                self._notify(
                    "Follow-up delivery failed",
                    str(exc),
                    ReminderType.FAILED_DELIVERY,
                    project_id=record.project_id,
                    contact_id=record.contact_id,
                    follow_up_id=record.id,
                )
                if retry_count >= record.max_retries:
                    self.create_escalation(
                        EscalationCreate(
                            reason=EscalationReason.REPEATED_DELIVERY_FAILURE,
                            severity=EscalationSeverity.HIGH,
                            project_id=record.project_id,
                            contact_id=record.contact_id,
                            follow_up_id=record.id,
                            details=f"Delivery failed after {retry_count} attempts.",
                        )
                    )
                return record

    def execute_due_follow_ups(self) -> FollowUpListResponse:
        if self.context is not None:
            raise FollowUpAuthorizationError("Bulk due-follow-up execution is available only to an approved worker.")
        now = datetime.now(timezone.utc)
        rows, _ = self.repository.list_follow_ups(limit=1000)
        executed = []
        for record in rows:
            if (
                record.status in {FollowUpStatus.PENDING, FollowUpStatus.DUE, FollowUpStatus.FAILED}
                and self._utc(record.due_at) <= now
                and record.retry_count <= record.max_retries
            ):
                reminder_type = (
                    ReminderType.OVERDUE_FOLLOW_UP
                    if self._utc(record.due_at) < now
                    else ReminderType.DUE_FOLLOW_UP
                )
                self._notify(
                    "Follow-up due",
                    f"Follow-up stage {record.stage} is due.",
                    reminder_type,
                    project_id=record.project_id,
                    contact_id=record.contact_id,
                    follow_up_id=record.id,
                )
                executed.append(self.execute_follow_up(record.id))
        return FollowUpListResponse(follow_ups=executed, total=len(executed))

    def list_reminders(
        self,
        *,
        responsible_user_id: Optional[str] = None,
        unread_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> InternalReminderListResponse:
        if self.context is not None:
            if responsible_user_id not in (None, self.context.user_id):
                raise FollowUpAuthorizationError("Reminder listing cannot target another employee.")
            responsible_user_id = self.context.user_id
        rows, total = self.repository.list_reminders(
            responsible_user_id=responsible_user_id,
            unread_only=unread_only,
            limit=limit,
            offset=offset,
        )
        return InternalReminderListResponse(reminders=rows, total=total)

    def mark_reminder_read(
        self,
        reminder_id: str,
        *,
        context: TrustedBusinessContext,
    ) -> InternalReminderRecord:
        if not isinstance(context, TrustedBusinessContext) or (self.context is not None and context != self.context):
            raise FollowUpAuthorizationError(
                "A verified organization membership is required."
            )
        try:
            reminder = self.repository.mark_reminder_read(
                reminder_id,
                context.user_id,
            )
        except PermissionError as exc:
            raise FollowUpAuthorizationError(
                "Reminder is not assigned to the current user."
            ) from exc
        if reminder is None:
            raise FollowUpNotFoundError(
                f"Reminder '{reminder_id}' was not found."
            )
        return reminder

    def create_escalation(self, payload: EscalationCreate) -> EscalationRecord:
        self._actor(None)
        if self.context is not None and not payload.project_id:
            raise FollowUpAuthorizationError("Tenant-scoped escalation requires an organization opportunity.")
        if payload.project_id:
            self._authorize_project(payload.project_id, mutation=True)
        if self.context is not None and payload.responsible_user_id not in (None, self.context.user_id):
            # A request cannot route an escalation to an arbitrary user. The
            # notification resolver may separately validate an authorized recipient.
            raise FollowUpAuthorizationError("Escalation recipient must be resolved by trusted policy.")
        if self.context is not None and payload.contact_id:
            contact = self.repository.get_contact(payload.contact_id)
            if contact is None or contact.project_id != payload.project_id:
                raise FollowUpAuthorizationError("Escalation contact is outside the active opportunity.")
        if self.context is not None and payload.follow_up_id:
            follow_up = self.repository.get_follow_up(payload.follow_up_id)
            if follow_up is None or follow_up.project_id != payload.project_id or (payload.contact_id and follow_up.contact_id != payload.contact_id):
                raise FollowUpAuthorizationError("Escalation follow-up relationship is invalid.")
        now = datetime.now(timezone.utc)
        escalation = EscalationRecord(
            id=str(uuid.uuid4()),
            reason=payload.reason,
            severity=payload.severity,
            responsible_user_id=(self.context.user_id if self.context is not None else payload.responsible_user_id),
            project_id=payload.project_id,
            contact_id=payload.contact_id,
            follow_up_id=payload.follow_up_id,
            status=EscalationStatus.ACTIVE,
            details=payload.details,
            created_at=now,
            updated_at=now,
        )
        try:
            escalation = self.repository.create_escalation(escalation)
        except RepositoryInvariantError:
            raise FollowUpError("A duplicate active escalation already exists for this issue.")
        self._notify(
            "Escalation requires attention",
            payload.details or f"{payload.reason.value} escalation.",
            ReminderType.OPPORTUNITY_ATTENTION,
            project_id=payload.project_id,
            contact_id=payload.contact_id,
            follow_up_id=payload.follow_up_id,
            escalation_id=escalation.id,
            responsible_user_id=escalation.responsible_user_id,
        )
        return escalation

    def acknowledge_escalation(
        self,
        escalation_id: str,
        payload: Optional[EscalationActionRequest] = None,
        *,
        actor_user_id: Optional[str] = None,
    ) -> EscalationRecord:
        actor_user_id = self._actor(actor_user_id)
        escalation = self.repository.get_escalation(escalation_id)
        if escalation is None:
            raise FollowUpError(f"Escalation '{escalation_id}' was not found.")
        self._authorize_escalation(escalation, mutation=True)
        now = datetime.now(timezone.utc)
        actor = actor_user_id
        escalation = escalation.model_copy(update={
            "status": EscalationStatus.ACKNOWLEDGED,
            "acknowledged_by": actor,
            "acknowledged_at": now,
            "updated_at": now,
            "history": escalation.history + [{"action": "acknowledged", "at": now.isoformat()}],
        })
        return self.repository.update_escalation(escalation)

    def resolve_escalation(
        self,
        escalation_id: str,
        payload: Optional[EscalationActionRequest] = None,
        *,
        actor_user_id: Optional[str] = None,
        resolution: Optional[str] = None,
    ) -> EscalationRecord:
        actor_user_id = self._actor(actor_user_id)
        escalation = self.repository.get_escalation(escalation_id)
        if escalation is None:
            raise FollowUpError(f"Escalation '{escalation_id}' was not found.")
        self._authorize_escalation(escalation, mutation=True)
        now = datetime.now(timezone.utc)
        actor = actor_user_id
        final_resolution = (
            resolution
            or (payload.resolution if payload else None)
            or "Resolved."
        )
        escalation = escalation.model_copy(update={
            "status": EscalationStatus.RESOLVED,
            "resolved_by": actor,
            "resolved_at": now,
            "resolution": final_resolution,
            "updated_at": now,
            "history": escalation.history + [{"action": "resolved", "at": now.isoformat()}],
        })
        return self.repository.update_escalation(escalation)
