import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import auth
from backend.src.business_ops.context import TrustedBusinessContext
from organization_membership import (
    SupabaseOrganizationMembershipRepository,
    list_organization_memberships,
    list_organization_profiles,
    resolve_membership_context,
)


class Query:
    def __init__(self, rows):
        self.rows = rows
        self.selected_fields = None

    def select(self, fields, **_kwargs):
        if fields != "*":
            self.selected_fields = [field.strip() for field in fields.split(",")]
        return self
    def eq(self, field, value):
        self.rows = [row for row in self.rows if row.get(field) == value]
        return self
    def in_(self, field, values):
        self.rows = [row for row in self.rows if row.get(field) in values]
        return self
    def limit(self, *_args, **_kwargs): return self
    def execute(self):
        if self.selected_fields is not None:
            return SimpleNamespace(data=[
                {field: row.get(field) for field in self.selected_fields}
                for row in self.rows
            ])
        return SimpleNamespace(data=self.rows)


class Database:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        value = self.tables.get(name)
        if isinstance(value, Exception):
            raise value
        return Query(value)


def test_membership_persistence_adapter_is_injected_and_fails_closed_on_api_error():
    class ErrorQuery(Query):
        def execute(self):
            return SimpleNamespace(data=[], error=RuntimeError("database unavailable"))

    class ErrorDatabase(Database):
        def table(self, name):
            return ErrorQuery(self.tables[name])

    repository = SupabaseOrganizationMembershipRepository(ErrorDatabase({"users": []}))
    with pytest.raises(RuntimeError, match="Membership database query failed"):
        repository.profile("auth-id")


def test_membership_persistence_adapter_requires_an_injected_client():
    with pytest.raises(ValueError, match="injected Supabase-compatible client"):
        SupabaseOrganizationMembershipRepository(object())


def test_membership_mutations_use_trusted_context_and_transactional_rpcs():
    class RpcCall:
        def __init__(self, name, params, calls):
            self.name, self.params, self.calls = name, params, calls

        def execute(self):
            self.calls.append((self.name, self.params))
            return SimpleNamespace(data="operation-id", error=None)

    class RpcDatabase:
        def __init__(self):
            self.calls = []

        def table(self, _name):
            return Query([])

        def rpc(self, name, params):
            return RpcCall(name, params, self.calls)

    db = RpcDatabase()
    repository = SupabaseOrganizationMembershipRepository(db)
    admin = TrustedBusinessContext(
        user_id="verified-admin", organization_id="verified-org",
        membership_id="verified-membership", role="admin", team_ids=frozenset(),
        organization_team_ids=frozenset(),
    )
    invitation_id = repository.create_invitation(
        context=admin, email="new@example.test", role="employee",
        token_digest="a" * 64, expires_at="2026-12-08T12:00:00+00:00",
    )
    changed_id = repository.change_membership(
        context=admin, membership_id="target-membership", role="viewer", status="active",
    )
    revoked_id = repository.revoke_invitation(
        context=admin, invitation_id="invitation-id",
    )
    accepted_id = repository.accept_invitation(
        token_digest="b" * 64, auth_user_id="verified-auth-user",
    )

    assert invitation_id == changed_id == revoked_id == accepted_id == "operation-id"
    assert db.calls[0][0] == "create_organization_invitation"
    assert db.calls[0][1]["p_actor_user_id"] == "verified-admin"
    assert db.calls[0][1]["p_organization_id"] == "verified-org"
    assert db.calls[1][0] == "change_organization_membership"
    assert db.calls[1][1]["p_actor_user_id"] == "verified-admin"
    assert db.calls[1][1]["p_membership_id"] == "target-membership"
    assert db.calls[2][0] == "revoke_organization_invitation"
    assert db.calls[2][1]["p_actor_user_id"] == "verified-admin"
    assert db.calls[2][1]["p_invitation_id"] == "invitation-id"
    assert db.calls[3][0] == "accept_organization_invitation"
    assert db.calls[3][1]["p_auth_user_id"] == "verified-auth-user"
    assert db.calls[3][1]["p_token_digest"] == "b" * 64


def test_organization_membership_listing_is_tenant_scoped_and_joins_only_safe_profile_fields():
    db = Database({
        "organizations": [{"id": "org-a", "status": "active"}],
        "organization_memberships": [
            {"id": "mem-a", "organization_id": "org-a", "user_id": "user-a", "role": "employee", "status": "active"},
            {"id": "mem-b", "organization_id": "org-b", "user_id": "user-b", "role": "admin", "status": "active"},
        ],
        "users": [
            {"id": "user-a", "email": "a@example.test", "full_name": "Member A", "password_hash": "must-not-select"},
            {"id": "user-b", "email": "b@example.test", "full_name": "Member B"},
        ],
    })
    result = list_organization_memberships(db, "org-a")
    assert result == [{
        "membership_id": "mem-a", "user_id": "user-a", "email": "a@example.test",
        "full_name": "Member A", "role": "employee", "status": "active",
    }]


