from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.src.agent.automation import (
    AgentAutomationWorker,
    AutomationJobInput,
    AutomationRepository,
    AutomationSettingsInput,
)
from backend.src.agent.automation_actions import AgentAutomationActions
from backend.src.agent.registry import AutomationChangeInput, AutomationHistoryInput, AutomationScheduleInput
from backend.src.business_ops.context import TrustedBusinessContext


class _Response:
    def __init__(self, data):
        self.data = data
        self.error = None


class _Query:
    def __init__(self, data):
        self.data = data
    def execute(self):
        return _Response(self.data)


class _Client:
    def __init__(self, data=None):
        self.data = data or {}
        self.calls = []
    def rpc(self, name, payload):
        self.calls.append((name, payload))
        return _Query(self.data.get(name))
    def table(self, name):
        return _Table(self.data.get(name, []))


class _Table:
    def __init__(self, data):
        self.data = data
    def select(self, *_args): return self
    def eq(self, *_args): return self
    def order(self, *_args, **_kwargs): return self
    def limit(self, *_args): return self
    def lte(self, *_args): return self
    def execute(self): return _Response(self.data)


def test_automation_settings_are_typed_and_reject_extra_identity_fields():
    request = AutomationSettingsInput(
        expected_version=0, enabled=False, daily_execution_budget=0,
        max_concurrent_runs=1, timezone_name="Asia/Kolkata", idempotency_key="settings-idem-0001",
    )
    assert request.enabled is False
    with pytest.raises(ValueError):
        AutomationSettingsInput.model_validate({**request.model_dump(), "organization_id": "attacker"})
    with pytest.raises(ValueError):
        AutomationSettingsInput.model_validate({**request.model_dump(), "daily_execution_budget": 1001})
    with pytest.raises(ValueError):
        AutomationSettingsInput.model_validate({**request.model_dump(), "quiet_hours": {"enabled": True, "start": "not-a-time", "end": "08:00"}})


def test_automation_job_rejects_unbounded_or_incomplete_inputs():
    request = AutomationJobInput(
        job_key="daily-report", name="Daily report", trigger_type="schedule",
        schedule_config={"frequency": "daily", "time_of_day": "09:00"},
        workflow_template="business-report", workflow_instruction="Prepare an internal activity summary.",
        delegated_user_id="trusted-resolved-id", enabled=False, idempotency_key="job-idem-0001",
    )
    assert request.enabled is False
    with pytest.raises(ValueError):
        AutomationJobInput.model_validate({**request.model_dump(), "actor_id": "model-supplied"})
    with pytest.raises(ValueError):
        AutomationJobInput.model_validate({**request.model_dump(), "retry_limit": 9})
    assert request.execution_timeout_seconds == 270
    assert AutomationJobInput.model_validate({
        **request.model_dump(), "execution_timeout_seconds": 270,
    }).execution_timeout_seconds == 270
    with pytest.raises(ValueError):
        AutomationJobInput.model_validate({**request.model_dump(), "execution_timeout_seconds": 271})


def test_one_time_schedule_requires_a_timezone_aware_timestamp():
    valid = AutomationScheduleInput(
        workflow_template="business-report", frequency="once",
        run_at=datetime.fromisoformat("2030-01-02T09:00:00+05:30"),
    )
    assert valid.run_at.utcoffset().total_seconds() == 19800
    with pytest.raises(ValueError, match="timezone-aware"):
        AutomationScheduleInput(
            workflow_template="business-report", frequency="once",
            run_at=datetime.fromisoformat("2030-01-02T09:00:00"),
        )


def test_repository_sends_only_trusted_tenant_and_actor_arguments():
    client = _Client({"save_agent_automation_organization_settings": {"version": 1}})
    repo = AutomationRepository(client)
    request = AutomationSettingsInput(
        expected_version=0, enabled=False, daily_execution_budget=0,
        max_concurrent_runs=1, timezone_name="UTC", idempotency_key="settings-idem-0002",
    )
    result = repo.save_settings("org-from-context", "actor-from-context", request)
    assert result == {"version": 1}
    name, payload = client.calls[0]
    assert name == "save_agent_automation_organization_settings"
    assert payload["p_organization_id"] == "org-from-context"
    assert payload["p_actor_id"] == "actor-from-context"
    assert "organization_id" not in payload and "actor_id" not in payload


