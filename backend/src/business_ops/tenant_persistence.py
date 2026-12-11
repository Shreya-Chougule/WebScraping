"""Context-bound Supabase persistence adapters for approved tenant schema.

Clients are injected by the caller. This module never creates a Supabase
connection and does not register or activate any HTTP routes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from .authorization import require_context
from .context import TrustedBusinessContext
from .models import (
    AssignmentAction, AssignmentHistoryEntry, AssignmentMode, AssignmentRecord,
    AssignmentStatus,
)
from .repository import RepositoryInvariantError, SupabaseAssignmentRepository


class PersistentRepositoryUnavailable(RuntimeError):
    """A database operation failed or its approved capability is unavailable."""


class ContextBoundSupabaseAssignmentRepository:
    """Tenant-bound AssignmentRepositoryProtocol implementation.

    All relation queries include the context organization. Assignment ownership
    and history writes use transactional RPCs from migration 20261208_06.
    The RPC currently requires an organization Admin because no persistent
    opportunity-to-team relation exists to validate Team Manager scope.
    """

    is_persistent = True

    def __init__(self, client: Any, context: TrustedBusinessContext):
        context = require_context(context)
        if not callable(getattr(client, "table", None)) or not callable(getattr(client, "rpc", None)):
            raise ValueError("An injected Supabase-compatible client is required.")
        self._client = client
        self.context = context
        self.organization_id = context.organization_id
        self.bound_organization_id = context.organization_id

    def _rows(self, response: Any) -> list[dict[str, Any]]:
        data = getattr(response, "data", None)
        if getattr(response, "error", None) is not None or not isinstance(data, list):
            raise PersistentRepositoryUnavailable("Tenant-scoped assignment persistence is unavailable.")
        if any(not isinstance(row, dict) or row.get("organization_id") != self.organization_id for row in data):
            raise PersistentRepositoryUnavailable("Database returned a row outside the bound organization.")
        return data

    def _rpc_row(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.rpc(name, params).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("rpc failed")
            data = getattr(response, "data", None)
            if isinstance(data, list):
                if len(data) != 1:
                    raise RuntimeError("invalid row count")
                data = data[0]
            if not isinstance(data, dict) or data.get("organization_id") != self.organization_id:
                raise RuntimeError("invalid tenant row")
            return data
        except Exception as exc:
            raise PersistentRepositoryUnavailable("Tenant-scoped assignment transition failed.") from exc

    def _rpc_bool(self, name: str, params: dict[str, Any]) -> bool:
        try:
            response = self._client.rpc(name, params).execute()
            if getattr(response, "error", None) is not None or getattr(response, "data", None) is not True:
                raise RuntimeError("rpc returned false or an error")
            return True
        except Exception as exc:
            raise PersistentRepositoryUnavailable("Tenant-scoped assignment operation failed.") from exc

    def _record(self, row: dict[str, Any]) -> AssignmentRecord:
        details = row.get("details") if isinstance(row.get("details"), dict) else {}
        normalized = {
            **details,
            **row,
            "project_id": str(row.get("opportunity_id", row.get("project_id", ""))),
            "assignment_mode": details.get("assignment_mode") or (
                AssignmentMode.ROUND_ROBIN.value if row.get("assignment_mode") == "automatic"
                else AssignmentMode.SHARED_QUEUE.value if row.get("status") == "queued"
                else AssignmentMode.MANUAL.value
            ),
            "assigned_to": str(row["assigned_to"]) if row.get("assigned_to") else None,
            "assigned_by": str(row["assigned_by"]) if row.get("assigned_by") else None,
            "collaborator_ids": self.get_collaborators(str(row.get("opportunity_id", row.get("project_id", "")))),
        }
        return AssignmentRecord.model_validate(normalized)

    def _assignment_query(self, *, project_id: str | None = None, current_only: bool = False):
        query = self._client.table("opportunity_assignments").select("*", count="exact").eq(
            "organization_id", self.organization_id
        )
        if project_id is not None:
            query = query.eq("opportunity_id", project_id)
        if current_only:
            query = query.eq("is_current", True)
        return query

    def get_current_assignment(self, project_id: str) -> Optional[AssignmentRecord]:
        rows = self._rows(self._assignment_query(project_id=project_id, current_only=True).limit(2).execute())
        if len(rows) > 1:
            raise RepositoryInvariantError("Multiple current assignments violate the database invariant.")
        return self._record(rows[0]) if rows else None

    def list_assignments(self, project_id: Optional[str] = None, assigned_to: Optional[str] = None,
                         status: Optional[AssignmentStatus] = None, queued_only: bool = False,
                         current_only: bool = True, limit: int = 50, offset: int = 0):
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid assignment page window.")
        active_query = self._assignment_query(current_only=True).eq("status", "active")
        queue_query = self._assignment_query(current_only=True).eq("status", "queued")
        all_query = self._assignment_query(project_id=project_id, current_only=current_only)
        if assigned_to is not None:
            all_query = all_query.eq("assigned_to", assigned_to)
        if queued_only:
            all_query = all_query.eq("status", "queued")
        elif status is not None:
            all_query = all_query.eq("status", status.value)
        try:
            active_response = active_query.execute()
            queue_response = queue_query.execute()
            query = all_query.order("assigned_at", desc=True).range(offset, offset + limit - 1)
            response = query.execute()
            rows = self._rows(response)
            records = [self._record(row) for row in rows]
            total = getattr(response, "count", None)
            active_count = getattr(active_response, "count", None)
            queue_count = getattr(queue_response, "count", None)
            return records, total if total is not None else len(records), active_count or 0, queue_count or 0
        except Exception as exc:
            if isinstance(exc, (ValueError, RepositoryInvariantError, PersistentRepositoryUnavailable)):
                raise
            raise PersistentRepositoryUnavailable("Assignment listing is unavailable.") from exc

    def list_project_assignments(self, project_id: str) -> list[AssignmentRecord]:
        rows = self._rows(self._assignment_query(project_id=project_id).order("assigned_at", desc=True).execute())
        return [self._record(row) for row in rows]

    def transition_current_assignment(self, project_id: str, new_record: AssignmentRecord,
                                      close_status: Optional[AssignmentStatus] = None,
                                      ended_at: Optional[datetime] = None) -> AssignmentRecord:
        if self.context.role not in {"admin", "team_manager"}:
            raise PermissionError("This role cannot change assignment ownership.")
        if new_record.project_id != project_id:
            raise ValueError("Assignment project does not match the requested opportunity.")
        payload = new_record.model_dump(mode="json")
        if new_record.status == AssignmentStatus.QUEUED:
            row = self._rpc_row("queue_opportunity_assignment", {
                "p_organization_id": self.organization_id,
                "p_actor_id": self.context.user_id,
                "p_opportunity_id": project_id,
                "p_close_status": close_status.value if close_status else None,
                "p_reason": new_record.reason,
                "p_idempotency_key": new_record.id,
                "p_details": payload,
            })
        else:
            mode = "automatic" if new_record.assignment_mode in {AssignmentMode.ROUND_ROBIN, AssignmentMode.REASSIGNED} else "manual"
            row = self._rpc_row("transition_opportunity_assignment", {
                "p_organization_id": self.organization_id,
                "p_actor_id": self.context.user_id,
                "p_opportunity_id": project_id,
                "p_target_user_id": new_record.assigned_to,
                "p_mode": mode,
                "p_close_status": close_status.value if close_status else None,
                "p_reason": new_record.reason,
                "p_idempotency_key": new_record.id,
                "p_details": payload,
            })
        return self._record(row)

    def get_collaborators(self, project_id: str) -> list[str]:
        rows = self._rows(self._client.table("opportunity_assignment_collaborators")
            .select("organization_id,opportunity_id,user_id").eq("organization_id", self.organization_id)
            .eq("opportunity_id", project_id).order("added_at", desc=False).execute())
        return [str(row["user_id"]) for row in rows]

    def add_collaborator(self, project_id: str, user_id: str, added_by: Optional[str] = None) -> list[str]:
        self._rpc_bool("mutate_opportunity_collaborator", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_opportunity_id": project_id, "p_user_id": user_id, "p_add": True,
        })
        return self.get_collaborators(project_id)

    def remove_collaborator(self, project_id: str, user_id: str) -> list[str]:
        self._rpc_bool("mutate_opportunity_collaborator", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_opportunity_id": project_id, "p_user_id": user_id, "p_add": False,
        })
        return self.get_collaborators(project_id)

    def append_history(self, entry: AssignmentHistoryEntry) -> AssignmentHistoryEntry:
        # Assignment and collaborator RPCs append audit rows atomically. Service
        # callbacks must not write a second, potentially forged actor event.
        return entry.model_copy(update={"actor_user_id": self.context.user_id})

    def list_history(self, project_id: str) -> list[AssignmentHistoryEntry]:
        rows = self._rows(self._client.table("opportunity_assignment_history")
            .select("*").eq("organization_id", self.organization_id)
            .eq("opportunity_id", project_id).order("created_at", desc=True).execute())
        result = []
        action_map = {"assigned": AssignmentAction.MANUAL_ASSIGNED, "manual_assigned": AssignmentAction.MANUAL_ASSIGNED,
                      "auto_assigned": AssignmentAction.AUTO_ASSIGNED, "reassigned": AssignmentAction.REASSIGNED,
                      "queued": AssignmentAction.QUEUED, "collaborator_added": AssignmentAction.COLLABORATOR_ADDED,
                      "collaborator_removed": AssignmentAction.COLLABORATOR_REMOVED}
        for row in rows:
            result.append(AssignmentHistoryEntry(
                id=str(row["id"]), assignment_id=str(row["assignment_id"]) if row.get("assignment_id") else None,
                project_id=str(row["opportunity_id"]), action=action_map[row["action"]],
                actor_user_id=str(row["actor_id"]), details=str(row.get("after_state") or ""),
                created_at=row["created_at"],
            ))
        return result

    def get_last_round_robin_user_id(self) -> Optional[str]:
        response = self._client.table("organization_assignment_cursors").select(
            "organization_id,last_assigned_user_id"
        ).eq("organization_id", self.organization_id).limit(1).execute()
        rows = self._rows(response)
        return str(rows[0]["last_assigned_user_id"]) if rows and rows[0].get("last_assigned_user_id") else None

    def set_last_round_robin_user_id(self, user_id: str) -> None:
        # The assignment transition RPC updates the cursor in the same commit.
        # This protocol callback is intentionally a no-op to avoid a second
        # non-atomic write after ownership has already committed.
        if not user_id:
            raise ValueError("A user ID is required.")


def make_supabase_assignment_repository_factory(client: Any):
    """Return a request-scoped repo factory suitable for AssignmentService."""
    def factory(context: TrustedBusinessContext) -> ContextBoundSupabaseAssignmentRepository:
        return ContextBoundSupabaseAssignmentRepository(client, context)
    return factory
