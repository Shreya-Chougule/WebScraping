"""Request-scoped planner and read-only execution boundary for assistant actions."""

from __future__ import annotations

import re

import logging
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from ..chat.local_intelligence import (
    classify_application_intent,
    explicitly_excludes_application_data,
)
from ..business_ops.context import TrustedBusinessContext
from .models import (
    ActionCategory,
    ActionExecutionResult,
    ActionPlanStep,
    AgentActionPlan,
    IntentKind,
    PlanStatus,
    PolicyDecision,
    PolicyStatus,
    StepStatus,
)
from .planning import (
    LocalIntentRouter,
)
from .planning import validate_structured_proposal
from .planning import StructuredActionProposal
from .policy import AgentActionPolicy, is_standing_automatic_action
from .registry import AgentActionRegistry, OpportunitySearchOutput, UnknownActionError


@dataclass(frozen=True)
class AgentTurn:
    plan: AgentActionPlan
    message: str
    intent: str | None = None
    records: tuple[dict[str, Any], ...] = ()
    available: bool = True
    limitation: str | None = None
    execution: dict[str, Any] | None = None
    generation_status: str = "local_only"


class AgentActionExecutor:
    """Validates and invokes exact registered handlers through a trusted boundary.

    Mutations require a coordinator-verified, persisted approval. The approval
    flag is never sourced from request or model arguments.
    """

    def __init__(self, registry: AgentActionRegistry, policy: AgentActionPolicy) -> None:
        self.registry = registry
        self.policy = policy
        self.logger = logging.getLogger("scrapescout.agent.executor")

    def execute(
        self,
        *,
        action_id: str,
        arguments: Any,
        context: TrustedBusinessContext,
        invocation_mode: str = "natural_language",
        approved_execution: bool = False,
        standing_policy_approved: bool = False,
        idempotency_key: str | None = None,
    ) -> ActionExecutionResult:
        try:
            definition = self.registry.resolve(action_id)
        except UnknownActionError:
            return ActionExecutionResult(
                action_id=str(action_id)[:120], status="denied",
                reason_code="unknown_action", explanation="This action is not registered.",
            )
        try:
            validated = definition.input_model.model_validate(arguments or {})
        except (ValidationError, TypeError, ValueError):
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code="invalid_action_arguments",
                explanation="The action arguments do not match the required input.",
            )

        decision = self.policy.evaluate(
            action_id=action_id,
            context=context,
            arguments=validated,
            confirmed=approved_execution,
            standing_policy_approved=standing_policy_approved,
            invocation_mode=invocation_mode,
        )
        if not decision.allowed:
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code=decision.reason_code,
                explanation=decision.explanation,
            )
        is_read = definition.category == ActionCategory.READ_ONLY_RETRIEVAL
        permitted_approved_mutation = (
            (approved_execution or standing_policy_approved)
            and definition.approval_execution_enabled
            and not definition.external_side_effect
            and definition.category in {
                ActionCategory.INTERNAL_RECORD_CREATION,
                ActionCategory.INTERNAL_RECORD_MODIFICATION,
                ActionCategory.WORKFLOW_EXECUTION,
                ActionCategory.SENSITIVE_COMMERCIAL,
                ActionCategory.AUTOMATION_CONFIGURATION,
            }
        )
        if standing_policy_approved and not is_standing_automatic_action(definition, role=context.role if context else ""):
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code="standing_policy_action_not_allowlisted",
                explanation="This action is not eligible for an automatic organization policy.",
            )
        if not is_read and not permitted_approved_mutation:
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code="persistent_approval_required",
                explanation="This change requires an approved, durably recorded action request.",
            )
        if definition.idempotency_required and not idempotency_key:
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code="idempotency_key_required",
                explanation="A durable request identifier is required before this action can run.",
            )
        if definition.handler is None:
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code="action_handler_unavailable",
                explanation="The verified action handler is unavailable.",
            )
        try:
            if definition.idempotency_required:
                raw_output = definition.handler(
                    context, validated, idempotency_key=idempotency_key,
                )
            else:
                raw_output = definition.handler(context, validated)
            output = definition.output_model.model_validate(raw_output)
            if getattr(output, "available", True) is False:
                message = getattr(output, "message", None)
                explanation = str(message)[:300] if isinstance(message, str) and message.strip() else (
                    "The requested information is not available through this service."
                )
                return ActionExecutionResult(
                    action_id=action_id, status="failed",
                    reason_code="retrieval_unavailable",
                    explanation=explanation,
                )
        except PermissionError:
            return ActionExecutionResult(
                action_id=action_id, status="denied", reason_code="handler_authorization_denied",
                explanation="The requested records are outside your authorized organization or assignment scope.",
            )
        except Exception as exc:
            # Do not log exception content, user arguments, actor identifiers,
            # organization identifiers, or database/provider details.
            import traceback
            import re
            from pathlib import Path

            diagnostics = []
            current = exc

            for _ in range(3):
                if current is None:
                    break

                code = str(getattr(current, "code", "") or "")
                if not re.fullmatch(r"[A-Z0-9]{5}", code):
                    code = "unavailable"

                frames = [
                    f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                    for frame in traceback.extract_tb(current.__traceback__)[-5:]
                ]

                diagnostics.append({
                    "type": type(current).__name__,
                    "code": code,
                    "frames": frames,
                })

                current = current.__cause__ or current.__context__

            self.logger.warning(
                "Agent diagnostic: action=%s errors=%s",
                action_id, diagnostics,
            )
            return ActionExecutionResult(
                action_id=action_id, status="failed", reason_code="handler_failed",
                explanation="The requested information could not be retrieved.",
            )
        return ActionExecutionResult(
            action_id=action_id, status="completed", output=output.model_dump(mode="json"),
        )