def test_completed_workflow_publishes_durable_outbox_and_actual_recipient_summary(monkeypatch):
    monkeypatch.setenv("INTERNAL_NOTIFICATION_EMAIL_ENABLED", "false")
    monkeypatch.setenv("EXTERNAL_EMAIL_DISPATCH_ENABLED", "false")
    class FilterTable:
        def __init__(self, client, name):
            self.client, self.name, self.filters = client, name, []
        def select(self, *_args, **_kwargs): return self
        def eq(self, column, value): self.filters.append((column, value)); return self
        def limit(self, *_args): return self
        def execute(self):
            rows = self.client.tables.get(self.name, [])
            for column, value in self.filters:
                rows = [row for row in rows if row.get(column) == value]
            return _Response(rows)

    class CompletionClient:
        def __init__(self):
            self.calls = []
            self.tables = {
                "agent_workflows": [{
                    "id": "workflow-1", "organization_id": "org-1",
                    "requester_user_id": "actor-1", "status": "completed",
                }],
                "agent_workflow_steps": [
                    {"organization_id": "org-1", "workflow_id": "workflow-1", "status": "completed"},
                    {"organization_id": "org-1", "workflow_id": "workflow-1", "status": "skipped"},
                ],
            }
        def rpc(self, name, payload):
            self.calls.append((name, payload))
            result = "event-id" if name == "create_business_notification" else True
            return _Query(result)
        def table(self, name): return FilterTable(self, name)

    client = CompletionClient()
    repository = AutomationRepository(client)
    context = TrustedBusinessContext(
        user_id="actor-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(),
    )

    repository.publish_workflow_completed(context, "workflow-1")

    assert client.calls[0][0] == "emit_agent_automation_event"
    assert client.calls[0][1]["p_organization_id"] == "org-1"
    summary_call = next(item for item in client.calls if item[0] == "create_business_notification")
    assert summary_call[1]["p_recipient_ids"] == ["actor-1"]
    assert summary_call[1]["p_category"] == "workflow_summary"
    assert "1 step(s) completed, 1 skipped, and 0 failed" in summary_call[1]["p_payload"]["message"]


def test_workflow_summary_is_not_sent_for_cross_tenant_or_noncompleted_rows():
    class FilterTable:
        def __init__(self, data): self.data = data
        def select(self, *_args, **_kwargs): return self
        def eq(self, *_args): return self
        def limit(self, *_args): return self
        def execute(self): return _Response(self.data)

    class CompletionClient:
        def __init__(self): self.calls = []
        def rpc(self, name, payload): self.calls.append((name, payload)); return _Query(True)
        def table(self, name):
            return FilterTable([{
                "id": "workflow-1", "organization_id": "org-other",
                "requester_user_id": "actor-1", "status": "completed",
            }]) if name == "agent_workflows" else FilterTable([])

    client = CompletionClient()
    context = TrustedBusinessContext(
        user_id="actor-1", organization_id="org-1", membership_id="membership-1",
        role="admin", team_ids=frozenset(),
    )
    AutomationRepository(client).publish_workflow_completed(context, "workflow-1")
    assert [name for name, _ in client.calls] == ["emit_agent_automation_event"]


def test_worker_fails_closed_without_process_opt_in(monkeypatch):
    class Repo:
        def get_global_state(self):
            raise AssertionError("database must not be queried when disabled")
    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "false")
    worker = AgentAutomationWorker(Repo(), lambda *_: None)
    assert worker.tick() == {"status": "disabled", "queued": 0, "processed": 0}


def test_worker_does_not_process_when_global_gate_is_closed(monkeypatch):
    class Repo:
        def get_global_state(self): return {"engine_enabled": False, "emergency_stopped": False}
        def list_pending_events(self, *_): raise AssertionError("events must not be materialized")
    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")
    worker = AgentAutomationWorker(Repo(), lambda *_: None)
    result = worker.tick()
    assert result["status"] == "global_gate_closed"
    assert result["processed"] == 0


@pytest.mark.parametrize(("now", "quiet", "expected"), [
    (datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc), {"enabled": True, "start": "22:00", "end": "06:00"}, True),
    (datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc), {"enabled": True, "start": "22:00", "end": "06:00"}, False),
    (datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc), {"enabled": True, "start": "09:00", "end": "17:00"}, True),
    (datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc), {"enabled": True, "start": "09:00", "end": "17:00"}, False),
])
def test_quiet_hours_use_organization_local_time(now, quiet, expected):
    assert AgentAutomationWorker._quiet_hours_active(
        {"quiet_hours": quiet, "timezone_name": "Asia/Kolkata"}, now
    ) is expected


