from datetime import date, timedelta
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import require_authenticated
from backend.src.platforms.router import get_platform_opportunity_repository, get_qualification_semantic_provider, router
from backend.src.platforms.opportunity_repository import OpportunityConflictError
from backend.src.chat.provider import GenerationResult
from backend.src.platforms.qualification import APPROVED_WEIGHTS


ORG = str(uuid.uuid4())
ADMIN = str(uuid.uuid4())
MEMBERSHIP = str(uuid.uuid4())
ASSOCIATION = str(uuid.uuid4())
CANONICAL = str(uuid.uuid4())


class FakeOpportunityRepository:
    def __init__(self):
        self.config = None
        self.writes = []
        self.manual_requests = {}
        self.association = {
            "id": ASSOCIATION, "organization_id": ORG,
            "canonical_project_id": CANONICAL,
            "eligibility_status": "pending", "qualifying_status": "pending",
        }
        self.project = {
            "id": CANONICAL,
            "title": "Build a booking web application",
            "description": "Develop a customer booking application with a detailed scope.",
            "original_url": "https://www.truelancer.com/freelance-project/synthetic",
            "required_technologies": ["React"],
            "project_type": "Web application",
            "deadline": (date.today() + timedelta(days=30)).isoformat(),
        }

    def list_manual_intakes(self):
        return [{"organization_id": ORG, "id": "synthetic-intake",
                 "payload": {"original_url": self.project["original_url"]}}]

    def find_canonical_matches(self, canonical_url):
        return [{"id": CANONICAL, "title": "Synthetic opportunity", "original_url": canonical_url}]

    def link_manual_intake(self, **kwargs):
        self.writes.append(("link", kwargs))
        return {"organization_id": ORG, "id": ASSOCIATION, "canonical_project_id": kwargs["canonical_project_id"]}

    def get_qualification_config(self):
        return self.config

    def get_association(self, association_id):
        return self.association if association_id == ASSOCIATION else None

    def get_canonical_projects(self, ids):
        return [self.project] if CANONICAL in ids else []

    def save_qualification_config(self, **kwargs):
        self.writes.append(("save", kwargs))
        self.config = {
            "organization_id": ORG,
            "version": kwargs["expected_version"] + 1,
            "enabled": kwargs["enabled"],
            "mandatory_eligibility_rules": kwargs["eligibility_rules"],
            "commercial_scoring_weights": kwargs["scoring_weights"],
        }
        return self.config

    def record_qualification(self, **kwargs):
        self.writes.append(("pending", kwargs))
        self.association["qualification_reason"] = kwargs["reason"]
        return dict(self.association)

    def record_qualification_evaluation(self, **kwargs):
        self.writes.append(("evaluate", kwargs))
        self.association.update({
            "eligibility_status": kwargs["eligibility_status"],
            "qualifying_status": kwargs["decision"]["qualification"]["status"],
            "qualification_score": kwargs["score"],
        })
        return dict(self.association)

    def manually_approve_opportunity(self, **kwargs):
        prior = self.manual_requests.get(kwargs["idempotency_key"])
        if prior is not None:
            if prior["association_id"] != kwargs["association_id"] or prior["justification"] != kwargs["justification"]:
                raise OpportunityConflictError("Manual approval idempotency conflict.")
            return dict(self.association)
        if self.association.get("qualifying_status") != "pending":
            raise OpportunityConflictError("Manual approval is no longer pending.")
        self.manual_requests[kwargs["idempotency_key"]] = dict(kwargs)
        self.writes.append(("manual_approve", kwargs))
        self.association.update({
            "eligibility_status": "eligible",
            "qualifying_status": "approved",
            "qualification_score": None,
            "qualification_method": "manual",
            "manual_approval_reason": kwargs["justification"],
            "manual_approved_by": ADMIN,
            "manual_approved_at": "2026-12-25T09:00:00+00:00",
            "workflow_status": "open",
        })
        return dict(self.association)

    def list_qualification_history(self, association_id, *, limit=50, offset=0):
        if association_id != ASSOCIATION:
            return []
        self.history_request = (limit, offset)
        return [{
            "id": "history-1", "organization_id": ORG,
            "association_id": ASSOCIATION, "action": "eligibility_recorded",
            "after_state": {"qualifying_status": "pending"},
        }]


def _client(role="admin", repo=None):
    app = FastAPI()
    app.include_router(router)
    user = SimpleNamespace(id=ADMIN, email="synthetic@example.invalid", role=role,
                           organization_id=ORG, membership_id=MEMBERSHIP)
    repository = repo or FakeOpportunityRepository()
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_platform_opportunity_repository] = lambda: repository
    return TestClient(app), repository


