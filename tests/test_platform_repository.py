"""Mocked persistence tests for organization-scoped platform events."""

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace
from threading import Lock
import uuid

import pytest
from fastapi import HTTPException

from backend.src.platforms.repository import (
    PLATFORM_EVENTS_TABLE,
    PLATFORM_METRICS_RPC,
    PLATFORM_RECORD_RPC,
    PlatformRepository,
    PlatformIdempotencyConflict,
    PlatformRepositoryError,
)
from backend.src.platforms.opportunity_repository import (
    ASSOCIATION_TABLE,
    AUDIT_TABLE,
    MANUAL_INTAKE_TABLE,
    OpportunityRepository,
    OpportunityRepositoryError,
)
from src.platforms import router as platform_router
from src.extraction_schema import ExtractedProject


ORG_A = "10000000-0000-0000-0000-000000000001"
ORG_B = "20000000-0000-0000-0000-000000000002"
ACTOR_A = "30000000-0000-0000-0000-000000000003"


class FakeSupabase:
    def __init__(self):
        self.events = []
        self.fail_inserts = False
        self.fail_metrics = False
        self.return_wrong_organization = False
        self.lock = Lock()

    def table(self, name):
        assert name == PLATFORM_EVENTS_TABLE
        return FakeInsert(self)

    def rpc(self, name, params):
        if name == PLATFORM_METRICS_RPC:
            assert "p_organization_id" in params
            return FakeMetrics(self, params["p_organization_id"])
        assert name == PLATFORM_RECORD_RPC
        return FakeRecordEvent(self, params)


class FakeRecordEvent:
    def __init__(self, client, params):
        self.client = client
        self.params = deepcopy(params)

    def execute(self):
        with self.client.lock:
            if self.client.fail_inserts:
                raise RuntimeError("database unavailable")
            payload = {
                "organization_id": self.params["p_organization_id"],
                "actor_id": self.params["p_actor_id"],
                "platform_key": self.params["p_platform_key"],
                "event_type": self.params["p_event_type"],
                "event_count": self.params["p_event_count"],
                "idempotency_key": self.params["p_idempotency_key"],
                "payload": None,
            }
            existing = next((row for row in self.client.events if
                row["organization_id"] == payload["organization_id"]
                and row["platform_key"] == payload["platform_key"]
                and row["event_type"] == payload["event_type"]
                and row["idempotency_key"] == payload["idempotency_key"]), None)
            if existing is not None:
                if existing["actor_id"] != payload["actor_id"] or existing["event_count"] != payload["event_count"]:
                    raise RuntimeError("platform_event_idempotency_conflict")
                return SimpleNamespace(data=False, error=None)
            self.client.events.append(payload)
            return SimpleNamespace(data=True, error=None)


class FakeMetrics:
    FIELD_MAP = {
        "opportunity_discovered": "opportunities_discovered",
        "manual_opportunity_ingested": "opportunities_discovered",
        "qualified_opportunity": "qualified_opportunities",
        "client_reply": "client_replies",
        "proposal_submitted": "proposals_submitted",
        "successful_negotiation": "successful_negotiations",
        "won_deal": "won_deals",
        "run_succeeded": "successful_runs",
        "run_failed": "failed_runs",
    }

    def __init__(self, client, organization_id):
        self.client = client
        self.organization_id = organization_id

    def execute(self):
        if self.client.fail_metrics:
            raise RuntimeError("database unavailable")
        by_platform = {}
        for event in self.client.events:
            if event["organization_id"] != self.organization_id:
                continue
            fields = by_platform.setdefault(
                event["platform_key"],
                {
                    "organization_id": (
                        ORG_B if self.client.return_wrong_organization else self.organization_id
                    ),
                    "platform_key": event["platform_key"],
                    "opportunities_discovered": 0,
                    "qualified_opportunities": 0,
                    "client_replies": 0,
                    "proposals_submitted": 0,
                    "successful_negotiations": 0,
                    "won_deals": 0,
                    "successful_runs": 0,
                    "failed_runs": 0,
                },
            )
            metric_field = self.FIELD_MAP[event["event_type"]]
            fields[metric_field] += event["event_count"]
        return SimpleNamespace(data=list(by_platform.values()), error=None)


def build_project(url="https://www.upwork.com/jobs/123?utm_source=test"):
    return ExtractedProject(
        title="Build an API",
        description="A project description",
        budget=None,
        currency=None,
        posted_date=None,
        deadline=None,
        technologies=["Python"],
        project_type="Backend",
        source_name="Upwork",
        original_url=url,
    )


