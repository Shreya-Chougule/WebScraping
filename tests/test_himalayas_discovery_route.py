from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import require_authenticated
from backend.src.extraction_schema import ExtractedProject
from backend.src.platforms.models import DiscoveryResult
from backend.src.platforms.registry import PlatformRegistry
from backend.src.platforms.router import (
    get_platform_opportunity_repository,
    get_platform_outcome_repository,
    get_platform_registry,
    router,
)
from backend.src.platforms.repository import PlatformRepositoryError


ORG = str(uuid.uuid4())
ADMIN = str(uuid.uuid4())
MEMBERSHIP = str(uuid.uuid4())


class FakeAdapter:
    platform_key = "himalayas"
    display_name = "Himalayas"
    source_name = "Himalayas"

    def __init__(self):
        self.calls = []
        self.profile = SimpleNamespace(
            compliance=SimpleNamespace(allows_automated_discovery=True),
            capabilities=SimpleNamespace(is_automated=lambda _name: True),
        )
        self.result = DiscoveryResult(
            platform_key="himalayas",
            source_name="Himalayas",
            mode="automated",
            projects=[
                ExtractedProject(
                    title="Synthetic relevant contractor project",
                    description="Synthetic QA only", budget=None, currency=None,
                    posted_date=None, deadline=None, technologies=["React"],
                    project_type="Web", source_name="Himalayas",
                    original_url="https://himalayas.app/jobs/synthetic-relevant",
                    category="Web Development", confidence_score=0.82,
                    is_relevant=True,
                ),
                ExtractedProject(
                    title="Synthetic irrelevant contractor project",
                    description="Synthetic QA only", budget=None, currency=None,
                    posted_date=None, deadline=None, technologies=[],
                    project_type="Other", source_name="Himalayas",
                    original_url="https://himalayas.app/jobs/synthetic-irrelevant",
                    category="Other", confidence_score=0.05,
                    is_relevant=False,
                ),
            ],
            skipped_invalid=1,
            skipped_duplicate_in_batch=2,
        )

    def discover(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("query") == "raise-provider-error":
            raise RuntimeError("synthetic private provider error must not escape")
        return self.result


class FakeRepository:
    def __init__(self):
        self.calls = []

    def automated_intake_exists(self, project, *, source_key):
        return False

    def list_manual_intakes(self):
        return [{
            "id": "synthetic-intake-1",
            "organization_id": ORG,
            "submitted_by": ADMIN,
            "status": "pending_review",
            "payload": {
                "title": "Write cooking blog articles",
                "description": "Write cooking recipes for a publication.",
                "source_key": "truelancer",
                "source_name": "Truelancer",
                "project_type": "Other",
                "budget": None,
                "required_technologies": [],
            },
        }]

    def submit_automated_intake(self, project, *, source_key):
        self.calls.append((project, source_key))
        return {"id": str(uuid.uuid4()), "organization_id": ORG, "status": "pending_review"}


class FakeOutcomeRepository:
    def __init__(self, *, failure=False):
        self.calls = []
        self.failure = failure

    def record_outcome(self, **kwargs):
        if self.failure:
            raise PlatformRepositoryError("synthetic ledger error")
        self.calls.append(kwargs)


def _app(role="admin"):
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(
        id=ADMIN, email="synthetic@example.invalid", role=role,
        organization_id=ORG, membership_id=MEMBERSHIP,
    )
    registry = PlatformRegistry()
    adapter = FakeAdapter()
    registry.register(adapter)
    repository = FakeRepository()
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository
    return app, adapter, repository


def test_himalayas_discovery_is_bounded_admin_only_and_queues_all_valid_records(monkeypatch):
    monkeypatch.setenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "true")
    app, adapter, repository = _app()
    with TestClient(app) as client:
        response = client.post(
            "/platforms/himalayas/discover",
            json={"query": "synthetic web application", "max_pages": 2},
        )
    assert response.status_code == 200
    body = response.json()
    assert adapter.calls == [{"query": "synthetic web application", "max_pages": 2}]
    assert len(repository.calls) == 2
    assert repository.calls[0][1] == "himalayas"
    assert repository.calls[0][0].is_relevant is True
    assert repository.calls[1][0].is_relevant is False
    assert body["records_normalized"] == 2
    assert body["records_queued_for_review"] == 2
    assert body["records_classifier_irrelevant"] == 1
    assert body["records_persistence_succeeded"] == 2
    assert body["records_newly_persisted"] is None
    assert body["records_skipped_duplicate_in_batch"] == 2
    assert body["qualification_status"] == "not_run_until_canonical_review_and_configuration"
    assert body["outcome_ledger_status"] == "disabled"
    assert body["review_status"] == "pending_review"
    queued = body["queued_opportunities"]
    assert len(queued) == 2
    assert queued[0]["source_name"] == "Himalayas"
    assert queued[0]["application_link"].endswith("synthetic-relevant")
    assert queued[0]["classification_confidence"] == 0.82
    assert queued[0]["qualification_status"] == "not_evaluated"
    assert queued[0]["is_assignable"] is False
    assert queued[1]["company_relevance"] == "pending"


