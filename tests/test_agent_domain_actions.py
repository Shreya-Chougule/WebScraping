"""C1-C3 domain integration tests with isolated repository doubles."""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.agent.domain_actions import AgentDomainActions
from src.agent.automation_actions import AgentAutomationActions
from src.agent.models import PlanStatus
from src.agent.persistence import AgentExecutionCoordinator
from src.agent.planning import LocalIntentRouter
from src.agent.policy import AgentActionPolicy
from src.agent.registry import (
    ActionItemsOutput,
    DuplicateCheckInput,
    IntakeListInput,
    ManualIntakeSubmitInput,
    OpportunityRankInput,
    OpportunityTargetInput,
    QualificationBatchInput,
    QualificationHistoryInput,
    FollowUpConfigChangeInput,
    build_agent_action_registry,
)
from src.agent.runtime import AgentActionExecutor
from src.agent.runtime import AgentRuntime
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.models import FollowUpConfig, FollowUpConfigUpdate
from src.extraction_schema import ExtractedProject
from src.agent.registry import DiscoveryRunInput
from src.agent.registry import KnowledgeSearchInput, NotificationListInput
from src.platforms.models import DiscoveryResult
from src.platforms.qualification import APPROVED_WEIGHTS
from src.platforms.registry import PlatformRegistry, build_default_platform_registry
from src.platforms.truelancer_adapter import TruelancerAdapter


ORG_A = "10000000-0000-0000-0000-000000000001"
ORG_B = "20000000-0000-0000-0000-000000000002"
ADMIN = "30000000-0000-0000-0000-000000000003"
ASSOCIATION = "40000000-0000-0000-0000-000000000004"
CANONICAL = "50000000-0000-0000-0000-000000000005"
URL = "https://www.truelancer.com/freelance-project/synthetic-demo"


def ctx(role="admin", organization=ORG_A, user=ADMIN):
    return TrustedBusinessContext(
        user_id=user, organization_id=organization,
        membership_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"scrapescout-test-membership:{organization}:{user}")),
        role=role,
        team_ids=frozenset({"team-a"}) if role == "team_manager" else frozenset(),
        member_team_ids=frozenset({"team-a"}) if role == "employee" else frozenset(),
        organization_team_ids=frozenset({"team-a"}),
    )


QUALIFICATION_CONFIG = {
    "organization_id": ORG_A,
    "enabled": True,
    "version": 4,
    "commercial_scoring_weights": dict(APPROVED_WEIGHTS),
    "mandatory_eligibility_rules": {
        "allowed_services": ["web_development", "mobile_applications", "custom_software", "saas_development", "ai_ml", "ui_ux"],
        "minimum_description_chars": 40,
        "reject_expired": True,
        "priority_bands": {"high": 80, "medium": 65, "low": 50},
        "minimum_qualification_score": 65,
    },
}

PROJECT = {
    "id": CANONICAL,
    "title": "Build a web application for inventory",
    "description": "Develop a secure inventory web application for a small business team.",
    "original_url": URL,
    "availability": "open",
    "required_technologies": ["Python", "React"],
    "category": "Web application",
}


class FakeOpportunityRepository:
    def __init__(self):
        self.intakes = []
        self.saved_evaluations = []
        self.canonical_matches = []
        self.config = dict(QUALIFICATION_CONFIG)
        self.projects = {CANONICAL: PROJECT}
        self.associations = [{
            "id": ASSOCIATION, "organization_id": ORG_A, "canonical_project_id": CANONICAL,
            "qualifying_status": "pending", "eligibility_status": "pending",
        }]

    def list_manual_intakes(self, *, limit=100):
        return self.intakes[:limit]

    def find_canonical_matches(self, canonical_url):
        return self.canonical_matches

    def submit_manual_intake(self, project, *, idempotency_key):
        prior = next((row for row in self.intakes if row.get("idempotency_key") == idempotency_key), None)
        if prior:
            return {key: prior[key] for key in ("id", "organization_id", "submitted_by", "status", "idempotency_key")}
        row = {"id": "private-intake-1", "organization_id": ORG_A, "submitted_by": ADMIN,
               "status": "pending_review", "idempotency_key": idempotency_key}
        self.intakes.append({**row, "canonical_url_hash": __import__("hashlib").sha256(project.original_url.encode()).hexdigest(),
                             "payload": project.to_dict()})
        return row

    def list_associations(self, *, qualifying_status=None):
        return [row for row in self.associations if qualifying_status is None or row["qualifying_status"] == qualifying_status]

    def get_canonical_projects(self, project_ids):
        return [self.projects[value] for value in project_ids if value in self.projects]

    def link_manual_intake(self, *, intake_id, canonical_project_id, idempotency_key):
        self.linked_intake = (intake_id, canonical_project_id, idempotency_key)
        return {"id": f"association-{intake_id}", "organization_id": ORG_A}

    def get_qualification_config(self):
        return self.config

    def get_association(self, association_id):
        return next((row for row in self.associations if row["id"] == association_id), None)

    def record_qualification_evaluation(self, **kwargs):
        self.saved_evaluations.append(kwargs)
        return {"id": kwargs["association_id"], "organization_id": ORG_A,
                "eligibility_status": kwargs["eligibility_status"], "qualifying_status": "pending"}

    def list_qualification_history(self, association_id, *, limit=50, offset=0):
        return [{"action": "evaluated", "created_at": "2026-12-16T10:00:00Z",
                 "organization_id": ORG_A, "association_id": association_id,
                 "after_state": {"eligibility_status": "eligible", "qualifying_status": "pending",
                                 "qualification_score": None, "evaluation": {"criteria": {}}}}][:limit]


