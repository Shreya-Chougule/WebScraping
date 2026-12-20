import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.contracts import (
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.models import (
    ContactRecord,
    DealRecord,
    DealCloseRequest,
    DealStatus,
    DealStage,
    ProposalCreate,
    ProposalUpdate,
    ProposalStatus,
    ProposalVersionCreate,
    ProposalActionRequest,
    ProposalRejectRequest,
    PricingRequest,
    PricingLineItemCreate,
    PricingApprovalRequest,
    PricingApprovalDecision,
    NegotiationCreate,
    NegotiationStatus,
    NegotiationUpdate,
    CounterofferCreate,
    CounterofferActionRequest,
    CounterofferReviseRequest,
    CounterofferStatus,
)
from src.business_ops.repository import InMemoryCommunicationRepository
from src.business_ops.deal_service import DealService
from src.business_ops.deal_service import UnauthorizedDealActionError
from src.business_ops.proposal_service import (
    ProposalService,
    ProposalValidationError,
    DuplicateProposalError,
    InvalidProposalStateError,
    ProposalAuthorizationError,
)


def build_harness():
    repo = InMemoryCommunicationRepository()
    opps = MockQualifiedOpportunityProvider()
    team = MockTeamProvider()
    deal_service = DealService(repo, opps, team)
    now = datetime.now(timezone.utc)
    contact = repo.create_contact(
        ContactRecord(
            id="contact-1",
            project_id="proj-001",
            name="Acme Client",
            email="acme@example.com",
            is_verified=True,
            created_at=now,
            updated_at=now,
        )
    )
    deal = repo.create_deal(
        DealRecord(
            id="deal-1",
            project_id="proj-001",
            contact_id=contact.id,
            title="Acme Deal",
            owner_user_id="emp-001",
            status=DealStatus.OPEN,
            stage=DealStage.PROPOSAL_IN_PROGRESS,
            created_at=now,
            updated_at=now,
        )
    )
    proposal_service = ProposalService(
        repo,
        deal_service=deal_service,
        deal_repository=repo,
    )
    return repo, deal_service, proposal_service, deal


def business_context(user_id="emp-002", role="employee"):
    return TrustedBusinessContext(
        user_id=user_id,
        organization_id="org-1",
        membership_id="membership-1",
        role=role,
        team_ids=frozenset(),
    )


def create_proposal(proposal_service, deal, **overrides):
    payload = ProposalCreate(
        deal_id=deal.id,
        title="Acme Proposal",
        scope_of_work="Custom software delivery",
        valid_until=datetime.now(timezone.utc) + timedelta(days=30),
    )
    payload = payload.model_copy(update=overrides)
    return proposal_service.create_proposal(
        payload,
        actor_user_id="emp-001",
        actor_role="employee",
    )


def test_successful_proposal_creation():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    assert proposal.status == ProposalStatus.DRAFT
    assert proposal.current_version == 1
    assert proposal.deal_id == deal.id


def test_invalid_deal_rejected():
    _, _, service, _ = build_harness()
    with pytest.raises(ProposalValidationError):
        service.create_proposal(
            ProposalCreate(deal_id="missing", title="Invalid"),
            actor_user_id="emp-001",
            actor_role="employee",
        )


def test_duplicate_active_proposal_prevented():
    _, _, service, deal = build_harness()
    create_proposal(service, deal)
    with pytest.raises(DuplicateProposalError):
        create_proposal(service, deal)


def test_proposal_update():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    updated = service.update_proposal(
        proposal.id,
        ProposalUpdate(title="Updated Proposal"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert updated.title == "Updated Proposal"
    assert updated.current_version == 2
    versions = service.list_versions(proposal.id)
    assert versions.total == 2
    assert versions.versions[-1].snapshot["title"] == "Updated Proposal"


def test_proposal_version_creation_and_preservation():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    version = service.create_version(
        proposal.id,
        ProposalVersionCreate(revision_reason="Scope revised"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert version.version == 2
    versions = service.list_versions(proposal.id)
    assert versions.total == 2
    assert versions.versions[0].version == 1


def test_shared_or_approved_version_cannot_be_edited_directly():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    proposal = service.submit_approval(
        proposal.id,
        ProposalActionRequest(),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    proposal = service.approve_proposal(
        proposal.id,
        ProposalActionRequest(),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    updated = service.update_proposal(
        proposal.id,
        ProposalUpdate(title="Revised After Approval", revision_reason="Client requested scope revision"),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert updated.current_version == 2
    assert updated.status == ProposalStatus.DRAFT


def test_pricing_line_items_and_decimal_calculation():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    summary = service.put_pricing(
        proposal.id,
        PricingRequest(
            line_items=[
                PricingLineItemCreate(
                    item_name="Development",
                    quantity=Decimal("2"),
                    unit="week",
                    unit_price=Decimal("100.00"),
                    discount_percent=Decimal("10"),
                    tax_rate=Decimal("10"),
                )
            ]
        ),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert summary.subtotal == Decimal("200.00")
    assert summary.total_discounts == Decimal("20.00")
    assert summary.taxable_amount == Decimal("180.00")
    assert summary.tax_amount == Decimal("18.00")
    assert summary.final_total == Decimal("198.00")


def test_pricing_draft_write_keeps_metadata_and_lines_atomic_on_version_conflict():
    repo, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.put_pricing(
        proposal.id,
        PricingRequest(line_items=[PricingLineItemCreate(item_name="Design", unit_price=Decimal("250"))]),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    prior_proposal = repo.get_proposal(proposal.id)
    prior_lines = repo.list_pricing_lines(proposal.id, version=proposal.current_version)

    with pytest.raises(Exception):
        repo.save_pricing_draft_atomic(
            proposal.id, proposal.current_version + 1, "EUR", "hourly", []
        )

    assert repo.get_proposal(proposal.id).currency == prior_proposal.currency
    assert repo.get_proposal(proposal.id).pricing_type == prior_proposal.pricing_type
    assert repo.list_pricing_lines(proposal.id, version=proposal.current_version) == prior_lines


def test_discount_validation():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    with pytest.raises(Exception):
        service.put_pricing(
            proposal.id,
            PricingRequest(
                line_items=[
                    PricingLineItemCreate(
                        item_name="Bad Discount",
                        unit_price=Decimal("10"),
                        discount_percent=Decimal("101"),
                    )
                ]
            ),
            actor_user_id="emp-001",
            actor_role="employee",
        )


def test_tax_validation():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    with pytest.raises(Exception):
        service.put_pricing(
            proposal.id,
            PricingRequest(
                line_items=[
                    PricingLineItemCreate(
                        item_name="Bad Tax",
                        unit_price=Decimal("10"),
                        tax_rate=Decimal("101"),
                    )
                ]
            ),
            actor_user_id="emp-001",
            actor_role="employee",
        )


def test_invalid_quantity_prevented():
    with pytest.raises(Exception):
        PricingLineItemCreate(item_name="Bad", quantity=Decimal("0"), unit_price=Decimal("10"))


def test_pricing_approval_request_and_approval():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.put_pricing(
        proposal.id,
        PricingRequest(line_items=[
            PricingLineItemCreate(item_name="Design", unit_price=Decimal("500"))
        ]),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    approval = service.submit_pricing_approval(
        proposal.id,
        PricingApprovalRequest(comments="Please review"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    approved = service.approve_pricing(
        proposal.id,
        PricingApprovalDecision(comments="Approved"),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert approval.status.value == "PENDING_APPROVAL"
    assert approved.status.value == "APPROVED"


def test_pricing_rejection():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.put_pricing(
        proposal.id,
        PricingRequest(line_items=[
            PricingLineItemCreate(item_name="Design", unit_price=Decimal("500"))
        ]),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    service.submit_pricing_approval(
        proposal.id,
        PricingApprovalRequest(),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    rejected = service.reject_pricing(
        proposal.id,
        PricingApprovalDecision(comments="Too high"),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert rejected.status.value == "REJECTED"


def test_unapproved_pricing_cannot_be_shared():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.put_pricing(
        proposal.id,
        PricingRequest(line_items=[
            PricingLineItemCreate(item_name="Build", unit_price=Decimal("100"))
        ]),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    proposal = service.submit_approval(
        proposal.id,
        ProposalActionRequest(),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    proposal = service.approve_proposal(
        proposal.id,
        ProposalActionRequest(),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    with pytest.raises(ProposalAuthorizationError):
        service.record_sharing(
            proposal.id,
            ProposalActionRequest(),
            actor_user_id="emp-002",
            actor_role="employee",
        )


def test_negotiation_and_feedback():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    negotiation = service.create_negotiation(
        proposal.id,
        NegotiationCreate(
            feedback="Please revise scope",
            requested_scope_changes="Add reporting",
        ),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert negotiation.round_number == 1
    assert negotiation.feedback == "Please revise scope"


def test_negotiation_update():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    negotiation = service.create_negotiation(
        proposal.id,
        NegotiationCreate(feedback="Initial"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    updated = service.update_negotiation(
        negotiation.id,
        NegotiationUpdate(status=NegotiationStatus.CLIENT_FEEDBACK_RECEIVED),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert updated.status == NegotiationStatus.CLIENT_FEEDBACK_RECEIVED


def test_counteroffer_creation_acceptance_rejection_and_revision():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    negotiation = service.create_negotiation(
        proposal.id,
        NegotiationCreate(feedback="Counter terms"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    counter = service.create_counteroffer(
        negotiation.id,
        CounterofferCreate(
            original_amount=Decimal("1000"),
            counteroffer_amount=Decimal("900"),
            reason="Budget constraint",
        ),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert service.get_negotiation(negotiation.id).status == NegotiationStatus.COUNTEROFFER_SUBMITTED
    internal_draft = service.create_counteroffer(
        negotiation.id,
        CounterofferCreate(
            original_amount=Decimal("1000"), counteroffer_amount=Decimal("950"),
            reason="Internal draft for independent review", submitted_by_party="company",
            idempotency_key="company-counteroffer-draft",
        ),
        actor_user_id="emp-001", actor_role="employee",
    )
    assert internal_draft.status == CounterofferStatus.PENDING_REVIEW
    assert service.get_negotiation(negotiation.id).status == NegotiationStatus.UNDER_INTERNAL_REVIEW
    accepted = service.accept_counteroffer(
        counter.id,
        CounterofferActionRequest(comments="Accepted"),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert accepted.status == CounterofferStatus.ACCEPTED
    deal_after_counteroffer = service.deal_service.get_deal(deal.id)
    assert deal_after_counteroffer.status == DealStatus.OPEN
    assert deal_after_counteroffer.stage == DealStage.PROPOSAL_IN_PROGRESS

    counter2 = service.create_counteroffer(
        negotiation.id,
        CounterofferCreate(original_amount=Decimal("500"), counteroffer_amount=Decimal("450")),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    rejected = service.reject_counteroffer(
        counter2.id,
        CounterofferActionRequest(comments="Rejected"),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert rejected.status == CounterofferStatus.REJECTED

    counter3 = service.create_counteroffer(
        negotiation.id,
        CounterofferCreate(original_amount=Decimal("700"), counteroffer_amount=Decimal("650")),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    revised = service.revise_counteroffer(
        counter3.id,
        CounterofferReviseRequest(counteroffer_amount=Decimal("675")),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert revised.predecessor_id == counter3.id


def test_proposal_acceptance_does_not_close_deal_and_explicit_close_is_authorized():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.submit_approval(proposal.id, ProposalActionRequest(), actor_user_id="emp-001", actor_role="employee")
    service.approve_proposal(proposal.id, ProposalActionRequest(), actor_user_id="emp-002", actor_role="employee")
    proposal = service.record_sharing(
        proposal.id,
        ProposalActionRequest(),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    accepted = service.accept_proposal(
        proposal.id,
        ProposalActionRequest(reason="Client accepted"),
        context=business_context(),
    )
    assert accepted.status == ProposalStatus.ACCEPTED
    updated_deal = service.deal_service.get_deal(deal.id)
    assert updated_deal.status == DealStatus.OPEN
    assert updated_deal.stage == DealStage.PROPOSAL_IN_PROGRESS
    assert any(
        event.event_type == "proposal_accepted"
        and event.actor_user_id == "emp-002"
        for event in service.list_audit(proposal.id, actor_role="employee")
    )

    closed = service.deal_service.close_deal(
        deal.id,
        DealCloseRequest(stage="WON", reason="Commercial conditions verified"),
        context=business_context(),
    )
    assert closed.status == DealStatus.WON
    assert closed.stage == DealStage.WON


def test_proposal_action_rejects_caller_supplied_identity_and_tenant():
    with pytest.raises(ValidationError):
        ProposalActionRequest.model_validate(
            {
                "reason": "accepted",
                "actor_user_id": "attacker",
                "actor_role": "admin",
                "organization_id": "other-org",
            }
        )


def test_viewer_cannot_close_a_deal_as_won():
    _, deal_service, _, deal = build_harness()
    with pytest.raises(UnauthorizedDealActionError):
        deal_service.close_deal(
            deal.id,
            DealCloseRequest(stage="WON", reason="Not authorized"),
            context=business_context(user_id="viewer-1", role="viewer"),
        )


def test_duplicate_acceptance_prevented_as_idempotent_replay():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.submit_approval(proposal.id, ProposalActionRequest(), actor_user_id="emp-001", actor_role="employee")
    proposal = service.approve_proposal(proposal.id, ProposalActionRequest(), actor_user_id="emp-002", actor_role="employee")
    proposal = service.record_sharing(proposal.id, ProposalActionRequest(), actor_user_id="emp-001", actor_role="employee")
    first = service.accept_proposal(
        proposal.id,
        ProposalActionRequest(reason="Accepted"),
        context=business_context(),
    )
    replay = service.accept_proposal(
        proposal.id,
        ProposalActionRequest(reason="Accepted"),
        context=business_context(),
    )
    assert replay.id == first.id


def test_proposal_rejection_withdrawal_and_expiry():
    repo, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    rejected = service.reject_proposal(
        proposal.id,
        ProposalRejectRequest(reason="Budget mismatch"),
        actor_user_id="emp-002",
        actor_role="employee",
    )
    assert rejected.status == ProposalStatus.REJECTED

    now = datetime.now(timezone.utc)
    deal2 = repo.create_deal(
        DealRecord(
            id="deal-2",
            project_id="proj-002",
            contact_id="contact-2",
            title="Second",
            status=DealStatus.OPEN,
            stage=DealStage.NEW,
            created_at=now,
            updated_at=now,
        )
    )
    proposal2 = create_proposal(
        service,
        deal2,
    )
    withdrawn = service.withdraw_proposal(
        proposal2.id,
        ProposalActionRequest(reason="No longer pursuing"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert withdrawn.status == ProposalStatus.WITHDRAWN

    deal3 = repo.create_deal(
        DealRecord(
            id="deal-3",
            project_id="proj-003",
            contact_id="contact-3",
            title="Third",
            status=DealStatus.OPEN,
            stage=DealStage.NEW,
            created_at=now,
            updated_at=now,
        )
    )
    proposal3 = service.create_proposal(
        ProposalCreate(
            deal_id=deal3.id,
            title="Expired Proposal",
            valid_until=now - timedelta(minutes=1),
        ),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    expired = service.expire_proposal(
        proposal3.id,
        actor_user_id="emp-001",
        actor_role="employee",
    )
    assert expired.status == ProposalStatus.EXPIRED


def test_unauthorized_proposal_and_pricing_approval():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    with pytest.raises(ProposalAuthorizationError):
        service.submit_approval(
            proposal.id,
            ProposalActionRequest(),
            actor_user_id="viewer-1",
            actor_role="viewer",
        )

    proposal = service.submit_approval(
        proposal.id,
        ProposalActionRequest(),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    with pytest.raises(ProposalAuthorizationError):
        service.approve_proposal(
            proposal.id,
            ProposalActionRequest(),
            actor_user_id="emp-001",
            actor_role="employee",
        )


def test_private_negotiation_notes_require_authorized_role():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    negotiation = service.create_negotiation(
        proposal.id,
        NegotiationCreate(internal_notes="Private margin discussion"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    with pytest.raises(ProposalAuthorizationError):
        service.get_negotiation(negotiation.id, actor_role="viewer")
    with pytest.raises(ProposalAuthorizationError):
        service.list_negotiations(proposal.id, actor_role="viewer")


def test_audit_history_verification():
    _, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.submit_approval(
        proposal.id,
        ProposalActionRequest(comments="Review"),
        actor_user_id="emp-001",
        actor_role="employee",
    )
    audit = service.list_audit(proposal.id, actor_role="employee")
    event_types = {entry.event_type for entry in audit}
    assert "proposal_created" in event_types
    assert "proposal_submitted_for_approval" in event_types


def test_no_external_message_is_sent_when_accepting():
    repo, _, service, deal = build_harness()
    proposal = create_proposal(service, deal)
    service.submit_approval(proposal.id, ProposalActionRequest(), actor_user_id="emp-001", actor_role="employee")
    proposal = service.approve_proposal(proposal.id, ProposalActionRequest(), actor_user_id="emp-002", actor_role="employee")
    proposal = service.record_sharing(proposal.id, ProposalActionRequest(), actor_user_id="emp-001", actor_role="employee")
    service.accept_proposal(
        proposal.id,
        ProposalActionRequest(),
        context=business_context(),
    )
    assert repo.list_messages("no-conversation") == []
