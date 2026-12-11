"""
Unit tests for shared normalization helpers and Priority 1 Truelancer/dedup hardening.
"""

import json
from unittest.mock import Mock, patch

import pytest

from src.deduplicator import ProjectDeduplicator
from src.extraction_schema import ExtractedProject
from src.normalization import (
    canonicalize_generic_url,
    normalize_market_region,
    normalize_technologies,
    normalize_technology,
    parse_budget,
)
from src.scraper import scrape_truelancer_pages, send_projects_to_api
from src.truelancer_parser import parse_truelancer_json


# ============================================================
# BUDGET & CURRENCY NORMALIZATION
# ============================================================


@pytest.mark.parametrize(
    "raw_budget",
    [None, "", "   ", "Not specified", "Undisclosed", "Negotiable", "TBD", "N/A"],
)
def test_parse_budget_marks_undisclosed_without_error(raw_budget):
    parsed = parse_budget(raw_budget)

    assert parsed.is_undisclosed is True
    assert parsed.min_amount is None
    assert parsed.max_amount is None


def test_parse_budget_extracts_single_amount_and_inr_currency():
    parsed = parse_budget("₹50,000 fixed")

    assert parsed.is_undisclosed is False
    assert parsed.min_amount == 50000.0
    assert parsed.max_amount == 50000.0
    assert parsed.currency == "INR"
    assert parsed.pricing_type == "Fixed Price"


def test_parse_budget_extracts_range_and_k_suffix():
    parsed = parse_budget("$1.5k - $3k /hr")

    assert parsed.is_undisclosed is False
    assert parsed.min_amount == 1500.0
    assert parsed.max_amount == 3000.0
    assert parsed.currency == "USD"
    assert parsed.pricing_type == "Hourly"


def test_parse_budget_preserves_explicit_currency_over_text():
    parsed = parse_budget("250 - 500", currency="gbp", pricing_type="Hourly")

    assert parsed.currency == "GBP"
    assert parsed.min_amount == 250.0
    assert parsed.max_amount == 500.0
    assert parsed.pricing_type == "Hourly"


# ============================================================
# TECHNOLOGY & MARKET NORMALIZATION
# ============================================================


def test_normalize_technologies_canonicalizes_aliases_and_deduplicates():
    result = normalize_technologies(
        ["reactjs", "React.js", "nodejs", "Node.js", "k8s", "Kubernetes", "ts", "CustomTool", "  "]
    )

    assert result == ["React", "Node.js", "Kubernetes", "TypeScript", "CustomTool"]


def test_normalize_technology_handles_empty_and_none():
    assert normalize_technology(None) is None
    assert normalize_technology("   ") is None
    assert normalize_technology("langchain") == "LangChain"


@pytest.mark.parametrize(
    "location,expected",
    [
        ("Pune, India", "India"),
        ("London, United Kingdom", "UK"),
        ("San Francisco, USA", "US"),
        ("Berlin, Germany", "Europe"),
        ("Remote Worldwide", "Global / Remote"),
        ("Tokyo, Japan", "Other"),
        (None, "Unknown"),
        ("Not specified", "Unknown"),
    ],
)
def test_normalize_market_region(location, expected):
    assert normalize_market_region(location) == expected


# ============================================================
# GENERIC URL CANONICALIZATION & DEDUPLICATOR HARDENING
# ============================================================


def test_canonicalize_generic_url_strips_www_tracking_and_trailing_slash():
    url_a = "HTTPS://WWW.Truelancer.com/freelance-project/test-123/?utm_source=feed&ref=home#top"
    url_b = "https://truelancer.com/freelance-project/test-123"

    assert canonicalize_generic_url(url_a) == url_b
    assert canonicalize_generic_url(url_b) == url_b


@pytest.mark.parametrize(
    "bad_url",
    [
        None,
        "",
        "javascript:alert(1)",
        "ftp://example.com/file",
        "https://user:pass@example.com/project",
        "https://example.com:8443/project",
        "https://example.com/project with spaces",
    ],
)
def test_canonicalize_generic_url_rejects_invalid_urls(bad_url):
    assert canonicalize_generic_url(bad_url) is None


