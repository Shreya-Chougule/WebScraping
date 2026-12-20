"""Organization-scoped agent handlers for durable automation configuration."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .automation import (
    AutomationJobInput,
    AutomationRepository,
    AutomationSettingsInput,
    SUPPORTED_AUTOMATION_WORKFLOW_TEMPLATES,
)


_TEMPLATE_INSTRUCTIONS = {
    "business-report": "Prepare an internal business activity summary using authorized organization records.",
    "deal-review": "Review the current organization deal pipeline and summarize items needing attention.",
    "discovery-qualification-prioritization": "Review already-persisted opportunities and summarize qualification status.",
    "truelancer-discovery": "Discover current public Truelancer listings through the approved ScraperAPI provider, persist valid listings to private intake, and do not publish, qualify, assign, or contact anyone.",
    "qualification-assignment-outreach": "Review qualified opportunities and prepare authorized internal next-step drafts.",
    "reply-follow-up": "Review recorded replies and pending follow-ups for internal attention.",
    "proposal-pricing-review": "Summarize proposals awaiting internal review without approving or sending them.",
    "follow-up-review": "Summarize pending, overdue, and completed follow-up tasks for internal review.",
}


class AgentAutomationActions:
    """Bound handlers; actor and tenant are always taken from trusted context."""

    def __init__(self, repository: AutomationRepository, context: Any) -> None:
        self.repository = repository
        self.context = context

    def _authorize(self, context: Any) -> None:
        if (context is None or context.organization_id != self.context.organization_id
                or context.user_id != self.context.user_id or context.role != self.context.role):
            raise PermissionError("trusted_automation_context_required")
        if context.role != "admin":
            raise PermissionError("organization_admin_required")

    @staticmethod
    def _output(message: str, items: list[dict[str, Any]], *, available: bool = True) -> dict[str, Any]:
        from .registry import ActionItemsOutput
        return ActionItemsOutput(available=available, message=message, items=tuple(items)).model_dump(mode="json")

    @staticmethod
    def _item(*, title: str, status: str | None = None, details: dict[str, Any] | None = None,
              category: str = "automation") -> dict[str, Any]:
        from .registry import ActionItem
        return ActionItem(title=title, status=status, category=category,
                          details=details or {}).model_dump(mode="json")

    def get_configuration(self, context: Any, _arguments: Any) -> dict[str, Any]:
        self._authorize(context)
        org_id = context.organization_id
        settings = self.repository.get_settings(org_id)
        jobs = self.repository.list_organization("agent_automation_jobs", org_id, limit=50)
        action_policies = self.repository.list_organization("organization_agent_action_policies", org_id, limit=100)
        automation_policies = self.repository.list_organization("organization_agent_automation_policies", org_id, limit=50)
        worker_enabled = __import__("os").getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").lower() == "true"
        provider_ledger = __import__("os").getenv("AGENT_PROVIDER_BUDGET_LEDGER_ENABLED", "false").lower() == "true"
        provider_requests_used: int | None = None
        provider_usage_status = "disabled"
        if provider_ledger:
            provider_usage_status = "unavailable"
            usage_reader = getattr(self.repository, "provider_requests_reserved", None)
            if callable(usage_reader):
                try:
                    zone = ZoneInfo(str((settings or {}).get("timezone_name") or "Asia/Kolkata"))
                    usage_date = datetime.now(zone).date().isoformat()
                    provider_requests_used = int(usage_reader(org_id, usage_date))
                    provider_usage_status = "available"
                except Exception:
                    provider_requests_used = None
        items = [self._item(title="Organization automation policy",
            status="not configured" if not settings else ("paused" if settings.get("paused") else "enabled" if settings.get("enabled") else "disabled"),
            details={"enabled": bool(settings and settings.get("enabled")),
                     "paused": bool(settings and settings.get("paused")),
                     "daily_execution_budget": (settings or {}).get("daily_execution_budget", 0),
                     "max_concurrent_runs": (settings or {}).get("max_concurrent_runs", 1),
                     "provider_request_budget": (settings or {}).get("provider_request_budget", 0),
                     "provider_requests_reserved_today": provider_requests_used,
                     "provider_budget_usage_status": provider_usage_status,
                     "timezone": (settings or {}).get("timezone_name"),
                     "quiet_hours": (settings or {}).get("quiet_hours", {})})]
        items.extend(self._item(title=str(row.get("name") or row.get("job_key") or "Saved workflow"),
                status=str(row.get("state") or "configured"),
                details={"trigger": row.get("trigger_type"), "event": row.get("event_type"),
                         "workflow": row.get("workflow_template"), "enabled": bool(row.get("enabled")),
                         "worker_enabled": worker_enabled, "next_run_at": row.get("next_run_at")})
            for row in jobs)
        for policy in action_policies:
            if policy.get("enabled"):
                items.append(self._item(title=str(policy.get("action_id") or "Registered action"),
                    status=str(policy.get("execution_mode") or "disabled"), category="action approval",
                    details={"allowed_roles": policy.get("allowed_roles", []),
                             "approver_roles": policy.get("approver_roles", [])}))
        for policy in automation_policies:
            items.append(self._item(title=str(policy.get("name") or policy.get("policy_key") or policy.get("policy_id") or "Automation policy"),
                status=str(policy.get("state") or "configured"), category="automation approval",
                details={"permitted_actions": policy.get("permitted_actions", []),
                         "enabled": bool(policy.get("enabled"))}))
        status = "worker off" if not worker_enabled else "worker configured; organization and job gates still apply"
        current = settings or {}
        organization_status = (
            "Not configured" if not settings
            else "Emergency stopped" if current.get("emergency_stopped")
            else "Paused" if current.get("paused")
            else "Enabled" if current.get("enabled")
            else "Disabled"
        )

        lines = [
            "Current automation configuration:",
            f"- Organization policy: {organization_status}",
            f"- Background worker flag: {'Enabled' if worker_enabled else 'Disabled'}",
            f"- Saved workflows: {len(jobs)}",
            f"- Enabled workflows: {sum(bool(row.get('enabled')) for row in jobs)}",
            f"- Daily execution budget: {current.get('daily_execution_budget', 0)}",
            f"- Maximum concurrent runs: {current.get('max_concurrent_runs', 1)}",
            f"- Daily provider request budget: {current.get('provider_request_budget', 0)}",
            f"- Provider requests reserved today: {provider_requests_used if provider_requests_used is not None else 'unavailable' if provider_ledger else 'ledger disabled'}",
            f"- Time zone: {current.get('timezone_name') or 'Not configured'}",
            f"- Enabled action policies: {sum(bool(row.get('enabled')) for row in action_policies)}",
        ]

        if jobs:
            lines.append("")
            lines.append("Saved workflows:")
            for row in jobs[:5]:
                name = str(row.get("name") or "Saved workflow")[:80]
                state = str(row.get("state") or "configured")
                lines.append(f"- {name}: {state}")

        lines.append("")
        lines.append("These are configuration settings, not confirmation of a running worker.")

        if not worker_enabled:
            lines.append("Scheduled execution is currently disabled.")

        return self._output("\n".join(lines), items)

    @staticmethod
    def _cutoff(period: str) -> datetime | None:
        now = datetime.now(timezone.utc)
        start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if period == "today":
            return start_today
        if period == "yesterday":
            return start_today - timedelta(days=1)
        if period == "week":
            return now - timedelta(days=7)
        return None

    def execution_history(self, context: Any, arguments: Any) -> dict[str, Any]:
        self._authorize(context)
        runs = self.repository.list_organization("agent_automation_job_runs", context.organization_id,
                                                 limit=arguments.limit)
        history = self.repository.list_organization("agent_automation_history", context.organization_id,
                                                    limit=arguments.limit)
        action_executions = self.repository.list_organization(
            "agent_action_executions", context.organization_id, limit=arguments.limit,
        )
        cutoff = self._cutoff(arguments.period)
        if cutoff is not None:
            def within_period(row: dict[str, Any]) -> bool:
                raw = row.get("created_at") or row.get("updated_at")
                try:
                    created = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created
                    if arguments.period == "yesterday":
                        return cutoff <= created < cutoff + timedelta(days=1)
                    return created >= cutoff
                except (TypeError, ValueError):
                    return False
            runs = [row for row in runs if within_period(row)]
            history = [row for row in history if within_period(row)]
            action_executions = [row for row in action_executions if within_period(row)]
        items = [self._item(title=f"Workflow run · {str(row.get('status') or 'unknown').replace('_', ' ')}",
                            status=str(row.get("status") or "unknown"),
                            details={"created_at": row.get("created_at"), "error_code": row.get("error_code"),
                                     "result_summary": row.get("result_summary")}) for row in runs]
        items.extend(self._item(title=f"Automation activity · {str(row.get('event_type') or 'update').replace('_', ' ')}",
                                status="recorded", details={"created_at": row.get("created_at")}) for row in history)
        for row in action_executions:
            action_id = str(row.get("action_id") or "")
            result = row.get("result") if isinstance(row.get("result"), dict) else {}
            result_items = result.get("items") if isinstance(result.get("items"), list) else []
            first = result_items[0] if result_items and isinstance(result_items[0], dict) else {}
            counts = first.get("details") if isinstance(first.get("details"), dict) else {}
            safe_counts = {
                key: value for key, value in counts.items()
                if key.startswith("records_") and (type(value) is int or isinstance(value, (str, list, dict)))
            }
            detail = {"action_id": action_id, "created_at": row.get("created_at"),
                      "error_code": row.get("error_code")}
            if action_id == "discovery.run":
                detail["platform"] = "Truelancer"
                detail["counts"] = safe_counts
                reserved = counts.get("provider_requests_reserved")
                if type(reserved) is int:
                    detail["provider_requests_reserved"] = reserved
            items.append(self._item(
                title=f"Assistant action · {action_id or 'unknown action'}",
                status=str(row.get("status") or "unknown"), details=detail,
                category="assistant execution",
            ))
        return self._output(
            f"Found {len(runs)} scheduled workflow run(s), {len(action_executions)} assistant action execution(s), and {len(history)} automation activity record(s) for {arguments.period}.",
            items[:arguments.limit],
        )

    def propose_configuration(self, context: Any, arguments: Any, *, idempotency_key: str) -> dict[str, Any]:
        self._authorize(context)
        current = self.repository.get_settings(context.organization_id)
        if not current:
            return self._output("Organization automation settings have not been initialized. Ask an Admin to configure them in Settings first.", [], available=False)
        changes: dict[str, Any] = {}
        if arguments.daily_execution_budget is not None:
            changes["daily_execution_budget"] = arguments.daily_execution_budget
        if arguments.provider_request_budget is not None:
            changes["provider_request_budget"] = arguments.provider_request_budget
        if arguments.timezone_name is not None:
            changes["timezone_name"] = arguments.timezone_name
            ZoneInfo(arguments.timezone_name)
        quiet = dict(current.get("quiet_hours") or {})
        if arguments.quiet_hours_enabled is not None:
            quiet["enabled"] = arguments.quiet_hours_enabled
            if arguments.quiet_hours_enabled:
                if not arguments.quiet_hours_start or not arguments.quiet_hours_end:
                    return self._output("Please provide both the quiet-hours start and end time.", [], available=False)
                quiet.update(start=arguments.quiet_hours_start, end=arguments.quiet_hours_end)
            else:
                quiet = {"enabled": False}
            changes["quiet_hours"] = quiet
        if not changes:
            return self._output("Tell me which saved automation setting you want to change. No changes were made.", [], available=False)
        payload = AutomationSettingsInput(
            expected_version=int(current["version"]), enabled=bool(current.get("enabled")),
            paused=bool(current.get("paused")), emergency_stopped=bool(current.get("emergency_stopped")),
            daily_execution_budget=int(changes.get("daily_execution_budget", current.get("daily_execution_budget", 0))),
            max_concurrent_runs=int(current.get("max_concurrent_runs", 1)),
            provider_request_budget=int(changes.get(
                "provider_request_budget", current.get("provider_request_budget", 0)
            )),
            timezone_name=str(changes.get("timezone_name", current.get("timezone_name", "Asia/Kolkata"))),
            quiet_hours=changes.get("quiet_hours", quiet), idempotency_key=idempotency_key,
        )
        saved = self.repository.save_settings(context.organization_id, context.user_id, payload)
        if not saved:
            return self._output("The proposed settings were not saved. Refresh the current organization settings and try again.", [], available=False)
        return self._output("The approved organization automation settings were saved. The server worker remains independently gated.", [
            self._item(title="Organization automation policy", status="saved",
                       details={"version": saved.get("version"), "daily_execution_budget": saved.get("daily_execution_budget"),
                                "timezone": saved.get("timezone_name"), "quiet_hours": saved.get("quiet_hours")})])

    def schedule_workflow(self, context: Any, arguments: Any, *, idempotency_key: str) -> dict[str, Any]:
        self._authorize(context)
        if arguments.workflow_template not in SUPPORTED_AUTOMATION_WORKFLOW_TEMPLATES:
            return self._output("That workflow template is not available.", [], available=False)
        settings = self.repository.get_settings(context.organization_id)
        if not settings:
            return self._output("Organization automation settings have not been initialized. No workflow was saved.", [], available=False)
        timezone_name = arguments.timezone_name or str(settings.get("timezone_name") or "Asia/Kolkata")
        ZoneInfo(timezone_name)
        schedule: dict[str, Any] = {"frequency": arguments.frequency, "timezone": timezone_name}
        if arguments.frequency == "once":
            schedule["run_at"] = arguments.run_at.isoformat()
        else:
            schedule["time_of_day"] = arguments.time_of_day
        if arguments.workflow_template == "truelancer-discovery":
            schedule["discovery_max_pages"] = arguments.discovery_max_pages
        if arguments.frequency == "weekly":
            schedule["weekdays"] = [arguments.weekday]
        if arguments.frequency == "monthly":
            schedule["day_of_month"] = arguments.day_of_month
        key = "assistant-" + hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:32]
        instruction = _TEMPLATE_INSTRUCTIONS[arguments.workflow_template]
        if arguments.workflow_template == "truelancer-discovery":
            page_label = "page" if arguments.discovery_max_pages == 1 else "pages"
            instruction += f" Query: public freelance listings. Fetch {arguments.discovery_max_pages} {page_label}."
            if arguments.discovery_technology:
                instruction += f" Display-filter technology: {arguments.discovery_technology}."
            if arguments.discovery_minimum_budget is not None:
                instruction += (f" Display-filter minimum budget: {arguments.discovery_budget_currency.upper()} "
                                f"{arguments.discovery_minimum_budget:g}.")
            if arguments.discovery_maximum_budget is not None:
                instruction += (f" Display-filter maximum budget: {arguments.discovery_budget_currency.upper()} "
                                f"{arguments.discovery_maximum_budget:g}.")
        job = AutomationJobInput(
            expected_version=0, job_key=key, name=arguments.name,
            description="Assistant-proposed internal workflow; saved disabled for separate Admin review.",
            trigger_type="schedule", event_type=None, schedule_config=schedule,
            workflow_template=arguments.workflow_template,
            workflow_instruction=instruction,
            delegated_user_id=context.user_id, enabled=False, next_run_at=None,
            max_consecutive_failures=3, retry_limit=0, max_runs_per_day=1,
            execution_timeout_seconds=270, idempotency_key=idempotency_key,
        )
        saved = self.repository.save_job(context.organization_id, context.user_id, job)
        if not saved:
            return self._output("The internal workflow schedule was not saved. Refresh and try again.", [], available=False)
        return self._output("The internal workflow was saved disabled for Admin review. Background execution remains off until its separate gates are opened.", [
            self._item(title=str(saved.get("name") or arguments.name), status=str(saved.get("state") or "configured"),
                       details={"frequency": arguments.frequency,
                                "time_of_day": arguments.time_of_day,
                                "run_at": arguments.run_at.isoformat() if arguments.run_at else None,
                                "timezone": timezone_name, "enabled": bool(saved.get("enabled")),
                                "worker_enabled": False})])

    def change_state(self, context: Any, arguments: Any, *, idempotency_key: str,
                     operation: str) -> dict[str, Any]:
        self._authorize(context)
        if operation not in {"enable", "pause", "resume"}:
            return self._output("That automation change is not available.", [], available=False)
        if arguments.scope == "organization":
            current = self.repository.get_settings(context.organization_id)
            if not current:
                return self._output("Organization automation settings have not been initialized. No change was made.", [], available=False)
            payload = AutomationSettingsInput(
                expected_version=int(current["version"]),
                enabled=True if operation == "enable" else bool(current.get("enabled")),
                paused=operation == "pause" if operation in {"pause", "resume", "enable"} else bool(current.get("paused")),
                emergency_stopped=bool(current.get("emergency_stopped")),
                daily_execution_budget=int(current.get("daily_execution_budget", 0)),
                max_concurrent_runs=int(current.get("max_concurrent_runs", 1)),
                provider_request_budget=int(current.get("provider_request_budget", 0)),
                timezone_name=str(current.get("timezone_name", "Asia/Kolkata")),
                quiet_hours=current.get("quiet_hours") or {}, idempotency_key=idempotency_key,
            )
            saved = self.repository.save_settings(context.organization_id, context.user_id, payload)
            if not saved:
                return self._output("The organization automation state was not changed. Refresh and retry.", [], available=False)
            state = "paused" if operation == "pause" else "enabled" if operation == "enable" else "resumed"
            worker_enabled = __import__("os").getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").lower() == "true"
            return self._output(f"Organization automation was {state}. The background worker remains independently gated.", [
                self._item(title="Organization automation", status=state,
                           details={"version": saved.get("version"), "worker_enabled": worker_enabled})])

        jobs = self.repository.list_organization("agent_automation_jobs", context.organization_id, limit=50)
        matches = [row for row in jobs if
                   (arguments.job_id and str(row.get("id")) == arguments.job_id)
                   or (arguments.job_key and row.get("job_key") == arguments.job_key)
                   or (arguments.workflow_template and row.get("workflow_template") == arguments.workflow_template)]
        if len(matches) != 1:
            return self._output("I could not identify exactly one saved workflow. Provide its name or job ID; no change was made.", [], available=False)
        target = matches[0]
        next_run_at = None
        if operation in {"enable", "resume"} and target.get("trigger_type") == "schedule":
            from ..scheduler import calculate_next_run_time
            schedule = dict(target.get("schedule_config") or {})
            schedule.setdefault("is_enabled", True)
            schedule.setdefault("timezone", (self.repository.get_settings(context.organization_id) or {}).get("timezone_name", "Asia/Kolkata"))
            next_run_at = calculate_next_run_time(schedule, reference_time=datetime.now(timezone.utc))
        saved = self.repository.rpc("set_agent_automation_job_state", {
            "p_organization_id": context.organization_id, "p_actor_id": context.user_id,
            "p_job_id": target["id"], "p_expected_version": int(target["version"]),
            "p_operation": operation, "p_next_run_at": next_run_at.isoformat() if next_run_at else None,
            "p_idempotency_key": idempotency_key,
        })
        return self._output(f"{str(saved.get('name') or 'Workflow')} was {operation}d in saved configuration. Background execution remains separately gated.", [
            self._item(title=str(saved.get("name") or "Saved workflow"), status=str(saved.get("state") or operation),
                       details={"enabled": bool(saved.get("enabled")), "worker_enabled": False})])

    def run_saved_workflow(self, context: Any, arguments: Any, *, idempotency_key: str) -> dict[str, Any]:
        """Durably queue exactly one saved job; the worker and RPC recheck all gates."""
        self._authorize(context)
        import os

        if os.getenv("AGENT_AUTOMATION_WORKER_ENABLED", "false").strip().lower() != "true":
            return self._output("The background worker is disabled. No workflow was queued.", [], available=False)
        if (os.getenv("AGENT_ACTION_PERSISTENCE_ENABLED", "false").strip().lower() != "true"
                or os.getenv("AGENT_WORKFLOW_PERSISTENCE_ENABLED", "false").strip().lower() != "true"):
            return self._output("Persistent workflow execution is unavailable. No workflow was queued.", [], available=False)
        if arguments.scope != "job":
            return self._output("Choose one saved workflow by job ID or job key before requesting a run.", [], available=False)
        jobs = self.repository.list_organization("agent_automation_jobs", context.organization_id, limit=100)
        matches = [row for row in jobs if
                   (arguments.job_id and str(row.get("id")) == arguments.job_id)
                   or (arguments.job_key and row.get("job_key") == arguments.job_key)
                   or (arguments.workflow_template and row.get("workflow_template") == arguments.workflow_template)]
        if len(matches) != 1:
            return self._output("I could not identify exactly one saved workflow. No workflow was queued.", [], available=False)
        target = matches[0]
        if not target.get("enabled") or target.get("state") != "enabled":
            return self._output("That saved workflow is disabled or paused. Enable it through the approved automation controls first.", [], available=False)
        saved = self.repository.rpc("enqueue_manual_agent_automation_job", {
            "p_organization_id": context.organization_id,
            "p_actor_id": context.user_id,
            "p_job_id": target["id"],
            "p_idempotency_key": idempotency_key,
        })
        if not isinstance(saved, dict) or not saved.get("id"):
            return self._output("The saved workflow could not be confirmed as queued. Check execution history before retrying.", [], available=False)
        return self._output("The saved workflow was durably queued. Execution is pending the background worker.", [
            self._item(title=str(target.get("name") or "Saved workflow"), status="queued",
                       details={"run_id": saved["id"], "workflow_id": target["id"],
                                "navigation_path": "/settings/automation", "worker_enabled": True})])
