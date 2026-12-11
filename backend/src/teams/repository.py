"""Tenant-bound Supabase adapter for team directory writes.

Writes use narrowly granted RPCs; this adapter never writes team tables directly.
"""

from __future__ import annotations

import re
from typing import Any

try:
    from ..business_ops.context import TrustedBusinessContext
except ImportError:  # pragma: no cover - direct backend module import
    from src.business_ops.context import TrustedBusinessContext  # type: ignore[no-redef]


class TeamRepositoryError(RuntimeError):
    """Safe persistence failure for team management operations."""


class TeamNameConflict(TeamRepositoryError):
    """A normalized team name already exists in the organization."""


class TeamNotFound(TeamRepositoryError):
    pass


class TeamMembershipNotFound(TeamRepositoryError):
    pass


class OrganizationMembershipNotEligible(TeamRepositoryError):
    pass


def _scalar_id(data: Any) -> str:
    if isinstance(data, list):
        data = data[0] if len(data) == 1 else None
    if isinstance(data, dict):
        data = data.get("id") or data.get("team_id") or data.get("membership_id")
    if not isinstance(data, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", data):
        raise TeamRepositoryError("Team persistence returned an invalid identifier.")
    return data


class SupabaseTeamManagementRepository:
    def __init__(self, client: Any):
        if not callable(getattr(client, "table", None)) or not callable(getattr(client, "rpc", None)):
            raise ValueError("A configured Supabase client is required.")
        self._client = client

    @staticmethod
    def _checked_rows(response: Any) -> list[dict[str, Any]]:
        if response is None or getattr(response, "error", None) is not None:
            raise TeamRepositoryError("Team directory is unavailable.")
        rows = getattr(response, "data", None)
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise TeamRepositoryError("Team directory returned an invalid response.")
        return rows

    def _rows(self, table: str, columns: str, organization_id: str) -> list[dict[str, Any]]:
        query = self._client.table(table).select(columns).eq("organization_id", organization_id)
        rows = self._checked_rows(query.execute())
        if any(row.get("organization_id") != organization_id for row in rows):
            raise TeamRepositoryError("Team directory scope could not be verified.")
        return rows

    def admin_directory(self, context: TrustedBusinessContext) -> dict[str, list[dict[str, Any]]]:
        teams = self._rows(
            "teams", "id,organization_id,name,normalized_name,status,created_at,updated_at",
            context.organization_id,
        )
        memberships = self._rows(
            "team_memberships",
            "id,organization_id,team_id,user_id,role,status,assigned_by,created_at,updated_at",
            context.organization_id,
        )
        team_ids = {row["id"] for row in teams}
        if any(row.get("team_id") not in team_ids for row in memberships):
            raise TeamRepositoryError("Team membership scope could not be verified.")
        teams.sort(key=lambda row: (row.get("name", "").casefold(), row.get("id", "")))
        memberships.sort(key=lambda row: (row.get("team_id", ""), row.get("user_id", "")))
        return {"teams": teams, "memberships": memberships}

    def _rpc_id(self, function: str, params: dict[str, Any]) -> str:
        try:
            response = self._client.rpc(function, params).execute()
        except Exception as exc:
            raise self._translate_rpc_error(exc) from None
        error = getattr(response, "error", None)
        if error is not None:
            raise self._translate_rpc_error(error)
        return _scalar_id(getattr(response, "data", None))

    @staticmethod
    def _translate_rpc_error(error: Any) -> TeamRepositoryError:
        code = str(getattr(error, "code", "") or (error.get("code") if isinstance(error, dict) else ""))
        message = str(getattr(error, "message", "") or (error.get("message") if isinstance(error, dict) else ""))
        if (
            code == "23505"
            or "teams_org_name_unique" in message
            or "team_name_unavailable" in message
        ):
            return TeamNameConflict("A normalized team name already exists in the organization.")
        if "team_not_found" in message:
            return TeamNotFound("The active team was not found.")
        if "team_membership_not_found" in message:
            return TeamMembershipNotFound("The team membership was not found.")
        if "organization_membership_not_eligible" in message:
            return OrganizationMembershipNotEligible("Only active Employees and Team Managers can be assigned.")
        return TeamRepositoryError("Team persistence is unavailable.")

    def create_team(self, context: TrustedBusinessContext, name: str, correlation_id: str | None) -> str:
        return self._rpc_id("create_organization_team", {
            "p_organization_id": context.organization_id,
            "p_actor_user_id": context.user_id,
            "p_name": name,
            "p_correlation_id": correlation_id,
        })

    def set_member_status(
        self,
        context: TrustedBusinessContext,
        team_id: str,
        user_id: str,
        status: str,
        correlation_id: str | None,
    ) -> str:
        return self._rpc_id("set_organization_team_member", {
            "p_organization_id": context.organization_id,
            "p_team_id": team_id,
            "p_actor_user_id": context.user_id,
            "p_user_id": user_id,
            "p_status": status,
            "p_correlation_id": correlation_id,
        })
