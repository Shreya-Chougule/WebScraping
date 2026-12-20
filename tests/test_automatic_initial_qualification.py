"""Discovery screening and initial qualification workflow tests."""

from datetime import date, timedelta
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import require_authenticated
from backend.src.platforms.models import DiscoveryResult
from backend.src.platforms.registry import PlatformRegistry
from backend.src.platforms.router import (
    get_platform_opportunity_repository,
    get_platform_registry,
    router,
)
from backend.src.platforms.truelancer_adapter import build_truelancer_profile
from backend.src.platforms.qualification import APPROVED_WEIGHTS


ORG = str(uuid.uuid4())
ADMIN = str(uuid.uuid4())
MEMBERSHIP = str(uuid.uuid4())


def _verified(score, evidence):
    return {
        "verified": True,
        "score": score,
        "reason": "Synthetic, source-verified evidence for the test scenario.",
        "evidence": [evidence],
        "source_type": "synthetic_test_record",
        "source_reference": "qualification-test-record-001",
    }


def _valid_config():
    return {
        "organization_id": ORG,
        "version": 2,
        "enabled": True,
        "commercial_scoring_weights": dict(APPROVED_WEIGHTS),
        "mandatory_eligibility_rules": {
            "allowed_services": ["web_development", "custom_software", "saas_development", "ai_ml", "mobile_applications", "ui_ux"],
            "priority_bands": {"high": 80, "medium": 65, "low": 50},
            "minimum_qualification_score": 65,
            "minimum_description_chars": 40,
            "reject_expired": True,
        },
    }


class _Project:
    def __init__(self, slug, *, budget="75,000", currency="INR", deadline=None, verified=False):
        self.title = "Develop a React business web application"
        self.description = (
            "Develop a secure React web application for business workflows, reporting, and role-based access."
            if slug != "expired" else
            "Develop a secure React web application for business workflows with a deadline that has passed."
        )
        self.budget = budget
        self.currency = currency
        self.posted_date = None
        self.deadline = deadline or (date.today() + timedelta(days=30)).isoformat()
        self.technologies = ["React", "Python"]
        self.project_type = "Web application"
        self.source_name = "Truelancer"
        self.original_url = f"https://www.truelancer.com/freelance-project/{slug}-synthetic"
        self.pricing_type = None
        self.client_name = "Synthetic client"
        self.location = None
        self.contact_info = None
        self.category = "Software Development"
        self.confidence_score = 0.95
        self.is_relevant = True
        self.availability = "expired" if slug == "expired" else "open"
        self.verified_qualification_evidence = {}
        if verified:
            self.verified_qualification_evidence = {
                "technology_fit": _verified(90, "Verified React/Python capability match"),
                "commercial_potential": _verified(90, "Verified scope and INR budget review"),
                "client_quality": _verified(80, "Verified synthetic client payment history"),
                "market_potential": _verified(75, "Verified target-sector demand evidence"),
                "engagement_potential": _verified(85, "Verified maintenance and follow-on scope"),
                "feasibility": _verified(90, "Verified scope, capability and delivery review"),
            }

    def to_dict(self):
        return {
            key: value for key, value in vars(self).items()
            if key not in {"confidence_score", "is_relevant", "source_name", "contact_info"}
        } | {"source_name": self.source_name, "confidence_score": self.confidence_score}


class _Adapter:
    platform_key = "truelancer"
    display_name = "Truelancer"
    profile = build_truelancer_profile()

    def discover(self, *, query, max_pages, provider):
        return DiscoveryResult(
            platform_key="truelancer",
            source_name="Truelancer",
            mode="automated",
            records_examined=3,
            projects=[
                _Project("approved", verified=True),
                _Project("incomplete", budget=None, currency=None),
                _Project("expired", deadline=(date.today() - timedelta(days=2)).isoformat()),
            ],
        )


class _Repository:
    is_persistent = True

    def __init__(self):
        self.config = _valid_config()
        self.intake_ids = {}
        self.promotions = []
        self.evaluations = {}
        self.manual_intakes = []

    def get_qualification_config(self):
        return self.config

    def list_manual_intakes(self):
        return self.manual_intakes

    def automated_intake_exists(self, project, *, source_key):
        return project.original_url in self.intake_ids

    def submit_automated_intake(self, project, *, source_key):
        intake_id = self.intake_ids.setdefault(project.original_url, str(uuid.uuid4()))
        return {"id": intake_id, "organization_id": ORG}

    def promote_automated_truelancer_intake(self, *, intake_id, idempotency_key):
        self.promotions.append((intake_id, idempotency_key))
        return {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"association:{intake_id}")),
            "organization_id": ORG,
            "eligibility_status": "pending",
            "qualifying_status": "pending",
        }

    def record_initial_qualification_evaluation(self, **kwargs):
        association_id = kwargs["association_id"]
        prior = self.evaluations.get(association_id)
        if prior is not None:
            return {
                "organization_id": ORG,
                "association_id": association_id,
                "evaluation_applied": False,
                "eligibility_status": prior["decision"]["eligibility"]["status"],
                "qualification_status": prior["decision"]["qualification"]["status"],
            }
        self.evaluations[association_id] = kwargs
        return {
            "organization_id": ORG,
            "association_id": association_id,
            "evaluation_applied": True,
            "eligibility_status": kwargs["eligibility_status"],
            "qualification_status": kwargs["decision"]["qualification"]["status"],
        }


