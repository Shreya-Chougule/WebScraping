"""Batch F workflow planning, orchestration, approval and retry tests."""

from __future__ import annotations

import hashlib
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.agent.models import ActionPlanStep, AgentActionPlan, IntentKind, PlanStatus, PolicyDecision, PolicyStatus, StepStatus
from src.agent.policy import AgentActionPolicy
from src.agent.registry import build_agent_action_registry
from src.agent.runtime import AgentRuntime
from src.agent import router as agent_router
from src.agent.workflows import (
    AgentWorkflowCoordinator,
    StepCondition,
    WorkflowPlan,
    WorkflowPlanner,
    is_workflow_continuation_reference,
    unique_resumable_workflow,
)
from src.business_ops.context import TrustedBusinessContext

ORG = "10000000-0000-0000-0000-000000000021"
USER = "20000000-0000-0000-0000-000000000021"


def trusted_context(role="admin", user=USER):
    return TrustedBusinessContext(user_id=user, organization_id=ORG,
        membership_id=f"membership-{user}", role=role, team_ids=frozenset(), organization_team_ids=frozenset())


class EmptyScopedRetriever:
    def retrieve(self, context, query):
        return SimpleNamespace(intent="analytics", available=True, records=(), limitation=None)


def build_planner():
    runtime = AgentRuntime(build_agent_action_registry(EmptyScopedRetriever()))
    return runtime, WorkflowPlanner(runtime.registry)


def test_local_planner_previews_business_report_without_gemini():
    runtime, planner = build_planner()
    plan = planner.preview("Prepare a weekly business activity report", trusted_context(), runtime.policy)
    assert plan.template_id == "business-report"
    assert plan.can_start is True
    assert [step.action_id for step in plan.steps] == ["analytics.activity_summary", "opportunities.search"]
    assert all(not step.depends_on for step in plan.steps)
    # Immediate workflows may contain bounded ScraperAPI requests (the
    # provider's supported timeout is 60 seconds). The workflow budget allows
    # three sequential page requests plus local persistence and qualification,
    # while remaining inside the 270-second bound for sequential public fetches.
    assert 30 < plan.timeout_seconds <= 270
    assert plan.max_iterations <= 5


def test_workflow_preview_explains_scope_and_expected_consequences():
    runtime, planner = build_planner()
    plan = planner.preview("Prepare a weekly business activity report", trusted_context(), runtime.policy)
    assert all(step.affected_records for step in plan.steps)
    assert all(step.expected_consequences for step in plan.steps)
    assert all("organization" in step.affected_records.lower() for step in plan.steps)
    assert all("does not change records" in step.expected_consequences for step in plan.steps)


def test_qualification_assignment_outreach_template_validates_dependencies_and_bindings():
    runtime, planner = build_planner()
    plan = planner.preview(
        "Qualify, assign approved leads and prepare outreach drafts",
        trusted_context(), runtime.policy,
        selected_template_id="qualification-assignment-outreach",
    )
    by_key = {step.step_key: step for step in plan.steps}
    assert by_key["prioritize"].depends_on == ("qualify",)
    assert by_key["assign"].depends_on == ("prioritize",)
    assert by_key["assign"].input_bindings["association_references"].path == "items[*].association_id"
    drafts = [step for step in plan.steps if step.step_key.startswith("outreach-")]
    assert len(drafts) == 5
    for index, step in enumerate(drafts):
        assert step.arguments["purpose"]
        assert step.input_bindings["opportunity_reference"].source_step == "prioritize"
        assert step.input_bindings["opportunity_reference"].path == f"items[{index}].association_id"
        assert step.condition is not None
        assert step.condition.operator == "exists"
        assert step.depends_on == ("prioritize", "assign")
        assert step.validation_error is None


def test_conversational_workflow_reference_is_explicit_and_resolves_only_unique_requester_run():
    assert is_workflow_continuation_reference("Please continue the last workflow")
    assert is_workflow_continuation_reference("resume it")
    assert not is_workflow_continuation_reference("continue daily discovery")
    rows = [
        {"id": "other-user", "requester_user_id": "other", "status": "queued"},
        {"id": "done", "requester_user_id": USER, "status": "completed"},
        {"id": "mine", "requester_user_id": USER, "status": "paused"},
    ]
    assert unique_resumable_workflow(rows, USER)["id"] == "mine"
    with pytest.raises(LookupError):
        unique_resumable_workflow(rows, "another-user")
    with pytest.raises(ValueError, match="ambiguous"):
        unique_resumable_workflow(rows + [{"id": "mine-2", "requester_user_id": USER, "status": "queued"}], USER)


