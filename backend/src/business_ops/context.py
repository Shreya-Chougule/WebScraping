"""Trusted tenant and actor context for Business Operations boundaries."""

from dataclasses import dataclass
from typing import Protocol, Sequence


class AuthenticatedCurrentUser(Protocol):
    id: str
    role: str
    organization_id: str | None
    membership_id: str | None
    team_ids: Sequence[str]
    member_team_ids: Sequence[str]
    organization_team_ids: Sequence[str]


@dataclass(frozen=True)
class TrustedBusinessContext:
    """Identity and tenant values derived from the verified CurrentUser."""

    user_id: str
    organization_id: str
    membership_id: str
    role: str
    team_ids: frozenset[str]
    member_team_ids: frozenset[str] = frozenset()
    organization_team_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (self.user_id, self.organization_id, self.membership_id)
        ):
            raise ValueError("An active organization membership is required.")
        if self.role not in {"admin", "employee", "team_manager", "viewer"}:
            raise ValueError("A verified organization role is required.")
        if not isinstance(self.team_ids, frozenset) or any(
            not isinstance(team_id, str) or not team_id.strip()
            for team_id in self.team_ids
        ):
            raise ValueError("Verified team membership context is malformed.")
        if not isinstance(self.member_team_ids, frozenset) or any(
            not isinstance(team_id, str) or not team_id.strip()
            for team_id in self.member_team_ids
        ):
            raise ValueError("Verified employee team context is malformed.")
        if not isinstance(self.organization_team_ids, frozenset) or any(
            not isinstance(team_id, str) or not team_id.strip()
            for team_id in self.organization_team_ids
        ):
            raise ValueError("Verified organization team context is malformed.")
        if self.role == "team_manager" and not self.team_ids:
            raise ValueError("A Team Manager must have a validated managed team.")

    @classmethod
    def from_current_user(
        cls, current_user: AuthenticatedCurrentUser
    ) -> "TrustedBusinessContext":
        user_id = current_user.id.strip() if isinstance(current_user.id, str) else ""
        organization_id = (
            current_user.organization_id.strip()
            if isinstance(current_user.organization_id, str)
            else ""
        )
        membership_id = (
            current_user.membership_id.strip()
            if isinstance(current_user.membership_id, str)
            else ""
        )
        role = (
            current_user.role.strip().lower()
            if isinstance(current_user.role, str)
            else ""
        )
        if not user_id or not organization_id or not membership_id:
            raise ValueError("An active organization membership is required.")
        if role not in {"admin", "employee", "team_manager", "viewer"}:
            raise ValueError("A verified organization role is required.")
        if not isinstance(current_user.team_ids, (tuple, list)) or any(
            not isinstance(team_id, str) or not team_id.strip()
            for team_id in current_user.team_ids
        ):
            raise ValueError("Verified team membership context is malformed.")
        if not isinstance(current_user.member_team_ids, (tuple, list)) or any(
            not isinstance(team_id, str) or not team_id.strip()
            for team_id in current_user.member_team_ids
        ):
            raise ValueError("Verified employee team context is malformed.")
        organization_team_ids = getattr(current_user, "organization_team_ids", ())
        if not isinstance(organization_team_ids, (tuple, list)) or any(
            not isinstance(team_id, str) or not team_id.strip()
            for team_id in organization_team_ids
        ):
            raise ValueError("Verified organization team context is malformed.")
        return cls(
            user_id=user_id,
            organization_id=organization_id,
            membership_id=membership_id,
            role=role,
            team_ids=frozenset(team_id.strip() for team_id in current_user.team_ids),
            member_team_ids=frozenset(
                team_id.strip() for team_id in current_user.member_team_ids
            ),
            organization_team_ids=frozenset(
                team_id.strip() for team_id in organization_team_ids
            ),
        )

    def can_access_team(self, team_id: str) -> bool:
        """Check validated role-specific team scope; callers still verify tenant."""
        if not isinstance(team_id, str) or not team_id.strip():
            return False
        if self.role == "admin":
            return team_id in self.organization_team_ids
        if self.role == "team_manager":
            return team_id in self.team_ids
        if self.role == "employee":
            return team_id in self.member_team_ids
        return False