def test_worker_holds_pending_events_schedules_and_runs_during_quiet_hours(monkeypatch):
    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")

    class Repo:
        def __init__(self): self.rpc_calls = []; self.settings_reads = []
        def get_global_state(self): return {"engine_enabled": True, "emergency_stopped": False}
        def list_pending_events(self, *_): return [{"id": "event-1", "organization_id": "org-1"}]
        def list_due_jobs(self, *_): return [{"id": "job-1", "organization_id": "org-1"}]
        def list_runnable_runs(self, *_): return [{"id": "run-1", "organization_id": "org-1"}]
        def get_settings(self, org):
            self.settings_reads.append(org)
            return {"enabled": True, "paused": False, "emergency_stopped": False,
                    "timezone_name": "Asia/Kolkata",
                    "quiet_hours": {"enabled": True, "start": "22:00", "end": "06:00"}}
        def rpc_scalar(self, *_): self.rpc_calls.append("materialize")
        def rpc(self, name, payload): self.rpc_calls.append(name)

    repo = Repo()
    builder_calls = []
    now = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)  # 23:30 in Asia/Kolkata
    worker = AgentAutomationWorker(repo, lambda *args: builder_calls.append(args), now=lambda: now)
    result = worker.tick()
    assert result == {"status": "active", "queued": 0, "processed": 0}
    assert repo.rpc_calls == []
    assert builder_calls == []
    assert repo.settings_reads == ["org-1", "org-1", "org-1"]


def test_worker_defers_failed_event_materialization_without_losing_event_or_blocking_tick(monkeypatch):
    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")

    class Repo:
        def __init__(self):
            self.materialization_attempts = 0
            self.event = {"id": "event-pending", "organization_id": "org-1", "status": "pending"}

        def get_global_state(self):
            return {"engine_enabled": True, "emergency_stopped": False}

        def list_pending_events(self, _limit):
            return [self.event] if self.event["status"] == "pending" else []

        def get_settings(self, organization_id):
            assert organization_id == "org-1"
            return {"enabled": True, "paused": False, "emergency_stopped": False,
                    "daily_execution_budget": 10, "quiet_hours": {"enabled": False}}

        def rpc_scalar(self, name, _payload):
            assert name == "materialize_agent_automation_event"
            self.materialization_attempts += 1
            raise RuntimeError("private database detail must not escape")

        def list_due_jobs(self, *_args):
            return []

        def list_runnable_runs(self, *_args):
            return []

    repo = Repo()
    worker = AgentAutomationWorker(repo, lambda *_args: None)
    result = worker.tick()
    assert result == {"status": "active", "queued": 0, "processed": 0}
    assert repo.materialization_attempts == 1
    assert repo.event["status"] == "pending"


def test_automation_schedule_handler_persists_disabled_job_from_trusted_admin():
    class Repo:
        def __init__(self): self.saved = None
        def get_settings(self, org):
            assert org == "org-1"
            return {"version": 3, "timezone_name": "Asia/Kolkata"}
        def save_job(self, org, actor, payload):
            self.saved = (org, actor, payload)
            return {"name": payload.name, "state": "configured", "enabled": False}

    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")
    repo = Repo()
    action = AgentAutomationActions(repo, context)
    output = action.schedule_workflow(context, AutomationScheduleInput(
        workflow_template="business-report", frequency="daily", time_of_day="09:00"),
        idempotency_key="agent-schedule-idem-01")
    org, actor, saved = repo.saved
    assert (org, actor) == ("org-1", "admin-1")
    assert saved.enabled is False
    assert saved.schedule_config["frequency"] == "daily"
    assert "disabled" in output["message"]


def test_one_time_schedule_handler_persists_resolved_organization_timezone():
    class Repo:
        def __init__(self): self.saved = None
        def get_settings(self, _org): return {"version": 1, "timezone_name": "Asia/Kolkata"}
        def save_job(self, org, actor, payload):
            self.saved = (org, actor, payload)
            return {"id": "job-once", "name": payload.name, "state": "configured", "enabled": False}

    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")
    repo = Repo()
    action = AgentAutomationActions(repo, context)
    run_at = datetime.fromisoformat("2030-01-02T09:00:00+05:30")
    action.schedule_workflow(context, AutomationScheduleInput(
        workflow_template="business-report", frequency="once", run_at=run_at,
    ), idempotency_key="agent-schedule-once-01")
    saved = repo.saved[2]
    assert saved.enabled is False
    assert saved.schedule_config == {
        "frequency": "once", "timezone": "Asia/Kolkata", "run_at": run_at.isoformat(),
    }


