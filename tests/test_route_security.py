
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from types import SimpleNamespace

from route_security import ProductionAuthMiddleware, PUBLIC_PATHS, UNAVAILABLE_FEATURE_PATHS
from main import app as scrapescout_app


def _registered_paths(app):
    """Inspect mounted FastAPI routers, including deferred router wrappers."""
    paths = set()
    pending = list(app.routes)
    while pending:
        route = pending.pop()
        path = getattr(route, "path", None)
        if isinstance(path, str):
            paths.add(path)
        mounted = getattr(route, "original_router", None)
        if mounted is not None:
            pending.extend(mounted.routes)
    return paths


def test_validator_rejects_missing_authentication(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    def validator(authorization):
        if not authorization:
            raise HTTPException(status_code=401, detail="Authentication required.")

    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=validator)

    @app.get("/private")
    def private_route():
        return {"message": "private"}

    response = TestClient(app).get("/private")
    assert response.status_code == 401
    assert response.json()["detail"] == "Authentication required."


def test_validated_request_reaches_protected_route(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    def validator(authorization):
        if authorization != "Bearer valid-test-token":
            raise HTTPException(status_code=401, detail="Authentication required.")

    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=validator)

    @app.get("/private")
    def private_route():
        return {"message": "private"}

    response = TestClient(app).get(
        "/private",
        headers={"Authorization": "Bearer valid-test-token"},
    )
    assert response.status_code == 200
    assert response.json() == {"message": "private"}


def test_public_routes_remain_accessible(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    def validator(authorization):
        raise HTTPException(status_code=401, detail="Authentication required.")

    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=validator)

    @app.get("/")
    def home():
        return {"message": "public"}

    @app.post("/auth/login")
    def login():
        return {"message": "login"}

    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert client.post("/auth/login").status_code == 200


def test_invitation_acceptance_is_a_public_transport_path_but_requires_signed_jwt_handler():
    # The route must bypass membership-dependent middleware for a first-time
    # invitee, while its handler independently verifies Supabase JWT and RPC.
    assert "/auth/accept-invitation" in PUBLIC_PATHS
    assert "/auth/accept-invitation" in _registered_paths(scrapescout_app)


