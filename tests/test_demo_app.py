"""HTTP-level checks for the isolated, synthetic local application."""

import pytest
from fastapi.testclient import TestClient

from backend.demo_app import create_demo_app
from backend.main import app as production_app


@pytest.fixture
def demo_client():
    return TestClient(create_demo_app())


def _login(client, username="admin"):
    response = client.post("/demo/auth/login", json={"username": username})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_demo_login_and_actual_router_reads_are_synthetic_and_authenticated(demo_client):
    assert demo_client.get("/teams/my-membership").status_code == 401
    headers = _login(demo_client)
    assert demo_client.get("/demo/auth/me", headers=headers).json()["demo"] is True
    assert demo_client.get("/teams/my-membership", headers=headers).status_code == 200
    assert demo_client.get("/platforms/capabilities", headers=headers).status_code == 200
    docs = demo_client.get("/knowledge/documents", headers=headers)
    assert docs.status_code == 200
    assert docs.json()["documents"][0]["id"] == "demo-kb-doc-1"
    assert demo_client.get("/knowledge/documents/demo-kb-doc-1/versions", headers=headers).json()["versions"][0]["approval_status"] == "approved"
    assert demo_client.get("/demo/opportunities", headers=headers).json()["opportunities"][0]["synthetic"] is True
    chat = demo_client.post("/chat", headers=headers, json={"message": "Summarize the approved synthetic service overview."})
    assert chat.status_code == 200, chat.text
    assert chat.json()["knowledge_sources"][0]["id"] == "demo-kb-v1"
    project_search = demo_client.post("/chat", headers=headers, json={"message": "Show projects requiring Python."})
    assert project_search.status_code == 200, project_search.text
    assert "Synthetic approved React and FastAPI dashboard" in project_search.json()["message"]["content"]
    assert project_search.json()["application_sources"] == [{
        "id": "demo-opportunity-1",
        "title": "Synthetic approved React and FastAPI dashboard",
        "category": "Web",
        "record_type": "opportunity",
        "status": "",
        "stage": "",
        "required_technologies": ["React", "FastAPI", "Python"],
        "qualification_status": "approved",
        "summary": "",
    }]
    escalation = demo_client.post("/chat", headers=headers, json={"message": "Can you commit to a fixed price quote?"})
    assert escalation.status_code == 200, escalation.text
    assert escalation.json()["is_escalated"] is True
    assert escalation.json()["escalation_notification_status"] in {"queued", "pending", "unavailable"}
    other = _login(demo_client, "other-admin")
    cross_org_search = demo_client.post("/chat", headers=other, json={"message": "Show projects requiring Python."})
    assert cross_org_search.status_code == 200, cross_org_search.text
    assert "Synthetic approved React and FastAPI dashboard" not in cross_org_search.json()["message"]["content"]
    assert cross_org_search.json()["application_sources"] == []
    conversation_id = chat.json()["conversation_id"]
    assert demo_client.get(f"/chat/conversations/{conversation_id}", headers=other).status_code == 404
    assert demo_client.get("/qualifications", headers=headers).status_code == 404


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:3000"])
def test_demo_login_preflight_allows_only_required_browser_headers(demo_client, origin):
    response = demo_client.options(
        "/demo/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,authorization",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "content-type" in allowed_headers
    assert "authorization" in allowed_headers
    assert response.headers.get("access-control-allow-credentials") is None


def test_demo_cors_headers_cover_login_and_authenticated_api_response(demo_client):
    origin = "http://localhost:3000"
    login = demo_client.post(
        "/demo/auth/login",
        json={"username": "admin"},
        headers={"Origin": origin},
    )
    assert login.status_code == 200
    assert login.headers["access-control-allow-origin"] == origin

    token = login.json()["access_token"]
    current_user = demo_client.get(
        "/demo/auth/me",
        headers={"Origin": origin, "Authorization": f"Bearer {token}"},
    )
    assert current_user.status_code == 200
    assert current_user.json()["demo"] is True
    assert current_user.headers["access-control-allow-origin"] == origin


def test_demo_cors_allows_an_explicit_alternate_loopback_port(monkeypatch):
    monkeypatch.setenv("DEMO_FRONTEND_ORIGINS", "http://127.0.0.1:3001")
    client = TestClient(create_demo_app())
    response = client.options(
        "/demo/auth/login",
        headers={
            "Origin": "http://127.0.0.1:3001",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:3001"


def test_demo_cors_rejects_non_loopback_and_wildcard_origins(monkeypatch):
    monkeypatch.setenv("DEMO_FRONTEND_ORIGINS", "https://public.example")
    with pytest.raises(RuntimeError, match="only permits exact HTTP loopback"):
        create_demo_app()
    monkeypatch.setenv("DEMO_FRONTEND_ORIGINS", "*")
    with pytest.raises(RuntimeError, match="exact loopback frontend origins"):
        create_demo_app()


def test_demo_cors_rejects_unapproved_origins(demo_client):
    origin = "https://untrusted.example"
    preflight = demo_client.options(
        "/demo/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 400
    assert preflight.headers.get("access-control-allow-origin") is None

    actual = demo_client.post(
        "/demo/auth/login",
        json={"username": "admin"},
        headers={"Origin": origin},
    )
    assert actual.status_code == 200
    assert actual.headers.get("access-control-allow-origin") is None


def test_demo_dashboard_projects_and_daily_analytics_use_scoped_repository(demo_client):
    admin = _login(demo_client)
    projects = demo_client.get("/projects", headers=admin)
    assert projects.status_code == 200
    assert len(projects.json()) == 2
    assert all(row["id"].startswith("demo-opportunity-") for row in projects.json())

    search = demo_client.get("/projects/search?limit=20&offset=0&project_type=Web", headers=admin)
    assert search.status_code == 200
    assert [row["id"] for row in search.json()] == ["demo-opportunity-1"]
    detail = demo_client.get("/projects/demo-opportunity-1", headers=admin)
    assert detail.status_code == 200
    assert detail.json()["organization_id"] == "10000000-0000-0000-0000-000000000001"

    analytics = demo_client.get("/analytics/dashboard", headers=admin)
    assert analytics.status_code == 200
    body = analytics.json()
    assert body["total_projects"] == len(projects.json())
    assert body["scheduler_enabled"] is False
    assert body["projects_by_type"]["Web"] == 1
    assert body["projects_by_source"][0]["project_count"] == 2

    today = demo_client.get("/analytics/daily-opportunities", headers=admin)
    assert today.status_code == 200
    assert today.json()["timezone"] == "Asia/Kolkata"
    assert today.json()["total_projects"] == 1
    historical_date = projects.json()[1]["posted_date"]
    historical = demo_client.get(f"/analytics/daily-opportunities?date={historical_date}", headers=admin)
    assert historical.status_code == 200
    assert historical.json()["is_historical"] is True


def test_demo_simulated_discovery_normalizes_and_deduplicates_without_approving(demo_client):
    admin = _login(demo_client)
    first = demo_client.post("/demo/discovery/run", headers=admin, json={})
    assert first.status_code == 200, first.text
    assert first.json()["mode"] == "synthetic_local"
    assert first.json()["inserted"] == 1
    candidate = first.json()["opportunities"][0]
    assert candidate["required_technologies"] == ["React", "Python", "FastAPI"]
    assert 0 <= candidate["confidence_score"] <= 1
    assert candidate["is_qualified"] is False
    assert candidate["qualifying_status"] == "pending_review"

    repeated = demo_client.post("/demo/discovery/run", headers=admin, json={})
    assert repeated.status_code == 200
    assert repeated.json()["inserted"] == 0
    assert repeated.json()["duplicate_skipped"] == 1
    rows = demo_client.get("/projects", headers=admin).json()
    assert sum(row["original_url"] == candidate["original_url"] for row in rows) == 1
    analytics = demo_client.get("/analytics/dashboard", headers=admin).json()
    assert analytics["duplicates_skipped"] == 1
    assert analytics["total_projects"] == 3
    assert demo_client.get("/scraping-runs", headers=admin).json()[0]["run_type"] == "synthetic_discovery"

    assignment = demo_client.post(
        f"/assignments/{candidate['id']}/assign", headers=admin,
        json={"assignee_id": "70000000-0000-0000-0000-000000000007"},
    )
    assert assignment.status_code == 404


def test_demo_data_endpoints_require_auth_and_isolate_other_organization(demo_client):
    for path in ("/projects", "/analytics/dashboard", "/analytics/daily-opportunities", "/sources", "/keywords", "/scraping-runs", "/schedules", "/schedules/status"):
        assert demo_client.get(path).status_code == 401

    other = _login(demo_client, "other-admin")
    assert demo_client.get("/projects", headers=other).json() == []
    assert demo_client.get("/projects/search", headers=other).json() == []
    assert demo_client.get("/projects/demo-opportunity-1", headers=other).status_code == 404
    assert demo_client.get("/analytics/dashboard", headers=other).json()["total_projects"] == 0

    viewer = _login(demo_client, "viewer")
    assert demo_client.post("/demo/discovery/run", headers=viewer, json={}).status_code == 403


def test_demo_sources_activity_schedule_and_export_contracts_are_safe(demo_client):
    admin = _login(demo_client)
    sources = demo_client.get("/sources?is_active=true", headers=admin)
    assert sources.status_code == 200
    assert sources.json()[0]["scraping_rules"]["demo_only"] is True
    keywords = demo_client.get("/keywords", headers=admin)
    assert keywords.status_code == 200 and "FastAPI" in [row["keyword"] for row in keywords.json()]
    runs = demo_client.get("/scraping-runs?limit=20&offset=0", headers=admin)
    assert runs.status_code == 200
    assert runs.json()[0]["run_type"] == "synthetic_seed"
    schedules = demo_client.get("/schedules", headers=admin)
    assert schedules.status_code == 200 and schedules.json() == []
    status = demo_client.get("/schedules/status", headers=admin)
    assert status.json() == {"scheduler_enabled": False, "running": False, "default_timezone": "Asia/Kolkata"}

    csv_export = demo_client.get("/projects/export?format=csv", headers=admin)
    assert csv_export.status_code == 200
    assert "Synthetic approved React" in csv_export.text
    xlsx_export = demo_client.get("/projects/export?format=excel", headers=admin)
    assert xlsx_export.status_code == 200
    assert xlsx_export.headers["content-type"].startswith("application/vnd.openxmlformats")

    # The live scraper route is deliberately not mounted in the local demo.
    assert demo_client.post("/scrape/truelancer/manual", headers=admin, json={}).status_code == 404
    assert demo_client.post("/demo/discovery/run", headers=admin, json={}).status_code == 200


def test_demo_project_write_contracts_reject_client_tenant_and_keep_qualification_pending(demo_client):
    admin = _login(demo_client)
    forbidden = demo_client.post("/projects", headers=admin, json={
        "title": "Forged tenant opportunity", "original_url": "https://example.invalid/item",
        "organization_id": "20000000-0000-0000-0000-000000000002",
    })
    assert forbidden.status_code == 422

    created = demo_client.post("/projects", headers=admin, json={
        "title": "Synthetic Django web implementation",
        "description": "Python and Django web development.",
        "original_url": "https://manual.example.invalid/synthetic-django",
    })
    assert created.status_code == 201, created.text
    assert created.json()["organization_id"] == "10000000-0000-0000-0000-000000000001"
    assert created.json()["qualifying_status"] == "pending_review"

    other = _login(demo_client, "other-admin")
    assert demo_client.patch(f"/projects/{created.json()['id']}", headers=other,
                             json={"title": "Cross-tenant edit"}).status_code == 404


def test_demo_business_operations_are_http_bound_to_membership_and_role(demo_client):
    admin = _login(demo_client, "admin")
    employee_id = "70000000-0000-0000-0000-000000000007"
    assignment = demo_client.post(
        "/assignments/demo-opportunity-1/assign",
        headers=admin,
        json={"assignee_id": employee_id, "actor_user_id": "forged-actor"},
    )
    assert assignment.status_code == 201, assignment.text
    assert assignment.json()["assigned_by"] == "50000000-0000-0000-0000-000000000005"
    employee_headers = _login(demo_client, "employee")
    assignment_notifications = demo_client.get("/demo/notifications", headers=employee_headers)
    assert assignment_notifications.status_code == 200
    assert all(item["recipient_user_id"] == employee_id for item in assignment_notifications.json()["notifications"])

    viewer = _login(demo_client, "viewer")
    denied = demo_client.post(
        "/assignments/demo-opportunity-1/assign",
        headers=viewer,
        json={"assignee_id": employee_id},
    )
    assert denied.status_code == 403

    manager = _login(demo_client, "manager")
    manager_denied = demo_client.post(
        "/assignments/demo-opportunity-1/reassign", headers=manager,
        json={"new_assignee_id": employee_id},
    )
    assert manager_denied.status_code == 403

    foreign = _login(demo_client, "other-admin")
    assert demo_client.get("/assignments/demo-opportunity-1/history", headers=foreign).status_code == 404
    assert demo_client.get("/contacts", headers=foreign).json()["contacts"] == []

    contact = demo_client.post(
        "/contacts", headers=admin,
        json={"project_id": "demo-opportunity-1", "name": "Synthetic Contact", "email": "client@demo.invalid"},
    )
    assert contact.status_code == 201, contact.text
    assert contact.json()["is_verified"] is False
    verified = demo_client.patch(
        f"/contacts/{contact.json()['id']}", headers=admin, json={"is_verified": True},
    )
    assert verified.status_code == 200 and verified.json()["is_verified"] is True


def test_demo_pricing_review_requires_explicit_reviewer_identity(demo_client):
    admin = _login(demo_client, "admin")
    # Use the actual scoped service route path; pricing capability is attached
    # only to the dedicated synthetic reviewer, not inferred from Admin.
    assert demo_client.get("/demo/roles", headers=admin).status_code == 200
    assert demo_client.post("/proposals/not-a-proposal/pricing/approve", headers=admin, json={}).status_code in {403, 404}

    reviewer = _login(demo_client, "reviewer")
    assert demo_client.get("/demo/auth/me", headers=reviewer).json()["role"] == "admin"


def test_six_service_api_workflow_uses_existing_http_contracts(demo_client):
    admin = _login(demo_client, "admin")
    employee_id = "70000000-0000-0000-0000-000000000007"
    assert demo_client.get("/platforms/capabilities", headers=admin).status_code == 200
    assert demo_client.get("/knowledge/documents", headers=admin).status_code == 200

    assigned = demo_client.post("/assignments/demo-opportunity-1/assign", headers=admin,
                                json={"assignee_id": employee_id})
    assert assigned.status_code == 201, assigned.text
    contact = demo_client.post("/contacts", headers=admin, json={
        "project_id": "demo-opportunity-1", "name": "Synthetic Client",
        "email": "client@demo.invalid",
    })
    assert contact.status_code == 201, contact.text
    contact_id = contact.json()["id"]
    assert demo_client.patch(f"/contacts/{contact_id}", headers=admin,
                             json={"is_verified": True}).status_code == 200

    template = demo_client.post("/templates", headers=admin, json={
        "name": "Synthetic Introduction", "template_type": "introduction",
        "channel": "email", "body_template": "Hello {client_name}",
        "requires_approved_knowledge": True,
    })
    assert template.status_code == 201, template.text
    preview = demo_client.post(f"/templates/{template.json()['id']}/preview", headers=admin,
                               json={"context": {"client_name": "Synthetic Client"},
                                     "project_id": "demo-opportunity-1", "contact_id": contact_id})
    assert preview.status_code == 200, preview.text

    outreach = demo_client.post("/communications/outreach/demo-opportunity-1", headers=admin,
                                json={"contact_id": contact_id, "channel": "email",
                                      "template_id": template.json()["id"],
                                      "idempotency_key": "demo-outreach-1",
                                      "mark_manual_sent": True})
    assert outreach.status_code == 201, outreach.text
    assert outreach.json()["message"]["delivery_status"] == "manual_sent"
    conversation_id = outreach.json()["conversation"]["id"]

    follow_up = demo_client.post("/follow-ups", headers=admin, json={
        "project_id": "demo-opportunity-1", "contact_id": contact_id,
        "mode": "manual", "channel": "email", "body": "Synthetic follow-up",
    })
    assert follow_up.status_code == 201, follow_up.text
    reply = demo_client.post(f"/communications/conversations/{conversation_id}/replies",
                             headers=admin, json={"body": "Synthetic reply"})
    assert reply.status_code == 201, reply.text
    follow_up_after_reply = demo_client.get("/follow-ups", headers=admin).json()["follow_ups"]
    assert next(row for row in follow_up_after_reply if row["id"] == follow_up.json()["id"])["status"] == "cancelled"

    deal = demo_client.post("/deals", headers=admin, json={
        "project_id": "demo-opportunity-1", "contact_id": contact_id,
        "title": "Synthetic Deal",
    })
    assert deal.status_code == 201, deal.text
    deal_id = deal.json()["id"]
    assert demo_client.patch(f"/deals/{deal_id}/stage", headers=admin,
                             json={"stage": "CONTACTED"}).status_code == 200
    proposal = demo_client.post(f"/deals/{deal_id}/proposals", headers=admin,
                                json={"deal_id": deal_id, "title": "Synthetic Proposal"})
    assert proposal.status_code == 201, proposal.text
    proposal_id = proposal.json()["id"]
    version = demo_client.post(f"/proposals/{proposal_id}/versions", headers=admin,
                               json={"revision_reason": "Demo reviewed scope"})
    assert version.status_code == 200, version.text
    pricing = demo_client.put(f"/proposals/{proposal_id}/pricing", headers=admin,
                              json={"line_items": [{"item_name": "Synthetic work", "unit_price": "100"}]})
    assert pricing.status_code == 200, pricing.text
    pricing_request = demo_client.post(f"/proposals/{proposal_id}/pricing/submit-approval",
                                       headers=admin, json={})
    assert pricing_request.status_code == 200, pricing_request.text
    assert demo_client.post(f"/proposals/{proposal_id}/pricing/approve", headers=admin,
                            json={}).status_code == 403
    reviewer = _login(demo_client, "reviewer")
    pricing_approval = demo_client.post(f"/proposals/{proposal_id}/pricing/approve",
                                        headers=reviewer, json={})
    assert pricing_approval.status_code == 200, pricing_approval.text
    assert pricing_approval.json()["approver_id"] != pricing_approval.json()["requested_by"]

    assert demo_client.post(f"/proposals/{proposal_id}/submit-approval", headers=admin,
                            json={}).status_code == 200
    assert demo_client.post(f"/proposals/{proposal_id}/approve", headers=reviewer,
                            json={}).status_code == 200
    assert demo_client.post(f"/proposals/{proposal_id}/mark-ready", headers=admin,
                            json={}).status_code == 200
    assert demo_client.post(f"/proposals/{proposal_id}/record-sharing", headers=admin,
                            json={}).status_code == 200
    negotiation = demo_client.post(f"/proposals/{proposal_id}/negotiations", headers=admin,
                                   json={"feedback": "Synthetic client feedback"})
    assert negotiation.status_code == 200, negotiation.text
    counteroffer = demo_client.post(f"/negotiations/{negotiation.json()['id']}/counteroffers",
                                    headers=admin, json={"original_amount": "100", "counteroffer_amount": "95"})
    assert counteroffer.status_code == 200, counteroffer.text
    assert demo_client.post(f"/proposals/{proposal_id}/accept", headers=admin,
                            json={}).status_code == 200
    assert demo_client.get(f"/deals/{deal_id}", headers=admin).json()["status"] == "open"
    closed = demo_client.post(f"/deals/{deal_id}/close", headers=admin,
                              json={"stage": "WON", "reason": "Explicit synthetic closure"})
    assert closed.status_code == 200, closed.text
    assert demo_client.get(f"/deals/{deal_id}/history", headers=admin).status_code == 200
    assert demo_client.get(f"/proposals/{proposal_id}/audit", headers=admin).status_code == 200
    assert demo_client.get("/demo/notifications", headers=admin).status_code == 200
    stages = demo_client.get("/deals/pipeline/stages", headers=admin)
    assert stages.status_code == 200, stages.text
    assert stages.json()["open_stage_order"]


def test_demo_notification_broadcasts_are_synthetic_and_organization_scoped(demo_client):
    admin = _login(demo_client, "admin")
    viewer = _login(demo_client, "viewer")
    other_admin = _login(demo_client, "other-admin")

    recipients = demo_client.get("/demo/users", headers=admin)
    assert recipients.status_code == 200
    assert recipients.json()
    assert all(row["email"].endswith("@demo.invalid") for row in recipients.json())
    assert all(row["id"] != "a0000000-0000-0000-0000-00000000000a" for row in recipients.json())
    assert demo_client.get("/demo/users", headers=viewer).status_code == 403

    denied = demo_client.post("/demo/notifications", headers=viewer, json={
        "title": "Synthetic notice", "message": "Viewer must not broadcast.",
    })
    assert denied.status_code == 403

    broadcast = demo_client.post("/demo/notifications", headers=admin, json={
        "title": "Synthetic workspace notice", "message": "Local demo only.",
        "type": "info",
    })
    assert broadcast.status_code == 200
    assert broadcast.json()["recipient_count"] > 1
    admin_notifications = demo_client.get("/demo/notifications", headers=admin).json()["notifications"]
    assert any(item["title"] == "Synthetic workspace notice" for item in admin_notifications)
    other_notifications = demo_client.get("/demo/notifications", headers=other_admin).json()["notifications"]
    assert not any(item["title"] == "Synthetic workspace notice" for item in other_notifications)

    cross_org_target = demo_client.post("/demo/notifications", headers=admin, json={
        "title": "Invalid target", "message": "Must be rejected.",
        "user_id": "a0000000-0000-0000-0000-00000000000a",
    })
    assert cross_org_target.status_code == 404


def test_production_application_keeps_demo_unavailable_and_integrated_routes_authenticated():
    client = TestClient(production_app)
    assert client.get("/demo/roles").status_code == 404
    assert client.get("/platforms/capabilities").status_code == 401
    assert client.get("/knowledge/documents").status_code == 401
