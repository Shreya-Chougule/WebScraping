from __future__ import annotations

from src.platforms.discovery_config import configured_max_discovery_pages, truelancer_discovery_readiness
from src.platforms.discovery_filters import listing_is_closed_or_expired, matches_discovery_filters


def test_discovery_readiness_reports_server_gate_and_safe_page_cap(monkeypatch):
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-key-do-not-return")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("PERSISTENCE_MODE", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://synthetic-project.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "synthetic-role-key-do-not-return")
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("TRUELANCER_DISCOVERY_MAX_PAGES", "99")

    status = truelancer_discovery_readiness(platform_key="truelancer", policy_allows=True)
    assert status == {
        "automated_discovery_available": True,
        "automated_discovery_max_pages": 3,
        "automated_discovery_requires_admin": True,
        "automated_discovery_persistence_configured": True,
        "automated_discovery_reason": None,
    }
    assert "synthetic-key-do-not-return" not in str(status)


def test_discovery_readiness_fails_closed_on_provider_or_flag_conflicts(monkeypatch):
    monkeypatch.setenv("SCRAPING_PROVIDER", "direct")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-key")
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    assert truelancer_discovery_readiness(platform_key="truelancer")["automated_discovery_available"] is False

    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "false")
    disabled = truelancer_discovery_readiness(platform_key="truelancer")
    assert disabled["automated_discovery_available"] is False
    assert "turned off" in disabled["automated_discovery_reason"]

    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    persistence_missing = truelancer_discovery_readiness(platform_key="truelancer")
    assert persistence_missing["automated_discovery_available"] is False
    assert persistence_missing["automated_discovery_persistence_configured"] is False
    assert "persistence is not configured" in persistence_missing["automated_discovery_reason"]

    no_policy = truelancer_discovery_readiness(platform_key="truelancer", policy_allows=False)
    assert no_policy["automated_discovery_available"] is False
    assert "platform policy" in no_policy["automated_discovery_reason"]


def test_page_limit_defaults_and_malformed_values_fail_closed(monkeypatch):
    monkeypatch.delenv("TRUELANCER_DISCOVERY_MAX_PAGES", raising=False)
    assert configured_max_discovery_pages() == 3
    monkeypatch.setenv("TRUELANCER_DISCOVERY_MAX_PAGES", "invalid")
    assert configured_max_discovery_pages() == 1
    monkeypatch.setenv("TRUELANCER_DISCOVERY_MAX_PAGES", "0")
    assert configured_max_discovery_pages() == 1


def test_post_persistence_budget_filters_do_not_infer_unknown_values_or_convert_currency():
    project = {"title": "React system", "description": "React and Python", "budget": None, "currency": "INR"}
    assert not matches_discovery_filters(project, minimum_budget=50000, budget_currency="INR")
    ranged = {**project, "budget": "INR 50,000 - 80,000"}
    assert not matches_discovery_filters(ranged, minimum_budget=50000, budget_currency="INR")
    explicit_usd = {**project, "budget": 600, "currency": "USD"}
    assert not matches_discovery_filters(explicit_usd, minimum_budget=50000, budget_currency="INR")
    assert matches_discovery_filters(
        {**project, "budget": 60000}, technology="react", minimum_budget=50000, budget_currency="INR",
    )


def test_closed_and_expired_projects_are_identified_but_unknown_deadlines_are_not():
    from datetime import date
    assert listing_is_closed_or_expired({"availability": "closed"}, today=date(2026, 12, 18))
    assert listing_is_closed_or_expired({"deadline": "2026-12-17"}, today=date(2026, 12, 18))
    assert not listing_is_closed_or_expired({"deadline": "not stated"}, today=date(2026, 12, 18))
    assert not listing_is_closed_or_expired({"deadline": "2026-12-19"}, today=date(2026, 12, 18))
