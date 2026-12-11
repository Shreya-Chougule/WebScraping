"""Deal pipeline management service for Member 4."""

from datetime import datetime, timezone
import threading
import uuid
from typing import Optional

from .contracts import (
    QualifiedOpportunityProvider,
    TeamProvider,
    association_id_from_legacy_project_field,
)
from .context import TrustedBusinessContext
from .models import (
    AvailabilityStatus,
    DealActivity,
    DealActivityType,
    DealAssignRequest,
    DealCloseRequest,
    DealCreate,
    DealHoldRequest,
    DealHistoryResponse,
    DealListResponse,
    DealNote,
    DealOwnershipHistoryEntry,
    DealRecord,
    DealReopenRequest,
    DealResumeRequest,
    DealStage,
    DealStageHistoryEntry,
    DealStageUpdate,
    DealStatus,
    DealUpdate,
)
from .repository import CommunicationRepositoryProtocol, RepositoryInvariantError
from .legacy_runtime import require_synthetic_test_runtime
from .authorization import BusinessAuthorizationError, require_service_binding
from .context_boundary import bind_trusted_methods
from .models import AssignmentStatus
from .notification_recipients import dispatch_resolved_notification


class DealError(Exception):
    pass


class DealNotFoundError(DealError):
    pass


class DealValidationError(DealError):
    pass


class DuplicateDealError(DealError):
    pass


class InvalidDealTransitionError(DealError):
    pass


class UnauthorizedDealActionError(DealError):
    pass