def test_assistant_enable_uses_versioned_organization_policy_without_opening_worker_gate(monkeypatch):
    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")

    class Repo:
        def __init__(self): self.saved = None
        def get_settings(self, organization_id):
            assert organization_id == context.organization_id
            return {"version": 2, "enabled": False, "paused": False, "emergency_stopped": False,
                    "daily_execution_budget": 3, "max_concurrent_runs": 1,
                    "provider_request_budget": 1, "timezone_name": "Asia/Kolkata", "quiet_hours": {}}
        def save_settings(self, organization_id, actor_id, payload):
            self.saved = (organization_id, actor_id, payload)
            return {"version": 3}

    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "false")
    repository = Repo()
    output = AgentAutomationActions(repository, context).change_state(
        context, AutomationChangeInput(scope="organization"),
        idempotency_key="agent-enable-organization-01", operation="enable",
    )
    org_id, actor_id, saved = repository.saved
    assert (org_id, actor_id) == (context.organization_id, context.user_id)
    assert saved.expected_version == 2 and saved.enabled is True and saved.paused is False
    assert output["items"][0]["status"] == "enabled"
    assert output["items"][0]["details"]["worker_enabled"] is False


def test_assistant_run_queues_exact_saved_workflow_only_when_worker_and_persistence_are_enabled(monkeypatch):
    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")

    class Repo:
        def __init__(self): self.rpc_calls = []
        def list_organization(self, table, organization_id, *, limit=50):
            assert table == "agent_automation_jobs" and organization_id == context.organization_id
            return [{"id": "job-1", "job_key": "daily-report", "name": "Daily report",
                     "workflow_template": "business-report", "created_by": context.user_id,
                     "enabled": True, "state": "enabled"}]
        def rpc(self, name, payload):
            self.rpc_calls.append((name, payload))
            return {"id": "run-1", "status": "queued"}

    repository = Repo()
    actions = AgentAutomationActions(repository, context)
    arguments = AutomationChangeInput(scope="job", job_key="daily-report")
    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "false")
    blocked = actions.run_saved_workflow(context, arguments, idempotency_key="agent-run-workflow-001")
    assert blocked["available"] is False
    assert repository.rpc_calls == []

    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")
    queued = actions.run_saved_workflow(context, arguments, idempotency_key="agent-run-workflow-001")
    assert queued["items"][0]["status"] == "queued"
    assert queued["items"][0]["details"]["run_id"] == "run-1"
    assert repository.rpc_calls == [("enqueue_manual_agent_automation_job", {
        "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
        "p_job_id": "job-1", "p_idempotency_key": "agent-run-workflow-001",
    })]


def test_assistant_run_refuses_ambiguous_workflow_and_non_admin_context(monkeypatch):
    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")

    class Repo:
        def __init__(self): self.calls = []
        def list_organization(self, *_args, **_kwargs):
            return [
                {"id": "job-1", "job_key": "report-a", "workflow_template": "business-report", "enabled": True, "state": "enabled"},
                {"id": "job-2", "job_key": "report-b", "workflow_template": "business-report", "enabled": True, "state": "enabled"},
            ]
        def rpc(self, *args): self.calls.append(args); return {"id": "run-1"}

    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")
    repository = Repo()
    actions = AgentAutomationActions(repository, context)
    ambiguous = actions.run_saved_workflow(
        context, AutomationChangeInput(scope="job", workflow_template="business-report"),
        idempotency_key="agent-run-ambiguous-001",
    )
    assert ambiguous["available"] is False and not repository.calls
    with pytest.raises(PermissionError):
        actions.run_saved_workflow(
            SimpleNamespace(organization_id="org-1", user_id="employee-1", role="employee"),
            AutomationChangeInput(scope="job", job_id="job-1"),
            idempotency_key="agent-run-employee-01",
        )


