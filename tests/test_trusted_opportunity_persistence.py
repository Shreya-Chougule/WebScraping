from types import SimpleNamespace

import pytest

from src.business_ops.context import TrustedBusinessContext
from src.extraction_schema import ExtractedProject
from src.platforms.opportunity_repository import TrustedSupabaseOpportunityRepository


class _Rpc:
    def __init__(self, owner, name, params):
        self.owner, self.name, self.params = owner, name, params

    def execute(self):
        self.owner.calls.append((self.name, self.params))
        return SimpleNamespace(data={"organization_id": self.params["p_organization_id"], "submitted_by": self.params.get("p_actor_id")}, error=None)


class _Query:
    def __init__(self, owner):
        self.owner = owner
        self.filters = []
        self.options = {}

    def select(self, _columns):
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def limit(self, _count):
        return self

    def in_(self, column, values):
        self.filters.append((column, tuple(values)))
        return self

    def order(self, column, desc=False):
        self.options["order"] = (column, desc)
        return self

    def range(self, start, end):
        self.options["range"] = (start, end)
        return self

    def execute(self):
        self.owner.queries.append(tuple(self.filters))
        self.owner.query_options.append(dict(self.options))
        return SimpleNamespace(data=self.owner.rows, error=None)


class _Client:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []
        self.queries = []
        self.query_options = []

    def rpc(self, name, params):
        return _Rpc(self, name, params)

    def table(self, _name):
        return _Query(self)


def _context(role="admin", user_id="actor-a"):
    return TrustedBusinessContext(
        user_id=user_id, organization_id="org-a", membership_id="membership-a",
        role=role, team_ids=frozenset(), member_team_ids=frozenset(),
        organization_team_ids=frozenset({"team-a"}),
    )


def _project(url: str) -> ExtractedProject:
    return ExtractedProject(
        title="Synthetic", description="Synthetic test opportunity", budget=None,
        currency=None, posted_date=None, deadline=None, technologies=[],
        project_type=None, source_name="synthetic", original_url=url,
    )


def test_persistent_opportunity_rpc_uses_only_trusted_membership_context():
    client = _Client()
    repository = TrustedSupabaseOpportunityRepository(client, _context())
    project = _project("https://example.test/work/1")

    result = repository.submit_manual_intake(project, idempotency_key="request-1")

    assert result["organization_id"] == "org-a"
    name, params = client.calls[0]
    assert name == "submit_manual_opportunity_intake"
    assert params["p_organization_id"] == "org-a"
    assert params["p_actor_id"] == "actor-a"
    assert "role" not in params and "organization_id" not in params


def test_viewer_cannot_submit_manual_intake():
    repository = TrustedSupabaseOpportunityRepository(_Client(), _context("viewer"))
    project = _project("https://example.test/work/2")
    with pytest.raises(PermissionError):
        repository.submit_manual_intake(project, idempotency_key="request-2")


def test_automated_truelancer_intake_requires_canonical_project_listing_url():
    repository = TrustedSupabaseOpportunityRepository(_Client(), _context())
    valid = ExtractedProject(
        title="Synthetic web app", description="Synthetic opportunity", budget=None,
        currency=None, posted_date=None, deadline=None, technologies=[],
        project_type="Web", source_name="Truelancer",
        original_url="https://www.truelancer.com/freelance-project/example-1",
        is_relevant=True,
    )
    repository.submit_automated_intake(valid, source_key="truelancer")

    for invalid_url in (
        "https://www.truelancer.com/freelance-jobs/example-1",
        "https://truelancer.com/freelance-project/",
        "https://attacker.invalid/freelance-project/example-1",
        "https://user:secret@truelancer.com/freelance-project/example-1",
    ):
        invalid = ExtractedProject(
            title="Synthetic web app", description="Synthetic opportunity", budget=None,
            currency=None, posted_date=None, deadline=None, technologies=[],
            project_type="Web", source_name="Truelancer", original_url=invalid_url,
            is_relevant=True,
        )
        with pytest.raises(ValueError, match="valid listing URL"):
            repository.submit_automated_intake(invalid, source_key="truelancer")