class DealService:
    """Coordinates deals with existing opportunity, contact, conversation, and team providers."""

    STAGE_ORDER = [
        DealStage.NEW,
        DealStage.CONTACTED,
        DealStage.INTERESTED,
        DealStage.QUALIFIED,
        DealStage.DISCOVERY,
        DealStage.PROPOSAL_IN_PROGRESS,
        DealStage.NEGOTIATION,
    ]

    def __init__(
        self,
        repository: CommunicationRepositoryProtocol,
        opportunity_provider: QualifiedOpportunityProvider,
        team_provider: Optional[TeamProvider] = None,
        *,
        context: Optional[TrustedBusinessContext] = None,
        assignment_repository=None,
        recipient_resolver=None,
        notification_dispatcher=None,
    ) -> None:
        if context is None:
            require_synthetic_test_runtime()
        else:
            if assignment_repository is None:
                raise BusinessAuthorizationError("A tenant-scoped assignment provider is required.")
            require_service_binding(
                context, repository, assignment_repository,
                opportunity_provider, team_provider,
            )
            if getattr(opportunity_provider, "context", None) != context or getattr(team_provider, "context", None) != context:
                raise BusinessAuthorizationError("Deal providers must use the exact trusted context.")
        self.context = context
        self.repository = repository
        self.opportunity_provider = opportunity_provider
        self.team_provider = team_provider
        self.assignment_repository = assignment_repository
        self.recipient_resolver = recipient_resolver
        self.notification_dispatcher = notification_dispatcher
        self._lock = threading.RLock()
        bind_trusted_methods(
            self,
            (
                "create_deal", "get_deal", "update_deal", "list_deals",
                "transition_stage", "hold_deal", "resume_deal", "close_deal",
                "reopen_deal", "assign_owner", "reassign_owner", "get_history",
                "list_activities", "add_activity", "add_note", "list_notes",
                "get_ownership_history",
            ),
            self._guard_context_operation,
        )

    @property
    def bound_organization_id(self) -> Optional[str]:
        return self.context.organization_id if self.context is not None else None

    def _current_assignment(self, project_id: str):
        if self.assignment_repository is None:
            return None
        return self.assignment_repository.get_current_assignment(project_id)

    def _guard_deal_record(self, deal: DealRecord, *, operation: str) -> None:
        ctx = self.context
        if ctx is None:
            return
        if ctx.role == "viewer":
            raise BusinessAuthorizationError("Viewer access to business operations is read-only and unavailable.")
        # The repository is bound to ctx.organization_id; independently require
        # the opportunity association and current assignment to resolve through
        # the same request-scoped providers before exposing a deal.
        opportunity = self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(deal.project_id)
        )
        if opportunity is None or opportunity.opportunity_association_id != deal.project_id:
            raise BusinessAuthorizationError("The deal opportunity is unavailable in the active organization.")
        assignment = self._current_assignment(deal.project_id)
        if assignment is None or assignment.status != AssignmentStatus.ACTIVE:
            raise BusinessAuthorizationError("The deal has no verified active opportunity assignment.")
        if ctx.role == "admin":
            return
        managed_members = set()
        if self.team_provider is not None:
            managed_members = {member.id for member in self.team_provider.list_members()}
        if ctx.role == "team_manager":
            # AssignmentRecord currently has no verified opportunity team key.
            # A managed employee ID alone does not prove team ownership.
            team_id = getattr(assignment, "team_id", None)
            if (
                not team_id
                or not ctx.can_access_team(team_id)
                or not assignment.assigned_to
                or assignment.assigned_to not in managed_members
            ):
                raise BusinessAuthorizationError("The deal is outside verified managed-team scope.")
        elif ctx.role == "employee":
            related = {deal.owner_user_id, assignment.assigned_to, *assignment.collaborator_ids}
            if ctx.user_id not in {value for value in related if value}:
                raise BusinessAuthorizationError("The deal is outside the current user's ownership scope.")

        if operation in {"close_deal", "reopen_deal", "assign_owner", "reassign_owner"}:
            if ctx.role == "employee" and deal.owner_user_id != ctx.user_id:
                raise BusinessAuthorizationError("This commercial decision requires the deal owner or an authorized manager.")
        if operation in {"get_history", "list_notes", "add_note"} and ctx.role != "admin":
            if deal.owner_user_id != ctx.user_id:
                raise BusinessAuthorizationError("Restricted commercial notes are available only to the deal owner or an administrator.")

    def _guard_context_operation(self, operation: str, arguments: dict) -> None:
        ctx = self.context
        if ctx is None:
            return
        if ctx.role == "viewer":
            raise BusinessAuthorizationError("Viewer access to business operations is read-only and unavailable.")
        if operation == "list_deals":
            return
        if operation == "create_deal":
            payload = arguments.get("payload")
            project_id = getattr(payload, "project_id", None)
            opportunity = self.opportunity_provider.get_opportunity(
                association_id_from_legacy_project_field(project_id)
            ) if isinstance(project_id, str) else None
            assignment = self._current_assignment(project_id) if project_id else None
            if opportunity is None or not opportunity.can_be_assigned:
                raise BusinessAuthorizationError("Only an approved organization opportunity can become a deal.")
            if assignment is None or assignment.status != AssignmentStatus.ACTIVE or not assignment.assigned_to:
                raise BusinessAuthorizationError("A deal requires a verified active responsible assignment.")
            if ctx.role == "employee" and ctx.user_id != assignment.assigned_to:
                raise BusinessAuthorizationError("The opportunity assignment is outside the current user's scope.")
            if ctx.role == "team_manager":
                allowed = {member.id for member in self.team_provider.list_members()} if self.team_provider else set()
                team_id = getattr(assignment, "team_id", None)
                if not team_id or not ctx.can_access_team(team_id) or assignment.assigned_to not in allowed:
                    raise BusinessAuthorizationError("The opportunity is outside verified managed-team scope.")
            target_owner = getattr(payload, "owner_user_id", None)
            if target_owner is not None and target_owner != assignment.assigned_to:
                raise BusinessAuthorizationError("Deal ownership must match the verified responsible assignment.")
            if not target_owner:
                arguments["payload"] = payload.model_copy(update={"owner_user_id": assignment.assigned_to})
            return
        deal_id = arguments.get("deal_id")
        if not isinstance(deal_id, str):
            raise BusinessAuthorizationError("A scoped deal identifier is required.")
        deal = self.repository.get_deal(deal_id)
        if deal is None:
            return  # Preserve the service's stable not-found response.
        self._guard_deal_record(deal, operation=operation)
        read_operations = {
            "get_deal", "list_deals", "get_history", "list_activities",
            "list_notes", "get_ownership_history",
        }
        if operation not in read_operations and ctx.role != "admin" and deal.owner_user_id != ctx.user_id:
            raise BusinessAuthorizationError("Commercial deal mutations require the responsible owner or an administrator.")
        if operation == "update_deal" and ctx.role == "employee":
            updates = arguments.get("payload")
            if updates is not None and "internal_notes" in updates.model_dump(exclude_unset=True):
                if deal.owner_user_id != ctx.user_id:
                    raise BusinessAuthorizationError("Only the deal owner may edit restricted commercial notes.")
        if operation in {"assign_owner", "reassign_owner"}:
            if ctx.role not in {"admin", "team_manager"}:
                raise BusinessAuthorizationError("Deal ownership changes require Admin or scoped Team Manager authority.")
            payload = arguments.get("payload")
            target = getattr(payload, "owner_user_id", None)
            member_ids = {member.id for member in self.team_provider.list_members()} if self.team_provider else set()
            assignment = self._current_assignment(deal.project_id)
            if not target or target not in member_ids or assignment is None or target != assignment.assigned_to:
                raise BusinessAuthorizationError("The selected owner is not an active organization employee in scope.")


    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _can_modify(role: Optional[str]) -> bool:
        return (role or "").strip().lower() in {"admin", "employee"}

    def _authorize(
        self,
        role: Optional[str],
        *,
        require_notes_access: bool = False,
    ) -> None:
        if self.context is not None:
            if self.context.role == "viewer":
                raise BusinessAuthorizationError("Viewer access to business operations is read-only and unavailable.")
            return
        normalized = (role or "").strip().lower()
        if require_notes_access:
            if normalized not in {"admin", "employee"}:
                raise UnauthorizedDealActionError(
                    "Internal deal notes require an authorized team role."
                )
            return
        if not self._can_modify(normalized):
            raise UnauthorizedDealActionError(
                "Only authorized employees or administrators can modify deals."
            )

    def _validate_owner(self, owner_user_id: str) -> None:
        if self.team_provider is None:
            raise DealValidationError("A team provider is required for deal ownership.")
        member = self.team_provider.get_member(owner_user_id)
        if member is None:
            raise DealValidationError(f"Team member '{owner_user_id}' was not found.")
        if not member.is_eligible or not member.has_capacity:
            raise DealValidationError(f"Team member '{member.name}' is not eligible.")
        if member.availability != AvailabilityStatus.AVAILABLE:
            raise DealValidationError(f"Team member '{member.name}' is unavailable.")

    def _record_activity(
        self,
        deal_id: str,
        activity_type: DealActivityType,
        description: str,
        *,
        actor_user_id: Optional[str] = None,
        metadata: Optional[dict] = None,
        idempotency_key: Optional[str] = None,
    ) -> DealActivity:
        activity = DealActivity(
            id=str(uuid.uuid4()),
            deal_id=deal_id,
            activity_type=activity_type,
            description=description,
            actor_user_id=actor_user_id,
            metadata={str(k): str(v) for k, v in (metadata or {}).items()},
            idempotency_key=idempotency_key,
            created_at=datetime.now(timezone.utc),
        )
        return self.repository.add_deal_activity(activity)

    def _notify(self, *, title: str, message: str, recipient: Optional[str], deal_id: str) -> None:
        if self.context is None or self.recipient_resolver is None or self.notification_dispatcher is None:
            return
        try:
            dispatch_resolved_notification(
                resolver=self.recipient_resolver,
                dispatcher=self.notification_dispatcher,
                context=self.context,
                event_kind="deal_update",
                requested_user_ids=(recipient,) if recipient else (),
                title=title,
                message=message,
                notif_type="info",
                link=f"/deals/{deal_id}",
            )
        except Exception:
            # Notifications are best-effort; there is no legacy/global fallback.
            return

    def create_deal(
        self,
        payload: DealCreate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        with self._lock:
            self._authorize(actor_role)
            opportunity = self.opportunity_provider.get_opportunity(
                association_id_from_legacy_project_field(payload.project_id)
            )
            if opportunity is None:
                raise DealValidationError(
                    f"Opportunity '{payload.project_id}' was not found."
                )
            if not opportunity.can_be_assigned:
                raise DealValidationError(
                    f"Opportunity '{payload.project_id}' is not qualified."
                )

            contact = self.repository.get_contact(payload.contact_id)
            if contact is None or contact.project_id != payload.project_id:
                raise DealValidationError(
                    "The client contact is invalid for this opportunity."
                )

            if payload.owner_user_id:
                self._validate_owner(payload.owner_user_id)

            if payload.idempotency_key:
                replay = self.repository.find_deal_by_idempotency_key(
                    payload.idempotency_key
                )
                if replay is not None:
                    return replay

            duplicate = self.repository.find_active_deal(
                payload.project_id, payload.contact_id
            )
            if duplicate is not None:
                raise DuplicateDealError(
                    "An active deal already exists for this opportunity and client."
                )

            now = datetime.now(timezone.utc)
            conversation = self.repository.get_conversation_by_project_and_contact(
                payload.project_id, payload.contact_id
            )
            deal = DealRecord(
                id=str(uuid.uuid4()),
                project_id=payload.project_id,
                contact_id=payload.contact_id,
                conversation_id=conversation.id if conversation else None,
                title=payload.title,
                description=payload.description,
                owner_user_id=payload.owner_user_id,
                status=DealStatus.OPEN,
                stage=DealStage.NEW,
                previous_stage=None,
                expected_close_at=(
                    self._utc(payload.expected_close_at)
                    if payload.expected_close_at
                    else None
                ),
                next_action=payload.next_action,
                next_action_due_at=(
                    self._utc(payload.next_action_due_at)
                    if payload.next_action_due_at
                    else None
                ),
                internal_notes=payload.internal_notes,
                idempotency_key=payload.idempotency_key,
                created_by=actor_user_id,
                created_at=now,
                updated_at=now,
            )
            try:
                deal = self.repository.create_deal(deal)
            except RepositoryInvariantError as exc:
                raise DuplicateDealError(str(exc)) from exc

            self._record_activity(
                deal.id,
                DealActivityType.CREATED,
                "Deal created.",
                actor_user_id=actor_user_id,
                metadata={"project_id": deal.project_id, "contact_id": deal.contact_id},
                idempotency_key=f"deal-created:{deal.id}",
            )
            if payload.owner_user_id:
                now = datetime.now(timezone.utc)
                self.repository.add_deal_ownership_history(
                    DealOwnershipHistoryEntry(
                        id=str(uuid.uuid4()),
                        deal_id=deal.id,
                        from_owner_user_id=None,
                        to_owner_user_id=payload.owner_user_id,
                        changed_by=actor_user_id,
                        reason="Initial deal assignment",
                        changed_at=now,
                    )
                )
                # The create RPC records the initial owner in its immutable
                # creation history row. Do not synthesize a second owner event
                # that the schema cannot persist atomically with deal creation.
            self._notify(
                title="Deal created",
                message=f"A new deal '{deal.title}' was created.",
                recipient=deal.owner_user_id,
                deal_id=deal.id,
            )
            return deal

    def get_deal(self, deal_id: str) -> DealRecord:
        deal = self.repository.get_deal(deal_id)
        if deal is None:
            raise DealNotFoundError(f"Deal '{deal_id}' was not found.")
        return deal

    def update_deal(
        self,
        deal_id: str,
        payload: DealUpdate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        with self._lock:
            self._authorize(actor_role)
            deal = self.get_deal(deal_id)
            updates = payload.model_dump(exclude_unset=True)
            if "expected_close_at" in updates and updates["expected_close_at"] is not None:
                updates["expected_close_at"] = self._utc(updates["expected_close_at"])
            if "next_action_due_at" in updates and updates["next_action_due_at"] is not None:
                updates["next_action_due_at"] = self._utc(updates["next_action_due_at"])
            now = datetime.now(timezone.utc)
            updates["updated_at"] = now
            deal = deal.model_copy(update=updates)
            deal = self.repository.update_deal(deal)
            self._record_activity(
                deal.id,
                DealActivityType.UPDATED,
                "Deal details updated.",
                actor_user_id=actor_user_id,
                metadata={key: str(value) for key, value in updates.items()},
            )
            if "next_action" in updates or "next_action_due_at" in updates:
                self._record_activity(
                    deal.id,
                    DealActivityType.NEXT_ACTION_UPDATED,
                    "Next action updated.",
                    actor_user_id=actor_user_id,
                    metadata={
                        "next_action": deal.next_action or "",
                        "next_action_due_at": (
                            deal.next_action_due_at.isoformat()
                            if deal.next_action_due_at
                            else ""
                        ),
                    },
                )
            return deal

    def list_deals(
        self,
        *,
        owner_user_id: Optional[str] = None,
        stage: Optional[DealStage] = None,
        status: Optional[DealStatus] = None,
        open_only: bool = False,
        closed_only: bool = False,
        won_only: bool = False,
        lost_only: bool = False,
        on_hold_only: bool = False,
        overdue_next_action: bool = False,
        closing_soon: bool = False,
        search: Optional[str] = None,
        client_search: Optional[str] = None,
        project_id: Optional[str] = None,
        created_from: Optional[datetime] = None,
        created_to: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> DealListResponse:
        if self.context is not None and self.context.role == "employee":
            owner_user_id = self.context.user_id
        rows, total = self.repository.list_deals(
            owner_user_id=owner_user_id,
            stage=stage,
            status=status,
            open_only=open_only,
            closed_only=closed_only,
            won_only=won_only,
            lost_only=lost_only,
            on_hold_only=on_hold_only,
            overdue_next_action=overdue_next_action,
            closing_soon=closing_soon,
            search=search,
            client_search=client_search,
            project_id=project_id,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
        if self.context is not None and self.context.role != "admin":
            scoped_rows = []
            for row in rows:
                try:
                    self._guard_deal_record(row, operation="list_deals")
                except BusinessAuthorizationError:
                    continue
                scoped_rows.append(row)
            rows = scoped_rows
            total = len(scoped_rows)
        return DealListResponse(deals=rows, total=total)

    def transition_stage(
        self,
        deal_id: str,
        payload: DealStageUpdate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        with self._lock:
            self._authorize(actor_role)
            deal = self.get_deal(deal_id)
            if deal.status in {DealStatus.WON, DealStatus.LOST}:
                raise InvalidDealTransitionError(
                    "Closed deals must be reopened explicitly."
                )
            if deal.stage == DealStage.ON_HOLD:
                raise InvalidDealTransitionError(
                    "Resume the deal before changing its stage."
                )
            if payload.stage in {DealStage.WON, DealStage.LOST}:
                raise InvalidDealTransitionError(
                    "Use the close endpoint to mark a deal WON or LOST."
                )
            if payload.stage == DealStage.ON_HOLD:
                return self.hold_deal(
                    deal_id,
                    DealHoldRequest(reason=payload.reason),
                    actor_user_id=actor_user_id,
                    actor_role=actor_role,
                )
            if payload.stage == deal.stage:
                raise InvalidDealTransitionError("The new stage must differ from the current stage.")
            try:
                current_index = self.STAGE_ORDER.index(deal.stage)
                target_index = self.STAGE_ORDER.index(payload.stage)
            except ValueError as exc:
                raise InvalidDealTransitionError("Invalid pipeline stage.") from exc
            if target_index != current_index + 1:
                raise InvalidDealTransitionError(
                    "Deals must follow the next pipeline stage in sequence."
                )
            atomic_transition = getattr(self.repository, "transition_deal_stage_atomic", None)
            if self.context is not None and callable(atomic_transition):
                deal = atomic_transition(deal_id, payload.stage.value, payload.reason or "")
                self._notify(title="Deal stage updated",
                    message=f"Deal '{deal.title}' moved to {payload.stage.value}.",
                    recipient=deal.owner_user_id, deal_id=deal.id)
                return deal
            now = datetime.now(timezone.utc)
            old_stage = deal.stage
            deal = deal.model_copy(
                update={
                    "stage": payload.stage,
                    "previous_stage": old_stage,
                    "status": DealStatus.OPEN,
                    "updated_at": now,
                }
            )
            deal = self.repository.update_deal(deal)
            self.repository.add_deal_stage_history(
                DealStageHistoryEntry(
                    id=str(uuid.uuid4()),
                    deal_id=deal.id,
                    from_stage=old_stage,
                    to_stage=payload.stage,
                    changed_by=actor_user_id,
                    reason=payload.reason,
                    changed_at=now,
                )
            )
            self._record_activity(
                deal.id,
                DealActivityType.STAGE_CHANGED,
                f"Stage changed from {old_stage.value} to {payload.stage.value}.",
                actor_user_id=actor_user_id,
                metadata={"from_stage": old_stage.value, "to_stage": payload.stage.value},
            )
            self._notify(
                title="Deal stage updated",
                message=f"Deal '{deal.title}' moved to {payload.stage.value}.",
                recipient=deal.owner_user_id,
                deal_id=deal.id,
            )
            return deal

    def hold_deal(
        self,
        deal_id: str,
        payload: DealHoldRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        self._authorize(actor_role)
        deal = self.get_deal(deal_id)
        if deal.status in {DealStatus.WON, DealStatus.LOST}:
            raise InvalidDealTransitionError("A closed deal cannot be put on hold.")
        atomic_hold = getattr(self.repository, "set_deal_hold_atomic", None)
        if self.context is not None and callable(atomic_hold):
            return atomic_hold(deal_id, True, payload.reason or "")
        now = datetime.now(timezone.utc)
        previous = deal.stage if deal.stage != DealStage.ON_HOLD else deal.previous_stage
        deal = deal.model_copy(update={
            "stage": DealStage.ON_HOLD,
            "previous_stage": previous,
            "status": DealStatus.ON_HOLD,
            "updated_at": now,
        })
        deal = self.repository.update_deal(deal)
        self.repository.add_deal_stage_history(
            DealStageHistoryEntry(
                id=str(uuid.uuid4()),
                deal_id=deal.id,
                from_stage=previous,
                to_stage=DealStage.ON_HOLD,
                changed_by=actor_user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        self._record_activity(
            deal.id,
            DealActivityType.ON_HOLD,
            "Deal put on hold.",
            actor_user_id=actor_user_id,
            metadata={"reason": payload.reason or ""},
        )
        return deal

    def resume_deal(
        self,
        deal_id: str,
        payload: DealResumeRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        self._authorize(actor_role)
        deal = self.get_deal(deal_id)
        if deal.stage != DealStage.ON_HOLD:
            raise InvalidDealTransitionError("Only deals on hold can be resumed.")
        atomic_hold = getattr(self.repository, "set_deal_hold_atomic", None)
        if self.context is not None and callable(atomic_hold):
            return atomic_hold(deal_id, False, payload.reason or "")
        target = deal.previous_stage or DealStage.NEW
        now = datetime.now(timezone.utc)
        deal = deal.model_copy(update={
            "stage": target,
            "previous_stage": DealStage.ON_HOLD,
            "status": DealStatus.OPEN,
            "updated_at": now,
        })
        deal = self.repository.update_deal(deal)
        self.repository.add_deal_stage_history(
            DealStageHistoryEntry(
                id=str(uuid.uuid4()),
                deal_id=deal.id,
                from_stage=DealStage.ON_HOLD,
                to_stage=target,
                changed_by=actor_user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        self._record_activity(
            deal.id,
            DealActivityType.RESUMED,
            "Deal resumed.",
            actor_user_id=actor_user_id,
            metadata={"resumed_stage": target.value},
        )
        return deal

    def close_deal(
        self,
        deal_id: str,
        payload: DealCloseRequest,
        *,
        context: TrustedBusinessContext,
    ) -> DealRecord:
        self._authorize(context.role)
        deal = self.get_deal(deal_id)
        if deal.status in {DealStatus.WON, DealStatus.LOST}:
            raise InvalidDealTransitionError("Deal is already closed.")
        target_stage = DealStage.WON if payload.stage == "WON" else DealStage.LOST
        target_status = DealStatus.WON if payload.stage == "WON" else DealStatus.LOST
        atomic_close = getattr(self.repository, "close_deal_atomic", None)
        if self.context is not None and callable(atomic_close):
            deal = atomic_close(deal_id, target_status.value, payload.reason or "")
            self._notify(title=f"Deal {payload.stage.title()}",
                message=f"Deal '{deal.title}' was explicitly closed as {payload.stage}.",
                recipient=deal.owner_user_id, deal_id=deal.id)
            return deal
        now = datetime.now(timezone.utc)
        old_stage = deal.stage
        deal = deal.model_copy(update={
            "stage": target_stage,
            "previous_stage": old_stage,
            "status": target_status,
            "closed_at": now,
            "updated_at": now,
        })
        deal = self.repository.update_deal(deal)
        self.repository.add_deal_stage_history(
            DealStageHistoryEntry(
                id=str(uuid.uuid4()),
                deal_id=deal.id,
                from_stage=old_stage,
                to_stage=target_stage,
                changed_by=context.user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        activity_type = (
            DealActivityType.WON if target_status == DealStatus.WON
            else DealActivityType.LOST
        )
        self._record_activity(
            deal.id,
            activity_type,
            f"Deal marked {payload.stage}.",
            actor_user_id=context.user_id,
            metadata={"reason": payload.reason or ""},
        )
        self._notify(
            title=f"Deal {payload.stage.title()}",
            message=f"Deal '{deal.title}' was explicitly closed as {payload.stage}.",
            recipient=deal.owner_user_id,
            deal_id=deal.id,
        )
        return deal

    def reopen_deal(
        self,
        deal_id: str,
        payload: DealReopenRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        self._authorize(actor_role)
        deal = self.get_deal(deal_id)
        if deal.status not in {DealStatus.WON, DealStatus.LOST}:
            raise InvalidDealTransitionError("Only closed deals can be reopened.")
        if payload.stage in {DealStage.WON, DealStage.LOST, DealStage.ON_HOLD}:
            raise InvalidDealTransitionError(
                "Reopened deals must return to an open pipeline stage."
            )
        atomic_reopen = getattr(self.repository, "reopen_deal_atomic", None)
        if self.context is not None and callable(atomic_reopen):
            return atomic_reopen(deal_id, payload.stage.value, payload.reason or "")
        now = datetime.now(timezone.utc)
        old_stage = deal.stage
        deal = deal.model_copy(update={
            "stage": payload.stage,
            "previous_stage": old_stage,
            "status": DealStatus.OPEN,
            "closed_at": None,
            "updated_at": now,
        })
        deal = self.repository.update_deal(deal)
        self.repository.add_deal_stage_history(
            DealStageHistoryEntry(
                id=str(uuid.uuid4()),
                deal_id=deal.id,
                from_stage=old_stage,
                to_stage=payload.stage,
                changed_by=actor_user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        self._record_activity(
            deal.id,
            DealActivityType.REOPENED,
            "Closed deal reopened.",
            actor_user_id=actor_user_id,
            metadata={"reason": payload.reason, "stage": payload.stage.value},
        )
        return deal

    def assign_owner(
        self,
        deal_id: str,
        payload: DealAssignRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        self._authorize(actor_role)
        deal = self.get_deal(deal_id)
        if deal.owner_user_id is not None:
            raise DealValidationError(
                "Use reassign for an existing owner."
            )
        self._validate_owner(payload.owner_user_id)
        now = datetime.now(timezone.utc)
        deal = deal.model_copy(update={
            "owner_user_id": payload.owner_user_id,
            "updated_at": now,
        })
        deal = self.repository.update_deal(deal)
        self.repository.add_deal_ownership_history(
            DealOwnershipHistoryEntry(
                id=str(uuid.uuid4()),
                deal_id=deal.id,
                from_owner_user_id=None,
                to_owner_user_id=payload.owner_user_id,
                changed_by=actor_user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        self._record_activity(
            deal.id,
            DealActivityType.OWNER_ASSIGNED,
            "Deal owner assigned.",
            actor_user_id=actor_user_id,
            metadata={"owner_user_id": payload.owner_user_id},
        )
        return deal

    def reassign_owner(
        self,
        deal_id: str,
        payload: DealAssignRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        self._authorize(actor_role)
        deal = self.get_deal(deal_id)
        self._validate_owner(payload.owner_user_id)
        if deal.owner_user_id == payload.owner_user_id:
            raise DealValidationError("The deal is already assigned to this owner.")
        now = datetime.now(timezone.utc)
        previous_owner = deal.owner_user_id
        deal = deal.model_copy(update={
            "owner_user_id": payload.owner_user_id,
            "updated_at": now,
        })
        deal = self.repository.update_deal(deal)
        self.repository.add_deal_ownership_history(
            DealOwnershipHistoryEntry(
                id=str(uuid.uuid4()),
                deal_id=deal.id,
                from_owner_user_id=previous_owner,
                to_owner_user_id=payload.owner_user_id,
                changed_by=actor_user_id,
                reason=payload.reason,
                changed_at=now,
            )
        )
        self._record_activity(
            deal.id,
            DealActivityType.OWNER_REASSIGNED,
            "Deal reassigned.",
            actor_user_id=actor_user_id,
            metadata={
                "from_owner_user_id": previous_owner or "",
                "to_owner_user_id": payload.owner_user_id,
            },
        )
        return deal

    def get_history(
        self,
        deal_id: str,
        *,
        actor_role: Optional[str] = None,
    ) -> DealHistoryResponse:
        self.get_deal(deal_id)
        include_notes = (actor_role or "").strip().lower() in {"admin", "employee"}
        return DealHistoryResponse(
            stages=self.repository.list_deal_stage_history(deal_id),
            ownership=self.repository.list_deal_ownership_history(deal_id),
            activities=self.repository.list_deal_activities(deal_id),
            notes=(
                self.repository.list_deal_notes(deal_id)
                if include_notes
                else []
            ),
        )

    def list_activities(self, deal_id: str) -> list:
        self.get_deal(deal_id)
        return self.repository.list_deal_activities(deal_id)

    def add_activity(
        self,
        deal_id: str,
        *,
        description: str,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
        metadata: Optional[dict] = None,
        idempotency_key: Optional[str] = None,
    ):
        self._authorize(actor_role)
        self.get_deal(deal_id)
        return self._record_activity(
            deal_id,
            DealActivityType.UPDATED,
            description,
            actor_user_id=actor_user_id,
            metadata=metadata,
            idempotency_key=idempotency_key,
        )

    def add_note(
        self,
        deal_id: str,
        note: str,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealNote:
        self._authorize(actor_role, require_notes_access=True)
        self.get_deal(deal_id)
        now = datetime.now(timezone.utc)
        record = DealNote(
            id=str(uuid.uuid4()),
            deal_id=deal_id,
            author_user_id=actor_user_id or "",
            note=note,
            created_at=now,
        )
        record = self.repository.add_deal_note(record)
        self._record_activity(
            deal_id,
            DealActivityType.NOTE_ADDED,
            "Internal note added.",
            actor_user_id=actor_user_id,
        )
        return record

    def list_notes(
        self,
        deal_id: str,
        *,
        actor_role: Optional[str] = None,
    ) -> list:
        self._authorize(actor_role, require_notes_access=True)
        self.get_deal(deal_id)
        return self.repository.list_deal_notes(deal_id)

    def get_ownership_history(self, deal_id: str) -> list:
        self.get_deal(deal_id)
        return self.repository.list_deal_ownership_history(deal_id)
