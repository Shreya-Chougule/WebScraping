"""Durable, fail-closed automation controls and worker for approved agent workflows.

The worker is deliberately opt-in and runs only through APScheduler when both
the process feature gate and the persisted global/organization/job gates are
open. Workflow steps still execute through the existing action ledger.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, time, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..scheduler import calculate_next_run_time
from .persistence import AgentExecutionRepository, AgentPersistenceError, _one, _result_data

logger = logging.getLogger(__name__)

SUPPORTED_AUTOMATION_WORKFLOW_TEMPLATES = frozenset({
    "business-report", "deal-review", "discovery-qualification-prioritization", "truelancer-discovery",
    "qualification-assignment-outreach", "reply-follow-up", "proposal-pricing-review",
    "follow-up-review",
})


class AutomationSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0)
    enabled: bool = False
    paused: bool = False
    emergency_stopped: bool = False
    daily_execution_budget: int = Field(default=0, ge=0, le=1000)
    max_concurrent_runs: int = Field(default=1, ge=1, le=10)
    provider_request_budget: int = Field(default=0, ge=0, le=1000)
    timezone_name: str = Field(default="Asia/Kolkata", min_length=1, max_length=100)
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=8, max_length=200)

    @field_validator("quiet_hours")
    @classmethod
    def _validate_quiet_hours(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict) or set(value) - {"enabled", "start", "end"}:
            raise ValueError("Quiet hours must contain only enabled, start, and end.")
        if not value:
            return value
        if not isinstance(value.get("enabled", False), bool):
            raise ValueError("Quiet-hours enabled must be a boolean.")
        if value.get("enabled"):
            for key in ("start", "end"):
                raw = value.get(key)
                if not isinstance(raw, str):
                    raise ValueError("Enabled quiet hours require start and end times.")
                try:
                    time.fromisoformat(raw)
                except ValueError as exc:
                    raise ValueError("Quiet hours must use valid local HH:MM times.") from exc
                if len(raw) != 5:
                    raise ValueError("Quiet hours must use HH:MM format.")
        return value


class AutomationJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(default=0, ge=0)
    job_id: str | None = None
    job_key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,79}$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    trigger_type: str = Field(pattern=r"^(schedule|event)$")
    event_type: str | None = None
    schedule_config: dict[str, Any] = Field(default_factory=dict)
    workflow_template: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,79}$")
    workflow_instruction: str = Field(min_length=1, max_length=4000)
    delegated_user_id: str = Field(min_length=1, max_length=100)
    enabled: bool = False
    next_run_at: datetime | None = None
    max_consecutive_failures: int = Field(default=3, ge=1, le=10)
    retry_limit: int = Field(default=0, ge=0, le=3)
    max_runs_per_day: int = Field(default=10, ge=1, le=100)
    execution_timeout_seconds: int = Field(default=270, ge=1, le=270)
    idempotency_key: str = Field(min_length=8, max_length=200)


class AutomationStateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=200)


class AutomationRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=200)


class AutomationCancelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_status: str = Field(pattern=r"^(queued|paused|awaiting_approval)$")
    idempotency_key: str = Field(min_length=8, max_length=200)


class AutomationGlobalStateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine_enabled: bool
    emergency_stopped: bool
    stop_reason: str | None = Field(default=None, max_length=500)


class AutomationRepository(AgentExecutionRepository):
    """Narrow adapter around migration-24 RPCs and tenant-bound reads."""

    def get_global_state(self) -> dict[str, Any] | None:
        return self._read_one("agent_automation_global_state", "singleton", True)

    def rpc_scalar(self, name: str, payload: dict[str, Any]) -> Any:
        try:
            return _result_data(self._client.rpc(name, payload).execute())
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc

    def publish_workflow_completed(self, context: Any, workflow_id: str) -> None:
        self.rpc("emit_agent_automation_event", {
            "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
            "p_event_type": "workflow.completed", "p_record_reference": workflow_id,
            "p_idempotency_key": f"workflow-completed:{workflow_id}",
        })
        # The completion event is already durable. A recipient-scoped in-app
        # summary is supplementary and must not affect workflow success.
        try:
            workflow_rows = _result_data(self._client.table("agent_workflows").select(
                "id,organization_id,requester_user_id,status"
            ).eq("organization_id", context.organization_id).eq("id", workflow_id).limit(1).execute())
            if (not isinstance(workflow_rows, list) or len(workflow_rows) != 1
                    or workflow_rows[0].get("organization_id") != context.organization_id
                    or workflow_rows[0].get("requester_user_id") != context.user_id
                    or workflow_rows[0].get("status") != "completed"):
                return
            steps = _result_data(self._client.table("agent_workflow_steps").select(
                "organization_id,workflow_id,status"
            ).eq("organization_id", context.organization_id).eq("workflow_id", workflow_id).execute())
            if not isinstance(steps, list) or any(
                row.get("organization_id") != context.organization_id or row.get("workflow_id") != workflow_id
                for row in steps
            ):
                return
            completed = sum(row.get("status") == "completed" for row in steps)
            skipped = sum(row.get("status") == "skipped" for row in steps)
            failed = sum(row.get("status") == "failed" for row in steps)
            from ..business_ops.persistent_notifications import ContextBoundSupabaseNotifications
            notifications = ContextBoundSupabaseNotifications(self._client, context)
            notifications.create_notification(
                organization_id=context.organization_id,
                recipient_user_id=context.user_id,
                title="Workflow completed",
                message=(f"Workflow execution finished: {completed} step(s) completed, "
                         f"{skipped} skipped, and {failed} failed."),
                notif_type="success" if failed == 0 else "warning",
                idempotency_key=f"workflow-completion-summary:{workflow_id}",
                event_kind="workflow_summary",
            )
        except Exception as exc:
            logger.warning("Workflow completion notification was suppressed (%s).", type(exc).__name__)

    def reserve_provider_requests(self, organization_id: str, run_id: str,
                                  lease_token: str, discovery_pages: int,
                                  idempotency_key: str) -> dict[str, Any] | None:
        return self.rpc("reserve_agent_automation_provider_requests", {
            "p_organization_id": organization_id,
            "p_run_id": run_id,
            "p_lease_token": lease_token,
            "p_discovery_pages": discovery_pages,
            "p_idempotency_key": idempotency_key,
        })

    def provider_requests_reserved(self, organization_id: str, usage_date: str) -> int:
        try:
            data = _result_data(self._client.table("agent_automation_provider_budget_reservations")
                .select("organization_id,request_count")
                .eq("organization_id", organization_id).eq("usage_date", usage_date)
                .limit(1000).execute())
            rows = data if isinstance(data, list) else []
            if any(not isinstance(row, dict) or row.get("organization_id") != organization_id for row in rows):
                raise AgentPersistenceError("provider_budget_records_unavailable")
            return sum(int(row.get("request_count") or 0) for row in rows)
        except AgentPersistenceError:
            raise
        except Exception as exc:
            raise AgentPersistenceError("provider_budget_records_unavailable") from exc


    def get_settings(self, organization_id: str) -> dict[str, Any] | None:
        return self._read_one("agent_automation_organization_settings", "organization_id", organization_id)

    def get_job(self, organization_id: str, job_id: str) -> dict[str, Any] | None:
        try:
            data = _result_data(self._client.table("agent_automation_jobs").select("*")
                .eq("organization_id", organization_id).eq("id", job_id).limit(1).execute())
            return _one(data)
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc

    def get_run(self, organization_id: str, run_id: str) -> dict[str, Any] | None:
        try:
            data = _result_data(self._client.table("agent_automation_job_runs").select("*")
                .eq("organization_id", organization_id).eq("id", run_id).limit(1).execute())
            return _one(data)
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc

    def list_organization(self, table: str, organization_id: str, *, limit: int = 50,
                          status: str | None = None) -> list[dict[str, Any]]:
        if table not in {"agent_automation_jobs", "agent_automation_job_runs", "agent_automation_history",
                         "agent_action_executions",
                         "organization_agent_action_policies", "organization_agent_automation_policies"}:
            raise AgentPersistenceError("automation_resource_unavailable")
        try:
            query = self._client.table(table).select("*").eq("organization_id", organization_id)
            if status:
                query = query.eq("status", status)
            order = "updated_at" if table in {
                "agent_automation_jobs",
                "organization_agent_action_policies",
                "organization_agent_automation_policies",
            } else "created_at"
            data = _result_data(query.order(order, desc=True).limit(max(1, min(limit, 100))).execute())
            return [row for row in data or [] if isinstance(row, dict)]
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc

    def list_due_jobs(self, at: datetime, limit: int = 50) -> list[dict[str, Any]]:
        try:
            data = _result_data(self._client.table("agent_automation_jobs").select("*")
                .eq("enabled", True).eq("state", "enabled").eq("trigger_type", "schedule")
                .lte("next_run_at", at.isoformat()).order("next_run_at").limit(max(1, min(limit, 100))).execute())
            return [row for row in data or [] if isinstance(row, dict)]
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc

    def list_pending_events(self, limit: int = 50) -> list[dict[str, Any]]:
        try:
            data = _result_data(self._client.table("agent_automation_events").select("*")
                .eq("status", "pending").order("created_at").limit(max(1, min(limit, 100))).execute())
            return [row for row in data or [] if isinstance(row, dict)]
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc

    def list_runnable_runs(self, at: datetime, limit: int = 20) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for state in ("queued", "paused", "awaiting_approval", "running"):
            try:
                data = _result_data(self._client.table("agent_automation_job_runs").select("*")
                    .eq("status", state).lte("next_attempt_at", at.isoformat())
                    .order("created_at").limit(max(1, min(limit, 50))).execute())
                output.extend(row for row in data or [] if isinstance(row, dict))
            except Exception as exc:
                raise AgentPersistenceError("automation_records_unavailable") from exc
        return sorted(output, key=lambda row: str(row.get("created_at") or ""))[:limit]

    def save_settings(self, organization_id: str, actor_id: str, payload: AutomationSettingsInput) -> dict[str, Any] | None:
        return self.rpc("save_agent_automation_organization_settings", {
            "p_organization_id": organization_id, "p_actor_id": actor_id,
            "p_expected_version": payload.expected_version, "p_enabled": payload.enabled,
            "p_paused": payload.paused, "p_emergency_stopped": payload.emergency_stopped,
            "p_daily_execution_budget": payload.daily_execution_budget,
            "p_max_concurrent_runs": payload.max_concurrent_runs,
            "p_provider_request_budget": payload.provider_request_budget,
            "p_timezone_name": payload.timezone_name, "p_quiet_hours": payload.quiet_hours,
            "p_idempotency_key": payload.idempotency_key,
        })

    def save_job(self, organization_id: str, actor_id: str, payload: AutomationJobInput) -> dict[str, Any] | None:
        return self.rpc("save_agent_automation_job", {
            "p_organization_id": organization_id, "p_actor_id": actor_id,
            "p_expected_version": payload.expected_version, "p_job_id": payload.job_id,
            "p_job_key": payload.job_key, "p_name": payload.name.strip(),
            "p_description": payload.description.strip(), "p_trigger_type": payload.trigger_type,
            "p_event_type": payload.event_type, "p_schedule_config": payload.schedule_config,
            "p_workflow_template": payload.workflow_template,
            "p_workflow_instruction": payload.workflow_instruction.strip(),
            "p_delegated_user_id": payload.delegated_user_id, "p_enabled": payload.enabled,
            "p_next_run_at": payload.next_run_at.isoformat() if payload.next_run_at else None,
            "p_max_consecutive_failures": payload.max_consecutive_failures,
            "p_retry_limit": payload.retry_limit, "p_max_runs_per_day": payload.max_runs_per_day,
            "p_execution_timeout_seconds": payload.execution_timeout_seconds,
            "p_idempotency_key": payload.idempotency_key,
        })

    def _read_one(self, table: str, column: str, value: Any) -> dict[str, Any] | None:
        if table not in {"agent_automation_global_state", "agent_automation_organization_settings"}:
            raise AgentPersistenceError("automation_resource_unavailable")
        try:
            return _one(_result_data(self._client.table(table).select("*").eq(column, value).limit(1).execute()))
        except Exception as exc:
            raise AgentPersistenceError("automation_records_unavailable") from exc


def build_delegated_chat_service(user_id: str, organization_id: str) -> Any:
    """Build the existing persistent runtime from a freshly resolved membership."""
    try:
        from backend.auth import CurrentUser
        from backend.organization_membership import resolve_membership_context
        from backend.src.business_ops.supabase_factory import create_persistent_supabase_client
        from backend.src.chat.router import get_chat_service
    except ImportError:  # pragma: no cover - alternate application import layout
        from auth import CurrentUser  # type: ignore[no-redef]
        from organization_membership import resolve_membership_context  # type: ignore[no-redef]
        from src.business_ops.supabase_factory import create_persistent_supabase_client  # type: ignore[no-redef]
        from src.chat.router import get_chat_service  # type: ignore[no-redef]
    client = create_persistent_supabase_client()
    resolved = resolve_membership_context(client, user_id, organization_id=organization_id)
    if resolved.get("organization_id") != organization_id or resolved.get("id") != user_id:
        raise PermissionError("delegated_membership_unavailable")
    current_user = CurrentUser(**resolved)
    # Call the same tenant-bound persistent runtime factory used by the chat API.
    return get_chat_service(current_user=current_user, recipient_resolver=None, notification_dispatcher=None)


class AgentAutomationWorker:
    """One bounded poll iteration; injected builders keep the worker testable."""

    def __init__(self, repository: AutomationRepository,
                 chat_service_builder: Callable[[str, str], Any], *,
                 now: Callable[[], datetime] | None = None, max_runs_per_tick: int = 5) -> None:
        self.repository = repository
        self.chat_service_builder = chat_service_builder
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.max_runs_per_tick = max(1, min(int(max_runs_per_tick), 20))

    @staticmethod
    def _quiet_hours_active(settings: dict[str, Any] | None, now: datetime) -> bool:
        """Fail closed for malformed configured quiet hours; use org timezone."""
        if not isinstance(settings, dict):
            return False
        quiet = settings.get("quiet_hours") or {}
        if not isinstance(quiet, dict) or not quiet.get("enabled"):
            return False
        try:
            zone = ZoneInfo(str(settings.get("timezone_name") or "Asia/Kolkata"))
            start = time.fromisoformat(str(quiet["start"]))
            end = time.fromisoformat(str(quiet["end"]))
            local_now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now
            current = local_now.astimezone(zone).time().replace(tzinfo=None)
            if start == end:
                return True
            if start < end:
                return start <= current < end
            return current >= start or current < end
        except (KeyError, TypeError, ValueError):
            logger.warning("Automation quiet-hours configuration is invalid; execution is held.")
            return True

    def tick(self) -> dict[str, Any]:
        if os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() != "true":
            return {"status": "disabled", "queued": 0, "processed": 0}
        if os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() != "true" or \
                os.getenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "false").strip().lower() != "true":
            return {"status": "dependencies_disabled", "queued": 0, "processed": 0}
        now = self.now()
        now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
        global_state = self.repository.get_global_state()
        if not global_state or not global_state.get("engine_enabled") or global_state.get("emergency_stopped"):
            return {"status": "global_gate_closed", "queued": 0, "processed": 0}
        queued = 0
        for event in self.repository.list_pending_events(50):
            try:
                event_settings = self.repository.get_settings(str(event.get("organization_id") or ""))
            except Exception:
                logger.warning("Automation event was held because organization settings could not be read.")
                continue
            if self._quiet_hours_active(event_settings, now):
                continue
            try:
                result = self.repository.rpc_scalar(
                    "materialize_agent_automation_event",
                    {"p_event_id": event["id"], "p_limit": 50},
                )
                queued += int(result or 0) if isinstance(result, int) else 0
            except Exception as exc:
                # The database transaction leaves the event pending when
                # materialization fails. Keep polling other bounded work and
                # let the next tick retry; never expose provider/DB details.
                logger.warning("Automation event materialization was deferred (%s).", type(exc).__name__)
        for job in self.repository.list_due_jobs(now, 50):
            organization_id = str(job.get("organization_id") or "")
            settings = self.repository.get_settings(organization_id)
            if (not settings or not settings.get("enabled") or settings.get("paused")
                    or settings.get("emergency_stopped") or self._quiet_hours_active(settings, now)):
                continue
            try:
                schedule = dict(job.get("schedule_config") or {})
                schedule.setdefault("is_enabled", True)
                schedule.setdefault("timezone", settings.get("timezone_name", "Asia/Kolkata"))
                one_time = str(schedule.get("frequency") or "").casefold() == "once"
                if one_time:
                    run_at = schedule.get("run_at")
                    if run_at is None:
                        raise ValueError("one_time_schedule_missing_run_at")
                    due_time = datetime.fromisoformat(str(run_at).replace("Z", "+00:00"))
                    if due_time.tzinfo is None or due_time > now:
                        continue
                    # The one-time occurrence itself remains in next_run_at until
                    # the transactional queue RPC consumes it. This future value
                    # only satisfies that RPC's recurring-schedule argument.
                    next_run = now + timedelta(seconds=5)
                else:
                    next_run = calculate_next_run_time(schedule, reference_time=now)
                if not next_run or next_run <= now:
                    continue
                made = self.repository.rpc("enqueue_due_agent_automation_job", {
                    "p_organization_id": organization_id, "p_job_id": job["id"],
                    "p_now": now.isoformat(), "p_next_run_at": next_run.isoformat(),
                })
                queued += 1 if made else 0
            except Exception as exc:
                logger.warning("Automation schedule %s could not be queued (%s).", job.get("id"), type(exc).__name__)
                try:
                    self.repository.rpc("set_agent_automation_job_state", {
                        "p_organization_id": organization_id, "p_actor_id": job["created_by"],
                        "p_job_id": job["id"], "p_expected_version": job["version"],
                        "p_operation": "suspend", "p_next_run_at": None,
                        "p_idempotency_key": f"schedule-invalid:{job['id']}:{job['version']}",
                    })
                except Exception:
                    pass
        processed = 0
        for run in self.repository.list_runnable_runs(now, self.max_runs_per_tick):
            try:
                run_settings = self.repository.get_settings(str(run.get("organization_id") or ""))
                if (not run_settings or not run_settings.get("enabled") or run_settings.get("paused")
                        or run_settings.get("emergency_stopped") or self._quiet_hours_active(run_settings, now)):
                    continue
                if self._process_run(run, now):
                    processed += 1
            except Exception as exc:
                logger.warning("Durable automation run %s failed safely (%s).", run.get("id"), type(exc).__name__)
        return {"status": "active", "queued": queued, "processed": processed}

    def _process_run(self, run: dict[str, Any], now: datetime) -> bool:
        org_id, run_id = str(run["organization_id"]), str(run["id"])
        job = self.repository.get_job(org_id, str(run["job_id"]))
        if not job:
            return False
        lease = str(uuid.uuid4())
        claimed = self.repository.rpc("claim_agent_automation_run", {
            # One bounded discovery run may issue three sequential 60-second
            # ScraperAPI requests. Keep its 270-second workflow limit inside
            # the database's 300-second lease ceiling.
            "p_organization_id": org_id, "p_run_id": run_id, "p_lease_token": lease, "p_lease_seconds": 300,
        })
        if not claimed:
            return False
        try:
            provider_requests_reserved = 0
            if job.get("workflow_template") == "discovery-qualification-prioritization":
                return self._finish(org_id, run_id, lease, "failed", claimed.get("workflow_id"), {},
                                    "automation_provider_budget_unavailable")
            if job.get("workflow_template") == "truelancer-discovery":
                if os.getenv("AGENT_PROVIDER_BUDGET_LEDGER_ENABLED", "false").strip().lower() != "true":
                    return self._finish(org_id, run_id, lease, "failed", claimed.get("workflow_id"), None,
                                        "provider_budget_ledger_disabled")
                schedule_config = job.get("schedule_config")
                schedule_config = schedule_config if isinstance(schedule_config, dict) else {}
                try:
                    discovery_pages = int(schedule_config.get("discovery_max_pages", 1))
                except (TypeError, ValueError):
                    discovery_pages = 0
                try:
                    reservation = self.repository.reserve_provider_requests(
                        org_id, run_id, lease, discovery_pages,
                        f"automation-provider:{run_id}",
                    )
                except Exception as exc:
                    logger.warning("Automation provider budget reservation failed (%s).", type(exc).__name__)
                    return self._finish(org_id, run_id, lease, "failed", claimed.get("workflow_id"), None,
                                        "provider_budget_reservation_failed")
                if not reservation or reservation.get("reserved") is not True:
                    reason = str((reservation or {}).get("reason") or "unavailable")
                    error_code = ("provider_budget_exhausted" if reason == "daily_provider_budget_exhausted"
                                  else "provider_budget_not_authorized" if reason in {
                                      "authorization_revoked", "run_not_authorized",
                                  } else "provider_request_already_reserved" if reason == "provider_budget_already_reserved"
                                  else "provider_budget_unavailable")
                    return self._finish(org_id, run_id, lease, "failed", claimed.get("workflow_id"), None,
                                        error_code)
                provider_requests_reserved = int(reservation.get("request_count") or 0)
            chat = self.chat_service_builder(str(job["delegated_user_id"]), org_id)
            context = getattr(chat, "_context", None)
            runtime = getattr(chat, "_agent_runtime", None)
            coordinator = getattr(runtime, "workflow_coordinator", None)
            planner = getattr(runtime, "workflow_planner", None)
            if context is None or coordinator is None or planner is None:
                raise RuntimeError("agent_workflow_runtime_unavailable")
            existing_workflow_id = claimed.get("workflow_id")
            if existing_workflow_id:
                workflow_id = str(existing_workflow_id)
            else:
                plan = planner.preview(
                    job["workflow_instruction"],
                    context,
                    runtime.policy,
                    coordinator.action_coordinator.repository,
                    selected_template_id=str(job.get("workflow_template") or ""),
                )
                if not plan.can_start:
                    return self._finish(org_id, run_id, lease, "failed", None, {}, "workflow_plan_unavailable")
                if plan.template_id != job.get("workflow_template"):
                    return self._finish(org_id, run_id, lease, "failed", None, {}, "automation_template_mismatch")
                # Keep the persisted workflow deadline within the bound chosen
                # when this organization job was configured. The coordinator
                # enforces it at action boundaries using its existing durable
                # workflow state.
                if hasattr(plan, "model_copy"):
                    requested_timeout = max(1, min(int(job.get("execution_timeout_seconds", 270)), 270))
                    plan = plan.model_copy(update={
                        "timeout_seconds": min(requested_timeout, int(plan.timeout_seconds)),
                    })
                if job.get("workflow_template") == "truelancer-discovery":
                    discovery_steps = [step for step in plan.steps if step.action_id == "discovery.run"]
                    if (len(discovery_steps) != 1
                            or int(discovery_steps[0].arguments.get("max_pages", 1)) != discovery_pages):
                        return self._finish(org_id, run_id, lease, "failed", None, {},
                                            "automation_provider_page_mismatch")
                workflow = coordinator.create(plan=plan, context=context, idempotency_key=f"automation:{run_id}")
                workflow_id = str(workflow["id"])
                self.repository.rpc("link_agent_automation_workflow", {
                    "p_organization_id": org_id, "p_run_id": run_id,
                    "p_lease_token": lease, "p_workflow_id": workflow_id,
                })
            result = coordinator.run(context=context, workflow_id=workflow_id, publish_completion_event=False,
                execution_guard=lambda: bool(self.repository.rpc_scalar("agent_automation_run_authorized", {
                    "p_organization_id": org_id, "p_run_id": run_id, "p_lease_token": lease,
                })))
            workflow_status = str(result["workflow"]["status"])
            mapped = {"completed": "completed", "partially_completed": "partially_completed",
                      "awaiting_approval": "awaiting_approval", "paused": "paused"}.get(workflow_status, "failed")
            summary = {"workflow_id": workflow_id, "workflow_status": workflow_status,
                       "completed_steps": sum(row.get("status") == "completed" for row in result.get("steps", []))}
            if provider_requests_reserved:
                summary["provider_requests_reserved"] = provider_requests_reserved
            return self._finish(org_id, run_id, lease, mapped, workflow_id, summary,
                                None if mapped in {"completed", "awaiting_approval", "paused"} else "workflow_failed")
        except Exception as exc:
            import traceback
            import re
            chain = []
            frames = []
            error = exc
            while error is not None and len(chain) < 5:
                code = str(getattr(error, "code", "") or "")
                if not re.fullmatch(r"(?:[A-Z0-9]{5}|PGRST[0-9]{3})", code):
                    code = "unavailable"
                chain.append(f"{type(error).__name__}:{code}")
                frames.extend(
                    f"{frame.filename.replace(chr(92), '/').split('/')[-1]}:"
                    f"{frame.lineno}:{frame.name}"
                    for frame in traceback.extract_tb(error.__traceback__)
                )
                error = error.__cause__
            logger.warning(
                "Automation diagnostic: run=%s errors=%s frames=%s",
                run_id, chain, frames[-15:]
            )
            return self._finish(org_id, run_id, lease, "failed", claimed.get("workflow_id"), None,
                                "automation_handler_failed")

    def _finish(self, org_id: str, run_id: str, lease: str, status: str, workflow_id: str | None,
                summary: dict[str, Any] | None, error_code: str | None) -> bool:
        result = self.repository.rpc("finish_agent_automation_run", {
            "p_organization_id": org_id, "p_run_id": run_id, "p_lease_token": lease,
            "p_status": status, "p_workflow_id": workflow_id,
            "p_result_summary": summary, "p_error_code": error_code,
        })
        finished = result or self.repository.get_run(org_id, run_id)
        if isinstance(finished, dict) and finished.get("status") in {
            "completed", "partially_completed", "failed", "cancelled",
        }:
            job = self.repository.get_job(org_id, str(finished.get("job_id") or ""))
            schedule = (job or {}).get("schedule_config")
            if (job and isinstance(schedule, dict) and schedule.get("frequency") == "once"
                    and job.get("enabled") is True):
                try:
                    self.repository.rpc("set_agent_automation_job_state", {
                        "p_organization_id": org_id, "p_actor_id": job.get("created_by"),
                        "p_job_id": job["id"], "p_expected_version": int(job["version"]),
                        "p_operation": "disable", "p_next_run_at": None,
                        "p_idempotency_key": f"once-schedule-finished:{run_id}",
                    })
                except Exception as exc:
                    # Migration 30 consumes the one-time due timestamp atomically,
                    # so a failed cosmetic disable cannot enqueue a second run.
                    logger.warning("Completed one-time schedule remains enabled (%s).", type(exc).__name__)
        return True


def start_agent_automation_worker(client: Any) -> AgentAutomationWorker | None:
    """Register the durable worker only after an explicit process-level opt-in."""
    if os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() != "true":
        return None
    try:
        poll_seconds = int(os.getenv("AGENT_AUTOMATION_POLL_SECONDS", "15"))
    except (TypeError, ValueError):
        raise ValueError("AGENT_AUTOMATION_POLL_SECONDS must be an integer between 5 and 60.")
    if not 5 <= poll_seconds <= 60:
        raise ValueError("AGENT_AUTOMATION_POLL_SECONDS must be between 5 and 60.")
    from ..scheduler import ensure_scheduler_started
    from apscheduler.triggers.interval import IntervalTrigger

    scheduler = ensure_scheduler_started()
    worker = AgentAutomationWorker(AutomationRepository(client), build_delegated_chat_service)
    scheduler.add_job(worker.tick, trigger=IntervalTrigger(seconds=poll_seconds),
        id="durable_agent_automation_worker", replace_existing=True, max_instances=1,
        coalesce=True, misfire_grace_time=min(60, poll_seconds * 2))
    logger.info("Durable agent automation worker registered; environment gate is enabled.")
    return worker
