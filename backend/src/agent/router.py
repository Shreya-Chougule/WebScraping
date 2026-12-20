"""Authenticated API for organization-scoped agent policies and execution review."""

from __future__ import annotations

import os
import logging
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, status

try:
    from backend.auth import CurrentUser, require_authenticated
except ImportError:  # pragma: no cover - alternate backend package launch
    from auth import CurrentUser, require_authenticated  # type: ignore[no-redef]

from ..chat.router import _require_chat_member, get_chat_service
from ..chat.service import ChatService
from .models import ActionPlanStep, AgentActionPlan, IntentKind, PlanStatus, PolicyDecision, PolicyStatus, StepStatus
from .persistence import (
    AgentActionPolicyInput,
    AgentAutomationPolicyInput,
    AgentExecutionCoordinator,
    AgentExecutionRepository,
    AgentPersistenceError,
    ApprovalDecisionInput,
)
from .policy import is_standing_automatic_action
from .workflows import (
    WorkflowPlanner,
    WorkflowPreviewInput,
    WorkflowStartInput,
    is_workflow_continuation_reference,
    unique_resumable_workflow,
)
from .automation import (
    AutomationCancelInput,
    AutomationJobInput,
    AutomationGlobalStateInput,
    AutomationRepository,
    AutomationRunInput,
    AutomationSettingsInput,
    AutomationStateInput,
    SUPPORTED_AUTOMATION_WORKFLOW_TEMPLATES,
)


router = APIRouter(prefix="/agent", tags=["agent-actions"])
logger = logging.getLogger(__name__)


def _context(chat: ChatService):
    context = getattr(chat, "_context", None)
    if context is None:
        raise HTTPException(status_code=503, detail="Authenticated agent context is unavailable.")
    return context


def _runtime(chat: ChatService):
    runtime = getattr(chat, "_agent_runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="Agent actions are unavailable in this environment.")
    return runtime


def _coordinator(chat: ChatService) -> AgentExecutionCoordinator:
    if os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Persistent action review is not activated for this environment.")
    coordinator = getattr(_runtime(chat), "execution_coordinator", None)
    if coordinator is None:
        raise HTTPException(status_code=503, detail="Persistent action storage is unavailable. No action was run.")
    return coordinator


def _repository(chat: ChatService) -> AgentExecutionRepository:
    return _coordinator(chat).repository


def _automation_repository(chat: ChatService) -> AutomationRepository:
    context = _context(chat)
    if not context.organization_id:
        raise HTTPException(status_code=403, detail="An active organization is required.")
    try:
        try:
            from ..business_ops.supabase_factory import create_persistent_supabase_client
        except ImportError:  # pragma: no cover
            from backend.src.business_ops.supabase_factory import create_persistent_supabase_client
        return AutomationRepository(create_persistent_supabase_client())
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Automation storage is unavailable.") from exc


def _automation_admin(context: Any) -> None:
    if getattr(context, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="Only an organization Admin can manage automation.")


def _automation_error(call):
    try:
        return call()
    except HTTPException:
        raise
    except AgentPersistenceError as exc:
        raise HTTPException(status_code=503, detail="Automation records are temporarily unavailable.") from exc
    except Exception as exc:
        # Do not expose database, provider or runtime errors in the API response.
        logger.warning("Automation request was rejected (%s).", type(exc).__name__)
        raise HTTPException(status_code=409, detail="The automation change could not be completed. Refresh and try again.") from exc


def _admin(role: str) -> None:
    if role != "admin":
        raise HTTPException(status_code=403, detail="An organization Admin must manage agent policies.")


def _safe_call(call):
    try:
        return call()
    except HTTPException:
        raise
    except AgentPersistenceError as exc:
        raise HTTPException(status_code=503, detail="Agent records are temporarily unavailable.") from exc
    except Exception as exc:
        # RPC and SDK internals can include database details; never echo them.
        raise HTTPException(status_code=409, detail="The request could not be completed. Refresh and try again.") from exc


def _run_saved_execution(chat: ChatService, context: Any, execution: dict[str, Any]) -> dict[str, Any]:
    """Resume the original requester’s read or explicitly approval-gated action."""
    if execution.get("actor_user_id") != context.user_id:
        raise HTTPException(status_code=403, detail="Only the person who requested this action can continue it.")
    runtime = _runtime(chat)
    try:
        definition = runtime.registry.resolve(str(execution.get("action_id") or ""))
        if not definition.available or definition.handler is None:
            raise ValueError("handler unavailable")
        is_read = definition.category.value == "read_only_retrieval"
        approved_internal = (
            definition.approval_execution_enabled
            and not definition.external_side_effect
            and definition.category.value in {"internal_record_creation", "internal_record_modification", "workflow_execution", "automation_configuration"}
            and execution.get("execution_mode") == "approval_required"
        )
        standing_automatic = (
            execution.get("execution_mode") == "automatic"
            and is_standing_automatic_action(definition, role=context.role)
        )
        if definition.external_side_effect or (not is_read and not approved_internal and not standing_automatic):
            raise ValueError("action is not eligible for persisted execution")
        arguments = definition.input_model.model_validate(execution.get("arguments") or {}).model_dump(mode="json")
        policy = PolicyDecision(status=PolicyStatus.ALLOWED, reason_code="revalidated_before_resume",
            explanation="The saved read-only request will be rechecked before it runs.", allowed=True)
        step = ActionPlanStep(step_id="resumed-action", action_id=definition.action_id,
            arguments=arguments, status=StepStatus.EXECUTABLE, policy=policy)
        plan = AgentActionPlan(intent=IntentKind.SINGLE_ACTION, status=PlanStatus.EXECUTABLE, steps=(step,))
        turn = _coordinator(chat).run_queued(context=context, execution=execution, plan=plan, step=step)
        return turn.execution or {"status": turn.plan.status.value}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=409, detail="This action is no longer ready to run. Refresh its status before retrying.") from exc