def _client(monkeypatch, repository, role="admin"):
    for name, value in {
        "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED": "true",
        "SCRAPING_PROVIDER": "scraperapi",
        "SCRAPER_API_KEY": "synthetic-test-key",
        "ENVIRONMENT": "development",
        "PERSISTENCE_MODE": "supabase",
        "SUPABASE_URL": "https://synthetic-project.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": "synthetic-service-key",
        "TRUELANCER_DISCOVERY_MAX_PAGES": "3",
        "INTAKE_PROMOTION_ENABLED": "true",
        "QUALIFICATION_ATOMIC_RPC_ENABLED": "true",
        "AUTOMATIC_INITIAL_QUALIFICATION_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("PLATFORM_OUTCOME_LEDGER_ENABLED", raising=False)
    monkeypatch.delenv("AGENT_AUTOMATION_EVENT_LEDGER_ENABLED", raising=False)

    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(
        id=ADMIN, email="synthetic-admin@example.invalid", role=role,
        organization_id=ORG, membership_id=MEMBERSHIP, team_ids=(),
    )
    registry = PlatformRegistry()
    registry.register(_Adapter())
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_registry] = lambda: registry
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository
    return TestClient(app)


def test_discovery_screens_then_auto_promotes_and_persists_only_filter_matching_eligible_records(monkeypatch):
    repository = _Repository()
    with _client(monkeypatch, repository) as client:
        response = client.post("/platforms/truelancer/discover", json={
            "max_pages": 1,
            "minimum_budget": 50_000,
            "budget_currency": "INR",
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["records_persistence_succeeded"] == 3
    assert body["records_screened"] == 3
    assert body["records_eligibility_eligible"] == 2
    assert body["records_eligibility_ineligible"] == 1
    assert body["records_qualification_approved"] == 1
    assert body["records_qualification_pending"] == 1
    assert body["records_automatically_promoted"] == 1
    assert body["records_qualification_persisted"] == 1
    assert body["automatic_qualification_available"] is True
    assert len(repository.promotions) == len(repository.evaluations) == 1
    approved = next(row for row in body["queued_opportunities"] if row["title"].startswith("Develop") and row["qualification_score"] is not None)
    assert approved["qualification_score"] == 84.0
    assert approved["qualification_priority"] == "high"
    assert approved["qualification_status"] == "approved"
    assert approved["is_assignable"] is True
    incomplete = next(row for row in body["queued_opportunities"] if row["missing_evidence"])
    assert incomplete["qualification_status"] == "pending"
    assert incomplete["qualification_score"] is None
    assert incomplete["preliminary_ranking"]["minimum_possible_score"] is not None
    assert incomplete["preliminary_priority_bands"]
    assert incomplete["preliminary_rank"] == 1
    assert "score floor" in incomplete["preliminary_rank_basis"]
    assert incomplete["is_assignable"] is False
    assert "Synthetic client" not in str(approved["qualification_evaluation"])
    assert approved["qualification_evaluation"]["evidence_context"]["available_client_fields"] == ["client_name"]


def test_initial_qualification_retry_preserves_existing_evaluation_and_history(monkeypatch):
    repository = _Repository()
    with _client(monkeypatch, repository) as client:
        first = client.post("/platforms/truelancer/discover", json={"max_pages": 1})
        second = client.post("/platforms/truelancer/discover", json={"max_pages": 1})

    assert first.status_code == second.status_code == 200
    assert len(repository.evaluations) == 2
    assert second.json()["records_qualification_existing_preserved"] == 2
    assert second.json()["records_qualification_persisted"] == 0
    assert len(repository.promotions) == 4  # idempotent re-link calls, no duplicate association writes


def test_screening_remains_available_but_no_mutations_when_auto_gate_is_closed(monkeypatch):
    repository = _Repository()
    with _client(monkeypatch, repository) as client:
        monkeypatch.setenv("AUTOMATIC_INITIAL_QUALIFICATION_ENABLED", "false")
        response = client.post("/platforms/truelancer/discover", json={"max_pages": 1})

    assert response.status_code == 200
    assert response.json()["records_screened"] == 3
    assert response.json()["automatic_qualification_available"] is False
    assert response.json()["records_automatically_promoted"] == 0
    assert response.json()["records_qualification_persisted"] == 0
    assert repository.promotions == []
    assert repository.evaluations == {}


def test_non_admin_cannot_initiate_automatic_qualification(monkeypatch):
    repository = _Repository()
    with _client(monkeypatch, repository, role="viewer") as client:
        response = client.post("/platforms/truelancer/discover", json={"max_pages": 1})
    assert response.status_code == 403
    assert repository.promotions == []
    assert repository.evaluations == {}


def test_private_intake_read_marks_rubric_screening_as_unpersisted(monkeypatch):
    repository = _Repository()
    project = _Project("screening-only", verified=True).to_dict()
    project.update({
        "source_key": "truelancer",
        "discovery_mode": "automated",
        "discovery_provider": "scraperapi",
    })
    repository.manual_intakes = [{
        "id": str(uuid.uuid4()),
        "organization_id": ORG,
        "status": "pending_review",
        "payload": project,
    }]

    with _client(monkeypatch, repository) as client:
        response = client.get("/platforms/intakes")

    assert response.status_code == 200, response.text
    row = response.json()["items"][0]
    assert row["qualification_status"] == "approved"
    assert row["qualification_score"] == 84.0
    assert row["qualification_persistence_status"] == "screened_not_persisted"
    assert row["promotion_available"] is True
    assert row["is_assignable"] is False
    assert repository.evaluations == {}
