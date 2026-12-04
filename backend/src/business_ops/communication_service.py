"""
Outreach and Communication Management Service (Member 4 — Prompt 3).

Coordinates:
- Opportunity contact management (without assuming scraped contacts are verified)
- Global & per-opportunity communication modes and pause controls
- Platform capability checks before automated platform messaging
- Dry-run/mock outbound delivery (never sends real external messages)
- Duplicate outreach & idempotency enforcement
- Daily sending limits
- Opt-out enforcement
- Inbound reply recording
- Separation of external client messages from internal notifications
"""

from datetime import datetime, timezone
import threading
from typing import Dict, Optional, Tuple
import uuid

from .contracts import (
    MockEmailDeliveryAdapter,
    MockPlatformMessageAdapter,
    OutboundDeliveryAdapter,
    PlatformCapabilityProvider,
    QualifiedOpportunityProvider,
    TeamProvider,
)
from .models import (
    AssignmentStatus,
    AutomationSettings,
    AutomationSettingsUpdate,
    CommunicationChannel,
    CommunicationMode,
    ContactCreate,
    ContactListResponse,
    ContactRecord,
    ContactUpdate,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationRecord,
    ConversationStatus,
    DeliveryStatus,
    InboundReplyRequest,
    MessageDirection,
    MessageKind,
    MessageRecord,
    OpportunityAutomationOverride,
    OpportunityAutomationOverrideUpdate,
    OutreachRequest,
    OutreachResponse,
    ReminderType,
    SendMessageRequest,
)
from .repository import (
    AssignmentRepositoryProtocol,
    CommunicationRepositoryProtocol,
    RepositoryInvariantError,
)
from .template_service import TemplateService


class CommunicationError(Exception):
    """Base error for Outreach & Communication operations."""


class CommunicationOpportunityNotFoundError(CommunicationError):
    """Raised when the target opportunity does not exist."""


class ContactNotFoundError(CommunicationError):
    """Raised when a contact cannot be resolved."""


class DuplicateContactError(CommunicationError):
    """Raised when creating/updating a duplicate contact for the same project."""


class ConversationNotFoundError(CommunicationError):
    """Raised when a conversation ID does not exist."""


class MissingAssignedOwnerError(CommunicationError):
    """Raised when outreach is attempted on an unassigned/queued opportunity."""


class ContactOptedOutError(CommunicationError):
    """Raised when attempting outbound communication to an opted-out contact."""


class DuplicateOutreachError(CommunicationError):
    """Raised when initial outreach has already been sent or queued."""


class AutomationPausedError(CommunicationError):
    """Raised when global or per-opportunity automation is paused."""


class ChannelNotPermittedError(CommunicationError):
    """Raised when a requested channel is disallowed by automation settings."""


class DailyLimitExceededError(CommunicationError):
    """Raised when outbound sends reach the configured daily sending limit."""


class InvalidCommunicationRequestError(CommunicationError):
    """Raised for invalid message content, contact/project mismatch, or closed thread."""


