"""Deal pipeline management service for Member 4."""

from datetime import datetime, timezone
import threading
import uuid
from typing import Optional

from .contracts import QualifiedOpportunityProvider, TeamProvider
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
    ) -> None:
        self.repository = repository
        self.opportunity_provider = opportunity_provider
        self.team_provider = team_provider
        self._lock = threading.RLock()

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
        if not member.is_eligible:
            raise DealValidationError(f"Team member '{member.name}' is not eligible.")
        if member.availability == AvailabilityStatus.UNAVAILABLE:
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

    def create_deal(
        self,
        payload: DealCreate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        with self._lock:
            self._authorize(actor_role)
            opportunity = self.opportunity_provider.get_opportunity(payload.project_id)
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
                self._record_activity(
                    deal.id,
                    DealActivityType.OWNER_ASSIGNED,
                    "Responsible owner assigned.",
                    actor_user_id=actor_user_id,
                    metadata={"owner_user_id": payload.owner_user_id},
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
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> DealRecord:
        self._authorize(actor_role)
        deal = self.get_deal(deal_id)
        if deal.status in {DealStatus.WON, DealStatus.LOST}:
            raise InvalidDealTransitionError("Deal is already closed.")
        target_stage = DealStage.WON if payload.stage == "WON" else DealStage.LOST
        target_status = DealStatus.WON if payload.stage == "WON" else DealStatus.LOST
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
                changed_by=actor_user_id,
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
            actor_user_id=actor_user_id,
            metadata={"reason": payload.reason or ""},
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
