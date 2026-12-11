"""
Task 5 — Team management router tests.

Covers:
- Admin access to organization-wide team info.
- Team Manager access to only managed teams.
- Team Manager denial for unmanaged teams.
- Employee access to their own member teams.
- Employee denial for other teams.
- Viewer denial for all team access.
- Missing organization context rejection.
- Cross-organization isolation.
"""

import sys
import hashlib
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from backend.auth import CurrentUser, get_current_user, require_authenticated
import backend.src.teams.router as teams_router_module
from backend.src.teams.router import router as teams_router
from backend.src.business_ops.context import TrustedBusinessContext


def _user(
    role: str, org: str = "org-1", team_ids=(), member_team_ids=(), organization_team_ids=()
) -> CurrentUser:
    return CurrentUser(
        id=f"user-{role}",
        email=f"{role}@test.test",
        role=role,
        organization_id=org,
        membership_id=f"mem-{role}",
        team_ids=team_ids,
        member_team_ids=member_team_ids,
        organization_team_ids=organization_team_ids,
    )


def _app(user: CurrentUser) -> TestClient:
    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_router_and_test_harness_share_canonical_auth_dependency_object():
    dependencies = [
        dependency.call
        for route in teams_router.routes
        for dependency in route.dependant.dependencies
    ]
    assert require_authenticated in dependencies


# ---------------------------------------------------------------------------
# /teams/my-membership
# ---------------------------------------------------------------------------


def test_admin_sees_organization_level_membership():
    user = _user(
        "admin",
        "org-1",
        organization_team_ids=("team-org-1",),
    )
    client = _app(user)
    resp = client.get("/teams/my-membership")
    assert resp.status_code == 200
    body = resp.json()
    assert body["role"] == "admin"
    assert body["organization_id"] == "org-1"
    assert body["organization_team_ids"] == ["team-org-1"]
    assert body["accessible_teams"] == [
        {"team_id": "team-org-1", "scope": "organization"}
    ]


def test_team_manager_membership_shows_managed_teams():
    user = _user("team_manager", team_ids=("team-sales",), member_team_ids=())
    client = _app(user)
    resp = client.get("/teams/my-membership")
    assert resp.status_code == 200
    body = resp.json()
    assert "team-sales" in body["managed_team_ids"]
    assert body["member_team_ids"] == []
    assert any(t["scope"] == "managed" for t in body["accessible_teams"])


def test_employee_membership_shows_member_teams():
    user = _user("employee", member_team_ids=("team-dev",))
    client = _app(user)
    resp = client.get("/teams/my-membership")
    assert resp.status_code == 200
    body = resp.json()
    assert "team-dev" in body["member_team_ids"]
    assert body["managed_team_ids"] == []
    assert any(t["scope"] == "member" for t in body["accessible_teams"])


def test_viewer_denied_team_membership():
    user = _user("viewer")
    client = _app(user)
    resp = client.get("/teams/my-membership")
    assert resp.status_code == 403


def test_user_without_org_denied():
    user = CurrentUser(id="u", email="u@t.test", role="admin")
    client = _app(user)
    resp = client.get("/teams/my-membership")
    assert resp.status_code == 403


def test_employee_cannot_create_organization_invitation(monkeypatch):
    employee = TrustedBusinessContext(
        user_id="employee-id", organization_id="org-1", membership_id="membership-1",
        role="employee", team_ids=frozenset(), member_team_ids=frozenset(),
    )
    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[teams_router_module._get_trusted_context] = lambda: employee
    monkeypatch.setattr(teams_router_module, "_membership_repository", lambda: pytest.fail("Must reject before persistence."))
    response = TestClient(app).post("/teams/invitations", json={"email": "new@example.test", "role": "viewer"})
    assert response.status_code == 403


