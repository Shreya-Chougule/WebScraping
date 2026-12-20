"""
Unit and API tests for ScrapeScout's Multi-Platform Discovery Architecture,
6-Capability Matrix, Compliant Manual Fallbacks, and Dynamic Business-Outcome Ranking.
"""

from pathlib import Path
import hashlib
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.auth import CurrentUser, require_authenticated
from src.platforms import (
    CAPABILITY_NAMES,
    CapabilitySupport,
    IntegrationStatus,
    ManualOpportunityInput,
    PlatformAccessNotPermittedError,
    PlatformPerformanceMetrics,
    TruelancerAdapter,
    build_default_platform_registry,
)
from src.normalization import canonicalize_generic_url
from src.platforms.router import (
    get_platform_opportunity_repository,
    get_platform_registry,
    router as platforms_router,
)


FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "test_data"
    / "truelancer_listings.html"
)


class InMemoryPlatformRepository:
    """Persistent-shaped fake keyed by organization for router isolation tests."""

    EVENT_FIELDS = {
        "opportunity_discovered": "opportunities_discovered",
        "manual_opportunity_ingested": "opportunities_discovered",
        "qualified_opportunity": "qualified_opportunities",
        "client_reply": "client_replies",
        "proposal_submitted": "proposals_submitted",
        "successful_negotiation": "successful_negotiations",
        "won_deal": "won_deals",
        "run_succeeded": "successful_runs",
        "run_failed": "failed_runs",
    }

    def __init__(self):
        self.events: list[dict] = []
        self.failure = False

    def record_outcome(
        self, *, organization_id, actor_id, platform_key, event_type, count,
        idempotency_key=None,
    ):
        self._raise_if_unavailable()
        if idempotency_key and any(
            event["organization_id"] == organization_id
            and event["platform_key"] == platform_key
            and event["event_type"] == event_type
            and event["idempotency_key"] == idempotency_key
            for event in self.events
        ):
            return
        self.events.append(
            {
                "organization_id": organization_id,
                "actor_id": actor_id,
                "platform_key": platform_key,
                "event_type": event_type,
                "event_count": count,
                "idempotency_key": idempotency_key,
            }
        )

    def record_manual_intake(
        self, *, organization_id, actor_id, platform_key, intake_id
    ):
        key = f"private-intake:{intake_id}"
        existed = any(
            event["organization_id"] == organization_id
            and event["platform_key"] == platform_key
            and event["event_type"] == "manual_opportunity_ingested"
            and event["idempotency_key"] == key
            for event in self.events
        )
        self.record_outcome(
            organization_id=organization_id,
            actor_id=actor_id,
            platform_key=platform_key,
            event_type="manual_opportunity_ingested",
            count=1,
            idempotency_key=key,
        )
        return not existed

    def persist_manual_ingestions(
        self, *, organization_id, actor_id, platform_key, projects
    ):
        self._raise_if_unavailable()
        persisted = []
        duplicates = 0
        for project in projects:
            canonical_url = canonicalize_generic_url(project.original_url)
            idempotency_key = hashlib.sha256(
                canonical_url.encode("utf-8")
            ).hexdigest()
            exists = any(
                event["organization_id"] == organization_id
                and event["platform_key"] == platform_key
                and event["event_type"] == "manual_opportunity_ingested"
                and event["idempotency_key"] == idempotency_key
                for event in self.events
            )
            if exists:
                duplicates += 1
                continue
            self.events.append(
                {
                    "organization_id": organization_id,
                    "actor_id": actor_id,
                    "platform_key": platform_key,
                    "event_type": "manual_opportunity_ingested",
                    "event_count": 1,
                    "idempotency_key": idempotency_key,
                }
            )
            persisted.append(project)
        return persisted, duplicates

    def get_metrics(self, organization_id):
        self._raise_if_unavailable()
        metrics_by_platform = {}
        for event in self.events:
            if event["organization_id"] != organization_id:
                continue
            metrics = metrics_by_platform.setdefault(
                event["platform_key"],
                PlatformPerformanceMetrics(platform_key=event["platform_key"]),
            )
            field = self.EVENT_FIELDS[event["event_type"]]
            setattr(metrics, field, getattr(metrics, field) + event["event_count"])
        return list(metrics_by_platform.values())

    def _raise_if_unavailable(self):
        if self.failure:
            from src.platforms.repository import PlatformRepositoryError
            raise PlatformRepositoryError("Platform persistence is unavailable.")


ORG_A = "10000000-0000-0000-0000-000000000001"
ORG_B = "20000000-0000-0000-0000-000000000002"