def test_assistant_execution_history_includes_discovery_outcomes_without_actor_or_listing_payloads():
    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")

    class Repo:
        def list_organization(self, table, organization_id, *, limit=50):
            assert organization_id == "org-1"
            if table == "agent_action_executions":
                return [{
                    "id": "execution-1", "organization_id": "org-1", "actor_user_id": "private-user",
                    "action_id": "discovery.run", "status": "completed", "created_at": "2026-12-20T03:00:00Z",
                    "result": {"items": [{"title": "Truelancer discovery run", "details": {
                        "records_examined": 15, "records_persistence_succeeded": 14,
                        "provider_requests_reserved": 1, "client_email": "private@example.test",
                    }}]},
                }]
            return []

    output = AgentAutomationActions(Repo(), context).execution_history(
        context, AutomationHistoryInput(period="all", limit=20),
    )
    assert "1 assistant action execution" in output["message"]
    discovery = next(item for item in output["items"] if item["category"] == "assistant execution")
    assert discovery["details"]["platform"] == "Truelancer"
    assert discovery["details"]["counts"] == {
        "records_examined": 15, "records_persistence_succeeded": 14,
    }
    assert discovery["details"]["provider_requests_reserved"] == 1
    assert "actor_user_id" not in discovery["details"]
    assert "client_email" not in str(discovery["details"])