def test_continue_workflow_route_resumes_saved_run_without_creating_another(monkeypatch):
    context = SimpleNamespace(organization_id=ORG, user_id=USER)
    saved = {"id": "saved-workflow", "organization_id": ORG, "requester_user_id": USER,
             "status": "paused", "title": "Saved report"}
    calls = []

    class Repository:
        def list_rows(self, table, organization_id, *, limit):
            assert table == "agent_workflows" and organization_id == ORG and limit == 100
            return [saved]

    class Coordinator:
        repository = Repository()

        def run(self, *, context, workflow_id):
            calls.append((context.user_id, workflow_id))
            return {"workflow": saved | {"status": "completed"}, "steps": []}

    monkeypatch.setattr(agent_router, "_require_chat_member", lambda _: (ORG, USER, "admin"))
    monkeypatch.setattr(agent_router, "_context", lambda _: context)
    monkeypatch.setattr(agent_router, "_workflow_coordinator", lambda _: Coordinator())
    response = agent_router.continue_referenced_workflow(
        agent_router.WorkflowPreviewInput(instruction="Continue that workflow"), object(), object()
    )
    assert response["executed"] is True
    assert response["reused_existing_workflow"] is True
    assert calls == [(USER, "saved-workflow")]


def test_continue_workflow_route_asks_when_reference_is_ambiguous_and_executes_nothing(monkeypatch):
    context = SimpleNamespace(organization_id=ORG, user_id=USER)

    class Repository:
        def list_rows(self, table, organization_id, *, limit):
            return [
                {"id": "one", "requester_user_id": USER, "status": "queued"},
                {"id": "two", "requester_user_id": USER, "status": "paused"},
            ]

    class Coordinator:
        repository = Repository()

        def run(self, **_):
            pytest.fail("ambiguous continuation must not execute")

    monkeypatch.setattr(agent_router, "_require_chat_member", lambda _: (ORG, USER, "admin"))
    monkeypatch.setattr(agent_router, "_context", lambda _: context)
    monkeypatch.setattr(agent_router, "_workflow_coordinator", lambda _: Coordinator())
    response = agent_router.continue_referenced_workflow(
        agent_router.WorkflowPreviewInput(instruction="Resume it"), object(), object()
    )
    assert response["executed"] is False
    assert "more than one" in response["clarification_question"].lower()


def test_unavailable_discovery_and_follow_up_actions_fail_preflight():
    runtime, planner = build_planner()
    plan = planner.preview("Find suitable React projects, qualify them and assign the best ones", trusted_context(), runtime.policy)
    assert plan.can_start is False
    assert plan.steps[0].action_id == "discovery.run"
    assert "gated" in (plan.steps[0].availability_reason or "").lower() or plan.steps[0].availability_reason


def test_output_binding_is_bounded_and_only_reads_allowlisted_result_paths():
    assert AgentWorkflowCoordinator._read_binding(
        {"items": [{"association_id": "a"}, {"association_id": "b"}, {"association_id": "c"},
                   {"association_id": "d"}, {"association_id": "e"}, {"association_id": "f"}]},
        "items[*].association_id",
    ) == ["a", "b", "c", "d", "e"]
    assert AgentWorkflowCoordinator._read_binding({"records": [{"id": "r1"}]}, "records[0].id") == "r1"
    assert AgentWorkflowCoordinator._read_binding({"items": [{"secret": "no"}]}, "items[*].secret") is None


def test_workflow_step_binding_source_must_be_a_declared_dependency():
    from src.agent.workflows import OutputBinding, WorkflowStepSpec
    step = WorkflowStepSpec(step_key="assign", action_id="assignments.auto_assign_qualified",
        arguments={}, input_bindings={"association_references": OutputBinding(source_step="qualify", path="items[*].association_id")})
    with pytest.raises(ValueError, match="binding_source"):
        WorkflowPlanner._validate_dag([step])