class FakeAssignments:
    def __init__(self, visible=(ASSOCIATION,)):
        self.visible = visible

    def list_assignments(self, limit=1000):
        return type("Assignments", (), {"assignments": [type("Assignment", (), {"project_id": value})()
                                                              for value in self.visible[:limit]]})()


class FakeOutcomeRepository:
    def get_metrics(self, organization_id):
        assert organization_id == ORG_A
        return []


class FakeKnowledgeRetriever:
    context = None
    bound_organization_id = ORG_A

    def __init__(self, context):
        self.context = context
        self.bound_organization_id = context.organization_id

    def retrieve_relevant(self, organization_id, query, limit=5):
        assert organization_id == self.context.organization_id
        return [{"id": "approved-version-1", "document_id": "doc-1", "version_number": 2,
                 "organization_id": organization_id, "title": "Company Service Guide",
                 "content": "Our web applications use Python and React. The deadline is not specified.",
                 "is_approved": True, "is_active": True,
                 "href": "/settings/knowledge?documentId=doc-1&versionId=approved-version-1"}]


class FakeNotifications:
    bound_organization_id = ORG_A

    def __init__(self, context, rows=None):
        self.context = context
        self.bound_organization_id = context.organization_id
        self.rows = rows if rows is not None else [{
            "id": "notification-1", "organization_id": context.organization_id,
            "recipient_user_id": context.user_id, "title": "Assignment updated",
            "message": "A qualified project was assigned.", "category": "assignment",
            "created_at": "2026-12-20T08:00:00Z", "read_at": None, "link": "/assignments",
        }]

    def list_for_current_user(self, *, limit=50, offset=0, unread_only=False):
        rows = [row for row in self.rows if not unread_only or not row.get("read_at")]
        return rows[offset:offset + limit]

    def unread_count(self):
        return sum(not row.get("read_at") for row in self.rows
                   if row.get("organization_id") == self.context.organization_id
                   and row.get("recipient_user_id") == self.context.user_id)

    def mark_as_read(self, event_id):
        row = next((row for row in self.rows if row.get("id") == event_id
                    and row.get("organization_id") == self.context.organization_id
                    and row.get("recipient_user_id") == self.context.user_id), None)
        if not row or row.get("read_at"):
            return False
        row["read_at"] = "2026-12-20T00:00:00Z"
        return True

    def mark_all_as_read(self):
        marked = 0
        for row in self.rows:
            if (row.get("organization_id") == self.context.organization_id
                    and row.get("recipient_user_id") == self.context.user_id and not row.get("read_at")):
                row["read_at"] = "2026-12-20T00:00:00Z"
                marked += 1
        return marked


def build_domain(repository=None, *, context=None, assignments=None, outcome_repository=None,
                 knowledge=None, notifications=None):
    trusted = context or ctx()
    actions = AgentDomainActions(
        context=trusted,
        opportunity_repository=repository or FakeOpportunityRepository(),
        assignment_service=assignments or FakeAssignments(),
        platform_registry=build_default_platform_registry(),
        platform_outcome_repository=outcome_repository,
        knowledge_retriever=knowledge or FakeKnowledgeRetriever(trusted),
        notification_repository=notifications or FakeNotifications(trusted),
    )
    return actions


@pytest.mark.parametrize(("message", "action_id", "model"), [
    ("Search approved company documents for our Python capabilities", "knowledge.search", KnowledgeSearchInput),
    ("Show my unread notifications", "notifications.list", NotificationListInput),
])
def test_assistant_module_actions_route_and_execute_against_scoped_services(message, action_id, model):
    trusted = ctx()
    actions = build_domain(context=trusted)
    registry = build_agent_action_registry(None, domain_actions=actions)
    plan = LocalIntentRouter(registry).plan(message)
    assert plan is not None and plan.steps[0].action_id == action_id
    assert isinstance(registry.resolve(action_id).input_model.model_validate(plan.steps[0].arguments), model)
    result = AgentActionExecutor(registry, AgentActionPolicy(registry)).execute(
        action_id=action_id, arguments=plan.steps[0].arguments, context=trusted,
    )
    assert result.status == "completed"
    if action_id == "knowledge.search":
        item = result.output["items"][0]
        assert item["title"] == "Company Service Guide"
        assert item["details"]["version_number"] == 2
        assert item["details"]["source"].startswith("/settings/knowledge?")
    else:
        assert result.output["items"][0]["title"] == "Assignment updated"
        assert "1 unread" in result.output["message"]


def test_export_action_uses_existing_authorized_download_route_without_copying_project_data():
    trusted = ctx(role="employee")
    registry = build_agent_action_registry(None, domain_actions=build_domain(context=trusted))
    plan = LocalIntentRouter(registry).plan("Export React projects as Excel")
    assert plan is not None and plan.steps[0].action_id == "exports.projects"
    assert plan.steps[0].arguments == {"format": "excel", "technology": "React"}
    result = AgentActionExecutor(registry, AgentActionPolicy(registry)).execute(
        action_id="exports.projects", arguments=plan.steps[0].arguments, context=trusted,
    )
    assert result.status == "completed"
    item = result.output["items"][0]
    assert item["details"]["download_path"] == "/projects/export?format=excel&technology=React"
    assert "records" not in result.output
    assert "organization_id" not in item["details"]


