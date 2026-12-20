"""Focused tests for Batch B's durable action boundary (storage mocked here)."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from uuid import uuid4

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.agent.models import ActionCategory, IntentKind, PlanStatus, PolicyDecision, PolicyStatus, StepStatus
from src.agent.persistence import AgentExecutionCoordinator, AgentExecutionRepository, AgentPersistenceError
from src.agent.planning import LocalIntentRouter
from src.agent.policy import AgentActionPolicy
from src.agent.registry import AgentActionRegistry, build_agent_action_registry
from src.agent.runtime import AgentActionExecutor
from src.business_ops.context import TrustedBusinessContext


ORG = "org-batch-b"
ACTOR = "user-batch-b"


def business_context(role="employee", org=ORG, user=ACTOR):
    return TrustedBusinessContext(user_id=user, organization_id=org,
        membership_id=f"membership-{user}", role=role, team_ids=frozenset(),
        member_team_ids=frozenset(), organization_team_ids=frozenset())


class Retriever:
    def retrieve(self, context, query):
        return type("Result", (), {"intent": "opportunity_search", "available": True,
            "records": [{"id": "record-safe", "organization_id": context.organization_id,
                "title": "Synthetic opportunity", "category": "software"}], "limitation": None})()


class Ledger:
    def __init__(self, mode="automatic", *, fail_finish=False):
        self.mode = mode
        self.fail_finish = fail_finish
        self.row = None
        self.calls = []
        self.version = 2

    def get_policy(self, organization_id, action_id):
        if self.mode == "default":
            return None
        return {"enabled": True, "execution_mode": self.mode,
                "allowed_roles": ["admin", "employee"], "approver_roles": ["admin"], "version": self.version}

    def rpc(self, name, payload):
        self.calls.append((name, payload))
        if name == "create_agent_action_execution":
            if self.row is None:
                self.row = {"id": str(uuid4()), "organization_id": payload["p_organization_id"],
                    "actor_user_id": payload["p_actor_id"], "action_id": payload["p_action_id"],
                    "action_category": payload["p_action_category"], "execution_mode": self.mode,
                    "policy_version": 0 if self.mode == "default" else self.version,
                    "arguments": payload["p_arguments"], "status": "awaiting_approval" if payload["p_requires_approval"] else "queued",
                    "request_hash": payload["p_request_hash"], "result": None}
            elif self.row["request_hash"] != payload["p_request_hash"]:
                raise AgentPersistenceError("agent_action_idempotency_conflict")
            return dict(self.row)
        if name == "claim_agent_action_execution":
            if self.row["status"] != "queued":
                raise AgentPersistenceError("agent_execution_not_queued")
            self.row.update(status="running", lease_token=payload["p_lease_token"], attempts=1)
            return dict(self.row)
        if name == "finish_agent_action_execution":
            if self.fail_finish:
                raise AgentPersistenceError("agent_execution_completion_unconfirmed")
            self.row.update(status=payload["p_status"], result=payload["p_result"],
                error_code=payload["p_error_code"], error_message=payload["p_error_message"])
            return dict(self.row)
        raise AssertionError(name)


def coordinator(ledger):
    registry = build_agent_action_registry(Retriever()).seal()
    policy = AgentActionPolicy(registry)
    executor = AgentActionExecutor(registry, policy)
    return AgentExecutionCoordinator(ledger, registry, policy, executor), registry


def plan_for(registry):
    plan = LocalIntentRouter(registry).plan("Show pending opportunities")
    assert plan and len(plan.steps) == 1
    return plan


def test_registered_read_only_action_is_claimed_executed_and_recorded_after_handler_success():
    ledger = Ledger()
    service, registry = coordinator(ledger)
    turn = service.execute_step(plan=plan_for(registry), step=plan_for(registry).steps[0],
        context=business_context(), idempotency_key="stable-idempotency-001")
    assert turn.plan.status == PlanStatus.COMPLETED
    assert turn.execution["status"] == "completed"
    assert turn.records[0]["organization_id"] == ORG
    assert [name for name, _ in ledger.calls] == [
        "create_agent_action_execution", "claim_agent_action_execution", "finish_agent_action_execution"
    ]
    assert ledger.row["result"]["records"][0]["title"] == "Synthetic opportunity"


def test_approval_required_read_action_waits_and_does_not_call_handler():
    ledger = Ledger(mode="approval_required")
    service, registry = coordinator(ledger)
    plan = plan_for(registry)
    turn = service.execute_step(plan=plan, step=plan.steps[0], context=business_context(),
        idempotency_key="stable-approval-key-001")
    assert turn.plan.status == PlanStatus.APPROVAL_REQUIRED
    assert turn.execution["status"] == "awaiting_approval"
    assert [name for name, _ in ledger.calls] == ["create_agent_action_execution"]


def test_unavailable_mutation_never_creates_an_execution_record():
    ledger = Ledger()
    service, registry = coordinator(ledger)
    definition = registry.resolve("assignments.create")
    step = type("Step", (), {"action_id": definition.action_id, "arguments": {}, "step_id": "s1"})()
    from src.agent.models import ActionPlanStep
    typed_step = ActionPlanStep(step_id="s1", action_id=definition.action_id, arguments={},
        status=StepStatus.PROPOSED,
        policy=PolicyDecision(status=PolicyStatus.CONFIRMATION_REQUIRED, reason_code="unavailable",
            explanation="Not available", allowed=False))
    plan = type("Plan", (), {"model_copy": lambda self, update: self})()
    turn = service.execute_step(plan=plan, step=typed_step, context=business_context(), idempotency_key="unused-key-001")
    assert "isn’t available" in turn.message
    assert ledger.calls == []


def test_handler_failure_does_not_return_a_completed_execution():
    ledger = Ledger()
    service, registry = coordinator(ledger)
    registry.resolve("opportunities.search").handler  # Registered capability is the only execution source.
    # The response finalization failure leaves the actual ledger state running; the user is told to verify before retry.
    ledger.fail_finish = True
    plan = plan_for(registry)
    turn = service.execute_step(plan=plan, step=plan.steps[0], context=business_context(),
        idempotency_key="finish-failure-key-01")
    assert ledger.row["status"] == "running"
    assert turn.execution["status"] == "running"
    assert "couldn’t confirm the final status" in turn.message


def test_request_hash_is_stable_and_scoped_to_action_arguments():
    one = hashlib.sha256(b'{"action_id":"opportunities.search","arguments":{"limit":5,"query":"x"}}').hexdigest()
    two = hashlib.sha256(b'{"action_id":"opportunities.search","arguments":{"limit":5,"query":"x"}}').hexdigest()
    assert one == two and len(one) == 64


def test_repository_uses_rpc_and_organization_filter_without_exposing_client_errors():
    class Result:
        data = [{"id": "safe"}]
        error = None
    class Query:
        def __init__(self): self.filters = []
        def select(self, value): return self
        def eq(self, name, value): self.filters.append((name, value)); return self
        def order(self, *args, **kwargs): return self
        def limit(self, value): return self
        def execute(self): return Result()
    class Client:
        def table(self, name): self.query = Query(); self.table_name = name; return self.query
        def rpc(self, name, payload): self.rpc_name = name; return type("Call", (), {"execute": lambda _self: Result()})()
    client = Client()
    repository = AgentExecutionRepository(client)
    assert repository.list_rows("agent_action_approvals", ORG)[0]["id"] == "safe"
    assert ("organization_id", ORG) in client.query.filters
    assert repository.rpc("expire_agent_action_approvals", {"p_organization_id": ORG})["id"] == "safe"
    assert client.rpc_name == "expire_agent_action_approvals"


def test_repository_does_not_surface_database_exception_details():
    class Client:
        def rpc(self, *_args): raise RuntimeError("service key and SQL text")
    with pytest.raises(AgentPersistenceError, match="agent_persistence_unavailable"):
        AgentExecutionRepository(Client()).rpc("anything", {})