def test_metrics_persist_across_repository_recreation_and_are_org_scoped():
    client = FakeSupabase()
    first_repository = PlatformRepository(client)
    first_repository.record_outcome(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        platform_key="upwork",
        event_type="won_deal",
        count=2,
        idempotency_key="org-a-first-outcome",
    )
    first_repository.record_outcome(
        organization_id=ORG_B,
        actor_id=ACTOR_A,
        platform_key="upwork",
        event_type="client_reply",
        count=4,
        idempotency_key="org-b-first-outcome",
    )

    recreated_repository = PlatformRepository(client)
    org_a_metrics = recreated_repository.get_metrics(ORG_A)
    org_b_metrics = recreated_repository.get_metrics(ORG_B)

    assert org_a_metrics[0].won_deals == 2
    assert org_a_metrics[0].client_replies == 0
    assert org_b_metrics[0].client_replies == 4
    assert org_b_metrics[0].won_deals == 0


def test_manual_ingestion_is_idempotent_per_organization_and_platform():
    client = FakeSupabase()
    repository = PlatformRepository(client)
    project = build_project()

    saved_a, duplicate_a = repository.persist_manual_ingestions(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        platform_key="upwork",
        projects=[project],
    )
    repeated_a, duplicate_a_again = repository.persist_manual_ingestions(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        platform_key="upwork",
        projects=[build_project("https://upwork.com/jobs/123/")],
    )
    saved_b, duplicate_b = repository.persist_manual_ingestions(
        organization_id=ORG_B,
        actor_id=ACTOR_A,
        platform_key="upwork",
        projects=[project],
    )

    assert saved_a == [project]
    assert duplicate_a == 0
    assert repeated_a == []
    assert duplicate_a_again == 1
    assert saved_b == [project]
    assert duplicate_b == 0
    assert len(client.events) == 2
    assert {event["organization_id"] for event in client.events} == {ORG_A, ORG_B}
    assert repository.get_metrics(ORG_A)[0].opportunities_discovered == 1


def test_outcome_idempotency_key_prevents_double_counting():
    client = FakeSupabase()
    repository = PlatformRepository(client)
    arguments = {
        "organization_id": ORG_A,
        "actor_id": ACTOR_A,
        "platform_key": "truelancer",
        "event_type": "won_deal",
        "count": 1,
        "idempotency_key": "request-123",
    }

    repository.record_outcome(**arguments)
    repository.record_outcome(**arguments)

    assert len(client.events) == 1
    assert repository.get_metrics(ORG_A)[0].won_deals == 1


def test_manual_intake_outcome_uses_stable_private_intake_identity():
    repository = PlatformRepository(FakeSupabase())
    intake_id = "40000000-0000-0000-0000-000000000004"
    assert repository.record_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        platform_key="himalayas",
        intake_id=intake_id,
    ) is True
    assert repository.record_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        platform_key="himalayas",
        intake_id=intake_id,
    ) is False
    metrics = repository.get_metrics(ORG_A)
    assert metrics[0].platform_key == "himalayas"
    assert metrics[0].opportunities_discovered == 1


def test_outcome_idempotency_rejects_reused_key_with_changed_actor_or_count():
    repository = PlatformRepository(FakeSupabase())
    arguments = {
        "organization_id": ORG_A, "actor_id": ACTOR_A, "platform_key": "upwork",
        "event_type": "won_deal", "count": 1, "idempotency_key": "stable-event-key",
    }
    repository.record_outcome(**arguments)
    with pytest.raises(PlatformIdempotencyConflict):
        repository.record_outcome(**{**arguments, "count": 2})
    with pytest.raises(PlatformIdempotencyConflict):
        repository.record_outcome(**{**arguments, "actor_id": "40000000-0000-0000-0000-000000000004"})


def test_concurrent_idempotent_outcomes_are_counted_once():
    client = FakeSupabase()
    repository = PlatformRepository(client)

    def record():
        repository.record_outcome(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            platform_key="upwork",
            event_type="proposal_submitted",
            count=1,
            idempotency_key="parallel-request",
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda _index: record(), range(16)))

    assert len(client.events) == 1
    assert repository.get_metrics(ORG_A)[0].proposals_submitted == 1