def test_private_intake_match_and_link_actions_are_admin_scoped_and_explicit():
    trusted = ctx()
    repository = FakeOpportunityRepository()
    repository.canonical_matches = [PROJECT]
    repository.intakes.append({
        "id": "private-intake-reference", "organization_id": ORG_A,
        "status": "pending_review", "payload": {"title": "Private review listing", "original_url": URL},
    })
    registry = build_agent_action_registry(None, domain_actions=build_domain(repository, context=trusted))
    match_plan = LocalIntentRouter(registry).plan(
        "Find canonical matches for intake ID private-intake-reference"
    )
    assert match_plan.steps[0].action_id == "intakes.canonical_matches"
    match_result = AgentActionExecutor(registry, AgentActionPolicy(registry)).execute(
        action_id="intakes.canonical_matches", arguments=match_plan.steps[0].arguments,
        context=trusted,
    )
    assert match_result.status == "completed"
    assert match_result.output["items"][0]["id"] == CANONICAL

    link_plan = LocalIntentRouter(registry).plan(
        "Link intake ID private-intake-reference to canonical project ID " + CANONICAL
    )
    assert link_plan.steps[0].action_id == "intakes.link_existing"
    policy = AgentActionPolicy(registry, approved_domain_actions={
        "intakes.link_existing:admin_intake_link_review",
    })
    linked = AgentActionExecutor(registry, policy).execute(
        action_id="intakes.link_existing", arguments=link_plan.steps[0].arguments,
        context=trusted, approved_execution=True, idempotency_key="approved-link-request-001",
    )
    assert linked.status == "completed"
    assert linked.output["items"][0]["is_assignable"] is False
    assert repository.linked_intake == ("private-intake-reference", CANONICAL, "approved-link-request-001")

    viewer = ctx(role="viewer", user="70000000-0000-0000-0000-000000000007")
    viewer_registry = build_agent_action_registry(None, domain_actions=build_domain(repository, context=viewer))
    denied = AgentActionExecutor(viewer_registry, AgentActionPolicy(viewer_registry)).execute(
        action_id="intakes.canonical_matches",
        arguments={"intake_reference": "private-intake-reference"}, context=viewer,
    )
    assert denied.status == "denied"
    assert denied.reason_code == "role_not_authorized"


def test_assistant_private_intake_promotion_uses_admin_approval_gate_and_persisted_qualification(monkeypatch):
    monkeypatch.setenv("INTAKE_PROMOTION_ENABLED", "true")
    trusted = ctx()
    repository = FakeOpportunityRepository()
    repository.context = trusted
    repository.bound_organization_id = trusted.organization_id
    repository.intakes.append({
        "id": "private-intake-promote-1", "organization_id": ORG_A,
        "status": "pending_review", "payload": {"title": "Synthetic Truelancer project", "source_name": "Truelancer"},
    })
    promotion_calls = []
    repository.promote_automated_truelancer_intake = lambda *, intake_id, idempotency_key: (
        promotion_calls.append((intake_id, idempotency_key)) or {
            "id": "association-promoted-1", "organization_id": ORG_A,
            "title": "Synthetic Truelancer project", "eligibility_status": "eligible",
            "qualifying_status": "pending", "qualification_score": None,
        }
    )
    registry = build_agent_action_registry(None, domain_actions=build_domain(repository, context=trusted))
    plan = LocalIntentRouter(registry).plan("Promote intake ID private-intake-promote-1")
    assert plan.steps[0].action_id == "intakes.promote"
    definition = registry.resolve("intakes.promote")
    assert definition.operational_feature_gates == ("INTAKE_PROMOTION_ENABLED",)
    assert definition.domain_approvals == ("admin_intake_promotion_review",)
    assert definition.required_authorization_capability == "intakes.promote"

    policy = AgentActionPolicy(registry, feature_gates={"INTAKE_PROMOTION_ENABLED": True}, approved_domain_actions={
        "intakes.promote:admin_intake_promotion_review",
    })
    result = AgentActionExecutor(registry, policy).execute(
        action_id="intakes.promote", arguments=plan.steps[0].arguments,
        context=trusted, approved_execution=True, idempotency_key="promote-request-0001",
    )
    assert result.status == "completed"
    assert promotion_calls == [("private-intake-promote-1", "promote-request-0001")]
    item = result.output["items"][0]
    assert item["details"]["qualification_status"] == "pending"
    assert item["details"]["is_assignable"] is False

    viewer = ctx(role="viewer", user="70000000-0000-0000-0000-000000000007")
    viewer_registry = build_agent_action_registry(None, domain_actions=build_domain(repository, context=viewer))
    denied = AgentActionExecutor(viewer_registry, AgentActionPolicy(viewer_registry)).execute(
        action_id="intakes.promote", arguments={"intake_reference": "private-intake-promote-1"},
        context=viewer, approved_execution=True, idempotency_key="promote-request-viewer",
    )
    assert denied.status == "denied"
    assert promotion_calls == [("private-intake-promote-1", "promote-request-0001")]


@pytest.mark.parametrize(("message", "action_id"), [
    ("Show available discovery sources", "discovery.capabilities"),
    ("Show scraping activity today", "execution.history"),
    ("Which employees are available for assignment?", "team.availability"),
    ("How many ScraperAPI credits are remaining in our provider budget?", "automation.get_config"),
    ("Show private discovery intake", "intakes.list"),
    ("Promote intake ID private-intake-promote-1", "intakes.promote"),
    ("Show qualified leads", "opportunities.rank"),
    ("Show unassigned qualified opportunities", "assignments.unassigned"),
    ("Show communication history", "communications.history"),
    ("Show overdue follow-ups", "follow_ups.list"),
    ("Show deals in the pipeline", "deals.read"),
    ("Show proposals", "proposals.history"),
    ("Search approved company documents for services", "knowledge.search"),
    ("Show my notifications", "notifications.list"),
    ("Summarise today's business activity", "analytics.business_summary"),
    ("Show automation status", "automation.get_config"),
    ("Export projects as CSV", "exports.projects"),
])
def test_representative_module_instruction_resolves_to_registered_action(message, action_id):
    registry = build_agent_action_registry(None, domain_actions=build_domain())
    plan = LocalIntentRouter(registry).plan(message)
    assert plan is not None
    assert action_id in [step.action_id for step in plan.steps]


