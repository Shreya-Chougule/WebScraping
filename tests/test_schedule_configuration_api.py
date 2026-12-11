from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import CurrentUser, require_authenticated
from src.business_ops.router import (
    business_ops_router,
    get_schedule_configuration_repository,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops import supabase_factory


def _current_user(role="admin"):
    return CurrentUser(
        id=str(uuid4()), email="schedule@example.invalid", role=role,
        organization_id=str(uuid4()), membership_id=str(uuid4()),
        team_ids=(), member_team_ids=(), organization_team_ids=(),
    )


def _app(user, schedule):
    app = FastAPI()
    app.include_router(business_ops_router)
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_schedule_configuration_repository] = lambda: SimpleNamespace(
        context=SimpleNamespace(role=user.role), get=schedule.get, save=schedule.save
    )
    return TestClient(app)


def test_schedule_configuration_is_tenant_scoped_and_never_enables_execution():
    user = _current_user()
    saved_rows = []

    class Schedule:
        def get(self):
            return saved_rows[-1] if saved_rows else None

        def save(self, **values):
            assert values["enabled"] is False
            row = {"organization_id": user.organization_id, **values}
            saved_rows.append(row)
            return row

    client = _app(user, Schedule())
    before = client.get("/schedule-config")
    assert before.status_code == 200
    assert before.json() == {"schedule_configuration": None, "execution_enabled": False}

    response = client.put("/schedule-config", json={
        "timezone_name": "Asia/Kolkata", "frequency": "weekly", "time_of_day": "09:30",
        "weekdays": [0, 2, 4], "max_pages": 2, "idempotency_key": "scheduler-config-001",
    })
    assert response.status_code == 200
    assert response.json()["execution_enabled"] is False
    assert response.json()["schedule_configuration"]["configuration"] == {
        "frequency": "weekly", "time_of_day": "09:30", "weekdays": [0, 2, 4], "max_pages": 2,
    }
    assert client.get("/schedule-config").json()["schedule_configuration"]["organization_id"] == user.organization_id


def test_schedule_configuration_rejects_non_admin_and_invalid_values():
    user = _current_user("employee")
    client = _app(user, SimpleNamespace(get=lambda: None, save=lambda **_values: None))
    payload = {
        "timezone_name": "Asia/Kolkata", "frequency": "daily", "time_of_day": "09:30",
        "weekdays": [], "max_pages": 1, "idempotency_key": "scheduler-config-002",
    }
    assert client.put("/schedule-config", json=payload).status_code == 403

    admin_client = _app(_current_user(), SimpleNamespace(get=lambda: None, save=lambda **_values: None))
    invalid_timezone = {**payload, "timezone_name": "Not/A_Timezone"}
    assert admin_client.put("/schedule-config", json=invalid_timezone).status_code == 422
    weekly_without_days = {**payload, "frequency": "weekly"}
    assert admin_client.put("/schedule-config", json=weekly_without_days).status_code == 422


def test_schedule_repository_dependency_builds_tenant_bound_adapter_without_business_runtime(monkeypatch):
    user = _current_user()

    class Client:
        def table(self, _name):
            return self

        def rpc(self, _name, _args):
            return self

    client = Client()
    monkeypatch.setattr(supabase_factory, "create_persistent_supabase_client", lambda: client)

    repository = get_schedule_configuration_repository(
        context=TrustedBusinessContext.from_current_user(user)
    )

    assert repository.context.user_id == user.id
    assert repository.bound_organization_id == user.organization_id
    assert callable(repository.get)
    assert callable(repository.save)