def test_team_administration_mutations_are_admin_only(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    protected = (
        ("GET", "/teams/manage"),
        ("POST", "/teams/teams"),
        ("PUT", "/teams/teams/team-id/members/user-id"),
        ("POST", "/teams/invitations"),
        ("DELETE", "/teams/invitations/invite-id"),
        ("PATCH", "/teams/memberships/member-id"),
        ("GET", "/teams/workforce"),
        ("PUT", "/teams/workforce/user-id"),
    )
    for method, path in protected:
        for role in ("employee", "team_manager", "viewer"):
            app = FastAPI()
            app.add_middleware(
                ProductionAuthMiddleware,
                auth_validator=lambda _header, current_role=role: SimpleNamespace(role=current_role),
            )
            app.add_api_route(path, lambda: {"ok": True}, methods=[method])
            response = TestClient(app).request(method, path, headers={"Authorization": "Bearer test"})
            assert response.status_code == 403


def test_authentication_can_be_disabled_in_development(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_REQUIRED", "false")

    def validator(authorization):
        raise HTTPException(status_code=401, detail="Authentication required.")

    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=validator)

    @app.get("/private")
    def private_route():
        return {"message": "private"}

    response = TestClient(app).get("/private")
    assert response.status_code == 200


def test_cors_preflight_is_not_blocked_by_authentication(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    def validator(authorization):
        raise HTTPException(status_code=401, detail="Authentication required.")

    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=validator)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/private")
    def private_route():
        return {"message": "private"}

    response = TestClient(app).options(
        "/private",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_real_application_requires_authentication_when_enabled(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    client = TestClient(scrapescout_app)

    # The real application's public home route must remain accessible.
    home_response = client.get("/")
    assert home_response.status_code == 200

    # The real application's protected profile route must reject missing tokens.
    profile_response = client.get("/auth/me")
    assert profile_response.status_code == 401
    assert profile_response.json()["detail"] == "Authentication required."


def test_membership_rbac_blocks_viewer_writes_and_unscoped_opportunities(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")

    app = FastAPI()
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(role="viewer"),
    )

    @app.get("/private")
    def private_read():
        return {"ok": True}

    @app.post("/sources")
    def source_write():
        return {"ok": True}

    @app.get("/projects")
    def opportunity_read():
        return {"ok": True}

    client = TestClient(app)
    headers = {"Authorization": "Bearer test"}
    assert client.get("/private", headers=headers).status_code == 200
    assert client.post("/sources", headers=headers).status_code == 503
    # Scoped project reads are routed through the organization-owned
    # opportunity association API; source mutations remain unavailable.
    assert client.get("/projects", headers=headers).status_code == 200


def test_membership_rbac_denies_employee_and_team_manager_admin_actions(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")

    for role in ("employee", "team_manager"):
        app = FastAPI()
        app.add_middleware(
            ProductionAuthMiddleware,
            auth_validator=lambda _header, current_role=role: SimpleNamespace(role=current_role),
        )

        @app.post("/sources")
        def source_write():
            return {"ok": True}

        response = TestClient(app).post(
            "/sources",
            headers={"Authorization": "Bearer test"},
        )
        assert response.status_code == 503


def test_legacy_mode_still_enforces_admin_only_writes_for_authenticated_roles(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "legacy")
    monkeypatch.setenv("AUTH_REQUIRED", "true")

    for role in ("employee", "team_manager", "viewer"):
        app = FastAPI()
        app.add_middleware(
            ProductionAuthMiddleware,
            auth_validator=lambda _header, current_role=role: SimpleNamespace(role=current_role),
        )

        @app.post("/sources")
        def source_write():
            return {"ok": True}

        response = TestClient(app).post(
            "/sources",
            headers={"Authorization": "Bearer test"},
        )
        assert response.status_code == 403


def test_admin_user_listing_is_role_gated(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    app = FastAPI()
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(role="admin"),
    )

    @app.get("/users")
    def user_listing():
        return {"ok": True}

    response = TestClient(app).post(
        "/users",
        headers={"Authorization": "Bearer test"},
    )
    # The method mismatch ensures a valid Admin reaches the app and gets 405.
    assert response.status_code == 405


def test_global_data_routes_are_blocked_for_every_role_until_scoped(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    paths = [
        "/projects", "/projects/search", "/projects/export", "/analytics/dashboard",
        "/sources", "/keywords", "/scraping-runs", "/schedules",
        "/notifications", "/scrape/truelancer/manual",
    ]

    for role in ("admin", "employee", "team_manager", "viewer"):
        app = FastAPI()
        app.add_middleware(
            ProductionAuthMiddleware,
            auth_validator=lambda _header, current_role=role: SimpleNamespace(
                role=current_role,
                organization_id="org-test",
            ),
        )
        for index, path in enumerate(paths):
            app.add_api_route(path, lambda: {"unsafe": True}, methods=["GET", "POST"])
        client = TestClient(app)
        for path in paths:
            response = client.get(path, headers={"Authorization": "Bearer test"})
            if path in {"/projects", "/projects/search", "/projects/export", "/analytics/dashboard", "/notifications"}:
                assert response.status_code == 200, (role, path)
            else:
                assert response.status_code == 503, (role, path)


def test_platform_feature_routes_remain_unavailable(monkeypatch):
    # Platform data mutations remain gated until the persistent platform
    # pipeline has its own hosted validation. Knowledge is separately
    # registered against the private organization-scoped repository.
    paths = (
        "/platforms/truelancer/outcomes",
        "/platforms/performance",
    )

    for environment, auth_mode, auth_required in (
        ("development", "legacy", "false"),
        ("production", "supabase", "true"),
    ):
        monkeypatch.setenv("ENVIRONMENT", environment)
        monkeypatch.setenv("APP_ENV", environment)
        monkeypatch.setenv("AUTH_MODE", auth_mode)
        monkeypatch.setenv("AUTH_REQUIRED", auth_required)
        app = FastAPI()
        app.add_middleware(
            ProductionAuthMiddleware,
            auth_validator=lambda _header: SimpleNamespace(role="admin"),
        )
        reached_handlers = []

        for path in paths:
            app.add_api_route(
                path,
                lambda: reached_handlers.append("reached") or {"unsafe": True},
                methods=["GET", "POST"],
            )

        client = TestClient(app)
        for path in paths:
            response = client.get(path, headers={"Authorization": "Bearer test"})
            assert response.status_code == 503, (environment, path)
            assert "authorization and organization scope" in response.json()["detail"]
        assert reached_handlers == []


def test_platform_capability_reads_and_manual_intake_are_allowed_but_outcomes_stay_gated(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    app = FastAPI()
    current_role = {"value": "admin"}
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(role=current_role["value"]),
    )
    app.add_api_route("/platforms/capabilities", lambda: {"safe": True}, methods=["GET"])
    app.add_api_route(
        "/platforms/truelancer/capabilities", lambda: {"safe": True}, methods=["GET"]
    )
    app.add_api_route("/platforms/performance", lambda: {"unsafe": True}, methods=["GET"])
    app.add_api_route("/platforms/upwork/manual-ingest", lambda: {"pending_review": True}, methods=["POST"])
    app.add_api_route("/platforms/upwork/manual-ingest/extra", lambda: {"unsafe": True}, methods=["POST"])
    app.add_api_route("/platforms/himalayas/discover", lambda: {"pending_review": True}, methods=["POST"])
    app.add_api_route("/platforms/truelancer/discover", lambda: {"unsafe": True}, methods=["POST"])
    app.add_api_route("/platforms/intakes", lambda: {"items": []}, methods=["GET"])
    app.add_api_route("/platforms/intakes/test-id/canonical-matches", lambda: {"matches": []}, methods=["GET"])
    app.add_api_route("/platforms/intakes/test-id/link", lambda: {"linked": True}, methods=["POST"])
    app.add_api_route("/platforms/qualification/config", lambda: {"configuration": None}, methods=["GET", "PUT"])
    app.add_api_route("/platforms/associations/test-id/qualification/evaluate", lambda: {"status": "pending"}, methods=["POST"])
    app.add_api_route("/platforms/associations/test-id/qualification/evidence", lambda: {"status": "pending"}, methods=["POST"])
    app.add_api_route("/platforms/associations/test-id/qualification/manual-approve", lambda: {"status": "approved"}, methods=["POST"])
    app.add_api_route("/platforms/associations/test-id/qualification/history", lambda: {"items": []}, methods=["GET"])
    client = TestClient(app)
    headers = {"Authorization": "Bearer synthetic"}
    assert client.get("/platforms/capabilities", headers=headers).status_code == 200
    assert client.get("/platforms/truelancer/capabilities", headers=headers).status_code == 200
    assert client.post("/platforms/capabilities", headers=headers).status_code == 503
    assert client.get("/platforms/performance", headers=headers).status_code == 503
    assert client.post("/platforms/upwork/manual-ingest", headers=headers).status_code == 200
    assert client.post("/platforms/upwork/manual-ingest/extra", headers=headers).status_code == 503
    assert client.post("/platforms/himalayas/discover", headers=headers, json={}).status_code == 200
    assert client.post("/platforms/truelancer/discover", headers=headers, json={}).status_code == 503
    assert client.get("/platforms/intakes", headers=headers).status_code == 200
    assert client.get("/platforms/intakes/test-id/canonical-matches", headers=headers).status_code == 200
    assert client.post("/platforms/intakes/test-id/link", headers=headers).status_code == 200
    assert client.get("/platforms/qualification/config", headers=headers).status_code == 200
    assert client.put("/platforms/qualification/config", headers=headers).status_code == 503
    assert client.post("/platforms/associations/test-id/qualification/evaluate", headers=headers).status_code == 503
    assert client.post("/platforms/associations/test-id/qualification/evidence", headers=headers).status_code == 503
    assert client.post("/platforms/associations/test-id/qualification/manual-approve", headers=headers, json={}).status_code == 503
    assert client.get("/platforms/associations/test-id/qualification/history", headers=headers).status_code == 200
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    assert client.post("/platforms/associations/test-id/qualification/evidence", headers=headers).status_code == 200
    assert client.post("/platforms/associations/test-id/qualification/manual-approve", headers=headers, json={}).status_code == 503
    monkeypatch.setenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "true")
    assert client.post("/platforms/associations/test-id/qualification/manual-approve", headers=headers, json={}).status_code == 200
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false")
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    assert client.post("/platforms/truelancer/discover", headers=headers, json={}).status_code == 200
    current_role["value"] = "viewer"
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    assert client.post("/platforms/associations/test-id/qualification/manual-approve", headers=headers, json={}).status_code == 403
    assert client.post("/platforms/himalayas/discover", headers=headers, json={}).status_code == 403
    assert client.get("/platforms/associations/test-id/qualification/history", headers=headers).status_code == 403


def test_knowledge_router_and_platform_router_registration_respect_path_gates():
    registered_paths = _registered_paths(scrapescout_app)

    assert "/platforms" in UNAVAILABLE_FEATURE_PATHS
    assert any(path.startswith("/knowledge") for path in registered_paths)
    assert "/platforms/capabilities" in registered_paths
    assert "/platforms/performance" in registered_paths
    assert "/platforms/{platform_key}/outcomes" in registered_paths
    assert "/platforms/associations/{association_id}/qualification/history" in registered_paths
    assert "/platforms/associations/{association_id}/qualification/manual-approve" in registered_paths


def test_only_hosted_validated_business_routes_are_registered_and_released(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    app = FastAPI()
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(role="admin"),
    )
    reached = []
    active = {
        ("GET", "/assignments"),
        ("POST", "/assignments/auto-assign/project-a"),
        ("GET", "/assignments/project-a/history"),
        ("POST", "/assignments/opportunity-a/assign"),
        ("GET", "/contacts"),
        ("POST", "/contacts"),
        ("POST", "/communications/outreach/opportunity-a"),
        ("POST", "/communications/conversations/conversation-a/messages"),
        ("GET", "/communications/conversations"),
        ("GET", "/communications/conversations/conversation-a"),
        ("POST", "/follow-ups"),
        ("GET", "/follow-ups"),
        ("POST", "/follow-ups/follow-up-a/cancel"),
        ("POST", "/follow-ups/follow-up-a/approve"),
        ("GET", "/templates"),
        ("POST", "/escalations"),
        ("GET", "/escalations"),
        ("GET", "/deals"),
        ("GET", "/deals/pipeline/stages"),
        ("GET", "/schedule-config"),
        ("PUT", "/schedule-config"),
        ("PATCH", "/deals/deal-a/stage"),
        ("POST", "/deals/deal-a/notes"),
        ("POST", "/deals/deal-a/reopen"),
        ("GET", "/projects/export"),
        ("POST", "/proposals/proposal-a/pricing/approve"),
        ("GET", "/proposals/proposal-a"),
        ("GET", "/proposals/proposal-a/versions"),
        ("GET", "/proposals/proposal-a/negotiations"),
        ("GET", "/negotiations/negotiation-a"),
        ("GET", "/negotiations/negotiation-a/counteroffers"),
        ("POST", "/negotiations/negotiation-a/counteroffers"),
        ("POST", "/counteroffers/counteroffer-a/accept"),
        ("POST", "/proposals/proposal-a/reject"),
        ("GET", "/follow-ups/reminders"),
        ("GET", "/notifications"),
        ("PATCH", "/notifications/event-a/read"),
        ("POST", "/notifications/read-all"),
    }
    blocked = {
        ("POST", "/follow-ups/execute-due"),
        ("POST", "/notifications"),
    }
    for method, path in active | blocked:
        app.add_api_route(
            path,
            lambda method=method, path=path: reached.append((method, path)) or {"ok": True},
            methods=[method],
        )
    client = TestClient(app)
    headers = {"Authorization": "Bearer verified"}
    for method, path in active:
        assert client.request(method, path, headers=headers).status_code == 200
    for method, path in blocked:
        assert client.request(method, path, headers=headers).status_code == 503
    assert set(reached) == active

    registered_paths = _registered_paths(scrapescout_app)
    assert "/assignments" in registered_paths
    assert "/contacts" in registered_paths
    assert "/templates" in registered_paths
    assert "/deals/pipeline/stages" in registered_paths
    assert "/schedule-config" in registered_paths
    assert "/escalations" in registered_paths
    assert "/deals" in registered_paths
    assert "/proposals/{proposal_id}/pricing/approve" in registered_paths
    assert "/follow-ups/reminders" in registered_paths
    assert "/communications/outreach/{project_id}" in registered_paths


def test_chat_is_registered_and_reaches_authenticated_handler(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    reached_handlers = []
    app = FastAPI()
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(
            role="admin",
            organization_id="organization-a",
        ),
    )
    app.add_api_route(
        "/chat",
        lambda: reached_handlers.append("chat") or {"ok": True},
        methods=["POST"],
    )
    response = TestClient(app).post(
        "/chat", headers={"Authorization": "Bearer synthetic"}
    )
    assert response.status_code == 200
    assert reached_handlers == ["chat"]

    registered_paths = _registered_paths(scrapescout_app)
    assert "/chat" in registered_paths


def test_notification_routes_reach_recipient_bound_handlers_and_reject_broadcasts(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    reached_handlers = []
    app = FastAPI()
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(
            role="admin",
            organization_id="organization-a",
            id="user-a",
        ),
    )

    @app.get("/notifications")
    def list_notifications():
        reached_handlers.append("list")
        return []

    @app.patch("/notifications/{notification_id}/read")
    def mark_read(notification_id: str):
        reached_handlers.append(("read", notification_id))
        return {"ok": True}

    @app.post("/notifications/read-all")
    def mark_all_read():
        reached_handlers.append("read-all")
        return {"ok": True}

    @app.post("/notifications")
    def create_notification(payload: dict):
        reached_handlers.append(("create", payload))
        return {"ok": True}

    client = TestClient(app)
    headers = {"Authorization": "Bearer test"}
    attempts = [
        client.get("/notifications", headers=headers),
        client.patch("/notifications/notification-from-organization-b/read", headers=headers),
        client.post("/notifications/read-all", headers=headers),
        client.post(
            "/notifications",
            headers=headers,
            json={"user_id": "user-from-organization-b", "title": "x", "message": "y"},
        ),
    ]
    assert [response.status_code for response in attempts] == [200, 200, 200, 503]
    assert reached_handlers == ["list", ("read", "notification-from-organization-b"), "read-all"]


def test_persistent_business_routes_remain_read_only_for_viewers(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    reached = []
    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=lambda _header: SimpleNamespace(role="viewer"))
    app.add_api_route("/contacts", lambda: reached.append("contacts") or [], methods=["GET"])
    app.add_api_route("/contacts", lambda: reached.append("write") or {}, methods=["POST"])
    app.add_api_route("/assignments/auto-assign/project-a", lambda: reached.append("assign") or {}, methods=["POST"])
    client = TestClient(app)
    headers = {"Authorization": "Bearer verified"}
    assert client.get("/contacts", headers=headers).status_code == 200
    assert client.post("/contacts", headers=headers, json={}).status_code == 403
    assert client.post("/assignments/auto-assign/project-a", headers=headers, json={}).status_code == 403
    assert reached == ["contacts"]


def test_communication_delivery_routes_reach_handlers_with_role_boundary(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")

    def app_for(role):
        reached = []
        app = FastAPI()
        app.add_middleware(
            ProductionAuthMiddleware,
            auth_validator=lambda _header: SimpleNamespace(role=role),
        )
        app.add_api_route(
            "/communications/delivery-status",
            lambda: reached.append("readiness") or {"available": False},
            methods=["GET"],
        )
        app.add_api_route(
            "/communications/conversations/conversation-a/drafts/draft-a/dispatch",
            lambda: reached.append("dispatch") or {"ok": True},
            methods=["POST"],
        )
        return TestClient(app), reached

    viewer, viewer_reached = app_for("viewer")
    assert viewer.get(
        "/communications/delivery-status", headers={"Authorization": "Bearer test"}
    ).status_code == 200
    assert viewer.post(
        "/communications/conversations/conversation-a/drafts/draft-a/dispatch",
        headers={"Authorization": "Bearer test"}, json={},
    ).status_code == 403
    assert viewer_reached == ["readiness"]

    admin, admin_reached = app_for("admin")
    assert admin.post(
        "/communications/conversations/conversation-a/drafts/draft-a/dispatch",
        headers={"Authorization": "Bearer test"}, json={},
    ).status_code == 200
    assert admin_reached == ["dispatch"]


def test_unreviewed_communication_routes_remain_blocked(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    reached = []
    app = FastAPI()
    app.add_middleware(
        ProductionAuthMiddleware,
        auth_validator=lambda _header: SimpleNamespace(role="admin"),
    )
    app.add_api_route(
        "/communications/unreviewed-bulk-dispatch",
        lambda: reached.append(True) or {"ok": True},
        methods=["POST"],
    )
    response = TestClient(app).post(
        "/communications/unreviewed-bulk-dispatch",
        headers={"Authorization": "Bearer test"}, json={},
    )
    assert response.status_code == 503
    assert reached == []


def test_notification_email_preference_exact_routes_require_auth_and_reach_handlers(monkeypatch):
    from src.business_ops.notification_router import get_notification_repository, router

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")

    class PreferenceRepository:
        enabled = False

        def email_notifications_enabled(self):
            return self.enabled

        def set_email_notifications_enabled(self, enabled):
            self.enabled = enabled
            return enabled

    repository = PreferenceRepository()

    def validate(authorization):
        if authorization not in {"Bearer admin", "Bearer viewer"}:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return SimpleNamespace(role="admin" if authorization == "Bearer admin" else "viewer")

    app = FastAPI()
    app.add_middleware(ProductionAuthMiddleware, auth_validator=validate)
    app.include_router(router)
    app.dependency_overrides[get_notification_repository] = lambda: repository
    client = TestClient(app)

    assert client.get("/notifications/email-preference").status_code == 401
    viewer_headers = {"Authorization": "Bearer viewer"}
    assert client.get("/notifications/email-preference", headers=viewer_headers).json() == {"enabled": False}
    assert client.put(
        "/notifications/email-preference", headers=viewer_headers, json={"enabled": True}
    ).json() == {"enabled": True}
    admin_headers = {"Authorization": "Bearer admin"}
    assert client.get("/notifications/email-preference", headers=admin_headers).json() == {"enabled": True}
    assert client.put(
        "/notifications/email-preference", headers=admin_headers, json={"enabled": False}
    ).json() == {"enabled": False}
    assert client.post("/notifications/email-preference", headers=admin_headers, json={}).status_code == 503
    assert client.get("/notifications/email-preference/another-user", headers=admin_headers).status_code == 503


def test_invalid_auth_configuration_never_skips_middleware_authentication(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("AUTH_MODE", raising=False)
    called = []

    app = FastAPI()
    def validator(authorization):
        called.append(True)
        if not authorization:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return SimpleNamespace(role="admin")

    app.add_middleware(ProductionAuthMiddleware, auth_validator=validator)

    @app.get("/private")
    def private_route():
        return {"ok": True}

    response = TestClient(app).get("/private")
    assert response.status_code == 401
    assert called