def _valid_config():
    return {
        "allowed_services": ["web_development", "mobile_applications", "custom_software", "saas_development", "ai_ml", "ui_ux"],
        "minimum_description_chars": 40,
        "reject_expired": True,
        "priority_bands": {"high": 80, "medium": 65, "low": 50},
        "minimum_qualification_score": 65,
    }


def test_viewer_cannot_read_private_intakes_or_qualification_configuration():
    client, _ = _client("viewer")
    assert client.get("/platforms/intakes").status_code == 403
    assert client.get("/platforms/qualification/config").status_code == 403


def test_admin_lists_private_intakes_and_config_is_org_scoped():
    client, repo = _client()
    assert client.get("/platforms/intakes").json()["items"][0]["organization_id"] == ORG
    assert client.get("/platforms/qualification/config").json() == {
        "configuration": None,
        "configuration_write_available": False,
        "manual_approval_available": False,
    }


def test_admin_canonical_review_and_link_are_scoped_and_idempotent():
    client, repo = _client()
    matches = client.get("/platforms/intakes/synthetic-intake/canonical-matches")
    assert matches.status_code == 200
    assert matches.json()["match_strategy"] == "exact_canonical_url"
    linked = client.post("/platforms/intakes/synthetic-intake/link", json={
        "canonical_project_id": CANONICAL, "idempotency_key": "review-link-0001",
    })
    assert linked.status_code == 200
    assert repo.writes[0][0] == "link"
    assert repo.writes[0][1]["idempotency_key"] == "review-link-0001"


def test_link_request_rejects_non_uuid_canonical_project_id():
    client, _ = _client()
    response = client.post(f"/platforms/intakes/synthetic-intake/link", json={
        "canonical_project_id": "x" * 36, "idempotency_key": "review-link-0001",
    })
    assert response.status_code == 422


