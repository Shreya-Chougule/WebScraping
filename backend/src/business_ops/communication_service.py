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
    association_id_from_legacy_project_field,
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
    CommunicationDeliveryReadiness,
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
    DeliveryResult,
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
from .legacy_runtime import require_synthetic_test_runtime
from .context import TrustedBusinessContext
from .authorization import BusinessAuthorizationError, BusinessPermission, require_permission, require_mutation_role, require_service_binding, trusted_actor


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


class CommunicationDispatchDisabledError(CommunicationError):
    """Raised when the provider or server-level dispatch gate is disabled."""


class DeliveryProviderError(CommunicationError):
    """Sanitized delivery adapter failure; provider payloads are never exposed."""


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
        *,
        context: Optional[TrustedBusinessContext] = None,
        external_dispatch_enabled: bool = False,
    ) -> None:
        if context is None:
            require_synthetic_test_runtime()
        else:
            require_service_binding(context, repository, assignment_repository,
                                   opportunity_provider, template_service,
                                   team_provider, follow_up_service)
            if getattr(opportunity_provider, "context", None) != context:
                raise BusinessAuthorizationError("Opportunity provider must use the trusted context.")
            if getattr(template_service, "context", None) != context:
                raise BusinessAuthorizationError("Template service must use the trusted context.")
            if getattr(assignment_repository, "organization_id", None) != context.organization_id:
                raise BusinessAuthorizationError("Assignment repository is outside the active organization.")
        self.context = context
        self.repository = repository
        self.assignment_repository = assignment_repository
        self.opportunity_provider = opportunity_provider
        self.platform_capability_provider = platform_capability_provider
        self.template_service = template_service
        self.team_provider = team_provider
        self.follow_up_service = follow_up_service
        self.external_dispatch_enabled = bool(external_dispatch_enabled)
        self.delivery_adapters: Dict[CommunicationChannel, OutboundDeliveryAdapter] = (
            dict(delivery_adapters)
            if delivery_adapters is not None
            else {
                CommunicationChannel.PLATFORM: MockPlatformMessageAdapter(),
                CommunicationChannel.EMAIL: MockEmailDeliveryAdapter(),
            }
        )
        self._lock = threading.RLock()

    @property
    def bound_organization_id(self) -> Optional[str]:
        return self.context.organization_id if self.context is not None else None

    def bind_follow_up_service(self, follow_up_service: object) -> None:
        """Connect the follow-up coordinator used for reply/stop handling."""
        if self.follow_up_service not in (None, follow_up_service):
            raise ValueError("A different follow-up service is already bound.")
        if self.context is not None and getattr(follow_up_service, "context", None) != self.context:
            raise BusinessAuthorizationError("Follow-up service must use the same trusted context.")
        if self.context is not None and getattr(follow_up_service, "repository", None) is not self.repository:
            raise BusinessAuthorizationError("Follow-up service must share the communication repository.")
        self.follow_up_service = follow_up_service

    def delivery_readiness(self) -> CommunicationDeliveryReadiness:
        """Return safe, organization-scoped communication capability status."""
        settings = self.repository.get_automation_settings()
        adapter = self.delivery_adapters.get(CommunicationChannel.EMAIL)
        provider_configured = adapter is not None and not isinstance(adapter, MockEmailDeliveryAdapter)
        channel_permitted = CommunicationChannel.EMAIL in settings.permitted_channels
        dispatch_enabled = bool(self.external_dispatch_enabled)
        paused = bool(settings.global_paused)
        reviewed_available = provider_configured and dispatch_enabled and channel_permitted and not paused
        automatic = bool(
            reviewed_available
            and settings.communication_mode == CommunicationMode.AUTOMATIC
            and settings.automatic_sending_enabled
        )
        if not provider_configured:
            status, message = "provider_missing", "Email delivery is not configured for this server. Drafts can still be prepared."
        elif not dispatch_enabled:
            status, message = "dispatch_disabled", "External email delivery is disabled by the server policy. Drafts remain available."
        elif paused:
            status, message = "paused", "Email delivery is paused for this organization."
        elif not channel_permitted:
            status, message = "channel_restricted", "Email is not an allowed communication channel for this organization."
        elif automatic:
            status, message = "ready", "Automatic email delivery is available under the current organization policy."
        else:
            status, message = "ready", "An authorized Admin can review and explicitly send an eligible email draft."
        return CommunicationDeliveryReadiness(
            provider_configured=provider_configured,
            external_dispatch_enabled=dispatch_enabled,
            email_channel_permitted=channel_permitted,
            organization_automatic_mode=settings.communication_mode == CommunicationMode.AUTOMATIC
                and settings.automatic_sending_enabled,
            global_paused=paused,
            reviewed_admin_send_available=reviewed_available,
            automatic_email_available=automatic,
            status=status,
            message=message,
        )

    def _actor(self, actor_user_id: Optional[str]) -> Optional[str]:
        return trusted_actor(self.context, actor_user_id)

    def _authorize_project(self, project_id: str, *, mutation: bool = False,
                           admin_only: bool = False) -> str:
        if self.context is None:
            return project_id
        ctx = self.context
        require_permission(ctx, BusinessPermission.READ_ORGANIZATION_OPPORTUNITIES)
        if ctx.role == "viewer" and mutation:
            raise BusinessAuthorizationError("Viewer access is read-only.")
        if mutation:
            require_mutation_role(ctx)
        if admin_only and ctx.role != "admin":
            raise BusinessAuthorizationError("Organization administration is required.")
        opportunity = self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(project_id.strip())
        )
        if opportunity is None or not opportunity.can_be_assigned:
            raise CommunicationOpportunityNotFoundError("Opportunity is unavailable in the active organization.")
        if ctx.role in {"admin", "viewer"}:
            return project_id
        assignment = self.assignment_repository.get_current_assignment(project_id)
        if assignment is None or assignment.status != AssignmentStatus.ACTIVE or not assignment.assigned_to:
            raise MissingAssignedOwnerError("An active organization-scoped assignment is required.")
        if ctx.role == "team_manager":
            managed = {member.id for member in self.team_provider.list_members()} if self.team_provider else set()
            if assignment.assigned_to not in managed:
                raise BusinessAuthorizationError("Opportunity assignment is outside managed-team scope.")
        elif ctx.role == "employee":
            if ctx.user_id not in {assignment.assigned_to, *assignment.collaborator_ids}:
                raise BusinessAuthorizationError("Opportunity is outside the current user's assignment scope.")
        if mutation and ctx.role == "viewer":
            raise BusinessAuthorizationError("Viewer access is read-only.")
        return project_id

    def _authorize_conversation(self, conversation: ConversationRecord, *, mutation: bool = False) -> ContactRecord:
        contact = self.repository.get_contact(conversation.contact_id)
        if contact is None or contact.project_id != conversation.project_id:
            raise ContactNotFoundError("Conversation contact is unavailable in this organization.")
        self._authorize_project(conversation.project_id, mutation=mutation)
        return contact

    # ============================================================
    # CONTACT MANAGEMENT
    # ============================================================

    def create_contact(self, payload: ContactCreate) -> ContactRecord:
        self._authorize_project(payload.project_id.strip(), mutation=True)
        if self.context is not None and payload.is_verified and self.context.role != "admin":
            raise BusinessAuthorizationError("Contact verification requires organization Admin authority.")
        opp = self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(payload.project_id.strip())
        )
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
        if self.context is not None and project_id is not None:
            self._authorize_project(project_id)
        contacts, total = self.repository.list_contacts(
            project_id=project_id,
            verified_only=verified_only,
            opted_out=opted_out,
            limit=limit,
            offset=offset,
        )
        if self.context is not None:
            contacts = [contact for contact in contacts if self._can_access_project(contact.project_id)]
            total = len(contacts)
        return ContactListResponse(contacts=contacts, total=total)

    def _can_access_project(self, project_id: str) -> bool:
        try:
            self._authorize_project(project_id)
            return True
        except (BusinessAuthorizationError, CommunicationOpportunityNotFoundError, MissingAssignedOwnerError):
            return False

    def update_contact(
        self, contact_id: str, payload: ContactUpdate
    ) -> ContactRecord:
        existing = self.repository.get_contact(contact_id)
        if existing is None:
            raise ContactNotFoundError(f"Contact '{contact_id}' was not found.")
        self._authorize_project(existing.project_id, mutation=True)

        updates = payload.model_dump(exclude_unset=True)
        if self.context is not None and "is_verified" in updates and self.context.role != "admin":
            raise BusinessAuthorizationError("Contact verification requires organization Admin authority.")
        if self.context is not None and updates.get("opted_out") is False and self.context.role != "admin":
            raise BusinessAuthorizationError("Only an Admin may clear an opt-out after review.")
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
            for channel in CommunicationChannel:
                conv = self.repository.get_conversation_by_project_and_contact(
                    saved.project_id, saved.id, channel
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
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Organization administration is required.")
        return self.repository.get_automation_settings()

    def update_automation_settings(
        self,
        payload: AutomationSettingsUpdate,
        *,
        actor_user_id: Optional[str] = None,
    ) -> AutomationSettings:
        actor_user_id = self._actor(actor_user_id)
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Organization administration is required.")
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
        actor_user_id = self._actor(actor_user_id)
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Organization administration is required.")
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
        actor_user_id = self._actor(actor_user_id)
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Organization administration is required.")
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
        actor_user_id = self._actor(actor_user_id)
        self._authorize_project(project_id, mutation=True, admin_only=True)
        if self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(project_id)
        ) is None:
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
                actor_user_id=actor_user_id,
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
        idempotency_key: Optional[str] = None,
        draft_only: bool = False,
        approved_manual_dispatch: bool = False,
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

        # Draft creation is a separate operation from dispatch. This branch
        # runs before provider/policy checks and can never contact an adapter.
        if draft_only:
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "Saved for human review. No message was sent.",
                None,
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
        if not approved_manual_dispatch and (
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
            is_dry_run_adapter = type(adapter) is MockPlatformMessageAdapter
            if not is_dry_run_adapter and not self.external_dispatch_enabled:
                return (
                    DeliveryStatus.MANUAL_PENDING,
                    None,
                    True,
                    "External platform dispatch is disabled; manual handling is required.",
                    None,
                )
            if not is_dry_run_adapter and (
                not idempotency_key
                or getattr(adapter, "supports_idempotency", False) is not True
            ):
                return (
                    DeliveryStatus.MANUAL_PENDING,
                    None,
                    True,
                    "The configured provider does not support safe idempotent dispatch; manual handling is required.",
                    None,
                )
            try:
                result = adapter.send(
                    recipient=recipient,
                    subject=subject,
                    body=body,
                    metadata={"project_id": project_id, "platform_key": platform_key,
                              "idempotency_key": idempotency_key or ""},
                )
            except Exception as exc:
                raise DeliveryProviderError("The delivery provider did not confirm the message outcome.") from exc
            if not isinstance(result, DeliveryResult):
                raise DeliveryProviderError("The delivery provider returned an invalid message outcome.")
            if not result.is_dry_run and not self.external_dispatch_enabled:
                return (
                    DeliveryStatus.MANUAL_PENDING,
                    None,
                    True,
                    "The platform adapter did not confirm dry-run mode.",
                    None,
                )
            if result.delivered and not result.is_dry_run and result.delivery_status not in {
                DeliveryStatus.SENT, DeliveryStatus.DELIVERED
            }:
                raise DeliveryProviderError("The delivery provider returned an inconsistent message status.")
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
        is_dry_run_adapter = type(adapter) is MockEmailDeliveryAdapter
        if not is_dry_run_adapter and not self.external_dispatch_enabled:
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "External email dispatch is disabled; manual handling is required.",
                None,
            )
        if not is_dry_run_adapter and (
            not idempotency_key
            or getattr(adapter, "supports_idempotency", False) is not True
        ):
            return (
                DeliveryStatus.MANUAL_PENDING,
                None,
                True,
                "The configured provider does not support safe idempotent dispatch; manual handling is required.",
                None,
            )
        try:
            result = adapter.send(
                recipient=contact.email,
                subject=subject,
                body=body,
                metadata={"project_id": project_id, "contact_id": contact.id,
                          "idempotency_key": idempotency_key or ""},
            )
        except Exception as exc:
            raise DeliveryProviderError("The delivery provider did not confirm the message outcome.") from exc
        if not isinstance(result, DeliveryResult):
            raise DeliveryProviderError("The delivery provider returned an invalid message outcome.")
        if not result.is_dry_run and not self.external_dispatch_enabled:
            return (DeliveryStatus.MANUAL_PENDING, None, True,
                    "External email dispatch is disabled; manual handling is required.", None)
        if result.delivered and not result.is_dry_run and result.delivery_status not in {
            DeliveryStatus.SENT, DeliveryStatus.DELIVERED
        }:
            raise DeliveryProviderError("The delivery provider returned an inconsistent message status.")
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
        actor_user_id = self._actor(actor_user_id)
        self._authorize_project(project_id, mutation=True)
        if payload.draft_only and payload.mark_manual_sent:
            raise InvalidCommunicationRequestError(
                "A draft cannot also be marked as manually sent."
            )
        with self._lock:
            opp = self.opportunity_provider.get_opportunity(
                association_id_from_legacy_project_field(project_id)
            )
            if opp is None:
                raise CommunicationOpportunityNotFoundError(
                    f"Opportunity '{project_id}' was not found."
                )

            if payload.idempotency_key:
                existing_msg = self.repository.find_message_by_idempotency_key(
                    project_id, payload.idempotency_key, payload.channel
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
                project_id, contact.id, payload.channel
            )
            if (
                self.repository.has_initial_outreach(
                    project_id, contact.id, payload.channel
                )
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
                idempotency_key=payload.idempotency_key,
                draft_only=payload.draft_only,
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
                    context=dict(payload.context),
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

            # A dry run is preparation evidence only. It must never mark a
            # conversation as having a confirmed outbound message or unlock
            # follow-up creation. Manual sends count only after the actor
            # explicitly records that the external action occurred.
            confirmed_outbound = delivery_status in (
                DeliveryStatus.SENT,
                DeliveryStatus.DELIVERED,
                DeliveryStatus.MANUAL_SENT,
            )
            updated_conv = self.repository.update_conversation(
                conversation.model_copy(
                    update={
                        "owner_user_id": owner_user_id,
                        "initial_outreach_sent": (
                            conversation.initial_outreach_sent or confirmed_outbound
                        ),
                        "status": (
                            ConversationStatus.AWAITING_REPLY
                            if confirmed_outbound
                            else conversation.status
                        ),
                        "last_outbound_at": (
                            sent_at if confirmed_outbound else conversation.last_outbound_at
                        ),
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
        approved_manual_dispatch: bool = False,
    ) -> OutreachResponse:
        """Send an outbound follow-on message or log a manual client message."""
        actor_user_id = self._actor(actor_user_id)
        with self._lock:
            conversation = self.repository.get_conversation(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(
                    f"Conversation '{conversation_id}' was not found."
                )
            self._authorize_conversation(conversation, mutation=True)
            if (
                payload.channel is not None
                and payload.channel != conversation.channel
                and payload.channel != CommunicationChannel.MANUAL
            ):
                raise InvalidCommunicationRequestError(
                    "Message channel must match the conversation channel "
                    "unless recording manual handling."
                )

            if payload.idempotency_key:
                existing_msg = self.repository.find_message_by_idempotency_key(
                    conversation.project_id,
                    payload.idempotency_key,
                    payload.channel or conversation.channel,
                )
                if existing_msg is not None:
                    if (
                        existing_msg.conversation_id != conversation.id
                        or existing_msg.direction != MessageDirection.OUTBOUND
                        or existing_msg.channel != (payload.channel or conversation.channel)
                        or existing_msg.message_kind != payload.message_kind
                        or (payload.template_id is not None and existing_msg.template_id != payload.template_id)
                        or (payload.template_id is None and (
                            existing_msg.subject != payload.subject
                            or existing_msg.body != (payload.body or "").strip()
                        ))
                    ):
                        raise InvalidCommunicationRequestError(
                            "This request identifier was already used for different message content."
                        )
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

            opp = self.opportunity_provider.get_opportunity(
                association_id_from_legacy_project_field(conversation.project_id)
            )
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
                idempotency_key=payload.idempotency_key,
                approved_manual_dispatch=approved_manual_dispatch,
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
                    context=dict(payload.context),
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
                        "initial_outreach_sent": (
                            conversation.initial_outreach_sent
                            or (dispatched and payload.message_kind == MessageKind.INTRODUCTION)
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

    def dispatch_reviewed_email_draft(
        self,
        conversation_id: str,
        draft_message_id: str,
        *,
        confirmed: bool,
        idempotency_key: str,
        actor_user_id: Optional[str] = None,
    ) -> OutreachResponse:
        """Explicit Admin dispatch of one saved email draft, with stable replay protection."""
        actor_user_id = self._actor(actor_user_id)
        if not confirmed:
            raise InvalidCommunicationRequestError("Explicit confirmation is required before email dispatch.")
        if not idempotency_key or len(idempotency_key) < 16:
            raise InvalidCommunicationRequestError("A valid idempotency key is required for email dispatch.")
        if self.context is not None and self.context.role != "admin":
            raise BusinessAuthorizationError("Only an organization Admin can authorize external email dispatch.")
        if not self.external_dispatch_enabled:
            raise CommunicationDispatchDisabledError("External email delivery is disabled or its provider is unavailable.")

        with self._lock:
            conversation = self.repository.get_conversation(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError("The conversation is unavailable.")
            self._authorize_conversation(conversation, mutation=True)
            if conversation.channel != CommunicationChannel.EMAIL:
                raise InvalidCommunicationRequestError("Only an email conversation can be dispatched through email delivery.")
            messages = self.repository.list_messages(conversation.id)
            draft = next((row for row in messages if row.id == draft_message_id), None)
            if draft is None or draft.direction != MessageDirection.OUTBOUND:
                raise InvalidCommunicationRequestError("The selected email draft is unavailable in this conversation.")

            # A replay with a changed client key still resolves to the first
            # confirmed provider outcome for this exact draft.
            prior_dispatch = next((row for row in messages
                if row.direction == MessageDirection.OUTBOUND
                and row.context.get("source_draft_id") == draft.id
                and row.delivery_status in {DeliveryStatus.SENT, DeliveryStatus.DELIVERED}
            ), None)
            if prior_dispatch is not None:
                return OutreachResponse(conversation=conversation, message=prior_dispatch, idempotent_replay=True)
            if draft.channel != CommunicationChannel.EMAIL:
                raise InvalidCommunicationRequestError("Only a saved email draft can be dispatched.")
            if draft.delivery_status not in {DeliveryStatus.DRAFT, DeliveryStatus.MANUAL_PENDING} or draft.sent_at is not None or draft.external_message_id:
                raise InvalidCommunicationRequestError("Only an unsent saved email draft can be dispatched.")
            if not draft.subject or not draft.subject.strip() or not draft.body or not draft.body.strip():
                raise InvalidCommunicationRequestError("The draft needs a subject and message before dispatch.")

            contact = self.repository.get_contact(conversation.contact_id)
            if contact is None:
                raise ContactNotFoundError("The authorized communication contact is unavailable.")
            if contact.opted_out or conversation.status == ConversationStatus.OPTED_OUT:
                raise ContactOptedOutError("This contact has opted out of communication.")
            if not contact.email or not contact.is_verified:
                raise InvalidCommunicationRequestError("A verified recipient email is required before dispatch.")
            readiness = self.delivery_readiness()
            if not readiness.email_channel_permitted:
                raise ChannelNotPermittedError("Email is not an allowed channel for this organization.")
            if readiness.global_paused:
                raise AutomationPausedError("Email delivery is paused for this organization.")

            # Stable per-draft key prevents another send even if a UI retries
            # with a new request key after a timeout.
            stable_key = "reviewed-email-draft:" + uuid.uuid5(
                uuid.NAMESPACE_URL, f"{self.bound_organization_id or 'test'}:{draft.id}"
            ).hex
            payload = SendMessageRequest(
                channel=CommunicationChannel.EMAIL,
                message_kind=draft.message_kind,
                subject=draft.subject,
                body=draft.body,
                context={**dict(draft.context), "source_draft_id": draft.id},
                idempotency_key=stable_key,
                mark_manual_sent=False,
            )
            return self.send_conversation_message(
                conversation.id, payload, actor_user_id=actor_user_id,
                approved_manual_dispatch=True,
            )

    def record_inbound_reply(
        self,
        conversation_id: str,
        payload: InboundReplyRequest,
        *,
        actor_user_id: Optional[str] = None,
    ) -> OutreachResponse:
        """Record an inbound client reply and enforce opt-out/decline states."""
        actor_user_id = self._actor(actor_user_id)
        with self._lock:
            conversation = self.repository.get_conversation(conversation_id)
            if conversation is None:
                raise ConversationNotFoundError(
                    f"Conversation '{conversation_id}' was not found."
                )
            self._authorize_conversation(conversation, mutation=True)
            if (
                payload.channel is not None
                and payload.channel != conversation.channel
                and payload.channel != CommunicationChannel.MANUAL
            ):
                raise InvalidCommunicationRequestError(
                    "Reply channel must match the conversation channel unless "
                    "recording a manual reply."
                )

            if payload.idempotency_key:
                existing_message = self.repository.find_message_by_idempotency_key(
                    conversation.project_id, payload.idempotency_key,
                    payload.channel or conversation.channel,
                )
                if existing_message is not None:
                    if (existing_message.conversation_id != conversation.id
                            or existing_message.direction != MessageDirection.INBOUND
                            or existing_message.body != payload.body.strip()):
                        raise InvalidCommunicationRequestError(
                            "This reply request identifier was already used for different content."
                        )
                    return OutreachResponse(
                        conversation=conversation, message=existing_message,
                        idempotent_replay=True,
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
                    idempotency_key=payload.idempotency_key,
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
                    contact_id=contact.id,
                    actor_user_id=actor_user_id,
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
        if self.context is not None and project_id is not None:
            self._authorize_project(project_id)
        convs, total = self.repository.list_conversations(
            project_id=project_id,
            owner_user_id=owner_user_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        if self.context is not None:
            convs = [conversation for conversation in convs if self._can_access_project(conversation.project_id)]
            total = len(convs)
        return ConversationListResponse(conversations=convs, total=total)

    def get_conversation_detail(
        self, conversation_id: str
    ) -> ConversationDetailResponse:
        conversation = self.repository.get_conversation(conversation_id)
        if conversation is None:
            raise ConversationNotFoundError(
                f"Conversation '{conversation_id}' was not found."
            )
        self._authorize_conversation(conversation)
        contact = self.repository.get_contact(conversation.contact_id)
        messages = self.repository.list_messages(conversation.id)
        return ConversationDetailResponse(
            conversation=conversation,
            contact=contact,
            messages=messages,
        )
