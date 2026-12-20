"""
Team management router.

Provides organization-scoped team reads and audited team management. The
organization membership context is always trusted. Team writes are disabled
until a reviewed database migration is installed and explicitly enabled; they use
narrow organization-scoped RPCs rather than direct table writes.

Authorization:
- Admins: see all teams and members in their organization.
- Team Managers: see only teams they manage (team_ids).
- Employees: see only teams they belong to (member_team_ids).
- Viewers: no team access.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import List, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

try:
    from backend.auth import CurrentUser, require_authenticated
except ImportError:
    from auth import CurrentUser, require_authenticated  # type: ignore[no-redef]

try:
    from backend.src.business_ops.context import TrustedBusinessContext
except ImportError:
    from src.business_ops.context import TrustedBusinessContext  # type: ignore[no-redef]


router = APIRouter(prefix="/teams", tags=["teams"])


def _log_membership_failure(operation, exc):
    parts = []
    current = exc
    while current is not None and len(parts) < 5:
        code = str(getattr(current, "code", "") or "")
        if not re.fullmatch(r"[A-Z0-9]{5,12}", code):
            code = "none"
        tb = current.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        location = (
            f"{tb.tb_frame.f_code.co_name}:{tb.tb_lineno}"
            if tb is not None else "unknown"
        )
        parts.append(f"{type(current).__name__}:{code}:{location}")
        current = current.__cause__

    logging.getLogger("uvicorn.error").warning(
        "MEMBERSHIP_DIAGNOSTIC operation=%s errors=%s",
        operation, " -> ".join(parts)
    )


class TeamSummary(BaseModel):
    """Team accessible to the current user."""

    team_id: str
    scope: str  # "organization" | "managed" | "member"
    model_config = ConfigDict(from_attributes=True)


class TeamMembershipResponse(BaseModel):
    """Team membership context derived from trusted organization membership."""

    organization_id: str
    user_id: str
    role: str
    managed_team_ids: List[str] = Field(default_factory=list)
    member_team_ids: List[str] = Field(default_factory=list)
    organization_team_ids: List[str] = Field(default_factory=list)
    accessible_teams: List[TeamSummary] = Field(default_factory=list)


class InvitationCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: Literal["admin", "employee", "team_manager", "viewer"]
    team_id: UUID | None = None


class MembershipChange(BaseModel):
    role: Literal["admin", "employee", "team_manager", "viewer"]
    status: Literal["active", "inactive", "suspended"]


class WorkforceSettingsUpdate(BaseModel):
    availability: Literal["available", "unavailable"]
    capacity: int = Field(ge=0)
    skills: List[str] | None = Field(default=None, max_length=30)

    @field_validator("skills")
    @classmethod
    def normalize_skills(cls, value: List[str] | None) -> List[str] | None:
        if value is None:
            return None
        result: list[str] = []
        seen: set[str] = set()
        for skill in value:
            clean = " ".join(skill.split())
            if not clean or len(clean) > 60 or any(ord(character) < 32 for character in clean):
                raise ValueError("Each skill must contain 1 to 60 printable characters.")
            if clean.casefold() not in seen:
                seen.add(clean.casefold())
                result.append(clean)
        return result


class MembershipAdminRecord(BaseModel):
    membership_id: str
    user_id: str
    email: str | None = None
    full_name: str | None = None
    role: str
    status: str


class InvitationAdminRecord(BaseModel):
    id: str
    email: str
    role: str
    status: str
    expires_at: str | None = None
    created_at: str | None = None
    team_id: str | None = None
    email_delivery_status: str = "manual_pending"
    email_delivery_attempts: int = 0


class WorkforceRecord(BaseModel):
    user_id: str
    email: str | None = None
    full_name: str | None = None
    availability: Literal["available", "unavailable"]
    capacity: int = Field(ge=0)
    current_workload: int = Field(ge=0)
    skills: List[str] | None = None
    skills_enabled: bool = False


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TeamMemberStatusUpdate(BaseModel):
    status: Literal["active", "inactive"]


def _get_trusted_context(
    current_user: CurrentUser = Depends(require_authenticated),
) -> TrustedBusinessContext:
    """Build trusted business context; fail closed if org membership absent."""
    try:
        return TrustedBusinessContext.from_current_user(current_user)
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An active organization membership is required for team access.",
        ) from exc


def _require_admin(ctx: TrustedBusinessContext) -> None:
    if ctx.role != "admin":
        raise HTTPException(status_code=403, detail="Organization administrator access is required.")


def _workforce_skills_enabled() -> bool:
    import os
    return os.getenv("WORKFORCE_SKILLS_ENABLED", "false").strip().lower() == "true"


def _team_manager_invitations_enabled() -> bool:
    import os
    return os.getenv("TEAM_MANAGER_INVITATION_WORKFLOW_ENABLED", "false").strip().lower() == "true"


def _multi_admin_enabled() -> bool:
    import os
    return os.getenv("MULTI_ADMIN_MANAGEMENT_ENABLED", "false").strip().lower() == "true"


def _invitation_email_service():
    if not _multi_admin_enabled():
        return None
    try:
        from ..business_ops.email_delivery import EmailDeliveryService
        return EmailDeliveryService.configured(gate="INVITATION_EMAIL_DELIVERY_ENABLED")
    except Exception:
        return None


def _membership_repository():
    try:
        from ..business_ops.supabase_factory import create_persistent_supabase_client
        from backend.organization_membership import SupabaseOrganizationMembershipRepository

        return SupabaseOrganizationMembershipRepository(create_persistent_supabase_client())
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Organization membership service is unavailable.") from exc


def _team_management_repository():
    try:
        from ..business_ops.supabase_factory import create_persistent_supabase_client
        from .repository import SupabaseTeamManagementRepository

        return SupabaseTeamManagementRepository(create_persistent_supabase_client())
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Team management service is unavailable.") from exc


def _correlation_id(value: str | None) -> str | None:
    if value and re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", value):
        return value
    return None


@router.get("/my-membership", response_model=TeamMembershipResponse)
def get_my_team_membership(
    current_user: CurrentUser = Depends(require_authenticated),
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
) -> TeamMembershipResponse:
    """
    Return the calling user's team membership derived from their active
    organization membership.

    - Team IDs in `managed_team_ids` are teams this user manages.
    - Team IDs in `member_team_ids` are teams this user belongs to.
    - Viewers have no team access and both lists will be empty.
    """
    if ctx.role == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewers do not have team access.",
        )

    accessible: List[TeamSummary] = []
    for team_id in ctx.organization_team_ids:
        accessible.append(TeamSummary(team_id=team_id, scope="organization"))
    for team_id in ctx.team_ids:
        accessible.append(TeamSummary(team_id=team_id, scope="managed"))
    for team_id in ctx.member_team_ids:
        accessible.append(TeamSummary(team_id=team_id, scope="member"))

    return TeamMembershipResponse(
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        role=ctx.role,
        managed_team_ids=sorted(ctx.team_ids),
        member_team_ids=sorted(ctx.member_team_ids),
        organization_team_ids=sorted(ctx.organization_team_ids),
        accessible_teams=accessible,
    )


@router.get("/access-check/{team_id}")
def check_team_access(
    team_id: str,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
) -> dict:
    """
    Check whether the current user may access a specific team.

    Returns 200 with access=True if permitted, or 403 otherwise.
    Does NOT indicate the existence of the team â€” only the caller's
    authorization to operate within it.
    """
    if not team_id or not team_id.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A valid team_id is required.",
        )
    if not ctx.can_access_team(team_id.strip()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this team.",
        )
    return {"access": True, "team_id": team_id.strip(), "scope": ctx.role}


@router.get("/manage")
def list_team_management_directory(ctx: TrustedBusinessContext = Depends(_get_trusted_context)):
    """Return teams and assignments to an Admin in the verified organization."""
    _require_admin(ctx)
    try:
        result = _team_management_repository().admin_directory(ctx)
        result["writes_enabled"] = _team_writes_enabled()
        result["team_manager_invitations_enabled"] = _team_manager_invitations_enabled()
        result["multi_admin_enabled"] = _multi_admin_enabled()
        result["invitation_email_available"] = _invitation_email_service() is not None
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Team directory is unavailable.") from exc


@router.post("/teams", status_code=201)
def create_team(
    payload: TeamCreate,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
    request_id: str | None = Header(default=None, alias="X-Request-ID"),
):
    """Create an organization team through the audited Admin RPC."""
    _require_admin(ctx)
    _require_team_writes_enabled()
    name = payload.name.strip()
    if not name or any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise HTTPException(status_code=422, detail="Enter a valid team name.")
    repository = _team_management_repository()
    try:
        team_id = repository.create_team(ctx, name, _correlation_id(request_id))
    except HTTPException:
        raise
    except Exception as exc:
        from .repository import TeamNameConflict
        if isinstance(exc, TeamNameConflict):
            raise HTTPException(status_code=409, detail="A team with this name already exists.") from None
        raise HTTPException(status_code=503, detail="The team could not be created.") from None
    return {"team_id": team_id, "name": name, "status": "active"}


@router.put("/teams/{team_id}/members/{user_id}")
def set_team_member_status(
    team_id: UUID,
    user_id: UUID,
    payload: TeamMemberStatusUpdate,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
    request_id: str | None = Header(default=None, alias="X-Request-ID"),
):
    """Assign or remove an eligible employee/manager through the audited RPC.

    The database derives team role from the target's active organization
    membership; callers cannot choose or elevate the team role.
    """
    _require_admin(ctx)
    _require_team_writes_enabled()
    try:
        membership_id = _team_management_repository().set_member_status(
            ctx, str(team_id), str(user_id), payload.status, _correlation_id(request_id)
        )
    except HTTPException:
        raise
    except Exception as exc:
        from .repository import OrganizationMembershipNotEligible, TeamMembershipNotFound, TeamNotFound
        if isinstance(exc, TeamNotFound):
            raise HTTPException(status_code=404, detail="The active team was not found.") from None
        if isinstance(exc, OrganizationMembershipNotEligible):
            raise HTTPException(status_code=422, detail="Only active Employees and Team Managers can be assigned.") from None
        if isinstance(exc, TeamMembershipNotFound):
            raise HTTPException(status_code=404, detail="The team membership was not found.") from None
        raise HTTPException(status_code=503, detail="Team membership could not be updated.") from None
    return {"team_id": str(team_id), "user_id": str(user_id), "membership_id": membership_id, "status": payload.status}


def _team_writes_enabled() -> bool:
    import os
    return os.getenv("TEAM_MANAGEMENT_WRITES_ENABLED", "false").strip().lower() == "true"


def _require_team_writes_enabled() -> None:
    if not _team_writes_enabled():
        raise HTTPException(
            status_code=503,
            detail="Team changes are unavailable until the reviewed database migration is installed.",
        )


@router.get("/memberships", response_model=List[MembershipAdminRecord])
def list_memberships(ctx: TrustedBusinessContext = Depends(_get_trusted_context)):
    """List organization membership records for the authorized Admin only."""
    _require_admin(ctx)
    from backend.organization_membership import list_organization_memberships

    client = _membership_repository()
    return list_organization_memberships(client, ctx.organization_id)


@router.get("/invitations", response_model=List[InvitationAdminRecord])
def list_invitations(ctx: TrustedBusinessContext = Depends(_get_trusted_context)):
    """List invitation metadata without token digests or raw capabilities."""
    _require_admin(ctx)
    try:
        return _membership_repository().invitations(ctx.organization_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Organization invitations are unavailable.") from exc


@router.post("/invitations", status_code=201)
def create_invitation(
    payload: InvitationCreate,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
    request_id: str | None = Header(default=None, alias="X-Request-ID"),
):
    """Create an audited seven-day invitation and optionally deliver its link."""
    _require_admin(ctx)
    if payload.role == "admin" and not _multi_admin_enabled():
        raise HTTPException(status_code=409, detail="Multi-Admin management is unavailable until its reviewed database migration is activated.")
    if payload.role == "team_manager":
        if not _team_manager_invitations_enabled():
            raise HTTPException(status_code=409, detail="Team Manager invitations are paused until the reviewed database migration is activated.")
        if payload.team_id is None:
            raise HTTPException(status_code=422, detail="Choose the team this Team Manager will manage.")
    elif payload.team_id is not None:
        raise HTTPException(status_code=422, detail="A team can be selected only for a Team Manager invitation.")
    email = payload.email.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=7)
    try:
        repository = _membership_repository()
        invitation_id = repository.create_invitation(
            context=ctx,
            email=email,
            role=payload.role,
            team_id=str(payload.team_id) if payload.team_id else None,
            token_digest=hashlib.sha256(token.encode("ascii")).hexdigest(),
            expires_at=expires_at.isoformat(),
            correlation_id=_correlation_id(request_id),
        )
    except HTTPException:
        raise
    except Exception as exc:
        # Database/provider error strings may contain sensitive request data.
        _log_membership_failure("create", exc)
        raise HTTPException(status_code=503, detail="The invitation could not be created.") from exc
    delivery = "manual_copy"
    provider_reference = None
    email_service = _invitation_email_service()
    if email_service is not None:
        try:
            organization_name = repository.organization_name(ctx.organization_id)
            if not organization_name:
                delivery = "failed"
            else:
                outcome = email_service.send_invitation(
                    recipient=email, organization_name=organization_name, role=payload.role,
                    expires_at=expires_at, token=token, invitation_id=invitation_id,
                    organization_id=ctx.organization_id,
                )
                delivery = outcome.status
                provider_reference = outcome.provider_reference
            repository.record_invitation_delivery(
                context=ctx, invitation_id=invitation_id, delivery_status=delivery,
                provider_reference=provider_reference, correlation_id=_correlation_id(request_id),
            )
        except Exception:
            # The durable invitation remains valid and the one-time link below
            # is the truthful manual fallback; do not expose provider details.
            delivery = "failed"
    return {
        "id": invitation_id,
        "email": email,
        "role": payload.role,
        "team_id": str(payload.team_id) if payload.team_id else None,
        "expires_at": expires_at.isoformat(),
        "invitation_token": token,
        "delivery": delivery,
        "email_delivery_status": delivery,
        "provider_reference": provider_reference,
    }


@router.post("/invitations/{invitation_id}/retry-email")
def retry_invitation_email(
    invitation_id: str,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
    request_id: str | None = Header(default=None, alias="X-Request-ID"),
):
    """Rotate an unexpired pending invite token, then retry delivery once.

    Rotation invalidates the previous fallback link before a new email or
    manual-copy link is returned, so a failed retry cannot leave two valid
    invitation capabilities active.
    """
    _require_admin(ctx)
    if not _multi_admin_enabled():
        raise HTTPException(status_code=409, detail="Invitation delivery status is unavailable until its reviewed migration is activated.")
    service = _invitation_email_service()
    if service is None:
        raise HTTPException(status_code=409, detail="Invitation email delivery is not configured. The invitation can still be copied manually.")
    try:
        repository = _membership_repository()
        invitation = next((row for row in repository.invitations(ctx.organization_id)
                           if row.get("id") == invitation_id), None)
        if invitation is None or invitation.get("status") != "pending":
            raise HTTPException(status_code=404, detail="A pending invitation was not found.")
        expires_at = datetime.fromisoformat(str(invitation["expires_at"]).replace("Z", "+00:00"))
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=409, detail="The invitation has expired; create a new invitation.")
        token = secrets.token_urlsafe(32)
        repository.rotate_invitation_token(
            context=ctx, invitation_id=invitation_id,
            token_digest=hashlib.sha256(token.encode("ascii")).hexdigest(),
            correlation_id=_correlation_id(request_id),
        )
        organization_name = repository.organization_name(ctx.organization_id)
        outcome = (service.send_invitation(
            recipient=str(invitation["email"]), organization_name=organization_name or "",
            role=str(invitation["role"]), expires_at=expires_at, token=token,
            invitation_id=invitation_id, organization_id=ctx.organization_id,
        ) if organization_name else None)
        delivery = outcome.status if outcome else "failed"
        provider_reference = outcome.provider_reference if outcome else None
        repository.record_invitation_delivery(
            context=ctx, invitation_id=invitation_id, delivery_status=delivery,
            provider_reference=provider_reference, correlation_id=_correlation_id(request_id),
        )
        return {"id": invitation_id, "delivery": delivery, "email_delivery_status": delivery,
                "provider_reference": provider_reference, "invitation_token": token}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Invitation email retry could not be recorded.") from exc


@router.delete("/invitations/{invitation_id}")
def revoke_invitation(
    invitation_id: str,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
    request_id: str | None = Header(default=None, alias="X-Request-ID"),
):
    _require_admin(ctx)
    try:
        result = _membership_repository().revoke_invitation(
            context=ctx,
            invitation_id=invitation_id,
            correlation_id=_correlation_id(request_id),
        )
    except HTTPException:
        raise
    except Exception as exc:
        _log_membership_failure("revoke", exc)
        raise HTTPException(status_code=503, detail="The invitation could not be revoked.") from exc
    return {"id": result, "status": "revoked"}


@router.patch("/memberships/{membership_id}")
def change_membership(
    membership_id: str,
    payload: MembershipChange,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
    request_id: str | None = Header(default=None, alias="X-Request-ID"),
):
    """Change non-Admin membership role/status through the audited RPC."""
    _require_admin(ctx)
    if payload.role == "admin" and not _multi_admin_enabled():
        raise HTTPException(status_code=409, detail="Multi-Admin management is unavailable until its reviewed database migration is activated.")
    try:
        repository = _membership_repository()
        if payload.role == "team_manager":
            rows = repository.organization_memberships(ctx.organization_id)
            current = next((row for row in rows if row.get("id") == membership_id), None)
            if current is None:
                raise HTTPException(status_code=404, detail="Organization membership was not found.")
            if current.get("role") != "team_manager":
                raise HTTPException(
                    status_code=409,
                    detail="Team Manager access requires an existing authorized team assignment.",
                )
        result = repository.change_membership(
            context=ctx,
            membership_id=membership_id,
            role=payload.role,
            status=payload.status,
            correlation_id=_correlation_id(request_id),
        )
    except HTTPException:
        raise
    except Exception as exc:
        try:
            from backend.organization_membership import LastActiveAdministratorError
        except ImportError:  # pragma: no cover
            from organization_membership import LastActiveAdministratorError
        if isinstance(exc, LastActiveAdministratorError):
            raise HTTPException(status_code=409, detail=str(exc)) from None
        raise HTTPException(status_code=503, detail="The membership could not be updated.") from exc
    return {"membership_id": result, "role": payload.role, "status": payload.status}


@router.get("/workforce", response_model=List[WorkforceRecord])
def list_workforce(ctx: TrustedBusinessContext = Depends(_get_trusted_context)):
    """Read Admin-wide or Team Manager-scoped employee availability and skills."""
    from backend.organization_membership import list_organization_memberships

    if ctx.role not in {"admin", "team_manager"}:
        raise HTTPException(status_code=403, detail="Workforce management authority is required.")
    repository = _membership_repository()
    if ctx.role == "team_manager":
        if not _workforce_skills_enabled():
            raise HTTPException(status_code=503, detail="Managed-team workforce access is unavailable until the reviewed skill-profile migration is activated.")
        try:
            rows = repository.workforce_directory(ctx)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Managed-team workforce is unavailable.") from exc
        return [{
            "user_id": row["user_id"], "email": row.get("email"),
            "full_name": row.get("full_name"), "availability": row["availability"],
            "capacity": row["capacity"], "current_workload": row["current_workload"],
            "skills": list(row["skills"]) if isinstance(row.get("skills"), list) else None,
            "skills_enabled": True,
        } for row in rows]
    _require_admin(ctx)
    members = list_organization_memberships(repository, ctx.organization_id)
    employees = [row for row in members if row["role"] == "employee" and row["status"] == "active"]
    user_ids = [row["user_id"] for row in employees]
    try:
        settings = repository.workforce_settings(
            ctx.organization_id, user_ids, include_skills=_workforce_skills_enabled()
        )
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Employee availability is unavailable.") from exc
    by_user = {}
    for row in settings:
        if row.get("organization_id") != ctx.organization_id or row.get("user_id") not in user_ids:
            raise HTTPException(status_code=503, detail="Employee availability could not be verified.")
        by_user[row["user_id"]] = row
    return [
        {
            "user_id": member["user_id"],
            "email": member.get("email"),
            "full_name": member.get("full_name"),
            "availability": by_user.get(member["user_id"], {}).get("availability", "unavailable"),
            "capacity": by_user.get(member["user_id"], {}).get("capacity", 0),
            "current_workload": by_user.get(member["user_id"], {}).get("current_workload", 0),
            "skills": (
                list(by_user[member["user_id"]]["skills"])
                if _workforce_skills_enabled()
                and isinstance(by_user.get(member["user_id"], {}).get("skills"), list)
                else None
            ),
            "skills_enabled": _workforce_skills_enabled(),
        }
        for member in employees
    ]


@router.put("/workforce/{user_id}", response_model=WorkforceRecord)
def update_workforce(
    user_id: str,
    payload: WorkforceSettingsUpdate,
    ctx: TrustedBusinessContext = Depends(_get_trusted_context),
):
    """Update workforce settings under Admin or managed-team authority."""
    if ctx.role not in {"admin", "team_manager"}:
        raise HTTPException(status_code=403, detail="Workforce management authority is required.")
    repository = _membership_repository()
    try:
        from backend.organization_membership import list_organization_memberships

        if ctx.role == "team_manager":
            if not _workforce_skills_enabled():
                raise HTTPException(status_code=503, detail="Managed-team workforce updates are unavailable until the reviewed skill-profile migration is activated.")
            settings = repository.set_workforce_profile(
                context=ctx, user_id=user_id, availability=payload.availability,
                capacity=payload.capacity, skills=payload.skills,
            )
            directory = repository.workforce_directory(ctx)
            member = next((row for row in directory if row["user_id"] == user_id), None)
            if member is None:
                raise HTTPException(status_code=403, detail="Employee is outside the manager's team scope.")
        elif payload.skills is not None:
            if not _workforce_skills_enabled():
                raise HTTPException(status_code=503, detail="Employee skill profiles are unavailable until their reviewed database migration is activated.")
            settings = repository.set_workforce_profile(
                context=ctx,
                user_id=user_id,
                availability=payload.availability,
                capacity=payload.capacity,
                skills=payload.skills,
            )
        else:
            settings = repository.set_workforce_settings(
                context=ctx,
                user_id=user_id,
                availability=payload.availability,
                capacity=payload.capacity,
            )
        if ctx.role == "admin":
            members = list_organization_memberships(repository, ctx.organization_id)
            member = next((row for row in members if row["user_id"] == user_id and row["role"] == "employee" and row["status"] == "active"), None)
            if member is None:
                raise HTTPException(status_code=403, detail="Employee access is not authorized.")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Employee availability could not be updated.") from exc
    return {
        "user_id": user_id,
        "email": member.get("email"),
        "full_name": member.get("full_name"),
        "availability": settings["availability"],
        "capacity": settings["capacity"],
        "current_workload": settings["current_workload"],
        "skills": list(settings["skills"]) if isinstance(settings.get("skills"), list) else None,
        "skills_enabled": _workforce_skills_enabled(),
    }