@router.get("/catalog")
def action_catalog(current_user: CurrentUser = Depends(require_authenticated),
                   chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, _, role = _require_chat_member(current_user)
    runtime = _runtime(chat)
    entries = runtime.registry.catalog()
    persistent = os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() == "true"
    policies = []
    if persistent:
        repo = _repository(chat)
        rows = _safe_call(lambda: repo.list_rows("organization_agent_action_policies", organization_id, limit=100))
        by_id = {row.get("action_id"): row for row in rows}
    else:
        by_id = {}
    for entry in entries:
        definition = runtime.registry.resolve(entry.action_id)
        standing_automatic_eligible = is_standing_automatic_action(definition, role="admin")
        policy = by_id.get(entry.action_id)
        if policy:
            mode = policy.get("execution_mode", "disabled")
            enabled = bool(policy.get("enabled"))
            roles = policy.get("allowed_roles", [])
        elif entry.available and entry.action_id in {
            "opportunities.search", "analytics.activity_summary", "deals.read", "deals.history",
        }:
            mode, enabled, roles = "automatic", True, list(entry.allowed_roles)
        else:
            mode, enabled, roles = "disabled", False, []
        gate_status = {
            gate: os.getenv(gate, "false").strip().lower() == "true"
            for gate in entry.operational_feature_gates
        }
        gates_satisfied = all(gate_status.values())
        available_to_current_user = entry.available and enabled and role in roles and gates_satisfied
        availability_reason = None
        if not entry.available:
            availability_reason = entry.availability_reason
        elif not gates_satisfied:
            availability_reason = "A required backend feature gate is off."
        elif not enabled or role not in roles:
            availability_reason = "This action is not enabled for your organization role."
        policies.append({**entry.model_dump(mode="json"), "policy_enabled": enabled,
                         "execution_mode": mode, "feature_gates": gate_status,
                         "standing_automatic_eligible": standing_automatic_eligible,
                         "available_to_current_user": available_to_current_user,
                         "availability_reason": availability_reason})
    try:
        from ..scheduler import get_scheduler
        scheduler = get_scheduler()
        worker_registered = bool(scheduler and scheduler.get_job("durable_agent_automation_worker"))
    except Exception:
        worker_registered = False
    worker_process_enabled = os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() == "true"
    action_persistence_enabled = os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() == "true"
    workflow_persistence_enabled = os.getenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "false").strip().lower() == "true"
    return {"actions": policies, "persistent_execution_enabled": persistent,
            "workflow_persistence_enabled": workflow_persistence_enabled,
            "automation_runtime": {
                "worker_process_enabled": worker_process_enabled,
                "worker_registered": worker_registered,
                "action_persistence_enabled": action_persistence_enabled,
                "workflow_persistence_enabled": workflow_persistence_enabled,
                "scheduler_gate_enabled": os.getenv("SCHEDULER_ENABLED", "false").strip().lower() == "true",
            },
            "operational_automation_active": worker_registered}


