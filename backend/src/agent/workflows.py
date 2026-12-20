"""Bounded workflow planning and durable orchestration over the action ledger.

Workflow plans contain only registered action identifiers. Their handlers remain
the existing AgentExecutionCoordinator handlers, so workflow persistence cannot
expand an action's authorization or side-effect boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..business_ops.context import TrustedBusinessContext
from .models import ActionCategory, ActionPlanStep, AgentActionPlan, IntentKind, PlanStatus, PolicyDecision, PolicyStatus, StepStatus
from .planning import LocalIntentRouter
from .registry import AgentActionRegistry
from .policy import is_standing_automatic_action

MAX_WORKFLOW_STEPS = 12
MAX_WORKFLOW_ITERATIONS = 5
# Bound three sequential ScraperAPI requests at 60 seconds each, then allow
# 90 seconds for bounded local parsing, persistence and dependent workflow steps.
MAX_WORKFLOW_SECONDS = 270
MAX_PARALLEL_READS = 2


class OutputBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_step: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,59}$")
    path: str = Field(pattern=r"^(items|records)(?:\[(?:\*|[0-4])\])?(?:\.[a-z][a-z0-9_]*){0,4}$|^status$", max_length=120)

    @field_validator("path")
    @classmethod
    def restrict_transfer_fields(cls, value: str) -> str:
        if value != "status" and value.rsplit(".", 1)[-1] not in {
            "id", "association_id", "status", "eligibility_status", "qualification_status", "priority",
            "score", "qualification_score", "is_assignable", "is_private_intake",
        }:
            raise ValueError("workflow output field is not transferable")
        return value


class StepCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_step: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,59}$")
    path: str = Field(pattern=r"^(status|items|records)(?:\[(?:\*|[0-4])\])?(?:\.[a-z][a-z0-9_]*){0,4}$", max_length=120)
    operator: str = Field(default="equals", pattern=r"^(equals|exists)$")
    equals: str | int | bool | None = None

    @field_validator("path")
    @classmethod
    def restrict_condition_fields(cls, value: str) -> str:
        if value != "status" and value.rsplit(".", 1)[-1] not in {
            "status", "eligibility_status", "qualification_status", "priority", "score", "is_assignable", "association_id",
        }:
            raise ValueError("workflow condition field is not supported")
        return value

    @field_validator("operator")
    @classmethod
    def restrict_condition_operator(cls, value: str) -> str:
        if value not in {"equals", "exists"}:
            raise ValueError("workflow condition operator is not supported")
        return value


class WorkflowStepSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    step_key: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,59}$")
    action_id: str = Field(min_length=3, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    depends_on: tuple[str, ...] = Field(default=(), max_length=MAX_WORKFLOW_STEPS)
    input_bindings: dict[str, OutputBinding] = Field(default_factory=dict, max_length=20)
    condition: StepCondition | None = None
    available: bool = False
    availability_reason: str | None = None
    required_approval: tuple[str, ...] = ()
    missing_information: tuple[str, ...] = ()
    validation_error: str | None = None
    description: str = ""
    affected_records: str = ""
    expected_consequences: str = ""


class WorkflowPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    template_id: str
    title: str
    instruction: str = Field(min_length=1, max_length=4000)
    steps: tuple[WorkflowStepSpec, ...] = Field(min_length=1, max_length=MAX_WORKFLOW_STEPS)
    clarification_question: str | None = None
    planning_errors: tuple[str, ...] = ()
    max_iterations: int = Field(default=MAX_WORKFLOW_ITERATIONS, ge=1, le=MAX_WORKFLOW_ITERATIONS)
    timeout_seconds: int = Field(default=MAX_WORKFLOW_SECONDS, ge=1, le=MAX_WORKFLOW_SECONDS)
    plan_hash: str
    can_start: bool = False


class WorkflowPlanner:
    """Local template planner; never invokes Gemini or accepts model identity."""

    def __init__(self, registry: AgentActionRegistry, *, max_steps: int | None = None,
                 max_iterations: int | None = None, timeout_seconds: int | None = None) -> None:
        self.registry = registry
        self.intent_router = LocalIntentRouter(registry)
        self.max_steps = self._limit("AGENT_WORKFLOW_MAX_STEPS", max_steps, 12)
        self.max_iterations = self._limit("AGENT_WORKFLOW_MAX_ITERATIONS", max_iterations, 5)
        self.timeout_seconds = self._limit("AGENT_WORKFLOW_TIMEOUT_SECONDS", timeout_seconds, MAX_WORKFLOW_SECONDS)
        self.max_parallel_reads = self._limit("AGENT_WORKFLOW_MAX_PARALLEL_READS", None, MAX_PARALLEL_READS)

    @staticmethod
    def _limit(name: str, supplied: int | None, maximum: int) -> int:
        if supplied is None:
            try:
                supplied = int(os.getenv(name, str(maximum)))
            except (TypeError, ValueError):
                supplied = maximum
        if not 1 <= supplied <= maximum:
            return maximum
        return supplied

    def _template(self, instruction: str, selected_template_id: str | None = None) -> tuple[str, str, list[tuple[str, str, dict[str, Any]]]] | None:
        text = instruction.casefold()
        is_combined = bool(re.search(r"\b(qualif|rank|prioriti[sz]e|assign|best|top)\w*\b", text))
        if selected_template_id == "truelancer-discovery" or (selected_template_id is None and ((not is_combined and (re.search(r"\btruelancer\b", text) or re.search(r"\b(public freelance listing|project discovery|scheduled discovery)\b", text)) and re.search(r"\b(discover|discovery|listing)s?\b", text)))):
            discovery_arguments = self.intent_router.discovery_arguments(instruction)
            if discovery_arguments.get("max_pages", 1) == 1:
                page_match = re.search(r"\bfetch\s+([1-3])\s+pages?\b", instruction, re.I)
                if page_match:
                    discovery_arguments["max_pages"] = int(page_match.group(1))
            return "truelancer-discovery", "Truelancer public listing discovery", [
                ("discover", "discovery.run", discovery_arguments),
            ]
        if selected_template_id == "business-report" or (selected_template_id is None and (re.search(r"\b(daily|weekly|business development|activity)\s+(report|summary)\b", text))):
            return "business-report", "Business activity report", [
                ("activity-report", "analytics.activity_summary", {"query": instruction[:1200], "limit": 20}, {}, ()),
                ("opportunities", "opportunities.search", {"query": instruction[:1200], "limit": 5}, {}, ()),
            ]
        if selected_template_id == "deal-review" or (selected_template_id is None and (re.search(r"\b(review|summari[sz]e|check)\b.*\b(deal|pipeline|stalled deals?)\b", text))):
            return "deal-review", "Deal review", [
                ("deal-review", "deals.read", {"query": instruction[:1200], "limit": 20})]
        if selected_template_id == "discovery-qualification-prioritization" or (selected_template_id is None and (re.search(r"\b(discover|find|search|fetch|get)\b.*\b(project|opportunit|listing)s?\b", text) and re.search(r"\b(qualif|assign|rank|best|top|outreach|draft)\w*\b", text))):
            discovery_arguments = self.intent_router.discovery_arguments(instruction)
            ranking_arguments = {"limit": 5, "status": "approved", "query": instruction[:1200]}
            for key in ("technology", "minimum_budget", "minimum_budget_inclusive", "maximum_budget",
                        "maximum_budget_inclusive", "budget_currency"):
                if discovery_arguments.get(key) is not None:
                    ranking_arguments[key] = discovery_arguments[key]
            priority = self.intent_router._rank_arguments(instruction).get("priority")
            if priority:
                ranking_arguments["priority"] = priority
            steps = [
                ("discover", "discovery.run", discovery_arguments),
                ("prioritize", "opportunities.rank", ranking_arguments),
            ]
            broad_business_run = bool(re.search(
                r"\b(do|handle|complete|take care of)\b.{0,35}\b(all|everything|today|daily)\b|"
                r"\b(full|complete)\s+(?:business\s+)?workflow\b", text
            ))
            wants_assignment = broad_business_run or bool(re.search(r"\b(assign|assignment|allocate)\w*\b", text))
            wants_drafts = broad_business_run or bool(re.search(
                r"\b(prepare|create|draft|write)\b.{0,50}\b(outreach|email|message|drafts?)\b|\boutreach\s+drafts?\b", text
            ))
            if wants_assignment:
                steps.append((
                    "assign", "assignments.auto_assign_qualified",
                    {"association_references": [], "reason": "Authorized discovery workflow assignment."},
                    {"association_references": {"source_step": "prioritize", "path": "items[*].association_id"}},
                    ("prioritize",),
                ))
            if wants_drafts:
                for index in range(5):
                    source_path = f"items[{index}].association_id"
                    steps.append((
                        f"outreach-{index + 1}", "communications.prepare_outreach",
                        {"purpose": "Prepare a personalized introduction for human review."},
                        {"opportunity_reference": {"source_step": "prioritize", "path": source_path}},
                        ("prioritize",),
                        {"source_step": "prioritize", "path": source_path, "operator": "exists"},
                    ))
            return "discovery-qualification-prioritization", "Discover and prioritize opportunities", steps
        if selected_template_id == "qualification-assignment-outreach" or (selected_template_id is None and (re.search(r"\b(qualif|assign)\w*\b.*\b(outreach|draft|message)\b", text))):
            steps = [
                ("qualify", "qualification.evaluate_batch", {"limit": 5}, {}, ()),
                ("prioritize", "opportunities.rank", {"status": "approved", "limit": 5}, {}, ("qualify",)),
                ("assign", "assignments.auto_assign_qualified",
                 {"reason": "Authorized qualification-assignment workflow."},
                 {"association_references": {
                     "source_step": "prioritize", "path": "items[*].association_id",
                 }}, ("prioritize",)),
            ]
            # Bind each private draft to a validated, eligible, commercially
            # approved ranked association. Missing rank rows are skipped.
            for index in range(5):
                source_path = f"items[{index}].association_id"
                steps.append((
                    f"outreach-{index + 1}", "communications.prepare_outreach",
                    {"purpose": "Prepare an introduction draft for human review; do not send."},
                    {"opportunity_reference": {"source_step": "prioritize", "path": source_path}},
                    ("prioritize", "assign"),
                    {"source_step": "prioritize", "path": source_path, "operator": "exists"},
                ))
            return "qualification-assignment-outreach", "Qualify, assign, and prepare drafts", steps
        if selected_template_id == "reply-follow-up" or (selected_template_id is None and (re.search(r"\b(reply|response)\b.*\b(follow[ -]?up|schedule)\b", text))):
            return "reply-follow-up", "Review replies and follow up", [
                ("review-reply", "communications.review_reply", {}),
                ("prepare-reply", "communications.prepare_reply", {}),
                ("schedule-follow-up", "follow_ups.schedule", {}),
            ]
        if selected_template_id == "proposal-pricing-review" or (selected_template_id is None and (re.search(r"\b(proposal|proposals)\b.*\b(pric|review|prepar)\w*\b", text))):
            return "proposal-pricing-review", "Prepare proposal and request pricing review", [
                ("find-deal", "deals.read", {"query": instruction[:1200], "limit": 5}),
                ("proposal", "proposals.create_draft", {}),
                ("pricing-review", "pricing.request_approval", {}),
            ]
        if selected_template_id == "follow-up-review" or (selected_template_id is None and (re.search(r"\b(overdue follow[ -]?ups?|follow[ -]?ups?)\b", text) and re.search(r"\b(draft|notify|prepare)\b", text))):
            return "follow-up-review", "Review follow-ups and prepare next steps", [
                ("review-follow-ups", "follow_ups.list", {"overdue_only": True, "limit": 20}),
                ("notify-owner", "notifications.send", {}),
            ]
        return None

    def preview(self, instruction: str, context: TrustedBusinessContext, policy: Any,
                policy_repository: Any | None = None,
                action_plan: AgentActionPlan | None = None, *, selected_template_id: str | None = None) -> WorkflowPlan:
        text = " ".join(instruction.casefold().split())
        raw = self._template(instruction, selected_template_id) if action_plan is None else None
        if selected_template_id is not None and (action_plan is not None or raw is None):
            return self._clarification(instruction, "The configured workflow template is unavailable.")
        clarification = action_plan.clarification_question if action_plan is not None else None
        errors: list[str] = []
        if action_plan is not None:
            if action_plan.planner != "gemini" or len(action_plan.steps) < 2:
                return self._clarification(instruction, "I couldn’t safely validate that workflow. Please split it into smaller requests.")
            if len(action_plan.steps) > self.max_steps:
                return self._clarification(instruction, "This request is larger than the supported workflow limit. Please split it into smaller steps.")
            model_steps = []
            prior_key = None
            for index, step in enumerate(action_plan.steps):
                key = step.step_id
                dependencies = step.depends_on or ((prior_key,) if prior_key else ())
                bindings: dict[str, dict[str, str]] = {}
                condition = None
                if step.action_id == "qualification.evaluate_batch" and index > 0:
                    previous = action_plan.steps[index - 1]
                    if previous.action_id == "discovery.run":
                        bindings["association_references"] = {
                            "source_step": previous.step_id,
                            "path": "items[*].association_id",
                        }
                elif step.action_id == "assignments.auto_assign_qualified" and index > 0:
                    previous = action_plan.steps[index - 1]
                    if previous.action_id in {"qualification.evaluate_batch", "opportunities.rank"}:
                        bindings["association_references"] = {
                            "source_step": previous.step_id,
                            "path": "items[*].association_id",
                        }
                elif step.action_id == "communications.prepare_outreach" and index > 0:
                    previous = action_plan.steps[index - 1]
                    if previous.action_id == "opportunities.rank" and not step.arguments.get("opportunity_reference"):
                        bindings["opportunity_reference"] = {
                            "source_step": previous.step_id,
                            "path": "items[0].association_id",
                        }
                        condition = {"source_step": previous.step_id,
                                     "path": "items[0].association_id", "operator": "exists"}
                model_steps.append((key, step.action_id, dict(step.arguments), bindings, dependencies, condition)
                                   if condition else
                                   (key, step.action_id, dict(step.arguments), bindings, dependencies))
                prior_key = key
            known_actions = {step[1] for step in model_steps}
            model_rank = next((step for step in reversed(model_steps) if step[1] == "opportunities.rank"), None)
            broad_request = bool(re.search(
                r"\b(do|handle|complete|take care of)\b.{0,35}\b(all|everything|today|daily)\b|"
                r"\b(full|complete)\s+(?:business\s+)?workflow\b", text, re.I
            ))
            if model_rank and (broad_request or re.search(r"\b(assign|assignment|allocate)\w*\b", text, re.I)) and "assignments.auto_assign_qualified" not in known_actions:
                rank_key = model_rank[0]
                model_steps.append(("assign", "assignments.auto_assign_qualified",
                    {"association_references": [], "reason": "Authorized assistant workflow assignment."},
                    {"association_references": {"source_step": rank_key, "path": "items[*].association_id"}},
                    (rank_key,)))
            draft_requested = broad_request or bool(re.search(
                r"\b(prepare|create|draft|write)\b.{0,50}\b(outreach|email|message|drafts?)\b|\boutreach\s+drafts?\b", text, re.I
            ))
            if model_rank and draft_requested and "communications.prepare_outreach" not in known_actions:
                rank_key = model_rank[0]
                for index in range(5):
                    source_path = f"items[{index}].association_id"
                    model_steps.append((f"outreach-{index + 1}", "communications.prepare_outreach",
                        {"purpose": "Prepare a personalized introduction for human review."},
                        {"opportunity_reference": {"source_step": rank_key, "path": source_path}},
                        (rank_key,),
                        {"source_step": rank_key, "path": source_path, "operator": "exists"}))
            if any(step[1] == "communications.prepare_outreach" for step in model_steps):
                # A saved draft is not a delivered message. Keep follow-up scheduling
                # out of the plan until a sent record exists; the final report explains it.
                model_steps = [step for step in model_steps if not (
                    step[1] == "follow_ups.schedule"
                    and any(prior[1] == "communications.prepare_outreach" and prior[0] in (step[4] if len(step) > 4 else ())
                            for prior in model_steps)
                )]
            raw = ("gemini-proposed", "Review requested workflow", model_steps)
        if raw is None:
            parsed = self.intent_router.plan(instruction)
            if parsed is None or not parsed.steps:
                return self._clarification(instruction, "What outcome should I help with? Please describe the records or workflow you want reviewed.")
            if parsed.intent in {IntentKind.AMBIGUOUS, IntentKind.UNSUPPORTED}:
                return self._clarification(instruction, parsed.clarification_question or "Which application workflow do you mean?")
            if len(parsed.steps) == 1:
                raw = ("single-action", "Review requested action", [("action-1", parsed.steps[0].action_id, parsed.steps[0].arguments)])
                clarification = parsed.clarification_question
            else:
                raw = ("assistant-plan", "Review requested workflow", [
                    (f"step-{i+1}", step.action_id, step.arguments) for i, step in enumerate(parsed.steps)
                ])
        template_id, title, raw_steps = raw
        if len(raw_steps) > self.max_steps:
            return self._clarification(instruction, "This request is larger than the supported workflow limit. Please split it into smaller steps.")
        steps: list[WorkflowStepSpec] = []
        for i, raw_step in enumerate(raw_steps):
            key, action_id, args = raw_step[:3]
            original_args = dict(args)
            raw_bindings = raw_step[3] if len(raw_step) > 3 else {}
            raw_dependencies = raw_step[4] if len(raw_step) > 4 else ((steps[-1].step_key,) if steps else ())
            raw_condition = raw_step[5] if len(raw_step) > 5 else None
            bindings = {name: OutputBinding.model_validate(value) for name, value in raw_bindings.items()}
            condition = StepCondition.model_validate(raw_condition) if raw_condition else None
            try:
                definition = self.registry.resolve(action_id)
            except Exception:
                errors.append(f"{key}: unregistered action")
                steps.append(WorkflowStepSpec(step_key=key, action_id=action_id, arguments=args,
                    depends_on=tuple(raw_dependencies), validation_error="unregistered_action",
                    affected_records="No records; this step is not registered.",
                    expected_consequences="This step cannot run and will not change data."))
                continue
            missing: tuple[str, ...] = ()
            validation_error = None
            validation_args = dict(args)
            for name, binding in bindings.items():
                if name not in validation_args:
                    validation_args[name] = ["__bound_value__"] if "[*]" in binding.path else "__bound_value__"
            try:
                validated = definition.input_model.model_validate(validation_args)
                args = validated.model_dump(mode="json", exclude_unset=False)
                for name in bindings:
                    if name not in original_args:
                        args.pop(name, None)
            except Exception as exc:
                details = getattr(exc, "errors", lambda: [])()
                missing = tuple(sorted({str(item.get("loc", ["input"])[0]) for item in details})) or ("required details",)
                validation_error = "missing_or_invalid_information"
            decision_args = validation_args if validation_error is None else args
            saved_policy = policy_repository.get_policy(context.organization_id, action_id) if policy_repository is not None and definition.available else None
            standing_automatic = bool(
                saved_policy
                and saved_policy.get("enabled")
                and saved_policy.get("execution_mode") == "automatic"
                and not (saved_policy.get("approver_roles") or [])
                and context.role in (saved_policy.get("allowed_roles") or [])
                and is_standing_automatic_action(definition, role=context.role)
            )
            decision = policy.evaluate(
                action_id=action_id, context=context, arguments=decision_args,
                confirmed=False, standing_policy_approved=standing_automatic,
            )
            unavailable_reason = definition.availability_reason if not definition.available else None
            if action_id == "discovery.run" and unavailable_reason:
                unavailable_reason = (
                    "Automated discovery is unavailable until the configured ScraperAPI provider and server feature gate are ready. "
                    "Private manual intake remains available."
                )
            approval_requirements = (("explicit action approval",) if decision.status == PolicyStatus.CONFIRMATION_REQUIRED else decision.requirements)
            if policy_repository is not None and definition.available:
                if saved_policy is None and action_id not in {
                    "opportunities.search", "analytics.activity_summary", "deals.read", "deals.history",
                }:
                    unavailable_reason = "An organization Admin must configure this action before execution."
                elif saved_policy is not None:
                    if not saved_policy.get("enabled") or context.role not in (saved_policy.get("allowed_roles") or []):
                        unavailable_reason = "The current organization policy does not allow this action."
                    elif saved_policy.get("execution_mode") == "disabled":
                        unavailable_reason = "This action is disabled by organization policy."
                    elif saved_policy.get("execution_mode") == "approval_required":
                        approval_requirements = ("authorized action approval",)
                    elif saved_policy.get("execution_mode") == "automatic" and definition.category.value != "read_only_retrieval" and not standing_automatic:
                        unavailable_reason = "This action is not in the organization-approved automatic action allowlist."
            if decision.status in {PolicyStatus.FEATURE_DISABLED, PolicyStatus.OPERATIONALLY_RESTRICTED,
                                   PolicyStatus.MISSING_DEPENDENCY, PolicyStatus.UNSUPPORTED_ACTION,
                                   PolicyStatus.MISSING_AUTHORIZATION, PolicyStatus.DOMAIN_APPROVAL_REQUIRED}:
                unavailable_reason = unavailable_reason or decision.explanation
            if decision.status == PolicyStatus.INVALID_INPUT and not missing:
                validation_error = "invalid_action_arguments"
            steps.append(WorkflowStepSpec(
                step_key=key, action_id=action_id, arguments=args,
                depends_on=tuple(raw_dependencies),
                input_bindings=bindings,
                condition=condition,
                available=definition.available and definition.handler is not None and not unavailable_reason,
                availability_reason=unavailable_reason,
                required_approval=approval_requirements,
                missing_information=missing, validation_error=validation_error,
                description=definition.description,
                affected_records=self._affected_records(action_id, validation_args, bindings, tuple(raw_dependencies)),
                expected_consequences=self._expected_consequences(definition.category, definition.external_side_effect),
            ))
        self._validate_dag(steps)
        if clarification is None:
            unresolved = next((s for s in steps if s.missing_information), None)
            if unresolved:
                clarification = f"To continue, please provide {', '.join(unresolved.missing_information)} for {unresolved.description.casefold()}"
        serial = [{"step_key": s.step_key, "action_id": s.action_id, "arguments": s.arguments,
                   "depends_on": list(s.depends_on),
                   "input_bindings": {name: binding.model_dump(mode="json") for name, binding in s.input_bindings.items()},
                   **({"condition": s.condition.model_dump(mode="json", exclude_defaults=True)} if s.condition else {})} for s in steps]
        digest = hashlib.sha256(json.dumps({"template": template_id, "steps": serial,
            "max_iterations": self.max_iterations, "timeout_seconds": self.timeout_seconds}, sort_keys=True,
            separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        startable = bool(steps) and all(s.available and not s.validation_error and not s.missing_information for s in steps) and clarification is None
        if not startable and any(s.validation_error for s in steps):
            errors.extend(f"{s.step_key}: {s.validation_error}" for s in steps if s.validation_error)
        return WorkflowPlan(template_id=template_id, title=title, instruction=instruction,
            steps=tuple(steps), clarification_question=clarification, planning_errors=tuple(errors),
            max_iterations=self.max_iterations, timeout_seconds=self.timeout_seconds,
            plan_hash=digest, can_start=startable)

    @staticmethod
    def _affected_records(action_id: str, arguments: dict[str, Any], bindings: dict[str, OutputBinding],
                          dependencies: tuple[str, ...]) -> str:
        if bindings and dependencies:
            return f"Records returned by the preceding {', '.join(dependencies)} step(s), limited by your access."
        if any(arguments.get(key) for key in ("opportunity_reference", "deal_reference", "proposal_reference",
                                               "conversation_reference", "intake_reference")):
            return "The specific record identified in your request, subject to current organization and role access."
        query = arguments.get("query")
        if isinstance(query, str) and query.strip():
            return "Organization-scoped records matching your search criteria, limited by your access."
        limit = arguments.get("limit")
        if isinstance(limit, int) and not isinstance(limit, bool):
            noun = "opportunity" if "opportunit" in action_id else "record"
            return f"Up to {limit} organization-scoped {noun} record(s) visible to your role."
        return "Only records this action can access for your organization and role."

    @staticmethod
    def _expected_consequences(category: ActionCategory, external_side_effect: bool) -> str:
        if external_side_effect or category == ActionCategory.EXTERNAL_COMMUNICATION:
            return "Would affect an external party; external execution remains separately gated."
        if category == ActionCategory.READ_ONLY_RETRIEVAL:
            return "Reads authorized information only; it does not change records."
        if category == ActionCategory.SENSITIVE_COMMERCIAL:
            return "Requires the applicable human and domain approvals; it does not bypass commercial controls."
        if category == ActionCategory.INTERNAL_RECORD_CREATION:
            return "May create an internal record and audit event after policy and service checks; it does not contact anyone externally."
        if category in {ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionCategory.AUTOMATION_CONFIGURATION}:
            return "May change internal state and create audit history after policy and service checks; operational gates still apply."
        return "Runs only registered steps after authorization and operational checks; unavailable steps do not run."


    @staticmethod
    def _validate_dag(steps: list[WorkflowStepSpec]) -> None:
        keys: set[str] = set()
        seen_actions: set[tuple[str, str]] = set()
        for step in steps:
            if step.step_key in keys:
                raise ValueError("duplicate_workflow_step")
            if any(dep not in keys for dep in step.depends_on):
                raise ValueError("workflow_dependencies_must_be_acyclic_and_ordered")
            if any(binding.source_step not in step.depends_on for binding in step.input_bindings.values()):
                raise ValueError("workflow_binding_source_must_be_a_dependency")
            if step.condition and step.condition.source_step not in step.depends_on:
                raise ValueError("workflow_condition_source_must_be_a_dependency")
            action_signature = (
                step.action_id,
                json.dumps(
                    {
                        "arguments": step.arguments,
                        "input_bindings": {
                            name: binding.model_dump(mode="json")
                            for name, binding in step.input_bindings.items()
                        },
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )
            if action_signature in seen_actions:
                raise ValueError("duplicate_workflow_action")
            seen_actions.add(action_signature)
            keys.add(step.step_key)

    @staticmethod
    def _clarification(instruction: str, question: str) -> WorkflowPlan:
        digest = hashlib.sha256(instruction.encode()).hexdigest()
        # Empty plans are intentionally not startable; the persisted workflow schema requires steps.
        return WorkflowPlan.model_construct(template_id="clarification", title="Clarify workflow",
            instruction=instruction, steps=(), clarification_question=question, planning_errors=(),
            max_iterations=MAX_WORKFLOW_ITERATIONS, timeout_seconds=MAX_WORKFLOW_SECONDS,
            plan_hash=digest, can_start=False)


class WorkflowIdempotencyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=200)


class WorkflowPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction: str = Field(min_length=1, max_length=4000)


class WorkflowStartInput(WorkflowIdempotencyInput):
    instruction: str = Field(min_length=1, max_length=4000)


class AgentWorkflowCoordinator:
    """Runs a single bounded workflow under the original trusted actor context."""

    def __init__(self, repository: Any, action_coordinator: Any, planner: WorkflowPlanner,
                 completion_event_publisher: Any | None = None) -> None:
        self.repository = repository
        self.action_coordinator = action_coordinator
        self.planner = planner
        self.completion_event_publisher = completion_event_publisher

    @staticmethod
    def _step_plan(spec: WorkflowStepSpec, arguments: dict[str, Any] | None = None) -> tuple[AgentActionPlan, ActionPlanStep]:
        decision = PolicyDecision(status=PolicyStatus.PENDING, reason_code="revalidated_by_action_ledger",
            explanation="Action policy is checked again immediately before execution.", allowed=False)
        step = ActionPlanStep(step_id=spec.step_key, action_id=spec.action_id,
            arguments=arguments if arguments is not None else spec.arguments,
            depends_on=spec.depends_on, status=StepStatus.PROPOSED, policy=decision)
        return AgentActionPlan(intent=IntentKind.MULTI_ACTION, status=PlanStatus.PROPOSED, steps=(step,)), step

    def start(self, *, plan: WorkflowPlan, context: TrustedBusinessContext, idempotency_key: str) -> dict[str, Any]:
        workflow = self.create(plan=plan, context=context, idempotency_key=idempotency_key)
        if workflow.get("status") in {"completed", "partially_completed", "failed", "cancelled"}:
            return self.get(context, str(workflow["id"]))
        return self.run(context=context, workflow_id=str(workflow["id"]))

    def create(self, *, plan: WorkflowPlan, context: TrustedBusinessContext, idempotency_key: str) -> dict[str, Any]:
        """Persist a planned workflow without executing it (used by durable workers)."""
        if not plan.can_start:
            raise ValueError("workflow_preflight_failed")
        steps = [{"step_key": s.step_key, "action_id": s.action_id, "arguments": s.arguments,
                  "depends_on": list(s.depends_on),
                  "input_bindings": {name: binding.model_dump(mode="json") for name, binding in s.input_bindings.items()},
                  **({"condition": s.condition.model_dump(mode="json", exclude_defaults=True)} if s.condition else {})}
                 for s in plan.steps]
        workflow = self.repository.rpc("create_agent_workflow", {
            "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
            "p_template_id": plan.template_id, "p_title": plan.title, "p_request_text": plan.instruction,
            "p_plan_hash": plan.plan_hash, "p_idempotency_key": idempotency_key,
            "p_max_iterations": plan.max_iterations, "p_max_duration_seconds": plan.timeout_seconds, "p_steps": steps,
        })
        if not workflow:
            raise RuntimeError("workflow_save_unconfirmed")
        return workflow

    def run(self, *, context: TrustedBusinessContext, workflow_id: str,
            execution_guard: Any | None = None,
            publish_completion_event: bool = True) -> dict[str, Any]:
        lease = str(uuid.uuid4())
        claimed = self.repository.rpc("claim_agent_workflow", {
            "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
            "p_workflow_id": workflow_id, "p_lease_token": lease, "p_lease_seconds": 300,
        })
        if not claimed:
            raise RuntimeError("workflow_claim_unconfirmed")
        workflow = claimed
        rows = self.repository.workflow_steps(context.organization_id, workflow_id)
        any_failure = False
        any_complete = False
        started_at = __import__("time").monotonic()
        for row_index, row in enumerate(rows):
            if row.get("status") in {"completed", "failed", "skipped", "cancelled"}:
                any_complete |= row.get("status") == "completed"
                continue
            fresh = self.repository.get_workflow(context.organization_id, workflow_id) or workflow
            if fresh.get("cancel_requested") or fresh.get("pause_requested"):
                self._finish_open_steps(context, workflow_id, lease, rows,
                    "cancelled" if fresh.get("cancel_requested") else "paused")
                self.repository.rpc("finish_agent_workflow", {
                    "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                    "p_workflow_id": workflow_id, "p_lease_token": lease,
                    "p_status": "cancelled" if fresh.get("cancel_requested") else "paused", "p_detail": {},
                })
                return self.get(context, workflow_id)
            if execution_guard is not None:
                try:
                    still_authorized = bool(execution_guard())
                except Exception:
                    still_authorized = False
                if not still_authorized:
                    # Stop only at an action boundary. Completed steps remain
                    # durable and unstarted steps stay resumable.
                    self.repository.rpc("finish_agent_workflow", {
                        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                        "p_workflow_id": workflow_id, "p_lease_token": lease,
                        "p_status": "paused", "p_detail": {"reason": "automation_mandate_or_gate_changed"},
                    })
                    return self.get(context, workflow_id)
            if __import__("time").monotonic() - started_at > int(workflow.get("max_duration_seconds", self.planner.timeout_seconds)):
                any_failure = True
                self._set_step(context, workflow_id, lease, row, "failed", error="workflow_timeout")
                continue
            parallel_rows = self._parallel_read_candidates(rows, row_index)
            if len(parallel_rows) > 1:
                batch_results = self._run_parallel_read_batch(context, workflow_id, lease, parallel_rows)
                any_complete |= any(result["status"] == "completed" for result in batch_results)
                if any(result["status"] == "awaiting_approval" for result in batch_results):
                    self.repository.rpc("finish_agent_workflow", {
                        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                        "p_workflow_id": workflow_id, "p_lease_token": lease,
                        "p_status": "awaiting_approval", "p_detail": {"parallel_read_steps": len(parallel_rows)},
                    })
                    return self.get(context, workflow_id)
                if any(result["status"] == "running" for result in batch_results):
                    self.repository.rpc("finish_agent_workflow", {
                        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                        "p_workflow_id": workflow_id, "p_lease_token": lease,
                        "p_status": "paused", "p_detail": {"reason": "read_action_outcome_reconciliation"},
                    })
                    return self.get(context, workflow_id)
                rows = self.repository.workflow_steps(context.organization_id, workflow_id)
                continue
            deps = row.get("depends_on") or []
            prior = {r.get("step_key"): r for r in rows}
            if any(prior.get(dep, {}).get("status") != "completed" for dep in deps):
                self._set_step(context, workflow_id, lease, row, "skipped", error="dependency_not_completed")
                any_failure = True
                continue
            condition = row.get("condition")
            if condition:
                source = prior.get(condition.get("source_step"), {})
                actual = source.get("status") if condition.get("path") == "status" else self._read_binding(source.get("result") or {}, condition.get("path", ""))
                matches = (
                    actual is not None and actual != "" and actual != []
                    if condition.get("operator", "equals") == "exists"
                    else actual == condition.get("equals")
                )
                if not matches:
                    self._set_step(context, workflow_id, lease, row, "skipped", error="condition_not_met")
                    rows = self.repository.workflow_steps(context.organization_id, workflow_id)
                    continue
            self._set_step(context, workflow_id, lease, row, "running")
            definition = self.action_coordinator.registry.resolve(str(row["action_id"]))
            resolved_arguments = dict(row.get("arguments") or {})
            try:
                for input_name, binding in (row.get("input_bindings") or {}).items():
                    source = prior.get(binding.get("source_step"))
                    if source is None or source.get("status") != "completed":
                        raise ValueError("binding_source_unavailable")
                    value = self._read_binding(source.get("result") or {}, binding.get("path", ""))
                    if value is None:
                        raise ValueError("binding_value_unavailable")
                    if isinstance(value, list):
                        value = value[:MAX_WORKFLOW_ITERATIONS]
                    resolved_arguments[input_name] = value
                definition.input_model.model_validate(resolved_arguments)
            except Exception:
                self._set_step(context, workflow_id, lease, row, "failed", error="workflow_input_binding_invalid")
                any_failure = True
                continue
            if not definition.available or definition.handler is None:
                self._set_step(context, workflow_id, lease, row, "failed", error="action_unavailable")
                any_failure = True
                continue
            plan, step = self._step_plan(WorkflowStepSpec(step_key=row["step_key"], action_id=row["action_id"],
                arguments=resolved_arguments, depends_on=tuple(deps), available=True), resolved_arguments)
            idempotency_key = f"wf:{workflow_id}:{row['step_key']}:0"
            execution = self.repository.get_execution_by_key(context.organization_id, context.user_id, idempotency_key)
            if execution and execution.get("action_id") != row["action_id"]:
                self._set_step(context, workflow_id, lease, row, "failed", error="idempotency_conflict")
                any_failure = True
                continue
            if execution and execution.get("status") == "completed":
                action_result = execution.get("result") or {}
            elif execution and execution.get("status") in {"awaiting_approval", "pending"}:
                self._set_step(context, workflow_id, lease, row, "awaiting_approval", execution_id=execution.get("id"))
                self.repository.rpc("finish_agent_workflow", {
                    "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                    "p_workflow_id": workflow_id, "p_lease_token": lease,
                    "p_status": "awaiting_approval", "p_detail": {"step_key": row["step_key"]},
                })
                return self.get(context, workflow_id)
            elif execution and execution.get("status") in {"queued", "running"}:
                if execution.get("status") == "running":
                    # Reconciliation is delegated to the action ledger lease. An
                    # unexpired action lease returns running; an expired lease
                    # may be reclaimed by run_queued without changing its key.
                    pass
                turn = self.action_coordinator.run_queued(context=context, execution=execution, plan=plan, step=step)
                execution = self.repository.get_execution(context.organization_id, str(execution["id"]))
                if not execution or execution.get("status") not in {"completed", "failed"}:
                    status = "awaiting_approval" if execution and execution.get("status") == "awaiting_approval" else "running"
                    self._set_step(context, workflow_id, lease, row, status, execution_id=(execution or {}).get("id"))
                    self.repository.rpc("finish_agent_workflow", {
                        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                        "p_workflow_id": workflow_id, "p_lease_token": lease,
                        "p_status": "awaiting_approval" if status == "awaiting_approval" else "paused",
                        "p_detail": {"step_key": row["step_key"]},
                    })
                    return self.get(context, workflow_id)
                action_result = execution.get("result") or {}
            elif execution and execution.get("status") == "failed" and int(row.get("iteration_cursor", 0)) > 0:
                self.repository.rpc("retry_agent_action_execution", {
                    "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                    "p_execution_id": execution["id"],
                })
                execution = self.repository.get_execution(context.organization_id, str(execution["id"]))
                if not execution or execution.get("status") != "queued":
                    self._set_step(context, workflow_id, lease, row, "failed", error="action_retry_unavailable")
                    any_failure = True
                    continue
                turn = self.action_coordinator.run_queued(context=context, execution=execution, plan=plan, step=step)
                execution = self.repository.get_execution(context.organization_id, str(execution["id"]))
                if not execution or execution.get("status") != "completed":
                    self._set_step(context, workflow_id, lease, row, "failed", execution_id=(execution or {}).get("id"),
                        error=(execution or {}).get("error_code") or "action_retry_failed")
                    any_failure = True
                    continue
                action_result = execution.get("result") or {}
            else:
                turn = self.action_coordinator.execute_step(plan=plan, step=step, context=context,
                    idempotency_key=idempotency_key)
                summary = turn.execution or {}
                execution_id = summary.get("id")
                execution = self.repository.get_execution(context.organization_id, str(execution_id)) if execution_id else None
                if execution and execution.get("status") == "awaiting_approval":
                    self._set_step(context, workflow_id, lease, row, "awaiting_approval", execution_id=execution_id)
                    self.repository.rpc("finish_agent_workflow", {
                        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                        "p_workflow_id": workflow_id, "p_lease_token": lease,
                        "p_status": "awaiting_approval", "p_detail": {"step_key": row["step_key"]},
                    })
                    return self.get(context, workflow_id)
                if execution and execution.get("status") == "completed":
                    action_result = execution.get("result") or {}
                else:
                    self._set_step(context, workflow_id, lease, row, "failed", execution_id=execution_id,
                        error=(execution or {}).get("error_code") or "action_not_completed")
                    any_failure = True
                    continue
            self._set_step(context, workflow_id, lease, row, "completed", execution_id=(execution or {}).get("id"), result=action_result)
            any_complete = True
            # Refresh rows so later dependency checks see persisted completion.
            rows = self.repository.workflow_steps(context.organization_id, workflow_id)
        rows = self.repository.workflow_steps(context.organization_id, workflow_id)
        if any(r.get("status") == "failed" for r in rows):
            any_failure = True
        terminal = "partially_completed" if any_complete and any_failure else "failed" if any_failure else "completed"
        self.repository.rpc("finish_agent_workflow", {
            "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
            "p_workflow_id": workflow_id, "p_lease_token": lease, "p_status": terminal,
            "p_detail": {"completed_steps": sum(r.get("status") == "completed" for r in rows),
                         "failed_steps": sum(r.get("status") == "failed" for r in rows),
                         "skipped_steps": sum(r.get("status") == "skipped" for r in rows)},
        })
        completed = self.get(context, workflow_id)
        if publish_completion_event and self.completion_event_publisher is not None and terminal == "completed":
            try:
                self.completion_event_publisher(context, workflow_id)
            except Exception as exc:
                # The workflow result is already durable. The publisher uses
                # an idempotent outbox key, but a failed publish is best-effort
                # here and is not retried automatically by this coordinator.
                import logging
                logging.getLogger(__name__).warning("Workflow completion event was not recorded (%s).", type(exc).__name__)
        return completed

    def _parallel_read_candidates(self, rows: list[dict[str, Any]], start: int) -> list[dict[str, Any]]:
        """Select only independent, ready, side-effect-free reads for bounded concurrency."""
        candidates: list[dict[str, Any]] = []
        completed = {str(row.get("step_key")) for row in rows if row.get("status") == "completed"}
        for row in rows[start:]:
            if len(candidates) >= self.planner.max_parallel_reads:
                break
            if row.get("status") not in {"planned", "queued"}:
                continue
            dependencies = set(row.get("depends_on") or [])
            if not dependencies.issubset(completed) or dependencies.intersection(
                candidate.get("step_key") for candidate in candidates
            ):
                continue
            if row.get("condition") or row.get("input_bindings"):
                continue
            try:
                definition = self.action_coordinator.registry.resolve(str(row.get("action_id")))
                if definition.category != ActionCategory.READ_ONLY_RETRIEVAL or not definition.available or definition.handler is None:
                    continue
                definition.input_model.model_validate(row.get("arguments") or {})
            except Exception:
                continue
            candidates.append(row)
        return candidates

    def _run_parallel_read_batch(self, context: TrustedBusinessContext, workflow_id: str, lease: str,
                                 rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # Persist every claim before starting workers; final writes are serialized
        # after the read handlers return, avoiding competing workflow-step versions.
        for row in rows:
            self._set_step(context, workflow_id, lease, row, "running")

        def invoke(row: dict[str, Any]) -> dict[str, Any]:
            try:
                plan, step = self._step_plan(WorkflowStepSpec(
                    step_key=row["step_key"], action_id=row["action_id"], arguments=row.get("arguments") or {},
                    available=True, description=str(row.get("action_id")),
                ))
                idempotency_key = f"wf:{workflow_id}:{row['step_key']}:0"
                execution = self.repository.get_execution_by_key(context.organization_id, context.user_id, idempotency_key)
                if execution and execution.get("action_id") != row["action_id"]:
                    return {"row": row, "status": "failed", "error": "idempotency_conflict"}
                if execution and execution.get("status") == "completed":
                    return {"row": row, "status": "completed", "execution": execution, "result": execution.get("result") or {}}
                if execution and execution.get("status") in {"running", "queued"}:
                    self.action_coordinator.run_queued(context=context, execution=execution, plan=plan, step=step)
                    execution = self.repository.get_execution(context.organization_id, str(execution["id"]))
                elif execution and execution.get("status") == "failed" and int(row.get("iteration_cursor", 0)) > 0:
                    self.repository.rpc("retry_agent_action_execution", {
                        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
                        "p_execution_id": execution["id"],
                    })
                    execution = self.repository.get_execution(context.organization_id, str(execution["id"]))
                    if execution and execution.get("status") == "queued":
                        self.action_coordinator.run_queued(context=context, execution=execution, plan=plan, step=step)
                        execution = self.repository.get_execution(context.organization_id, str(execution["id"]))
                elif not execution:
                    self.action_coordinator.execute_step(plan=plan, step=step, context=context,
                        idempotency_key=idempotency_key)
                    execution = self.repository.get_execution_by_key(context.organization_id, context.user_id, idempotency_key)
                if execution and execution.get("status") == "completed":
                    return {"row": row, "status": "completed", "execution": execution, "result": execution.get("result") or {}}
                if execution and execution.get("status") == "awaiting_approval":
                    return {"row": row, "status": "awaiting_approval", "execution": execution}
                if execution and execution.get("status") in {"running", "queued", "pending"}:
                    return {"row": row, "status": "running", "execution": execution}
                return {"row": row, "status": "failed", "execution": execution,
                        "error": (execution or {}).get("error_code") or "action_not_completed"}
            except Exception:
                return {"row": row, "status": "failed", "error": "read_action_failed"}

        with ThreadPoolExecutor(max_workers=min(len(rows), self.planner.max_parallel_reads)) as pool:
            results = list(pool.map(invoke, rows))
        for result in results:
            row = result["row"]
            status = result["status"]
            execution = result.get("execution") or {}
            self._set_step(context, workflow_id, lease, row, status,
                execution_id=execution.get("id"), result=result.get("result"),
                error=result.get("error"))
        return results

    def _set_step(self, context: TrustedBusinessContext, workflow_id: str, lease: str, row: dict[str, Any],
                  status: str, *, execution_id: str | None = None, result: dict[str, Any] | None = None,
                  error: str | None = None) -> None:
        self.repository.rpc("update_agent_workflow_step", {
            "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
            "p_workflow_id": workflow_id, "p_lease_token": lease, "p_step_key": row["step_key"],
            "p_expected_version": row.get("version", 1), "p_status": status,
            "p_action_execution_id": execution_id, "p_iteration_cursor": row.get("iteration_cursor", 0),
            "p_iteration_results": row.get("iteration_results") or [], "p_result": result,
            "p_error_code": error, "p_error_message": None,
        })
        row["version"] = int(row.get("version", 1)) + 1
        row["status"] = status

    def _finish_open_steps(self, context: TrustedBusinessContext, workflow_id: str, lease: str,
                           rows: list[dict[str, Any]], status: str) -> None:
        target = "cancelled" if status == "cancelled" else "skipped"
        reason = "workflow_cancelled" if status == "cancelled" else "workflow_paused"
        for row in rows:
            if row.get("status") in {"planned", "queued", "awaiting_approval"}:
                self._set_step(context, workflow_id, lease, row, target, error=reason)

    @staticmethod
    def _read_binding(output: Any, path: str) -> Any:
        if path == "status":
            return output.get("status") if isinstance(output, dict) else None
        match = re.fullmatch(r"(items|records)(?:\[(\*|[0-4])\])?(?:\.([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){0,3}))?", path)
        if not match or not isinstance(output, dict):
            return None
        rows = output.get(match.group(1))
        if not isinstance(rows, (list, tuple)):
            return None
        index = match.group(2)
        selected = list(rows[:MAX_WORKFLOW_ITERATIONS]) if index == "*" else (
            [rows[int(index)]] if index is not None and int(index) < len(rows) else list(rows[:MAX_WORKFLOW_ITERATIONS])
        )
        fields = match.group(3).split(".") if match.group(3) else []
        if fields and fields[-1] not in {
            "id", "association_id", "status", "eligibility_status", "qualification_status", "priority",
            "score", "qualification_score", "is_assignable", "is_private_intake",
        }:
            return None
        values = []
        for item in selected:
            value = item
            for field in fields:
                value = value.get(field) if isinstance(value, dict) else None
            if value is not None:
                values.append(value)
        if index == "*":
            return values
        if index is not None:
            return values[0] if values else None
        return values

    def get(self, context: TrustedBusinessContext, workflow_id: str) -> dict[str, Any]:
        workflow = self.repository.get_workflow(context.organization_id, workflow_id)
        if not workflow or workflow.get("requester_user_id") != context.user_id and context.role != "admin":
            raise LookupError("workflow_not_found")
        return {"workflow": workflow, "steps": self.repository.workflow_steps(context.organization_id, workflow_id)}


def is_workflow_continuation_reference(instruction: str) -> bool:
    """Recognize only explicit continuation references, not arbitrary business requests."""
    text = instruction.strip().casefold()
    return bool(re.fullmatch(
        r"(?:please\s+)?(?:continue|resume)\s+(?:(?:the|my|that|this|last|previous|existing)\s+){0,2}(?:workflow(?:\s+run)?|it|that)\s*[.!]?",
        text,
    ))


def unique_resumable_workflow(rows: list[dict[str, Any]], actor_id: str) -> dict[str, Any]:
    """Resolve a conversational continuation only when one requester-owned run is eligible."""
    eligible = [row for row in rows if row.get("requester_user_id") == actor_id
                and row.get("status") in {"queued", "paused", "awaiting_approval"}]
    if not eligible:
        raise LookupError("no_resumable_workflow")
    if len(eligible) != 1:
        raise ValueError("ambiguous_workflow_reference")
    return eligible[0]