class CommunicationService:
    """Orchestrates compliant outreach, contacts, automation controls, and replies."""

    def __init__(
        self,
        repository: CommunicationRepositoryProtocol,
        assignment_repository: AssignmentRepositoryProtocol,
        opportunity_provider: QualifiedOpportunityProvider,
        platform_capability_provider: PlatformCapabilityProvider,
        template_service: TemplateService,
        team_provider: Optional[TeamProvider] = None,
        delivery_adapters: Optional[
            Dict[CommunicationChannel, OutboundDeliveryAdapter]
        ] = None,
        follow_up_service: Optional[object] = None,
    ) -> None:
        self.repository = repository
        self.assignment_repository = assignment_repository
        self.opportunity_provider = opportunity_provider
        self.platform_capability_provider = platform_capability_provider
        self.template_service = template_service
        self.team_provider = team_provider
        self.follow_up_service = follow_up_service
        self.delivery_adapters: Dict[CommunicationChannel, OutboundDeliveryAdapter] = (
            dict(delivery_adapters)
            if delivery_adapters is not None
            else {
                CommunicationChannel.PLATFORM: MockPlatformMessageAdapter(),
                CommunicationChannel.EMAIL: MockEmailDeliveryAdapter(),
            }
        )
        self._lock = threading.RLock()

    # ============================================================
    # CONTACT MANAGEMENT
    # ============================================================

    def create_contact(self, payload: ContactCreate) -> ContactRecord:
        opp = self.opportunity_provider.get_opportunity(payload.project_id.strip())
        if opp is None:
            raise CommunicationOpportunityNotFoundError(
                f"Opportunity '{payload.project_id}' was not found."
            )

        now = datetime.now(timezone.utc)
        record = ContactRecord(
            id=str(uuid.uuid4()),
            project_id=payload.project_id.strip(),
            name=payload.name.strip(),
            email=payload.email,
            platform_handle=(
                payload.platform_handle.strip() if payload.platform_handle else None
            ),
            platform_key=(
                payload.platform_key.strip().lower()
                if payload.platform_key
                else None
            ),
            source_name=(
                payload.source_name.strip()
                if payload.source_name
                else opp.source_name
            ),
            is_verified=payload.is_verified,
            opted_out=payload.opted_out,
            opted_out_at=now if payload.opted_out else None,
            created_at=now,
            updated_at=now,
        )
        try:
            return self.repository.create_contact(record)
        except RepositoryInvariantError as exc:
            raise DuplicateContactError(str(exc)) from exc

    def list_contacts(
        self,
        *,
        project_id: Optional[str] = None,
        verified_only: bool = False,
        opted_out: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ContactListResponse:
        contacts, total = self.repository.list_contacts(
            project_id=project_id,
            verified_only=verified_only,
            opted_out=opted_out,
            limit=limit,
            offset=offset,
        )
        return ContactListResponse(contacts=contacts, total=total)

    def update_contact(
        self, contact_id: str, payload: ContactUpdate
    ) -> ContactRecord:
        existing = self.repository.get_contact(contact_id)
        if existing is None:
            raise ContactNotFoundError(f"Contact '{contact_id}' was not found.")

        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            raise InvalidCommunicationRequestError(
                "At least one contact field must be provided."
            )

        if "name" in updates and updates["name"] is not None:
            updates["name"] = updates["name"].strip()
        if "platform_handle" in updates and updates["platform_handle"] is not None:
            updates["platform_handle"] = updates["platform_handle"].strip() or None
        if "platform_key" in updates and updates["platform_key"] is not None:
            updates["platform_key"] = updates["platform_key"].strip().lower() or None
        if "source_name" in updates and updates["source_name"] is not None:
            updates["source_name"] = updates["source_name"].strip() or None

        now = datetime.now(timezone.utc)
        if "opted_out" in updates:
            if updates["opted_out"] and not existing.opted_out:
                updates["opted_out_at"] = now
            elif not updates["opted_out"]:
                updates["opted_out_at"] = None

        updates["updated_at"] = now
        updated = existing.model_copy(update=updates)
        try:
            saved = self.repository.update_contact(updated)
        except RepositoryInvariantError as exc:
            raise DuplicateContactError(str(exc)) from exc

        if saved.opted_out:
            conv = self.repository.get_conversation_by_project_and_contact(
                saved.project_id, saved.id
            )
            if conv is not None and conv.status != ConversationStatus.OPTED_OUT:
                self.repository.update_conversation(
                    conv.model_copy(
                        update={
                            "status": ConversationStatus.OPTED_OUT,
                            "updated_at": now,
                        }
                    )
                )

        return saved

    # ============================================================
    # AUTOMATION SETTINGS & PER-OPPORTUNITY OVERRIDES
    # ============================================================

    def get_automation_settings(self) -> AutomationSettings:
        return self.repository.get_automation_settings()

    def update_automation_settings(
        self,
        payload: AutomationSettingsUpdate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> AutomationSettings:
        current = self.repository.get_automation_settings()
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            raise InvalidCommunicationRequestError(
                "At least one automation setting must be provided."
            )

        if "permitted_channels" in updates and updates["permitted_channels"] is not None:
            deduped = []
            for ch in updates["permitted_channels"]:
                if ch not in deduped:
                    deduped.append(ch)
            if not deduped:
                raise InvalidCommunicationRequestError(
                    "permitted_channels cannot be empty."
                )
            updates["permitted_channels"] = deduped

        # If caller switches communication_mode to AUTOMATIC without explicitly
        # passing automatic_sending_enabled, enable automatic sending explicitly.
        if (
            updates.get("communication_mode") == CommunicationMode.AUTOMATIC
            and "automatic_sending_enabled" not in updates
        ):
            updates["automatic_sending_enabled"] = True
        elif (
            updates.get("communication_mode") == CommunicationMode.MANUAL
            and "automatic_sending_enabled" not in updates
        ):
            updates["automatic_sending_enabled"] = False

        updates["updated_by"] = actor_user_id
        updates["updated_at"] = datetime.now(timezone.utc)
        return self.repository.save_automation_settings(
            current.model_copy(update=updates)
        )

    def pause_global(
        self, *, actor_user_id: Optional[str] = None
    ) -> AutomationSettings:
        current = self.repository.get_automation_settings()
        settings = self.repository.save_automation_settings(
            current.model_copy(
                update={
                    "global_paused": True,
                    "updated_by": actor_user_id,
                    "updated_at": datetime.now(timezone.utc),
                }
            )
        )
        if self.follow_up_service is not None:
            rows, _ = self.repository.list_follow_ups(limit=10000)
            for row in rows:
                if row.status in ("pending", "due", "failed"):
                    self.follow_up_service.cancel_follow_up(
                        row.id,
                        reason="Global communication automation was paused.",
                        actor_user_id=actor_user_id,
                    )
        return settings

    def resume_global(
        self, *, actor_user_id: Optional[str] = None
    ) -> AutomationSettings:
        current = self.repository.get_automation_settings()
        return self.repository.save_automation_settings(
            current.model_copy(
                update={
                    "global_paused": False,
                    "updated_by": actor_user_id,
                    "updated_at": datetime.now(timezone.utc),
                }
            )
        )

    def set_opportunity_override(
        self,
        project_id: str,
        payload: OpportunityAutomationOverrideUpdate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> OpportunityAutomationOverride:
        if self.opportunity_provider.get_opportunity(project_id) is None:
            raise CommunicationOpportunityNotFoundError(
                f"Opportunity '{project_id}' was not found."
            )

        existing = self.repository.get_opportunity_override(project_id)
        now = datetime.now(timezone.utc)
        if existing is None:
            existing = OpportunityAutomationOverride(
                project_id=project_id,
                is_paused=False,
                updated_at=now,
            )

        updates = payload.model_dump(exclude_unset=True)
        if (
            "permitted_channels_override" in updates
            and updates["permitted_channels_override"] is not None
            and len(updates["permitted_channels_override"]) == 0
        ):
            raise InvalidCommunicationRequestError(
                "permitted_channels_override cannot be empty when specified."
            )
        updates["updated_by"] = actor_user_id
        updates["updated_at"] = now
        override = self.repository.save_opportunity_override(
            existing.model_copy(update=updates)
        )
        if override.is_paused and self.follow_up_service is not None:
            self.follow_up_service.cancel_project_follow_ups(
                project_id,
                f"Opportunity '{project_id}' automation was paused.",
            )
        return override

    # ============================================================
    # CONVERSATIONS & OUTREACH DISPATCH
    # ============================================================

    def _resolve_contact_for_project(
        self, project_id: str, contact_id: Optional[str]
    ) -> ContactRecord:
        if contact_id:
            contact = self.repository.get_contact(contact_id)
            if contact is None:
                raise ContactNotFoundError(f"Contact '{contact_id}' was not found.")
            if contact.project_id != project_id:
                raise InvalidCommunicationRequestError(
                    f"Contact '{contact_id}' does not belong to project '{project_id}'."
                )
            return contact

        contacts, _ = self.repository.list_contacts(project_id=project_id, limit=10)
        if not contacts:
            raise ContactNotFoundError(
                f"No contact exists for opportunity '{project_id}'. "
                "Create a contact before initiating outreach."
            )
        return contacts[0]

    def _resolve_assigned_owner(self, project_id: str) -> str:
        assignment = self.assignment_repository.get_current_assignment(project_id)
        if (
            assignment is None
            or assignment.status != AssignmentStatus.ACTIVE
            or not assignment.assigned_to
        ):
            raise MissingAssignedOwnerError(
                f"Opportunity '{project_id}' must have an active assigned owner "
                "before initiating client communication."
            )
        return assignment.assigned_to

    def _resolve_content(
        self,
        *,
        project_id: str,
        contact_id: str,
        owner_user_id: Optional[str],
        template_id: Optional[str],
        subject: Optional[str],
        body: Optional[str],
        context: Dict[str, str],
    ) -> Tuple[Optional[str], Optional[int], Optional[str], str, list[str]]:
        if template_id:
            owner_name = None
            if owner_user_id and self.team_provider is not None:
                member = self.team_provider.get_member(owner_user_id)
                if member is not None:
                    owner_name = member.name

            tpl, rendered_subject, rendered_body, kb_ids = (
                self.template_service.render_template(
                    template_id,
                    context=context,
                    project_id=project_id,
                    contact_id=contact_id,
                    owner_name=owner_name,
                )
            )
            return (
                tpl.id,
                tpl.version,
                subject if subject is not None else rendered_subject,
                rendered_body,
                kb_ids,
            )

        if not body or not body.strip():
            raise InvalidCommunicationRequestError(
                "Either template_id or non-empty message body is required."
            )
        return None, None, subject, body.strip(), []

    def _execute_outbound_delivery(
        self,
        *,
        project_id: str,
        platform_key: str,
        contact: ContactRecord,
        channel: CommunicationChannel,
        subject: Optional[str],
        body: str,
        mark_manual_sent: bool,
    ) -> Tuple[DeliveryStatus, Optional[str], bool, Optional[str], Optional[datetime]]:
        settings = self.repository.get_automation_settings()
        override = self.repository.get_opportunity_override(project_id)

        permitted_channels = (
            override.permitted_channels_override
            if override is not None and override.permitted_channels_override is not None
            else settings.permitted_channels
        )
        if channel not in permitted_channels:
            raise ChannelNotPermittedError(
                f"Channel '{channel.value}' is not permitted for outreach."
            )

        now = datetime.now(timezone.utc)

        # Manual channel or explicit manual communication logging
        if channel == CommunicationChannel.MANUAL or mark_manual_sent:
            if mark_manual_sent:
                return DeliveryStatus.MANUAL_SENT, None, False, None, now
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "Manual outreach pending human execution.",
                None,
            )

        # Automated channel path (EMAIL or PLATFORM)
        if settings.global_paused:
            raise AutomationPausedError(
                "Global communication automation is currently paused."
            )
        if override is not None and override.is_paused:
            raise AutomationPausedError(
                f"Communication automation is paused for opportunity '{project_id}'."
            )

        effective_mode = (
            override.mode_override
            if override is not None and override.mode_override is not None
            else settings.communication_mode
        )
        if (
            effective_mode != CommunicationMode.AUTOMATIC
            or not settings.automatic_sending_enabled
        ):
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "Communication mode is manual (automatic sending is disabled).",
                None,
            )

        # Enforce daily sending limit before calling any delivery adapter
        sent_today = self.repository.count_outbound_sent_on_date(now.date())
        if sent_today >= settings.daily_sending_limit:
            raise DailyLimitExceededError(
                f"Daily outbound sending limit reached ({sent_today}/{settings.daily_sending_limit})."
            )

        if channel == CommunicationChannel.PLATFORM:
            decision = self.platform_capability_provider.supports_capability(
                platform_key, "send_messages"
            )
            if not decision.is_automated:
                return (
                    DeliveryStatus.MANUAL_PENDING,
                    None,
                    True,
                    decision.reason,
                    None,
                )

            recipient = contact.platform_handle or contact.name
            adapter = self.delivery_adapters.get(CommunicationChannel.PLATFORM)
            if adapter is None:
                return (
                    DeliveryStatus.MANUAL_PENDING,
                    None,
                    True,
                    "No platform delivery adapter configured; manual handling required.",
                    None,
                )
            result = adapter.send(
                recipient=recipient,
                subject=subject,
                body=body,
                metadata={"project_id": project_id, "platform_key": platform_key},
            )
            return (
                result.delivery_status,
                result.external_message_id,
                False,
                None,
                now if result.delivered else None,
            )

        # Email channel requires verified contact email address
        if not contact.email or not contact.is_verified:
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "Contact email is missing or not verified as legitimate; manual verification required.",
                None,
            )

        adapter = self.delivery_adapters.get(CommunicationChannel.EMAIL)
        if adapter is None:
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "No email delivery adapter configured; manual handling required.",
                None,
            )
        result = adapter.send(
            recipient=contact.email,
            subject=subject,
            body=body,
            metadata={"project_id": project_id, "contact_id": contact.id},
        )
        return (
            result.delivery_status,
            result.external_message_id,
            False,
            None,
            now if result.delivered else None,
        )

    def trigger_outreach(
        self,
        project_id: str,
        payload: OutreachRequest,
        *,
        actor_user_id: Optional[str] = None,
    ) -> OutreachResponse:
        """
        Initiate initial outreach for an assigned opportunity.

        Respects idempotency keys, duplicate outreach prevention, contact
        opt-out, automation mode/pauses, platform capabilities, and daily limits.
        """
        with self._lock:
            opp = self.opportunity_provider.get_opportunity(project_id)
            if opp is None:
                raise CommunicationOpportunityNotFoundError(
                    f"Opportunity '{project_id}' was not found."
                )

            if payload.idempotency_key:
                existing_msg = self.repository.find_message_by_idempotency_key(
                    project_id, payload.idempotency_key
                )
                if existing_msg is not None:
                    conv = self.repository.get_conversation(existing_msg.conversation_id)
                    assert conv is not None
                    return OutreachResponse(
                        conversation=conv,
                        message=existing_msg,
                        idempotent_replay=True,
                    )

            owner_user_id = self._resolve_assigned_owner(project_id)
            contact = self._resolve_contact_for_project(
                project_id, payload.contact_id
            )
            if contact.opted_out:
                raise ContactOptedOutError(
                    f"Contact '{contact.name}' has opted out of communication."
                )

            conversation = self.repository.get_conversation_by_project_and_contact(
                project_id, contact.id
            )
            if (
                self.repository.has_initial_outreach(project_id, contact.id)
                or (conversation is not None and conversation.initial_outreach_sent)
            ):
                raise DuplicateOutreachError(
                    f"Initial outreach has already been initiated for project "
                    f"'{project_id}' and contact '{contact.id}'."
                )

            tpl_id, tpl_ver, rendered_subject, rendered_body, kb_ids = (
                self._resolve_content(
                    project_id=project_id,
                    contact_id=contact.id,
                    owner_user_id=owner_user_id,
                    template_id=payload.template_id,
                    subject=payload.subject,
                    body=payload.body,
                    context=payload.context,
                )
            )

            platform_key = (
                contact.platform_key
                or opp.source_name
                or "unknown"
            ).strip().lower()

            (
                delivery_status,
                external_id,
                requires_manual,
                manual_reason,
                sent_at,
            ) = self._execute_outbound_delivery(
                project_id=project_id,
                platform_key=platform_key,
                contact=contact,
                channel=payload.channel,
                subject=rendered_subject,
                body=rendered_body,
                mark_manual_sent=payload.mark_manual_sent,
            )

            now = datetime.now(timezone.utc)
            if conversation is None:
                conversation = self.repository.create_conversation(
                    ConversationRecord(
                        id=str(uuid.uuid4()),
                        project_id=project_id,
                        contact_id=contact.id,
                        owner_user_id=owner_user_id,
                        channel=payload.channel,
                        status=ConversationStatus.OPEN,
                        initial_outreach_sent=False,
                        created_at=now,
                        updated_at=now,
                    )
                )

            message = self.repository.create_message(
                MessageRecord(
                    id=str(uuid.uuid4()),
                    conversation_id=conversation.id,
                    project_id=project_id,
                    contact_id=contact.id,
                    direction=MessageDirection.OUTBOUND,
                    message_kind=MessageKind.INTRODUCTION,
                    channel=payload.channel,
                    audience="external_client",
                    template_id=tpl_id,
                    template_version=tpl_ver,
                    subject=rendered_subject,
                    body=rendered_body,
                    sender_user_id=actor_user_id,
                    delivery_status=delivery_status,
                    idempotency_key=payload.idempotency_key,
                    external_message_id=external_id,
                    knowledge_entry_ids=kb_ids,
                    requires_manual_action=requires_manual,
                    manual_action_reason=manual_reason,
                    sent_at=sent_at,
                    created_at=now,
                )
            )

            dispatched = delivery_status in (
                DeliveryStatus.DRY_RUN_SENT,
                DeliveryStatus.SENT,
                DeliveryStatus.DELIVERED,
                DeliveryStatus.MANUAL_SENT,
            )
            updated_conv = self.repository.update_conversation(
                conversation.model_copy(
                    update={
                        "owner_user_id": owner_user_id,
                        "initial_outreach_sent": True,
                        "status": (
                            ConversationStatus.AWAITING_REPLY
                            if dispatched
                            else conversation.status
                        ),
                        "last_outbound_at": sent_at or conversation.last_outbound_at,
                        "updated_at": now,
                    }
                )
            )
            return OutreachResponse(
                conversation=updated_conv,
                message=message,
                idempotent_replay=False,
            )

    def send_conversation_message(
        self,
        conversation_id: str,
        payload: SendMessageRequest,
        *,
        actor_user_id: Optional[str] = None,
    ) -> OutreachResponse:
        """Send an outbound follow-on message or log a manual client message."""
        with self._lock:
            conversation = self.repository.get_conversation(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(
                    f"Conversation '{conversation_id}' was not found."
                )

            if payload.idempotency_key:
                existing_msg = self.repository.find_message_by_idempotency_key(
                    conversation.project_id, payload.idempotency_key
                )
                if existing_msg is not None:
                    return OutreachResponse(
                        conversation=conversation,
                        message=existing_msg,
                        idempotent_replay=True,
                    )

            contact = self.repository.get_contact(conversation.contact_id)
            if contact is None:
                raise ContactNotFoundError(
                    f"Contact '{conversation.contact_id}' was not found."
                )
            if contact.opted_out or conversation.status == ConversationStatus.OPTED_OUT:
                raise ContactOptedOutError(
                    f"Contact '{contact.name}' has opted out of communication."
                )

            if conversation.status in (
                ConversationStatus.DECLINED,
                ConversationStatus.CLOSED,
            ):
                raise InvalidCommunicationRequestError(
                    f"Cannot send outbound message in conversation status "
                    f"'{conversation.status.value}'."
                )

            opp = self.opportunity_provider.get_opportunity(conversation.project_id)
            channel = payload.channel or conversation.channel
            tpl_id, tpl_ver, rendered_subject, rendered_body, kb_ids = (
                self._resolve_content(
                    project_id=conversation.project_id,
                    contact_id=contact.id,
                    owner_user_id=conversation.owner_user_id,
                    template_id=payload.template_id,
                    subject=payload.subject,
                    body=payload.body,
                    context=payload.context,
                )
            )

            platform_key = (
                contact.platform_key
                or (opp.source_name if opp else None)
                or "unknown"
            ).strip().lower()

            (
                delivery_status,
                external_id,
                requires_manual,
                manual_reason,
                sent_at,
            ) = self._execute_outbound_delivery(
                project_id=conversation.project_id,
                platform_key=platform_key,
                contact=contact,
                channel=channel,
                subject=rendered_subject,
                body=rendered_body,
                mark_manual_sent=payload.mark_manual_sent,
            )

            now = datetime.now(timezone.utc)
            message = self.repository.create_message(
                MessageRecord(
                    id=str(uuid.uuid4()),
                    conversation_id=conversation.id,
                    project_id=conversation.project_id,
                    contact_id=contact.id,
                    direction=MessageDirection.OUTBOUND,
                    message_kind=payload.message_kind,
                    channel=channel,
                    audience="external_client",
                    template_id=tpl_id,
                    template_version=tpl_ver,
                    subject=rendered_subject,
                    body=rendered_body,
                    sender_user_id=actor_user_id,
                    delivery_status=delivery_status,
                    idempotency_key=payload.idempotency_key,
                    external_message_id=external_id,
                    knowledge_entry_ids=kb_ids,
                    requires_manual_action=requires_manual,
                    manual_action_reason=manual_reason,
                    sent_at=sent_at,
                    created_at=now,
                )
            )

            dispatched = delivery_status in (
                DeliveryStatus.DRY_RUN_SENT,
                DeliveryStatus.SENT,
                DeliveryStatus.DELIVERED,
                DeliveryStatus.MANUAL_SENT,
            )
            next_status = (
                ConversationStatus.AWAITING_REPLY
                if dispatched and conversation.status == ConversationStatus.OPEN
                else conversation.status
            )
            updated_conv = self.repository.update_conversation(
                conversation.model_copy(
                    update={
                        "status": next_status,
                        "last_outbound_at": sent_at or conversation.last_outbound_at,
                        "updated_at": now,
                    }
                )
            )
            return OutreachResponse(
                conversation=updated_conv,
                message=message,
                idempotent_replay=False,
            )

    def record_inbound_reply(
        self,
        conversation_id: str,
        payload: InboundReplyRequest,
        *,
        actor_user_id: Optional[str] = None,
    ) -> OutreachResponse:
        """Record an inbound client reply and enforce opt-out/decline states."""
        with self._lock:
            conversation = self.repository.get_conversation(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(
                    f"Conversation '{conversation_id}' was not found."
                )

            contact = self.repository.get_contact(conversation.contact_id)
            if contact is None:
                raise ContactNotFoundError(
                    f"Contact '{conversation.contact_id}' was not found."
                )

            now = datetime.now(timezone.utc)
            channel = payload.channel or conversation.channel

            message = self.repository.create_message(
                MessageRecord(
                    id=str(uuid.uuid4()),
                    conversation_id=conversation.id,
                    project_id=conversation.project_id,
                    contact_id=contact.id,
                    direction=MessageDirection.INBOUND,
                    message_kind=MessageKind.CLIENT_REPLY,
                    channel=channel,
                    audience="external_client",
                    body=payload.body.strip(),
                    sender_user_id=actor_user_id,
                    delivery_status=DeliveryStatus.RECEIVED,
                    external_message_id=payload.external_message_id,
                    sent_at=now,
                    created_at=now,
                )
            )

            if payload.is_opt_out:
                next_status = ConversationStatus.OPTED_OUT
                self.repository.update_contact(
                    contact.model_copy(
                        update={
                            "opted_out": True,
                            "opted_out_at": contact.opted_out_at or now,
                            "updated_at": now,
                        }
                    )
                )
            elif payload.is_decline:
                next_status = ConversationStatus.DECLINED
            else:
                next_status = ConversationStatus.REPLIED

            updated_conv = self.repository.update_conversation(
                conversation.model_copy(
                    update={
                        "status": next_status,
                        "last_inbound_at": now,
                        "updated_at": now,
                    }
                )
            )
            if self.follow_up_service is not None:
                reply_reason = (
                    "Client opted out."
                    if payload.is_opt_out
                    else "Client declined."
                    if payload.is_decline
                    else "Client replied."
                )
                self.follow_up_service.cancel_project_follow_ups(
                    conversation.project_id,
                    reply_reason,
                )
                self.follow_up_service._notify(
                    "Client reply requires attention",
                    message.body,
                    ReminderType.CLIENT_REPLY,
                    project_id=conversation.project_id,
                    contact_id=contact.id,
                    responsible_user_id=conversation.owner_user_id,
                )
            return OutreachResponse(
                conversation=updated_conv,
                message=message,
                idempotent_replay=False,
            )

    def list_conversations(
        self,
        *,
        project_id: Optional[str] = None,
        owner_user_id: Optional[str] = None,
        status: Optional[ConversationStatus] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ConversationListResponse:
        convs, total = self.repository.list_conversations(
            project_id=project_id,
            owner_user_id=owner_user_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return ConversationListResponse(conversations=convs, total=total)

    def get_conversation_detail(
        self, conversation_id: str
    ) -> ConversationDetailResponse:
        conversation = self.repository.get_conversation(conversation_id)
        if conversation is None:
            raise ConversationNotFoundError(
                f"Conversation '{conversation_id}' was not found."
            )
        contact = self.repository.get_contact(conversation.contact_id)
        messages = self.repository.list_messages(conversation.id)
        return ConversationDetailResponse(
            conversation=conversation,
            contact=contact,
            messages=messages,
        )