class AgentRuntime:
    """Coordinates local planning, optional mockable planning, policy, and execution."""

    def __init__(
        self,
        registry: AgentActionRegistry,
        *,
        feature_gates: dict[str, bool] | None = None,
        planning_provider=None,
        execution_coordinator=None,
        workflow_planner=None,
        workflow_coordinator=None,
    ) -> None:
        self.registry = registry
        self.router = LocalIntentRouter(registry)
        self.policy = AgentActionPolicy(registry, feature_gates=feature_gates)
        self.executor = AgentActionExecutor(registry, self.policy)
        self.planning_provider = planning_provider
        self.execution_coordinator = execution_coordinator
        self.workflow_planner = workflow_planner
        self.workflow_coordinator = workflow_coordinator
        self.logger = logging.getLogger("scrapescout.agent.runtime")

    def handle(
        self,
        *,
        message: str,
        context: TrustedBusinessContext | None,
        external_processing_consent: bool = False,
        idempotency_key: str | None = None,
        prefer_scoped_retrieval: bool = False,
    ) -> AgentTurn | None:
        from .read_intent import protected_read_action, explicit_read_only, explicit_workflow_preview

        protected_action = protected_read_action(message)
        local_plan = self.router.plan(message)
        plan = local_plan
        excludes_app_data = explicitly_excludes_application_data(message)
        prefer_scoped_retrieval = (
            prefer_scoped_retrieval and not excludes_app_data
        )
        if excludes_app_data and local_plan is not None and (
            local_plan.steps or local_plan.intent == IntentKind.APPLICATION_INFORMATION
        ):
            return AgentTurn(
                plan=AgentActionPlan(
                    intent=IntentKind.CONVERSATIONAL,
                    status=PlanStatus.UNAVAILABLE,
                    planner="local",
                    validation_errors=("explicit_application_data_exclusion",),
                ),
                message=(
                    "I’ll respect your request and won’t look up company records. "
                    "Please ask a general question without requesting private data."
                ),
                generation_status="restricted",
            )
        if explicit_workflow_preview(message):
            if (
                context is not None
                and self.workflow_planner is not None
                and re.search(r"\bqualif\w*\b", message, re.I)
                and re.search(r"\bassign\w*\b", message, re.I)
                and re.search(r"\b(outreach|draft)\w*\b", message, re.I)
            ):
                try:
                    repository = getattr(self.execution_coordinator, "repository", None)
                    workflow = self.workflow_planner.preview(
                        message, context, self.policy,
                        policy_repository=repository,
                        selected_template_id="qualification-assignment-outreach",
                    )
                    steps = []
                    lines = ["Preview only. No actions were executed and no workflow was started.", ""]
                    for spec in workflow.steps:
                        available = bool(spec.available and not spec.validation_error and not spec.missing_information)
                        needs_approval = bool(spec.required_approval)
                        description = (
                            spec.availability_reason or "Required information is missing."
                            if not available else
                            "Requires authorized approval." if needs_approval else "Proposed only."
                        )
                        steps.append(ActionPlanStep(
                            step_id=spec.step_key,
                            action_id=spec.action_id,
                            arguments=spec.arguments,
                            depends_on=spec.depends_on,
                            status=StepStatus.PROPOSED if available else StepStatus.UNAVAILABLE,
                            policy=PolicyDecision(
                                status=PolicyStatus.CONFIRMATION_REQUIRED if available and needs_approval else
                                       PolicyStatus.PENDING if available else PolicyStatus.MISSING_DEPENDENCY,
                                reason_code="explicit_preview_only",
                                explanation=description[:400],
                                requirements=spec.required_approval,
                                allowed=False,
                            ),
                            missing_information=spec.missing_information,
                            execution_result={"status": "not_executed"},
                        ))
                        dependencies = ", ".join(spec.depends_on) or "none"
                        lines.append(f"- {spec.action_id}: {description} Dependencies: {dependencies}.")
                    return AgentTurn(
                        plan=AgentActionPlan(
                            intent=IntentKind.MULTI_ACTION,
                            status=PlanStatus.PROPOSED,
                            steps=tuple(steps),
                            planner="local",
                        ),
                        message="\n".join(lines),
                    )
                except Exception:
                    self.logger.warning("Workflow preview unavailable")
            if local_plan is None or not local_plan.steps:
                preview_plan = AgentActionPlan(
                    intent=IntentKind.AMBIGUOUS, status=PlanStatus.CLARIFICATION_REQUIRED,
                    planner="local",
                    clarification_question="Which application workflow should I preview? No action was taken.",
                )
                return AgentTurn(plan=preview_plan, message=preview_plan.clarification_question)
            evaluated = self._evaluate_without_execution(local_plan, context)
            preview_steps = tuple(step.model_copy(update={
                "status": StepStatus.UNAVAILABLE if step.status == StepStatus.UNAVAILABLE else StepStatus.PROPOSED,
                "execution_result": {"status": "not_executed", "reason_code": "explicit_preview_only"},
            }) for step in evaluated)
            preview_plan = local_plan.model_copy(update={
                "status": PlanStatus.PROPOSED, "steps": preview_steps,
            })
            names = []
            for step in preview_steps:
                try:
                    definition = self.registry.resolve(step.action_id)
                    name = definition.name
                except UnknownActionError:
                    name = "Unsupported action"
                suffix = " — unavailable under current controls" if step.status == StepStatus.UNAVAILABLE else (
                    " — requires approval" if step.policy.status in {
                        PolicyStatus.CONFIRMATION_REQUIRED, PolicyStatus.DOMAIN_APPROVAL_REQUIRED,
                    } else " — proposed only"
                )
                names.append(name + suffix)
            return AgentTurn(
                plan=preview_plan,
                message="Preview only. No actions were executed and no workflow was started.\n\n"
                        + "\n".join(f"- {name}" for name in names),
            )
        # Gemini sees only this message and code-owned action metadata. Its
        # output is a proposal or an ordinary response; it never executes tools.
        # Without explicit message consent, deterministic routing remains local.
        if self.planning_provider is not None and external_processing_consent and context is not None:
            try:
                proposal = self.planning_provider.propose(
                    message=message,
                    registry=self.registry,
                    external_processing_consent=True,
                    requester_id=context.user_id,
                )
                if isinstance(proposal, dict):
                    proposal = StructuredActionProposal.model_validate(proposal)
                if prefer_scoped_retrieval:
                    # A precise factual lookup retains its authorized local
                    # filters and context. The model cannot turn it into a change.
                    return None
                if proposal.steps and excludes_app_data:
                    # A model proposal cannot override the user's explicit
                    # instruction not to access application records.
                    return AgentTurn(
                        plan=AgentActionPlan(
                            intent=IntentKind.CONVERSATIONAL,
                            status=PlanStatus.UNAVAILABLE,
                            planner="gemini",
                            validation_errors=("explicit_application_data_exclusion",),
                        ),
                        message=(
                            "I’ll keep this general and won’t look up company records. "
                            "Please ask a general question without requesting private data."
                        ),
                        generation_status="restricted",
                    )
                if proposal.steps:
                    proposed_plan = validate_structured_proposal(proposal, self.registry)
                    # A provider proposal cannot replace a recognized,
                    # deterministic read request with an unrelated operation.
                    plan = local_plan if protected_action else proposed_plan
                elif proposal.assistant_message and (
                    (local_plan is None or local_plan.intent == IntentKind.CONVERSATIONAL)
                    and classify_application_intent(message) is None
                ):
                    conversation_plan = AgentActionPlan(
                        intent=IntentKind.CONVERSATIONAL, status=PlanStatus.PROPOSED,
                        planner="gemini",
                    )
                    return AgentTurn(
                        plan=conversation_plan, message=proposal.assistant_message,
                        generation_status="generated",
                    )
            except Exception as exc:
                # Fail closed to deterministic local routing; never turn a
                # provider failure into an execution or fabricated success.
                # Record only an allow-listed diagnostic code, never prompt
                # text, provider response bodies, identities, or request data.
                diagnostic = getattr(exc, "code", None)
                if diagnostic not in {
                    "not_configured", "policy_blocked", "consent_required",
                    "data_class_blocked", "prompt_restricted", "rate_limited",
                    "timeout", "authentication_failed", "upstream_server_error",
                    "unavailable", "request_rejected", "invalid_response",
                    "provider_error",
                }:
                    diagnostic = "planning_unavailable"
                self.logger.warning(
                    "Optional structured planner failed; local routing used error_code=%s",
                    diagnostic,
                )
                plan = local_plan
                if prefer_scoped_retrieval:
                    return None
                # Do not issue a second Gemini request through ChatService after
                # a failed planning request. A conversational turn gets a clear
                # unavailable result; recognized application commands continue
                # through the deterministic local plan below.
                if (classify_application_intent(message) is not None
                        and (local_plan is None or local_plan.intent == IntentKind.APPLICATION_INFORMATION)):
                    # A planner outage must not prevent the independent local,
                    # tenant-scoped retrieval path from answering business data
                    # questions. No second Gemini attempt is made here.
                    return None
                if local_plan is None or local_plan.intent in {
                    IntentKind.CONVERSATIONAL, IntentKind.APPLICATION_INFORMATION,
                }:
                    unavailable_plan = AgentActionPlan(
                        intent=IntentKind.CONVERSATIONAL,
                        status=PlanStatus.UNAVAILABLE,
                        planner="gemini",
                    )
                    return AgentTurn(
                        plan=unavailable_plan,
                        message="I couldn’t reach the assistant service just now. Please try again shortly.",
                        generation_status="unavailable",
                    )

        if prefer_scoped_retrieval:
            return None

        if plan is None or plan.intent in {
            IntentKind.CONVERSATIONAL,
            IntentKind.APPLICATION_INFORMATION,
        }:
            return None

        if plan.intent in {IntentKind.AMBIGUOUS, IntentKind.UNSUPPORTED}:
            return AgentTurn(plan=plan, message=self._plan_message(plan))

        if protected_action or explicit_read_only(message):
            for candidate in plan.steps:
                try:
                    definition = self.registry.resolve(candidate.action_id)
                    safe_read = (
                        definition.category.value == "read_only_retrieval"
                        and not definition.external_side_effect
                    )
                except Exception:
                    safe_read = False
                if not safe_read:
                    return AgentTurn(
                        plan=plan.model_copy(update={"status": PlanStatus.UNAVAILABLE}),
                        message=(
                            "This request is read-only. I will not execute "
                            "a step that changes records or contacts anyone."
                        ),
                    )

        if len(plan.steps) != 1:
            if (context is not None and idempotency_key
                    and self.execution_coordinator is not None
                    and self.workflow_planner is not None
                    and self.workflow_coordinator is not None):
                return self._execute_persistent_workflow(
                    message=message, context=context, idempotency_key=idempotency_key,
                    original_plan=plan,
                )
            planned_steps = self._evaluate_without_execution(plan, context)
            plan = plan.model_copy(update={"steps": tuple(planned_steps), "status": PlanStatus.PROPOSED})
            return AgentTurn(plan=plan, message=self._plan_message(plan))

        step = plan.steps[0]
        try:
            definition = self.registry.resolve(step.action_id)
        except UnknownActionError:
            return AgentTurn(plan=plan, message=self._plan_message(plan))

        if not definition.available:
            decision = self.policy.evaluate(
                action_id=step.action_id, context=context, arguments=step.arguments,
            )
            new_step = step.model_copy(update={
                "status": StepStatus.UNAVAILABLE,
                "policy": decision,
                "execution_result": {"status": "not_executed", "reason_code": decision.reason_code},
            })
            plan = plan.model_copy(update={"steps": (new_step,), "status": PlanStatus.UNAVAILABLE})
            return AgentTurn(plan=plan, message=self._plan_message(plan))

        if self.execution_coordinator is not None:
            return self.execution_coordinator.execute_step(
                plan=plan, step=step, context=context,
                idempotency_key=idempotency_key,
            )

        execution = self.executor.execute(
            action_id=step.action_id,
            arguments=step.arguments,
            context=context,
        )
        if execution.status != "completed":
            status = StepStatus.FAILED if execution.status == "failed" else StepStatus.UNAVAILABLE
            decision = PolicyDecision(
                status=PolicyStatus.MISSING_AUTHORIZATION if execution.reason_code in {
                    "trusted_context_required", "role_not_authorized", "handler_authorization_denied"
                } else PolicyStatus.MISSING_DEPENDENCY,
                reason_code=execution.reason_code or "action_denied",
                explanation=execution.explanation or "The action was not executed.",
                allowed=False,
            )
            updated = step.model_copy(update={
                "status": status, "policy": decision,
                "execution_result": {"status": execution.status, "reason_code": execution.reason_code},
            })
            plan = plan.model_copy(update={"steps": (updated,), "status": PlanStatus.UNAVAILABLE})
            return AgentTurn(plan=plan, message=self._plan_message(plan))

        raw_output = execution.output or {}
        records = self._records_from_output(raw_output, context)
        outcome = {
            "status": "completed",
            "record_count": len(records),
            "intent": str(raw_output.get("intent") or step.action_id),
            "available": raw_output.get("available", True),
        }
        if step.action_id == "exports.projects":
            items = raw_output.get("items") if isinstance(raw_output.get("items"), (list, tuple)) else ()
            first = items[0] if items and isinstance(items[0], dict) else {}
            details = first.get("details") if isinstance(first.get("details"), dict) else {}
            path = details.get("download_path")
            if isinstance(path, str) and path.startswith("/projects/export?") and not path.startswith("//"):
                outcome["download_path"] = path[:1200]
                outcome["download_format"] = "excel" if "format=excel" in path else "csv"
        completed = step.model_copy(update={
            "status": StepStatus.COMPLETED,
            "policy": PolicyDecision(status=PolicyStatus.ALLOWED,
                reason_code="authorized_read_only_action", explanation="The read-only action completed.", allowed=True),
            "execution_result": outcome,
        })
        plan = plan.model_copy(update={"steps": (completed,), "status": PlanStatus.COMPLETED})
        message_text = str(raw_output.get("message") or "The requested information is ready.")
        intent = raw_output.get("intent")
        output_available = bool(raw_output.get("available", True))
        return AgentTurn(
            plan=plan, message=message_text,
            intent=str(intent) if intent else None,
            records=records, available=output_available,
            limitation=raw_output.get("limitation"),
        )

    def _execute_persistent_workflow(
        self, *, message: str, context: TrustedBusinessContext,
        idempotency_key: str, original_plan: AgentActionPlan,
    ) -> AgentTurn:
        """Run only a locally validated plan through the durable workflow ledger."""
        try:
            import re as _workflow_re
            preview_kwargs = {"policy_repository": self.execution_coordinator.repository}
            bounded_discovery = bool(
                _workflow_re.match(
                    r"^fetch\s+[1-3]\s+pages?\s+of\s+(?:fresh|new)\s+truelancer\s+projects\b",
                    message.strip(), _workflow_re.I
                )
                and _workflow_re.search(r"\bqualif\w*\b", message, _workflow_re.I)
                and _workflow_re.search(r"\brank\w*\b", message, _workflow_re.I)
            )
            if bounded_discovery:
                preview_kwargs["selected_template_id"] = "discovery-qualification-prioritization"
            elif original_plan.planner == "gemini":
                preview_kwargs["action_plan"] = original_plan
            workflow_plan = self.workflow_planner.preview(
                message, context, self.policy, **preview_kwargs,
            )
        except Exception as exc:
            import traceback as _workflow_traceback
            from pathlib import Path as _WorkflowPath
            self.logger.warning(
                "Workflow preflight diagnostic: type=%s frames=%s",
                type(exc).__name__,
                [
                    f"{_WorkflowPath(frame.filename).name}:{frame.lineno}:{frame.name}"
                    for frame in _workflow_traceback.extract_tb(exc.__traceback__)
                ],
            )
            return AgentTurn(
                plan=original_plan.model_copy(update={"status": PlanStatus.UNAVAILABLE}),
                message="I couldn’t safely prepare that workflow. No action was taken.",
            )
        if not workflow_plan.can_start:
            if workflow_plan.clarification_question:
                status = PlanStatus.CLARIFICATION_REQUIRED
                message_text = workflow_plan.clarification_question
            elif any(step.required_approval for step in workflow_plan.steps):
                status = PlanStatus.APPROVAL_REQUIRED
                message_text = "One or more steps need an authorized approval before the workflow can run. No changes were made."
            else:
                status = PlanStatus.UNAVAILABLE
                message_text = "I couldn’t safely authorize every step in that workflow. No changes were made."
            return AgentTurn(plan=original_plan.model_copy(update={"status": status}), message=message_text)
        try:
            persisted = self.workflow_coordinator.start(
                plan=workflow_plan, context=context, idempotency_key=idempotency_key,
            )
        except Exception:
            self.logger.warning("Persistent agent workflow could not be confirmed")
            return AgentTurn(
                plan=original_plan.model_copy(update={"status": PlanStatus.FAILED}),
                message="I couldn’t confirm the workflow’s saved status. Check workflow history before retrying.",
            )
        workflow = persisted.get("workflow") or {}
        rows = persisted.get("steps") or []
        state = str(workflow.get("status") or "failed")
        status_map = {
            "completed": PlanStatus.COMPLETED,
            "partially_completed": PlanStatus.FAILED,
            "failed": PlanStatus.FAILED,
            "cancelled": PlanStatus.FAILED,
            "awaiting_approval": PlanStatus.APPROVAL_REQUIRED,
            "queued": PlanStatus.PROPOSED,
            "running": PlanStatus.PROPOSED,
            "paused": PlanStatus.PROPOSED,
        }
        step_status_map = {
            "completed": StepStatus.COMPLETED,
            "failed": StepStatus.FAILED,
            "awaiting_approval": StepStatus.APPROVAL_REQUIRED,
            "cancelled": StepStatus.UNAVAILABLE,
            "skipped": StepStatus.UNAVAILABLE,
            "planned": StepStatus.PROPOSED,
            "queued": StepStatus.PROPOSED,
            "running": StepStatus.PROPOSED,
            "paused": StepStatus.PROPOSED,
        }
        row_by_key = {str(row.get("step_key")): row for row in rows if isinstance(row, dict)}
        result_steps = []
        for index, spec in enumerate(workflow_plan.steps):
            row = row_by_key.get(spec.step_key, {})
            step_state = str(row.get("status") or "planned")
            try:
                definition = self.registry.resolve(spec.action_id)
                standing = is_standing_automatic_action(definition, role=context.role)
                decision = self.policy.evaluate(
                    action_id=spec.action_id, context=context, arguments=spec.arguments,
                    standing_policy_approved=standing,
                )
            except Exception:
                decision = PolicyDecision(status=PolicyStatus.MISSING_DEPENDENCY,
                    reason_code="workflow_policy_unavailable", explanation="The current action policy could not be confirmed.", allowed=False)
            result_steps.append(ActionPlanStep(
                step_id=spec.step_key, action_id=spec.action_id, arguments=spec.arguments,
                depends_on=spec.depends_on,
                status=step_status_map.get(step_state, StepStatus.PROPOSED),
                policy=decision,
                missing_information=spec.missing_information,
                execution_result={"status": step_state, "error_code": row.get("error_code")},
            ))
        plan_status = status_map.get(state, PlanStatus.FAILED)
        public_plan = AgentActionPlan(
            intent=IntentKind.MULTI_ACTION, status=plan_status,
            steps=tuple(result_steps), planner="local",
        )
        friendly_errors = {
            "condition_not_met": "No matching approved record existed for this step.",
            "dependency_not_completed": "A required earlier step did not complete.",
            "workflow_input_binding_invalid": "A required saved result from an earlier step was unavailable.",
            "action_unavailable": "This operation is not available in the current organization configuration.",
            "workflow_timeout": "The workflow reached its configured time limit.",
        }
        step_reports = []
        for row in rows:
            result = row.get("result") if isinstance(row.get("result"), dict) else {}
            raw_items = result.get("items") if isinstance(result.get("items"), list) else []
            summarized_items = []
            for item in raw_items[:5]:
                if not isinstance(item, dict):
                    continue
                details = item.get("details") if isinstance(item.get("details"), dict) else {}
                summarized = {key: item.get(key) for key in (
                    "id", "association_id", "title", "status", "eligibility_status", "qualification_status", "score",
                    "qualification_score", "priority", "missing_evidence", "eligibility_reasons",
                    "is_assignable", "is_private_intake",
                ) if item.get(key) is not None}
                if not summarized.get("missing_evidence") and details.get("missing_evidence"):
                    summarized["missing_evidence"] = details["missing_evidence"]
                reference = summarized.get("association_id") or summarized.get("id")
                if isinstance(reference, str) and reference:
                    summarized["reference"] = reference[:8]
                for key in ("assigned_to_name", "assignment_mode", "template_version", "sent", "recipient_email",
                            "requires_manual_action", "manual_action_reason"):
                    if details.get(key) is not None:
                        summarized[key] = details[key]
                summarized_items.append(summarized)
            counts = (raw_items[0].get("details") if raw_items and isinstance(raw_items[0], dict)
                      and isinstance(raw_items[0].get("details"), dict) else {})
            step_reports.append({
                "step_key": row.get("step_key"), "action_id": row.get("action_id"),
                "status": row.get("status"), "error_code": row.get("error_code"),
                "explanation": friendly_errors.get(str(row.get("error_code") or "")),
                "message": str(result.get("message") or "")[:500] or None,
                "counts": counts, "items": summarized_items,
            })
        execution_summary = {
            "workflow_id": workflow.get("id"),
            "status": state,
            "completed_steps": sum(row.get("status") == "completed" for row in rows),
            "failed_steps": sum(row.get("status") == "failed" for row in rows),
            "steps": step_reports,
        }
        result_items = []
        for row in reversed(rows):
            result = row.get("result") or {}
            if row.get("status") == "completed" and isinstance(result, dict) and isinstance(result.get("items"), list) and result.get("items"):
                result_items = result["items"]
                break
        records = tuple(item for item in result_items if isinstance(item, dict))
        def safe_label(value: Any) -> str:
            import re
            return re.sub(r"[\r\n\[\]()*_`#]", "", str(value or "Record"))[:140]

        report_lines = [f"**Workflow status: {state.replace('_', ' ')}**"]
        discovery = next((item for item in step_reports if item.get("action_id") == "discovery.run"), None)
        if discovery:
            labels = (
                ("records_examined", "examined"), ("records_extracted", "extracted"),
                ("records_persisted_or_reused", "saved or reused"),
                ("records_persistence_succeeded", "saved or reused"),
                ("records_existing_before_run", "already existed"),
                ("records_skipped_duplicate_existing", "duplicates"),
                ("records_persistence_failed", "persistence failures"),
                ("records_relevant", "relevant"), ("records_irrelevant", "irrelevant"),
                ("records_relevance_pending", "relevance pending"),
            )
            values = [f"{label}: {discovery['counts'][key]}" for key, label in labels
                      if isinstance(discovery.get("counts", {}).get(key), int)]
            report_lines.append(f"- **Discovery ({discovery.get('status')}):** " +
                                (", ".join(values) if values else safe_label(discovery.get("message") or "No count details returned.")) + ".")
            q_values = [f"{discovery['counts'][key]} {label}" for key, label in (
                ("records_qualification_approved", "approved"),
                ("records_qualification_rejected", "rejected"),
                ("records_qualification_pending", "pending review"),
            ) if isinstance(discovery.get("counts", {}).get(key), int)]
            if q_values:
                report_lines.append("- **Saved qualification outcomes:** " + ", ".join(q_values) + ".")
            listed = [item for item in discovery["items"] if item.get("title") != "Truelancer discovery run"]
            if listed:
                report_lines.append("- **Listings included in the persisted run:**")
                for item in listed:
                    report_lines.append(
                        f"  - {safe_label(item.get('title'))} · reference {safe_label(item.get('reference'))}"
                    )
        ranking = next((item for item in step_reports if item.get("action_id") == "opportunities.rank"), None)
        if ranking:
            groups = {"approved": 0, "rejected": 0, "pending": 0}
            for item in ranking["items"]:
                label = str(item.get("qualification_status") or item.get("status") or "pending").casefold()
                groups[label if label in groups else "pending"] += 1
            report_lines.append(
                f"- **Qualification and ranking ({ranking.get('status')}):** {groups['approved']} approved, "
                f"{groups['rejected']} rejected, {groups['pending']} pending in the ranked results."
            )
            for item in ranking["items"][:5]:
                score = item.get("qualification_score", item.get("score"))
                score_text = f", {score:g}/100" if isinstance(score, (int, float)) else ", score pending"
                missing = item.get("missing_evidence") or []
                evidence = f"; missing evidence: {', '.join(safe_label(value) for value in missing[:3])}" if missing else ""
                report_lines.append(
                    f"  - {safe_label(item.get('title'))}: {safe_label(item.get('qualification_status') or item.get('status') or 'pending')}"
                    f"{score_text}, {safe_label(item.get('priority') or 'unknown')} priority{evidence}."
                )
        assignment = next((item for item in step_reports if item.get("action_id") == "assignments.auto_assign_qualified"), None)
        if assignment:
            actual = assignment["items"]
            assigned = sum(item.get("status") not in {"already_assigned", "queued"} for item in actual)
            queued = sum(item.get("status") == "queued" for item in actual)
            unchanged = sum(item.get("status") == "already_assigned" for item in actual)
            report_lines.append(f"- **Assignments ({assignment.get('status')}):** {assigned} assigned, {queued} queued, {unchanged} already owned.")
            if assignment.get("message"):
                report_lines.append(f"  - {safe_label(assignment['message'])}")
        draft_steps = [item for item in step_reports if item.get("action_id") == "communications.prepare_outreach"]
        if draft_steps:
            drafts = [draft for step in draft_steps for draft in step["items"] if draft.get("sent") is False]
            report_lines.append(f"- **Outreach drafts:** {len(drafts)} saved for human review; no email or platform message was sent.")
            verified_recipients = sorted({str(draft["recipient_email"]) for draft in drafts if draft.get("recipient_email")})
            if verified_recipients:
                report_lines.append("  - Verified recipient: " + ", ".join(safe_label(address) for address in verified_recipients[:5]))
            for step in draft_steps:
                if step.get("message") and not step["items"]:
                    report_lines.append(f"  - {safe_label(step['message'])}")
        for step in step_reports:
            if step.get("status") in {"failed", "skipped", "awaiting_approval", "cancelled"}:
                report_lines.append(
                    f"- **{safe_label(step.get('action_id'))} ({step.get('status')}):** "
                    f"{safe_label(step.get('explanation') or step.get('message') or step.get('error_code') or 'Review required.')}"
                )
        if re.search(r"\bfollow[ -]?ups?\b", message, re.I):
            report_lines.append(
                "- **Follow-ups:** none were scheduled. A saved draft is not a confirmed sent message; "
                "the follow-up service requires a recorded outbound message first."
            )
        report_lines.append(
            "\n[Projects](/projects/all) · [Qualified Leads](/projects/qualified) · "
            "[Assignments](/projects/assignments) · [Communication](/projects/communications) · "
            "[Workflow History](/settings/automation)"
        )
        if state != "completed":
            reason = {
                "partially_completed": "Some steps need attention; completed records remain saved.",
                "awaiting_approval": "An authorized review is required before the next step can proceed.",
                "queued": "The workflow is saved and waiting for a worker.",
                "running": "The workflow is still running.",
                "paused": "The workflow is paused.",
                "cancelled": "The workflow was cancelled; later steps were not run.",
            }.get(state, "The workflow did not complete. Review its saved steps before retrying.")
            report_lines.insert(1, reason)
        message_text = "\n".join(report_lines)
        return AgentTurn(
            plan=public_plan, message=message_text, records=records,
            execution=execution_summary,
        )

    @staticmethod
    def _records_from_output(output: dict[str, Any], context: TrustedBusinessContext | None) -> tuple[dict[str, Any], ...]:
        raw_rows = output.get("records") or output.get("items") or ()
        rows: list[dict[str, Any]] = []
        if isinstance(raw_rows, (list, tuple)):
            for row in raw_rows:
                if not isinstance(row, dict):
                    continue
                item = dict(row)
                if context is not None and item.get("organization_id") not in (None, context.organization_id):
                    raise PermissionError("Action output crossed the trusted organization scope.")
                if context is not None and output.get("intent") == "opportunity_search":
                    item.setdefault("organization_id", context.organization_id)
                rows.append(item)
        return tuple(rows)

    def _evaluate_without_execution(
        self, plan: AgentActionPlan, context: TrustedBusinessContext | None,
    ) -> list[ActionPlanStep]:
        evaluated = []
        for step in plan.steps:
            try:
                definition = self.registry.resolve(step.action_id)
            except UnknownActionError:
                evaluated.append(step)
                continue
            decision = self.policy.evaluate(
                action_id=step.action_id, context=context, arguments=step.arguments,
            )
            status = StepStatus.EXECUTABLE if decision.allowed else (
                StepStatus.APPROVAL_REQUIRED if decision.status in {
                    PolicyStatus.CONFIRMATION_REQUIRED,
                    PolicyStatus.DOMAIN_APPROVAL_REQUIRED,
                } else StepStatus.UNAVAILABLE
            )
            if not definition.available:
                status = StepStatus.UNAVAILABLE
            evaluated.append(step.model_copy(update={
                "status": status,
                "policy": decision,
                "execution_result": {"status": "not_executed", "reason_code": "multi_step_execution_disabled"},
            }))
        return evaluated

    def _plan_message(self, plan: AgentActionPlan) -> str:
        if not plan.steps:
            return "I could not safely turn that request into an available action. No changes were made."
        if len(plan.steps) > 1:
            names = []
            for step in plan.steps:
                try:
                    name = self.registry.resolve(step.action_id).name
                except UnknownActionError:
                    name = "an unsupported action"
                names.append(name)
            return (
                "I understood this as a multi-step request: " + ", then ".join(names)
                + ". Multi-step execution is not available yet, so none of these steps were run."
            )
        step = plan.steps[0]
        try:
            definition = self.registry.resolve(step.action_id)
            name = definition.name
            reason = definition.availability_reason
        except UnknownActionError:
            name = "that operation"
            reason = None
        if plan.clarification_question and step.status != StepStatus.UNAVAILABLE:
            return plan.clarification_question
        if plan.status == PlanStatus.APPROVAL_REQUIRED:
            return f"{name} requires the appropriate confirmation or human approval. No action was taken."
        if reason and "gated" in reason:
            return f"{name} is currently restricted by its operational gate. No action was taken."
        if reason:
            return f"I understood your request to {name.casefold()}, but that assistant action is not available yet. No changes were made."
        decision = step.policy
        if decision.status == PolicyStatus.MISSING_AUTHORIZATION:
            return "Your current organization role is not authorized for that action. No changes were made."
        return "That action is currently unavailable. No changes were made."

    @staticmethod
    def _application_answer(output: OpportunitySearchOutput) -> str:
        if not output.available:
            return "I can’t access that information right now. Please try again later."
        if not output.records:
            return "I couldn’t find any matching records in the information available to you. Try a different name or status."
        lines = []
        for row in output.records:
            details = []
            if row.category:
                details.append(row.category)
            if row.required_technologies:
                details.append("technologies: " + ", ".join(row.required_technologies))
            if row.qualifying_status:
                details.append("qualification: " + row.qualifying_status)
            if row.status:
                details.append("status: " + row.status)
            if row.stage:
                details.append("stage: " + row.stage)
            if row.summary:
                details.append(row.summary)
            lines.append(row.title + (" — " + "; ".join(details) if details else ""))
        return "Here’s what I found:\n\n" + "\n".join(f"- {line}" for line in lines)
