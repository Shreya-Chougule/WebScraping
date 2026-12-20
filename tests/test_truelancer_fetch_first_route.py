"""Complete local Truelancer fixture route: parse, persist, then filter."""

from pathlib import Path
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import require_authenticated
from src.business_ops.context import TrustedBusinessContext
from src.platforms.opportunity_repository import TrustedSupabaseOpportunityRepository
from src.platforms.registry import PlatformRegistry
from src.platforms.router import (
    _record_agent_discovery_event,
    get_platform_opportunity_repository,
    get_platform_registry,
    router,
)
from src.platforms.truelancer_adapter import TruelancerAdapter, build_truelancer_profile


ORG_ID = str(uuid.uuid4())
ADMIN_ID = str(uuid.uuid4())
MEMBERSHIP_ID = str(uuid.uuid4())
FIXTURE = Path(__file__).resolve().parents[1] / "test_data" / "truelancer_listings.html"


class _Query:
    def __init__(self, client):
        self.client = client
        self.filters = []

    def select(self, _columns):
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def limit(self, _count):
        return self

    def execute(self):
        rows = list(self.client.intakes.values())
        for key, value in self.filters:
            rows = [row for row in rows if row.get(key) == value]
        return SimpleNamespace(data=rows, error=None)


class _RPC:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        assert self.name == "submit_manual_opportunity_intake"
        key = self.params["p_idempotency_key"]
        row = self.client.intakes.setdefault(key, {
            "id": str(uuid.uuid4()),
            "organization_id": self.params["p_organization_id"],
            "submitted_by": self.params["p_actor_id"],
            "idempotency_key": key,
            "canonical_url_hash": self.params["p_canonical_url_hash"],
            "status": "pending_review",
            "payload": self.params["p_payload"],
        })
        return SimpleNamespace(data=row, error=None)


class _Client:
    def __init__(self):
        self.intakes = {}

    def table(self, _table):
        return _Query(self)

    def rpc(self, name, params):
        return _RPC(self, name, params)


class _FixtureAdapter(TruelancerAdapter):
    def __init__(self):
        super().__init__(profile=build_truelancer_profile())
        self.received_provider = None
        self.fetch_calls = 0

    def discover(self, *, query, max_pages, provider):
        self.received_provider = provider
        def fetcher(_url):
            self.fetch_calls += 1
            return FIXTURE.read_text(encoding="utf-8")
        return super().discover(
            max_pages=max_pages,
            fetcher=fetcher,
            sleep_fn=lambda _seconds: None,
        )


def test_fixture_route_persists_all_listings_before_relevance_and_needs_no_rubric_or_gemini(monkeypatch):
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-only-test-key")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("PERSISTENCE_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://synthetic-project.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "synthetic-role-key")
    monkeypatch.setenv("TRUELANCER_DISCOVERY_MAX_PAGES", "3")
    monkeypatch.delenv("PLATFORM_OUTCOME_LEDGER_ENABLED", raising=False)
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false")
    monkeypatch.delenv("QUALIFICATION_GEMINI_SEMANTICS_ENABLED", raising=False)

    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(
        id=ADMIN_ID,
        email="synthetic-admin@example.invalid",
        role="admin",
        organization_id=ORG_ID,
        membership_id=MEMBERSHIP_ID,
        team_ids=(),
    )
    adapter = _FixtureAdapter()
    registry = PlatformRegistry()
    registry.register(adapter)
    client = _Client()
    context = TrustedBusinessContext(
        user_id=ADMIN_ID,
        organization_id=ORG_ID,
        membership_id=MEMBERSHIP_ID,
        role="admin",
        team_ids=frozenset(),
    )
    repository = TrustedSupabaseOpportunityRepository(client, context)
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository

    with TestClient(app) as http:
        capabilities = http.get("/platforms/truelancer/capabilities")
        first = http.post("/platforms/truelancer/discover", json={"max_pages": 1})
        second = http.post("/platforms/truelancer/discover", json={"max_pages": 1})
        filtered = http.post("/platforms/truelancer/discover", json={
            "max_pages": 1, "technology": "NoSuchSyntheticTechnology",
            "minimum_budget": 50000, "budget_currency": "INR",
        })
        intake = http.get("/platforms/intakes")

    assert capabilities.status_code == 200
    assert capabilities.json()["automated_discovery_available"] is True
    assert capabilities.json()["automated_discovery_max_pages"] == 3
    assert capabilities.json()["automated_discovery_requires_admin"] is True
    assert capabilities.json()["automated_discovery_persistence_configured"] is True
    assert "synthetic-only-test-key" not in capabilities.text
    assert first.status_code == second.status_code == filtered.status_code == intake.status_code == 200
    assert adapter.received_provider == "scraperapi"
    assert adapter.fetch_calls == 3  # one fixture fetch for each explicitly requested run
    first_body, second_body = first.json(), second.json()
    assert first_body["records_examined"] == 15
    assert first_body["records_extracted"] == 15
    assert first_body["records_persistence_succeeded"] == 15
    assert first_body["records_classifier_relevant"] == 10
    assert first_body["records_classifier_irrelevant"] == 5
    assert (first_body["records_relevant"], first_body["records_irrelevant"],
            first_body["records_relevance_pending"]) == (2, 7, 6)
    assert first_body["records_newly_persisted"] is None
    assert second_body["records_existing_before_run"] == 15
    assert second_body["records_persistence_succeeded"] == 15
    assert second_body["records_skipped_duplicate_existing"] == 15
    filtered_body = filtered.json()
    assert filtered_body["records_persistence_succeeded"] == 15
    assert filtered_body["records_matching_filters"] == 0
    assert filtered_body["filters_applied_after_persistence"] is True
    assert len(client.intakes) == 15
    assert len(client.intakes) == 15

    rows = intake.json()["items"]
    assert len(rows) == 15
    assert {row["company_relevance"]["status"] for row in rows} == {
        "relevant", "irrelevant", "pending",
    }
    assert all(row["eligibility_status"] == "pending" for row in rows)
    assert all(row["qualification_status"] == "pending" for row in rows)
    assert all(row["is_private_intake"] is True and row["is_assignable"] is False for row in rows)
    assert all(row["payload"].get("is_assignable") is False for row in rows)