def test_membership_mutation_repository_denies_non_admin_before_rpc():
    class RpcDatabase:
        def table(self, _name):
            return Query([])

        def rpc(self, *_args):
            pytest.fail("Non-admin must be rejected before the database call.")

    employee = TrustedBusinessContext(
        user_id="verified-user", organization_id="verified-org",
        membership_id="verified-membership", role="employee", team_ids=frozenset(),
        member_team_ids=frozenset({"team-a"}),
    )
    repository = SupabaseOrganizationMembershipRepository(RpcDatabase())
    with pytest.raises(PermissionError, match="Admin authorization"):
        repository.change_membership(
            context=employee, membership_id="target-membership", role="viewer", status="active",
        )


def database(
    role="Employee",
    memberships=None,
    teams=None,
    organization_status="active",
    team_status="active",
    team_organization_id="org-a",
):
    if teams is not None:
        team_memberships = teams
    elif role.strip().lower() in {"team manager", "team_manager"}:
        team_memberships = [{
            "team_id": "team-a", "organization_id": "org-a", "user_id": "auth-id",
            "status": "active", "role": "manager",
        }]
    elif role.strip().lower() == "employee":
        team_memberships = [{
            "team_id": "team-a", "organization_id": "org-a", "user_id": "auth-id",
            "status": "active", "role": "member",
        }]
    else:
        team_memberships = []
    return Database({
        "users": [{"id": "auth-id", "email": "staff@example.test", "full_name": "Staff"}],
        "organization_memberships": memberships if memberships is not None else [{
            "id": "membership-id", "organization_id": "org-a", "user_id": "auth-id",
            "role": role, "status": "active",
        }],
        "organizations": [{"id": "org-a", "status": organization_status}],
        "team_memberships": team_memberships,
        "teams": [{
            "id": "team-a",
            "organization_id": team_organization_id,
            "status": team_status,
        }],
    })


def test_active_membership_role_is_loaded_from_database_not_token_metadata(monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(auth, "validate_supabase_access_token", lambda _token: {
        "sub": "auth-id", "email": "spoof@example.test", "role": "admin",
        "user_metadata": {"role": "admin", "organization_id": "org-spoof"},
    })
    auth.configure_membership_client(database(role="Employee"))

    user = auth.get_current_user("Bearer test-token")

    assert user.id == "auth-id"
    assert user.email == "staff@example.test"
    assert user.role == "employee"
    assert user.organization_id == "org-a"
    assert user.team_ids == ()
    assert user.member_team_ids == ("team-a",)


@pytest.mark.parametrize("memberships", [[], [
    {"organization_id": "org-a", "user_id": "auth-id", "role": "Employee", "status": "inactive"}
], [
    {"organization_id": "org-a", "user_id": "auth-id", "role": "Employee", "status": "active"},
    {"organization_id": "org-b", "user_id": "auth-id", "role": "Employee", "status": "active"},
]])
def test_missing_inactive_or_ambiguous_membership_fails_closed(memberships):
    with pytest.raises(HTTPException):
        resolve_membership_context(database(memberships=memberships), "auth-id")


def test_unknown_role_fails_closed():
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(database(role="superadmin"), "auth-id")
    assert error.value.status_code == 403


def test_team_manager_requires_assigned_active_team():
    context = resolve_membership_context(database(role="Team Manager"), "auth-id")
    assert context["role"] == "team_manager"
    assert context["team_ids"] == ("team-a",)
    assert context["member_team_ids"] == ()


def test_employee_team_membership_is_distinct_from_managed_team_scope():
    context = resolve_membership_context(database(role="Employee"), "auth-id")

    assert context["team_ids"] == ()
    assert context["member_team_ids"] == ("team-a",)


def test_admin_team_scope_is_limited_to_active_verified_organization_teams():
    context = resolve_membership_context(database(role="Admin"), "auth-id")
    assert context["organization_team_ids"] == ("team-a",)
    assert context["team_ids"] == ()
    assert context["member_team_ids"] == ()


def test_admin_membership_fails_closed_when_team_catalog_is_unavailable():
    db = database(role="Admin")
    db.tables["teams"] = RuntimeError("team table unavailable")
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(db, "auth-id")
    assert error.value.status_code == 503


def test_employee_cannot_receive_team_manager_scope_from_membership_row():
    team_memberships = [{
        "team_id": "team-a",
        "organization_id": "org-a",
        "user_id": "auth-id",
        "status": "active",
        "role": "manager",
    }]
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(role="Employee", teams=team_memberships),
            "auth-id",
        )
    assert error.value.status_code == 403


def test_team_manager_without_team_scope_fails_closed():
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(database(role="Team Manager", teams=[]), "auth-id")
    assert error.value.status_code == 403