def test_automated_intake_idempotency_key_is_stable_across_org_admins():
    project = ExtractedProject(
        title="Synthetic web app", description="Synthetic opportunity", budget=None,
        currency=None, posted_date=None, deadline=None, technologies=[],
        project_type="Web", source_name="Truelancer",
        original_url="https://www.truelancer.com/freelance-project/shared-1",
        is_relevant=True,
    )
    first, second = _Client(), _Client()
    TrustedSupabaseOpportunityRepository(first, _context("admin", "actor-a")).submit_automated_intake(
        project, source_key="truelancer"
    )
    TrustedSupabaseOpportunityRepository(second, _context("admin", "actor-b")).submit_automated_intake(
        project, source_key="truelancer"
    )
    assert first.calls[0][1]["p_idempotency_key"] == second.calls[0][1]["p_idempotency_key"]


def test_non_admin_cannot_link_manual_intake():
    repository = TrustedSupabaseOpportunityRepository(_Client(), _context("employee"))
    with pytest.raises(PermissionError):
        repository.link_manual_intake(
            intake_id="intake-a", canonical_project_id="project-a", idempotency_key="link-a"
        )


def test_manual_intake_list_is_organization_and_submitter_scoped():
    client = _Client(rows=[{
        "id": "intake-a", "organization_id": "org-a", "submitted_by": "actor-a",
        "status": "pending_review",
    }])
    repository = TrustedSupabaseOpportunityRepository(client, _context("employee"))
    rows = repository.list_manual_intakes()
    assert len(rows) == 1
    assert ("organization_id", "org-a") in client.queries[0]
    assert ("submitted_by", "actor-a") in client.queries[0]


def test_persistent_opportunity_read_rejects_cross_tenant_rows():
    client = _Client(rows=[{"id": "intake-b", "organization_id": "org-b", "submitted_by": "actor-a"}])
    repository = TrustedSupabaseOpportunityRepository(client, _context("admin"))
    with pytest.raises(Exception, match="retrieval is unavailable"):
        repository.list_manual_intakes()


def test_qualification_config_and_evaluation_rpcs_bind_trusted_tenant_and_actor():
    client = _Client()
    repository = TrustedSupabaseOpportunityRepository(client, _context())
    config = repository.save_qualification_config(
        expected_version=4,
        eligibility_rules={"priority_bands": {"high": 80, "medium": 65, "low": 50}},
        scoring_weights={"service_fit": 25}, enabled=True,
        idempotency_key="qualification-config-save-4",
    )
    evaluation = repository.record_qualification_evaluation(
        association_id="association-a", expected_config_version=5,
        eligibility_status="eligible", score=None,
        decision={"qualification": {"status": "pending"}},
        idempotency_key="qualification-eval-a",
    )
    assert config["organization_id"] == "org-a"
    assert evaluation["organization_id"] == "org-a"
    assert client.calls[0][0] == "save_organization_qualification_config_cas"
    assert client.calls[0][1]["p_expected_version"] == 4
    assert client.calls[0][1]["p_idempotency_key"] == "qualification-config-save-4"
    assert client.calls[1][0] == "record_opportunity_evaluation"
    assert client.calls[1][1]["p_association_id"] == "association-a"
    assert client.calls[1][1]["p_expected_config_version"] == 5
    for _, params in client.calls:
        assert params["p_organization_id"] == "org-a"
        assert params["p_actor_id"] == "actor-a"


def test_postgrest_raised_idempotency_conflict_remains_a_domain_conflict():
    from src.platforms.opportunity_repository import OpportunityConflictError

    class PostgrestConflict(Exception):
        code = "23505"

    class RaisedRpc:
        def execute(self):
            raise PostgrestConflict("idempotency key collision")

    client = _Client()
    client.rpc = lambda *_args, **_kwargs: RaisedRpc()
    repository = TrustedSupabaseOpportunityRepository(client, _context())
    with pytest.raises(OpportunityConflictError):
        repository.record_qualification_evaluation(
            association_id="association-a",
            expected_config_version=1,
            eligibility_status="eligible",
            score=80,
            decision={"qualification": {"status": "approved"}},
            idempotency_key="same-key-different-version",
        )