def test_admin_invitation_uses_only_digest_for_persistence(monkeypatch):
    admin = TrustedBusinessContext(
        user_id="admin-id", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    calls = []

    class FakeRepository:
        def create_invitation(self, **kwargs):
            calls.append(kwargs)
            return "invitation-id"

    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[teams_router_module._get_trusted_context] = lambda: admin
    monkeypatch.setattr(teams_router_module, "_membership_repository", lambda: FakeRepository())
    response = TestClient(app).post(
        "/teams/invitations",
        json={"email": "New@Example.test", "role": "employee"},
        headers={"X-Request-ID": "invite-test-1"},
    )
    assert response.status_code == 201
    body = response.json()
    token = body["invitation_token"]
    assert body["delivery"] == "manual_copy"
    assert body["email"] == "new@example.test"
    assert len(token) == 43
    assert calls[0]["email"] == "new@example.test"
    assert calls[0]["role"] == "employee"
    assert calls[0]["token_digest"] == hashlib.sha256(token.encode("ascii")).hexdigest()
    assert token not in calls[0]["token_digest"]


def test_admin_role_change_uses_audited_membership_repository(monkeypatch):
    admin = TrustedBusinessContext(
        user_id="admin-id", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    calls = []

    class FakeRepository:
        def change_membership(self, **kwargs):
            calls.append(kwargs)
            return "target-membership"

    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[teams_router_module._get_trusted_context] = lambda: admin
    monkeypatch.setattr(teams_router_module, "_membership_repository", lambda: FakeRepository())
    response = TestClient(app).patch(
        "/teams/memberships/target-membership",
        json={"role": "employee", "status": "suspended"},
    )
    assert response.status_code == 200
    assert response.json() == {"membership_id": "target-membership", "role": "employee", "status": "suspended"}
    assert calls[0]["context"].organization_id == "org-1"
    assert calls[0]["membership_id"] == "target-membership"


def test_team_manager_invitation_is_rejected_until_team_assignment_exists(monkeypatch):
    admin = TrustedBusinessContext(
        user_id="admin-id", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[teams_router_module._get_trusted_context] = lambda: admin
    monkeypatch.setattr(teams_router_module, "_membership_repository", lambda: pytest.fail("Manager invitation must be rejected before persistence."))

    response = TestClient(app).post(
        "/teams/invitations",
        json={"email": "manager@example.test", "role": "team_manager"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Team Manager invitations are unavailable until an approved team assignment workflow exists."


def test_admin_cannot_promote_employee_to_unassigned_team_manager(monkeypatch):
    admin = TrustedBusinessContext(
        user_id="admin-id", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )

    class FakeRepository:
        def organization_memberships(self, organization_id):
            assert organization_id == "org-1"
            return [{"id": "target-membership", "role": "employee"}]

        def change_membership(self, **_kwargs):
            pytest.fail("Unassigned manager promotion must be rejected before the RPC.")

    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[teams_router_module._get_trusted_context] = lambda: admin
    monkeypatch.setattr(teams_router_module, "_membership_repository", lambda: FakeRepository())
    response = TestClient(app).patch(
        "/teams/memberships/target-membership",
        json={"role": "team_manager", "status": "active"},
    )
    assert response.status_code == 409
    assert "existing authorized team assignment" in response.json()["detail"]


def test_admin_workforce_read_and_update_are_organization_scoped(monkeypatch):
    admin = TrustedBusinessContext(
        user_id="admin-id", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(), organization_team_ids=frozenset(),
    )
    member = {"user_id": "employee-id", "role": "employee", "status": "active", "email": "employee@example.test", "full_name": "Employee"}
    monkeypatch.setattr("backend.organization_membership.list_organization_memberships", lambda _repository, org: [member] if org == "org-1" else [])
    calls = []

    class FakeRepository:
        def workforce_settings(self, organization_id, user_ids):
            assert organization_id == "org-1"
            assert user_ids == ["employee-id"]
            return [{"organization_id": "org-1", "user_id": "employee-id", "availability": "available", "capacity": 4, "current_workload": 2}]

        def set_workforce_settings(self, **kwargs):
            calls.append(kwargs)
            return {"organization_id": "org-1", "user_id": "employee-id", "availability": "unavailable", "capacity": 3, "current_workload": 2}

    app = FastAPI()
    app.include_router(teams_router)
    app.dependency_overrides[teams_router_module._get_trusted_context] = lambda: admin
    monkeypatch.setattr(teams_router_module, "_membership_repository", lambda: FakeRepository())
    client = TestClient(app)
    listed = client.get("/teams/workforce")
    assert listed.status_code == 200
    assert listed.json()[0]["current_workload"] == 2
    updated = client.put("/teams/workforce/employee-id", json={"availability": "unavailable", "capacity": 3})
    assert updated.status_code == 200
    assert updated.json()["capacity"] == 3
    assert calls[0]["context"].organization_id == "org-1"
    assert calls[0]["user_id"] == "employee-id"


# ---------------------------------------------------------------------------
# /teams/access-check/{team_id}
# ---------------------------------------------------------------------------


def test_admin_access_check_allows_only_verified_organization_team():
    user = _user("admin", organization_team_ids=("team-org-1",))
    client = _app(user)
    resp = client.get("/teams/access-check/team-org-1")
    assert resp.status_code == 200
    assert resp.json()["access"] is True


def test_admin_denied_for_unverified_or_cross_organization_team():
    user = _user("admin", organization_team_ids=("team-org-1",))
    client = _app(user)
    assert client.get("/teams/access-check/team-org-2").status_code == 403


def test_team_manager_access_check_allows_managed_team():
    user = _user("team_manager", team_ids=("team-sales",))
    client = _app(user)
    resp = client.get("/teams/access-check/team-sales")
    assert resp.status_code == 200
    assert resp.json()["access"] is True


def test_team_manager_access_check_denies_unmanaged_team():
    user = _user("team_manager", team_ids=("team-sales",))
    client = _app(user)
    resp = client.get("/teams/access-check/team-other")
    assert resp.status_code == 403


def test_employee_access_check_allows_member_team():
    user = _user("employee", member_team_ids=("team-dev",))
    client = _app(user)
    resp = client.get("/teams/access-check/team-dev")
    assert resp.status_code == 200


def test_employee_access_check_denies_non_member_team():
    user = _user("employee", member_team_ids=("team-dev",))
    client = _app(user)
    resp = client.get("/teams/access-check/team-sales")
    assert resp.status_code == 403


def test_access_check_rejects_empty_team_id():
    user = _user("admin")
    client = _app(user)
    resp = client.get("/teams/access-check/   ")
    assert resp.status_code in {403, 422}


def test_team_manager_cannot_access_teams_via_member_team_ids():
    """
    team_ids (managed) and member_team_ids (membership) are distinct.
    A team_manager's member_team_ids should not grant management access.
    """
    # Simulate a team_manager who is also a member of a different team
    user = CurrentUser(
        id="mgr",
        email="mgr@t.test",
        role="team_manager",
        organization_id="org-1",
        membership_id="mem-mgr",
        team_ids=("team-managed",),
        member_team_ids=("team-other",),  # member of this team, not manager
    )
    client = _app(user)
    # Can access managed team
    assert client.get("/teams/access-check/team-managed").status_code == 200
    # Cannot manage the team they're only a member of (via team_ids check)
    # This test verifies the ROUTER level — the TrustedBusinessContext enforces distinction
    # team_manager uses team_ids for access — member_team_ids won't help them here
    resp = client.get("/teams/access-check/team-other")
    assert resp.status_code == 403


def test_cross_organization_team_access_denied():
    """Organization and team scope are fixed by verified membership."""
    user_org1 = _user("admin", org="org-1", organization_team_ids=("team-org-1",))
    client = _app(user_org1)
    membership = client.get("/teams/my-membership?organization_id=org-2")
    assert membership.status_code == 200
    assert membership.json()["organization_id"] == "org-1"
    assert client.get("/teams/access-check/team-org-2").status_code == 403


class _TeamManagementFake:
    def __init__(self):
        self.created = []
        self.assignments = []

    def admin_directory(self, context):
        return {"teams": [{"id": "team-1", "organization_id": context.organization_id, "name": "Engineering", "status": "active"}], "memberships": []}

    def create_team(self, context, name, correlation_id):
        self.created.append((context.organization_id, context.user_id, name, correlation_id))
        return "00000000-0000-4000-8000-000000000001"

    def set_member_status(self, context, team_id, user_id, member_status, correlation_id):
        self.assignments.append((context.organization_id, context.user_id, team_id, user_id, member_status, correlation_id))
        return "00000000-0000-4000-8000-000000000002"


def test_admin_team_directory_is_organization_scoped(monkeypatch):
    fake = _TeamManagementFake()
    monkeypatch.setattr(teams_router_module, "_team_management_repository", lambda: fake)
    response = _app(_user("admin", org="org-1")).get("/teams/manage")
    assert response.status_code == 200
    assert response.json()["teams"][0]["organization_id"] == "org-1"

    denied = _app(_user("team_manager", org="org-1")).get("/teams/manage")
    assert denied.status_code == 403


def test_admin_can_create_team_with_trimmed_name_and_correlation(monkeypatch):
    monkeypatch.setenv("TEAM_MANAGEMENT_WRITES_ENABLED", "true")
    fake = _TeamManagementFake()
    monkeypatch.setattr(teams_router_module, "_team_management_repository", lambda: fake)
    response = _app(_user("admin", org="org-1")).post(
        "/teams/teams", json={"name": "  Engineering  "}, headers={"X-Request-ID": "team-create-1"}
    )
    assert response.status_code == 201
    assert response.json()["name"] == "Engineering"
    assert fake.created == [("org-1", "user-admin", "Engineering", "team-create-1")]


def test_non_admin_cannot_create_or_assign_teams(monkeypatch):
    fake = _TeamManagementFake()
    monkeypatch.setattr(teams_router_module, "_team_management_repository", lambda: fake)
    client = _app(_user("employee", org="org-1"))
    assert client.post("/teams/teams", json={"name": "Engineering"}).status_code == 403
    assert client.put(
        "/teams/teams/00000000-0000-4000-8000-000000000001/members/00000000-0000-4000-8000-000000000002",
        json={"status": "active"},
    ).status_code == 403
    assert fake.created == []
    assert fake.assignments == []


def test_admin_assignment_uses_trusted_scope_and_validates_status(monkeypatch):
    monkeypatch.setenv("TEAM_MANAGEMENT_WRITES_ENABLED", "true")
    fake = _TeamManagementFake()
    monkeypatch.setattr(teams_router_module, "_team_management_repository", lambda: fake)
    team_id = "00000000-0000-4000-8000-000000000001"
    user_id = "00000000-0000-4000-8000-000000000002"
    client = _app(_user("admin", org="org-1"))
    response = client.put(f"/teams/teams/{team_id}/members/{user_id}", json={"status": "active"})
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert fake.assignments == [("org-1", "user-admin", team_id, user_id, "active", None)]
    invalid = client.put(f"/teams/teams/{team_id}/members/{user_id}", json={"status": "manager"})
    assert invalid.status_code == 422


def test_admin_team_writes_fail_closed_until_database_migration_is_enabled(monkeypatch):
    monkeypatch.delenv("TEAM_MANAGEMENT_WRITES_ENABLED", raising=False)
    fake = _TeamManagementFake()
    monkeypatch.setattr(teams_router_module, "_team_management_repository", lambda: fake)
    client = _app(_user("admin", org="org-1"))
    create = client.post("/teams/teams", json={"name": "Engineering"})
    assign = client.put(
        "/teams/teams/00000000-0000-4000-8000-000000000001/members/00000000-0000-4000-8000-000000000002",
        json={"status": "active"},
    )
    assert create.status_code == assign.status_code == 503
    assert fake.created == []
    assert fake.assignments == []
