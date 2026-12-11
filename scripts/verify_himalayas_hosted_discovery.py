"""One bounded live Himalayas API -> authenticated Supabase intake check.

Creates one isolated Admin/Viewer synthetic tenant, runs one search page,
verifies the resulting private pending-review records, then deactivates only
that tenant and its memberships. Immutable intake/audit data and Auth rows are
retained. Secrets and listing text are never printed.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)
sys.path.insert(0, str(ROOT))


def sql_run(statement: str, *, read_only: bool = False) -> str:
    dsn = urlsplit(os.environ.get("DATABASE_URL", ""))
    if (dsn.scheme not in {"postgres", "postgresql"} or not dsn.hostname
            or not dsn.username or not dsn.password):
        raise RuntimeError("database configuration missing")
    env = os.environ.copy()
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE"):
        env.pop(key, None)
    env.update({
        "PGHOST": dsn.hostname,
        "PGPORT": str(dsn.port or 5432),
        "PGUSER": unquote(dsn.username),
        "PGPASSWORD": unquote(dsn.password),
        "PGDATABASE": dsn.path.lstrip("/") or "postgres",
        "PGSSLMODE": "require",
    })
    psql = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
    if not psql.is_file():
        raise RuntimeError("approved PostgreSQL client unavailable")
    prefix = "BEGIN READ ONLY; " if read_only else ""
    suffix = " COMMIT;" if read_only else ""
    result = subprocess.run(
        [str(psql), "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-At", "-c", prefix + statement + suffix],
        capture_output=True, text=True, env=env, timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError("isolated hosted fixture SQL operation failed")
    return result.stdout.strip()


def q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def main() -> int:
    required = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL")
    if any(not os.getenv(name, "").strip() for name in required):
        print("HIMALAYAS_HOSTED_DISCOVERY=BLOCKED_MISSING_CONFIGURATION", flush=True)
        return 2
    project_ref = os.environ["SUPABASE_URL"].split("//", 1)[-1].split(".", 1)[0]
    if project_ref != "kpfdhmmocieeejruffuy":
        print("HIMALAYAS_HOSTED_DISCOVERY=BLOCKED_UNEXPECTED_PROJECT", flush=True)
        return 2

    from supabase import create_client

    run_id = uuid.uuid4().hex
    organization_id = str(uuid.uuid4())
    admin_user_id = viewer_user_id = None
    admin_membership_id = str(uuid.uuid4())
    viewer_membership_id = str(uuid.uuid4())
    organization_created = False
    stage = "synthetic Auth creation"
    service = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    public = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])
    tokens: dict[str, str] = {}

    try:
        users = {}
        for role in ("admin", "viewer"):
            email = f"scrapescout-task3-himalayas-{run_id}-{role}@example.invalid"
            password = secrets.token_urlsafe(36)
            created = service.auth.admin.create_user({
                "email": email, "password": password, "email_confirm": True,
                "user_metadata": {"full_name": f"Synthetic Himalayas {role.title()} QA"},
            })
            user = getattr(created, "user", None)
            if user is None or not getattr(user, "id", None):
                raise RuntimeError("synthetic Auth user creation failed")
            users[role] = {"id": str(user.id), "email": email, "password": password}
        admin_user_id = users["admin"]["id"]
        viewer_user_id = users["viewer"]["id"]

        for role in ("admin", "viewer"):
            session = public.auth.sign_in_with_password({
                "email": users[role]["email"], "password": users[role]["password"]
            })
            token = getattr(getattr(session, "session", None), "access_token", None)
            if not token:
                raise RuntimeError("synthetic Auth login failed")
            tokens[role] = token
        print("SYNTHETIC_AUTH_LOGIN=PASS", flush=True)

        admin_email = users["admin"]["email"]
        viewer_email = users["viewer"]["email"]
        slug = f"scrapescout-task3-himalayas-{run_id}"
        full_name_admin = f"Synthetic Himalayas Admin {run_id[:10]}"
        full_name_viewer = f"Synthetic Himalayas Viewer {run_id[:10]}"
        setup_sql = f"""
BEGIN;
INSERT INTO public.users(id,email,full_name,role) VALUES
 ({q(admin_user_id)}::uuid,{q(admin_email)},{q(full_name_admin)},'Viewer'),
 ({q(viewer_user_id)}::uuid,{q(viewer_email)},{q(full_name_viewer)},'Viewer');
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ({q(organization_id)}::uuid,{q(slug)},{q('Synthetic Himalayas QA '+run_id[:10])},'active');
INSERT INTO public.organization_memberships(id,organization_id,user_id,role,status,created_via,invited_by) VALUES
 ({q(admin_membership_id)}::uuid,{q(organization_id)}::uuid,{q(admin_user_id)}::uuid,'admin','active','owner_bootstrap',NULL),
 ({q(viewer_membership_id)}::uuid,{q(organization_id)}::uuid,{q(viewer_user_id)}::uuid,'viewer','active','admin_action',{q(admin_user_id)}::uuid);
INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,after_values)
 SELECT {q(organization_id)}::uuid,id,'user',{q(admin_user_id)}::uuid,
        CASE WHEN user_id={q(admin_user_id)}::uuid THEN 'owner_bootstrap' ELSE 'membership_updated' END,
        jsonb_build_object('role',role,'status',status)
 FROM public.organization_memberships WHERE organization_id={q(organization_id)}::uuid;
