"""Verify approved team RPCs and platform outcomes with isolated synthetic tenants.

Creates disposable Auth identities and two organization fixtures, exercises the
real authenticated FastAPI routes and hosted RPCs, then deactivates only those
organizations/memberships and bans only the identities created by this run.
Immutable membership/team/event audit data is retained. No provider, scheduler,
external communication, real organization, or production feature flag is used.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env", override=True)
PROJECT_REF = "kpfdhmmocieeejruffuy"
PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")


class HostedValidationError(RuntimeError):
    pass


def progress(label: str) -> None:
    print(label, flush=True)


def sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def db_env() -> dict[str, str]:
    parsed = urlsplit(os.getenv("DATABASE_URL", ""))
    username = unquote(parsed.username or "")
    host = (parsed.hostname or "").lower()
    if (parsed.scheme not in {"postgres", "postgresql"} or
            PROJECT_REF not in host and PROJECT_REF not in username or
            not parsed.password or not parsed.path.strip("/")):
        raise HostedValidationError("database target configuration is not valid for the approved project")
    env = os.environ.copy()
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE"):
        env.pop(key, None)
    env.update({
        "PGHOST": parsed.hostname,
        "PGPORT": str(parsed.port or 5432),
        "PGUSER": username,
        "PGPASSWORD": unquote(parsed.password),
        "PGDATABASE": unquote(parsed.path.lstrip("/")).split("/", 1)[0],
        "PGSSLMODE": "require",
        "PGCONNECT_TIMEOUT": "8",
    })
    return env


def run_sql(statement: str) -> str:
    if not PSQL.is_file():
        raise HostedValidationError("PostgreSQL 17 psql is unavailable")
    result = subprocess.run(
        [str(PSQL), "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-At", "-c", statement],
        cwd=ROOT, env=db_env(), capture_output=True, text=True, timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )
    if result.returncode:
        line = next((line for line in result.stderr.splitlines() if line.startswith("ERROR:")), "ERROR: database operation failed")
        safe = re.sub(r"'(?:''|[^'])*'", "'[redacted]'", line)
        raise HostedValidationError(safe[:220])
    return result.stdout.strip()


def configure_isolated_process() -> None:
    # These gates are enabled only in this short-lived validation process.
    os.environ.update({
        "ENVIRONMENT": "test", "APP_ENV": "test", "AUTH_MODE": "supabase",
        "AUTH_REQUIRED": "true", "ALLOW_GUEST_AUTH": "false",
        "PERSISTENCE_MODE": "supabase", "SCHEDULER_ENABLED": "false",
        "TEAM_MANAGEMENT_WRITES_ENABLED": "true",
        "PLATFORM_OUTCOME_LEDGER_ENABLED": "true",
        "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED": "false",
        "HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED": "false",
        "LLM_ALLOW_EXTERNAL_DATA": "false",
    })


def create_identity(service, public, run_id: str, label: str) -> dict[str, str]:
    email = f"scrapescout-team-ledger-{run_id}-{label}@example.invalid"
    password = secrets.token_urlsafe(40)
    response = service.auth.admin.create_user({
        "email": email, "password": password, "email_confirm": True,
        "user_metadata": {"full_name": "Synthetic Team Ledger " + label},
    })
    user = getattr(response, "user", None)
    user_id = getattr(user, "id", None) if user is not None else None
    if not user_id:
        raise HostedValidationError("synthetic Auth user creation failed")
    try:
        session_response = public.auth.sign_in_with_password({"email": email, "password": password})
    except Exception:
        service.auth.admin.update_user_by_id(str(user_id), {"ban_duration": "876000h"})
        raise HostedValidationError("synthetic Auth sign-in failed") from None
    session = getattr(session_response, "session", None)
    token = getattr(session, "access_token", None) if session is not None else None
    if not isinstance(token, str) or not token:
        service.auth.admin.update_user_by_id(str(user_id), {"ban_duration": "876000h"})
        raise HostedValidationError("synthetic Auth sign-in failed")
    return {"id": str(user_id), "token": token}


def setup_sql(run_id, organizations, users, memberships) -> str:
    rows = []
    for label, user in users.items():
        rows.append(
            "INSERT INTO public.users(id,email,full_name,role) VALUES ("
            f"{sql_quote(user['id'])}::uuid,{sql_quote(f'scrapescout-team-ledger-{run_id}-{label}@example.invalid')},"
            f"{sql_quote('Synthetic Team Ledger ' + label)},'Viewer');"
        )
    rows.append(
        "INSERT INTO public.organizations(id,slug,name,status) VALUES " + ",".join(
            f"({sql_quote(organizations[key])}::uuid,"
            f"{sql_quote('scrapescout-team-ledger-' + run_id + '-' + key)},"
            f"{sql_quote('Synthetic Team Ledger ' + run_id[:8] + ' ' + key)},'active')"
            for key in ("a", "b")
        ) + ";"
    )
    membership_values = []
    for label, (org_key, role) in memberships.items():
        invited_by = "NULL" if role == "admin" else f"{sql_quote(users['admin_' + org_key]['id'])}::uuid"
        membership_values.append(
            f"({sql_quote(str(uuid.uuid4()))}::uuid,{sql_quote(organizations[org_key])}::uuid,"
            f"{sql_quote(users[label]['id'])}::uuid,{sql_quote(role)},'active',"
            f"{sql_quote('owner_bootstrap' if role == 'admin' else 'admin_action')},{invited_by})"
        )
    rows.append(
        "INSERT INTO public.organization_memberships(id,organization_id,user_id,role,status,created_via,invited_by) VALUES "
        + ",".join(membership_values) + ";"
    )
    for key in ("a", "b"):
        admin_id = users[f"admin_{key}"]["id"]
        rows.append(
            "INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,after_values) "
            f"SELECT organization_id,id,'user',{sql_quote(admin_id)}::uuid,'owner_bootstrap',"
            "jsonb_build_object('role',role,'status',status) FROM public.organization_memberships "
            f"WHERE organization_id={sql_quote(organizations[key])}::uuid;"
        )
    return "BEGIN;\n" + "\n".join(rows) + "\nCOMMIT;"


def main() -> int:
    required = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL")
    if any(not os.getenv(key, "").strip() for key in required):
        progress("HOSTED_TEAM_LEDGER_TEST=BLOCKED_CONFIGURATION")
        return 2
    supabase_url = urlsplit(os.environ["SUPABASE_URL"])
    if supabase_url.scheme != "https" or not (supabase_url.hostname or "").startswith(PROJECT_REF + "."):
        progress("HOSTED_TEAM_LEDGER_TEST=BLOCKED_PROJECT_MISMATCH")
        return 2

    configure_isolated_process()
    run_id = uuid.uuid4().hex
    orgs = {key: str(uuid.uuid4()) for key in ("a", "b")}
    identities: dict[str, dict[str, str]] = {}
    orgs_created = False
    service = None
    try:
        from supabase import create_client
        service = create_client(os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        public = create_client(os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_ANON_KEY"])
        for label in ("admin_a", "employee_a", "viewer_a", "admin_b"):
            identities[label] = create_identity(service, public, run_id, label)
        progress("HOSTED_SYNTHETIC_AUTH_IDENTITIES=4_CREATED")

        memberships = {
            "admin_a": ("a", "admin"), "employee_a": ("a", "employee"),
            "viewer_a": ("a", "viewer"), "admin_b": ("b", "admin"),
        }
        run_sql(setup_sql(run_id, orgs, identities, memberships))
        orgs_created = True
        progress("HOSTED_SYNTHETIC_TENANTS=2_ISOLATED")

        from fastapi.testclient import TestClient
        from backend.main import app
        run_idempotency = "team-ledger-" + run_id
        headers = {name: {"Authorization": "Bearer " + identity["token"]} for name, identity in identities.items()}
        team_name = "Synthetic Team " + run_id[:10]
        with TestClient(app) as client:
            directory = client.get("/teams/manage", headers=headers["admin_a"])
            assert directory.status_code == 200 and directory.json().get("writes_enabled") is True
            create = client.post("/teams/teams", headers={**headers["admin_a"], "X-Request-ID": run_idempotency}, json={"name": team_name})
            assert create.status_code == 201
            team_id = create.json()["team_id"]
            duplicate = client.post("/teams/teams", headers=headers["admin_a"], json={"name": team_name.swapcase()})
            assert duplicate.status_code == 201 and duplicate.json()["team_id"] == team_id
            assign = client.put(f"/teams/teams/{team_id}/members/{identities['employee_a']['id']}", headers=headers["admin_a"], json={"status": "active"})
            assert assign.status_code == 200
            assignment_id = assign.json()["membership_id"]
            repeat_assign = client.put(f"/teams/teams/{team_id}/members/{identities['employee_a']['id']}", headers=headers["admin_a"], json={"status": "active"})
            assert repeat_assign.status_code == 200 and repeat_assign.json()["membership_id"] == assignment_id
            viewer_write = client.post("/teams/teams", headers=headers["viewer_a"], json={"name": "Denied Synthetic Team"})
            assert viewer_write.status_code == 403
            cross_tenant = client.put(f"/teams/teams/{team_id}/members/{identities['employee_a']['id']}", headers=headers["admin_b"], json={"status": "active"})
            assert cross_tenant.status_code == 404
            admin_target = client.put(f"/teams/teams/{team_id}/members/{identities['admin_a']['id']}", headers=headers["admin_a"], json={"status": "active"})
            assert admin_target.status_code == 422
            team_dir_after = client.get("/teams/manage", headers=headers["admin_a"])
            assert team_dir_after.status_code == 200
            member_rows = [row for row in team_dir_after.json().get("memberships", []) if row.get("team_id") == team_id]
            assert len(member_rows) == 1 and member_rows[0].get("role") == "member"
            progress("HOSTED_TEAM_CREATE_IDEMPOTENCY_ASSIGNMENT_ROLE_TENANT_TESTS=PASS")

            event_payload = {"event_type": "run_succeeded", "count": 1, "idempotency_key": "hosted-synthetic-run-" + run_id}
            event = client.post("/platforms/truelancer/outcomes", headers=headers["admin_a"], json=event_payload)
            assert event.status_code == 200 and event.json().get("successful_runs") == 1
            event_retry = client.post("/platforms/truelancer/outcomes", headers=headers["admin_a"], json=event_payload)
            assert event_retry.status_code == 200 and event_retry.json().get("successful_runs") == 1
            conflict = client.post("/platforms/truelancer/outcomes", headers=headers["admin_a"], json={**event_payload, "count": 2})
            assert conflict.status_code == 409
            viewer_event = client.post("/platforms/truelancer/outcomes", headers=headers["viewer_a"], json={"event_type": "run_failed", "idempotency_key": "hosted-synthetic-viewer-" + run_id})
            assert viewer_event.status_code == 403
            admin_b_metrics = client.get("/platforms/performance", headers=headers["admin_b"])
            assert admin_b_metrics.status_code == 200
            assert all(getattr(item, "get", lambda _key: None)("successful_runs") in (None, 0) for item in admin_b_metrics.json().get("platforms", []))
            progress("HOSTED_PLATFORM_LEDGER_IDEMPOTENCY_ROLE_TENANT_TESTS=PASS")

        result = run_sql(
            "SELECT count(*) FROM public.team_management_audit "
            f"WHERE organization_id={sql_quote(orgs['a'])}::uuid AND team_id={sql_quote(team_id)}::uuid;"
        )
        if result != "2":
            raise HostedValidationError("team audit event count did not match idempotent operations")
        progress("HOSTED_TEAM_AUDIT_IDEMPOTENCY=PASS")
        progress("HOSTED_PLATFORM_LEDGER_PERSISTENCE=PASS")
        progress("HOSTED_TEAM_PLATFORM_SYNTHETIC_VALIDATION=PASS")
        return 0
    except AssertionError:
        progress("HOSTED_TEAM_PLATFORM_SYNTHETIC_VALIDATION=FAIL assertion")
        return 1
    except Exception as exc:
        safe = str(exc)[:180] if isinstance(exc, HostedValidationError) else f"error_type={type(exc).__name__}"
        progress("HOSTED_TEAM_PLATFORM_SYNTHETIC_VALIDATION=FAIL " + safe)
        return 1
    finally:
        if orgs_created:
            try:
                values = ",".join(f"({sql_quote(orgs[key])}::uuid,{sql_quote(identities['admin_'+key]['id'])}::uuid)" for key in ("a", "b"))
                cleaned = run_sql(f"""