def test_automation_configuration_reports_provider_budget_usage_only_when_verified(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER_BUDGET_LEDGER_ENABLED", "true")
    context = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")

    class Repo:
        def get_settings(self, _organization_id):
            return {"version": 2, "enabled": False, "paused": False,
                    "provider_request_budget": 8, "timezone_name": "Asia/Kolkata"}
        def list_organization(self, *_args, **_kwargs): return []
        def provider_requests_reserved(self, organization_id, usage_date):
            assert organization_id == "org-1"
            assert usage_date
            return 3

    output = AgentAutomationActions(Repo(), context).get_configuration(context, None)
    details = output["items"][0]["details"]
    assert details["provider_request_budget"] == 8
    assert details["provider_requests_reserved_today"] == 3
    assert details["provider_budget_usage_status"] == "available"


def test_due_one_time_schedule_is_enqueued_once_without_requiring_recurrence(monkeypatch):
    from backend.src.agent.automation import AgentAutomationWorker

    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")
    now = datetime.fromisoformat("2026-12-19T10:00:00+05:30")

    class Repo:
        def __init__(self): self.enqueue = None
        def get_global_state(self): return {"engine_enabled": True, "emergency_stopped": False}
        def list_pending_events(self, _limit): return []
        def list_due_jobs(self, *_):
            return [{"id": "job-once", "organization_id": "org-1", "created_by": "admin-1",
                     "version": 1, "schedule_config": {"frequency": "once",
                         "run_at": "2026-12-19T09:00:00+05:30"}}]
        def get_settings(self, _org):
            return {"enabled": True, "paused": False, "emergency_stopped": False,
                    "daily_execution_budget": 10, "timezone_name": "Asia/Kolkata",
                    "quiet_hours": {"enabled": False}}
        def rpc(self, name, payload):
            if name == "enqueue_due_agent_automation_job": self.enqueue = payload
            return {"id": "run-1"}
        def list_runnable_runs(self, *_): return []

    repo = Repo()
    worker = AgentAutomationWorker(repo, lambda *_: None, now=lambda: now)
    result = worker.tick()
    assert repo.enqueue is not None
    assert result["queued"] == 1
    assert repo.enqueue["p_job_id"] == "job-once"
    assert datetime.fromisoformat(repo.enqueue["p_next_run_at"]) > datetime.fromisoformat(repo.enqueue["p_now"])


def test_terminal_one_time_run_disables_its_saved_job_after_persisted_completion():
    class Repo:
        def __init__(self): self.calls = []
        def rpc(self, name, payload):
            self.calls.append((name, payload))
            if name == "finish_agent_automation_run":
                return {"id": "run-1", "job_id": "job-once", "status": "completed"}
            return {"id": "job-once", "enabled": False}
        def get_job(self, _org, _job):
            return {"id": "job-once", "created_by": "admin-1", "version": 3, "enabled": True,
                    "schedule_config": {"frequency": "once"}}
        def get_run(self, *_): raise AssertionError("finish RPC returned the persisted run")

    repo = Repo()
    worker = AgentAutomationWorker(repo, lambda *_: None)
    assert worker._finish("org-1", "run-1", "lease-1", "completed", "workflow-1", {}, None)
    assert [name for name, _ in repo.calls] == [
        "finish_agent_automation_run", "set_agent_automation_job_state",
    ]
    assert repo.calls[1][1]["p_operation"] == "disable"
    assert repo.calls[1][1]["p_actor_id"] == "admin-1"


def test_automation_mutations_reject_non_admin_and_pause_uses_scoped_settings():
    class Repo:
        def __init__(self): self.saved = None
        def get_settings(self, org):
            assert org == "org-1"
            return {"version": 2, "enabled": True, "paused": False,
                    "emergency_stopped": False, "daily_execution_budget": 4,
                    "max_concurrent_runs": 1, "timezone_name": "UTC", "quiet_hours": {}}
        def save_settings(self, org, actor, payload):
            self.saved = (org, actor, payload)
            return {"version": 3, "paused": payload.paused}

    admin = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")
    repo = Repo()
    action = AgentAutomationActions(repo, admin)
    result = action.change_state(admin, AutomationChangeInput(scope="organization"),
                                  idempotency_key="agent-pause-idem-01", operation="pause")
    assert repo.saved[0:2] == ("org-1", "admin-1")
    assert repo.saved[2].paused is True
    assert "paused" in result["message"]
    viewer = SimpleNamespace(organization_id="org-1", user_id="viewer-1", role="viewer")
    with pytest.raises(PermissionError):
        action.change_state(viewer, AutomationChangeInput(scope="organization"),
                            idempotency_key="agent-pause-idem-02", operation="pause")


def test_automation_updates_preserve_provider_budget_and_allow_explicit_admin_change():
    class Repo:
        def __init__(self):
            self.saved = []
        def get_settings(self, _org):
            return {"version": 4, "enabled": False, "paused": False,
                    "emergency_stopped": False, "daily_execution_budget": 8,
                    "max_concurrent_runs": 2, "provider_request_budget": 17,
                    "timezone_name": "Asia/Kolkata", "quiet_hours": {"enabled": False}}
        def save_settings(self, org, actor, payload):
            self.saved.append((org, actor, payload))
            return {"version": payload.expected_version + 1,
                    "provider_request_budget": payload.provider_request_budget}

    admin = SimpleNamespace(organization_id="org-1", user_id="admin-1", role="admin")
    repo = Repo()
    action = AgentAutomationActions(repo, admin)
    action.change_state(admin, AutomationChangeInput(scope="organization"),
                        idempotency_key="preserve-budget-pause-01", operation="pause")
    assert repo.saved[-1][2].provider_request_budget == 17

    result = action.propose_configuration(
        admin, AutomationChangeInput(provider_request_budget=22),
        idempotency_key="set-provider-budget-0001",
    )
    assert repo.saved[-1][2].provider_request_budget == 22
    assert "saved" in result["items"][0]["status"]
    with pytest.raises(ValueError):
        AutomationChangeInput(provider_request_budget=1001)


@pytest.mark.parametrize("authorized,expected,stored_template,workflow_created", [
    (True, "completed", "business-report", True),
    (False, "paused", "business-report", True),
    (True, "failed", "deal-review", False),
])
def test_worker_runs_existing_persistent_coordinator_and_revalidates_gate(
    authorized, expected, stored_template, workflow_created, monkeypatch,
):
    monkeypatch.setenv("AGENT_AUTOMATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("AGENT_ACTION_PERSISTENCE_ENABLED", "true")
    monkeypatch.setenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "true")

    class Repo:
        def __init__(self): self.calls = []
        def get_job(self, org, job):
            assert org == "organization-1" and job == "job-1"
            return {"id": job, "organization_id": org, "delegated_user_id": "employee-1",
                    "workflow_instruction": "Summarize pending opportunities.",
                    "workflow_template": stored_template,
                    "execution_timeout_seconds": 12}
        def rpc(self, name, payload):
            self.calls.append((name, payload))
            if name == "claim_agent_automation_run":
                return {"id": "run-1", "workflow_id": None}
            return {"id": "run-1"}
        def rpc_scalar(self, name, payload):
            assert name == "agent_automation_run_authorized"
            return authorized

    class Planner:
        def preview(self, instruction, context, policy, repository, *, selected_template_id=None):
            assert selected_template_id == stored_template
            assert instruction == "Summarize pending opportunities."
            return SimpleNamespace(can_start=True, template_id="business-report", timeout_seconds=30,
                model_copy=lambda *, update: SimpleNamespace(can_start=True, template_id="business-report", **update))

    class Coordinator:
        action_coordinator = SimpleNamespace(repository="workflow-repository")
        def __init__(self): self.created = False; self.suppressed_event = None; self.created_plan = None
        def create(self, **kwargs):
            self.created = True
            self.created_plan = kwargs["plan"]
            return {"id": "workflow-1"}
        def run(self, *, context, workflow_id, execution_guard, publish_completion_event):
            assert context.user_id == "employee-1"
            assert workflow_id == "workflow-1"
            self.suppressed_event = publish_completion_event
            if not execution_guard():
                return {"workflow": {"status": "paused"}, "steps": []}
            return {"workflow": {"status": "completed"}, "steps": [{"status": "completed"}]}

    coordinator = Coordinator()
    context = SimpleNamespace(organization_id="organization-1", user_id="employee-1")
    runtime = SimpleNamespace(workflow_coordinator=coordinator, workflow_planner=Planner(), policy="policy")
    chat = SimpleNamespace(_context=context, _agent_runtime=runtime)
    repo = Repo()
    worker = AgentAutomationWorker(repo, lambda user, org: chat)
    run = {"id": "run-1", "job_id": "job-1", "organization_id": "organization-1"}
    assert worker._process_run(run, datetime.now(timezone.utc)) is True
    claim = [payload for name, payload in repo.calls if name == "claim_agent_automation_run"][-1]
    assert claim["p_lease_seconds"] == 300
    finish = [payload for name, payload in repo.calls if name == "finish_agent_automation_run"][-1]
    assert finish["p_status"] == expected
    if workflow_created:
        assert finish["p_workflow_id"] == "workflow-1"
        assert coordinator.suppressed_event is False
        assert coordinator.created_plan.timeout_seconds == 12
        assert any(name == "link_agent_automation_workflow" for name, _ in repo.calls)
    else:
        assert finish["p_workflow_id"] is None
        assert finish["p_error_code"] == "automation_template_mismatch"
        assert finish["p_result_summary"] == {}
        assert coordinator.created is False


def test_worker_fails_closed_when_provider_budget_reservation_was_already_used(monkeypatch):
    monkeypatch.setenv("AGENT_PROVIDER_BUDGET_LEDGER_ENABLED", "true")

    class Repo:
        def __init__(self):
            self.calls = []

        def get_job(self, org, job):
            return {
                "id": job, "organization_id": org, "delegated_user_id": "employee-1",
                "workflow_template": "truelancer-discovery", "retry_limit": 0,
                "schedule_config": {"discovery_max_pages": 1},
            }

        def rpc(self, name, payload):
            self.calls.append((name, payload))
            if name == "claim_agent_automation_run":
                return {"id": payload["p_run_id"], "lease_token": payload["p_lease_token"],
                        "workflow_id": None}
            if name == "finish_agent_automation_run":
                return {"status": "failed"}
            raise AssertionError(f"unexpected RPC {name}")

        def reserve_provider_requests(self, *args):
            return {"reserved": False, "reason": "provider_budget_already_reserved"}

    repo = Repo()
    worker = AgentAutomationWorker(repo, lambda *_args: pytest.fail("reserved request must not be replayed"))
    assert worker._process_run(
        {"id": "run-1", "job_id": "job-1", "organization_id": "org-1"},
        datetime.now(timezone.utc),
    ) is True
    finish = [payload for name, payload in repo.calls if name == "finish_agent_automation_run"]
    assert len(finish) == 1
    assert finish[0]["p_error_code"] == "provider_request_already_reserved"


def test_explicit_saved_workflow_template_selection():
    from backend.src.agent.workflows import WorkflowPlanner

    planner = SimpleNamespace(
        intent_router=SimpleNamespace(
            discovery_arguments=lambda instruction: {"max_pages": 1},
            _rank_arguments=lambda instruction: {},
        )
    )

    templates = {
        "business-report",
        "deal-review",
        "discovery-qualification-prioritization",
        "follow-up-review",
        "proposal-pricing-review",
        "qualification-assignment-outreach",
        "reply-follow-up",
        "truelancer-discovery",
    }

    for template in templates:
        result = WorkflowPlanner._template(
            planner,
            "Prepare the requested workflow.",
            selected_template_id=template,
        )
        assert result[0] == template

    assert WorkflowPlanner._template(
        planner, "Prepare a daily business activity summary."
    )[0] == "business-report"

    assert WorkflowPlanner._template(
        planner, "Prepare a daily summary.",
        selected_template_id="unknown-template",
    ) is None