class InMemoryWorkflowRepository:
    def __init__(self):
        self.workflow = None
        self.steps = []
        self.executions_by_key = {}
        self.executions_by_id = {}
        self.events = []

    def rpc(self, name, args):
        if name == "create_agent_workflow":
            existing = self.workflow and self.workflow["idempotency_key"] == args["p_idempotency_key"]
            if existing:
                if self.workflow["plan_hash"] != args["p_plan_hash"]:
                    raise ValueError("conflict")
                return self.workflow
            self.workflow = {"id": "workflow-1", "organization_id": ORG, "requester_user_id": USER,
                "idempotency_key": args["p_idempotency_key"], "plan_hash": args["p_plan_hash"],
                "status": "queued", "cancel_requested": False, "pause_requested": False}
            self.steps = [{**row, "organization_id": ORG, "workflow_id": "workflow-1", "status": "planned",
                "version": 1, "iteration_cursor": 0, "action_execution_ids": [], "iteration_results": []}
                for row in args["p_steps"]]
            return self.workflow
        if name == "claim_agent_workflow":
            if self.workflow["status"] not in {"queued", "paused", "awaiting_approval"}:
                raise ValueError("not claimable")
            self.workflow.update(status="running", lease_token=args["p_lease_token"])
            return dict(self.workflow)
        if name == "update_agent_workflow_step":
            row = next(x for x in self.steps if x["step_key"] == args["p_step_key"])
            assert row["version"] == args["p_expected_version"]
            row.update(status=args["p_status"], version=row["version"] + 1,
                result=args["p_result"], error_code=args["p_error_code"], error_message=args["p_error_message"])
            if args["p_action_execution_id"]:
                row["action_execution_ids"].append(args["p_action_execution_id"])
            return row
        if name == "finish_agent_workflow":
            self.workflow.update(status=args["p_status"], lease_token=None)
            self.events.append({"type": args["p_status"]})
            return self.workflow
        if name == "retry_agent_workflow":
            for row in self.steps:
                if row["status"] == "failed" or (row["status"] == "skipped" and row.get("error_code") == "dependency_not_completed"):
                    row.update(status="planned", iteration_cursor=row["iteration_cursor"] + 1,
                        version=row["version"] + 1, error_code=None)
            self.workflow.update(status="queued")
            return self.workflow
        if name == "retry_agent_action_execution":
            execution = self.executions_by_id[args["p_execution_id"]]
            execution["status"] = "queued"
            return execution
        if name == "request_agent_workflow_pause":
            self.workflow.update(pause_requested=True)
            return self.workflow
        if name == "cancel_agent_workflow":
            self.workflow.update(status="cancelled")
            return self.workflow
        raise AssertionError(f"unexpected RPC {name}")

    def workflow_steps(self, organization_id, workflow_id):
        return self.steps

    def get_workflow(self, organization_id, workflow_id):
        return self.workflow

    def get_execution_by_key(self, organization_id, actor_id, key):
        return self.executions_by_key.get(key)

    def get_execution(self, organization_id, execution_id):
        return self.executions_by_id.get(execution_id)

    def workflow_events(self, organization_id, workflow_id):
        return self.events


class SimulatedActionCoordinator:
    def __init__(self, repository, registry, *, fail_action_once=None, require_approval=False, barrier=None):
        self.repository = repository
        self.registry = registry
        self.fail_action_once = fail_action_once
        self.require_approval = require_approval
        self.barrier = barrier
        self.calls = {}

    def _execute(self, context, execution, plan, step):
        action_id = step.action_id
        self.calls[action_id] = self.calls.get(action_id, 0) + 1
        if self.barrier is not None:
            self.barrier.wait(timeout=2)
        if self.require_approval and action_id == "analytics.activity_summary" and self.calls[action_id] == 1:
            execution.update(status="awaiting_approval")
            return SimpleNamespace(execution={"id": execution["id"]})
        if self.fail_action_once == action_id and self.calls[action_id] == 1:
            execution.update(status="failed", error_code="synthetic_failure")
            return SimpleNamespace(execution={"id": execution["id"]})
        execution.update(status="completed", result={"available": True, "intent": "analytics", "records": [], "message": "Synthetic report."})
        return SimpleNamespace(execution={"id": execution["id"]})

    def execute_step(self, *, plan, step, context, idempotency_key):
        execution = self.repository.executions_by_key.get(idempotency_key)
        if execution is None:
            execution = {"id": f"execution-{len(self.repository.executions_by_id)+1}", "action_id": step.action_id,
                         "status": "running", "result": None}
            self.repository.executions_by_key[idempotency_key] = execution
            self.repository.executions_by_id[execution["id"]] = execution
        return self._execute(context, execution, plan, step)

    def run_queued(self, *, context, execution, plan, step):
        return self._execute(context, execution, plan, step)


def multi_action_plan(runtime):
    steps = (
        {"step_key": "search", "action_id": "opportunities.search", "arguments": {"query": "synthetic", "limit": 5}, "depends_on": [], "input_bindings": {}, "condition": None},
        {"step_key": "report", "action_id": "analytics.activity_summary", "arguments": {"query": "weekly synthetic", "limit": 5}, "depends_on": ["search"], "input_bindings": {}, "condition": None},
    )
    return WorkflowPlan(template_id="test-workflow", title="Synthetic workflow", instruction="Review synthetic records.",
        steps=tuple({**row, "available": True} for row in steps),
        plan_hash=hashlib.sha256(b"synthetic-workflow").hexdigest(), can_start=True)