@router.get("/policies/actions")
def list_action_policies(current_user: CurrentUser = Depends(require_authenticated),
                         chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, _, role = _require_chat_member(current_user)
    _admin(role)
    rows = _safe_call(lambda: _repository(chat).list_rows("organization_agent_action_policies", organization_id, limit=100))
    return {"policies": rows}


@router.put("/policies/actions")
def save_action_policy(payload: AgentActionPolicyInput,
                       current_user: CurrentUser = Depends(require_authenticated),
                       chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, role = _require_chat_member(current_user)
    _admin(role)
    runtime = _runtime(chat)
    try:
        definition = runtime.registry.resolve(payload.action_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail="That action is not in the approved catalog.") from exc
    if not set(payload.allowed_roles).issubset(definition.allowed_roles):
        raise HTTPException(status_code=422, detail="The selected roles exceed this action’s authorization scope.")
    if not set(payload.approver_roles).issubset({"admin", "team_manager"}):
        raise HTTPException(status_code=422, detail="Only authorized organization roles may approve actions.")
    if payload.enabled and not definition.available:
        raise HTTPException(status_code=409, detail="Actions without a verified handler cannot be enabled.")
    if payload.execution_mode == "automatic":
        if is_standing_automatic_action(definition, role="admin"):
            if payload.allowed_roles != ["admin"] or payload.approver_roles:
                raise HTTPException(status_code=422, detail="Standing automatic actions must be Admin-only and have no per-run approver list.")
        elif definition.category.value != "read_only_retrieval" or definition.external_side_effect:
            raise HTTPException(status_code=422, detail="Automatic execution is available only for verified read-only actions and the bounded Admin-approved routine action list.")
    if payload.execution_mode == "approval_required" and not payload.approver_roles:
        raise HTTPException(status_code=422, detail="Choose at least one authorized approver role.")
    params = {"p_organization_id": organization_id, "p_actor_id": actor_id,
        "p_expected_version": payload.expected_version, "p_action_id": payload.action_id,
        "p_enabled": payload.enabled, "p_execution_mode": payload.execution_mode,
        "p_allowed_roles": payload.allowed_roles, "p_approver_roles": payload.approver_roles,
        "p_idempotency_key": payload.idempotency_key}
    row = _safe_call(lambda: _repository(chat).rpc("save_organization_agent_action_policy", params))
    return {"policy": row}


@router.get("/policies/automation")
def list_automation_policies(current_user: CurrentUser = Depends(require_authenticated),
                             chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, _, role = _require_chat_member(current_user)
    _admin(role)
    rows = _safe_call(lambda: _repository(chat).list_rows("organization_agent_automation_policies", organization_id, limit=100))
    return {"policies": rows, "operationally_active": False,
            "note": "Saved automation policy does not start a worker or enable the scheduler."}


@router.put("/policies/automation")
def save_automation_policy(payload: AgentAutomationPolicyInput,
                           current_user: CurrentUser = Depends(require_authenticated),
                           chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, role = _require_chat_member(current_user)
    _admin(role)
    runtime = _runtime(chat)
    for action_id in payload.permitted_actions:
        try:
            definition = runtime.registry.resolve(action_id)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="Automation can include only catalog actions.") from exc
        if not definition.available or definition.category.value != "read_only_retrieval" or definition.external_side_effect:
            raise HTTPException(status_code=422, detail="Automation may include only verified read-only actions.")
    params = {"p_organization_id": organization_id, "p_actor_id": actor_id,
        "p_expected_version": payload.expected_version, "p_policy_id": payload.policy_id,
        "p_enabled": payload.enabled, "p_permitted_actions": payload.permitted_actions,
        "p_configuration": payload.configuration, "p_idempotency_key": payload.idempotency_key}
    row = _safe_call(lambda: _repository(chat).rpc("save_organization_agent_automation_policy", params))
    return {"policy": row, "operationally_active": False}


@router.get("/approvals")
def list_approvals(state: str | None = Query(default=None, pattern="^(pending|approved|rejected|expired|cancelled)$"),
                   limit: int = Query(default=50, ge=1, le=100),
                   current_user: CurrentUser = Depends(require_authenticated),
                   chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, role = _require_chat_member(current_user)
    repo = _repository(chat)
    _safe_call(lambda: repo.rpc("expire_agent_action_approvals", {"p_organization_id": organization_id, "p_actor_id": actor_id}))
    rows = _safe_call(lambda: repo.list_rows("agent_action_approvals", organization_id, status=state, limit=limit))
    visible = [row for row in rows if row.get("requester_user_id") == actor_id or role == "admin"
               or role in (row.get("required_approver_roles") or [])]
    return {"approvals": visible}


@router.post("/approvals/{approval_id}/decision")
def decide_approval(approval_id: str, payload: ApprovalDecisionInput,
                    current_user: CurrentUser = Depends(require_authenticated),
                    chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    repo = _repository(chat)
    approval = _safe_call(lambda: repo.rpc("decide_agent_action_approval", {
        "p_organization_id": organization_id, "p_actor_id": actor_id,
        "p_approval_id": approval_id, "p_decision": payload.decision,
        "p_reason": payload.reason,
    }))
    execution_summary = None
    if payload.decision == "approved" and approval:
        execution = _safe_call(lambda: repo.get_execution(organization_id, str(approval.get("execution_id"))))
        if execution and execution.get("status") == "queued":
            execution_summary = AgentExecutionCoordinator.public_summary(execution)
    return {"approval": approval, "execution": execution_summary}


@router.get("/executions")
def list_executions(state: str | None = Query(default=None, pattern="^(pending|awaiting_approval|queued|running|completed|failed|cancelled)$"),
                    limit: int = Query(default=50, ge=1, le=100),
                    current_user: CurrentUser = Depends(require_authenticated),
                    chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, role = _require_chat_member(current_user)
    rows = _safe_call(lambda: _repository(chat).list_rows("agent_action_executions", organization_id, status=state, limit=limit))
    visible = [AgentExecutionCoordinator.public_summary(row) | {
        "expected_consequences": row.get("expected_consequences"),
        "affected_records": row.get("affected_records", []),
        "result": row.get("result"),
        "attempts": row.get("attempts", 0),
        "can_resume": row.get("actor_user_id") == actor_id and row.get("status") in {"queued", "running"},
        "can_retry": row.get("actor_user_id") == actor_id and row.get("status") == "failed",
    } for row in rows if row.get("actor_user_id") == actor_id or role == "admin"]
    return {"executions": visible}


@router.get("/executions/{execution_id}/events")
def execution_events(execution_id: str,
                     current_user: CurrentUser = Depends(require_authenticated),
                     chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, role = _require_chat_member(current_user)
    repo = _repository(chat)
    execution = _safe_call(lambda: repo.get_execution(organization_id, execution_id))
    if not execution or (execution.get("actor_user_id") != actor_id and role != "admin"):
        raise HTTPException(status_code=404, detail="Execution history was not found.")
    rows = _safe_call(lambda: repo.list_events(organization_id, execution_id))
    return {"events": rows}


@router.post("/executions/{execution_id}/cancel")
def cancel_execution(execution_id: str,
                     current_user: CurrentUser = Depends(require_authenticated),
                     chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    row = _safe_call(lambda: _repository(chat).rpc("cancel_agent_action_execution", {
        "p_organization_id": organization_id, "p_actor_id": actor_id, "p_execution_id": execution_id,
    }))
    return {"execution": AgentExecutionCoordinator.public_summary(row or {})}


@router.post("/executions/{execution_id}/retry")
def retry_execution(execution_id: str,
                    current_user: CurrentUser = Depends(require_authenticated),
                    chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    context = _context(chat)
    repo = _repository(chat)
    before = _safe_call(lambda: repo.get_execution(organization_id, execution_id))
    if not before or before.get("actor_user_id") != actor_id:
        raise HTTPException(status_code=404, detail="Action history was not found.")
    row = _safe_call(lambda: repo.rpc("retry_agent_action_execution", {
        "p_organization_id": organization_id, "p_actor_id": actor_id, "p_execution_id": execution_id,
    }))
    saved = _safe_call(lambda: repo.get_execution(organization_id, execution_id)) if row else None
    summary = _run_saved_execution(chat, context, saved) if saved and saved.get("status") == "queued" else AgentExecutionCoordinator.public_summary(row or {})
    return {"execution": summary}


@router.post("/executions/{execution_id}/resume")
def resume_execution(execution_id: str,
                     current_user: CurrentUser = Depends(require_authenticated),
                     chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    context = _context(chat)
    execution = _safe_call(lambda: _repository(chat).get_execution(organization_id, execution_id))
    if not execution or execution.get("actor_user_id") != actor_id:
        raise HTTPException(status_code=404, detail="Action history was not found.")
    if execution.get("status") not in {"queued", "running"}:
        raise HTTPException(status_code=409, detail="This action is no longer waiting to continue.")
    return {"execution": _run_saved_execution(chat, context, execution)}


def _workflow_coordinator(chat: ChatService):
    if (os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() != "true"
            or os.getenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "false").strip().lower() != "true"):
        raise HTTPException(status_code=503, detail="Saved workflow runs are not activated in this environment.")
    coordinator = getattr(_runtime(chat), "workflow_coordinator", None)
    if coordinator is None:
        raise HTTPException(status_code=503, detail="Durable workflow storage is unavailable. No workflow was started.")
    return coordinator


def _workflow_public(row: dict[str, Any]) -> dict[str, Any]:
    hidden = {"organization_id", "requester_user_id", "lease_token", "cancel_requested", "pause_requested",
              "plan_hash", "idempotency_key", "request_text"}
    return {key: value for key, value in row.items() if key not in hidden}


def _workflow_steps_public(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hidden = {"organization_id", "workflow_id", "action_execution_ids", "input_bindings"}
    return [{key: value for key, value in row.items() if key not in hidden} for row in rows]


def _workflow_detail(chat: ChatService, context: Any, role: str, workflow_id: str) -> dict[str, Any]:
    coordinator = _workflow_coordinator(chat)
    try:
        data = coordinator.get(context, workflow_id)
        events = coordinator.repository.workflow_events(context.organization_id, workflow_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Workflow history was not found.") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Workflow history is temporarily unavailable.") from exc
    workflow = data["workflow"]
    if workflow.get("requester_user_id") != context.user_id and role != "admin":
        raise HTTPException(status_code=404, detail="Workflow history was not found.")
    safe_steps = _workflow_steps_public(data["steps"])
    safe_events = [{key: value for key, value in event.items()
                    if key not in {"organization_id", "workflow_id", "step_id", "actor_user_id"}}
                   for event in events]
    return {"workflow": _workflow_public(workflow), "steps": safe_steps, "events": safe_events}


@router.post("/workflows/preview")
def preview_workflow(payload: WorkflowPreviewInput,
                     current_user: CurrentUser = Depends(require_authenticated),
                     chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    _require_chat_member(current_user)
    context = _context(chat)
    runtime = _runtime(chat)
    planner = getattr(runtime, "workflow_planner", None) or WorkflowPlanner(runtime.registry)
    action_coordinator = getattr(runtime, "execution_coordinator", None)
    repository = getattr(action_coordinator, "repository", None)
    plan = planner.preview(payload.instruction, context, runtime.policy, policy_repository=repository)
    return {"plan": plan.model_dump(mode="json"), "executed": False}


@router.post("/workflows")
def start_workflow(payload: WorkflowStartInput,
                   current_user: CurrentUser = Depends(require_authenticated),
                   chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    _require_chat_member(current_user)
    context = _context(chat)
    runtime = _runtime(chat)
    coordinator = _workflow_coordinator(chat)
    plan = coordinator.planner.preview(payload.instruction, context, runtime.policy, policy_repository=coordinator.repository)
    if not plan.can_start:
        return {"workflow": None, "plan": plan.model_dump(mode="json"), "executed": False}
    try:
        result = coordinator.start(plan=plan, context=context, idempotency_key=payload.idempotency_key)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="The workflow is no longer ready to run. Preview it again.") from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="The workflow could not be safely started. Check workflow history before retrying.") from exc
    return {"workflow": _workflow_public(result["workflow"]),
            "steps": _workflow_steps_public(result["steps"]), "executed": True}


@router.get("/workflows")
def list_workflows(limit: int = Query(default=20, ge=1, le=50),
                   current_user: CurrentUser = Depends(require_authenticated),
                   chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, role = _require_chat_member(current_user)
    repo = _workflow_coordinator(chat).repository
    rows = _safe_call(lambda: repo.list_rows("agent_workflows", organization_id, limit=limit))
    visible = [row for row in rows if row.get("requester_user_id") == actor_id or role == "admin"]
    return {"workflows": [
        _workflow_public(row) | {
            "can_resume": row.get("requester_user_id") == actor_id and row.get("status") in {"queued", "paused", "awaiting_approval"},
            "can_cancel": row.get("requester_user_id") == actor_id and row.get("status") in {"queued", "paused", "awaiting_approval", "running"},
            "can_pause": row.get("requester_user_id") == actor_id and row.get("status") in {"queued", "running"},
            "can_retry": row.get("requester_user_id") == actor_id and row.get("status") in {"failed", "partially_completed"},
            "steps": _workflow_steps_public(_safe_call(lambda: repo.workflow_steps(organization_id, str(row.get("id")))))
                if row.get("requester_user_id") == actor_id else [],
        } for row in visible
    ]}


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str,
                 current_user: CurrentUser = Depends(require_authenticated),
                 chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    _, _, role = _require_chat_member(current_user)
    return _workflow_detail(chat, _context(chat), role, workflow_id)


@router.post("/workflows/{workflow_id}/resume")
def resume_workflow(workflow_id: str,
                    current_user: CurrentUser = Depends(require_authenticated),
                    chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    _require_chat_member(current_user)
    context = _context(chat)
    coordinator = _workflow_coordinator(chat)
    try:
        result = coordinator.run(context=context, workflow_id=workflow_id)
        return {"workflow": _workflow_public(result["workflow"]),
                "steps": _workflow_steps_public(result["steps"])}
    except Exception as exc:
        raise HTTPException(status_code=409, detail="This workflow cannot continue in its current state. Refresh its progress.") from exc


@router.post("/workflows/continue")
def continue_referenced_workflow(payload: WorkflowPreviewInput,
                                 current_user: CurrentUser = Depends(require_authenticated),
                                 chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    """Continue a unique requester-owned workflow without creating another run."""
    _require_chat_member(current_user)
    if not is_workflow_continuation_reference(payload.instruction):
        raise HTTPException(status_code=422, detail="Please name the saved workflow you want to continue.")
    context = _context(chat)
    coordinator = _workflow_coordinator(chat)
    try:
        recent = coordinator.repository.list_rows("agent_workflows", context.organization_id, limit=100)
        saved = unique_resumable_workflow(recent, context.user_id)
    except LookupError:
        return {"executed": False,
                "clarification_question": "There is no saved workflow waiting to continue. Review workflow history or describe a new request."}
    except ValueError:
        return {"executed": False,
                "clarification_question": "More than one saved workflow can continue. Choose one from your workflow history."}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Workflow history is temporarily unavailable. No new workflow was created.") from exc
    try:
        result = coordinator.run(context=context, workflow_id=str(saved["id"]))
    except Exception as exc:
        raise HTTPException(status_code=409, detail="The saved workflow could not continue. Refresh its status before trying again.") from exc
    return {"executed": True, "workflow": _workflow_public(result["workflow"]),
            "steps": _workflow_steps_public(result["steps"]), "reused_existing_workflow": True}


@router.post("/workflows/{workflow_id}/pause")
def pause_workflow(workflow_id: str,
                   current_user: CurrentUser = Depends(require_authenticated),
                   chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    row = _safe_call(lambda: _workflow_coordinator(chat).repository.rpc("request_agent_workflow_pause", {
        "p_organization_id": organization_id, "p_actor_id": actor_id, "p_workflow_id": workflow_id,
    }))
    return {"workflow": _workflow_public(row or {})}


@router.post("/workflows/{workflow_id}/cancel")
def cancel_workflow(workflow_id: str,
                    current_user: CurrentUser = Depends(require_authenticated),
                    chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    row = _safe_call(lambda: _workflow_coordinator(chat).repository.rpc("cancel_agent_workflow", {
        "p_organization_id": organization_id, "p_actor_id": actor_id, "p_workflow_id": workflow_id,
    }))
    return {"workflow": _workflow_public(row or {})}


@router.post("/workflows/{workflow_id}/retry")
def retry_workflow(workflow_id: str,
                   current_user: CurrentUser = Depends(require_authenticated),
                   chat: ChatService = Depends(get_chat_service)) -> dict[str, Any]:
    organization_id, actor_id, _ = _require_chat_member(current_user)
    context = _context(chat)
    coordinator = _workflow_coordinator(chat)
    _safe_call(lambda: coordinator.repository.rpc("retry_agent_workflow", {
        "p_organization_id": organization_id, "p_actor_id": actor_id, "p_workflow_id": workflow_id,
    }))
    try:
        result = coordinator.run(context=context, workflow_id=workflow_id)
        return {"workflow": _workflow_public(result["workflow"]),
                "steps": _workflow_steps_public(result["steps"])}
    except Exception as exc:
        raise HTTPException(status_code=409, detail="Eligible steps could not be retried. Refresh workflow history.") from exc


@router.get("/automation/status")
def automation_status(current_user: CurrentUser = Depends(require_authenticated),
                      chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    repo = _automation_repository(chat)
    def get_status():
        settings = repo.get_settings(context.organization_id)
        ledger_enabled = os.getenv("AGENT_PROVIDER_BUDGET_LEDGER_ENABLED", "false").strip().lower() == "true"
        requests_reserved_today = None
        if ledger_enabled:
            zone_name = str((settings or {}).get("timezone_name") or "Asia/Kolkata")
            today = datetime.now(ZoneInfo(zone_name)).date().isoformat()
            requests_reserved_today = repo.provider_requests_reserved(context.organization_id, today)
        return {
            "global_state": repo.get_global_state(),
            "settings": settings,
            "jobs": repo.list_organization("agent_automation_jobs", context.organization_id, limit=100),
            "worker_enabled": os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() == "true",
            "action_persistence_enabled": os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() == "true",
            "workflow_persistence_enabled": os.getenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "false").strip().lower() == "true",
            "provider_budget_ledger_enabled": ledger_enabled,
            "provider_requests_reserved_today": requests_reserved_today,
            "can_manage": context.role == "admin",
            "can_manage_global": bool(
                os.getenv("AGENT_AUTOMATION_GLOBAL_CONTROL_ENABLED", "false").strip().lower() == "true"
                and context.user_id in {item.strip() for item in os.getenv("AGENT_AUTOMATION_GLOBAL_ADMIN_USER_IDS", "").split(",") if item.strip()}
            ),
        }
    return _automation_error(get_status)


@router.get("/automation/history")
def automation_history(limit: int = Query(default=50, ge=1, le=100),
                       current_user: CurrentUser = Depends(require_authenticated),
                       chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    repo = _automation_repository(chat)
    return _automation_error(lambda: {
        "runs": repo.list_organization("agent_automation_job_runs", context.organization_id, limit=limit),
        "history": repo.list_organization("agent_automation_history", context.organization_id, limit=limit),
    })


@router.put("/automation/settings")
def save_automation_settings(payload: AutomationSettingsInput,
                             current_user: CurrentUser = Depends(require_authenticated),
                             chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    _automation_admin(context)
    try:
        ZoneInfo(payload.timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Choose a valid time zone.") from exc
    repo = _automation_repository(chat)
    saved = _automation_error(lambda: repo.save_settings(context.organization_id, context.user_id, payload))
    if not saved:
        raise HTTPException(status_code=503, detail="Automation settings could not be confirmed.")
    return {"settings": saved, "worker_enabled": os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() == "true"}


def _normalized_automation_job(payload: AutomationJobInput, settings: dict[str, Any] | None,
                               job_id: str | None = None) -> AutomationJobInput:
    if payload.workflow_template not in SUPPORTED_AUTOMATION_WORKFLOW_TEMPLATES:
        raise HTTPException(status_code=422, detail="Choose a supported, typed workflow template.")
    data = payload.model_dump()
    if job_id:
        if payload.job_id not in {None, job_id}:
            raise HTTPException(status_code=422, detail="The job identifier does not match the route.")
        data["job_id"] = job_id
    if payload.trigger_type == "event":
        # Keep the API contract aligned with the approved event vocabulary in
        # migration 25. These are internal tenant-scoped domain events; each
        # resulting workflow still passes the action policy engine and worker
        # gates before any handler can run.
        allowed = {
            "opportunity.intake_created", "opportunity.intake_linked",
            "discovery.completed", "discovery.failed",
            "opportunity.qualified", "opportunity.qualification_changed",
            "opportunity.assigned", "opportunity.reassigned",
            "communication.reply_recorded", "follow_up.created", "follow_up.due",
            "follow_up.status_changed", "proposal.created", "proposal.review_requested",
            "proposal.review_decided", "deal.updated", "workflow.completed",
        }
        if payload.event_type not in allowed:
            raise HTTPException(status_code=422, detail="Choose a supported workflow event.")
        data["next_run_at"] = None
    else:
        schedule = dict(payload.schedule_config)
        schedule["is_enabled"] = True
        schedule.setdefault("timezone", (settings or {}).get("timezone_name", "Asia/Kolkata"))
        try:
            from ..scheduler import build_trigger_for_schedule, calculate_next_run_time
            build_trigger_for_schedule(schedule)
            next_run = calculate_next_run_time(schedule)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="The schedule configuration is invalid.") from exc
        data["schedule_config"] = schedule
        data["event_type"] = None
        data["next_run_at"] = next_run if payload.enabled else None
    return AutomationJobInput.model_validate(data)


@router.post("/automation/jobs", status_code=status.HTTP_201_CREATED)
def create_automation_job(payload: AutomationJobInput,
                          current_user: CurrentUser = Depends(require_authenticated),
                          chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    _automation_admin(context)
    repo = _automation_repository(chat)
    normalized = _normalized_automation_job(payload, repo.get_settings(context.organization_id))
    saved = _automation_error(lambda: repo.save_job(context.organization_id, context.user_id, normalized))
    if not saved:
        raise HTTPException(status_code=503, detail="The automation job could not be confirmed.")
    global_state = repo.get_global_state() or {}
    return {"job": saved, "execution_enabled": bool(
        os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() == "true"
        and global_state.get("engine_enabled") and not global_state.get("emergency_stopped"))}


@router.put("/automation/jobs/{job_id}")
def update_automation_job(job_id: str, payload: AutomationJobInput,
                          current_user: CurrentUser = Depends(require_authenticated),
                          chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    _automation_admin(context)
    repo = _automation_repository(chat)
    existing = repo.get_job(context.organization_id, job_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Automation job was not found.")
    if existing.get("created_by") != context.user_id:
        raise HTTPException(status_code=403, detail="Only the Admin who created this job can change it.")
    normalized = _normalized_automation_job(payload, repo.get_settings(context.organization_id), job_id)
    saved = _automation_error(lambda: repo.save_job(context.organization_id, context.user_id, normalized))
    if not saved:
        raise HTTPException(status_code=503, detail="The automation job could not be confirmed.")
    return {"job": saved}


@router.post("/automation/jobs/{job_id}/run")
def run_automation_job_now(job_id: str, payload: AutomationRunInput,
                           current_user: CurrentUser = Depends(require_authenticated),
                           chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    _automation_admin(context)
    repo = _automation_repository(chat)
    result = _automation_error(lambda: repo.rpc("enqueue_manual_agent_automation_job", {
        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
        "p_job_id": job_id, "p_idempotency_key": payload.idempotency_key,
    }))
    if not result:
        raise HTTPException(status_code=503, detail="The run request could not be confirmed.")
    return {"run": result, "worker_enabled": os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() == "true"}


@router.post("/automation/jobs/{job_id}/{operation}")
def change_automation_job_state(job_id: str, operation: str, payload: AutomationStateInput,
                                current_user: CurrentUser = Depends(require_authenticated),
                                chat: ChatService = Depends(get_chat_service)):
    if operation not in {"enable", "pause", "resume", "disable"}:
        raise HTTPException(status_code=404, detail="Automation operation was not found.")
    context = _context(chat)
    _automation_admin(context)
    repo = _automation_repository(chat)
    job = repo.get_job(context.organization_id, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Automation job was not found.")
    if job.get("created_by") != context.user_id:
        raise HTTPException(status_code=403, detail="Only the Admin who created this job can change it.")
    next_run = None
    if operation in {"enable", "resume"} and job.get("trigger_type") == "schedule":
        schedule = dict(job.get("schedule_config") or {})
        schedule["is_enabled"] = True
        schedule.setdefault("timezone", "Asia/Kolkata")
        try:
            from ..scheduler import calculate_next_run_time
            next_run = calculate_next_run_time(schedule)
        except Exception as exc:
            raise HTTPException(status_code=409, detail="The saved schedule needs correction before it can run.") from exc
    saved = _automation_error(lambda: repo.rpc("set_agent_automation_job_state", {
        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
        "p_job_id": job_id, "p_expected_version": payload.expected_version,
        "p_operation": operation, "p_next_run_at": next_run.isoformat() if next_run else None,
        "p_idempotency_key": payload.idempotency_key,
    }))
    if not saved:
        raise HTTPException(status_code=503, detail="The automation state change could not be confirmed.")
    return {"job": saved, "worker_enabled": os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() == "true"}


@router.post("/automation/runs/{run_id}/cancel")
def cancel_automation_run(run_id: str, payload: AutomationCancelInput,
                          current_user: CurrentUser = Depends(require_authenticated),
                          chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    _automation_admin(context)
    repo = _automation_repository(chat)
    result = _automation_error(lambda: repo.rpc("cancel_agent_automation_run", {
        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
        "p_run_id": run_id, "p_expected_status": payload.expected_status,
        "p_idempotency_key": payload.idempotency_key,
    }))
    if not result:
        raise HTTPException(status_code=503, detail="The cancellation could not be confirmed.")
    return {"run": result}


@router.put("/automation/global-state")
def change_automation_global_state(payload: AutomationGlobalStateInput,
                                   current_user: CurrentUser = Depends(require_authenticated),
                                   chat: ChatService = Depends(get_chat_service)):
    context = _context(chat)
    configured_admins = {item.strip() for item in os.getenv("AGENT_AUTOMATION_GLOBAL_ADMIN_USER_IDS", "").split(",") if item.strip()}
    if os.getenv("AGENT_AUTOMATION_GLOBAL_CONTROL_ENABLED", "false").strip().lower() != "true" or context.user_id not in configured_admins:
        raise HTTPException(status_code=403, detail="Global automation control is not enabled for this account.")
    repo = _automation_repository(chat)
    saved = _automation_error(lambda: repo.rpc("set_agent_automation_global_state", {
        "p_actor_id": context.user_id, "p_engine_enabled": payload.engine_enabled,
        "p_emergency_stopped": payload.emergency_stopped, "p_stop_reason": payload.stop_reason,
    }))
    if not saved:
        raise HTTPException(status_code=503, detail="The global automation state change could not be confirmed.")
    return {"global_state": saved}