def test_config_update_fails_closed_until_atomic_migration_is_enabled(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false")
    client, repo = _client()
    response = client.put("/platforms/qualification/config", json={
        "expected_version": 0, "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS, "enabled": True,
        "idempotency_key": "config-request-0001",
    })
    assert response.status_code == 503
    assert repo.writes == []


def test_config_update_uses_expected_version_and_idempotency(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    client, repo = _client()
    response = client.put("/platforms/qualification/config", json={
        "expected_version": 0, "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS, "enabled": True,
        "idempotency_key": "config-request-0002",
    })
    assert response.status_code == 200
    call = repo.writes[0][1]
    assert call["expected_version"] == 0
    assert call["idempotency_key"] == "config-request-0002"
    assert response.json()["configuration"]["version"] == 1


def test_evaluation_without_config_keeps_existing_pending_state_without_fake_history():
    client, repo = _client()
    response = client.post(f"/platforms/associations/{ASSOCIATION}/qualification/evaluate",
                           json={"idempotency_key": "eval-pending-0001"})
    assert response.status_code == 200
    body = response.json()
    assert body["evaluation"]["qualification"]["status"] == "pending"
    assert body["evaluation"]["qualification"]["score"] is None
    assert body["qualification_persisted"] is False
    assert body["association"]["qualifying_status"] == "pending"
    assert repo.writes == []


def test_enabled_config_uses_atomic_versioned_persistence(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    repo = FakeOpportunityRepository()
    repo.config = {
        "organization_id": ORG, "version": 7, "enabled": True,
        "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS,
    }
    client, repo = _client(repo=repo)
    response = client.post(f"/platforms/associations/{ASSOCIATION}/qualification/evaluate",
                           json={"idempotency_key": "eval-active-0001"})
    assert response.status_code == 200
    call = repo.writes[0][1]
    assert call["expected_config_version"] == 7
    assert call["eligibility_status"] == "eligible"
    assert call["score"] is None
    assert response.json()["association"]["qualifying_status"] == "pending"


def test_manual_approval_is_gated_admin_scoped_and_does_not_create_score(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    monkeypatch.setenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "true")
    repo = FakeOpportunityRepository()
    repo.association.update({"eligibility_status": "eligible", "workflow_status": "open"})
    client, repo = _client(repo=repo)
    response = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/manual-approve",
        json={
            "justification": "Verified scope fits our services; Admin review accepts missing client evidence.",
            "confirmed": True,
            "idempotency_key": "manual-approval-0001",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["qualification_persisted"] is True
    assert body["decision_source"] == "admin_manual_approval"
    assert body["association"]["qualifying_status"] == "approved"
    assert body["association"]["qualification_method"] == "manual"
    assert body["association"]["qualification_score"] is None
    assert body["association"]["manual_approved_by"] == ADMIN
    assert body["association"]["manual_approval_reason"].startswith("Verified scope")
    assert repo.writes == [("manual_approve", {
        "association_id": ASSOCIATION,
        "justification": "Verified scope fits our services; Admin review accepts missing client evidence.",
        "confirmed": True,
        "idempotency_key": "manual-approval-0001",
    })]
    replay = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/manual-approve",
        json={
            "justification": "Verified scope fits our services; Admin review accepts missing client evidence.",
            "confirmed": True,
            "idempotency_key": "manual-approval-0001",
        },
    )
    assert replay.status_code == 200
    assert replay.json()["association"]["qualification_score"] is None
    assert len([call for call in repo.writes if call[0] == "manual_approve"]) == 1
    changed_replay = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/manual-approve",
        json={
            "justification": "Changed rationale with a valid length but different payload.",
            "confirmed": True,
            "idempotency_key": "manual-approval-0001",
        },
    )
    assert changed_replay.status_code == 409


def test_manual_approval_rejects_disabled_gate_viewer_ineligible_closed_and_expired(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    monkeypatch.setenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "false")
    payload = {
        "justification": "Verified scope fits our services; Admin review accepts missing client evidence.",
        "confirmed": True,
        "idempotency_key": "manual-approval-0002",
    }
    client, repo = _client()
    route = f"/platforms/associations/{ASSOCIATION}/qualification/manual-approve"
    assert client.post(route, json=payload).status_code == 503
    assert repo.writes == []
    monkeypatch.setenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "true")
    viewer, viewer_repo = _client("viewer")
    assert viewer.post(route, json=payload).status_code == 403
    assert viewer_repo.writes == []

    repo.association.update({"eligibility_status": "ineligible", "workflow_status": "open"})
    assert client.post(route, json=payload).status_code == 409
    repo.association.update({"eligibility_status": "eligible", "workflow_status": "closed"})
    assert client.post(route, json=payload).status_code == 409
    repo.association.update({"workflow_status": "open"})
    repo.project["deadline"] = (date.today() - timedelta(days=2)).isoformat()
    assert client.post(route, json=payload).status_code == 409
    assert not any(call[0] == "manual_approve" for call in repo.writes)


def test_manual_approval_requires_explicit_confirmation_and_meaningful_rationale(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    monkeypatch.setenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "true")
    client, repo = _client()
    route = f"/platforms/associations/{ASSOCIATION}/qualification/manual-approve"
    short = client.post(route, json={
        "justification": "Not enough.", "confirmed": True, "idempotency_key": "manual-short-01",
    })
    unconfirmed = client.post(route, json={
        "justification": "This is a sufficiently detailed synthetic business rationale.",
        "confirmed": False, "idempotency_key": "manual-confirm-01",
    })
    assert short.status_code == 422
    assert unconfirmed.status_code == 422
    assert repo.writes == []


def _manual_payload(*, names=None, key="evidence-completion-0001"):
    names = names or ["technology_fit", "commercial_potential", "client_quality", "market_potential", "engagement_potential", "feasibility"]
    return {
        "idempotency_key": key,
        "criteria": {
            name: {
                "score": 70,
                "rationale": f"Synthetic reviewer assessed documented {name.replace('_', ' ')} evidence.",
                "source_type": "manual_analysis",
                "source_reference": f"synthetic-evidence-{name}",
            }
            for name in names
        },
    }


def test_admin_manual_evidence_completion_is_audited_and_uses_atomic_rpc(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    repo = FakeOpportunityRepository()
    repo.config = {
        "organization_id": ORG, "version": 7, "enabled": True,
        "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS,
    }
    client, repo = _client(repo=repo)
    response = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/evidence",
        json=_manual_payload(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["qualification_persisted"] is True
    assert body["evaluation"]["qualification"]["status"] == "approved"
    assert body["evaluation"]["qualification"]["score"] == 72.5
    assert body["evaluation"]["qualification"]["config_version"] == 7
    assert body["evaluation"]["criteria"]["client_quality"]["provenance"]["reviewer_id"] == ADMIN
    call = next(call[1] for call in repo.writes if call[0] == "evaluate")
    assert call["expected_config_version"] == 7
    assert call["decision"]["criteria"]["commercial_potential"]["provenance"]["kind"] == "admin_review"


def test_viewer_cannot_complete_manual_evidence(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    repo = FakeOpportunityRepository()
    repo.config = {
        "organization_id": ORG, "version": 1, "enabled": True,
        "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS,
    }
    client, repo = _client("viewer", repo)
    response = client.post(f"/platforms/associations/{ASSOCIATION}/qualification/evidence", json=_manual_payload())
    assert response.status_code == 403
    assert repo.writes == []


def test_manual_evidence_cannot_override_known_criterion_or_unknown_eligibility(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    repo = FakeOpportunityRepository()
    repo.config = {
        "organization_id": ORG, "version": 1, "enabled": True,
        "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS,
    }
    client, repo = _client(repo=repo)
    response = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/evidence",
        json=_manual_payload(names=["service_fit"]),
    )
    assert response.status_code == 422
    assert repo.writes == []
    repo.project["availability"] = "closed"
    response = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/evidence",
        json=_manual_payload(key="evidence-closed-0001"),
    )
    assert response.status_code == 409
    assert repo.writes == []


def test_manual_evidence_remains_gated_and_cross_tenant_association_hidden(monkeypatch):
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false")
    client, repo = _client()
    response = client.post(f"/platforms/associations/{ASSOCIATION}/qualification/evidence", json=_manual_payload())
    assert response.status_code == 503
    assert repo.writes == []
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    assert client.post(
        f"/platforms/associations/{uuid.uuid4()}/qualification/evidence",
        json=_manual_payload(key="evidence-other-0001"),
    ).status_code == 404


def test_evidence_request_rejects_unsupported_fields_and_invalid_scores():
    client, _ = _client()
    payload = _manual_payload(names=["not_a_criterion"])
    assert client.post(f"/platforms/associations/{ASSOCIATION}/qualification/evidence", json=payload).status_code == 422
    payload = _manual_payload(names=["client_quality"])
    payload["criteria"]["client_quality"]["score"] = 101
    assert client.post(f"/platforms/associations/{ASSOCIATION}/qualification/evidence", json=payload).status_code == 422


def test_optional_gemini_suggestion_is_returned_for_admin_review_but_cannot_change_eligibility(monkeypatch):
    class SemanticStub:
        is_available = True

        def generate(self, context):
            quote = "Python helper for processing information and daily operations"
            return GenerationResult(answer='{"matches":[{"service":"custom_software","quote":"' + quote + '"}]}')

    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")
    repo = FakeOpportunityRepository()
    repo.project.update({
        "title": "Python project",
        "description": "Seeking a Python helper for processing information and daily operations.",
    })
    repo.config = {
        "organization_id": ORG, "version": 4, "enabled": True,
        "mandatory_eligibility_rules": _valid_config(),
        "commercial_scoring_weights": APPROVED_WEIGHTS,
    }
    client, repo = _client(repo=repo)
    # Override only this request's provider: no network/Gemini call occurs.
    app = client.app
    app.dependency_overrides[get_qualification_semantic_provider] = lambda: SemanticStub()
    response = client.post(
        f"/platforms/associations/{ASSOCIATION}/qualification/evaluate",
        json={"idempotency_key": "semantic-admin-review-0001"},
    )
    assert response.status_code == 200, response.text
    body = response.json()["evaluation"]
    assert body["semantic_review"]["suggestions"][0]["service"] == "custom_software"
    assert body["eligibility"]["status"] == "pending"
    assert body["qualification"]["score"] is None


def test_cross_organization_association_is_not_found():
    client, _ = _client()
    response = client.post(f"/platforms/associations/{uuid.uuid4()}/qualification/evaluate",
                           json={"idempotency_key": "eval-other-0001"})
    assert response.status_code == 404


def test_admin_reads_bounded_qualification_history():
    client, repo = _client()
    response = client.get(
        f"/platforms/associations/{ASSOCIATION}/qualification/history?limit=10&offset=20"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["association_id"] == ASSOCIATION
    assert body["items"][0]["organization_id"] == ORG
    assert body["limit"] == 10 and body["offset"] == 20
    assert repo.history_request == (10, 20)


def test_viewer_cannot_read_qualification_history():
    client, repo = _client("viewer")
    response = client.get(f"/platforms/associations/{ASSOCIATION}/qualification/history")
    assert response.status_code == 403
    assert not hasattr(repo, "history_request")


def test_history_hides_other_organization_associations():
    client, _repo = _client()
    response = client.get(f"/platforms/associations/{uuid.uuid4()}/qualification/history")
    assert response.status_code == 404


def test_history_pagination_is_bounded():
    client, _repo = _client()
    assert client.get(f"/platforms/associations/{ASSOCIATION}/qualification/history?limit=101").status_code == 422
    assert client.get(f"/platforms/associations/{ASSOCIATION}/qualification/history?offset=10001").status_code == 422
    assert client.get("/platforms/associations/not-a-uuid/qualification/history").status_code == 422
