"""Focused Batch E agent actions and commercial workflow tests."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.agent.domain_actions import AgentDomainActions
from src.agent.models import PlanStatus
from src.agent.persistence import AgentExecutionCoordinator
from src.agent.planning import LocalIntentRouter
from src.agent.policy import AgentActionPolicy
from src.agent.runtime import AgentActionExecutor
from src.agent.registry import (
    BusinessAnalyticsInput,
    CounterofferDecisionInput,
    DealClosureInput,
    DealReopenInput,
    ProposalMilestoneInput,
    ProposalRejectionInput,
    ProposalDraftInput,
    ProposalReviewInput,
    RecordSearchInput,
    build_agent_action_registry,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.models import DealStage, DealStatus, PricingApprovalStatus, ProposalStatus


ORG = "10000000-0000-0000-0000-000000000021"
USER = "20000000-0000-0000-0000-000000000021"
DEAL = "60000000-0000-0000-0000-000000000021"
PROPOSAL = "70000000-0000-0000-0000-000000000021"


def context(role="admin", user=USER):
    return TrustedBusinessContext(user_id=user, organization_id=ORG,
        membership_id=f"membership-{user}", role=role,
        team_ids=frozenset({"team-a"}) if role == "team_manager" else frozenset(),
        organization_team_ids=frozenset({"team-a"}))


class ScopedDeals:
    def __init__(self, ctx):
        self.context = ctx
        self.bound_organization_id = ctx.organization_id
        self.queries = []
        self.deal = SimpleNamespace(
            id=DEAL, project_id="assoc-a", contact_id="contact-a", title="Synthetic proposal deal",
            description="Synthetic scope", status=DealStatus.OPEN, stage=DealStage.NEGOTIATION,
            owner_user_id=ctx.user_id, next_action="Review draft", next_action_due_at=None,
            expected_close_at=None, created_at=datetime.now(timezone.utc),
        )

    def list_deals(self, **kwargs):
        self.queries.append(kwargs)
        return SimpleNamespace(total=1, deals=[self.deal])

    def get_deal(self, deal_id):
        assert deal_id == DEAL
        return self.deal


class ScopedProposals:
    def __init__(self, ctx):
        self.context = ctx
        self.bound_organization_id = ctx.organization_id
        self.created = []
        self.decisions = []

    def create_proposal(self, payload, **kwargs):
        self.created.append((payload, kwargs))
        return SimpleNamespace(id=PROPOSAL, deal_id=DEAL, title=payload.title,
            status=ProposalStatus.DRAFT, pricing_status=PricingApprovalStatus.NOT_SUBMITTED,
            current_version=1, scope_of_work=payload.scope_of_work,
            objectives=payload.objectives, deliverables=payload.deliverables,
            milestones=payload.milestones, estimated_timeline=payload.estimated_timeline)

    def approve_proposal(self, proposal_id, payload, **kwargs):
        self.decisions.append(("approve", proposal_id, payload, kwargs))
        return SimpleNamespace(id=PROPOSAL, title="Synthetic proposal", status=ProposalStatus.APPROVED,
            current_version=2)

    def reject_proposal(self, proposal_id, payload, **kwargs):
        self.decisions.append(("reject", proposal_id, payload, kwargs))
        return SimpleNamespace(id=PROPOSAL, title="Synthetic proposal", status=ProposalStatus.REJECTED,
            current_version=2)

    def mark_ready(self, proposal_id, payload, **kwargs):
        self.decisions.append(("ready", proposal_id, payload, kwargs))
        return SimpleNamespace(id=PROPOSAL, title="Synthetic proposal", status=ProposalStatus.READY_FOR_CLIENT,
            pricing_status=PricingApprovalStatus.APPROVED, current_version=2)

    def accept_counteroffer(self, counteroffer_id, payload, **kwargs):
        self.decisions.append(("counteroffer_accepted", counteroffer_id, payload, kwargs))
        return SimpleNamespace(id=counteroffer_id, status=SimpleNamespace(value="ACCEPTED"))

    def reject_counteroffer(self, counteroffer_id, payload, **kwargs):
        self.decisions.append(("counteroffer_rejected", counteroffer_id, payload, kwargs))
        return SimpleNamespace(id=counteroffer_id, status=SimpleNamespace(value="REJECTED"))


class ScopedKnowledge:
    def retrieve_relevant(self, organization_id, query, *, limit):
        assert organization_id == ORG and limit == 3
        return [
            {"title": "Approved capability note", "version_number": 2, "href": "/knowledge/docs/a", "is_approved": True, "is_active": True},
            {"title": "Unapproved draft", "version_number": 3, "href": "/knowledge/docs/b", "is_approved": False, "is_active": True},
        ]


@pytest.mark.parametrize(("instruction", "action_id", "expected_arg"), [
    ("Show deals currently under negotiation", "deals.read", "query"),
    ("Review deal history for deal ID 60000000-0000-0000-0000-000000000021", "deals.history", "deal_reference"),
    ("Show proposals awaiting approval", "proposals.history", "status"),
    ("Show pricing breakdown for proposal ID 70000000-0000-0000-0000-000000000021", "pricing.read", "proposal_reference"),
    ("Request pricing approval for proposal ID 70000000-0000-0000-0000-000000000021", "pricing.request_approval", "proposal_reference"),
    ("Prepare a proposal for deal ID 60000000-0000-0000-0000-000000000021", "proposals.create_draft", "deal_reference"),
    ("Approve proposal ID 70000000-0000-0000-0000-000000000021", "proposals.approve", "proposal_reference"),
    ("Prepare approved proposal ID 70000000-0000-0000-0000-000000000021 for sharing", "proposals.mark_ready", "proposal_reference"),
    ('Reject proposal ID 70000000-0000-0000-0000-000000000021 for "scope mismatch"', "proposals.reject", "reason"),
    ("Draft a counteroffer for negotiation ID 80000000-0000-0000-0000-000000000021", "negotiations.counteroffer_draft", "negotiation_reference"),
    ('Accept counteroffer ID 80000000-0000-0000-0000-000000000021 because "approved by pricing reviewer"', "negotiations.accept_counteroffer", "reason"),
    ("Summarize the business pipeline this month", "analytics.business_summary", "period"),
])
def test_local_router_creates_typed_batch_e_plans(instruction, action_id, expected_arg):
    registry = build_agent_action_registry(None)
    plan = LocalIntentRouter(registry).plan(instruction)
    assert plan is not None
    assert plan.steps[0].action_id == action_id
    assert expected_arg in plan.steps[0].arguments


@pytest.mark.parametrize(("instruction", "action_id", "expected"), [
    ('Close deal ID 60000000-0000-0000-0000-000000000021 as Won because "Customer signed"',
     "deals.close", {"outcome": "WON", "reason": "Customer signed"}),
    ('Reopen deal ID 60000000-0000-0000-0000-000000000021 to proposal in progress because "New scope approved"',
     "deals.reopen", {"stage": "PROPOSAL_IN_PROGRESS", "reason": "New scope approved"}),
])
def test_deal_closure_and_reopening_plans_require_explicit_review_details(instruction, action_id, expected):
    plan = LocalIntentRouter(build_agent_action_registry(None)).plan(instruction)
    assert plan.steps[0].action_id == action_id
    assert {key: plan.steps[0].arguments[key] for key in expected} == expected
    assert plan.clarification_question is None


def test_deal_closure_and_reopening_use_scoped_service_and_durable_request_id():
    ctx = context()

    class LifecycleDeals(ScopedDeals):
        def __init__(self, context):
            super().__init__(context)
            self.lifecycle_calls = []

        def close_deal(self, deal_id, payload, *, context):
            self.lifecycle_calls.append(("close", deal_id, payload, context))
            return SimpleNamespace(id=DEAL, title="Synthetic proposal deal", status=DealStatus.WON,
                                   stage=DealStage.WON)

        def reopen_deal(self, deal_id, payload, *, actor_user_id, actor_role):
            self.lifecycle_calls.append(("reopen", deal_id, payload, actor_user_id, actor_role))
            return SimpleNamespace(id=DEAL, title="Synthetic proposal deal", status=DealStatus.OPEN,
                                   stage=payload.stage)

    deals = LifecycleDeals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), deal_service=deals)
    won = actions.close_deal(ctx, DealClosureInput(deal_reference=DEAL, outcome="WON",
        reason="Customer signed the agreement"), idempotency_key="close-deal-01")
    reopened = actions.reopen_deal(ctx, DealReopenInput(deal_reference=DEAL,
        stage=DealStage.PROPOSAL_IN_PROGRESS, reason="Approved scope revision"),
        idempotency_key="reopen-deal-01")
    assert won["items"][0]["status"] == "won"
    assert reopened["items"][0]["details"]["stage"] == DealStage.PROPOSAL_IN_PROGRESS.value
    assert deals.lifecycle_calls[0][1] == DEAL
    assert deals.lifecycle_calls[0][3] is ctx
    assert deals.lifecycle_calls[1][3:] == (USER, "admin")
    assert "no client message" in won["message"].lower()
    assert "no external action" in reopened["message"].lower()


def test_sensitive_approval_summary_names_real_record_and_consequence():
    args = {"deal_reference": DEAL, "outcome": "WON", "reason": "Customer signed"}
    consequence = AgentExecutionCoordinator._expected_consequence("deals.close", args)
    affected = AgentExecutionCoordinator._affected_records(args)
    assert affected == [{"type": "business_deal", "id": DEAL}]
    assert "close the authorized deal as WON" in consequence
    assert "Customer signed" in consequence
    assert "no client message" in consequence

    counteroffer = AgentExecutionCoordinator._affected_records({
        "proposal_reference": PROPOSAL, "counteroffer_reference": "counteroffer-synthetic"})
    assert counteroffer == [
        {"type": "business_proposal", "id": PROPOSAL},
        {"type": "business_counteroffer", "id": "counteroffer-synthetic"},
    ]


def test_local_analytics_router_preserves_date_team_employee_and_dimension_filters():
    registry = build_agent_action_registry(None)
    plan = LocalIntentRouter(registry).plan(
        "Give me a business summary from 2026-11-01 through 2026-11-30 for team ID 10000000-0000-0000-0000-000000000021 employee ID 20000000-0000-0000-0000-000000000021 platform: Truelancer technology: Python currency: USD"
    )
    assert plan.steps[0].action_id == "analytics.business_summary"
    args = plan.steps[0].arguments
    assert args == {
        "period": "custom", "start_date": "2026-11-01", "end_date": "2026-11-30",
        "team_reference": "10000000-0000-0000-0000-000000000021",
        "employee_reference": "20000000-0000-0000-0000-000000000021",
        "platform": "Truelancer", "technology": "Python", "currency": "USD",
    }


def test_deal_listing_uses_existing_scoped_search_contract():
    ctx = context()
    deals = ScopedDeals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), deal_service=deals)
    registry = build_agent_action_registry(None, domain_actions=actions)
    result = registry.resolve("deals.read").handler(ctx, RecordSearchInput(query="proposal", limit=5))
    assert result["items"][0]["id"] == DEAL
    assert deals.queries == [{"search": "proposal", "limit": 5}]


def test_proposal_draft_uses_scoped_deal_and_only_approved_local_sources():
    ctx = context()
    deals, proposals = ScopedDeals(ctx), ScopedProposals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), deal_service=deals,
        proposal_service=proposals, knowledge_retriever=ScopedKnowledge())
    result = actions.create_proposal_draft(ctx, ProposalDraftInput(
        deal_reference=DEAL, purpose="Prepare an internal proposal"),
        idempotency_key="batch-e-proposal-001")
    payload, call = proposals.created[0]
    assert payload.deal_id == DEAL and payload.scope_of_work is None
    assert result["items"][0]["details"]["sources"] == [{
        "title": "Approved capability note", "version": 2, "href": "/knowledge/docs/a"}]
    assert result["items"][0]["details"]["pricing_status"] == "NOT_SUBMITTED"
    assert result["items"][0]["details"]["external_submission"] == "not performed"
    assert "no pricing" in result["message"].lower()
    assert call["actor_user_id"] == USER


def test_proposal_draft_keeps_objectives_and_milestones_user_supplied():
    ctx = context()
    deals, proposals = ScopedDeals(ctx), ScopedProposals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), deal_service=deals,
        proposal_service=proposals)
    milestone = ProposalMilestoneInput(title="Catalog workflow", deliverable="Approved workflow design",
                                       target_date="2027-01-15")
    actions.create_proposal_draft(ctx, ProposalDraftInput(
        deal_reference=DEAL, purpose="Internal draft", objectives="Reduce manual catalogue work",
        milestones=(milestone,)), idempotency_key="proposal-milestone-01")
    payload = proposals.created[0][0]
    assert payload.objectives == "Reduce manual catalogue work"
    assert payload.milestones[0].title == "Catalog workflow"
    assert payload.milestones[0].target_date.isoformat() == "2027-01-15"


def test_proposal_review_actions_use_verified_actor_and_require_durable_execution_id():
    ctx = context()
    proposals = ScopedProposals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), proposal_service=proposals)
    approved = actions.approve_proposal(ctx, ProposalReviewInput(proposal_reference=PROPOSAL),
        idempotency_key="proposal-approve-request-1")
    rejected = actions.reject_proposal(ctx, ProposalRejectionInput(
        proposal_reference=PROPOSAL, reason="Missing verified scope"),
        idempotency_key="proposal-reject-request-1")
    assert approved["items"][0]["status"] == "APPROVED"
    assert rejected["items"][0]["status"] == "REJECTED"
    assert approved["items"][0]["details"]["external_submission"] == "not performed"
    assert proposals.decisions[0][3]["actor_user_id"] == USER
    assert proposals.decisions[0][2].idempotency_key == "proposal-approve-request-1"
    assert proposals.decisions[1][2].idempotency_key == "proposal-reject-request-1"


def test_proposal_review_actions_are_admin_only():
    registry = build_agent_action_registry(None)
    for action_id, model in (("proposals.approve", ProposalReviewInput),
                             ("proposals.reject", ProposalRejectionInput)):
        definition = registry.resolve(action_id)
        assert definition.allowed_roles == frozenset({"admin"})
        decision = AgentActionPolicy(registry).evaluate(action_id=action_id,
            context=context("employee", "employee-a"), arguments=model(
                proposal_reference=PROPOSAL, **({"reason": "Review reason"} if action_id.endswith("reject") else {})))
        assert not decision.allowed and decision.reason_code == "role_not_authorized"


def test_proposal_ready_and_counteroffer_decision_use_durable_id_and_trusted_actor():
    ctx = context()
    proposals = ScopedProposals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), proposal_service=proposals)
    ready = actions.mark_proposal_ready(ctx, ProposalReviewInput(proposal_reference=PROPOSAL),
        idempotency_key="proposal-ready-01")
    accepted = actions.accept_counteroffer(ctx, CounterofferDecisionInput(
        counteroffer_reference="counteroffer-a", reason="Independent pricing review approved"),
        idempotency_key="counteroffer-accept-01")
    assert ready["items"][0]["status"] == "READY_FOR_CLIENT"
    assert ready["items"][0]["details"]["external_submission"] == "not performed"
    assert accepted["items"][0]["status"] == "ACCEPTED"
    assert proposals.decisions[0][0] == "ready"
    assert proposals.decisions[0][3]["actor_user_id"] == USER
    assert proposals.decisions[0][2].idempotency_key == "proposal-ready-01"
    assert proposals.decisions[1][2].idempotency_key == "counteroffer-accept-01"


def test_sensitive_proposal_approval_executes_only_after_persisted_approval():
    class ApprovalLedger:
        def __init__(self): self.row = None
        def get_policy(self, organization_id, action_id):
            assert organization_id == ORG and action_id == "proposals.approve"
            return {"enabled": True, "execution_mode": "approval_required",
                    "allowed_roles": ["admin"], "approver_roles": ["admin"], "version": 1}
        def rpc(self, name, payload):
            if name == "create_agent_action_execution":
                self.row = {"id": "execution-proposal-approval", "organization_id": ORG,
                    "actor_user_id": USER, "action_id": "proposals.approve",
                    "action_category": "sensitive_commercial", "execution_mode": "approval_required",
                    "policy_version": 1, "idempotency_key": payload["p_idempotency_key"],
                    "arguments": payload["p_arguments"], "status": "awaiting_approval", "result": None}
            elif name == "claim_agent_action_execution":
                assert self.row["status"] == "queued"
                self.row.update(status="running", lease_token=payload["p_lease_token"], attempts=1)
            elif name == "finish_agent_action_execution":
                self.row.update(status=payload["p_status"], result=payload["p_result"])
            else:
                raise AssertionError(name)
            return dict(self.row)

    ctx = context()
    proposals = ScopedProposals(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=object(), proposal_service=proposals)
    registry = build_agent_action_registry(None, domain_actions=actions)
    policy = AgentActionPolicy(registry)
    ledger = ApprovalLedger()
    coordinator = AgentExecutionCoordinator(ledger, registry, policy, AgentActionExecutor(registry, policy))
    plan = LocalIntentRouter(registry).plan(f"Approve proposal ID {PROPOSAL}")
    request = coordinator.execute_step(plan=plan, step=plan.steps[0], context=ctx,
        idempotency_key="proposal-approval-execution-1")
    assert request.plan.status == PlanStatus.APPROVAL_REQUIRED
    assert proposals.decisions == []
    ledger.row["status"] = "queued"
    result = coordinator.run_queued(context=ctx, execution=dict(ledger.row), plan=plan, step=plan.steps[0])
    assert result.plan.status == PlanStatus.COMPLETED, result.message
    assert proposals.decisions[0][0] == "approve"
    assert proposals.decisions[0][2].idempotency_key == "proposal-approval-execution-1"


def test_business_summary_role_is_limited_and_does_not_treat_missing_rate_as_zero():
    registry = build_agent_action_registry(None)
    definition = registry.resolve("analytics.business_summary")
    assert definition.allowed_roles == frozenset({"admin", "team_manager"})
    decision = AgentActionPolicy(registry).evaluate(action_id="analytics.business_summary",
        context=context("employee", "employee-a"), arguments=BusinessAnalyticsInput())
    assert not decision.allowed and decision.reason_code == "role_not_authorized"


class EmptyScopedService:
    def __init__(self, ctx):
        self.context = ctx
        self.bound_organization_id = ctx.organization_id

    def list_assignments(self, **_kwargs):
        return SimpleNamespace(assignments=[], total=0)

    def list_conversations(self, **_kwargs):
        return SimpleNamespace(conversations=[], total=0)

    def list_follow_ups(self, **_kwargs):
        return SimpleNamespace(follow_ups=[], total=0)


class EmptyScopedOpportunities:
    def list_associations(self):
        return []

    def get_canonical_projects(self, _ids):
        return []


class EmptyScopedDeals(EmptyScopedService):
    def list_deals(self, **_kwargs):
        return SimpleNamespace(deals=[], total=0)


class EmptyScopedProposals(EmptyScopedService):
    def list_proposals(self, _deal_id):
        return SimpleNamespace(proposals=[], total=0)


def test_business_summary_explains_why_pending_counts_exceed_batch_evaluation_candidates():
    rows = [
        {"id": "pending-unevaluated", "organization_id": ORG, "qualifying_status": "pending",
         "qualification_config_version": None},
        {"id": "pending-saved-a", "organization_id": ORG, "qualifying_status": "pending_review",
         "qualification_config_version": 4},
        {"id": "pending-saved-b", "organization_id": ORG, "qualifying_status": "awaiting_review",
         "qualification_config_version": 3},
        {"id": "rejected-saved", "organization_id": ORG, "qualifying_status": "rejected",
         "qualification_config_version": 4},
    ]

    class ScopedRows(EmptyScopedOpportunities):
        def list_associations(self):
            return rows

    ctx = context()
    empty = EmptyScopedService(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=ScopedRows(),
        assignment_service=empty, communication_service=empty, follow_up_service=empty,
        deal_service=EmptyScopedDeals(ctx), proposal_service=EmptyScopedProposals(ctx))
    result = actions.business_summary(ctx, BusinessAnalyticsInput(period="all"))
    metrics = {row["title"]: row["details"].get("value") for row in result["items"]}
    assert metrics["Pending qualification"] == 3
    assert metrics["Pending qualification not yet evaluated"] == 1
    assert metrics["Pending qualification with saved evaluation"] == 2


def test_business_summary_distinguishes_empty_rate_from_zero_and_currency_totals():
    ctx = context()
    empty = EmptyScopedService(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=EmptyScopedOpportunities(),
        assignment_service=empty, communication_service=empty, follow_up_service=empty,
        deal_service=EmptyScopedDeals(ctx), proposal_service=EmptyScopedProposals(ctx))
    result = actions.business_summary(ctx, BusinessAnalyticsInput(period="all"))
    rate = next(row for row in result["items"] if row["title"] == "Opportunity qualification rate")
    assert rate["status"] == "unavailable" and rate["details"]["value"] is None
    assert "No evaluated" in rate["details"]["explanation"]

    now = datetime.now(timezone.utc)
    associations = [
        {"id": "association-usd", "organization_id": ORG, "canonical_project_id": "project-usd", "qualifying_status": "approved", "created_at": now},
        {"id": "association-eur", "organization_id": ORG, "canonical_project_id": "project-eur", "qualifying_status": "approved", "created_at": now},
    ]
    projects = [
        {"id": "project-usd", "source_platform": "truelancer", "required_technologies": []},
        {"id": "project-eur", "source_platform": "truelancer", "required_technologies": []},
    ]
    deals = [
        SimpleNamespace(id="deal-usd", project_id="association-usd", stage=DealStage.NEGOTIATION,
            status=DealStatus.OPEN, created_at=now),
        SimpleNamespace(id="deal-eur", project_id="association-eur", stage=DealStage.NEGOTIATION,
            status=DealStatus.OPEN, created_at=now),
    ]
    proposals = [
        SimpleNamespace(id="proposal-usd", deal_id="deal-usd", status=ProposalStatus.APPROVED,
            pricing_status=PricingApprovalStatus.APPROVED, currency="USD", created_at=now),
        SimpleNamespace(id="proposal-eur", deal_id="deal-eur", status=ProposalStatus.APPROVED,
            pricing_status=PricingApprovalStatus.APPROVED, currency="EUR", created_at=now),
    ]

    class ScopedOpportunityRows(EmptyScopedOpportunities):
        def list_associations(self):
            return associations

        def get_canonical_projects(self, _ids):
            return projects

    class ScopedDealsWithRows(EmptyScopedDeals):
        def list_deals(self, **_kwargs):
            return SimpleNamespace(deals=deals, total=len(deals))

    class ScopedProposalsWithRows(EmptyScopedProposals):
        def list_proposals(self, deal_id):
            return SimpleNamespace(proposals=[row for row in proposals if row.deal_id == deal_id], total=1)

        def get_pricing(self, proposal_id):
            currency = "USD" if proposal_id.endswith("usd") else "EUR"
            return SimpleNamespace(currency=currency, line_items=[object()], final_total=Decimal("100.00"))

    actions = AgentDomainActions(context=ctx, opportunity_repository=ScopedOpportunityRows(),
        assignment_service=empty, communication_service=empty, follow_up_service=empty,
        deal_service=ScopedDealsWithRows(ctx), proposal_service=ScopedProposalsWithRows(ctx))
    summary = actions.business_summary(ctx, BusinessAnalyticsInput(period="all"))
    totals = {row["title"] for row in summary["items"] if row["category"] == "approved_commercial_value"}
    assert totals == {"Approved proposal value · USD", "Approved proposal value · EUR"}


def test_business_summary_team_filter_requires_trusted_team_scope_and_scoped_membership():
    ctx = context()
    empty = EmptyScopedService(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=EmptyScopedOpportunities(),
        assignment_service=empty, communication_service=empty, follow_up_service=empty,
        deal_service=EmptyScopedDeals(ctx), proposal_service=EmptyScopedProposals(ctx))
    with pytest.raises(PermissionError):
        actions.business_summary(ctx, BusinessAnalyticsInput(period="all", team_reference="team-outside-org"))

    associations = [
        {"id": "team-association", "organization_id": ORG, "canonical_project_id": "team-project",
         "qualifying_status": "approved", "created_at": datetime.now(timezone.utc)},
        {"id": "other-association", "organization_id": ORG, "canonical_project_id": "other-project",
         "qualifying_status": "approved", "created_at": datetime.now(timezone.utc)},
    ]
    assignments = [SimpleNamespace(project_id="team-association", assigned_to="team-user",
        assigned_to_name="Synthetic Team Member", created_at=datetime.now(timezone.utc))]
    class TeamProvider:
        def list_active_members(self, organization_id):
            assert organization_id == ORG
            return [{"organization_id": ORG, "user_id": "team-user", "member_team_ids": ("team-a",)}]
    class ScopedAssignmentService(EmptyScopedService):
        team_provider = TeamProvider()
        def list_assignments(self, **_kwargs):
            return SimpleNamespace(assignments=assignments, total=len(assignments))
    class ScopedOpportunityRows(EmptyScopedOpportunities):
        def list_associations(self): return associations
        def get_canonical_projects(self, _ids): return [
            {"id": "team-project", "source_platform": "truelancer", "required_technologies": []},
            {"id": "other-project", "source_platform": "truelancer", "required_technologies": []},
        ]
    scoped_assignments = ScopedAssignmentService(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=ScopedOpportunityRows(),
        assignment_service=scoped_assignments, communication_service=scoped_assignments,
        follow_up_service=scoped_assignments, deal_service=EmptyScopedDeals(ctx),
        proposal_service=EmptyScopedProposals(ctx))
    result = actions.business_summary(ctx, BusinessAnalyticsInput(period="all", team_reference="team-a"))
    filtered = next(row for row in result["items"] if row["title"] == "Filtered organization opportunities")
    assert filtered["details"]["value"] == 1


def test_business_summary_recommendations_are_derived_from_persisted_workflow_evidence():
    ctx = context()
    now = datetime.now(timezone.utc)
    association = {"id": "association-a", "organization_id": ORG,
        "canonical_project_id": "project-a", "qualifying_status": "approved", "created_at": now}
    assignment = SimpleNamespace(project_id="association-a", assigned_to="employee-a",
        assigned_to_name="Synthetic Employee", created_at=now)
    overdue = SimpleNamespace(project_id="association-a", status="pending", created_at=now)
    deal = SimpleNamespace(id="deal-a", project_id="association-a", stage=DealStage.NEGOTIATION,
        status=DealStatus.OPEN, next_action=None, created_at=now)
    proposal = SimpleNamespace(id="proposal-a", deal_id="deal-a", status=ProposalStatus.PENDING_APPROVAL,
        pricing_status=PricingApprovalStatus.NOT_SUBMITTED, currency="USD", created_at=now)
    class Service(EmptyScopedService):
        def list_assignments(self, **_kwargs): return SimpleNamespace(assignments=[assignment], total=1)
        def list_follow_ups(self, *, overdue_only=False, **_kwargs):
            return SimpleNamespace(follow_ups=[overdue] if overdue_only else [overdue], total=1)
    class OpportunityRows(EmptyScopedOpportunities):
        def list_associations(self): return [association]
        def get_canonical_projects(self, _ids): return [{"id": "project-a", "required_technologies": []}]
    class Deals(EmptyScopedDeals):
        def list_deals(self, **_kwargs): return SimpleNamespace(deals=[deal], total=1)
    class Proposals(EmptyScopedProposals):
        def list_proposals(self, _deal_id): return SimpleNamespace(proposals=[proposal], total=1)
    service = Service(ctx)
    actions = AgentDomainActions(context=ctx, opportunity_repository=OpportunityRows(),
        assignment_service=service, communication_service=service, follow_up_service=service,
        deal_service=Deals(ctx), proposal_service=Proposals(ctx))
    result = actions.business_summary(ctx, BusinessAnalyticsInput(period="all"))
    recommendations = {row["title"] for row in result["items"] if row["category"] == "recommended_internal_action"}
    assert recommendations == {
        "Review overdue follow-ups", "Review proposals awaiting approval",
        "Record internal next steps for open deals",
    }