def test_automation_enable_and_run_bind_only_with_scoped_persistent_automation_service():
    trusted = ctx()

    class AutomationRepository:
        def get_settings(self, _organization_id): return None
        def list_organization(self, *_args, **_kwargs): return []
        def save_settings(self, *_args, **_kwargs): return None
        def rpc(self, *_args, **_kwargs): return None

    automation_actions = AgentAutomationActions(AutomationRepository(), trusted)
    registry = build_agent_action_registry(
        None, domain_actions=build_domain(context=trusted), automation_actions=automation_actions,
    )
    enable = registry.resolve("automation.enable")
    run = registry.resolve("automation.run")
    assert enable.available is True and enable.handler is not None
    assert run.available is True and run.handler is not None
    assert enable.domain_approvals == ("admin_automation_approval",)
    assert run.domain_approvals == ("admin_automation_approval",)
    assert "AGENT_AUTOMATION_WORKER_ENABLED" in run.operational_feature_gates


def test_notification_action_rejects_cross_recipient_results():
    trusted = ctx()
    notifications = FakeNotifications(trusted, [{
        "id": "foreign", "organization_id": ORG_A, "recipient_user_id": "another-user",
        "title": "Private notification", "message": "not visible", "read_at": None,
    }])
    actions = build_domain(context=trusted, notifications=notifications)
    registry = build_agent_action_registry(None, domain_actions=actions)
    result = AgentActionExecutor(registry, AgentActionPolicy(registry)).execute(
        action_id="notifications.list", arguments={"limit": 5}, context=trusted,
    )
    assert result.status == "denied"
    assert result.reason_code == "handler_authorization_denied"


def test_assistant_notification_read_actions_use_the_authenticated_recipient_scope():
    trusted = ctx(role="employee")
    notifications = FakeNotifications(trusted)
    registry = build_agent_action_registry(None, domain_actions=build_domain(context=trusted, notifications=notifications))
    plan = LocalIntentRouter(registry).plan("Mark notification ID notification-1 as read")
    assert plan.steps[0].action_id == "notifications.mark_read"
    result = AgentActionExecutor(registry, AgentActionPolicy(registry)).execute(
        action_id="notifications.mark_read", arguments=plan.steps[0].arguments,
        context=trusted, approved_execution=True, idempotency_key="mark-read-request-001",
    )
    assert result.status == "completed"
    assert result.output["items"][0]["status"] == "read"
    assert notifications.unread_count() == 0


@pytest.mark.parametrize(
    ("instruction", "action_id"),
    [
        ("Show newly discovered web development opportunities", "opportunities.search"),
        ("Find projects suitable for our company", "opportunities.rank"),
        ("Show my private discovery intake", "intakes.list"),
        ("Check whether this opportunity already exists", "opportunities.check_duplicate"),
        ("Qualify pending opportunities", "qualification.evaluate_batch"),
        ("Compare platform outcomes", "discovery.compare_outcomes"),
        ("Which platforms support automated discovery?", "discovery.capabilities"),
        ("Why is this opportunity ranked higher?", "opportunities.rank"),
        ("Show pending opportunities", "opportunities.rank"),
        ("Show rejected opportunities", "opportunities.rank"),
        ("Show qualified Python projects", "opportunities.rank"),
        ("List projects over 5000 USD budget", "opportunities.rank"),
    ],
)
def test_local_router_distinguishes_search_ranking_intake_and_capability_requests(instruction, action_id):
    actions = build_domain()
    registry = build_agent_action_registry(None, domain_actions=actions)
    plan = LocalIntentRouter(registry).plan(instruction)
    assert plan and plan.steps[0].action_id == action_id
    if action_id == "discovery.compare_outcomes":
        assert registry.resolve(action_id).available is False
    if instruction.startswith("Why is"):
        assert plan.status == PlanStatus.CLARIFICATION_REQUIRED


def test_plain_project_search_does_not_start_marketplace_discovery():
    actions = build_domain()
    registry = build_agent_action_registry(None, domain_actions=actions)
    plan = LocalIntentRouter(registry).plan("Find Python projects")
    assert plan.steps[0].action_id == "opportunities.search"
    assert registry.resolve("discovery.run").available is True


