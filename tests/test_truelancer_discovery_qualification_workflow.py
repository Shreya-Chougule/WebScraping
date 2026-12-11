"""Offline end-to-end coverage for fixture parsing through private intake/qualification."""

import json
from pathlib import Path
from types import SimpleNamespace

from src.platforms.qualification import evaluate_opportunity
from src.platforms.truelancer_adapter import TruelancerAdapter
from src.platforms.opportunity_repository import TrustedSupabaseOpportunityRepository
from src.business_ops.context import TrustedBusinessContext


ORG = "10000000-0000-0000-0000-000000000001"
ACTOR = "30000000-0000-0000-0000-000000000003"
MEMBERSHIP = "40000000-0000-0000-0000-000000000004"


def _html():
    projects = [
        {
            "title": "Build a web application for appointment booking",
            "description": "Develop a booking workflow and admin dashboard for a local service company.",
            "budget": 1200, "currency": "USD", "skills": [{"tagName": "React"}, {"tagName": "Python"}],
            "link": "https://www.truelancer.com/freelance-project/booking-web-app-001",
        },
        {
            "title": "Write cooking blog articles", "description": "Create blog content about recipes.",
            "link": "https://www.truelancer.com/freelance-project/cooking-content-002",
        },
        {"title": "", "description": "Missing required title.",
         "link": "https://www.truelancer.com/freelance-project/incomplete-003"},
        {
            "title": "Build a web application for appointment booking",
            "description": "Develop a booking workflow and admin dashboard for a local service company.",
            "budget": 1200, "currency": "USD", "skills": [{"tagName": "React"}, {"tagName": "Python"}],
            "link": "https://www.truelancer.com/freelance-project/booking-web-app-001",
        },
    ]
    data = {"props": {"pageProps": {"data": {"projects": {"data": projects}}}}}
    return '<html><script id="__NEXT_DATA__" type="application/json">' + json.dumps(data) + "</script></html>"


class _RPC:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        assert self.name == "submit_manual_opportunity_intake"
        key = self.params["p_idempotency_key"]
        self.client.calls.append(self.params)
        row = self.client.rows.setdefault(key, {
            "id": f"intake-{len(self.client.rows) + 1}",
            "organization_id": self.params["p_organization_id"],
            "submitted_by": self.params["p_actor_id"],
            "status": "pending_review", "payload": self.params["p_payload"],
        })
        return SimpleNamespace(data=row, error=None)


class _Client:
    def __init__(self):
        self.rows, self.calls = {}, []

    def table(self, _name):
        return SimpleNamespace()

    def rpc(self, name, params):
        return _RPC(self, name, params)


def test_fixture_discovery_normalizes_classifies_deduplicates_and_queues_private_intake():
    fetches = []

    def fixture_fetcher(url):
        fetches.append(url)
        return _html()

    adapter = TruelancerAdapter()
    result = adapter.discover(max_pages=1, fetcher=fixture_fetcher, sleep_fn=lambda _seconds: None)
    assert len(fetches) == 1
    assert len(result.projects) == 2
    relevant = [project for project in result.projects if project.is_relevant]
    irrelevant = [project for project in result.projects if not project.is_relevant]
    assert len(relevant) == 1 and len(irrelevant) == 1
    project = relevant[0]
    assert project.original_url == "https://www.truelancer.com/freelance-project/booking-web-app-001"
    assert project.technologies == ["React", "Python"]
    assert project.budget == "1200" and project.currency == "USD"

    context = TrustedBusinessContext(user_id=ACTOR, organization_id=ORG,
                                     membership_id=MEMBERSHIP, role="admin", team_ids=frozenset())
    client = _Client()
    repository = TrustedSupabaseOpportunityRepository(client, context)
    intake = repository.submit_automated_intake(project, source_key="truelancer")
    assert intake["status"] == "pending_review"
    assert intake["payload"]["discovery_provider"] == "scraperapi"
    assert intake["payload"]["classification_confidence"] == project.confidence_score
    assert "company_relevance_snapshot" not in intake["payload"]
    assert "confidence_score" not in intake["payload"]
    assert len(client.calls) == 1
    irrelevant_intake = repository.submit_automated_intake(irrelevant[0], source_key="truelancer")
    assert irrelevant_intake["status"] == "pending_review"
    assert irrelevant_intake["payload"]["legacy_classifier_relevant"] is False
    assert len(client.calls) == 2

    # The intake has not been linked to a canonical row, and no scoring
    # configuration is supplied: commercial qualification remains pending.
    decision = evaluate_opportunity(project.to_dict(), None)
    assert decision["eligibility"]["status"] == "pending"
    assert decision["qualification"]["status"] == "pending"
    assert decision["qualification"]["score"] is None


def test_fixture_duplicate_is_deduplicated_before_private_persistence():
    result = TruelancerAdapter().discover(
        max_pages=1, fetcher=lambda _url: _html(), sleep_fn=lambda _seconds: None
    )
    urls = [project.original_url for project in result.projects]
    assert len(urls) == len(set(urls))


def test_all_valid_fixture_projects_persist_before_company_relevance_filtering():
    fixture = Path(__file__).resolve().parents[1] / "test_data" / "truelancer_listings.html"
    result = TruelancerAdapter().discover(
        max_pages=1,
        fetcher=lambda _url: fixture.read_text(encoding="utf-8"),
        sleep_fn=lambda _seconds: None,
    )
    assert len(result.projects) == 15
    assert all(project.original_url and "/freelance-project/" in project.original_url for project in result.projects)

    context = TrustedBusinessContext(
        user_id=ACTOR, organization_id=ORG, membership_id=MEMBERSHIP,
        role="admin", team_ids=frozenset(),
    )
    client = _Client()
    repository = TrustedSupabaseOpportunityRepository(client, context)
    saved = [repository.submit_automated_intake(project, source_key="truelancer") for project in result.projects]
    assert len(saved) == 15
    assert len(client.rows) == 15
    assert all(row["status"] == "pending_review" for row in saved)
    assert all(row["payload"]["is_assignable"] is False for row in saved)
    assert all("company_relevance_snapshot" not in row["payload"] for row in saved)
    assert sum(not project.is_relevant for project in result.projects) == 5

    # A repeated discovery uses the same org/source/canonical URL key.
    repeated = [repository.submit_automated_intake(project, source_key="truelancer") for project in result.projects]
    assert [row["id"] for row in repeated] == [row["id"] for row in saved]
    assert len(client.rows) == 15