def test_repository_rejects_cross_org_metric_rows_and_database_failures():
    client = FakeSupabase()
    repository = PlatformRepository(client)
    repository.record_outcome(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        platform_key="malt",
        event_type="client_reply",
        count=1,
        idempotency_key="malt-test-outcome",
    )

    client.return_wrong_organization = True
    with pytest.raises(PlatformRepositoryError):
        repository.get_metrics(ORG_A)

    client.return_wrong_organization = False
    client.fail_metrics = True
    with pytest.raises(PlatformRepositoryError):
        repository.get_metrics(ORG_A)

    client.fail_metrics = False
    client.fail_inserts = True
    with pytest.raises(PlatformRepositoryError):
        repository.record_outcome(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            platform_key="malt",
            event_type="client_reply",
            count=1,
            idempotency_key="malt-failed-insert",
        )


def test_platform_sql_proposal_preserves_tenant_and_append_only_safeguards():
    proposal_path = (
        Path(__file__).resolve().parents[1]
        / "backend"
        / "src"
        / "platforms"
        / "proposals"
        / "01_organization_platform_events.sql"
    )
    sql = " ".join(proposal_path.read_text(encoding="utf-8").lower().split())

    assert "foreign key (organization_id, actor_id)" in sql
    assert "references public.organization_memberships(organization_id, user_id)" in sql
    assert "on delete restrict" in sql
    assert "alter table public.organization_platform_events enable row level security" in sql
    assert "for all to anon, authenticated using (false) with check (false)" in sql
    assert "grant select on table public.organization_platform_events to service_role" in sql
    assert "grant execute on function public.record_organization_platform_event" in sql
    assert "platform_event_idempotency_conflict" in sql
    assert "service_role', 'public.organization_platform_events', 'insert'" in sql
    assert not re.search(
        r"grant\s+[^;]*(?:update|delete)[^;]*on table public\.organization_platform_events",
        sql,
    )
    assert "idempotency_key text not null" in sql
    assert "create unique index uq_organization_platform_event_idempotency" in sql
    assert "platform_event_object_name_collision" in sql
    assert "the approved ownership model uses private organization manual intake for 90" in sql
    assert "and payload is null" in sql
    assert "'himalayas'" in sql
    assert "create table if not exists public.organization_platform_events" not in sql
    assert "drop policy if exists" not in sql
    assert "security invoker" in sql
    assert "set search_path = ''" in sql
    assert "where event.organization_id = p_organization_id" in sql
    assert "create unique index uq_organization_platform_event_idempotency" in sql
    assert "commit;" in sql


def test_approved_opportunity_sql_proposal_preserves_private_and_canonical_boundaries():
    proposal_path = (
        Path(__file__).resolve().parents[1]
        / "backend"
        / "src"
        / "platforms"
        / "proposals"
        / "02_approved_opportunity_ownership.sql"
    )
    sql = " ".join(proposal_path.read_text(encoding="utf-8").lower().split())

    assert "create table public.manual_opportunity_intakes" in sql
    assert "create table public.organization_opportunity_associations" in sql
    assert "create table public.manual_opportunity_audit_events" in sql
    assert "unique (organization_id, canonical_project_id)" in sql
    assert "expires_at = submitted_at + interval '90 days'" in sql
    assert "'submitted'" in sql
    assert "'linked_to_canonical'" in sql
    assert "'published_canonical'" in sql
    assert "contact_info" in sql
    assert "fk_org_opportunity_link_actor_membership" in sql
    assert "for all to anon, authenticated using (false) with check (false)" in sql
    assert "references public.projects(id)" in sql
    assert "rollback guidance" in sql


def test_missing_database_repository_fails_closed_without_memory_fallback(monkeypatch):
    monkeypatch.setattr(platform_router, "_platform_client", None)
    with pytest.raises(HTTPException) as error:
        platform_router.get_platform_repository()
    assert error.value.status_code == 503

    monkeypatch.setattr(
        platform_router,
        "_platform_client",
        SimpleNamespace(table=lambda *_args: None),
    )
    with pytest.raises(HTTPException) as invalid_client_error:
        platform_router.get_platform_repository()
    assert invalid_client_error.value.status_code == 503


@pytest.mark.parametrize(
    "organization_id,actor_id,platform_key,event_type,count",
    [
        ("not-a-uuid", ACTOR_A, "upwork", "won_deal", 1),
        (ORG_A, "not-a-uuid", "upwork", "won_deal", 1),
        (ORG_A, ACTOR_A, "other-platform", "won_deal", 1),
        (ORG_A, ACTOR_A, "upwork", "unknown", 1),
        (ORG_A, ACTOR_A, "upwork", "won_deal", True),
    ],
)
def test_repository_rejects_invalid_scope_or_outcome_fields(
    organization_id, actor_id, platform_key, event_type, count
):
    repository = PlatformRepository(FakeSupabase())
    with pytest.raises(ValueError):
        repository.record_outcome(
            organization_id=organization_id,
            actor_id=actor_id,
            platform_key=platform_key,
            event_type=event_type,
            count=count,
            idempotency_key="invalid-scope-test",
        )


