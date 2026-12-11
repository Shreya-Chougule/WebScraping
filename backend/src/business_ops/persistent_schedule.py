"""Tenant-bound persistence for schedule configuration only.

This adapter stores configuration; it does not start a worker or execute jobs.
"""

from __future__ import annotations

from typing import Any

from .authorization import require_context
from .context import TrustedBusinessContext


class SchedulePersistenceUnavailable(RuntimeError):
    pass


class ContextBoundSupabaseScheduleRepository:
    is_persistent = True

    def __init__(self, client: Any, context: TrustedBusinessContext) -> None:
        self.context = require_context(context)
        if not callable(getattr(client, "table", None)) or not callable(getattr(client, "rpc", None)):
            raise ValueError("An injected Supabase-compatible client is required.")
        self._client = client
        self.organization_id = context.organization_id
        self.bound_organization_id = context.organization_id

    def get(self) -> dict[str, Any] | None:
        try:
            response = (self._client.table("organization_schedule_configs").select("*")
                .eq("organization_id", self.context.organization_id).limit(1).execute())
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid schedule response")
            if any(not isinstance(row, dict) or row.get("organization_id") != self.context.organization_id for row in rows):
                raise RuntimeError("schedule tenant mismatch")
            return rows[0] if rows else None
        except Exception as exc:
            raise SchedulePersistenceUnavailable("Organization schedule configuration is unavailable.") from exc

    def save(self, *, timezone_name: str, configuration: dict[str, Any],
             enabled: bool, idempotency_key: str) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Only an organization Admin can change schedule configuration.")
        if not timezone_name or not idempotency_key or not isinstance(configuration, dict):
            raise ValueError("A timezone, configuration object, and idempotency key are required.")
        try:
            response = self._client.rpc("save_organization_schedule_config", {
                "p_organization_id": self.context.organization_id,
                "p_actor_id": self.context.user_id,
                "p_timezone": timezone_name,
                "p_configuration": configuration,
                # The SQL field is configuration only. An operational worker
                # remains separately disabled until validated and approved.
                "p_enabled": enabled,
                "p_idempotency_key": idempotency_key,
            }).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("schedule RPC failed")
            row = getattr(response, "data", None)
            if isinstance(row, list):
                row = row[0] if len(row) == 1 else None
            if not isinstance(row, dict) or row.get("organization_id") != self.context.organization_id:
                raise RuntimeError("schedule tenant mismatch")
            return row
        except Exception as exc:
            raise SchedulePersistenceUnavailable("Schedule configuration save failed.") from exc
