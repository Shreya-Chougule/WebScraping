"""Proposal, pricing, negotiation, and counteroffer management."""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import threading
import uuid
from typing import Any, Dict, Iterable, List, Optional

from .context import TrustedBusinessContext
from .models import (
    CounterofferActionRequest,
    CounterofferCreate,
    CounterofferRecord,
    CounterofferReviseRequest,
    CounterofferStatus,
    DealStatus,
    NegotiationCreate,
    NegotiationListResponse,
    NegotiationRecord,
    NegotiationStatus,
    NegotiationUpdate,
    PricingApprovalDecision,
    PricingApprovalRecord,
    PricingApprovalRequest,
    PricingApprovalStatus,
    PricingLineItemRecord,
    PricingRequest,
    PricingSummary,
    PricingType,
    ProposalActionRequest,
    ProposalAuditRecord,
    ProposalCreate,
    ProposalListResponse,
    ProposalRecord,
    ProposalRejectRequest,
    ProposalStatus,
    ProposalUpdate,
    ProposalVersionCreate,
    ProposalVersionListResponse,
    ProposalVersionRecord,
)
from .repository import CommunicationRepositoryProtocol, RepositoryInvariantError
from .deal_service import DealNotFoundError
from .legacy_runtime import require_synthetic_test_runtime
from .authorization import BusinessAuthorizationError, BusinessPermission, require_permission, require_service_binding
from .context_boundary import bind_trusted_methods
from .notification_recipients import dispatch_resolved_notification


class ProposalError(Exception):
    pass


class ProposalNotFoundError(ProposalError):
    pass


class ProposalValidationError(ProposalError):
    pass


class DuplicateProposalError(ProposalError):
    pass


class ProposalAuthorizationError(ProposalError):
    pass


class InvalidProposalStateError(ProposalError):
    pass


class NegotiationNotFoundError(ProposalError):
    pass


class CounterofferNotFoundError(ProposalError):
    pass