def test_agent_discovery_uses_scraperapi_and_persists_before_filters(monkeypatch):
    monkeypatch.setenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("SCRAPING_PROVIDER", "scraperapi")
    monkeypatch.setenv("SCRAPER_API_KEY", "synthetic-only-test-key")
    monkeypatch.setenv("TRUELANCER_DISCOVERY_MAX_PAGES", "3")
    monkeypatch.setenv("AUTOMATIC_INITIAL_QUALIFICATION_ENABLED", "true")
    monkeypatch.setenv("INTAKE_PROMOTION_ENABLED", "true")
    monkeypatch.setenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "true")

    matching = ExtractedProject(
        title="React business application", description="Build a React system", budget="INR 70,000",
        currency="INR", posted_date=None, deadline="2099-01-01", technologies=["React"],
        project_type="web application", source_name="Truelancer",
        original_url="https://www.truelancer.com/freelance-project/react-business-app",
        availability="open",
    )
    unrelated = ExtractedProject(
        title="Mechanical part design", description="Create a mechanical CAD component", budget=None,
        currency=None, posted_date=None, deadline=None, technologies=["CAD"],
        project_type="hardware", source_name="Truelancer",
        original_url="https://www.truelancer.com/freelance-project/mechanical-part",
        availability="closed",
    )

    class FixtureAdapter(TruelancerAdapter):
        def __init__(self):
            super().__init__()
            self.calls = []

        def discover(self, **kwargs):
            self.calls.append(kwargs)
            return DiscoveryResult(
                platform_key="truelancer", source_name="Truelancer", mode="automated",
                projects=[matching, unrelated], records_examined=2,
            )

    class PrivateIntakeRepository:
        def __init__(self):
            self.saved = []

        def get_qualification_config(self):
            return QUALIFICATION_CONFIG

        def automated_intake_exists(self, project, *, source_key):
            assert source_key == "truelancer"
            return False

        def submit_automated_intake(self, project, *, source_key):
            assert source_key == "truelancer"
            self.saved.append(project)
            return {"id": f"private-intake-{len(self.saved)}"}

    adapter = FixtureAdapter()
    platforms = PlatformRegistry()
    platforms.register(adapter)
    repository = PrivateIntakeRepository()
    actions = AgentDomainActions(context=ctx(), opportunity_repository=repository,
                                 platform_registry=platforms)
    result = actions.run_discovery(
        ctx(), DiscoveryRunInput(query="Find React projects above INR 50,000", max_pages=2,
                                 technology="React", minimum_budget=50000, budget_currency="INR"),
        idempotency_key="fixture-ai-discovery-01",
    )

    assert result["available"] is True
    assert len(adapter.calls) == 1
    assert adapter.calls[0]["provider"] == "scraperapi"
    assert adapter.calls[0]["max_pages"] == 2
    assert len(repository.saved) == 2  # irrelevant/closed listing is still privately retained
    summary = result["items"][0]
    assert summary["status"] == "success"
    assert summary["details"]["records_persistence_succeeded"] == 2
    assert summary["details"]["records_matching_filters"] == 1
    assert summary["details"]["records_expired_or_closed"] == 1
    assert summary["details"]["records_qualification_pending"] == 1
    assert summary["details"]["records_qualification_rejected"] == 1
    assert summary["details"]["records_automatically_promoted"] == 0
    assert summary["details"]["records_qualification_persistence_failed"] == 0
    assert summary["details"]["records_persistence_failed"] == 0
    assert result["items"][1]["is_assignable"] is False
    assert len(result["items"]) == 2  # summary and the one matching listing


def test_follow_up_configuration_action_requires_durable_approval_and_trusted_admin_scope():
    admin = ctx()

    class FollowUps:
        def __init__(self, context):
            self.context = context
            self.bound_organization_id = context.organization_id
            self.saved = []
            self.config = FollowUpConfig(
                project_id=CANONICAL, interval_hours=[24, 48], max_retries=2,
                updated_by=ADMIN, updated_at=datetime.now(timezone.utc),
            )

        def get_config(self, project_id):
            assert project_id == CANONICAL
            return self.config

        def update_config(self, project_id, payload, *, actor_user_id):
            assert project_id == CANONICAL
            assert actor_user_id == self.context.user_id
            assert isinstance(payload, FollowUpConfigUpdate)
            self.saved.append((project_id, payload.model_dump(exclude_unset=True), actor_user_id))
            self.config = self.config.model_copy(update={
                **payload.model_dump(exclude_unset=True),
                "updated_by": actor_user_id,
                "updated_at": datetime.now(timezone.utc),
            })
            return self.config

    service = FollowUps(admin)
    actions = AgentDomainActions(
        context=admin, opportunity_repository=FakeOpportunityRepository(),
        follow_up_service=service, platform_registry=build_default_platform_registry(),
    )
    registry = build_agent_action_registry(None, domain_actions=actions)
    definition = registry.resolve("follow_ups.update_config")
    assert definition.available is True
    assert definition.approval_execution_enabled is True
    assert definition.idempotency_required is True

    policy = AgentActionPolicy(registry)
    arguments = {"opportunity_reference": CANONICAL, "interval_days": 4, "max_retries": 5}
    unconfirmed = policy.evaluate(
        action_id=definition.action_id, context=admin, arguments=arguments, confirmed=False,
    )
    assert unconfirmed.reason_code == "explicit_confirmation_required"
    executor = AgentActionExecutor(registry, policy)
    denied = executor.execute(
        action_id=definition.action_id, arguments=arguments, context=admin,
        approved_execution=False, idempotency_key="follow-up-config-test-01",
    )
    assert denied.status == "denied"
    assert service.saved == []

    completed = executor.execute(
        action_id=definition.action_id, arguments=arguments, context=admin,
        approved_execution=True, idempotency_key="follow-up-config-test-01",
    )
    assert completed.status == "completed"
    assert service.saved == [(CANONICAL, {"interval_hours": [96, 96], "max_retries": 5}, ADMIN)]
    assert completed.output["items"][0]["details"]["external_execution_enabled"] is False

    viewer = ctx(role="viewer", user="viewer-user")
    viewer_service = FollowUps(viewer)
    viewer_actions = AgentDomainActions(
        context=viewer, opportunity_repository=FakeOpportunityRepository(),
        follow_up_service=viewer_service, platform_registry=build_default_platform_registry(),
    )
    viewer_registry = build_agent_action_registry(None, domain_actions=viewer_actions)
    viewer_result = AgentActionExecutor(
        viewer_registry, AgentActionPolicy(viewer_registry),
    ).execute(
        action_id=definition.action_id, arguments=arguments, context=viewer,
        approved_execution=True, idempotency_key="follow-up-config-viewer-01",
    )
    assert viewer_result.status == "denied"
    assert viewer_result.reason_code == "role_not_authorized"
    assert viewer_service.saved == []

    cross_org = ctx(organization=ORG_B)
    cross_org_result = executor.execute(
        action_id=definition.action_id, arguments=arguments, context=cross_org,
        approved_execution=True, idempotency_key="follow-up-config-cross-org-01",
    )
    assert cross_org_result.status == "denied"
    assert service.saved == [(CANONICAL, {"interval_hours": [96, 96], "max_retries": 5}, ADMIN)]


