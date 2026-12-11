from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import CurrentUser, require_authenticated
from src.platforms.router import (
    get_business_operations_runtime,
    get_platform_opportunity_repository,
    tenant_projects_router,
)


ORG_A = str(uuid4())
ORG_B = str(uuid4())
ADMIN = str(uuid4())
EMPLOYEE = str(uuid4())
ASSOCIATION_A = str(uuid4())
ASSOCIATION_B = str(uuid4())
CANONICAL_A = str(uuid4())
CANONICAL_B = str(uuid4())
ASSOCIATION_A2 = str(uuid4())
CANONICAL_A2 = str(uuid4())


class FakeOpportunityRepository:
    def list_associations(self, *, qualifying_status=None):
        rows = [
            {"id": ASSOCIATION_A, "organization_id": ORG_A,
             "canonical_project_id": CANONICAL_A, "qualifying_status": "approved",
             "qualification_score": 80, "created_at": datetime.now(timezone.utc).isoformat()},
            {"id": ASSOCIATION_B, "organization_id": ORG_B,
             "canonical_project_id": CANONICAL_B, "qualifying_status": "approved",
             "qualification_score": 90, "created_at": datetime.now(timezone.utc).isoformat()},
        ]
        if qualifying_status is not None:
            rows.append({
                "id": ASSOCIATION_A2, "organization_id": ORG_A,
                "canonical_project_id": CANONICAL_A2, "qualifying_status": "approved",
                "qualification_score": 95, "created_at": "2020-01-01T00:00:00+00:00",
            })
        return [
            r for r in rows
            if r["organization_id"] == active_user.organization_id
            and (qualifying_status is None or r["qualifying_status"] == qualifying_status)
        ]

    def get_canonical_projects(self, project_ids):
        return (
            [
            {"id": CANONICAL_A, "title": "Tenant A project", "original_url": "https://a.invalid/1",
             "description": "Synthetic opportunity", "project_type": "Web", "category": "QA",
             "budget": "100", "currency": "USD", "required_technologies": ["Python"]}
            for project_id in project_ids if project_id == CANONICAL_A
            ] + [
            {"id": CANONICAL_B, "title": "Tenant B project", "original_url": "https://b.invalid/1",
             "description": "Synthetic opportunity", "project_type": "Mobile", "category": "QA",
             "budget": "200", "currency": "USD", "required_technologies": ["React"]}
            for project_id in project_ids if project_id == CANONICAL_B
            ] + [
            {"id": CANONICAL_A2, "title": "Higher scoring tenant A project",
             "original_url": "https://a.invalid/2", "description": "Synthetic opportunity",
             "project_type": "Web", "category": "QA", "budget": "300", "currency": "USD",
             "required_technologies": ["Python"]}
            for project_id in project_ids if project_id == CANONICAL_A2
            ]
        )


active_user = CurrentUser(id=ADMIN, email="admin@example.invalid", role="admin",
                          organization_id=ORG_A, membership_id=str(uuid4()))


class FakeRuntime:
    def service(self, name):
        assert name == "assignment"
        return SimpleNamespace(list_assignments=lambda **kwargs: SimpleNamespace(
            assignments=[SimpleNamespace(project_id=ASSOCIATION_A)]
        ))


def test_tenant_project_listing_detail_analytics_and_role_scope():
    global active_user
    app = FastAPI()
    app.include_router(tenant_projects_router)
    app.dependency_overrides[require_authenticated] = lambda: active_user
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: FakeOpportunityRepository()
    app.dependency_overrides[get_business_operations_runtime] = lambda: FakeRuntime()
    client = TestClient(app)

    admin_rows = client.get("/projects").json()
    assert [row["id"] for row in admin_rows] == [ASSOCIATION_A]
    assert admin_rows[0]["canonical_project_id"] == CANONICAL_A
    assert client.get(f"/projects/{ASSOCIATION_A}").status_code == 200
    assert client.get(f"/projects/{ASSOCIATION_B}").status_code == 404
    assert client.get("/projects/search?category=QA&technology=python").json()[0]["id"] == ASSOCIATION_A
    analytics = client.get("/analytics/dashboard").json()
    assert analytics["total_projects"] == 1
    assert analytics["projects_by_type"] == {"Web": 1, "Mobile": 0, "Both": 0, "Unspecified": 0}
    daily = client.get("/analytics/daily-opportunities", params={
        "date": datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    }).json()
    assert daily["total_projects"] == 1
    assert daily["timezone"] == "Asia/Kolkata"

    active_user = CurrentUser(id=EMPLOYEE, email="employee@example.invalid", role="employee",
                              organization_id=ORG_A, membership_id=str(uuid4()))
    assert [row["id"] for row in client.get("/projects").json()] == [ASSOCIATION_A]

    active_user = CurrentUser(id=str(uuid4()), email="viewer@example.invalid", role="viewer",
                              organization_id=ORG_B, membership_id=str(uuid4()))
    viewer_rows = client.get("/projects").json()
    assert [row["id"] for row in viewer_rows] == [ASSOCIATION_B]


def test_project_search_filters_and_prioritizes_qualified_opportunities():
    global active_user
    app = FastAPI()
    app.include_router(tenant_projects_router)
    app.dependency_overrides[require_authenticated] = lambda: active_user
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: FakeOpportunityRepository()
    app.dependency_overrides[get_business_operations_runtime] = lambda: FakeRuntime()
    client = TestClient(app)
    active_user = CurrentUser(id=ADMIN, email="admin@example.invalid", role="admin",
                              organization_id=ORG_A, membership_id=str(uuid4()))
    approved = client.get("/projects/search?qualifying_status=approved&sort_by=qualification_score")
    assert approved.status_code == 200
    assert [row["id"] for row in approved.json()] == [ASSOCIATION_A2, ASSOCIATION_A]
    pending = client.get("/projects/search?qualifying_status=pending")
    assert pending.status_code == 200 and pending.json() == []
    assert client.get("/projects/search?qualifying_status=unknown").status_code == 422
    assert client.get("/projects/search?sort_by=client_quality").status_code == 422


def test_tenant_project_exports_are_scoped_and_spreadsheet_safe():
    global active_user
    app = FastAPI()
    app.include_router(tenant_projects_router)
    app.dependency_overrides[require_authenticated] = lambda: active_user
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: FakeOpportunityRepository()
    app.dependency_overrides[get_business_operations_runtime] = lambda: FakeRuntime()
    active_user = CurrentUser(id=ADMIN, email="admin@example.invalid", role="admin",
                              organization_id=ORG_A, membership_id=str(uuid4()))
    client = TestClient(app)

    csv_response = client.get("/projects/export?format=csv")
    assert csv_response.status_code == 200
    assert csv_response.headers["content-type"].startswith("text/csv")
    assert "Tenant A project" in csv_response.text
    assert "Tenant B project" not in csv_response.text
    assert "client_name" not in csv_response.text and "contact_info" not in csv_response.text

    excel_response = client.get("/projects/export?format=xlsx")
    assert excel_response.status_code == 200
    assert excel_response.content.startswith(b"PK")
    assert "spreadsheetml.sheet" in excel_response.headers["content-type"]
    assert client.get("/projects/export?source_id=source-a").status_code == 422
    assert client.get("/projects/export?format=unknown").status_code == 422