class ProposalService:
    """In-memory proposal and negotiation orchestration integrated with DealService."""

    def __init__(
        self,
        repository: CommunicationRepositoryProtocol,
        deal_service=None,
        *,
        deal_repository=None,
        context: Optional[TrustedBusinessContext] = None,
        pricing_capability_resolver=None,
        recipient_resolver=None,
        notification_dispatcher=None,
    ) -> None:
        if context is None:
            require_synthetic_test_runtime()
        else:
            if deal_service is None or getattr(deal_service, "context", None) != context:
                raise BusinessAuthorizationError("A DealService bound to the same verified context is required.")
            if getattr(deal_service, "repository", None) is not repository:
                raise BusinessAuthorizationError("Proposal and deal services must share one tenant-bound repository.")
            require_service_binding(context, repository, deal_service)
        self.context = context
        self.repository = repository
        self.deal_service = deal_service
        self.deal_repository = deal_repository
        self.pricing_capability_resolver = pricing_capability_resolver
        self.recipient_resolver = recipient_resolver
        self.notification_dispatcher = notification_dispatcher
        self._lock = threading.RLock()
        bind_trusted_methods(
            self,
            (
                "create_proposal", "get_proposal", "list_proposals", "update_proposal",
                "create_version", "list_versions", "submit_approval", "approve_proposal",
                "reject_proposal", "mark_ready", "record_sharing", "withdraw_proposal",
                "expire_proposal", "accept_proposal", "decline_proposal", "get_pricing",
                "put_pricing", "submit_pricing_approval", "approve_pricing",
                "reject_pricing", "create_negotiation", "list_negotiations",
                "get_negotiation", "update_negotiation", "create_counteroffer",
                "list_counteroffers", "get_counteroffer", "accept_counteroffer",
                "reject_counteroffer", "revise_counteroffer", "list_audit",
            ),
            self._guard_context_operation,
        )

    @property
    def bound_organization_id(self) -> Optional[str]:
        return self.context.organization_id if self.context is not None else None

    def _guard_deal(self, deal_id: str, operation: str) -> Any:
        if self.context is None:
            return self._deal(deal_id)
        if self.deal_service is None or getattr(self.deal_service, "context", None) != self.context:
            raise BusinessAuthorizationError("A matching verified DealService is unavailable.")
        deal = self._deal(deal_id)
        self.deal_service._guard_deal_record(deal, operation=operation)
        return deal

    def _resolve_proposal_deal(self, proposal_id: str, operation: str):
        proposal = self._proposal(proposal_id)
        # Pricing review is a separately granted organization capability. A
        # reviewer may decide a pending pricing request without becoming the
        # deal owner or gaining access to the rest of the deal workspace.
        if operation in {"approve_pricing", "reject_pricing", "accept_counteroffer", "reject_counteroffer"} and self.context is not None:
            # The pricing capability is checked below before the operation is
            # returned. Read the already organization-bound relationship from
            # the shared repository here; DealService.get_deal additionally
            # enforces ordinary owner access and incorrectly blocks a
            # separately authorized pricing reviewer.
            deal = self.repository.get_deal(proposal.deal_id)
            if deal is None:
                raise BusinessAuthorizationError("The proposal deal is unavailable in the active organization.")
        else:
            deal = self._guard_deal(proposal.deal_id, operation)
        if proposal.project_id != deal.project_id or proposal.contact_id != deal.contact_id:
            raise BusinessAuthorizationError("Proposal relationships do not match the verified deal.")
        return proposal, deal

    def _guard_context_operation(self, operation: str, arguments: dict) -> None:
        ctx = self.context
        if ctx is None:
            return
        if ctx.role == "viewer":
            raise BusinessAuthorizationError("Viewer access to business operations is read-only and unavailable.")
        if operation == "create_proposal":
            payload = arguments.get("payload")
            deal_id = getattr(payload, "deal_id", None)
            if not isinstance(deal_id, str):
                raise BusinessAuthorizationError("A verified deal relationship is required.")
            deal = self._guard_deal(deal_id, operation)
            if deal.status in {DealStatus.WON, DealStatus.LOST}:
                raise BusinessAuthorizationError("A proposal cannot be created for a closed deal.")
            if ctx.role != "admin" and deal.owner_user_id != ctx.user_id:
                raise BusinessAuthorizationError("Proposal creation requires the responsible deal owner or an administrator.")
            return

        if operation == "list_proposals":
            deal_id = arguments.get("deal_id")
            if not isinstance(deal_id, str):
                raise BusinessAuthorizationError("A verified deal relationship is required.")
            self._guard_deal(deal_id, operation)
            return

        proposal_id = arguments.get("proposal_id")
        if isinstance(proposal_id, str):
            proposal, deal = self._resolve_proposal_deal(proposal_id, operation)
        else:
            negotiation_id = arguments.get("negotiation_id")
            counteroffer_id = arguments.get("counteroffer_id")
            if isinstance(negotiation_id, str):
                negotiation = self.repository.get_negotiation(negotiation_id)
                if negotiation is None:
                    return
                proposal, deal = self._resolve_proposal_deal(negotiation.proposal_id, operation)
                if operation in {"get_negotiation", "list_negotiations"} and ctx.role != "admin" and deal.owner_user_id != ctx.user_id:
                    raise BusinessAuthorizationError("Restricted negotiation details are available only to the deal owner or an administrator.")
                if operation in {"create_negotiation", "update_negotiation"} and ctx.role != "admin" and deal.owner_user_id != ctx.user_id:
                    payload = arguments.get("payload")
                    changes = payload.model_dump(exclude_unset=True) if payload is not None else {}
                    if "internal_notes" in changes:
                        raise BusinessAuthorizationError("Restricted commercial notes are available only to the deal owner or an administrator.")
            elif isinstance(counteroffer_id, str):
                counteroffer = self.repository.get_counteroffer(counteroffer_id)
                if counteroffer is None:
                    return
                proposal, deal = self._resolve_proposal_deal(counteroffer.proposal_id, operation)
            else:
                return

        read_operations = {
            "get_proposal", "list_proposals", "list_versions", "get_pricing",
        }
        pricing_review = operation in {
            "approve_pricing", "reject_pricing", "accept_counteroffer", "reject_counteroffer"
        }
        if (operation not in read_operations and not pricing_review
                and ctx.role != "admin" and deal.owner_user_id != ctx.user_id):
            raise BusinessAuthorizationError("This commercial operation is limited to the deal owner or an administrator.")

        if operation in {"approve_proposal", "reject_proposal"} and ctx.role != "admin":
            raise BusinessAuthorizationError("Proposal review requires organization Admin authority.")

        if operation == "create_negotiation" and ctx.role != "admin" and deal.owner_user_id != ctx.user_id:
            payload = arguments.get("payload")
            if payload is not None and payload.internal_notes:
                raise BusinessAuthorizationError("Restricted commercial notes are available only to the deal owner or an administrator.")

        if operation in {
            "get_negotiation", "list_negotiations", "list_counteroffers",
            "get_counteroffer", "list_audit",
        } and ctx.role != "admin" and deal.owner_user_id != ctx.user_id:
            raise BusinessAuthorizationError("Restricted negotiation details are available only to the deal owner or an administrator.")

        if operation in {"approve_pricing", "reject_pricing", "accept_counteroffer", "reject_counteroffer"}:
            require_permission(
                ctx,
                BusinessPermission.REVIEW_PRICING,
                capability_resolver=self.pricing_capability_resolver,
            )
            if operation in {"accept_counteroffer", "reject_counteroffer"}:
                counteroffer_id = arguments.get("counteroffer_id")
                counteroffer = self.repository.get_counteroffer(counteroffer_id) if isinstance(counteroffer_id, str) else None
                if counteroffer is None or counteroffer.created_by == ctx.user_id:
                    raise BusinessAuthorizationError("An independent pricing reviewer must decide the counteroffer.")
                return
            approvals = self.repository.list_pricing_approvals(proposal.id)
            pending = next((row for row in reversed(approvals) if row.status == PricingApprovalStatus.PENDING_APPROVAL), None)
            if pending is not None and pending.requested_by == ctx.user_id:
                raise BusinessAuthorizationError("The pricing requester cannot approve or reject their own request.")

    def _notify_pricing_review(self, proposal: ProposalRecord) -> None:
        if self.context is None or self.recipient_resolver is None or self.notification_dispatcher is None:
            return
        try:
            dispatch_resolved_notification(
                resolver=self.recipient_resolver,
                dispatcher=self.notification_dispatcher,
                context=self.context,
                event_kind="pricing_approval",
                requested_user_ids=(),
                title="Pricing approval required",
                message="A proposal requires an authorized pricing review.",
                notif_type="high_priority",
                link=f"/proposals/{proposal.id}",
            )
        except Exception:
            # A missing or invalid recipient contract never triggers a broadcast.
            return

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _currency(value: str) -> str:
        currency = (value or "").strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ProposalValidationError("Currency must be a valid three-letter code.")
        return currency

    @staticmethod
    def _money(value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @staticmethod
    def _authorized(role: Optional[str]) -> bool:
        return (role or "").strip().lower() in {"admin", "employee"}

    def _authorize(self, role: Optional[str]) -> None:
        if self.context is not None:
            if self.context.role == "viewer":
                raise BusinessAuthorizationError("Viewer access to business operations is read-only and unavailable.")
            return
        if not self._authorized(role):
            raise ProposalAuthorizationError(
                "Only authorized employees or administrators can manage proposals."
            )

    def _deal(self, deal_id: str):
        if self.context is not None:
            if self.deal_service is None or getattr(self.deal_service, "context", None) != self.context:
                raise BusinessAuthorizationError("A matching verified DealService is unavailable.")
            try:
                return self.deal_service.get_deal(deal_id)
            except DealNotFoundError as exc:
                raise ProposalValidationError(str(exc)) from exc
        if self.deal_service is not None:
            try:
                return self.deal_service.get_deal(deal_id)
            except DealNotFoundError as exc:
                raise ProposalValidationError(str(exc)) from exc
        if self.deal_repository is not None:
            deal = self.deal_repository.get_deal(deal_id)
            if deal is not None:
                return deal
        deal = getattr(self.repository, "get_deal", lambda _: None)(deal_id)
        if deal is None:
            raise ProposalValidationError(f"Deal '{deal_id}' was not found.")
        return deal

    def _audit(
        self,
        *,
        proposal_id: str,
        entity_type: str,
        entity_id: str,
        event_type: str,
        actor_user_id: Optional[str],
        description: str,
        metadata: Optional[Dict[str, str]] = None,
    ) -> ProposalAuditRecord:
        audit = ProposalAuditRecord(
            id=str(uuid.uuid4()),
            entity_type=entity_type,
            entity_id=entity_id,
            proposal_id=proposal_id,
            event_type=event_type,
            actor_user_id=actor_user_id,
            description=description,
            metadata={str(k): str(v) for k, v in (metadata or {}).items()},
            created_at=datetime.now(timezone.utc),
        )
        return self.repository.add_proposal_audit(audit)

    def _proposal(self, proposal_id: str) -> ProposalRecord:
        proposal = self.repository.get_proposal(proposal_id)
        if proposal is None:
            raise ProposalNotFoundError(f"Proposal '{proposal_id}' was not found.")
        return proposal

    def _snapshot(self, proposal: ProposalRecord) -> Dict[str, str]:
        return {
            "title": proposal.title,
            "description": proposal.description or "",
            "scope_of_work": proposal.scope_of_work or "",
            "objectives": proposal.objectives or "",
            "deliverables": proposal.deliverables or "",
            "milestones": json.dumps(
                [item.model_dump(mode="json") for item in proposal.milestones],
                sort_keys=True, separators=(",", ":"),
            ),
            "assumptions": proposal.assumptions or "",
            "exclusions": proposal.exclusions or "",
            "estimated_timeline": proposal.estimated_timeline or "",
            "payment_terms": proposal.payment_terms or "",
            "valid_until": proposal.valid_until.isoformat() if proposal.valid_until else "",
            "currency": proposal.currency,
            "pricing_type": proposal.pricing_type.value,
        }

    def create_proposal(
        self,
        payload: ProposalCreate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        with self._lock:
            self._authorize(actor_role)
            deal = self._deal(payload.deal_id)
            if getattr(deal, "status", None) in {DealStatus.WON, DealStatus.LOST}:
                raise ProposalValidationError(
                    "A proposal cannot be created for a closed deal."
                )
            if payload.idempotency_key:
                replay = self.repository.find_proposal_by_idempotency_key(
                    payload.deal_id, payload.idempotency_key
                )
                if replay is not None:
                    return replay
            if self.repository.find_active_proposal(payload.deal_id) is not None:
                raise DuplicateProposalError(
                    "An active proposal already exists for this deal."
                )
            now = datetime.now(timezone.utc)
            proposal = ProposalRecord(
                id=str(uuid.uuid4()),
                deal_id=payload.deal_id,
                contact_id=deal.contact_id,
                project_id=deal.project_id,
                title=payload.title,
                description=payload.description,
                scope_of_work=payload.scope_of_work,
                objectives=payload.objectives,
                deliverables=payload.deliverables,
                milestones=payload.milestones,
                assumptions=payload.assumptions,
                exclusions=payload.exclusions,
                estimated_timeline=payload.estimated_timeline,
                payment_terms=payload.payment_terms,
                valid_until=self._utc(payload.valid_until) if payload.valid_until else None,
                currency=self._currency(payload.currency),
                pricing_type=payload.pricing_type,
                current_version=1,
                status=ProposalStatus.DRAFT,
                pricing_status=PricingApprovalStatus.NOT_SUBMITTED,
                created_by=actor_user_id,
                idempotency_key=payload.idempotency_key,
                created_at=now,
                updated_at=now,
            )
            try:
                proposal = self.repository.create_proposal(proposal)
            except RepositoryInvariantError as exc:
                raise DuplicateProposalError(str(exc)) from exc
            if getattr(self.repository, "is_persistent", False):
                # The transactional create RPC inserts version 1 and the
                # immutable creation audit in the same database transaction.
                # Re-inserting those records through the legacy service path
                # would conflict with the already committed snapshot.
                return proposal
            self.repository.add_proposal_version(
                ProposalVersionRecord(
                    id=str(uuid.uuid4()),
                    proposal_id=proposal.id,
                    version=1,
                    snapshot=self._snapshot(proposal),
                    revision_reason="Initial proposal version",
                    created_by=actor_user_id,
                    created_at=now,
                    previous_version=None,
                )
            )
            self._audit(
                proposal_id=proposal.id,
                entity_type="proposal",
                entity_id=proposal.id,
                event_type="proposal_created",
                actor_user_id=actor_user_id,
                description="Proposal created.",
                metadata={"deal_id": proposal.deal_id, "version": "1"},
            )
            return proposal

    def get_proposal(self, proposal_id: str) -> ProposalRecord:
        return self._proposal(proposal_id)

    def list_proposals(self, deal_id: str) -> ProposalListResponse:
        rows = self.repository.list_proposals(deal_id)
        return ProposalListResponse(proposals=rows, total=len(rows))

    def update_proposal(
        self,
        proposal_id: str,
        payload: ProposalUpdate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        with self._lock:
            self._authorize(actor_role)
            proposal = self._proposal(proposal_id)
            if proposal.status in {
                ProposalStatus.ACCEPTED,
                ProposalStatus.REJECTED,
                ProposalStatus.WITHDRAWN,
                ProposalStatus.EXPIRED,
            }:
                raise InvalidProposalStateError(
                    "A terminal proposal cannot be edited."
                )
            updates = payload.model_dump(exclude_unset=True)
            updates.pop("revision_reason", None)
            if "valid_until" in updates and updates["valid_until"] is not None:
                updates["valid_until"] = self._utc(updates["valid_until"])
            if "currency" in updates and updates["currency"] is not None:
                updates["currency"] = self._currency(updates["currency"])

            now = datetime.now(timezone.utc)
            changes = {key: value for key, value in updates.items()
                       if getattr(proposal, key) != value}
            if not changes:
                return proposal
            previous = proposal
            new_version = previous.current_version + 1
            proposal = proposal.model_copy(update={
                **changes,
                "current_version": new_version,
                "status": ProposalStatus.DRAFT,
                "pricing_status": PricingApprovalStatus.NOT_SUBMITTED,
                "updated_at": now,
            })
            version = ProposalVersionRecord(
                id=str(uuid.uuid4()), proposal_id=proposal.id, version=new_version,
                snapshot=self._snapshot(proposal),
                revision_reason=payload.revision_reason or "Proposal revision",
                created_by=actor_user_id, created_at=now,
                previous_version=previous.current_version,
            )
            revise = getattr(self.repository, "revise_proposal", None)
            if callable(revise):
                proposal = revise(proposal, version)
            else:
                # Compatibility path for repository adapters without the
                # atomic revision contract. Version first so the immutable
                # history is not silently lost if the record update fails.
                self.repository.add_proposal_version(version)
                proposal = self.repository.update_proposal(proposal)
            if not getattr(self.repository, "proposal_revisions_are_atomic", False):
                self._audit(
                    proposal_id=proposal.id, entity_type="proposal", entity_id=proposal.id,
                    event_type="proposal_edited", actor_user_id=actor_user_id,
                    description="Proposal edited and a new immutable version was recorded.",
                    metadata={"version": str(proposal.current_version),
                              "revision_reason": payload.revision_reason or ""},
                )
            return proposal

    def create_version(
        self,
        proposal_id: str,
        payload: ProposalVersionCreate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalVersionRecord:
        self._authorize(actor_role)
        transition = getattr(self.repository, "transition_proposal_atomic", None)
        if callable(transition) and payload.idempotency_key:
            return transition(proposal_id, "ready", payload.comments, payload.idempotency_key)
        proposal = self._proposal(proposal_id)
        if proposal.status in {
            ProposalStatus.ACCEPTED,
            ProposalStatus.REJECTED,
            ProposalStatus.WITHDRAWN,
            ProposalStatus.EXPIRED,
        }:
            raise InvalidProposalStateError("Terminal proposals cannot be versioned.")
        now = datetime.now(timezone.utc)
        new_version = proposal.current_version + 1
        proposal = proposal.model_copy(
            update={
                "current_version": new_version,
                "status": ProposalStatus.DRAFT,
                "pricing_status": PricingApprovalStatus.NOT_SUBMITTED,
                "updated_at": now,
            }
        )
        if payload.snapshot:
            snapshot = dict(payload.snapshot)
        else:
            snapshot = self._snapshot(proposal)
        proposal = self.repository.update_proposal(proposal)
        version = ProposalVersionRecord(
            id=str(uuid.uuid4()),
            proposal_id=proposal.id,
            version=new_version,
            snapshot=snapshot,
            revision_reason=payload.revision_reason,
            created_by=actor_user_id,
            created_at=now,
            previous_version=proposal.current_version - 1,
        )
        version = self.repository.add_proposal_version(version)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal_version",
            entity_id=version.id,
            event_type="proposal_version_created",
            actor_user_id=actor_user_id,
            description="A new proposal version was created.",
            metadata={"version": str(new_version), "reason": payload.revision_reason},
        )
        return version

    def list_versions(
        self, proposal_id: str
    ) -> ProposalVersionListResponse:
        self._proposal(proposal_id)
        rows = self.repository.list_proposal_versions(proposal_id)
        return ProposalVersionListResponse(versions=rows, total=len(rows))

    def submit_approval(
        self,
        proposal_id: str,
        payload: ProposalActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        transition = getattr(self.repository, "transition_proposal_atomic", None)
        if callable(transition) and payload.idempotency_key:
            proposal = transition(proposal_id, "submit", payload.comments, payload.idempotency_key)
            self._audit(
                proposal_id=proposal.id, entity_type="proposal", entity_id=proposal.id,
                event_type="proposal_submitted_for_approval", actor_user_id=actor_user_id,
                description="Proposal submitted for internal approval.", metadata={"comments": payload.comments or ""},
            )
            return proposal
        proposal = self._proposal(proposal_id)
        if proposal.status not in {ProposalStatus.DRAFT, ProposalStatus.APPROVED}:
            raise InvalidProposalStateError(
                "Only draft or approved proposals can be submitted for approval."
            )
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.PENDING_APPROVAL, "updated_at": datetime.now(timezone.utc)}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_submitted_for_approval",
            actor_user_id=actor_user_id,
            description="Proposal submitted for internal approval.",
            metadata={"comments": payload.comments or ""},
        )
        return proposal

    def approve_proposal(
        self,
        proposal_id: str,
        payload: ProposalActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        transition = getattr(self.repository, "transition_proposal_atomic", None)
        if callable(transition) and payload.idempotency_key:
            proposal = transition(proposal_id, "approve", payload.comments, payload.idempotency_key)
            self._audit(
                proposal_id=proposal.id, entity_type="proposal", entity_id=proposal.id,
                event_type="proposal_approved", actor_user_id=actor_user_id,
                description="Proposal approved internally.", metadata={"comments": payload.comments or ""},
            )
            return proposal
        proposal = self._proposal(proposal_id)
        if proposal.status != ProposalStatus.PENDING_APPROVAL:
            raise InvalidProposalStateError(
                "Only a proposal pending approval can be approved."
            )
        if actor_user_id and actor_user_id == proposal.created_by:
            raise ProposalAuthorizationError(
                "The proposal creator cannot approve their own proposal."
            )
        now = datetime.now(timezone.utc)
        proposal = proposal.model_copy(
            update={
                "status": ProposalStatus.APPROVED,
                "approved_by": actor_user_id,
                "approved_at": now,
                "updated_at": now,
            }
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_approved",
            actor_user_id=actor_user_id,
            description="Proposal approved internally.",
            metadata={"comments": payload.comments or ""},
        )
        return proposal

    def reject_proposal(
        self,
        proposal_id: str,
        payload: ProposalRejectRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        transition = getattr(self.repository, "transition_proposal_atomic", None)
        if callable(transition) and payload.idempotency_key:
            proposal = transition(proposal_id, "reject", payload.reason, payload.idempotency_key)
            self._audit(
                proposal_id=proposal.id, entity_type="proposal", entity_id=proposal.id,
                event_type="proposal_rejected", actor_user_id=actor_user_id,
                description="Proposal rejected.", metadata={"reason": payload.reason},
            )
            return proposal
        proposal = self._proposal(proposal_id)
        if proposal.status in {
            ProposalStatus.ACCEPTED,
            ProposalStatus.WITHDRAWN,
            ProposalStatus.EXPIRED,
        }:
            raise InvalidProposalStateError(
                "The proposal cannot be rejected in its current state."
            )
        now = datetime.now(timezone.utc)
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.REJECTED, "rejected_at": now, "updated_at": now}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_rejected",
            actor_user_id=actor_user_id,
            description="Proposal rejected.",
            metadata={"reason": payload.reason},
        )
        return proposal

    def mark_ready(
        self,
        proposal_id: str,
        payload: ProposalActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        if self.context is not None and self.context.role != "admin":
            raise ProposalAuthorizationError("Only an organization Admin can mark a proposal ready for sharing.")
        transition = getattr(self.repository, "transition_proposal_atomic", None)
        if callable(transition) and payload.idempotency_key:
            return transition(proposal_id, "ready", payload.comments, payload.idempotency_key)
        proposal = self._proposal(proposal_id)
        if proposal.status != ProposalStatus.APPROVED:
            raise InvalidProposalStateError(
                "Only an internally approved proposal can be marked ready."
            )
        lines = self.repository.list_pricing_lines(proposal_id, proposal.current_version)
        if lines and proposal.pricing_status != PricingApprovalStatus.APPROVED:
            raise ProposalAuthorizationError(
                "Pricing must be approved before the proposal can be shared."
            )
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.READY_FOR_CLIENT, "updated_at": datetime.now(timezone.utc)}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_marked_ready",
            actor_user_id=actor_user_id,
            description="Proposal marked ready for client review.",
        )
        return proposal

    def record_sharing(
        self,
        proposal_id: str,
        payload: ProposalActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        if proposal.status not in {ProposalStatus.READY_FOR_CLIENT, ProposalStatus.APPROVED}:
            raise InvalidProposalStateError(
                "Proposal must be approved and ready before sharing is recorded."
            )
        lines = self.repository.list_pricing_lines(proposal_id, proposal.current_version)
        if lines and proposal.pricing_status != PricingApprovalStatus.APPROVED:
            raise ProposalAuthorizationError(
                "Pricing approval is required before proposal sharing."
            )
        now = datetime.now(timezone.utc)
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.SHARED, "shared_at": now, "updated_at": now}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_sharing_recorded",
            actor_user_id=actor_user_id,
            description="Proposal sharing workflow event recorded.",
            metadata={"comments": payload.comments or ""},
        )
        return proposal

    def withdraw_proposal(
        self,
        proposal_id: str,
        payload: ProposalActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        if proposal.status in {ProposalStatus.ACCEPTED, ProposalStatus.WITHDRAWN}:
            raise InvalidProposalStateError(
                "The proposal cannot be withdrawn in its current state."
            )
        now = datetime.now(timezone.utc)
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.WITHDRAWN, "withdrawn_at": now, "updated_at": now}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_withdrawn",
            actor_user_id=actor_user_id,
            description="Proposal withdrawn.",
            metadata={"reason": payload.reason or ""},
        )
        return proposal

    def expire_proposal(
        self,
        proposal_id: str,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        if proposal.valid_until is None:
            raise InvalidProposalStateError("Proposal has no validity period.")
        if datetime.now(timezone.utc) < self._utc(proposal.valid_until):
            raise InvalidProposalStateError("Proposal has not reached its validity date.")
        now = datetime.now(timezone.utc)
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.EXPIRED, "expired_at": now, "updated_at": now}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_expired",
            actor_user_id=actor_user_id,
            description="Proposal expired.",
        )
        return proposal

    def accept_proposal(
        self,
        proposal_id: str,
        payload: ProposalActionRequest,
        *,
        context: TrustedBusinessContext,
    ) -> ProposalRecord:
        self._authorize(context.role)
        proposal = self._proposal(proposal_id)
        if proposal.status == ProposalStatus.ACCEPTED:
            return proposal
        if proposal.status not in {
            ProposalStatus.SHARED,
            ProposalStatus.APPROVED,
            ProposalStatus.READY_FOR_CLIENT,
        }:
            raise InvalidProposalStateError(
                "Only an approved, ready or shared proposal can be accepted."
            )
        now = datetime.now(timezone.utc)
        proposal = proposal.model_copy(
            update={"status": ProposalStatus.ACCEPTED, "accepted_at": now, "updated_at": now}
        )
        proposal = self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal.id,
            entity_type="proposal",
            entity_id=proposal.id,
            event_type="proposal_accepted",
            actor_user_id=context.user_id,
            description="Proposal accepted explicitly.",
            metadata={"reason": payload.reason or ""},
        )
        return proposal

    def decline_proposal(
        self,
        proposal_id: str,
        payload: ProposalRejectRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> ProposalRecord:
        return self.reject_proposal(
            proposal_id,
            ProposalRejectRequest(reason=payload.reason, idempotency_key=payload.idempotency_key),
            actor_user_id=actor_user_id,
            actor_role=actor_role,
        )

    def get_pricing(
        self, proposal_id: str
    ) -> PricingSummary:
        proposal = self._proposal(proposal_id)
        lines = self.repository.list_pricing_lines(
            proposal_id, proposal.current_version
        )
        subtotal = sum((line.subtotal for line in lines), Decimal("0"))
        discounts = sum((line.discount_amount for line in lines), Decimal("0"))
        taxable = sum((line.taxable_amount for line in lines), Decimal("0"))
        tax = sum((line.tax_amount for line in lines), Decimal("0"))
        total = sum((line.final_line_total for line in lines), Decimal("0"))
        return PricingSummary(
            proposal_id=proposal_id,
            version=proposal.current_version,
            currency=proposal.currency,
            pricing_type=proposal.pricing_type,
            line_items=lines,
            subtotal=self._money(subtotal),
            total_discounts=self._money(discounts),
            taxable_amount=self._money(taxable),
            tax_amount=self._money(tax),
            final_total=self._money(total),
        )

    def put_pricing(
        self,
        proposal_id: str,
        payload: PricingRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> PricingSummary:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        if proposal.status in {
            ProposalStatus.SHARED,
            ProposalStatus.ACCEPTED,
            ProposalStatus.REJECTED,
            ProposalStatus.WITHDRAWN,
            ProposalStatus.EXPIRED,
        }:
            raise InvalidProposalStateError(
                "Pricing cannot be changed on a shared or terminal proposal."
            )
        currency = self._currency(payload.currency or proposal.currency)
        pricing_type = payload.pricing_type or proposal.pricing_type
        now = datetime.now(timezone.utc)
        records: List[PricingLineItemRecord] = []
        for line in payload.line_items:
            quantity = line.quantity
            unit_price = line.unit_price
            discount = line.discount_percent
            tax_rate = line.tax_rate
            if quantity <= 0:
                raise ProposalValidationError("Pricing quantity must be positive.")
            if unit_price < 0:
                raise ProposalValidationError("Unit price cannot be negative.")
            if discount < 0 or discount > 100:
                raise ProposalValidationError("Discount must be between 0 and 100 percent.")
            if tax_rate < 0 or tax_rate > 100:
                raise ProposalValidationError("Tax rate must be between 0 and 100 percent.")
            subtotal = self._money(quantity * unit_price)
            discount_amount = self._money(subtotal * discount / Decimal("100"))
            taxable_amount = self._money(subtotal - discount_amount)
            tax_amount = self._money(taxable_amount * tax_rate / Decimal("100"))
            final_total = self._money(taxable_amount + tax_amount)
            records.append(
                PricingLineItemRecord(
                    id=str(uuid.uuid4()),
                    proposal_id=proposal_id,
                    version=proposal.current_version,
                    item_name=line.item_name,
                    description=line.description,
                    quantity=quantity,
                    unit=line.unit,
                    unit_price=self._money(unit_price),
                    discount_percent=discount,
                    tax_rate=tax_rate,
                    subtotal=subtotal,
                    discount_amount=discount_amount,
                    taxable_amount=taxable_amount,
                    tax_amount=tax_amount,
                    final_line_total=final_total,
                )
            )
        proposal = proposal.model_copy(
            update={
                "currency": currency,
                "pricing_type": pricing_type,
                "pricing_status": PricingApprovalStatus.NOT_SUBMITTED,
                "updated_at": now,
            }
        )
        save_pricing_atomically = getattr(self.repository, "save_pricing_draft_atomic", None)
        if callable(save_pricing_atomically):
            save_pricing_atomically(
                proposal_id,
                proposal.current_version,
                currency,
                pricing_type.value,
                records,
            )
        else:
            # Compatibility for narrow legacy test adapters. Production
            # repositories provide save_pricing_draft_atomic and persist the
            # proposal metadata and its lines in one transaction.
            proposal = self.repository.update_proposal(proposal)
            self.repository.replace_pricing_lines(
                proposal_id, proposal.current_version, records
            )
        self._audit(
            proposal_id=proposal_id,
            entity_type="pricing",
            entity_id=proposal_id,
            event_type="pricing_updated",
            actor_user_id=actor_user_id,
            description="Proposal pricing was updated.",
            metadata={"version": str(proposal.current_version), "currency": currency},
        )
        return self.get_pricing(proposal_id)

    def submit_pricing_approval(
        self,
        proposal_id: str,
        payload: PricingApprovalRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> PricingApprovalRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        if proposal.status in {ProposalStatus.SHARED, ProposalStatus.ACCEPTED, ProposalStatus.REJECTED, ProposalStatus.WITHDRAWN, ProposalStatus.EXPIRED}:
            raise InvalidProposalStateError(
                "Pricing cannot be submitted for approval in the current proposal state."
            )
        now = datetime.now(timezone.utc)
        approval = PricingApprovalRecord(
            id=str(uuid.uuid4()),
            proposal_id=proposal_id,
            version=proposal.current_version,
            status=PricingApprovalStatus.PENDING_APPROVAL,
            requested_by=actor_user_id,
            comments=payload.comments,
            created_at=now,
        )
        approval = self.repository.add_pricing_approval(approval)
        proposal = proposal.model_copy(
            update={"pricing_status": PricingApprovalStatus.PENDING_APPROVAL, "updated_at": now}
        )
        self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal_id,
            entity_type="pricing",
            entity_id=approval.id,
            event_type="pricing_approval_submitted",
            actor_user_id=actor_user_id,
            description="Pricing submitted for internal approval.",
            metadata={"version": str(proposal.current_version)},
        )
        self._notify_pricing_review(proposal)
        return approval

    def approve_pricing(
        self,
        proposal_id: str,
        payload: PricingApprovalDecision,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> PricingApprovalRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        if proposal.pricing_status != PricingApprovalStatus.PENDING_APPROVAL:
            raise InvalidProposalStateError(
                "Pricing is not pending approval."
            )
        approvals = self.repository.list_pricing_approvals(proposal_id)
        pending = next(
            (approval for approval in reversed(approvals)
             if approval.status == PricingApprovalStatus.PENDING_APPROVAL),
            None,
        )
        if pending is None:
            raise InvalidProposalStateError("No pending pricing approval was found.")
        if actor_user_id and pending.requested_by == actor_user_id:
            raise ProposalAuthorizationError(
                "Pricing cannot be approved by the employee who submitted it."
            )
        now = datetime.now(timezone.utc)
        approval = pending.model_copy(
            update={
                "status": PricingApprovalStatus.APPROVED,
                "approver_id": actor_user_id,
                "comments": payload.comments,
                "decided_at": now,
            }
        )
        approval = self.repository.add_pricing_approval(approval)
        proposal = proposal.model_copy(
            update={"pricing_status": PricingApprovalStatus.APPROVED, "updated_at": now}
        )
        self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal_id,
            entity_type="pricing",
            entity_id=approval.id,
            event_type="pricing_approved",
            actor_user_id=actor_user_id,
            description="Pricing approved internally.",
            metadata={"comments": payload.comments or ""},
        )
        return approval

    def reject_pricing(
        self,
        proposal_id: str,
        payload: PricingApprovalDecision,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> PricingApprovalRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        approvals = self.repository.list_pricing_approvals(proposal_id)
        pending = next(
            (approval for approval in reversed(approvals)
             if approval.status == PricingApprovalStatus.PENDING_APPROVAL),
            None,
        )
        if pending is None:
            raise InvalidProposalStateError("No pending pricing approval was found.")
        now = datetime.now(timezone.utc)
        approval = pending.model_copy(
            update={
                "status": PricingApprovalStatus.REJECTED,
                "approver_id": actor_user_id,
                "comments": payload.comments,
                "decided_at": now,
            }
        )
        approval = self.repository.add_pricing_approval(approval)
        proposal = proposal.model_copy(
            update={"pricing_status": PricingApprovalStatus.REJECTED, "updated_at": now}
        )
        self.repository.update_proposal(proposal)
        self._audit(
            proposal_id=proposal_id,
            entity_type="pricing",
            entity_id=approval.id,
            event_type="pricing_rejected",
            actor_user_id=actor_user_id,
            description="Pricing rejected.",
            metadata={"comments": payload.comments or ""},
        )
        return approval

    def create_negotiation(
        self,
        proposal_id: str,
        payload: NegotiationCreate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> NegotiationRecord:
        self._authorize(actor_role)
        proposal = self._proposal(proposal_id)
        now = datetime.now(timezone.utc)
        existing = self.repository.list_negotiations(proposal_id)
        negotiation = NegotiationRecord(
            id=str(uuid.uuid4()),
            proposal_id=proposal_id,
            proposal_version=payload.proposal_version or proposal.current_version,
            round_number=len(existing) + 1,
            feedback=payload.feedback,
            requested_scope_changes=payload.requested_scope_changes,
            requested_price_change=payload.requested_price_change,
            requested_timeline_change=payload.requested_timeline_change,
            payment_term_requests=payload.payment_term_requests,
            internal_notes=payload.internal_notes,
            counteroffer_details=payload.counteroffer_details,
            status=payload.status,
            created_by=actor_user_id,
            idempotency_key=payload.idempotency_key,
            created_at=now,
            updated_at=now,
        )
        if payload.idempotency_key:
            replay = next(
                (row for row in existing if row.idempotency_key == payload.idempotency_key),
                None,
            )
            if replay is not None:
                return replay
        negotiation = self.repository.create_negotiation(negotiation)
        self._audit(
            proposal_id=proposal_id,
            entity_type="negotiation",
            entity_id=negotiation.id,
            event_type="negotiation_round_created",
            actor_user_id=actor_user_id,
            description="Negotiation round created.",
            metadata={"round": str(negotiation.round_number), "status": negotiation.status.value},
        )
        return negotiation

    def list_negotiations(
        self,
        proposal_id: str,
        *,
        actor_role: Optional[str] = None,
    ) -> NegotiationListResponse:
        if actor_role is not None:
            self._authorize(actor_role)
        self._proposal(proposal_id)
        rows = self.repository.list_negotiations(proposal_id)
        return NegotiationListResponse(negotiations=rows, total=len(rows))

    def get_negotiation(
        self,
        negotiation_id: str,
        *,
        actor_role: Optional[str] = None,
    ) -> NegotiationRecord:
        if actor_role is not None:
            self._authorize(actor_role)
        negotiation = self.repository.get_negotiation(negotiation_id)
        if negotiation is None:
            raise NegotiationNotFoundError(
                f"Negotiation '{negotiation_id}' was not found."
            )
        return negotiation

    def update_negotiation(
        self,
        negotiation_id: str,
        payload: NegotiationUpdate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> NegotiationRecord:
        self._authorize(actor_role)
        negotiation = self.get_negotiation(negotiation_id)
        updates = payload.model_dump(exclude_unset=True)
        updates["updated_at"] = datetime.now(timezone.utc)
        negotiation = negotiation.model_copy(update=updates)
        negotiation = self.repository.update_negotiation(negotiation)
        self._audit(
            proposal_id=negotiation.proposal_id,
            entity_type="negotiation",
            entity_id=negotiation.id,
            event_type="negotiation_updated",
            actor_user_id=actor_user_id,
            description="Negotiation round updated.",
        )
        return negotiation

    def create_counteroffer(
        self,
        negotiation_id: str,
        payload: CounterofferCreate,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> CounterofferRecord:
        self._authorize(actor_role)
        negotiation = self.get_negotiation(negotiation_id)
        proposal = self._proposal(negotiation.proposal_id)
        if payload.original_amount < 0:
            raise ProposalValidationError("Original amount cannot be negative.")
        if payload.counteroffer_amount is not None and payload.counteroffer_amount < 0:
            raise ProposalValidationError("Counteroffer amount cannot be negative.")
        now = datetime.now(timezone.utc)
        counteroffer = CounterofferRecord(
            id=str(uuid.uuid4()),
            negotiation_id=negotiation_id,
            proposal_id=negotiation.proposal_id,
            proposal_version=negotiation.proposal_version,
            original_amount=self._money(payload.original_amount),
            counteroffer_amount=(
                self._money(payload.counteroffer_amount)
                if payload.counteroffer_amount is not None
                else None
            ),
            currency=self._currency(payload.currency or proposal.currency),
            requested_scope_changes=payload.requested_scope_changes,
            requested_timeline_changes=payload.requested_timeline_changes,
            payment_term_changes=payload.payment_term_changes,
            reason=payload.reason,
            submitted_by_party=payload.submitted_by_party,
            status=CounterofferStatus.PENDING_REVIEW,
            idempotency_key=payload.idempotency_key,
            created_by=actor_user_id,
            created_at=now,
            updated_at=now,
        )
        if payload.idempotency_key:
            replay = next(
                (
                    row for row in self.repository.list_counteroffers(negotiation_id)
                    if row.idempotency_key == payload.idempotency_key
                ),
                None,
            )
            if replay is not None:
                return replay
        counteroffer = self.repository.create_counteroffer(counteroffer)
        if not getattr(self.repository, "counteroffer_creation_is_atomic", False):
            target_status = (NegotiationStatus.UNDER_INTERNAL_REVIEW
                             if payload.submitted_by_party.casefold() == "company"
                             else NegotiationStatus.COUNTEROFFER_SUBMITTED)
            negotiation = negotiation.model_copy(update={
                "status": target_status,
                "counteroffer_details": payload.reason or negotiation.counteroffer_details,
                "updated_at": now,
            })
            self.repository.update_negotiation(negotiation)
            self._audit(
                proposal_id=negotiation.proposal_id, entity_type="counteroffer",
                entity_id=counteroffer.id, event_type="counteroffer_created",
                actor_user_id=actor_user_id,
                description=("Internal counteroffer draft created." if payload.submitted_by_party.casefold() == "company"
                             else "Counteroffer submitted."),
                metadata={"negotiation_id": negotiation_id},
            )
        return counteroffer

    def list_counteroffers(self, negotiation_id: str) -> List[CounterofferRecord]:
        self.get_negotiation(negotiation_id)
        return self.repository.list_counteroffers(negotiation_id)

    def get_counteroffer(self, counteroffer_id: str) -> CounterofferRecord:
        counteroffer = self.repository.get_counteroffer(counteroffer_id)
        if counteroffer is None:
            raise CounterofferNotFoundError(
                f"Counteroffer '{counteroffer_id}' was not found."
            )
        return counteroffer

    def accept_counteroffer(
        self,
        counteroffer_id: str,
        payload: CounterofferActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> CounterofferRecord:
        self._authorize(actor_role)
        # The trusted context boundary has already verified the explicit
        # independent pricing-review capability for this mutation. Read the
        # counteroffer through the shared tenant-bound repository here;
        # calling the public read method would apply the narrower owner/admin
        # visibility rule and incorrectly block a delegated reviewer.
        counteroffer = self.repository.get_counteroffer(counteroffer_id)
        if counteroffer is None:
            raise CounterofferNotFoundError(
                f"Counteroffer '{counteroffer_id}' was not found."
            )
        if counteroffer.status == CounterofferStatus.ACCEPTED:
            return counteroffer
        if counteroffer.status != CounterofferStatus.PENDING_REVIEW:
            raise InvalidProposalStateError(
                "Only a pending counteroffer can be accepted."
            )
        now = datetime.now(timezone.utc)
        counteroffer = counteroffer.model_copy(
            update={
                "status": CounterofferStatus.ACCEPTED,
                "review_comments": payload.comments,
                "idempotency_key": payload.idempotency_key,
                "decision_maker": actor_user_id,
                "decision_at": now,
                "updated_at": now,
            }
        )
        counteroffer = self.repository.update_counteroffer(counteroffer)
        if not getattr(self.repository, "counteroffer_decisions_are_atomic", False):
            negotiation = self.repository.get_negotiation(counteroffer.negotiation_id)
            if negotiation is not None:
                negotiation = negotiation.model_copy(
                    update={"status": NegotiationStatus.AGREED, "updated_at": now}
                )
                self.repository.update_negotiation(negotiation)
            self._audit(
                proposal_id=counteroffer.proposal_id,
                entity_type="counteroffer",
                entity_id=counteroffer.id,
                event_type="counteroffer_accepted",
                actor_user_id=actor_user_id,
                description="Counteroffer explicitly accepted.",
                metadata={"comments": payload.comments or ""},
            )
        return counteroffer

    def reject_counteroffer(
        self,
        counteroffer_id: str,
        payload: CounterofferActionRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> CounterofferRecord:
        self._authorize(actor_role)
        # See accept_counteroffer: explicit reviewer capability is checked by
        # the bound operation guard before this tenant-scoped read.
        counteroffer = self.repository.get_counteroffer(counteroffer_id)
        if counteroffer is None:
            raise CounterofferNotFoundError(
                f"Counteroffer '{counteroffer_id}' was not found."
            )
        if counteroffer.status == CounterofferStatus.REJECTED:
            return counteroffer
        if counteroffer.status not in {
            CounterofferStatus.PENDING_REVIEW,
            CounterofferStatus.REVISED,
        }:
            raise InvalidProposalStateError(
                "Only a pending or revised counteroffer can be rejected."
            )
        now = datetime.now(timezone.utc)
        counteroffer = counteroffer.model_copy(
            update={
                "status": CounterofferStatus.REJECTED,
                "review_comments": payload.comments,
                "idempotency_key": payload.idempotency_key,
                "decision_maker": actor_user_id,
                "decision_at": now,
                "updated_at": now,
            }
        )
        counteroffer = self.repository.update_counteroffer(counteroffer)
        if not getattr(self.repository, "counteroffer_decisions_are_atomic", False):
            negotiation = self.repository.get_negotiation(counteroffer.negotiation_id)
            if negotiation is not None:
                negotiation = negotiation.model_copy(
                    update={"status": NegotiationStatus.REJECTED, "updated_at": now}
                )
                self.repository.update_negotiation(negotiation)
            self._audit(
                proposal_id=counteroffer.proposal_id,
                entity_type="counteroffer",
                entity_id=counteroffer.id,
                event_type="counteroffer_rejected",
                actor_user_id=actor_user_id,
                description="Counteroffer rejected.",
                metadata={"comments": payload.comments or ""},
            )
        return counteroffer

    def revise_counteroffer(
        self,
        counteroffer_id: str,
        payload: CounterofferReviseRequest,
        *,
        actor_user_id: Optional[str] = None,
        actor_role: Optional[str] = None,
    ) -> CounterofferRecord:
        self._authorize(actor_role)
        predecessor = self.get_counteroffer(counteroffer_id)
        if predecessor.status in {CounterofferStatus.ACCEPTED, CounterofferStatus.WITHDRAWN}:
            raise InvalidProposalStateError(
                "An accepted or withdrawn counteroffer cannot be revised."
            )
        now = datetime.now(timezone.utc)
        predecessor = predecessor.model_copy(
            update={"status": CounterofferStatus.REVISED, "updated_at": now}
        )
        predecessor = self.repository.update_counteroffer(predecessor)
        revised = predecessor.model_copy(
            update={
                "id": str(uuid.uuid4()),
                "counteroffer_amount": (
                    self._money(payload.counteroffer_amount)
                    if payload.counteroffer_amount is not None
                    else predecessor.counteroffer_amount
                ),
                "requested_scope_changes": (
                    payload.requested_scope_changes
                    if payload.requested_scope_changes is not None
                    else predecessor.requested_scope_changes
                ),
                "requested_timeline_changes": (
                    payload.requested_timeline_changes
                    if payload.requested_timeline_changes is not None
                    else predecessor.requested_timeline_changes
                ),
                "payment_term_changes": (
                    payload.payment_term_changes
                    if payload.payment_term_changes is not None
                    else predecessor.payment_term_changes
                ),
                "reason": payload.reason or predecessor.reason,
                "status": CounterofferStatus.PENDING_REVIEW,
                "review_comments": None,
                "decision_maker": None,
                "decision_at": None,
                "predecessor_id": predecessor.id,
                "idempotency_key": None,
                "created_at": now,
                "updated_at": now,
            }
        )
        revised = self.repository.create_counteroffer(revised)
        self._audit(
            proposal_id=revised.proposal_id,
            entity_type="counteroffer",
            entity_id=revised.id,
            event_type="counteroffer_revised",
            actor_user_id=actor_user_id,
            description="A revised counteroffer was preserved with predecessor history.",
            metadata={"predecessor_id": predecessor.id},
        )
        return revised

    def list_audit(
        self,
        proposal_id: str,
        *,
        actor_role: Optional[str] = None,
    ) -> List[ProposalAuditRecord]:
        if actor_role is not None:
            self._authorize(actor_role)
        return self.repository.list_proposal_audit(proposal_id)