@pytest.mark.parametrize(
    ("instruction", "expected_status", "expected_technology", "expected_minimum"),
    [
        ("Show pending opportunities", "pending", None, None),
        ("Show rejected opportunities", "rejected", None, None),
        ("Show qualified Python projects", "approved", "Python", None),
        ("List projects over 5000 USD budget", "approved", None, 5000.0),
        ("List projects under USD 8000 budget", "approved", None, None),
    ],
)
def test_qualification_status_and_ranking_filters_are_typed(instruction, expected_status,
                                                             expected_technology, expected_minimum):
    registry = build_agent_action_registry(None, domain_actions=build_domain())
    plan = LocalIntentRouter(registry).plan(instruction)
    assert plan.steps[0].action_id == "opportunities.rank"
    assert plan.steps[0].arguments["status"] == expected_status
    assert plan.steps[0].arguments.get("technology") == expected_technology
    assert plan.steps[0].arguments.get("minimum_budget") == expected_minimum
    if expected_minimum is not None:
        assert plan.steps[0].arguments["budget_currency"] == "USD"
    if instruction == "List projects under USD 8000 budget":
        assert plan.steps[0].arguments["maximum_budget"] == 8000.0


def test_budget_range_without_currency_requests_clarification():
    registry = build_agent_action_registry(None, domain_actions=build_domain())
    plan = LocalIntentRouter(registry).plan("Show qualified projects over 5000")
    assert plan.status == PlanStatus.CLARIFICATION_REQUIRED
    assert "currency" in plan.clarification_question.lower()


def test_incomplete_private_intake_request_asks_for_title_and_url():
    registry = build_agent_action_registry(None, domain_actions=build_domain())
    plan = LocalIntentRouter(registry).plan("Add this project to private intake")
    assert plan.status == PlanStatus.CLARIFICATION_REQUIRED
    assert "title" in plan.clarification_question.lower()
    assert "url" in plan.clarification_question.lower()


def test_capability_read_is_truthful_and_outcome_comparison_does_not_fabricate_metrics():
    trusted = ctx(role="viewer", user="viewer")
    actions = build_domain(context=trusted, outcome_repository=FakeOutcomeRepository())
    registry = build_agent_action_registry(None, domain_actions=actions)
    result = AgentActionExecutor(registry, AgentActionPolicy(registry)).execute(
        action_id="discovery.capabilities", arguments={}, context=trusted,
    )
    assert result.status == "completed"
    data = ActionItemsOutput.model_validate(result.output)
    truelancer = next(row for row in data.items if row.details["platform_key"] == "truelancer")
    assert truelancer.details["automated_discovery_permitted"] is False
    assert data.outcome_reporting_available is True
    comparison = actions.compare_platform_outcomes(trusted, {})
    assert comparison["items"] == []
    assert "0 platforms" in comparison["message"]


def test_private_intake_creation_is_idempotent_scoped_and_unassignable():
    repository = FakeOpportunityRepository()
    actions = build_domain(repository)
    args = ManualIntakeSubmitInput(
        title="Synthetic Truelancer project", original_url=URL,
        description="A fictional opportunity provided for isolated agent-action tests.",
        technologies=("Python", "React"),
    )
    result = actions.submit_private_intake(ctx(), args, idempotency_key="execution-key-1")
    assert result["is_private_intake"] is True
    assert result["is_assignable"] is False
    assert result["status"] == "pending_review"
    assert repository.intakes[0]["payload"]["source_name"] == "Truelancer"
    actions.submit_private_intake(ctx(), args, idempotency_key="execution-key-2")
    assert len(repository.intakes) == 1
    with pytest.raises(PermissionError):
        actions.submit_private_intake(ctx(role="viewer", user="viewer"), args, idempotency_key="execution-key-2")


def test_private_intake_listing_does_not_leak_other_organization_rows():
    repository = FakeOpportunityRepository()
    repository.intakes = [{"organization_id": ORG_B, "payload": {"title": "Other tenant"}}]
    actions = build_domain(repository)
    with pytest.raises(PermissionError):
        actions.list_private_intakes(ctx(), IntakeListInput(limit=10))


def test_duplicate_check_includes_only_authorized_private_intake_and_canonical_matches():
    repository = FakeOpportunityRepository()
    actions = build_domain(repository)
    result = actions.check_duplicate(ctx(), DuplicateCheckInput(canonical_url=URL))
    assert result["duplicate"] is False
    repository.canonical_matches = [{"id": "public-canonical", "title": "Public project"}]
    result = actions.check_duplicate(ctx(), DuplicateCheckInput(canonical_url=URL))
    assert result["duplicate"] is True
    assert result["matches"][0]["source"] == "canonical_corpus"


