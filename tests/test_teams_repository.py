"""Focused contract tests for the tenant-scoped team RPC adapter."""

from types import SimpleNamespace

import pytest

from backend.src.teams.repository import (
    OrganizationMembershipNotEligible,
    SupabaseTeamManagementRepository,
    TeamMembershipNotFound,
    TeamNameConflict,
    TeamNotFound,
)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        ({"code": "23505", "message": "unique violation"}, TeamNameConflict),
        ({"code": "P0001", "message": "team_name_unavailable"}, TeamNameConflict),
        ({"code": "P0002", "message": "team_not_found"}, TeamNotFound),
        ({"code": "P0002", "message": "team_membership_not_found"}, TeamMembershipNotFound),
        ({"code": "42501", "message": "organization_membership_not_eligible"}, OrganizationMembershipNotEligible),
    ],
)
def test_team_rpc_errors_are_mapped_to_safe_domain_errors(error, expected):
    mapped = SupabaseTeamManagementRepository._translate_rpc_error(error)
    assert isinstance(mapped, expected)
    assert "team" in str(mapped).lower() or "employee" in str(mapped).lower()


def test_team_name_unavailable_text_is_sanitized():
    mapped = SupabaseTeamManagementRepository._translate_rpc_error(
        SimpleNamespace(code="P0001", message="team_name_unavailable")
    )
    assert isinstance(mapped, TeamNameConflict)
    assert "team_name_unavailable" not in str(mapped)