def set_current_user(app, role="viewer", organization_id=ORG_A):
    user_id = (
        "50000000-0000-0000-0000-000000000005"
        if organization_id == ORG_B
        else "30000000-0000-0000-0000-000000000003"
    )
    membership_id = (
        "60000000-0000-0000-0000-000000000006"
        if organization_id == ORG_B
        else "40000000-0000-0000-0000-000000000004"
    )
    user = CurrentUser(
        id=user_id,
        email=f"{role}@scrapescout.com",
        role=role,
        organization_id=organization_id,
        membership_id=membership_id,
    )
    app.dependency_overrides[require_authenticated] = lambda: user
    return user


class InMemoryManualIntakeRepository:
    """Synthetic stand-in for the canonical tenant-scoped intake RPC."""

    def __init__(self, organization_id: str, actor_id: str):
        self.organization_id = organization_id
        self.actor_id = actor_id
        self.rows: dict[str, dict] = {}

    def submit_manual_intake(self, project, *, idempotency_key):
        assert idempotency_key.startswith("platform-manual:")
        return self.rows.setdefault(
            idempotency_key,
            {
                "id": str(uuid4()),
                "organization_id": self.organization_id,
                "submitted_by": self.actor_id,
                "status": "pending_review",
            },
        )


@pytest.fixture
def isolated_platform_app():
    """Mount the self-contained platforms router on a standalone FastAPI test app."""
    registry = build_default_platform_registry()
    repository = InMemoryPlatformRepository()
    intakes = {}

    def get_intakes(current_user: CurrentUser = Depends(require_authenticated)):
        key = (current_user.organization_id, current_user.id)
        return intakes.setdefault(
            key,
            InMemoryManualIntakeRepository(
                current_user.organization_id, current_user.id
            ),
        )

    app = FastAPI()
    app.dependency_overrides[get_platform_registry] = lambda: registry
    from src.platforms.router import get_platform_repository
    app.dependency_overrides[get_platform_repository] = lambda: repository
    app.dependency_overrides[get_platform_opportunity_repository] = get_intakes
    app.include_router(platforms_router)
    return registry, TestClient(app), app, repository, intakes


# ============================================================
# REGISTRY & CAPABILITY MATRIX TESTS
# ============================================================


def test_default_registry_contains_evaluated_platforms_and_himalayas_api():
    registry = build_default_platform_registry()
    keys = {profile.platform_key for profile in registry.list_profiles()}

    assert keys == {
        "truelancer",
        "upwork",
        "freelancer_com",
        "peopleperhour",
        "guru",
        "malt",
        "himalayas",
    }

    # Case-insensitive and display-name lookups
    assert registry.get("Freelancer.com") is not None
    assert registry.get("TRUELANCER") is not None
    assert registry.get("PeoplePerHour") is not None
    assert registry.get("Himalayas") is not None


def test_truelancer_and_manual_platforms_evaluate_all_six_capabilities_separately():
    registry = build_default_platform_registry()

    truelancer = registry.get("truelancer")
    assert truelancer is not None
    # The owner has approved bounded public discovery through ScraperAPI.
    # Runtime provider and server gates remain independent.
    assert truelancer.supports_automated_discovery() is True
    assert truelancer.profile.capabilities.is_automated("discover_opportunities") is True
    assert truelancer.profile.compliance.allows_automated_discovery is True
    assert truelancer.profile.integration_status == IntegrationStatus.CONNECTED
    assert (
        truelancer.profile.capabilities.discover_opportunities
        == CapabilitySupport.AUTHORIZED_PROVIDER
    )
    # Outreach / proposals remain manual-only until permitted official integration exists
    for manual_cap in (
        "retrieve_client_info",
        "send_messages",
        "read_replies",
        "submit_proposals",
        "send_follow_ups",
    ):
        assert truelancer.profile.capabilities.requires_manual_fallback(manual_cap) is True
        assert truelancer.supports_capability(manual_cap, automated_only=True) is False

    # All 5 other platforms strictly enforce compliance & manual fallback
    for key in ("upwork", "freelancer_com", "peopleperhour", "guru", "malt"):
        adapter = registry.get(key)
        assert adapter is not None
        assert adapter.supports_automated_discovery() is False
        assert adapter.profile.compliance.prohibits_auth_bypass is True
        assert adapter.profile.compliance.prohibits_captcha_bypass is True
        for cap_name in CAPABILITY_NAMES:
            assert adapter.profile.capabilities.requires_manual_fallback(cap_name) is True