def test_rank_uses_persisted_approved_scores_and_assignment_scope():
    repository = FakeOpportunityRepository()
    repository.associations[0].update(
        qualifying_status="approved", eligibility_status="eligible", qualification_score=86.5,
    )
    actions = build_domain(repository, assignments=FakeAssignments(visible=()))
    admin_result = actions.rank_qualified(ctx(), OpportunityRankInput(limit=5))
    assert admin_result["items"][0]["qualification_score"] == 86.5
    employee_context = ctx(role="employee", user="employee")
    employee_actions = build_domain(repository, context=employee_context, assignments=FakeAssignments(visible=()))
    employee_result = employee_actions.rank_qualified(employee_context, OpportunityRankInput(limit=5))
    assert employee_result["items"] == []


def test_rank_denies_viewer_and_rejects_cross_organization_associations():
    viewer = ctx(role="viewer", user="viewer")
    viewer_actions = build_domain(context=viewer)
    with pytest.raises(PermissionError):
        viewer_actions.rank_qualified(viewer, OpportunityRankInput(limit=5))

    repository = FakeOpportunityRepository()
    repository.associations.append({
        "id": "other-tenant-association", "organization_id": ORG_B,
        "canonical_project_id": CANONICAL, "qualifying_status": "approved",
        "qualification_score": 90,
    })
    with pytest.raises(PermissionError):
        build_domain(repository).rank_qualified(ctx(), OpportunityRankInput(limit=5))

    registry = build_agent_action_registry(None, domain_actions=build_domain())
    assert "viewer" not in registry.resolve("opportunities.rank").allowed_roles
    assert "viewer" not in registry.resolve("intakes.list").allowed_roles
    assert "viewer" not in registry.resolve("intakes.submit").allowed_roles


def test_rank_filters_and_explanations_use_only_saved_qualification_and_listing_evidence():
    repository = FakeOpportunityRepository()
    project = {**PROJECT, "budget": "USD 7,500", "currency": "USD"}
    repository.projects[CANONICAL] = project
    saved_decision = {
        "eligibility": {"status": "eligible", "reasons": ["Software deliverable matches a configured service."]},
        "qualification": {"status": "approved", "priority": "high", "missing_evidence": []},
    }
    repository.associations[0].update(
        qualifying_status="approved", eligibility_status="eligible", qualification_score=86.5,
        qualification_reason=__import__("json").dumps(saved_decision),
    )
    actions = build_domain(repository)
    result = actions.rank_qualified(ctx(), OpportunityRankInput(
        technology="React", service="web application", budget_currency="USD",
        minimum_budget=7000, maximum_budget=8000, priority="high", attention_only=True,
    ))
    item = ActionItemsOutput.model_validate(result).items[0]
    assert item.qualification_score == 86.5
    assert item.priority == "high"
    assert item.budget == "USD 7,500"
    assert item.needs_attention is True
    assert "persisted qualification score" in item.ranking_reason
    assert "assignment eligibility" in item.recommended_next_action
    assert item.eligibility_reasons == ("Software deliverable matches a configured service.",)


def test_rank_skips_unknown_or_incomparable_budget_without_currency_conversion():
    repository = FakeOpportunityRepository()
    repository.projects[CANONICAL] = {**PROJECT, "budget": "5000-8000", "currency": None}
    repository.associations[0].update(qualifying_status="approved", qualification_score=86.5)
    result = build_domain(repository).rank_qualified(
        ctx(), OpportunityRankInput(minimum_budget=1000, budget_currency="USD"),
    )
    assert result["items"] == []


@pytest.mark.parametrize(
    ("message", "qualifying_status", "score", "expected_title"),
    [
        ("Show pending opportunities", "pending", None, PROJECT["title"]),
        ("Show rejected opportunities", "rejected", None, PROJECT["title"]),
        ("Show qualified Python projects", "approved", 86.5, PROJECT["title"]),
        ("List projects over 5000 USD budget", "approved", 86.5, PROJECT["title"]),
    ],
)
def test_rank_requests_return_persisted_records_through_agent_runtime(
    message, qualifying_status, score, expected_title,
):
    repository = FakeOpportunityRepository()
    repository.projects[CANONICAL] = {**PROJECT, "budget": "USD 7,500", "currency": "USD"}
    repository.associations[0].update(
        qualifying_status=qualifying_status,
        eligibility_status="eligible" if qualifying_status == "approved" else "pending",
        qualification_score=score,
    )
    trusted = ctx()
    registry = build_agent_action_registry(None, domain_actions=build_domain(repository, context=trusted))
    turn = AgentRuntime(registry).handle(message=message, context=trusted)
    assert turn is not None and turn.plan.status == PlanStatus.COMPLETED
    assert turn.records
    assert turn.records[0]["title"] == expected_title
    assert turn.records[0]["status"] == qualifying_status


def test_admin_qualification_uses_current_config_and_atomic_repository_rpc_shape():
    repository = FakeOpportunityRepository()
    actions = build_domain(repository)
    result = actions.evaluate_one(ctx(), OpportunityTargetInput(opportunity_reference=ASSOCIATION),
                                  idempotency_key="request-key-qualification")
    validated = ActionItemsOutput.model_validate(result)
    assert validated.items[0].eligibility_status == "eligible"
    assert validated.items[0].qualification_status == "pending"
    assert validated.items[0].missing_evidence
    assert repository.saved_evaluations[0]["expected_config_version"] == 4
    assert repository.saved_evaluations[0]["eligibility_status"] == "eligible"
    assert repository.saved_evaluations[0]["score"] is None
    with pytest.raises(PermissionError):
        actions.evaluate_one(ctx(role="employee", user="employee"),
                             OpportunityTargetInput(opportunity_reference=ASSOCIATION),
                             idempotency_key="employee-request")


def test_missing_qualification_configuration_fails_without_persistence():
    repository = FakeOpportunityRepository()
    repository.config = {**QUALIFICATION_CONFIG, "enabled": False}
    actions = build_domain(repository)
    result = actions.evaluate_pending(ctx(), QualificationBatchInput(limit=5), idempotency_key="disabled-config")
    assert result["available"] is False
    assert "not enabled" in result["message"]
    assert repository.saved_evaluations == []


