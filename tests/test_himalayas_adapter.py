from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

import pytest

from src.platforms.himalayas_adapter import HimalayasAPIError, HimalayasAdapter
from src.platforms.registry import build_default_platform_registry


def _job(**overrides):
    data = {
        "guid": "job-1",
        "employmentType": "Contractor",
        "title": "Contract React web application developer",
        "description": "Build a React web application with a Python API.",
        "excerpt": "Build a web application.",
        "applicationLink": "https://himalayas.app/companies/acme/jobs/react-api",
        "pubDate": "2026-12-08T10:00:00Z",
        "expiryDate": "2027-01-08T10:00:00Z",
        "categories": ["Software Development"],
        "locationRestrictions": ["Worldwide"],
        "currency": "USD",
        "minSalary": 80000,
        "maxSalary": 120000,
        "salaryPeriod": "yearly",
    }
    data.update(overrides)
    return data


def test_himalayas_automated_discovery_filters_normalizes_and_classifies():
    calls = []

    def http_get(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(status_code=200, json=lambda: {"jobs": [_job()]})

    result = HimalayasAdapter(http_get=http_get, sleep_fn=lambda _: None).discover(
        max_pages=1,
    )

    assert result.mode == "automated"
    assert result.used_manual_fallback is False
    assert result.source_name == "Himalayas"
    assert len(result.projects) == 1
    project = result.projects[0]
    assert project.original_url == "https://himalayas.app/companies/acme/jobs/react-api"
    assert project.source_name == "Himalayas"
    assert project.posted_date == "2026-12-08"
    assert project.deadline == "2027-01-08"
    assert project.budget is None  # API salary is not a freelance budget.
    assert project.confidence_score is not None
    assert project.is_relevant is True
    _, request = calls[0]
    assert request["params"] == {
        "q": "software developer", "employment_type": "Contractor",
        "sort": "recent", "page": 1,
    }
    assert request["allow_redirects"] is False


def test_himalayas_discovery_deduplicates_and_rejects_non_contract_and_untrusted_url():
    jobs = [
        _job(),
        _job(guid="job-1", title="Duplicate title"),
        _job(guid="job-2", employmentType="Full Time"),
        _job(guid="job-3", applicationLink="https://evil.example/job"),
    ]
    adapter = HimalayasAdapter(
        http_get=lambda *_args, **_kwargs: SimpleNamespace(
            status_code=200, json=lambda: {"jobs": jobs}
        ),
        sleep_fn=lambda _: None,
    )
    result = adapter.discover(max_pages=1)
    assert len(result.projects) == 1
    assert result.skipped_invalid == 3


def test_himalayas_preserves_apply_query_and_normalizes_unix_dates():
    result = HimalayasAdapter(
        http_get=lambda *_args, **_kwargs: SimpleNamespace(
            status_code=200,
            json=lambda: {"jobs": [_job(
                applicationLink="https://himalayas.app/companies/acme/jobs/role?ref=api",
                pubDate=1796802182,
                expiryDate=1799400000,
            )]},
        ),
        sleep_fn=lambda _: None,
    ).discover(max_pages=1)
    assert len(result.projects) == 1
    assert result.projects[0].original_url.endswith("?ref=api")
    assert result.projects[0].posted_date == "2026-12-09"


def test_himalayas_rejects_expired_contract_listings():
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    result = HimalayasAdapter(
        http_get=lambda *_args, **_kwargs: SimpleNamespace(
            status_code=200,
            json=lambda: {"jobs": [_job(expiryDate=yesterday.isoformat())]},
        ),
        sleep_fn=lambda _: None,
    ).discover(max_pages=1)
    assert result.projects == []
    assert result.skipped_invalid == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308, 429, 500])
def test_himalayas_errors_fail_closed_and_do_not_follow_redirects(status):
    adapter = HimalayasAdapter(
        http_get=lambda *_args, **_kwargs: SimpleNamespace(status_code=status),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(HimalayasAPIError):
        adapter.discover(max_pages=1)


def test_himalayas_page_bound_and_registry_capability():
    adapter = HimalayasAdapter(sleep_fn=lambda _: None)
    with pytest.raises(ValueError, match="max_pages"):
        adapter.discover(max_pages=4)
    registered = build_default_platform_registry().get("himalayas")
    assert registered is not None
    assert registered.supports_automated_discovery()