# ============================================================
# TRUELANCER ADAPTER & MANUAL FALLBACK BEHAVIOR
# ============================================================


def test_truelancer_adapter_wraps_existing_scraper_with_local_fixture():
    html_fixture = FIXTURE_PATH.read_text(encoding="utf-8")
    adapter = TruelancerAdapter()

    result = adapter.discover(
        start_url="https://www.truelancer.com/freelance-jobs",
        max_pages=1,
        min_request_interval=0,
        fetcher=lambda _url: html_fixture,
        sleep_fn=lambda _: None,
    )

    assert result.platform_key == "truelancer"
    assert result.mode == "automated"
    assert result.used_manual_fallback is False
    assert len(result.projects) == 15


def test_truelancer_production_adapter_requires_scraperapi_configuration(monkeypatch):
    from src.scraperapi_provider import ScraperAPIConfigError
    adapter = TruelancerAdapter()
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.delenv("SCRAPING_PROVIDER", raising=False)
    monkeypatch.delenv("SCRAPER_API_KEY", raising=False)
    with pytest.raises(ScraperAPIConfigError, match="requires SCRAPING_PROVIDER=scraperapi"):
        adapter.discover(max_pages=1)
    monkeypatch.setenv("SCRAPING_PROVIDER", "direct")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-not-used")
    with pytest.raises(ScraperAPIConfigError):
        adapter.discover(max_pages=1)


def test_truelancer_adapter_obeys_server_activation_gate(monkeypatch):
    from src.scraperapi_provider import ScraperAPIConfigError
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "false")
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-not-used")
    with pytest.raises(ScraperAPIConfigError, match="disabled by server configuration"):
        TruelancerAdapter().discover(max_pages=1)


def test_truelancer_adapter_stays_blocked_without_scraperapi_provider_configuration(monkeypatch):
    from src.scraperapi_provider import ScraperAPIConfigError
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.delenv("SCRAPER_API_KEY", raising=False)
    with pytest.raises(ScraperAPIConfigError, match="provider is unavailable"):
        TruelancerAdapter().discover(max_pages=1)


def test_manual_fallback_adapter_never_attempts_unauthorized_scraping():
    registry = build_default_platform_registry()
    upwork = registry.get("upwork")

    # Non-strict mode returns an empty fallback result with compliance warning
    result = upwork.discover()
    assert result.mode == "manual_fallback"
    assert result.used_manual_fallback is True
    assert result.projects == []
    assert len(result.warnings) == 1
    assert "manual fallback" in result.warnings[0].lower()

    # Strict mode raises PlatformAccessNotPermittedError
    with pytest.raises(PlatformAccessNotPermittedError):
        upwork.discover(strict=True)


def test_manual_fallback_ingestion_cleans_normalizes_classifies_and_deduplicates():
    registry = build_default_platform_registry()
    upwork = registry.get("upwork")

    records = [
        ManualOpportunityInput(
            title="  <b>Build Multi-Tenant SaaS Platform</b> ",
            description="<p>Need a React.js &amp; FastAPI web application with Kubernetes.</p>",
            original_url="https://www.upwork.com/jobs/saas-platform-1?utm_source=rss",
            budget="Undisclosed",
            technologies=["reactjs", "FastAPI", "k8s", "React"],
            location="London, UK",
            client_name="FinTech Startup Ltd",
        ),
        # Duplicate canonical URL within same batch
        ManualOpportunityInput(
            title="Build Multi-Tenant SaaS Platform",
            description="Duplicate listing",
            original_url="https://upwork.com/jobs/saas-platform-1/",
            technologies=["React"],
        ),
        # Invalid URL record must be skipped cleanly
        ManualOpportunityInput(
            title="Invalid Record",
            description="Should fail validation",
            original_url="javascript:alert(1)",
            technologies=["Python"],
        ),
    ]

    result = upwork.discover(manual_records=records)

    assert result.mode == "manual_fallback"
    assert result.used_manual_fallback is True
    assert len(result.projects) == 1
    assert result.skipped_duplicate_in_batch == 1
    assert result.skipped_invalid == 1

    project = result.projects[0]
    assert project.title == "Build Multi-Tenant SaaS Platform"
    assert project.source_name == "Upwork"
    # Undisclosed budget is preserved as None, never rejected
    assert project.budget is None
    assert project.technologies == ["React", "FastAPI", "Kubernetes"]
    assert project.is_relevant is True
    assert project.confidence_score is not None and project.confidence_score > 0


# ============================================================
# DYNAMIC PLATFORM PERFORMANCE RANKING
# ============================================================