def test_automated_discovery_records_a_successful_run_when_ledger_is_enabled(monkeypatch):
    monkeypatch.setenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "true")
    app, _adapter, _repository = _app()
    ledger = FakeOutcomeRepository()
    app.dependency_overrides[get_platform_outcome_repository] = lambda: ledger

    with TestClient(app) as client:
        response = client.post("/platforms/himalayas/discover", json={"max_pages": 1})

    assert response.status_code == 200
    assert response.json()["outcome_ledger_status"] == "recorded"
    assert ledger.calls[0]["platform_key"] == "himalayas"
    assert ledger.calls[0]["event_type"] == "run_succeeded"
    assert ledger.calls[0]["count"] == 1
    assert ledger.calls[0]["idempotency_key"].startswith("discovery-run:")


def test_automated_discovery_records_provider_failure_without_leaking_details(monkeypatch):
    monkeypatch.setenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "true")
    app, _adapter, _repository = _app()
    ledger = FakeOutcomeRepository()
    app.dependency_overrides[get_platform_outcome_repository] = lambda: ledger

    with TestClient(app) as client:
        response = client.post(
            "/platforms/himalayas/discover",
            json={"query": "raise-provider-error", "max_pages": 1},
        )

    assert response.status_code == 503
    assert "synthetic private provider error" not in response.text
    assert ledger.calls[0]["event_type"] == "run_failed"
    assert ledger.calls[0]["count"] == 1


def test_discovery_reports_ledger_failure_without_reversing_persisted_intake(monkeypatch):
    monkeypatch.setenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "true")
    app, _adapter, repository = _app()
    ledger = FakeOutcomeRepository(failure=True)
    app.dependency_overrides[get_platform_outcome_repository] = lambda: ledger

    with TestClient(app) as client:
        response = client.post("/platforms/himalayas/discover", json={"max_pages": 1})

    assert response.status_code == 200
    body = response.json()
    assert body["records_persistence_succeeded"] == 2
    assert body["run_status"] == "partial_success"
    assert body["outcome_ledger_status"] == "unavailable"
    assert any("run outcome could not be recorded" in warning for warning in body["warnings"])
    assert len(repository.calls) == 2


def test_automated_discovery_rejects_non_admin_and_other_sources_without_calling_provider(monkeypatch):
    monkeypatch.setenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "true")
    app, adapter, repository = _app("employee")
    with TestClient(app) as client:
        denied = client.post("/platforms/himalayas/discover", json={})
        unsupported = client.post("/platforms/truelancer/discover", json={})
    assert denied.status_code == 403
    assert unsupported.status_code == 403
    assert adapter.calls == []
    assert repository.calls == []


def test_automated_discovery_validates_limits_and_sanitizes_provider_failures(monkeypatch):
    monkeypatch.setenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "true")
    app, adapter, repository = _app()
    with TestClient(app) as client:
        over_limit = client.post("/platforms/himalayas/discover", json={"max_pages": 4})
        provider_error = client.post(
            "/platforms/himalayas/discover",
            json={"query": "raise-provider-error", "max_pages": 1},
        )
    assert over_limit.status_code == 422
    assert provider_error.status_code == 503
    assert "synthetic private provider error" not in provider_error.text
    assert repository.calls == []


def test_automated_discovery_fails_closed_when_hosted_gate_is_disabled(monkeypatch):
    monkeypatch.delenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", raising=False)
    app, adapter, repository = _app()
    with TestClient(app) as client:
        response = client.post("/platforms/himalayas/discover", json={})
    assert response.status_code == 503
    assert adapter.calls == []
    assert repository.calls == []


def test_private_intake_view_hydrates_separate_relevance_and_not_evaluated_statuses():
    app, _adapter, repository = _app()
    with TestClient(app) as client:
        response = client.get("/platforms/intakes")
    assert response.status_code == 200
    row = response.json()["items"][0]
    assert row["company_relevance"]["status"] == "irrelevant"
    assert row["eligibility_status"] == "not_evaluated"
    assert row["qualification_status"] == "not_evaluated"
    assert row["is_private_intake"] is True
    assert row["is_assignable"] is False


