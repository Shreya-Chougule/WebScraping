"""Run the real automation worker against local Supabase Auth/PostgREST/Postgres."""

from __future__ import annotations

import json
import os
import secrets
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import requests


def require(condition: bool, assertion: str) -> None:
    if not condition:
        raise RuntimeError(f"assertion_failed:{assertion}")
    print(f"{assertion}=PASS", flush=True)


def api_call(method: str, base: str, path: str, token: str, payload=None):
    response = requests.request(
        method, f"{base}{path}",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload, timeout=45,
    )
    if response.status_code >= 400:
        # Deliberately do not print a body, which can contain submitted data.
        raise RuntimeError(f"api_operation_failed:{path}:http_{response.status_code}")
    return response.json() if response.content else {}


def response_data(response) -> list[dict]:
    data = getattr(response, "data", None)
    if not isinstance(data, list):
        raise RuntimeError("postgrest_response_shape_invalid")
    return data


def main() -> int:
    db_url = os.environ["SCRAPESCOUT_H_DB_URL"]
    api = os.environ["SCRAPESCOUT_H_BACKEND_URL"]
    supabase_url = os.environ["SUPABASE_URL"]
    anon_key = os.environ["SUPABASE_ANON_KEY"]
    service_key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    email = os.environ["SCRAPESCOUT_H_WORKER_EMAIL"]
    password = os.environ["SCRAPESCOUT_H_WORKER_PASSWORD"]

    # Only this uniquely generated local test organization is provisioned here.
    user_id = os.environ["SCRAPESCOUT_H_WORKER_USER_ID"]
    organization_id = str(uuid.uuid4())
    team_id = str(uuid.uuid4())
    slug = f"portable-h-{uuid.uuid4().hex[:16]}"
    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO public.organizations(id,slug,name,status) VALUES (%s,%s,%s,'active')",
                (organization_id, slug, "Synthetic Batch H Worker Organization"),
            )
            cursor.execute(
                "INSERT INTO public.users(id,email,full_name) VALUES (%s,%s,%s) "
                "ON CONFLICT(id) DO UPDATE SET email=excluded.email,full_name=excluded.full_name",
                (user_id, email, "Synthetic Worker Admin"),
            )
            cursor.execute(
                "INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) "
                "VALUES (%s,%s,'admin','active','owner_bootstrap',NULL)",
                (organization_id, user_id),
            )
            cursor.execute(
                "INSERT INTO public.teams(id,organization_id,name,normalized_name,status) "
                "VALUES (%s,%s,'Synthetic Worker Team','synthetic worker team','active')",
                (team_id, organization_id),
            )
        connection.commit()
    print("SYNTHETIC_ORG_TEAM_MEMBERSHIP_BOOTSTRAP=PASS", flush=True)

    # Sign in through real local Supabase Auth; the FastAPI app validates this
    # ES256 token and resolves the active membership from PostgREST.
    login = requests.post(
        f"{api}/auth/login",
        json={"email": email, "password": password},
        timeout=45,
    )
    if login.status_code != 200:
        raise RuntimeError(f"integrated_auth_login_failed:http_{login.status_code}")
    auth_document = login.json()
    token = auth_document.get("access_token")
    require(isinstance(token, str) and len(token) > 100, "REAL_SUPABASE_AUTH_LOGIN")
    import jwt
    header = jwt.get_unverified_header(token)
    require(header.get("alg") == "ES256", "AUTH_TOKEN_ES256_JWKS_COMPATIBILITY")
    require(auth_document.get("user", {}).get("organization_id") == organization_id,
            "TRUSTED_ORGANIZATION_MEMBERSHIP_RESOLUTION")

    client = requests.Session()
    client.headers.update({"apikey": anon_key, "Authorization": f"Bearer {token}"})
    me = client.get(f"{api}/auth/me", timeout=30)
    require(me.status_code == 200 and me.json().get("organization_id") == organization_id,
            "AUTH_ME_ACTIVE_ADMIN")

    global_state = api_call("PUT", api, "/agent/automation/global-state", token, {
        "engine_enabled": True, "emergency_stopped": False, "stop_reason": None,
    })
    require(bool(global_state.get("global_state")), "SYNTHETIC_GLOBAL_AUTOMATION_GATE")
    settings = api_call("PUT", api, "/agent/automation/settings", token, {
        "expected_version": 0, "enabled": True, "paused": False,
        "emergency_stopped": False, "daily_execution_budget": 20,
        "max_concurrent_runs": 2, "provider_request_budget": 0,
        "timezone_name": "UTC", "quiet_hours": {},
        "idempotency_key": f"h-settings-{uuid.uuid4().hex}",
    })
    require(settings.get("settings", {}).get("enabled") is True,
            "SYNTHETIC_ORG_AUTOMATION_SETTINGS_PERSISTED")

    def make_job(job_key: str, trigger: str, event_type: str | None, instruction: str):
        return api_call("POST", api, "/agent/automation/jobs", token, {
            "expected_version": 0, "job_id": None, "job_key": job_key,
            "name": f"Synthetic {job_key}", "description": "Disposable Batch H verification",
            "trigger_type": trigger, "event_type": event_type,
            "schedule_config": ({"frequency": "daily", "time_of_day": "00:00", "timezone": "UTC"}
                                if trigger == "schedule" else {}),
            "workflow_template": "business-report", "workflow_instruction": instruction,
            "delegated_user_id": user_id, "enabled": True,
            "next_run_at": None, "max_consecutive_failures": 2,
            "retry_limit": 0, "max_runs_per_day": 10,
            "execution_timeout_seconds": 30,
            "idempotency_key": f"h-job-{uuid.uuid4().hex}",
        })["job"]

    event_job = make_job(
        f"event-{uuid.uuid4().hex[:10]}", "event", "opportunity.intake_created",
        "Prepare a daily business development activity report for this synthetic organization.",
    )
    schedule_job = make_job(
        f"schedule-{uuid.uuid4().hex[:10]}", "schedule", None,
        "Prepare a daily business development activity report for this synthetic organization.",
    )
    require(event_job.get("state") == "enabled", "DOMAIN_EVENT_JOB_CREATED_THROUGH_API")
    require(schedule_job.get("state") == "enabled", "SCHEDULE_JOB_CREATED_THROUGH_API")

    # The clock-controlled schedule is immediately due only inside this isolated
    # synthetic database. Production scheduler execution remains disabled.
    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE public.agent_automation_jobs SET next_run_at=pg_catalog.now()-interval '2 seconds' "
                "WHERE organization_id=%s AND id=%s",
                (organization_id, schedule_job["id"]),
            )
            require(cursor.rowcount == 1, "CONTROLLED_TEST_CLOCK_SCHEDULE_FIXTURE")
        connection.commit()

    intake = api_call("POST", api, "/platforms/truelancer/manual-ingest", token, {
        "opportunities": [{
            "title": "Synthetic Batch H workflow report project",
            "original_url": f"https://www.truelancer.com/projects/scrapescout-batch-h-{uuid.uuid4().hex[:10]}",
            "description": "Synthetic non-client record for local worker integration verification.",
            "budget": None, "currency": None, "technologies": [],
            "project_type": "synthetic_test",
        }],
    })
    require(intake.get("review_status") == "pending_review"
            and len(intake.get("manual_intake_ids", [])) == 1,
            "MANUAL_PRIVATE_INTAKE_ROUTE_PERSISTED")

    # Use the application's actual persistent Supabase client and registered
    # Python worker. Two separate workers race on the same durable queues.
    import backend.main  # noqa: F401 - configures the trusted membership client
    from backend.src.agent.automation import (
        AgentAutomationWorker, AutomationRepository, build_delegated_chat_service,
    )
    from backend.src.business_ops.supabase_factory import create_persistent_supabase_client

    os.environ["AGENT_AUTOMATION_WORKER_ENABLED"] = "true"
    os.environ["AGENT_ACTION_PERSISTENCE_ENABLED"] = "true"
    os.environ["AGENT_WORKFLOW_PERSISTENCE_ENABLED"] = "true"
    os.environ["AGENT_AUTOMATION_EVENT_LEDGER_ENABLED"] = "true"
    fixed_now = datetime.now(timezone.utc)
    workers = [
        AgentAutomationWorker(
            AutomationRepository(create_persistent_supabase_client()),
            build_delegated_chat_service, now=lambda: fixed_now, max_runs_per_tick=5,
        )
        for _ in range(2)
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda worker: worker.tick(), workers))
    require(all(item.get("status") == "active" for item in results),
            "ACTUAL_PYTHON_WORKER_TICKS")

    verify_client = create_persistent_supabase_client()
    runs_response = (verify_client.table("agent_automation_job_runs").select("id,job_id,status,workflow_id")
                     .eq("organization_id", organization_id).execute())
    runs = response_data(runs_response)
    require(len(runs) == 2, "EVENT_AND_SCHEDULE_RUNS_PERSISTED_ONCE")
    require(all(row.get("status") == "completed" and row.get("workflow_id") for row in runs),
            "READ_ONLY_BUSINESS_REPORT_WORKFLOWS_COMPLETED")
    event_rows = response_data(
        verify_client.table("agent_automation_events").select("id,event_type,status,record_reference")
        .eq("organization_id", organization_id).execute()
    )
    require(any(row.get("event_type") == "opportunity.intake_created"
                and row.get("record_reference") == intake["manual_intake_ids"][0]
                and row.get("status") != "pending" for row in event_rows),
            "TRANSACTIONAL_INTAKE_EVENT_MATERIALIZED")
    workflows = response_data(
        verify_client.table("agent_workflows").select("id,status")
        .eq("organization_id", organization_id).execute()
    )
    require(len(workflows) == 2 and all(row.get("status") == "completed" for row in workflows),
            "DURABLE_WORKFLOW_AND_ACTION_HANDLER_INTEGRATION")

    auth_history = api_call("GET", api, "/agent/automation/history?limit=20", token)
    require(len(auth_history.get("runs", [])) == 2,
            "AUTHENTICATED_RUN_HISTORY_ROUTE_READBACK")
    output = {
        "organization_id": organization_id,
        "user_id": user_id,
        "run_count": len(runs),
        "workflow_count": len(workflows),
        "completed_runs": sum(row.get("status") == "completed" for row in runs),
        "intake_count": 1,
        "intake_id": intake["manual_intake_ids"][0],
        "event_job_id": event_job["id"],
        "schedule_job_id": schedule_job["id"],
        "run_ids": [row["id"] for row in runs],
    }
    report_path = Path(os.environ["SCRAPESCOUT_H_WORKER_REPORT"])
    report_path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    print("WORKER_INTEGRATION_RESULT=PASS", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Driver exceptions can embed connection details, so emit only a type.
        print(f"WORKER_INTEGRATION_RESULT=FAIL:{type(exc).__name__}", flush=True)
        raise SystemExit(2)