def test_platform_ranking_is_dynamic_based_on_business_outcomes():
    registry = build_default_platform_registry()
    metrics = [
        PlatformPerformanceMetrics(
            platform_key="truelancer",
            opportunities_discovered=50,
            qualified_opportunities=2,
        ),
        PlatformPerformanceMetrics(
            platform_key="upwork",
            opportunities_discovered=5,
            qualified_opportunities=4,
            client_replies=2,
            won_deals=1,
        ),
    ]
    ranking = registry.get_dynamic_ranking(metrics)

    # Upwork ranks #1 dynamically based on actual BD conversion, not raw fetch count
    assert ranking[0]["platform_key"] == "upwork"
    assert ranking[0]["rank"] == 1
    assert ranking[0]["won_deals"] == 1
    assert ranking[0]["business_value_score"] > ranking[1]["business_value_score"]
    assert ranking[1]["platform_key"] == "truelancer"


# ============================================================
# SELF-CONTAINED FASTAPI ROUTER TESTS
# ============================================================


def test_router_lists_capabilities_and_filters_by_automated_discovery(isolated_platform_app, monkeypatch):
    _, client, app, _, _ = isolated_platform_app
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false")

    assert client.get("/platforms/capabilities").status_code == 401
    set_current_user(app)

    all_resp = client.get("/platforms/capabilities")
    assert all_resp.status_code == 200
    body = all_resp.json()
    assert body["total_platforms"] == 7
    assert len(body["capabilities_evaluated"]) == 6
    assert body["outcome_reporting_available"] is False
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "true")
    assert client.get("/platforms/capabilities").json()["outcome_reporting_available"] is True
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false")

    auto_resp = client.get(
        "/platforms/capabilities",
        params={"capability": "discover_opportunities", "automated_only": "true"},
    )
    assert auto_resp.status_code == 200
    auto_platforms = auto_resp.json()["platforms"]
    assert {p["platform_key"] for p in auto_platforms} == {"truelancer", "himalayas"}

    bad_cap_resp = client.get(
        "/platforms/capabilities",
        params={"capability": "not_a_real_capability"},
    )
    assert bad_cap_resp.status_code == 422


def test_router_single_platform_and_404(isolated_platform_app):
    _, client, app, _, _ = isolated_platform_app
    set_current_user(app)

    ok_resp = client.get("/platforms/truelancer/capabilities")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["display_name"] == "Truelancer"

    missing_resp = client.get("/platforms/nonexistent/capabilities")
    assert missing_resp.status_code == 404


