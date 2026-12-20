"""Central fail-closed authorization and operational policy for agent actions."""

from __future__ import annotations

from collections.abc import Mapping, Set
from typing import Any

from pydantic import ValidationError

from ..business_ops.authorization import require_context
from ..business_ops.context import TrustedBusinessContext
from .models import ActionCategory, PolicyDecision, PolicyStatus
from .registry import AgentActionRegistry, UnknownActionError


# This is the only set eligible for an organization Admin's versioned standing
# automatic policy. The database migration enforces the same allowlist. Each
# handler creates internal records only; external message dispatch, deal/pricing
# decisions, and automation control are intentionally excluded.
STANDING_AUTOMATIC_ACTIONS = {
    "discovery.run": ActionCategory.INTERNAL_RECORD_CREATION,
    "qualification.evaluate": ActionCategory.WORKFLOW_EXECUTION,
    "qualification.evaluate_batch": ActionCategory.WORKFLOW_EXECUTION,
    "assignments.auto_assign_qualified": ActionCategory.WORKFLOW_EXECUTION,
    "communications.prepare_outreach": ActionCategory.INTERNAL_RECORD_CREATION,
    "follow_ups.schedule": ActionCategory.INTERNAL_RECORD_CREATION,
}


def is_standing_automatic_action(definition: Any, *, role: str) -> bool:
    """Check registry metadata and trusted role against the bounded allowlist."""
    return bool(
        role == "admin"
        and definition.action_id in STANDING_AUTOMATIC_ACTIONS
        and definition.category == STANDING_AUTOMATIC_ACTIONS[definition.action_id]
        and definition.available
        and definition.handler is not None
        and definition.approval_execution_enabled
        and not definition.external_side_effect
        and not definition.domain_approvals
    )


class AgentActionPolicy:
    """Evaluates action metadata against trusted membership and explicit gates."""

    def __init__(
        self,
        registry: AgentActionRegistry,
        *,
        feature_gates: Mapping[str, bool] | None = None,
        approved_domain_actions: Set[str] | None = None,
        approved_external_actions: Set[str] | None = None,
    ) -> None:
        self._registry = registry
        self._feature_gates = dict(feature_gates or {})
        self._approved_domain_actions = frozenset(approved_domain_actions or ())
        # Batch A deliberately has no external-action approval grants.
        self._approved_external_actions = frozenset(approved_external_actions or ())

    def evaluate(
        self,
        *,
        action_id: str,
        context: TrustedBusinessContext | None,
        arguments: Any = None,
        confirmed: bool = False,
        standing_policy_approved: bool = False,
        invocation_mode: str = "natural_language",
    ) -> PolicyDecision:
        try:
            definition = self._registry.resolve(action_id)
        except UnknownActionError:
            return self._decision(
                PolicyStatus.UNSUPPORTED_ACTION, "unknown_action",
                "This action is not registered.", allowed=False,
            )
        if definition is None:
            return self._decision(
                PolicyStatus.UNSUPPORTED_ACTION, "unknown_action",
                "This action is not registered.", allowed=False,
            )
        try:
            verified = require_context(context)
        except Exception:
            return self._decision(
                PolicyStatus.MISSING_AUTHORIZATION, "trusted_context_required",
                "A verified organization membership is required.", allowed=False,
            )
        if verified.role not in definition.allowed_roles:
            return self._decision(
                PolicyStatus.MISSING_AUTHORIZATION, "role_not_authorized",
                "Your organization role cannot perform this action.", allowed=False,
            )
        if invocation_mode not in {mode.value for mode in definition.invocation_modes}:
            return self._decision(
                PolicyStatus.UNSUPPORTED_ACTION, "invocation_mode_not_supported",
                "This action is not available through this invocation mode.", allowed=False,
            )
        try:
            validated = definition.input_model.model_validate(arguments or {})
        except (ValidationError, TypeError, ValueError):
            return self._decision(
                PolicyStatus.INVALID_INPUT, "invalid_action_arguments",
                "The action arguments do not match the required input.", allowed=False,
            )

        unmet: list[str] = []
        for gate in definition.operational_feature_gates:
            if self._feature_gates.get(gate) is not True:
                unmet.append(f"feature_gate:{gate}")
        if unmet:
            return self._decision(
                PolicyStatus.FEATURE_DISABLED, "required_feature_disabled",
                "A required operational feature is disabled.", allowed=False,
                requirements=tuple(unmet),
            )

        if definition.external_side_effect and action_id not in self._approved_external_actions:
            return self._decision(
                PolicyStatus.OPERATIONALLY_RESTRICTED, "external_action_not_approved",
                "External actions are disabled until their separate operational approval is complete.",
                allowed=False, requirements=("external_operational_approval",),
            )

        missing_approvals = tuple(
            approval for approval in definition.domain_approvals
            if f"{action_id}:{approval}" not in self._approved_domain_actions
        )
        if missing_approvals:
            return self._decision(
                PolicyStatus.DOMAIN_APPROVAL_REQUIRED, "domain_approval_required",
                "This action requires the applicable human domain approval.",
                allowed=False, requirements=missing_approvals,
            )

        if (definition.confirmation_required or definition.category != ActionCategory.READ_ONLY_RETRIEVAL) and not confirmed:
            if not (standing_policy_approved and is_standing_automatic_action(definition, role=verified.role)):
                return self._decision(
                    PolicyStatus.CONFIRMATION_REQUIRED, "explicit_confirmation_required",
                    "Confirm this action before it can be considered for execution.",
                    allowed=False, requirements=("user_confirmation",),
                )

        if not definition.available:
            return self._decision(
                PolicyStatus.MISSING_DEPENDENCY, "action_handler_unavailable",
                "The action is recognized, but its verified execution handler is not available.",
                allowed=False, requirements=(definition.availability_reason or "verified_handler",),
            )
        if arguments is not None and not isinstance(validated, definition.input_model):
            return self._decision(
                PolicyStatus.INVALID_INPUT, "invalid_action_arguments",
                "The action arguments do not match the required input.", allowed=False,
            )
        reason = "standing_admin_policy" if standing_policy_approved else "authorized_action"
        explanation = (
            "The action is authorized by the organization's active Admin-approved policy."
            if standing_policy_approved else "The action is authorized and its verified handler is available."
        )
        return self._decision(PolicyStatus.ALLOWED, reason, explanation, allowed=True)

    @staticmethod
    def _decision(
        status: PolicyStatus, reason_code: str, explanation: str, *,
        allowed: bool, requirements: tuple[str, ...] = (),
    ) -> PolicyDecision:
        return PolicyDecision(
            status=status, reason_code=reason_code, explanation=explanation,
            requirements=requirements, allowed=allowed,
        )