def test_completed_steps_are_not_repeated_when_a_failed_workflow_is_retried():
    runtime, _ = build_planner()
    repository = InMemoryWorkflowRepository()
    actions = SimulatedActionCoordinator(repository, runtime.registry, fail_action_once="analytics.activity_summary")
    coordinator = AgentWorkflowCoordinator(repository, actions, WorkflowPlanner(runtime.registry))
    first = coordinator.start(plan=multi_action_plan(runtime), context=trusted_context(), idempotency_key="workflow-retry-0001")
    assert first["workflow"]["status"] == "partially_completed"
    assert actions.calls["opportunities.search"] == 1
    repository.rpc("retry_agent_workflow", {"p_workflow_id": "workflow-1"})
    second = coordinator.run(context=trusted_context(), workflow_id="workflow-1")
    assert second["workflow"]["status"] == "completed"
    assert actions.calls["opportunities.search"] == 1
    assert actions.calls["analytics.activity_summary"] == 2


def test_workflow_persistence_omits_absent_sql_condition_and_preserves_explicit_condition():
    runtime, planner = build_planner()
    repository = SimpleNamespace(calls=[])

    def rpc(name, payload):
        assert name == "create_agent_workflow"
        repository.calls.append(payload)
        return {"id": f"workflow-{len(repository.calls)}"}

    repository.rpc = rpc
    coordinator = AgentWorkflowCoordinator(repository, object(), planner)
    plan = multi_action_plan(runtime)
    coordinator.create(plan=plan, context=trusted_context(), idempotency_key="workflow-condition-json-001")
    stored_steps = repository.calls[0]["p_steps"]
    assert all("condition" not in step for step in stored_steps)

    gated = plan.steps[1].model_copy(update={
        "condition": StepCondition(source_step="search", path="status", equals="completed")
    })
    coordinator.create(plan=plan.model_copy(update={"steps": (plan.steps[0], gated)}),
        context=trusted_context(), idempotency_key="workflow-condition-json-002")
    stored_gated = repository.calls[1]["p_steps"][1]
    assert stored_gated["condition"] == {
        "source_step": "search", "path": "status", "equals": "completed"
    }


def test_conditionally_skips_downstream_action_using_persisted_step_state():
    runtime, planner = build_planner()
    base = multi_action_plan(runtime)
    gated = base.steps[1].model_copy(update={
        "condition": StepCondition(source_step="search", path="status", equals="failed")
    })
    plan = base.model_copy(update={"steps": (base.steps[0], gated)})
    repository = InMemoryWorkflowRepository()
    actions = SimulatedActionCoordinator(repository, runtime.registry)
    coordinator = AgentWorkflowCoordinator(repository, actions, planner)
    result = coordinator.start(plan=plan, context=trusted_context(), idempotency_key="workflow-condition-0001")
    assert result["workflow"]["status"] == "completed"
    assert result["steps"][0]["status"] == "completed"
    assert result["steps"][1]["status"] == "skipped"
    assert actions.calls == {"opportunities.search": 1}


def test_workflow_stops_for_action_approval_and_continues_only_after_ledger_queue():
    runtime, planner = build_planner()
    plan = planner.preview("Prepare a weekly business activity report", trusted_context(), runtime.policy)
    repository = InMemoryWorkflowRepository()
    actions = SimulatedActionCoordinator(repository, runtime.registry, require_approval=True)
    coordinator = AgentWorkflowCoordinator(repository, actions, planner)
    waiting = coordinator.start(plan=plan, context=trusted_context(), idempotency_key="workflow-approval-0001")
    assert waiting["workflow"]["status"] == "awaiting_approval"
    assert waiting["steps"][0]["status"] == "awaiting_approval"
    execution = next(iter(repository.executions_by_id.values()))
    assert execution["status"] == "awaiting_approval"
    execution["status"] = "queued"  # Models the existing separately authorized approval RPC.
    resumed = coordinator.run(context=trusted_context(), workflow_id="workflow-1")
    assert resumed["workflow"]["status"] == "completed"
    assert actions.calls["analytics.activity_summary"] == 2


def test_independent_read_only_workflow_steps_execute_in_bounded_parallel_batch():
    runtime, planner = build_planner()
    plan = planner.preview("Prepare a weekly business activity report", trusted_context(), runtime.policy)
    repository = InMemoryWorkflowRepository()
    rendezvous = threading.Barrier(2)
    actions = SimulatedActionCoordinator(repository, runtime.registry, barrier=rendezvous)
    coordinator = AgentWorkflowCoordinator(repository, actions, planner)

    result = coordinator.start(plan=plan, context=trusted_context(), idempotency_key="workflow-parallel-0001")

    assert result["workflow"]["status"] == "completed"
    assert actions.calls == {"analytics.activity_summary": 1, "opportunities.search": 1}
    assert all(step["status"] == "completed" for step in result["steps"])
    assert planner.max_parallel_reads == 2