COMMIT;
"""
        sql_run(setup_sql)
        organization_created = True
        print("HOSTED_ISOLATED_TENANT_FIXTURE=PASS", flush=True)

        stage = "viewer route denial"
        from fastapi.testclient import TestClient
        # Explicitly open only this child-process test path; the root .env and
        # deployed process remain gated by default.
        os.environ["HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED"] = "true"
        from backend.main import app

        with TestClient(app) as http:
            denied = http.post(
                "/platforms/himalayas/discover",
                headers={"Authorization": "Bearer " + tokens["viewer"]},
                json={"query": "software developer", "max_pages": 1},
            )
            if denied.status_code != 403:
                raise RuntimeError("viewer was not denied automated discovery")
            print("HOSTED_VIEWER_DISCOVERY_DENIAL=PASS", flush=True)

            stage = "bounded live feed request and persistence"
            response = http.post(
                "/platforms/himalayas/discover",
                headers={"Authorization": "Bearer " + tokens["admin"]},
                json={"query": "software developer", "max_pages": 1},
            )
            if response.status_code != 200:
                print(f"HIMALAYAS_PROVIDER_OR_ROUTE=UNAVAILABLE http={response.status_code}", flush=True)
                try:
                    detail = response.json().get("detail")
                except Exception:
                    detail = None
                if detail == "The approved discovery provider is unavailable.":
                    print("HIMALAYAS_PROVIDER_RESULT=UNAVAILABLE", flush=True)
                elif detail == "Organization-scoped discovery persistence is unavailable.":
                    print("HIMALAYAS_PERSISTENCE_RESULT=FAIL", flush=True)
                raise RuntimeError("bounded discovery route did not succeed")
            result = response.json()
            queued_ids = result.get("manual_intake_ids") or []
            queued = result.get("queued_opportunities") or []
            if (result.get("source_name") != "Himalayas"
                    or result.get("run_mode") != "automated"
                    or len(queued_ids) != result.get("records_queued_for_review")
                    or any(row.get("source_name") != "Himalayas" or not row.get("application_link") for row in queued)):
                raise RuntimeError("discovery response failed its source/attribution assertions")
            print("HIMALAYAS_LIVE_HTTP_AND_TENANT_ROUTE=PASS", flush=True)
            print(f"LIVE_RECORDS_NORMALIZED={result.get('records_normalized', 0)}", flush=True)
            print(f"LIVE_RECORDS_QUEUED={len(queued_ids)}", flush=True)
            print(f"LIVE_RECORDS_CLASSIFIER_IRRELEVANT={result.get('records_classifier_irrelevant', 0)}", flush=True)
            print(f"LIVE_RECORDS_INVALID={result.get('records_skipped_invalid', 0)}", flush=True)
            print(f"LIVE_RECORDS_DUPLICATE_IN_BATCH={result.get('records_skipped_duplicate_in_batch', 0)}", flush=True)
            print("LIVE_COMMERCIAL_QUALIFICATION=NOT_RUN_PENDING_REVIEW", flush=True)

        stage = "database persistence readback"
        check_sql = f"""
SELECT
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE organization_id={q(organization_id)}::uuid),
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE organization_id={q(organization_id)}::uuid AND status='pending_review'),
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE organization_id={q(organization_id)}::uuid AND payload->>'source_key'='himalayas' AND payload->>'discovery_mode'='automated'),
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE organization_id={q(organization_id)}::uuid AND (payload ?| ARRAY['client_name','contact_info','personal_email','phone','email'])),
 (SELECT count(*) FROM public.organization_opportunity_associations WHERE organization_id={q(organization_id)}::uuid);
"""
        readback = sql_run(check_sql, read_only=True)
        values = [int(part) for part in readback.split("|")]
        expected_count = int(result.get("records_queued_for_review", 0))
        if values != [expected_count, expected_count, expected_count, 0, 0]:
            raise RuntimeError("hosted pending-review persistence postcondition mismatch")
        print("HOSTED_PENDING_INTAKE_READBACK=PASS", flush=True)
        print("HOSTED_PII_ALLOWLIST=PASS", flush=True)
        print("HOSTED_CANONICAL_ASSOCIATIONS=0 (pending intake is not published)", flush=True)
        print("HIMALAYAS_HOSTED_DISCOVERY=PASS", flush=True)
        return 0
    except Exception as exc:
        print(f"HIMALAYAS_HOSTED_DISCOVERY=FAIL stage={stage} error_type={type(exc).__name__}", flush=True)
        return 1
    finally:
        if organization_created:
            try:
                cleanup = f"""
BEGIN;
UPDATE public.organization_memberships SET status='inactive',updated_at=now()
 WHERE organization_id={q(organization_id)}::uuid AND status='active';
INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,before_values,after_values)
 SELECT {q(organization_id)}::uuid,id,'user',{q(admin_user_id)}::uuid,'membership_updated',
        jsonb_build_object('role',role,'status','active'),jsonb_build_object('role',role,'status','inactive')
 FROM public.organization_memberships WHERE organization_id={q(organization_id)}::uuid
 ON CONFLICT DO NOTHING;
UPDATE public.organizations SET status='inactive',updated_at=now()
 WHERE id={q(organization_id)}::uuid AND slug LIKE 'scrapescout-task3-himalayas-%';
COMMIT;
SELECT (SELECT count(*) FROM public.organizations WHERE id={q(organization_id)}::uuid AND status='inactive')||'|'||
       (SELECT count(*) FROM public.organization_memberships WHERE organization_id={q(organization_id)}::uuid AND status='active');
"""
                status = sql_run(cleanup)
                if status != "1|0":
                    raise RuntimeError("synthetic tenant deactivation postcondition mismatch")
                print("HOSTED_HIMALAYAS_TEST_TENANT_CLEANUP=PASS (inactive; audit retained)", flush=True)
            except Exception:
                print("HOSTED_HIMALAYAS_TEST_TENANT_CLEANUP=FAIL (tenant remains isolated; no rows deleted)", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