def test_router_mutations_require_admin_and_persist_org_scoped_data(isolated_platform_app, monkeypatch):
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "true")
    _, client, app, repository, intakes = isolated_platform_app

    ingest_payload = {
        "organization_id": ORG_B,
        "actor_id": "90000000-0000-0000-0000-000000000009",
        "opportunities": [
            {
                "title": "Build AI Agent Workflow with LangChain",
                "description": "Private vector retrieval pipeline for fintech startup.",
                "original_url": "https://www.freelancer.com/projects/ai-agent-workflow-1",
                "budget": "$5,000 - $10,000",
                "technologies": ["python", "langchain", "vectordb"],
                "location": "United States",
            }
        ]
    }

    # Unauthenticated calls must be rejected (401)
    unauth_ingest = client.post("/platforms/freelancer_com/manual-ingest", json=ingest_payload)
    assert unauth_ingest.status_code == 401

    unauth_outcome = client.post(
        "/platforms/freelancer_com/outcomes",
        json={
            "event_type": "won_deal",
            "count": 1,
            "organization_id": ORG_B,
            "idempotency_key": "unauthenticated-request",
        },
    )
    assert unauth_outcome.status_code == 401

    # A legacy authenticated identity without resolved organization context fails closed.
    set_current_user(app, role="admin", organization_id=None)
    assert client.get("/platforms/capabilities").status_code == 403

    # Viewers and team managers cannot mutate organization-wide records.
    set_current_user(app, role="viewer")
    assert client.post(
        "/platforms/freelancer_com/manual-ingest", json=ingest_payload
    ).status_code == 403
    set_current_user(app, role="team_manager")
    assert client.post(
        "/platforms/freelancer_com/outcomes",
        json={
            "event_type": "won_deal",
            "count": 1,
            "idempotency_key": "team-manager-request",
        },
    ).status_code == 403

    # Active organization Admin operations are scoped to CurrentUser, not payload IDs.
    set_current_user(app, role="admin")
    missing_key = client.post(
        "/platforms/freelancer_com/outcomes",
        json={"event_type": "won_deal", "count": 1},
    )
    assert missing_key.status_code == 422
    assert repository.events == []

    invalid_key = client.post(
        "/platforms/freelancer_com/outcomes",
        json={"event_type": "won_deal", "idempotency_key": "  "},
    )
    assert invalid_key.status_code == 422

    auth_ingest = client.post(
        "/platforms/freelancer_com/manual-ingest",
        json=ingest_payload,
    )
    assert auth_ingest.status_code == 200
    ingest_body = auth_ingest.json()
    assert ingest_body["used_manual_fallback"] is True
    assert ingest_body["records_found"] == 1
    assert ingest_body["projects"][0]["technologies"] == ["Python", "LangChain", "VectorDB"]
    assert ingest_body["projects"][0]["currency"] == "USD"
    org_a_intakes = intakes[(ORG_A, "30000000-0000-0000-0000-000000000003")].rows
    assert len(org_a_intakes) == 1
    only_intake = next(iter(org_a_intakes.values()))
    assert only_intake["organization_id"] == ORG_A
    assert only_intake["submitted_by"] == "30000000-0000-0000-0000-000000000003"
    manual_events = [event for event in repository.events if event["event_type"] == "manual_opportunity_ingested"]
    assert len(manual_events) == 1

    repeated_ingest = client.post(
        "/platforms/freelancer_com/manual-ingest",
        json=ingest_payload,
    )
    assert repeated_ingest.status_code == 200
    assert repeated_ingest.json()["records_found"] == 1
    assert repeated_ingest.json()["manual_intake_ids"] == ingest_body["manual_intake_ids"]
    assert len([event for event in repository.events if event["event_type"] == "manual_opportunity_ingested"]) == 1

    auth_outcome = client.post(
        "/platforms/freelancer_com/outcomes",
        json={
            "event_type": "won_deal",
            "count": 1,
            "organization_id": ORG_B,
            "idempotency_key": "won-deal-request-1",
        },
    )
    assert auth_outcome.status_code == 200
    assert auth_outcome.json()["won_deals"] == 1
    repeated_outcome = client.post(
        "/platforms/freelancer_com/outcomes",
        json={
            "event_type": "won_deal",
            "count": 1,
            "idempotency_key": "won-deal-request-1",
        },
    )
    assert repeated_outcome.status_code == 200
    assert repeated_outcome.json()["won_deals"] == 1

    perf_resp = client.get("/platforms/performance")
    assert perf_resp.status_code == 200
    assert perf_resp.json()["platforms"][0]["platform_key"] == "freelancer_com"

    # A second organization's reads and duplicate rules remain independent.
    set_current_user(app, role="viewer", organization_id=ORG_B)
    other_org_metrics = client.get("/platforms/performance").json()["platforms"]
    other_freelancer = next(
        item for item in other_org_metrics
        if item["platform_key"] == "freelancer_com"
    )
    assert other_freelancer["won_deals"] == 0
    assert other_freelancer["opportunities_discovered"] == 0
    second_org_ingest = client.post(
        "/platforms/freelancer_com/manual-ingest",
        json=ingest_payload,
    )
    assert second_org_ingest.status_code == 403
    set_current_user(app, role="admin", organization_id=ORG_B)
    second_org_ingest = client.post(
        "/platforms/freelancer_com/manual-ingest",
        json=ingest_payload,
    )
    assert second_org_ingest.status_code == 200
    assert second_org_ingest.json()["records_found"] == 1
    assert second_org_ingest.json()["manual_intake_ids"] != ingest_body["manual_intake_ids"]
    assert set(intakes) == {(ORG_A, "30000000-0000-0000-0000-000000000003"), (ORG_B, "50000000-0000-0000-0000-000000000005")}
    second_org_outcome = client.post(
        "/platforms/freelancer_com/outcomes",
        json={
            "event_type": "won_deal",
            "count": 3,
            "organization_id": ORG_A,
            "idempotency_key": "second-organization-outcome",
        },
    )
    assert second_org_outcome.status_code == 200
    assert second_org_outcome.json()["won_deals"] == 3
    set_current_user(app, role="viewer", organization_id=ORG_A)
    org_a_metrics = client.get("/platforms/performance").json()["platforms"]
    org_a_freelancer = next(
        item for item in org_a_metrics
        if item["platform_key"] == "freelancer_com"
    )
    assert org_a_freelancer["won_deals"] == 1

    # Persistence outages are explicit; no process-local success fallback exists.
    set_current_user(app, role="viewer", organization_id=ORG_B)
    repository.failure = True
    assert client.get("/platforms/performance").status_code == 503
