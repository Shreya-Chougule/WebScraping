"""Database-backed organization membership resolution for API authorization.

This module intentionally fails closed when the reviewed membership schema is
not present. It never derives a role or organization from token metadata.
"""

import os
import re
from typing import Any, Dict, List

from fastapi import HTTPException, status

try:
    from backend.src.business_ops.context import TrustedBusinessContext
except ImportError:  # pragma: no cover - direct backend module import in tests
    from src.business_ops.context import TrustedBusinessContext  # type: ignore[no-redef]


ROLE_ALIASES = {
    "admin": "admin",
    "organization_admin": "admin",
    "organization admin": "admin",
    "employee": "employee",
    "team_manager": "team_manager",
    "team manager": "team_manager",
    "viewer": "viewer",
}


class LastActiveAdministratorError(RuntimeError):
    """The requested membership change would remove the final active Admin."""


class SupabaseOrganizationMembershipRepository:
    """Injected, query-scoped persistence adapter for verified memberships.

    This adapter does not create a Supabase client and never accepts a caller
    selected tenant. Every membership lookup is pinned to the verified Auth
    subject; organization and team lookups include their parent organization.
    """

    def __init__(self, client: Any) -> None:
        if not callable(getattr(client, "table", None)):
            raise ValueError("An injected Supabase-compatible client is required.")
        self._client = client
        self.is_persistent = True

    @staticmethod
    def _data(response: Any) -> list[dict[str, Any]]:
        if response is None or getattr(response, "error", None) is not None:
            raise RuntimeError("Membership database query failed.")
        data = getattr(response, "data", None)
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise RuntimeError("Membership database query returned invalid rows.")
        return data

    def _query(
        self,
        table: str,
        columns: str,
        *filters: tuple[str, str, Any],
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        query = self._client.table(table).select(columns)
        for operator, column, value in filters:
            if operator == "eq":
                query = query.eq(column, value)
            elif operator == "in":
                query = query.in_(column, value)
            else:  # only static query operations are accepted
                raise ValueError("Unsupported membership query operation.")
        if limit is not None:
            query = query.limit(limit)
        return self._data(query.execute())

    def profile(self, user_id: str) -> list[dict[str, Any]]:
        return self._query("users", "id,email,full_name,created_at", ("eq", "id", user_id), limit=2)

    def active_memberships(self, user_id: str, organization_id: str | None = None) -> list[dict[str, Any]]:
        filters = [("eq", "user_id", user_id), ("eq", "status", "active")]
        if organization_id is not None:
            filters.append(("eq", "organization_id", organization_id))
        return self._query("organization_memberships", "id,organization_id,user_id,role,status", *filters, limit=2)

    def active_organization(self, organization_id: str) -> list[dict[str, Any]]:
        return self._query(
            "organizations", "id,status", ("eq", "id", organization_id), limit=2,
        )

    def active_organization_teams(self, organization_id: str) -> list[dict[str, Any]]:
        return self._query(
            "teams", "id,organization_id,status", ("eq", "organization_id", organization_id),
            ("eq", "status", "active"),
        )

    def active_user_team_memberships(self, user_id: str, organization_id: str) -> list[dict[str, Any]]:
        return self._query(
            "team_memberships", "team_id,organization_id,user_id,status,role",
            ("eq", "user_id", user_id), ("eq", "organization_id", organization_id),
            ("eq", "status", "active"),
        )

    def active_team(self, team_id: str, organization_id: str) -> list[dict[str, Any]]:
        return self._query(
            "teams", "id,organization_id,status", ("eq", "id", team_id),
            ("eq", "organization_id", organization_id), limit=2,
        )

    def active_organization_memberships(self, organization_id: str) -> list[dict[str, Any]]:
        return self._query(
            "organization_memberships", "id,user_id,role,status,organization_id",
            ("eq", "organization_id", organization_id), ("eq", "status", "active"),
        )

    def organization_memberships(self, organization_id: str) -> list[dict[str, Any]]:
        return self._query(
            "organization_memberships", "id,user_id,role,status,organization_id",
            ("eq", "organization_id", organization_id),
        )

    def invitations(self, organization_id: str) -> list[dict[str, Any]]:
        # Never select token_digest: raw invitation capabilities are not needed
        # to display the Admin's pending-invitation list.
        columns = "id,email,role,status,expires_at,created_at"
        if os.getenv("TEAM_MANAGER_INVITATION_WORKFLOW_ENABLED", "false").strip().lower() == "true":
            columns += ",team_id"
        if os.getenv("MULTI_ADMIN_MANAGEMENT_ENABLED", "false").strip().lower() == "true":
            columns += ",email_delivery_status,email_provider_reference,email_delivery_attempts,email_delivery_updated_at"
        return self._query(
            "organization_invitations",
            columns,
            ("eq", "organization_id", organization_id), limit=100,
        )

    def workforce_settings(
        self, organization_id: str, user_ids: list[str], *, include_skills: bool = False
    ) -> list[dict[str, Any]]:
        if not user_ids:
            return []
        columns = "organization_id,user_id,availability,capacity,current_workload,updated_at"
        if include_skills:
            columns += ",skills"
        return self._query(
            "organization_workforce_settings",
            columns,
            ("eq", "organization_id", organization_id), ("in", "user_id", user_ids),
        )

    def workforce_directory(self, context: TrustedBusinessContext) -> list[dict[str, Any]]:
        """Use the scoped workforce RPC; it restricts Team Managers to managed teams."""
        if context.role not in {"admin", "team_manager"}:
            raise ValueError("Workforce management authority is required.")
        rows = self._rpc("list_organization_workforce", {
            "p_organization_id": context.organization_id,
            "p_actor_id": context.user_id,
        })
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or row.get("organization_id") != context.organization_id
            for row in rows
        ):
            raise RuntimeError("The workforce RPC returned an invalid tenant scope.")
        return rows

    def profiles(self, user_ids: list[str]) -> list[dict[str, Any]]:
        return self._query("users", "id,email,full_name,created_at", ("in", "id", user_ids))

    def create_invitation(
        self,
        *,
        context: TrustedBusinessContext,
        email: str,
        role: str,
        token_digest: str,
        expires_at: str,
        team_id: str | None = None,
        correlation_id: str | None = None,
    ) -> str:
        context = self._admin_context(context)
        if role == "team_manager":
            if os.getenv("TEAM_MANAGER_INVITATION_WORKFLOW_ENABLED", "false").strip().lower() != "true":
                raise RuntimeError("Team Manager invitations are not enabled until the reviewed migration is activated.")
            if not isinstance(team_id, str) or not team_id.strip():
                raise ValueError("A Team Manager invitation must be bound to an active team.")
            rpc_name = "create_organization_team_manager_invitation"
        else:
            if team_id is not None:
                raise ValueError("Only Team Manager invitations can include a team.")
            rpc_name = "create_organization_invitation"
        response = self._rpc(
            rpc_name,
            {
                "p_organization_id": context.organization_id,
                "p_actor_user_id": context.user_id,
                "p_email": email,
                **({"p_team_id": team_id} if role == "team_manager" else {"p_role": role}),
                "p_token_digest": token_digest,
                "p_expires_at": expires_at,
                "p_correlation_id": correlation_id,
            },
        )
        return self._rpc_uuid(response)

    def organization_name(self, organization_id: str) -> str | None:
        response = self._client.table("organizations").select("id,name").eq("id", organization_id).limit(1).execute()
        rows = getattr(response, "data", None)
        if getattr(response, "error", None) is not None or not isinstance(rows, list):
            raise RuntimeError("Organization display name is unavailable.")
        if not rows:
            return None
        if len(rows) != 1 or rows[0].get("id") != organization_id or not isinstance(rows[0].get("name"), str):
            raise RuntimeError("Organization display name could not be verified.")
        return rows[0]["name"]

    def rotate_invitation_token(self, *, context: TrustedBusinessContext, invitation_id: str,
                                token_digest: str, correlation_id: str | None = None) -> str:
        context = self._admin_context(context)
        return self._rpc_uuid(self._rpc("rotate_organization_invitation_token", {
            "p_organization_id": context.organization_id, "p_actor_user_id": context.user_id,
            "p_invitation_id": invitation_id, "p_token_digest": token_digest,
            "p_correlation_id": correlation_id,
        }))

    def record_invitation_delivery(self, *, context: TrustedBusinessContext, invitation_id: str,
                                   delivery_status: str, provider_reference: str | None = None,
                                   correlation_id: str | None = None) -> str:
        context = self._admin_context(context)
        return self._rpc_uuid(self._rpc("record_organization_invitation_email_delivery", {
            "p_organization_id": context.organization_id, "p_actor_user_id": context.user_id,
            "p_invitation_id": invitation_id, "p_delivery_status": delivery_status,
            "p_provider_reference": provider_reference, "p_correlation_id": correlation_id,
        }))

    def email_notifications_enabled(self, *, context: TrustedBusinessContext) -> bool:
        response = self._rpc("get_own_organization_email_preference", {
            "p_organization_id": context.organization_id, "p_user_id": context.user_id,
        })
        if not isinstance(response, bool):
            raise RuntimeError("Email notification preference response is invalid.")
        return response

    def set_email_notifications_enabled(self, *, context: TrustedBusinessContext, enabled: bool) -> bool:
        if not isinstance(context, TrustedBusinessContext) or not isinstance(enabled, bool):
            raise ValueError("A verified membership and boolean preference are required.")
        response = self._rpc("set_own_organization_email_preference", {
            "p_organization_id": context.organization_id, "p_user_id": context.user_id,
            "p_enabled": enabled,
        })
        if response is not enabled:
            raise RuntimeError("Email notification preference was not confirmed.")
        return response

    def accept_invitation(
        self,
        *,
        token_digest: str,
        auth_user_id: str,
        correlation_id: str | None = None,
    ) -> str:
        if not isinstance(token_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", token_digest):
            raise ValueError("A valid invitation digest is required.")
        if not isinstance(auth_user_id, str) or not auth_user_id.strip():
            raise ValueError("A verified Auth identity is required.")
        accept_rpc = (
            "accept_organization_invitation_with_team_assignment"
            if os.getenv("TEAM_MANAGER_INVITATION_WORKFLOW_ENABLED", "false").strip().lower() == "true"
            else "accept_organization_invitation"
        )
        response = self._rpc(
            accept_rpc,
            {
                "p_token_digest": token_digest,
                "p_auth_user_id": auth_user_id,
                "p_correlation_id": correlation_id,
            },
        )
        return self._rpc_uuid(response)

    def set_workforce_settings(
        self,
        *,
        context: TrustedBusinessContext,
        user_id: str,
        availability: str,
        capacity: int,
    ) -> dict[str, Any]:
        context = self._admin_context(context)
        if availability not in {"available", "unavailable"} or not isinstance(capacity, int) or capacity < 0:
            raise ValueError("Workforce settings are invalid.")
        response = self._rpc(
            "set_organization_workforce_settings",
            {
                "p_organization_id": context.organization_id,
                "p_actor_id": context.user_id,
                "p_user_id": user_id,
                "p_availability": availability,
                "p_capacity": capacity,
            },
        )
        if isinstance(response, list) and len(response) == 1:
            response = response[0]
        if not isinstance(response, dict) or response.get("organization_id") != context.organization_id or response.get("user_id") != user_id:
            raise RuntimeError("Workforce settings RPC returned an invalid result.")
        return response

    def set_workforce_profile(
        self,
        *,
        context: TrustedBusinessContext,
        user_id: str,
        availability: str,
        capacity: int,
        skills: list[str] | None,
    ) -> dict[str, Any]:
        """Save an Admin/managed-team profile through the audited candidate RPC."""
        if context.role not in {"admin", "team_manager"}:
            raise ValueError("Workforce management authority is required.")
        if availability not in {"available", "unavailable"} or not isinstance(capacity, int) or capacity < 0:
            raise ValueError("Workforce settings are invalid.")
        if skills is not None and (not isinstance(skills, list) or len(skills) > 30 or any(
            not isinstance(skill, str) or not skill.strip() or len(skill.strip()) > 60
            for skill in skills
        )):
            raise ValueError("Employee skills are invalid.")
        response = self._rpc(
            "set_organization_workforce_profile",
            {
                "p_organization_id": context.organization_id,
                "p_actor_id": context.user_id,
                "p_user_id": user_id,
                "p_availability": availability,
                "p_capacity": capacity,
                "p_skills": skills,
            },
        )
        if isinstance(response, list) and len(response) == 1:
            response = response[0]
        if not isinstance(response, dict) or response.get("organization_id") != context.organization_id or response.get("user_id") != user_id:
            raise RuntimeError("Workforce profile RPC returned an invalid result.")
        return response

    def change_membership(
        self,
        *,
        context: TrustedBusinessContext,
        membership_id: str,
        role: str,
        status: str,
        correlation_id: str | None = None,
    ) -> str:
        context = self._admin_context(context)
        response = self._rpc(
            "change_organization_membership",
            {
                "p_organization_id": context.organization_id,
                "p_membership_id": membership_id,
                "p_actor_user_id": context.user_id,
                "p_new_role": role,
                "p_new_status": status,
                "p_correlation_id": correlation_id,
            },
        )
        return self._rpc_uuid(response)

    def revoke_invitation(
        self,
        *,
        context: TrustedBusinessContext,
        invitation_id: str,
        correlation_id: str | None = None,
    ) -> str:
        context = self._admin_context(context)
        response = self._rpc(
            "revoke_organization_invitation",
            {
                "p_organization_id": context.organization_id,
                "p_invitation_id": invitation_id,
                "p_actor_user_id": context.user_id,
                "p_correlation_id": correlation_id,
            },
        )
        return self._rpc_uuid(response)

    @staticmethod
    def _admin_context(context: TrustedBusinessContext) -> TrustedBusinessContext:
        if not isinstance(context, TrustedBusinessContext):
            raise PermissionError("A verified organization context is required.")
        if context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        return context

    def _rpc(self, name: str, params: dict[str, Any]) -> Any:
        rpc = getattr(self._client, "rpc", None)
        if not callable(rpc):
            raise RuntimeError("The membership database RPC capability is unavailable.")
        response = rpc(name, params).execute()
        error = getattr(response, "error", None) if response is not None else None
        if error is not None:
            message = str(getattr(error, "message", "") or (error.get("message", "") if isinstance(error, dict) else ""))
            code = str(getattr(error, "code", "") or (error.get("code", "") if isinstance(error, dict) else ""))
            if code == "23514" and "organization_must_retain_active_admin" in message:
                raise LastActiveAdministratorError("At least one active organization administrator must remain.")
            raise RuntimeError("The membership database operation failed.")
        if response is None:
            raise RuntimeError("The membership database operation failed.")
        return getattr(response, "data", None)

    @staticmethod
    def _rpc_uuid(value: Any) -> str:
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        if isinstance(value, dict):
            value = value.get("id")
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError("The membership database operation returned an invalid result.")
        return value


def _repository(client: Any) -> SupabaseOrganizationMembershipRepository:
    return client if isinstance(client, SupabaseOrganizationMembershipRepository) else SupabaseOrganizationMembershipRepository(client)


def normalize_role(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Unsupported organization role.")
    normalized = ROLE_ALIASES.get(value.strip().lower())
    if normalized is None:
        raise ValueError("Unsupported organization role.")
    return normalized


def _require_active_organization(repository: SupabaseOrganizationMembershipRepository, organization_id: str) -> None:
    try:
        organizations = repository.active_organization(organization_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Organization authorization is unavailable.",
        ) from exc

    if (
        len(organizations) != 1
        or not isinstance(organizations[0], dict)
        or organizations[0].get("id") != organization_id
        or organizations[0].get("status") != "active"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Organization access is not authorized.",
        )


def resolve_membership_context(client: Any, user_id: str, organization_id: str | None = None) -> Dict[str, Any]:
    """Load a safe profile and one active membership, optionally for a trusted tenant scope."""
    repository = _repository(client)
    try:
        profiles = repository.profile(user_id)
        if (
            len(profiles) != 1
            or not isinstance(profiles[0], dict)
            or profiles[0].get("id") != user_id
        ):
            raise HTTPException(status_code=403, detail="An active user profile is required.")

        memberships = repository.active_memberships(user_id) if organization_id is None else repository.active_memberships(user_id, organization_id)
    except HTTPException:
        raise
    except Exception as exc:
        # Missing/unavailable schema is not an authorization success.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Organization membership authorization is unavailable.",
        ) from exc

    if (
        len(memberships) != 1
        or not isinstance(memberships[0], dict)
        or not isinstance(memberships[0].get("id"), str)
        or not memberships[0].get("id").strip()
        or memberships[0].get("user_id") != user_id
        or memberships[0].get("status") != "active"
    ):
        raise HTTPException(
            status_code=403,
            detail="Organization membership is not authorized.",
        )
    membership = memberships[0]
    try:
        role = normalize_role(membership.get("role"))
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Organization role is invalid.") from exc
    organization_id = membership.get("organization_id")
    if not isinstance(organization_id, str) or not organization_id.strip():
        raise HTTPException(status_code=403, detail="Organization access is not authorized.")
    _require_active_organization(repository, organization_id)

    team_ids: List[str] = []
    member_team_ids: List[str] = []
    organization_team_ids: List[str] = []
    if role == "admin":
        # Organization-wide admin authority still needs a verified team ID.
        # Never let an Admin's broad org role authorize an arbitrary ID that
        # might identify a team in another tenant.
        try:
            organization_teams = repository.active_organization_teams(organization_id)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Team authorization is unavailable.",
            ) from exc

        seen_team_ids = set()
        for team in organization_teams:
            if (
                not isinstance(team, dict)
                or team.get("organization_id") != organization_id
                or team.get("status") != "active"
                or not isinstance(team.get("id"), str)
                or not team["id"].strip()
                or team["id"] in seen_team_ids
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Team access is not authorized.",
                )
            seen_team_ids.add(team["id"])
            organization_team_ids.append(team["id"])

    if role in {"team_manager", "employee"}:
        try:
            team_memberships = repository.active_user_team_memberships(user_id, organization_id)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Team-membership authorization is unavailable.",
            ) from exc

        seen_team_ids = set()
        for team_membership in team_memberships:
            if not isinstance(team_membership, dict):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Team access is not authorized.",
                )
            team_id = team_membership.get("team_id")
            team_role = team_membership.get("role")
            if (
                team_membership.get("organization_id") != organization_id
                or team_membership.get("user_id") != user_id
                or team_membership.get("status") != "active"
                or not isinstance(team_role, str)
                or team_role not in {"member", "manager"}
                or (team_role == "manager" and role != "team_manager")
                or not isinstance(team_id, str)
                or not team_id.strip()
                or team_id in seen_team_ids
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Team access is not authorized.",
                )
            seen_team_ids.add(team_id)

            try:
                teams = repository.active_team(team_id, organization_id)
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Team authorization is unavailable.",
                ) from exc

            if (
                len(teams) != 1
                or not isinstance(teams[0], dict)
                or teams[0].get("id") != team_id
                or teams[0].get("organization_id") != organization_id
                or teams[0].get("status") != "active"
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Team access is not authorized.",
                )
            if team_role == "manager":
                team_ids.append(team_id)
            else:
                member_team_ids.append(team_id)

        if role == "team_manager" and not team_ids:
            raise HTTPException(status_code=403, detail="Team access is not authorized.")

    profile = profiles[0]
    return {
        "id": user_id,
        "email": profile.get("email"),
        "full_name": profile.get("full_name"),
        "role": role,
        "organization_id": organization_id,
        "membership_id": membership.get("id"),
        "team_ids": tuple(team_ids),
        "member_team_ids": tuple(member_team_ids),
        "organization_team_ids": tuple(organization_team_ids),
    }