def test_discovery_route_enforces_configured_page_cap_without_provider_call(monkeypatch):
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-only-test-key")
    monkeypatch.setenv("TRUELANCER_DISCOVERY_MAX_PAGES", "1")
    monkeypatch.delenv("PLATFORM_OUTCOME_LEDGER_ENABLED", raising=False)
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=ADMIN_ID, email="synthetic-admin@example.invalid", role="admin",
                           organization_id=ORG_ID, membership_id=MEMBERSHIP_ID, team_ids=())
    adapter = _FixtureAdapter()
    registry = PlatformRegistry()
    registry.register(adapter)
    client = _Client()
    context = TrustedBusinessContext(user_id=ADMIN_ID, organization_id=ORG_ID,
        membership_id=MEMBERSHIP_ID, role="admin", team_ids=frozenset())
    repository = TrustedSupabaseOpportunityRepository(client, context)
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository

    with TestClient(app) as http:
        response = http.post("/platforms/truelancer/discover", json={"max_pages": 2})
    assert response.status_code == 422
    assert "at most 1" in response.json()["detail"]
    assert adapter.fetch_calls == 0


def test_discovery_automation_event_is_disabled_by_default_and_sends_only_run_reference(monkeypatch):
    class EventRepository:
        def __init__(self):
            self.calls = []

        def record_automation_discovery_outcome(self, *, run_id, succeeded):
            self.calls.append((run_id, succeeded))

    repository = EventRepository()
    user = SimpleNamespace(role="admin")
    monkeypatch.delenv("AGENT_AUTOMATION_EVENT_LEDGER_ENABLED", raising=False)
    assert _record_agent_discovery_event(
        repository, current_user=user, run_id="synthetic-run-42", succeeded=True,
    ) == "disabled"
    assert repository.calls == []

    monkeypatch.setenv("AGENT_AUTOMATION_EVENT_LEDGER_ENABLED", "true")
    assert _record_agent_discovery_event(
        repository, current_user=user, run_id="synthetic-run-42", succeeded=True,
    ) == "recorded"
    assert repository.calls == [("synthetic-run-42", True)]


def test_discovery_automation_event_failure_is_sanitized(monkeypatch):
    class BrokenRepository:
        def record_automation_discovery_outcome(self, **_kwargs):
            raise RuntimeError("contains a private database detail")

    monkeypatch.setenv("AGENT_AUTOMATION_EVENT_LEDGER_ENABLED", "true")
    assert _record_agent_discovery_event(
        BrokenRepository(), current_user=SimpleNamespace(role="admin"),
        run_id="synthetic-run-43", succeeded=False,
    ) == "unavailable"


def test_discovery_event_repository_uses_bound_admin_identity_and_rejects_other_roles():
    class RpcQuery:
        def __init__(self, client, name, params):
            self.client, self.name, self.params = client, name, params

        def execute(self):
            self.client.calls.append((self.name, self.params))
            return SimpleNamespace(data={"organization_id": ORG_ID, "event_type": "discovery.failed"}, error=None)

    class RpcClient:
        def __init__(self):
            self.calls = []

        def rpc(self, name, params):
            return RpcQuery(self, name, params)

        def table(self, _name):
            raise AssertionError("discovery event RPC test must not read tables")

    client = RpcClient()
    context = TrustedBusinessContext(
        user_id=ADMIN_ID, organization_id=ORG_ID, membership_id=MEMBERSHIP_ID,
        role="admin", team_ids=frozenset(),
    )
    repository = TrustedSupabaseOpportunityRepository(client, context)
    result = repository.record_automation_discovery_outcome(run_id="run-safe-001", succeeded=False)
    assert result["event_type"] == "discovery.failed"
    assert client.calls == [("emit_agent_automation_event", {
        "p_organization_id": ORG_ID,
        "p_actor_id": ADMIN_ID,
        "p_event_type": "discovery.failed",
        "p_record_reference": "run-safe-001",
        "p_idempotency_key": "discovery-run:run-safe-001:failed",
    })]

    employee_context = TrustedBusinessContext(
        user_id=ADMIN_ID, organization_id=ORG_ID, membership_id=MEMBERSHIP_ID,
        role="employee", team_ids=frozenset(),
    )
    employee_repository = TrustedSupabaseOpportunityRepository(client, employee_context)
    try:
        employee_repository.record_automation_discovery_outcome(run_id="run-safe-002", succeeded=True)
    except PermissionError:
        pass
    else:
        raise AssertionError("non-admin discovery event write was accepted")
    assert len(client.calls) == 1