def test_viewer_cannot_read_private_discovery_intake():
    app, _adapter, repository = _app("viewer")
    with TestClient(app) as client:
        response = client.get("/platforms/intakes")
    assert response.status_code == 403


def test_truelancer_discovery_requires_scraperapi_gate_and_queues_only_private_intake(monkeypatch):
    class TruelancerFixtureAdapter(FakeAdapter):
        platform_key = "truelancer"
        display_name = "Truelancer"
        source_name = "Truelancer"

        def __init__(self):
            super().__init__()
            self.result = DiscoveryResult(
                platform_key="truelancer", source_name="Truelancer", mode="automated",
                projects=[ExtractedProject(
                    title="Build a synthetic web application", description="Develop a booking web app with clear workflows.",
                    budget=None, currency=None, posted_date=None, deadline=None,
                    technologies=["React"], project_type="Web", source_name="Truelancer",
                    original_url="https://www.truelancer.com/freelance-project/synthetic-project",
                    category="Web Development", confidence_score=0.9, is_relevant=True,
                ), ExtractedProject(
                    title="Build another web application", description="Develop a booking web app with clear workflows.",
                    budget=None, currency=None, posted_date=None, deadline=None,
                    technologies=["React"], project_type="Web", source_name="Truelancer",
                    original_url="https://untrusted.invalid/freelance-project/synthetic-project",
                    category="Web Development", confidence_score=0.8, is_relevant=True,
                ), ExtractedProject(
                    title="Build a web application without a URL", description="Develop a booking web app with clear workflows.",
                    budget=None, currency=None, posted_date=None, deadline=None,
                    technologies=["React"], project_type="Web", source_name="Truelancer",
                    original_url=None, category="Web Development", confidence_score=0.8, is_relevant=True,
                ), ExtractedProject(
                    title="Unrelated synthetic listing", description="Write unrelated content.",
                    budget=None, currency=None, posted_date=None, deadline=None,
                    technologies=[], project_type="Other", source_name="Truelancer",
                    original_url="https://www.truelancer.com/freelance-project/irrelevant-project",
                    category="Other", confidence_score=0.1, is_relevant=False,
                )],
                records_examined=7, skipped_invalid=1, skipped_invalid_record=1,
                skipped_missing_url=1, skipped_invalid_url=1,
                skipped_duplicate_in_batch=1,
            )

    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-test-key")
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=ADMIN, email="synthetic@example.invalid", role="admin",
                           organization_id=ORG, membership_id=MEMBERSHIP)
    registry = PlatformRegistry()
    adapter = TruelancerFixtureAdapter()
    registry.register(adapter)
    repository = FakeRepository()
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository
    with TestClient(app) as client:
        response = client.post("/platforms/truelancer/discover", json={"max_pages": 1})
    assert response.status_code == 200
    assert adapter.calls == [{"query": "software developer", "max_pages": 1, "provider": "scraperapi"}]
    assert len(repository.calls) == 2 and repository.calls[0][1] == "truelancer"
    body = response.json()
    assert body["records_queued_for_review"] == 2
    assert body["records_examined"] == 7
    assert body["records_extracted"] == 2
    assert body["records_classifier_relevant"] == 1
    assert body["records_classifier_irrelevant"] == 1
    assert body["records_persistence_succeeded"] == 2
    assert body["records_relevant"] == 1
    assert body["records_irrelevant"] == 0
    assert body["records_relevance_pending"] == 1
    assert body["records_skipped_invalid_record"] == 1
    assert body["records_skipped_missing_url"] == 1
    assert body["records_skipped_invalid_url"] == 1
    assert body["records_skipped_duplicate_in_batch"] == 1
    assert body["records_skipped_invalid"] == 3
    assert body["records_persistence_failed"] == 0
    assert body["run_status"] == "partial_success"
    assert body["review_status"] == "pending_review"
    assert body["qualification_status"] == "not_run_until_canonical_review_and_configuration"


def test_truelancer_discovery_fails_closed_when_provider_configuration_is_missing(monkeypatch):
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("SCRAPING_PROVIDER", "direct")
    monkeypatch.delenv("SCRAPER_API_KEY", raising=False)
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=ADMIN, email="synthetic@example.invalid", role="admin",
                           organization_id=ORG, membership_id=MEMBERSHIP)
    registry = PlatformRegistry()
    adapter = FakeAdapter()
    adapter.platform_key = "truelancer"
    registry.register(adapter)
    repository = FakeRepository()
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository
    with TestClient(app) as client:
        response = client.post("/platforms/truelancer/discover", json={})
    assert response.status_code == 503
    assert adapter.calls == []
    assert repository.calls == []