class OpportunityFakeSupabase:
    def __init__(self):
        self.rows = {
            MANUAL_INTAKE_TABLE: [],
            ASSOCIATION_TABLE: [],
            AUDIT_TABLE: [],
            "projects": [],
        }

    def table(self, name):
        return OpportunityFakeQuery(self, name)


class OpportunityFakeQuery:
    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.operation = "select"
        self.payload = None
        self.filters = []
        self.limit_count = None

    def select(self, _fields):
        self.operation = "select"
        return self

    def insert(self, payload):
        self.operation = "insert"
        self.payload = deepcopy(payload)
        return self

    def update(self, payload):
        self.operation = "update"
        self.payload = deepcopy(payload)
        return self

    def delete(self):
        self.operation = "delete"
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def limit(self, count):
        self.limit_count = count
        return self

    def execute(self):
        rows = self.client.rows.setdefault(self.name, [])
        if self.operation == "insert":
            row = deepcopy(self.payload)
            row.setdefault("id", str(uuid.uuid4()))
            rows.append(row)
            return SimpleNamespace(data=[deepcopy(row)], error=None)
        if self.operation == "update":
            changed = []
            for row in rows:
                if all(row.get(field) == value for field, value in self.filters):
                    row.update(deepcopy(self.payload))
                    changed.append(deepcopy(row))
            return SimpleNamespace(data=changed, error=None)
        if self.operation == "delete":
            remaining = []
            deleted = []
            for row in rows:
                if all(row.get(field) == value for field, value in self.filters):
                    deleted.append(row)
                else:
                    remaining.append(row)
            self.client.rows[self.name] = remaining
            return SimpleNamespace(data=deleted, error=None)
        matched = [
            deepcopy(row)
            for row in rows
            if all(row.get(field) == value for field, value in self.filters)
        ]
        if self.limit_count is not None:
            matched = matched[: self.limit_count]
        return SimpleNamespace(data=matched, error=None)


def test_manual_intake_excludes_sensitive_fields_and_is_org_scoped():
    client = OpportunityFakeSupabase()
    repository = OpportunityRepository(client)
    project = build_project()
    project.client_name = "Private client"
    project.contact_info = "private@example.test"

    submitted = repository.submit_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="employee",
        project=project,
        membership_status="active",
        organization_status="active",
    )

    assert submitted["organization_id"] == ORG_A
    assert submitted["status"] == "pending_review"
    assert "client_name" not in submitted["payload"]
    assert "contact_info" not in submitted["payload"]

    employee_intakes = repository.list_manual_intakes(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="employee",
        membership_status="active",
        organization_status="active",
    )
    assert len(employee_intakes) == 1

    with pytest.raises(ValueError):
        repository.submit_manual_intake(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            role="viewer",
            project=project,
            membership_status="active",
            organization_status="active",
        )


def test_expired_intake_cleanup_preserves_only_audit_metadata():
    client = OpportunityFakeSupabase()
    repository = OpportunityRepository(client)
    project = build_project()
    submitted = repository.submit_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="admin",
        project=project,
        submitted_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        membership_status="active",
        organization_status="active",
    )
    submitted_at = datetime(2026, 1, 1, tzinfo=timezone.utc)

    deleted = repository.cleanup_expired_intakes(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="admin",
        now=submitted_at + timedelta(days=91),
        membership_status="active",
        organization_status="active",
    )
    deleted_again = repository.cleanup_expired_intakes(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="admin",
        now=submitted_at + timedelta(days=91),
        membership_status="active",
        organization_status="active",
    )

    assert deleted == 1
    assert deleted_again == 0
    assert client.rows[MANUAL_INTAKE_TABLE] == []
    audit = client.rows[AUDIT_TABLE]
    assert len(audit) == 2
    deletion = next(row for row in audit if row["action"] == "deleted_after_retention")
    assert "payload" not in deletion
    assert deletion["organization_id"] == ORG_A