def test_viewer_cannot_save_or_evaluate_qualification():
    repository = TrustedSupabaseOpportunityRepository(_Client(), _context("viewer"))
    with pytest.raises(PermissionError):
        repository.save_qualification_config(
            expected_version=0, eligibility_rules={}, scoring_weights={}, enabled=False,
            idempotency_key="viewer-config-denied",
        )
    with pytest.raises(PermissionError):
        repository.record_qualification_evaluation(
            association_id="association-a", expected_config_version=1,
            eligibility_status="eligible", score=80, decision={}, idempotency_key="viewer-eval-denied",
        )


def test_configuration_read_and_association_read_are_organization_filtered():
    client = _Client(rows=[{"organization_id": "org-a", "version": 1, "enabled": False}])
    repository = TrustedSupabaseOpportunityRepository(client, _context())
    assert repository.get_qualification_config()["version"] == 1
    assert ("organization_id", "org-a") in client.queries[0]

    client.rows = [{"id": "association-a", "organization_id": "org-a"}]
    assert repository.get_association("association-a")["id"] == "association-a"
    assert ("organization_id", "org-a") in client.queries[1]


def test_canonical_review_search_is_exact_url_and_returns_only_public_fields():
    url = "https://example.test/work/8"
    client = _Client(rows=[{
        "id": "project-a", "title": "Synthetic project", "original_url": url,
        "project_type": "Web", "category": "Software", "private_client_email": "hidden@example.test",
    }])
    repository = TrustedSupabaseOpportunityRepository(client, _context())
    matches = repository.find_canonical_matches(url)
    assert matches == [{"id": "project-a", "title": "Synthetic project", "original_url": url,
                        "project_type": "Web", "category": "Software"}]
    assert client.queries[0] == (("original_url", url),)


def test_qualification_history_is_admin_only_bounded_and_tenant_scoped():
    row = {
        "id": "history-a", "organization_id": "org-a", "association_id": str(__import__("uuid").uuid4()),
        "actor_id": "actor-a", "action": "qualified", "after_state": {}, "created_at": "2026-12-09T00:00:00Z",
    }
    client = _Client(rows=[row])
    repository = TrustedSupabaseOpportunityRepository(client, _context("admin"))
    rows = repository.list_qualification_history(row["association_id"], limit=5, offset=10)
    assert rows == [row]
    assert ("organization_id", "org-a") in client.queries[0]
    assert ("association_id", row["association_id"]) in client.queries[0]
    assert client.query_options[0] == {"order": ("created_at", True), "range": (10, 14)}


def test_qualification_history_rejects_viewers_and_cross_tenant_rows():
    association_id = str(__import__("uuid").uuid4())
    with pytest.raises(PermissionError):
        TrustedSupabaseOpportunityRepository(_Client(), _context("viewer")).list_qualification_history(association_id)
    client = _Client(rows=[{
        "organization_id": "org-b", "association_id": association_id,
    }])
    with pytest.raises(Exception, match="history is unavailable"):
        TrustedSupabaseOpportunityRepository(client, _context("admin")).list_qualification_history(association_id)


def test_association_listing_applies_qualification_status_in_database_query():
    client = _Client(rows=[{
        "id": "association-a", "organization_id": "org-a", "qualifying_status": "approved",
    }])
    repository = TrustedSupabaseOpportunityRepository(client, _context())
    assert repository.list_associations(qualifying_status="approved")[0]["qualifying_status"] == "approved"
    assert ("organization_id", "org-a") in client.queries[0]
    assert ("qualifying_status", "approved") in client.queries[0]
    with pytest.raises(ValueError, match="supported qualification status"):
        repository.list_associations(qualifying_status="other")