BEGIN;
WITH actor_rows(organization_id,actor_id) AS (VALUES {values}), changed AS (
 UPDATE public.organization_memberships AS m SET status='inactive',updated_at=pg_catalog.now()
 FROM actor_rows AS a WHERE m.organization_id=a.organization_id AND m.status='active'
 RETURNING m.id,m.organization_id,m.user_id,m.role,a.actor_id
)
INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,before_values,after_values)
SELECT organization_id,id,'user',actor_id,'membership_updated',
       pg_catalog.jsonb_build_object('role',role,'status','active'),
       pg_catalog.jsonb_build_object('role',role,'status','inactive') FROM changed
ON CONFLICT DO NOTHING;
UPDATE public.organizations SET status='inactive',updated_at=pg_catalog.now()
 WHERE id IN ({sql_quote(orgs['a'])}::uuid,{sql_quote(orgs['b'])}::uuid)
   AND slug LIKE 'scrapescout-team-ledger-%';
COMMIT;
SELECT (SELECT count(*) FROM public.organizations WHERE id IN ({sql_quote(orgs['a'])}::uuid,{sql_quote(orgs['b'])}::uuid) AND status='inactive')||'|'||
       (SELECT count(*) FROM public.organization_memberships WHERE organization_id IN ({sql_quote(orgs['a'])}::uuid,{sql_quote(orgs['b'])}::uuid) AND status='active');
""")
                progress("HOSTED_SYNTHETIC_TENANT_CLEANUP=" + ("PASS" if cleaned == "2|0" else "FAIL"))
            except Exception:
                progress("HOSTED_SYNTHETIC_TENANT_CLEANUP=FAIL; ISOLATED_TEST_TENANTS_RETAINED")
        auth_cleanup = bool(identities) and service is not None
        for identity in identities.values():
            try:
                service.auth.admin.update_user_by_id(identity["id"], {"ban_duration": "876000h"})
            except Exception:
                auth_cleanup = False
        progress("HOSTED_SYNTHETIC_AUTH_IDENTITIES=" + ("DEACTIVATED" if auth_cleanup else "CLEANUP_INCOMPLETE"))


if __name__ == "__main__":
    raise SystemExit(main())