def test_manual_intake_link_is_idempotent_and_admin_only():
    client = OpportunityFakeSupabase()
    repository = OpportunityRepository(client)
    submitted = repository.submit_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="admin",
        project=build_project(),
        membership_status="active",
        organization_status="active",
    )
    canonical_id = "70000000-0000-0000-0000-000000000007"
    client.rows["projects"].append({
        "id": canonical_id,
        "title": "Canonical project",
        "original_url": "https://example.test/jobs/1",
    })

    first = repository.link_manual_intake_to_canonical(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="admin",
        intake_id=submitted["id"],
        canonical_project_id=canonical_id,
        membership_status="active",
        organization_status="active",
    )
    repeated = repository.link_manual_intake_to_canonical(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="admin",
        intake_id=submitted["id"],
        canonical_project_id=canonical_id,
        membership_status="active",
        organization_status="active",
    )

    assert first["canonical_project_id"] == canonical_id
    assert repeated["canonical_project_id"] == canonical_id
    assert len(client.rows[ASSOCIATION_TABLE]) == 1

    with pytest.raises(ValueError):
        repository.link_manual_intake_to_canonical(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            role="employee",
            intake_id=submitted["id"],
            canonical_project_id=canonical_id,
            membership_status="active",
            organization_status="active",
        )


def test_manual_intake_visibility_by_submitter_admin_and_restricted_roles():
    client = OpportunityFakeSupabase()
    repository = OpportunityRepository(client)
    submitted = repository.submit_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="employee",
        project=build_project(),
        membership_status="active",
        organization_status="active",
    )

    employee_submitter = repository.list_manual_intakes(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="employee",
        membership_status="active",
        organization_status="active",
    )
    admin = repository.list_manual_intakes(
        organization_id=ORG_A,
        actor_id="80000000-0000-0000-0000-000000000008",
        role="admin",
        membership_status="active",
        organization_status="active",
    )
    non_submitter = repository.list_manual_intakes(
        organization_id=ORG_A,
        actor_id="90000000-0000-0000-0000-000000000009",
        role="employee",
        membership_status="active",
        organization_status="active",
    )

    assert [row["id"] for row in employee_submitter] == [submitted["id"]]
    assert len(admin) == 1
    assert non_submitter == []

    with pytest.raises(ValueError):
        repository.list_manual_intakes(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            role="viewer",
            membership_status="active",
            organization_status="active",
        )


@pytest.mark.parametrize(
    "membership_status,organization_status",
    [
        ("", "active"),
        ("inactive", "active"),
        ("suspended", "active"),
        ("active", ""),
        ("active", "inactive"),
        ("active", "suspended"),
    ],
)
def test_manual_intake_fails_closed_for_missing_or_inactive_membership(
    membership_status,
    organization_status,
):
    repository = OpportunityRepository(OpportunityFakeSupabase())
    with pytest.raises(ValueError):
        repository.submit_manual_intake(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            role="employee",
            project=build_project(),
            membership_status=membership_status,
            organization_status=organization_status,
        )


def test_manual_intake_cross_organization_access_is_denied():
    client = OpportunityFakeSupabase()
    repository = OpportunityRepository(client)
    submitted = repository.submit_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="employee",
        project=build_project(),
        membership_status="active",
        organization_status="active",
    )
    org_b_intakes = repository.list_manual_intakes(
        organization_id=ORG_B,
        actor_id="50000000-0000-0000-0000-000000000005",
        role="admin",
        membership_status="active",
        organization_status="active",
    )
    assert org_b_intakes == []
    assert submitted["organization_id"] == ORG_A

    with pytest.raises(ValueError):
        repository.link_manual_intake_to_canonical(
            organization_id=ORG_B,
            actor_id="50000000-0000-0000-0000-000000000005",
            role="admin",
            intake_id=submitted["id"],
            canonical_project_id="70000000-0000-0000-0000-000000000007",
            membership_status="active",
            organization_status="active",
        )


def test_manual_intake_audit_history_is_admin_only():
    client = OpportunityFakeSupabase()
    repository = OpportunityRepository(client)
    repository.submit_manual_intake(
        organization_id=ORG_A,
        actor_id=ACTOR_A,
        role="employee",
        project=build_project(),
        membership_status="active",
        organization_status="active",
    )

    events = repository.list_audit_events(
        organization_id=ORG_A,
        actor_id="80000000-0000-0000-0000-000000000008",
        role="admin",
        membership_status="active",
        organization_status="active",
    )
    assert len(events) == 1

    with pytest.raises(ValueError):
        repository.list_audit_events(
            organization_id=ORG_A,
            actor_id=ACTOR_A,
            role="employee",
            membership_status="active",
            organization_status="active",
        )