def list_organization_profiles(client: Any, organization_id: str) -> list:
    """List profiles only for active members of the authorized organization."""
    try:
        repository = _repository(client)
        if not isinstance(organization_id, str) or not organization_id.strip():
            raise HTTPException(status_code=403, detail="Organization access is not authorized.")
        _require_active_organization(repository, organization_id)
        memberships = repository.active_organization_memberships(organization_id)
        if any(
            not isinstance(row, dict)
            or row.get("organization_id") != organization_id
            or row.get("status") != "active"
            or not row.get("user_id")
            for row in memberships
        ):
            raise HTTPException(status_code=403, detail="Organization access is not authorized.")
        user_ids = [row["user_id"] for row in memberships if row.get("user_id")]
        if not user_ids:
            return []
        profiles = repository.profiles(user_ids)
        roles = {row["user_id"]: normalize_role(row.get("role")) for row in memberships if row.get("user_id")}
        for profile in profiles:
            role = roles.get(profile.get("id"))
            if role is None:
                raise HTTPException(status_code=403, detail="Organization access is not authorized.")
            profile["role"] = role
        return profiles
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Organization user listing is unavailable.",
        ) from exc


def list_organization_memberships(client: Any, organization_id: str) -> list[dict[str, Any]]:
    """Return membership and minimal profile details for one verified org."""
    try:
        repository = _repository(client)
        if not isinstance(organization_id, str) or not organization_id.strip():
            raise HTTPException(status_code=403, detail="Organization access is not authorized.")
        _require_active_organization(repository, organization_id)
        memberships = repository.organization_memberships(organization_id)
        if any(
            not isinstance(row, dict)
            or row.get("organization_id") != organization_id
            or not row.get("id")
            or not row.get("user_id")
            or row.get("status") not in {"active", "inactive", "suspended"}
            for row in memberships
        ):
            raise HTTPException(status_code=403, detail="Organization access is not authorized.")
        profiles = repository.profiles([row["user_id"] for row in memberships]) if memberships else []
        profile_by_id = {row.get("id"): row for row in profiles}
        result = []
        for membership in memberships:
            profile = profile_by_id.get(membership["user_id"], {})
            result.append({
                "membership_id": membership["id"],
                "user_id": membership["user_id"],
                "email": profile.get("email"),
                "full_name": profile.get("full_name"),
                "role": normalize_role(membership.get("role")),
                "status": membership["status"],
            })
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Organization membership listing is unavailable.",
        ) from exc