def test_inactive_organization_rejects_active_membership():
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(organization_status="inactive"),
            "auth-id",
        )
    assert error.value.status_code == 403
    assert "org-a" not in error.value.detail


@pytest.mark.parametrize("membership_status", ["suspended", "inactive", None, "unexpected"])
def test_non_active_or_missing_membership_status_fails_closed(membership_status):
    memberships = [{
        "id": "membership-id",
        "organization_id": "org-a",
        "user_id": "auth-id",
        "role": "Employee",
        "status": membership_status,
    }]
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(memberships=memberships),
            "auth-id",
        )
    assert error.value.status_code == 403


@pytest.mark.parametrize("organization_status", [None, "suspended", "unexpected"])
def test_missing_or_unexpected_organization_status_fails_closed(organization_status):
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(organization_status=organization_status),
            "auth-id",
        )
    assert error.value.status_code == 403


@pytest.mark.parametrize("team_status", ["inactive", None, "suspended", "unexpected"])
def test_inactive_or_invalid_team_status_fails_closed(team_status):
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(role="Team Manager", team_status=team_status),
            "auth-id",
        )
    assert error.value.status_code == 403
    assert "team-a" not in error.value.detail


def test_team_membership_from_another_organization_is_rejected():
    memberships = [{
        "id": "membership-id",
        "organization_id": "org-a",
        "user_id": "auth-id",
        "role": "Team Manager",
        "status": "active",
    }]
    team_memberships = [{
        "team_id": "team-a",
        "organization_id": "org-b",
        "user_id": "auth-id",
        "status": "active",
        "role": "manager",
    }]
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(role="Team Manager", memberships=memberships, teams=team_memberships),
            "auth-id",
        )
    assert error.value.status_code == 403


def test_membership_in_another_organization_is_not_selected_implicitly():
    memberships = [
        {
            "id": "membership-a",
            "organization_id": "org-a",
            "user_id": "auth-id",
            "role": "Employee",
            "status": "active",
        },
        {
            "id": "membership-b",
            "organization_id": "org-b",
            "user_id": "auth-id",
            "role": "Admin",
            "status": "active",
        },
    ]
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(
            database(memberships=memberships),
            "auth-id",
        )
    assert error.value.status_code == 403
    assert "org-a" not in error.value.detail
    assert "org-b" not in error.value.detail


def test_missing_organization_status_schema_fails_closed():
    db = Database({
        "users": [{"id": "auth-id", "email": "staff@example.test"}],
        "organization_memberships": [{
            "id": "membership-id",
            "organization_id": "org-a",
            "user_id": "auth-id",
            "role": "Employee",
            "status": "active",
        }],
        "organizations": RuntimeError("status column missing"),
    })
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(db, "auth-id")
    assert error.value.status_code == 503


def test_organization_profile_listing_requires_active_organization():
    profiles = list_organization_profiles(database(), "org-a")
    assert len(profiles) == 1
    assert profiles[0]["role"] == "employee"

    with pytest.raises(HTTPException) as error:
        list_organization_profiles(
            database(organization_status="inactive"),
            "org-a",
        )
    assert error.value.status_code == 403


def test_missing_membership_schema_fails_closed():
    db = Database({"users": [{"id": "auth-id", "email": "staff@example.test"}],
                   "organization_memberships": RuntimeError("table missing")})
    with pytest.raises(HTTPException) as error:
        resolve_membership_context(db, "auth-id")
    assert error.value.status_code == 503


def test_missing_profile_fails_closed_before_membership_is_accepted():
    db = Database({
        "users": [],
        "organization_memberships": [{
            "id": "membership-id", "organization_id": "org-a", "user_id": "auth-id",
            "role": "Admin", "status": "active",
        }],
    })

    with pytest.raises(HTTPException) as error:
        resolve_membership_context(db, "auth-id")

    assert error.value.status_code == 403


def test_profile_identity_mismatch_and_missing_membership_id_fail_closed():
    mismatched_profile = database()
    mismatched_profile.tables["users"][0]["id"] = "another-user"
    with pytest.raises(HTTPException) as profile_error:
        resolve_membership_context(mismatched_profile, "auth-id")
    assert profile_error.value.status_code == 403

    missing_membership_id = database()
    missing_membership_id.tables["organization_memberships"][0]["id"] = None
    with pytest.raises(HTTPException) as membership_error:
        resolve_membership_context(missing_membership_id, "auth-id")
    assert membership_error.value.status_code == 403


def test_legacy_auth_profile_trigger_is_explicitly_not_approved():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "01_auth_and_users.sql"
    )
    migration = migration_path.read_text(encoding="utf-8")

    assert "LEGACY DRAFT - DO NOT APPLY" in migration
    assert "SECURITY DEFINER" in migration
    assert "SET search_path = ''" in migration
    assert "function owner/ACL has not been verified" in migration
