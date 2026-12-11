import uuid
import importlib
import sys
from types import SimpleNamespace

import pytest

from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.extraction_schema import ExtractedProject
from backend.src.platforms.opportunity_repository import TrustedSupabaseOpportunityRepository


ORG = "10000000-0000-0000-0000-000000000001"
ACTOR = "30000000-0000-0000-0000-000000000003"
MEMBERSHIP = "40000000-0000-0000-0000-000000000004"


class FakeRPC:
    def __init__(self, client, name, params):
        self.client = client
        self.name = name
        self.params = params

    def execute(self):
        assert self.name == "submit_manual_opportunity_intake"
        key = self.params["p_idempotency_key"]
        if key not in self.client.rows:
            self.client.rows[key] = {
                "id": str(uuid.uuid4()),
                "organization_id": self.params["p_organization_id"],
                "submitted_by": self.params["p_actor_id"],
                "idempotency_key": key,
                "status": "pending_review",
                "payload": self.params["p_payload"],
            }
        return SimpleNamespace(data=self.client.rows[key], error=None)


class FakeClient:
    def __init__(self):
        self.rows = {}

    def table(self, _name):
        return SimpleNamespace()

    def rpc(self, name, params):
        return FakeRPC(self, name, params)


class ReadQuery:
    def __init__(self, rows):
        self.rows = rows
        self.filters = []

    def select(self, columns):
        self.columns = columns
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def limit(self, _value):
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows, error=None)


class ReadClient(FakeClient):
    def __init__(self, rows):
        super().__init__()
        self.query = ReadQuery(rows)

    def table(self, _name):
        return self.query


def _context(role="admin"):
    return TrustedBusinessContext(
        user_id=ACTOR,
        organization_id=ORG,
        membership_id=MEMBERSHIP,
        role=role,
        team_ids=frozenset(),
    )


def _project():
    return ExtractedProject(
        title="Remote React contractor project",
        description="Synthetic QA record",
        budget=None,
        currency=None,
        posted_date="2026-12-09",
        deadline=None,
        technologies=["React"],
        project_type="Web",
        source_name="Himalayas",
        original_url="https://himalayas.app/jobs/remote-react-contractor?source=qa",
        category="Web Development",
        confidence_score=0.82,
        is_relevant=True,
    )


def test_automated_intake_is_org_bound_idempotent_and_keeps_confidence_separate():
    client = FakeClient()
    repo = TrustedSupabaseOpportunityRepository(client, _context())
    first = repo.submit_automated_intake(_project(), source_key="himalayas")
    second = repo.submit_automated_intake(_project(), source_key="himalayas")

    assert first["id"] == second["id"]
    assert first["organization_id"] == ORG
    payload = first["payload"]
    assert payload["source_key"] == "himalayas"
    assert payload["source_name"] == "Himalayas"
    assert payload["discovery_mode"] == "automated"
    assert payload["classification_confidence"] == 0.82
    assert payload["original_url"] == "https://himalayas.app/jobs/remote-react-contractor?source=qa"
    assert "confidence_score" not in payload
    assert "client_name" not in payload and "contact_info" not in payload
    assert first["status"] == "pending_review"


def test_registered_platform_router_shares_normalized_project_class_identity():
    """The live router and adapter must use one package namespace for models."""
    from backend.main import app

    for included in app.routes:
        router = getattr(included, "original_router", included)
        for route in getattr(router, "routes", []):
            if getattr(route, "path", None) != "/platforms/{platform_key}/discover":
                continue
            router_module = sys.modules[route.endpoint.__module__]
            repository_class = router_module.TrustedSupabaseOpportunityRepository
            repository_module = sys.modules[repository_class.__module__]
            base_module = importlib.import_module(f"{router_module.__package__}.base")
            model_module = importlib.import_module(f"{router_module.__package__}.models")
            assert repository_class is repository_module.TrustedSupabaseOpportunityRepository
            assert repository_module.ExtractedProject is base_module.ExtractedProject
            assert repository_module.ExtractedProject is model_module.ExtractedProject
            return
    pytest.fail("the authenticated automated discovery route is not registered")


@pytest.mark.parametrize(
    "role,source_key,project_update",
    [
        ("viewer", "himalayas", {}),
        ("employee", "himalayas", {}),
        ("admin", "freelancer_com", {}),
        ("admin", "himalayas", {"original_url": "https://evil.invalid/job"}),
    ],
)
def test_automated_intake_rejects_unapproved_role_source_or_invalid_project(
    role, source_key, project_update
):
    repo = TrustedSupabaseOpportunityRepository(FakeClient(), _context(role))
    project = _project()
    for name, value in project_update.items():
        setattr(project, name, value)
    with pytest.raises((PermissionError, ValueError)):
        repo.submit_automated_intake(project, source_key=source_key)


def test_automated_intake_persists_classifier_irrelevant_listing_for_private_review():
    repo = TrustedSupabaseOpportunityRepository(FakeClient(), _context())
    project = _project()
    project.is_relevant = False
    row = repo.submit_automated_intake(project, source_key="himalayas")
    assert row["status"] == "pending_review"
    assert row["payload"]["legacy_classifier_relevant"] is False
    assert row["payload"]["eligibility_status"] == "not_evaluated"
    assert row["payload"]["qualification_status"] == "not_evaluated"
    assert row["payload"]["is_assignable"] is False


def test_existing_intake_probe_is_tenant_and_idempotency_key_scoped():
    project = _project()
    key = __import__("hashlib").sha256(
        "\n".join((ORG, "himalayas", "https://himalayas.app/jobs/remote-react-contractor?source=qa")).encode()
    ).hexdigest()
    own = {"id": str(uuid.uuid4()), "organization_id": ORG, "idempotency_key": key}
    other_org = {"id": str(uuid.uuid4()), "organization_id": str(uuid.uuid4()), "idempotency_key": key}
    repo = TrustedSupabaseOpportunityRepository(ReadClient([other_org, own]), _context())
    assert repo.automated_intake_exists(project, source_key="himalayas") is True
    assert repo._client.query.columns == "id,organization_id,idempotency_key"
    assert ("organization_id", ORG) in repo._client.query.filters
    assert ("idempotency_key", key) in repo._client.query.filters

    isolated_repo = TrustedSupabaseOpportunityRepository(ReadClient([other_org]), _context())
    assert isolated_repo.automated_intake_exists(project, source_key="himalayas") is False


def test_truelancer_automated_intake_is_private_and_records_scraperapi_provenance():
    repo = TrustedSupabaseOpportunityRepository(FakeClient(), _context())
    project = _project()
    project.source_name = "Truelancer"
    project.original_url = "https://www.truelancer.com/freelance-project/synthetic-project"
    row = repo.submit_automated_intake(project, source_key="truelancer")
    assert row["status"] == "pending_review"
    assert row["payload"]["source_key"] == "truelancer"
    assert row["payload"]["discovery_provider"] == "scraperapi"
    assert row["payload"]["discovery_mode"] == "automated"
    assert row["payload"]["classification_confidence"] == 0.82
    assert "client_name" not in row["payload"] and "contact_info" not in row["payload"]


def test_truelancer_automated_intake_rejects_noncanonical_host():
    repo = TrustedSupabaseOpportunityRepository(FakeClient(), _context())
    project = _project()
    project.original_url = "https://not-truelancer.com/freelance-project/synthetic-project"
    with pytest.raises(ValueError, match="valid listing URL"):
        repo.submit_automated_intake(project, source_key="truelancer")
