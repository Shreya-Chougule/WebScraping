"""Tenant-bound persistence and execution coordination for registered agent actions.

This adapter uses only the application service client and the Batch B RPCs. It
never accepts tenant or actor identity from model-generated action arguments.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..business_ops.context import TrustedBusinessContext
from .models import ActionCategory, ActionPlanStep, AgentActionPlan, PlanStatus, StepStatus
from .policy import AgentActionPolicy
from .policy import is_standing_automatic_action
from .registry import AgentActionRegistry, UnknownActionError
from .runtime import AgentActionExecutor, AgentTurn


class AgentPersistenceError(RuntimeError):
    """Persistence failed; public responses must use a sanitized message."""


class AgentActionPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str = Field(min_length=3, max_length=120)
    enabled: bool = True
    execution_mode: str = Field(pattern="^(automatic|approval_required|disabled)$")
    allowed_roles: list[str] = Field(min_length=1, max_length=4)
    approver_roles: list[str] = Field(default_factory=list, max_length=2)
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=200)


class AgentAutomationPolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_id: str = Field(min_length=2, max_length=80)
    enabled: bool = False
    permitted_actions: list[str] = Field(default_factory=list, max_length=2)
    configuration: dict[str, Any] = Field(default_factory=dict)
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=200)


class ApprovalDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approved|rejected)$")
    reason: str | None = Field(default=None, max_length=500)


class AgentCommandInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field(min_length=1, max_length=4000)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=200)


def _result_data(result: Any) -> Any:
    if getattr(result, "error", None):
        raise AgentPersistenceError("agent_persistence_unavailable")
    return getattr(result, "data", None)


def _one(data: Any) -> dict[str, Any] | None:
    if isinstance(data, list):
        data = data[0] if data else None
    return data if isinstance(data, dict) else None


class AgentExecutionRepository:
    """Narrow repository for approved RPCs and tenant-filtered reads."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def rpc(self, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        try:
            return _one(_result_data(self._client.rpc(name, payload).execute()))
        except AgentPersistenceError:
            raise
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def list_rows(self, table: str, organization_id: str, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if table not in {"agent_action_executions", "agent_action_approvals", "agent_action_execution_events",
                         "organization_agent_action_policies", "organization_agent_action_policy_history",
                         "organization_agent_automation_policies", "organization_agent_automation_policy_history",
                         "agent_workflows", "agent_workflow_steps", "agent_workflow_events",
                         "agent_automation_global_state", "agent_automation_global_history",
                         "agent_automation_organization_settings", "agent_automation_jobs",
                         "agent_automation_events", "agent_automation_job_runs", "agent_automation_history"}:
            raise AgentPersistenceError("agent_resource_unavailable")
        try:
            query = self._client.table(table).select("*").eq("organization_id", organization_id)
            if status is not None:
                query = query.eq("status", status)
            order_column = "updated_at" if table in {
                "organization_agent_action_policies", "organization_agent_automation_policies", "agent_workflows"
            } else "created_at"
            data = _result_data(query.order(order_column, desc=True).limit(max(1, min(limit, 100))).execute())
            return [row for row in data or [] if isinstance(row, dict)]
        except AgentPersistenceError:
            raise
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def get_execution(self, organization_id: str, execution_id: str) -> dict[str, Any] | None:
        try:
            result = self._client.table("agent_action_executions").select("*").eq(
                "organization_id", organization_id
            ).eq("id", execution_id).limit(1).execute()
            return _one(_result_data(result))
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def get_execution_by_key(self, organization_id: str, actor_id: str, idempotency_key: str) -> dict[str, Any] | None:
        try:
            result = self._client.table("agent_action_executions").select("*").eq(
                "organization_id", organization_id
            ).eq("actor_user_id", actor_id).eq("idempotency_key", idempotency_key).limit(1).execute()
            return _one(_result_data(result))
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def get_workflow(self, organization_id: str, workflow_id: str) -> dict[str, Any] | None:
        try:
            result = self._client.table("agent_workflows").select("*").eq(
                "organization_id", organization_id
            ).eq("id", workflow_id).limit(1).execute()
            return _one(_result_data(result))
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def workflow_steps(self, organization_id: str, workflow_id: str) -> list[dict[str, Any]]:
        try:
            result = self._client.table("agent_workflow_steps").select("*").eq(
                "organization_id", organization_id
            ).eq("workflow_id", workflow_id).order("ordinal").limit(12).execute()
            data = _result_data(result)
            return [row for row in data or [] if isinstance(row, dict)]
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def workflow_events(self, organization_id: str, workflow_id: str) -> list[dict[str, Any]]:
        try:
            result = self._client.table("agent_workflow_events").select("*").eq(
                "organization_id", organization_id
            ).eq("workflow_id", workflow_id).order("created_at").limit(100).execute()
            data = _result_data(result)
            return [row for row in data or [] if isinstance(row, dict)]
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def get_policy(self, organization_id: str, action_id: str) -> dict[str, Any] | None:
        try:
            result = self._client.table("organization_agent_action_policies").select("*").eq(
                "organization_id", organization_id
            ).eq("action_id", action_id).limit(1).execute()
            return _one(_result_data(result))
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc

    def list_events(self, organization_id: str, execution_id: str) -> list[dict[str, Any]]:
        try:
            result = self._client.table("agent_action_execution_events").select("*").eq(
                "organization_id", organization_id
            ).eq("execution_id", execution_id).order("created_at").limit(100).execute()
            data = _result_data(result)
            return [row for row in data or [] if isinstance(row, dict)]
        except Exception as exc:
            raise AgentPersistenceError("agent_persistence_unavailable") from exc


class AgentExecutionCoordinator:
    """Durably runs registered reads and narrowly approved internal handlers."""

    def __init__(self, repository: AgentExecutionRepository, registry: AgentActionRegistry,
                 policy: AgentActionPolicy, executor: AgentActionExecutor) -> None:
        self.repository = repository
        self.registry = registry
        self.policy = policy
        self.executor = executor
        self.logger = logging.getLogger("scrapescout.agent.execution")

    @staticmethod
    def _updated_plan(plan: AgentActionPlan, step: ActionPlanStep, status: StepStatus,
                      execution: dict[str, Any], reason: str | None = None) -> AgentActionPlan:
        policy = step.policy
        if reason:
            from .models import PolicyDecision, PolicyStatus
            policy = PolicyDecision(status=PolicyStatus.MISSING_DEPENDENCY,
                reason_code=reason, explanation="This action could not be completed. Review the execution details.", allowed=False)
        updated_step = step.model_copy(update={
            "status": status, "policy": policy,
            "execution_result": {"execution_id": execution.get("id"), "status": execution.get("status")},
        })
        plan_status = {
            StepStatus.PROPOSED: PlanStatus.PROPOSED,
            StepStatus.COMPLETED: PlanStatus.COMPLETED,
            StepStatus.APPROVAL_REQUIRED: PlanStatus.APPROVAL_REQUIRED,
            StepStatus.FAILED: PlanStatus.FAILED,
            StepStatus.UNAVAILABLE: PlanStatus.UNAVAILABLE,
        }[status]
        return plan.model_copy(update={"steps": (updated_step,), "status": plan_status})

    def execute_step(self, *, plan: AgentActionPlan, step: ActionPlanStep,
                     context: TrustedBusinessContext, idempotency_key: str | None) -> AgentTurn:
        try:
            definition = self.registry.resolve(step.action_id)
        except UnknownActionError:
            return AgentTurn(plan=plan, message="I can’t perform that action because it isn’t available.")
        if not definition.available or definition.handler is None:
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
            return AgentTurn(plan=updated, message="I can identify the request, but that action isn’t available yet.")
        is_read = definition.category == ActionCategory.READ_ONLY_RETRIEVAL
        standing_automatic = False
        approved_internal_handler = (
            definition.approval_execution_enabled
            and not definition.external_side_effect
            and definition.category in {
                ActionCategory.INTERNAL_RECORD_CREATION,
                ActionCategory.INTERNAL_RECORD_MODIFICATION,
                ActionCategory.WORKFLOW_EXECUTION,
                ActionCategory.SENSITIVE_COMMERCIAL,
                ActionCategory.AUTOMATION_CONFIGURATION,
            }
        )
        if definition.external_side_effect or (not is_read and not approved_internal_handler):
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
            return AgentTurn(plan=updated, message="That action is not enabled for execution. No changes were made.")

        policy_row = self.repository.get_policy(context.organization_id, definition.action_id)
        if policy_row:
            if not policy_row.get("enabled") or context.role not in policy_row.get("allowed_roles", []):
                updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
                return AgentTurn(plan=updated, message="Your organization policy doesn’t allow this action.")
            mode = policy_row.get("execution_mode")
            approver_roles = policy_row.get("approver_roles") or []
            if mode == "disabled":
                updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
                return AgentTurn(plan=updated, message="This action is disabled by your organization’s policy.")
            if mode == "automatic" and not is_read:
                standing_automatic = bool(
                    context.role in policy_row.get("allowed_roles", [])
                    and not approver_roles
                    and is_standing_automatic_action(definition, role=context.role)
                )
                if not standing_automatic:
                    updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
                    return AgentTurn(plan=updated, message="This action is not eligible for automatic execution under the saved policy.")
        else:
            # Only bounded, tenant-scoped, non-commercial read handlers have
            # safe defaults. Proposal, pricing, negotiation, and aggregate
            # business-finance reads require an explicit organization policy.
            if definition.action_id not in {
                "opportunities.search", "analytics.activity_summary",
                "deals.read", "deals.history",
            }:
                updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
                return AgentTurn(plan=updated, message="An administrator must configure this action before it can run.")
            mode, approver_roles = "automatic", []
        requires_approval = mode == "approval_required"
        if mode not in {"automatic", "approval_required"} or (mode == "automatic" and not is_read and not standing_automatic):
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
            return AgentTurn(plan=updated, message="This action’s execution policy is not valid. No changes were made.")
        if not is_read and mode != "approval_required" and not standing_automatic:
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
            return AgentTurn(plan=updated, message="This change must use the organization’s approval workflow.")
        if requires_approval and not approver_roles:
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
            return AgentTurn(plan=updated, message="An administrator must configure who can approve this action.")

        policy_decision = self.policy.evaluate(
            action_id=definition.action_id, context=context, arguments=step.arguments,
            confirmed=requires_approval,
            standing_policy_approved=standing_automatic,
        )
        if not policy_decision.allowed:
            updated = step.model_copy(update={
                "status": StepStatus.UNAVAILABLE, "policy": policy_decision,
                "execution_result": {"status": "not_executed", "reason_code": policy_decision.reason_code},
            })
            plan = plan.model_copy(update={"steps": (updated,), "status": PlanStatus.UNAVAILABLE})
            return AgentTurn(plan=plan, message=policy_decision.explanation)

        try:
            validated = definition.input_model.model_validate(step.arguments)
        except Exception:
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {})
            return AgentTurn(plan=updated, message="I need a little more information before I can run that request.")
        arguments = validated.model_dump(mode="json")
        if definition.idempotency_required and not idempotency_key:
            updated = self._updated_plan(plan, step, StepStatus.UNAVAILABLE, {}, "idempotency_key_required")
            return AgentTurn(plan=updated, message="I couldn’t safely start this action because its request identifier is missing.")
        key = idempotency_key or str(uuid.uuid4())
        request_hash = hashlib.sha256(json.dumps(
            {"action_id": definition.action_id, "arguments": arguments},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        consequence = self._expected_consequence(definition.action_id, arguments)
        affected_records = self._affected_records(arguments)
        try:
            execution = self.repository.rpc("create_agent_action_execution", {
                "p_organization_id": context.organization_id,
                "p_actor_id": context.user_id,
                "p_action_id": definition.action_id,
                "p_action_category": definition.category.value,
                "p_external_side_effect": False,
                "p_idempotency_key": key,
                "p_request_hash": request_hash,
                "p_arguments": arguments,
                "p_requires_approval": requires_approval,
                "p_affected_records": affected_records,
                "p_expected_consequences": consequence,
                "p_expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
            })
        except AgentPersistenceError:
            self.logger.warning("Agent execution request persistence failed")
            updated = self._updated_plan(plan, step, StepStatus.FAILED, {}, "agent_persistence_unavailable")
            return AgentTurn(plan=updated, message="I couldn’t safely start that action because its request couldn’t be saved.")
        if not execution:
            updated = self._updated_plan(plan, step, StepStatus.FAILED, {}, "agent_persistence_unavailable")
            return AgentTurn(plan=updated, message="I couldn’t confirm that the action was saved.")
        if execution.get("status") == "awaiting_approval":
            updated = self._updated_plan(plan, step, StepStatus.APPROVAL_REQUIRED, execution)
            return AgentTurn(plan=updated, message="I’ve sent this request for approval. It won’t run until an authorized reviewer approves it.", execution=self.public_summary(execution))
        if execution.get("status") in {"completed", "failed", "cancelled"}:
            return self._turn_from_record(plan, step, execution, context.organization_id)
        return self.run_queued(context=context, execution=execution, plan=plan, step=step)

    @staticmethod
    def public_summary(execution: dict[str, Any]) -> dict[str, Any]:
        summary = {key: execution.get(key) for key in ("id", "action_id", "status", "created_at", "updated_at", "error_code", "error_message") if execution.get(key) is not None}
        # An export action may expose only the existing authenticated download
        # route. Never include its project rows or arbitrary handler output.
        if execution.get("action_id") == "exports.projects" and execution.get("status") == "completed":
            result = execution.get("result") if isinstance(execution.get("result"), dict) else {}
            items = result.get("items") if isinstance(result.get("items"), list) else []
            first = items[0] if items and isinstance(items[0], dict) else {}
            details = first.get("details") if isinstance(first.get("details"), dict) else {}
            path = details.get("download_path")
            if isinstance(path, str) and path.startswith("/projects/export?") and not path.startswith("//"):
                summary["download_path"] = path[:1200]
                summary["download_format"] = "excel" if "format=excel" in path else "csv"
        return summary

    @staticmethod
    def _expected_consequence(action_id: str, arguments: dict[str, Any]) -> str:
        if action_id == "discovery.run":
            return ("Request at most the configured public Truelancer pages through ScraperAPI, then save every "
                    "valid listing to this organization's private intake. Technology and budget filters affect "
                    "the result summary only. No listing is published, qualified, assigned, or messaged.")
        if action_id == "automation.schedule":
            frequency = str(arguments.get("frequency") or "daily")
            when = str(arguments.get("time_of_day") or "unspecified local time")
            return f"Save one organization-scoped {frequency} internal workflow at {when} in a disabled state for Admin review. This does not start a worker or enable external actions."
        if action_id == "automation.propose_config":
            return "Update only the supplied organization automation budget, timezone, or quiet-hours fields through the version-checked settings RPC. Worker, marketplace, and external communication gates remain unchanged."
        if action_id in {"automation.pause", "automation.resume"}:
            scope = "organization automation" if arguments.get("scope") == "organization" else "one uniquely identified saved workflow"
            state = "pause" if action_id.endswith("pause") else "resume"
            return f"{state.capitalize()} {scope} in the saved organization configuration with version and idempotency checks. This does not change the server worker gate."
        if action_id == "intakes.submit":
            return "Save one user-supplied listing to organization-private intake for review. It will not be published, qualified, assigned, or sent externally."
        if action_id in {"qualification.evaluate", "qualification.evaluate_batch"}:
            count = len(arguments.get("association_references") or []) or 1
            return f"Evaluate at most {count} organization opportunities against the active qualification rubric and atomically save each result with qualification history."
        if action_id in {"assignments.create", "assignments.reassign"}:
            return "Change the responsible owner of one approved opportunity using the existing atomic assignment transition and preserve assignment history. No external communication will be sent."
        if action_id == "assignments.auto_assign_qualified":
            count = len(arguments.get("association_references") or ())
            return f"Assign at most {count} explicitly selected, open, qualified opportunities using the approved round-robin policy. Existing owners remain unchanged; each assignment is recorded by the assignment service."
        if action_id.startswith("assignments.collaborator_"):
            return "Add or remove one authorized team collaborator. The responsible owner will not change, and the assignment service will preserve its audit event."
        if action_id == "communications.prepare_outreach":
            return "Save one organization-scoped manual-review outreach draft. The channel is forced to manual handling; no email or platform message will be sent."
        if action_id == "communications.prepare_reply":
            return "Save one organization-scoped manual-review reply draft. No external message will be sent."
        if action_id == "communications.record_reply":
            return "Record one manually received client reply in its authorized conversation and apply any opt-out or decline stop condition. No reply will be sent."
        if action_id == "follow_ups.schedule":
            return "Create one manual-review follow-up task linked to a confirmed outbound conversation. Unattended execution remains disabled."
        if action_id == "follow_ups.cancel":
            return "Cancel one authorized pending follow-up and preserve its lifecycle history."
        if action_id == "follow_ups.update":
            return "Edit one unapproved manual follow-up under the saved organization policy, with stale-version detection and an immutable history event. No message will be sent."
        if action_id == "reminders.create":
            return "Create one private internal reminder for the authenticated user. It will not be sent externally."
        if action_id == "reminders.acknowledge":
            return "Mark one reminder assigned to the authenticated user as acknowledged."
        if action_id == "escalations.create":
            return "Create one internal escalation for human review. It will not contact a client or automatically change a commercial decision."
        if action_id.startswith("escalations."):
            return "Update one authorized internal escalation and preserve the service audit history."
        if action_id == "deals.close":
            outcome = str(arguments.get("outcome") or "Won/Lost")
            reason = str(arguments.get("reason") or "the supplied reason")[:300]
            return f"Explicitly close the authorized deal as {outcome} with the recorded reason: {reason}. The deal service will preserve its audit history; no client message will be sent."
        if action_id == "deals.reopen":
            stage = str(arguments.get("stage") or "an open pipeline stage")
            reason = str(arguments.get("reason") or "the supplied reason")[:300]
            return f"Reopen the authorized closed deal at {stage} with the recorded reason: {reason}, using the existing audited lifecycle. No external action will occur."
        if action_id == "proposals.create_draft":
            return "Create an internal proposal draft using only supplied scope, objectives, deliverables, and milestones. No pricing will be inferred and nothing will be shared externally."
        if action_id == "proposals.update_draft":
            return "Create a versioned internal revision of the authorized proposal using the supplied changes and revision reason. Nothing will be sent externally."
        if action_id == "proposals.submit_review":
            return "Submit the internal proposal for the existing human review workflow. This does not approve or send it to a client."
        if action_id == "proposals.approve":
            return "Record an authorized internal Admin approval for the proposal. It will not mark the proposal sent or close the deal."
        if action_id == "proposals.reject":
            return "Record the authorized internal proposal rejection and reason. It will not contact the client or close the deal."
        if action_id == "proposals.mark_ready":
            return "Mark the already approved proposal ready for a separately authorized sharing workflow. This does not send or publish it."
        if action_id == "pricing.save_draft":
            return "Save the supplied pricing lines as an internal draft through the atomic pricing operation. The amount will not be approved or sent."
        if action_id == "pricing.request_approval":
            return "Submit the saved proposal pricing for the existing independent human approval process. No price is approved or shared externally."
        if action_id == "negotiations.counteroffer_draft":
            return "Save the supplied company counteroffer as an internal-review draft based on an approved proposal price. No negotiation message will be sent."
        if action_id in {"negotiations.accept_counteroffer", "negotiations.reject_counteroffer"}:
            decision = "accept" if action_id.endswith("accept_counteroffer") else "reject"
            return f"Record the authorized independent pricing reviewer’s decision to {decision} the counteroffer with the supplied reason. No client message will be sent."
        return "Read organization records allowed by the current role and organization policy."

    @staticmethod
    def _affected_records(arguments: dict[str, Any]) -> list[dict[str, str]]:
        identifiers: list[tuple[str, str]] = []
        for key in ("opportunity_reference",):
            value = arguments.get(key)
            if isinstance(value, str) and value:
                identifiers.append(("opportunity_association", value[:200]))
        field_kinds = {
            "deal_reference": "business_deal",
            "proposal_reference": "business_proposal",
            "counteroffer_reference": "business_counteroffer",
            "negotiation_reference": "business_negotiation",
            "conversation_reference": "business_conversation",
            "follow_up_reference": "business_follow_up",
            "reminder_reference": "business_reminder",
            "escalation_reference": "business_escalation",
            "contact_reference": "business_contact",
            "employee_reference": "organization_member",
            "template_reference": "message_template",
            "job_id": "agent_automation_job",
        }
        for key, kind in field_kinds.items():
            value = arguments.get(key)
            if isinstance(value, str) and value:
                identifiers.append((kind, value[:200]))
        values = arguments.get("association_references")
        if isinstance(values, (list, tuple)):
            identifiers.extend(("opportunity_association", value[:200]) for value in values
                               if isinstance(value, str) and value)
        deduplicated = list(dict.fromkeys(identifiers))
        return [{"type": kind, "id": value} for kind, value in deduplicated[:10]]

    def _turn_from_record(self, plan: AgentActionPlan, step: ActionPlanStep, execution: dict[str, Any], organization_id: str) -> AgentTurn:
        state = execution.get("status")
        if state == "completed":
            output = execution.get("result") or {}
            try:
                definition = self.registry.resolve(str(execution.get("action_id") or step.action_id))
                typed_output = definition.output_model.model_validate(output)
                raw_rows = getattr(typed_output, "records", ()) or getattr(typed_output, "items", ())
                rows = [row.model_dump(mode="json") if hasattr(row, "model_dump") else dict(row)
                        for row in raw_rows if isinstance(row, dict) or hasattr(row, "model_dump")]
                if output.get("intent") == "opportunity_search":
                    for row in rows:
                        row.setdefault("organization_id", organization_id)
                safe_records = tuple(rows)
                message = getattr(typed_output, "message", None)
                if not message:
                    message = f"I found {len(safe_records)} matching record{'s' if len(safe_records) != 1 else ''}."
            except Exception:
                safe_records = ()
                message = "The action completed, but its result could not be displayed safely."
            updated = self._updated_plan(plan, step, StepStatus.COMPLETED, execution)
            intent = getattr(typed_output, "intent", None) if "typed_output" in locals() else None
            return AgentTurn(plan=updated, message=message, intent=str(intent) if intent else None,
                             records=safe_records, execution=self.public_summary(execution))
        if state in {"queued", "running", "pending", "awaiting_approval"}:
            updated = self._updated_plan(plan, step,
                StepStatus.APPROVAL_REQUIRED if state == "awaiting_approval" else StepStatus.PROPOSED,
                execution)
            message = ("This request is waiting for approval." if state == "awaiting_approval"
                       else str(execution.get("error_message") or "This request is still in progress. Check its status before trying again."))
            return AgentTurn(plan=updated, message=message, execution=self.public_summary(execution))
        status = StepStatus.FAILED if state == "failed" else StepStatus.UNAVAILABLE
        code = str(execution.get("error_code") or "action_not_completed")
        updated = self._updated_plan(plan, step, status, execution, code)
        return AgentTurn(plan=updated, message=str(execution.get("error_message") or "The action didn’t complete. You can review its status or try again if it is safe."), execution=self.public_summary(execution))

    def run_queued(self, *, context: TrustedBusinessContext, execution: dict[str, Any],
                   plan: AgentActionPlan, step: ActionPlanStep) -> AgentTurn:
        claimed: dict[str, Any] | None = None
        try:
            definition = self.registry.resolve(str(execution.get("action_id") or ""))
            is_read = definition.category == ActionCategory.READ_ONLY_RETRIEVAL
            approved_internal_handler = (
                definition.approval_execution_enabled
                and not definition.external_side_effect
                and definition.category in {
                    ActionCategory.INTERNAL_RECORD_CREATION,
                    ActionCategory.INTERNAL_RECORD_MODIFICATION,
                    ActionCategory.WORKFLOW_EXECUTION,
                    ActionCategory.SENSITIVE_COMMERCIAL,
                    ActionCategory.AUTOMATION_CONFIGURATION,
                }
                and execution.get("execution_mode") == "approval_required"
            )
            standing_automatic_handler = (
                execution.get("execution_mode") == "automatic"
                and is_standing_automatic_action(definition, role=context.role)
            )
            if not definition.available or definition.external_side_effect or (
                not is_read and not approved_internal_handler and not standing_automatic_handler
            ):
                return self._turn_from_record(plan, step, {**execution, "status": "failed", "error_code": "handler_unavailable", "error_message": "This action is no longer available."}, context.organization_id)
            lease_token = str(uuid.uuid4())
            claimed = self.repository.rpc("claim_agent_action_execution", {
                "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                "p_execution_id": execution["id"], "p_lease_token": lease_token, "p_lease_seconds": 90,
            })
            if not claimed or claimed.get("status") != "running":
                return self._turn_from_record(plan, step, claimed or execution, context.organization_id)
            result = self.executor.execute(
                action_id=definition.action_id,
                arguments=claimed.get("arguments"),
                context=context,
                approved_execution=approved_internal_handler,
                standing_policy_approved=standing_automatic_handler,
                idempotency_key=claimed.get("idempotency_key"),
            )
            if result.status == "completed":
                finish_payload = {"p_status": "completed", "p_result": result.output or {}, "p_error_code": None, "p_error_message": None, "p_safe_cancelled": is_read}
            else:
                finish_payload = {"p_status": "failed", "p_result": None,
                    "p_error_code": result.reason_code or "handler_failed",
                    "p_error_message": result.explanation or "The action could not be completed.",
                    "p_safe_cancelled": False}
            completed = self.repository.rpc("finish_agent_action_execution", {
                "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                "p_execution_id": execution["id"], "p_lease_token": lease_token, **finish_payload,
            })
            if not completed:
                raise AgentPersistenceError("agent_execution_completion_unconfirmed")
            return self._turn_from_record(plan, step, completed, context.organization_id)
        except Exception:
            self.logger.warning("Agent execution failed for a registered action")
            safe = {**(claimed or execution), "error_message": "I couldn’t confirm the final status. Check action history before retrying."}
            return self._turn_from_record(plan, step, safe, context.organization_id)
