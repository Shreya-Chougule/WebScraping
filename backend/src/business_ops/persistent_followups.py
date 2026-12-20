"""Context-bound RPC adapter for durable follow-up lifecycle records.

The injected Supabase-compatible client is never initialized here. Database
functions own atomic state changes and repeat organization/membership checks;
this adapter supplies actor and tenant only from verified request context.
It intentionally does not schedule or dispatch messages.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from .authorization import require_context
from .context import TrustedBusinessContext


class PersistentFollowUpError(RuntimeError):
    """A persistence capability failed or returned an invalid response."""


class PersistentFollowUpRPCAdapter:
    """Expose only the follow-up/reminder/escalation RPCs from migration 10."""

    is_persistent = True

    def __init__(self, *, client: Any, bound_organization_id: str) -> None:
        if not callable(getattr(client, "rpc", None)):
            raise ValueError("An injected RPC-capable database client is required.")
        if not isinstance(bound_organization_id, str) or not bound_organization_id.strip():
            raise ValueError("A verified organization binding is required.")
        self._client = client
        self._organization_id = bound_organization_id
        self.bound_organization_id = bound_organization_id

    def _context(self, context: TrustedBusinessContext) -> TrustedBusinessContext:
        verified = require_context(context)
        if verified.organization_id != self._organization_id:
            raise PermissionError("Persistence organization does not match verified membership.")
        if verified.role not in {"admin", "employee"}:
            raise PermissionError("This operation is unavailable for the verified role.")
        return verified

    def _call(self, name: str, params: Mapping[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.rpc(name, dict(params)).execute()
        except Exception as exc:
            # Avoid echoing database errors, which can include query metadata.
            raise PersistentFollowUpError("Follow-up persistence is unavailable.") from exc
        if getattr(response, "error", None):
            raise PersistentFollowUpError("Follow-up persistence is unavailable.")
        data = getattr(response, "data", None)
        if isinstance(data, list):
            data = data[0] if len(data) == 1 else None
        if not isinstance(data, Mapping):
            raise PersistentFollowUpError("Follow-up persistence returned an invalid response.")
        return dict(data)

    def create_follow_up(
        self,
        *,
        context: TrustedBusinessContext,
        follow_up_id: Optional[str],
        opportunity_id: str,
        contact_id: str,
        conversation_id: str,
        confirmed_outbound_message_id: str,
        due_at: str,
        idempotency_key: str,
        data: Mapping[str, Any],
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("create_business_follow_up", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_follow_up_id": follow_up_id,
            "p_opportunity_id": opportunity_id,
            "p_contact_id": contact_id,
            "p_conversation_id": conversation_id,
            "p_confirmed_outbound_message_id": confirmed_outbound_message_id,
            "p_due_at": due_at,
            "p_idempotency_key": idempotency_key,
            "p_data": dict(data),
        })

    def transition_follow_up(
        self,
        *,
        context: TrustedBusinessContext,
        follow_up_id: str,
        action: str,
        idempotency_key: str,
        reason: Optional[str] = None,
        confirmed_follow_up_message_id: Optional[str] = None,
        failure: Optional[str] = None,
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("transition_business_follow_up", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_follow_up_id": follow_up_id,
            "p_action": action,
            "p_idempotency_key": idempotency_key,
            "p_reason": reason,
            "p_confirmed_follow_up_message_id": confirmed_follow_up_message_id,
            "p_failure": failure,
        })

    def update_follow_up_task(
        self, *, context: TrustedBusinessContext, follow_up_id: str,
        expected_updated_at: str, due_at: Optional[str], data_patch: Mapping[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("update_business_follow_up_task", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_follow_up_id": follow_up_id,
            "p_expected_updated_at": expected_updated_at,
            "p_due_at": due_at,
            "p_data_patch": dict(data_patch),
            "p_idempotency_key": idempotency_key,
        })

    def create_reminder(
        self,
        *,
        context: TrustedBusinessContext,
        reminder_id: Optional[str],
        opportunity_id: str,
        recipient_id: str,
        reminder_type: str,
        data: Mapping[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("create_business_reminder", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_reminder_id": reminder_id,
            "p_opportunity_id": opportunity_id,
            "p_recipient_id": recipient_id,
            "p_reminder_type": reminder_type,
            "p_data": dict(data),
            "p_idempotency_key": idempotency_key,
        })

    def acknowledge_reminder(
        self, *, context: TrustedBusinessContext, reminder_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("acknowledge_business_reminder", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_reminder_id": reminder_id,
            "p_idempotency_key": idempotency_key,
        })

    def resolve_reminder(
        self, *, context: TrustedBusinessContext, reminder_id: str,
        resolution: str, idempotency_key: str,
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("resolve_business_reminder", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_reminder_id": reminder_id,
            "p_resolution": resolution,
            "p_idempotency_key": idempotency_key,
        })

    def create_escalation(
        self,
        *,
        context: TrustedBusinessContext,
        escalation_id: Optional[str],
        opportunity_id: str,
        contact_id: Optional[str],
        follow_up_id: Optional[str],
        recipient_id: str,
        data: Mapping[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("create_business_escalation", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_escalation_id": escalation_id,
            "p_opportunity_id": opportunity_id,
            "p_contact_id": contact_id,
            "p_follow_up_id": follow_up_id,
            "p_recipient_id": recipient_id,
            "p_data": dict(data),
            "p_idempotency_key": idempotency_key,
        })

    def transition_escalation(
        self,
        *,
        context: TrustedBusinessContext,
        escalation_id: str,
        action: str,
        resolution: Optional[str],
        idempotency_key: str,
    ) -> dict[str, Any]:
        verified = self._context(context)
        return self._call("transition_business_escalation", {
            "p_organization_id": verified.organization_id,
            "p_actor_id": verified.user_id,
            "p_escalation_id": escalation_id,
            "p_action": action,
            "p_resolution": resolution,
            "p_idempotency_key": idempotency_key,
        })