def test_deduplicator_matches_canonical_url_variants():
    dedup = ProjectDeduplicator()
    existing = [
        {
            "title": "Build a SaaS Platform",
            "description": "Multitenant SaaS backend.",
            "original_url": "https://www.truelancer.com/freelance-project/saas-platform-1/",
        }
    ]
    incoming = {
        "title": "Completely Different Title",
        "description": "Different description",
        "original_url": "https://truelancer.com/freelance-project/saas-platform-1?utm_medium=email",
    }

    is_dup, reason = dedup.is_duplicate(incoming, existing)

    assert is_dup is True
    assert reason == "Duplicate URL match"


# ============================================================
# TRUELANCER HARDENING (PARSER, PAGINATION, SUBMISSION VALIDATION)
# ============================================================


def test_truelancer_json_parser_accepts_valid_url_fallback_and_optional_metadata():
    payload = {
        "projects": {
            "data": [
                {
                    "title": "Build a FastAPI SaaS Platform",
                    "description": "Need a multitenant web application.",
                    "url": "https://www.truelancer.com/freelance-project/fastapi-saas-99",
                    "clientName": "Priya Sharma",
                    "deadline": "2026-12-20T00:00:00Z",
                    "skills": [{"tagName": "Python"}, {"tagName": "FastAPI"}],
                },
                {
                    "title": "External link must not become project url",
                    "description": "Build a React website.",
                    "url": "https://evil.example.com/freelance-project/fake",
                },
            ]
        }
    }

    projects = parse_truelancer_json(payload)

    assert len(projects) == 2
    assert projects[0].original_url == "https://www.truelancer.com/freelance-project/fastapi-saas-99"
    assert projects[0].client_name == "Priya Sharma"
    assert projects[0].deadline == "2026-12-20"
    assert projects[1].original_url is None


def test_scrape_truelancer_pages_stops_on_pagination_cycle_and_dedups_canonical_urls():
    page_1_url = "https://api.truelancer.com/api/v1/projects?page=1"
    page_2_url = "https://api.truelancer.com/api/v1/projects?page=2"

    responses = {
        page_1_url: json.dumps(
            {
                "projects": {
                    "next_page_url": page_2_url,
                    "data": [
                        {
                            "title": "React SaaS Web App",
                            "description": "Build a React web application.",
                            "link": "https://www.truelancer.com/freelance-project/react-saas-1",
                        }
                    ],
                }
            }
        ),
        page_2_url: json.dumps(
            {
                "projects": {
                    "next_page_url": page_1_url,  # Cycle back to page 1
                    "data": [
                        {
                            "title": "React SaaS Web App",
                            "description": "Build a React web application.",
                            "link": "https://truelancer.com/freelance-project/react-saas-1/",
                        }
                    ],
                }
            }
        ),
    }

    fetched_urls = []

    def fake_fetcher(url):
        fetched_urls.append(url)
        return responses[url]

    projects = scrape_truelancer_pages(
        start_url=page_1_url,
        max_pages=5,
        min_request_interval=0,
        fetcher=fake_fetcher,
        sleep_fn=lambda _: None,
    )

    assert fetched_urls == [page_1_url, page_2_url]
    assert len(projects) == 1


def test_send_projects_to_api_rejects_invalid_project_via_validator():
    invalid_project = ExtractedProject(
        title="Build a React Website",
        description="Valid description",
        budget="500",
        currency="invalid-currency",
        posted_date="2026-10-26",
        deadline=None,
        technologies=["React"],
        project_type="Web",
        source_name="Truelancer",
        original_url="https://www.truelancer.com/freelance-project/test-1",
        category="Web",
        confidence_score=0.5,
        is_relevant=True,
    )

    sources_resp = Mock(status_code=200)
    sources_resp.json.return_value = [{"id": "src-1", "name": "Truelancer", "is_active": True}]
    sources_resp.raise_for_status.return_value = None

    existing_resp = Mock(status_code=200)
    existing_resp.json.return_value = []
    existing_resp.raise_for_status.return_value = None

    with patch(
        "src.scraper.requests.get",
        side_effect=[sources_resp, existing_resp],
    ), patch("src.scraper.requests.post") as mock_post:
        result = send_projects_to_api([invalid_project])

    mock_post.assert_not_called()
    assert result["invalid_skipped"] == 1
    assert result["inserted"] == 0