def test_pending_batch_evaluates_only_unevaluated_pending_records_and_preserves_saved_pending_history():
    repository = FakeOpportunityRepository()
    saved_pending = {
        "id": "association-saved-pending", "organization_id": ORG_A,
        "canonical_project_id": CANONICAL, "qualifying_status": "pending_review",
        "eligibility_status": "eligible", "qualification_config_version": 3,
    }
    repository.associations.append(saved_pending)
    result = build_domain(repository).evaluate_pending(
        ctx(), QualificationBatchInput(limit=5), idempotency_key="pending-discrepancy-001",
    )
    assert [item["association_id"] for item in result["items"]] == [ASSOCIATION]
    assert len(repository.saved_evaluations) == 1
    assert "1 pending record(s) already have a saved configuration version" in result["message"]
    assert saved_pending["qualifying_status"] == "pending_review"
    assert saved_pending["qualification_config_version"] == 3


def test_qualification_history_is_admin_only_and_tenant_bound():
    repository = FakeOpportunityRepository()
    actions = build_domain(repository)
    output = actions.qualification_history(ctx(), QualificationHistoryInput(opportunity_reference=ASSOCIATION))
    assert output["items"][0]["qualification_status"] == "pending"
    with pytest.raises(PermissionError):
        actions.qualification_history(ctx(role="team_manager", user="manager"),
                                      QualificationHistoryInput(opportunity_reference=ASSOCIATION))
    repository.get_association = lambda _association_id: {"id": ASSOCIATION, "organization_id": ORG_B}
    with pytest.raises(PermissionError):
        actions.qualification_history(ctx(), QualificationHistoryInput(opportunity_reference=ASSOCIATION))


def test_mutating_agent_action_cannot_execute_without_persisted_approval_boundary():
    actions = build_domain()
    registry = build_agent_action_registry(None, domain_actions=actions)
    policy = AgentActionPolicy(registry, feature_gates={"QUALIFICATION_ATOMIC_RPC_ENABLED": True})
    denied = AgentActionExecutor(registry, policy).execute(
        action_id="qualification.evaluate",
        arguments={"opportunity_reference": ASSOCIATION},
        context=ctx(),
        idempotency_key="direct-call-key",
    )
    assert denied.status == "denied"
    assert denied.reason_code in {"persistent_approval_required", "explicit_confirmation_required"}


def test_qualification_action_runs_only_after_durable_policy_approval_and_requester_resume():
    class ApprovalLedger:
        def __init__(self):
            self.row = None
            self.calls = []

        def get_policy(self, organization_id, action_id):
            assert organization_id == ORG_A and action_id == "qualification.evaluate"
            return {"enabled": True, "execution_mode": "approval_required",
                    "allowed_roles": ["admin"], "approver_roles": ["admin"], "version": 3}

        def rpc(self, name, payload):
            self.calls.append((name, payload))
            if name == "create_agent_action_execution":
                self.row = {"id": "execution-qualification-1", "organization_id": ORG_A,
                    "actor_user_id": ADMIN, "action_id": "qualification.evaluate",
                    "action_category": "workflow_execution", "execution_mode": "approval_required",
                    "policy_version": 3, "idempotency_key": payload["p_idempotency_key"],
                    "arguments": payload["p_arguments"], "status": "awaiting_approval", "result": None}
            elif name == "claim_agent_action_execution":
                assert payload["p_actor_id"] == ADMIN
                assert self.row["status"] == "queued"
                self.row.update(status="running", lease_token=payload["p_lease_token"], attempts=1)
            elif name == "finish_agent_action_execution":
                self.row.update(status=payload["p_status"], result=payload["p_result"])
            else:
                raise AssertionError(name)
            return dict(self.row)

    trusted = ctx()
    opportunity_repository = FakeOpportunityRepository()
    actions = build_domain(opportunity_repository, context=trusted)
    registry = build_agent_action_registry(None, domain_actions=actions)
    policy = AgentActionPolicy(registry, feature_gates={"QUALIFICATION_ATOMIC_RPC_ENABLED": True})
    executor = AgentActionExecutor(registry, policy)
    ledger = ApprovalLedger()
    coordinator = AgentExecutionCoordinator(ledger, registry, policy, executor)
    plan = LocalIntentRouter(registry).plan(f"Evaluate opportunity reference {ASSOCIATION}")
    assert plan.steps[0].action_id == "qualification.evaluate"
    request = coordinator.execute_step(
        plan=plan, step=plan.steps[0], context=trusted, idempotency_key="qualification-approval-001",
    )
    assert request.plan.status == PlanStatus.APPROVAL_REQUIRED
    assert ledger.row["status"] == "awaiting_approval"
    assert opportunity_repository.saved_evaluations == []

    # Simulate only the persisted ledger transition made by the authorized
    # approval RPC. The handler still runs with the original requester's context.
    ledger.row["status"] = "queued"
    resumed = coordinator.run_queued(
        context=trusted, execution=dict(ledger.row), plan=plan, step=plan.steps[0],
    )
    assert resumed.plan.status == PlanStatus.COMPLETED
    assert ledger.row["status"] == "completed"
    assert len(opportunity_repository.saved_evaluations) == 1
    assert opportunity_repository.saved_evaluations[0]["expected_config_version"] == 4
    assert [name for name, _ in ledger.calls] == [
        "create_agent_action_execution", "claim_agent_action_execution", "finish_agent_action_execution",
    ]
