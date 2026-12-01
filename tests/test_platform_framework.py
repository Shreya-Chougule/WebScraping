"""
Unit and API tests for ScrapeScout's Multi-Platform Discovery Architecture,
6-Capability Matrix, Compliant Manual Fallbacks, and Dynamic Business-Outcome Ranking.
"""

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import create_access_token
from src.platforms import (
    CAPABILITY_NAMES,
    CapabilitySupport,
    IntegrationStatus,
    ManualOpportunityInput,
    PlatformAccessNotPermittedError,
    TruelancerAdapter,
    build_default_platform_registry,
)
from src.platforms.router import get_platform_registry, router as platforms_router


FIXTURE_PATH = (
    Path(__file__).resolve().parents[1]
    / "test_data"
    / "truelancer_listings.html"
)


def make_auth_header(role: str = "viewer") -> dict[str, str]:
    token = create_access_token(
        {
            "sub": str(uuid4()),
            "email": f"{role}@scrapescout.com",
            "role": role,
            "full_name": f"Test {role.title()}",
        }
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def isolated_platform_app():
    """Mount the self-contained platforms router on a standalone FastAPI test app."""
    registry = build_default_platform_registry()
    app = FastAPI()
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.include_router(platforms_router)
    return registry, TestClient(app)


# ============================================================
# REGISTRY & 6-CAPABILITY MATRIX TESTS
# ============================================================


def test_default_registry_contains_all_six_evaluated_platforms():
    registry = build_default_platform_registry()
    keys = {profile.platform_key for profile in registry.list_profiles()}

    assert keys == {
        "truelancer",
        "upwork",
        "freelancer_com",
        "peopleperhour",
        "guru",
        "malt",
    }

    # Case-insensitive and display-name lookups
    assert registry.get("Freelancer.com") is not None
    assert registry.get("TRUELANCER") is not None
    assert registry.get("PeoplePerHour") is not None


def test_truelancer_and_manual_platforms_evaluate_all_six_capabilities_separately():
    registry = build_default_platform_registry()

    truelancer = registry.get("truelancer")
    assert truelancer is not None
    assert truelancer.supports_automated_discovery() is True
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

    # Record stronger business outcomes for Upwork than Truelancer
    registry.performance.record_outcome("truelancer", "opportunity_discovered", count=50)
    registry.performance.record_outcome("truelancer", "qualified_opportunity", count=2)

    registry.performance.record_outcome("upwork", "opportunity_discovered", count=5)
    registry.performance.record_outcome("upwork", "qualified_opportunity", count=4)
    registry.performance.record_outcome("upwork", "client_reply", count=2)
    registry.performance.record_outcome("upwork", "won_deal", count=1)

    ranking = registry.get_dynamic_ranking()

    # Upwork ranks #1 dynamically based on actual BD conversion, not raw fetch count
    assert ranking[0]["platform_key"] == "upwork"
    assert ranking[0]["rank"] == 1
    assert ranking[0]["won_deals"] == 1
    assert ranking[0]["business_value_score"] > ranking[1]["business_value_score"]
    assert ranking[1]["platform_key"] == "truelancer"


# ============================================================
# SELF-CONTAINED FASTAPI ROUTER TESTS
# ============================================================


def test_router_lists_capabilities_and_filters_by_automated_discovery(isolated_platform_app):
    _, client = isolated_platform_app

    all_resp = client.get("/platforms/capabilities")
    assert all_resp.status_code == 200
    body = all_resp.json()
    assert body["total_platforms"] == 6
    assert len(body["capabilities_evaluated"]) == 6

    auto_resp = client.get(
        "/platforms/capabilities",
        params={"capability": "discover_opportunities", "automated_only": "true"},
    )
    assert auto_resp.status_code == 200
    auto_platforms = auto_resp.json()["platforms"]
    assert [p["platform_key"] for p in auto_platforms] == ["truelancer"]

    bad_cap_resp = client.get(
        "/platforms/capabilities",
        params={"capability": "not_a_real_capability"},
    )
    assert bad_cap_resp.status_code == 422


def test_router_single_platform_and_404(isolated_platform_app):
    _, client = isolated_platform_app

    ok_resp = client.get("/platforms/truelancer/capabilities")
    assert ok_resp.status_code == 200
    assert ok_resp.json()["display_name"] == "Truelancer"

    missing_resp = client.get("/platforms/nonexistent/capabilities")
    assert missing_resp.status_code == 404


def test_router_manual_ingest_and_outcome_endpoints_require_auth(isolated_platform_app):
    _, client = isolated_platform_app

    ingest_payload = {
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
        json={"event_type": "won_deal", "count": 1},
    )
    assert unauth_outcome.status_code == 401

    # Authenticated call succeeds and updates dynamic performance metrics
    headers = make_auth_header(role="viewer")
    auth_ingest = client.post(
        "/platforms/freelancer_com/manual-ingest",
        json=ingest_payload,
        headers=headers,
    )
    assert auth_ingest.status_code == 200
    ingest_body = auth_ingest.json()
    assert ingest_body["used_manual_fallback"] is True
    assert ingest_body["records_found"] == 1
    assert ingest_body["projects"][0]["technologies"] == ["Python", "LangChain", "VectorDB"]
    assert ingest_body["projects"][0]["currency"] == "USD"

    auth_outcome = client.post(
        "/platforms/freelancer_com/outcomes",
        json={"event_type": "won_deal", "count": 1},
        headers=headers,
    )
    assert auth_outcome.status_code == 200
    assert auth_outcome.json()["won_deals"] == 1

    perf_resp = client.get("/platforms/performance")
    assert perf_resp.status_code == 200
    assert perf_resp.json()["platforms"][0]["platform_key"] == "freelancer_com"
