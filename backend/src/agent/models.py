"""Typed contracts for action metadata, plans, policy, and execution."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ActionCategory(str, Enum):
    READ_ONLY_RETRIEVAL = "read_only_retrieval"
    INTERNAL_RECORD_CREATION = "internal_record_creation"
    INTERNAL_RECORD_MODIFICATION = "internal_record_modification"
    WORKFLOW_EXECUTION = "workflow_execution"
    AUTOMATION_CONFIGURATION = "automation_configuration"
    EXTERNAL_COMMUNICATION = "external_communication"
    SENSITIVE_COMMERCIAL = "sensitive_commercial"


class ActionRisk(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class InvocationMode(str, Enum):
    NATURAL_LANGUAGE = "natural_language"
    SCHEDULED = "scheduled"
    USER_INTERFACE = "user_interface"


class IntentKind(str, Enum):
    CONVERSATIONAL = "conversational"
    APPLICATION_INFORMATION = "application_information"
    SINGLE_ACTION = "single_action"
    MULTI_ACTION = "multi_action"
    AUTOMATION_CONFIGURATION = "automation_configuration"
    AUTOMATION_CONTROL = "automation_control"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED = "unsupported"


class PlanStatus(str, Enum):
    PROPOSED = "proposed"
    UNAVAILABLE = "unavailable"
    APPROVAL_REQUIRED = "approval_required"
    EXECUTABLE = "executable"
    COMPLETED = "completed"
    FAILED = "failed"
    CLARIFICATION_REQUIRED = "clarification_required"


class StepStatus(str, Enum):
    PROPOSED = "proposed"
    UNAVAILABLE = "unavailable"
    APPROVAL_REQUIRED = "approval_required"
    EXECUTABLE = "executable"
    COMPLETED = "completed"
    FAILED = "failed"


class PolicyStatus(str, Enum):
    PENDING = "pending"
    ALLOWED = "allowed"
    CONFIRMATION_REQUIRED = "confirmation_required"
    DOMAIN_APPROVAL_REQUIRED = "domain_approval_required"
    MISSING_AUTHORIZATION = "missing_authorization"
    FEATURE_DISABLED = "feature_disabled"
    OPERATIONALLY_RESTRICTED = "operationally_restricted"
    UNSUPPORTED_ACTION = "unsupported_action"
    INVALID_INPUT = "invalid_input"
    MISSING_DEPENDENCY = "missing_dependency"


class PolicyDecision(StrictModel):
    status: PolicyStatus
    reason_code: str = Field(min_length=1, max_length=80)
    explanation: str = Field(min_length=1, max_length=400)
    requirements: tuple[str, ...] = ()
    allowed: bool


class ActionPlanStep(StrictModel):
    step_id: str = Field(min_length=1, max_length=80)
    action_id: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    depends_on: tuple[str, ...] = ()
    status: StepStatus
    policy: PolicyDecision
    missing_information: tuple[str, ...] = ()
    ambiguity: tuple[str, ...] = ()
    execution_result: dict[str, Any] | None = None


class AgentActionPlan(StrictModel):
    intent: IntentKind
    status: PlanStatus
    steps: tuple[ActionPlanStep, ...] = ()
    clarification_question: str | None = Field(default=None, max_length=400)
    validation_errors: tuple[str, ...] = ()
    planner: Literal["local", "gemini", "none"] = "local"


class ActionExecutionResult(StrictModel):
    action_id: str
    status: Literal["completed", "denied", "failed"]
    output: dict[str, Any] | None = None
    reason_code: str | None = None
    explanation: str | None = None


class ActionCatalogEntry(StrictModel):
    action_id: str
    name: str
    description: str
    category: ActionCategory
    risk: ActionRisk
    required_authorization_capability: str
    allowed_roles: tuple[str, ...]
    invocation_modes: tuple[InvocationMode, ...]
    confirmation_required: bool
    domain_approvals: tuple[str, ...]
    operational_feature_gates: tuple[str, ...]
    idempotency_required: bool
    external_side_effect: bool
    available: bool
    availability_reason: str | None = None
