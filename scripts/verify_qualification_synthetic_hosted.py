"""Hosted qualification route verification using disposable synthetic identities.

This runner writes only synthetic Auth users, organizations, memberships,
canonical fixture projects, and qualification history in the configured
Supabase project. It never reads real application records. Test tenants are
deactivated and Auth identities are banned in the finalizer; immutable audit
and qualification history are retained.

Run from the integration workspace with Python 3.13. This is not a migration
runner and does not call Gemini, Truelancer, ScraperAPI, Storage, or providers.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env", override=True)

PROJECT_REF = "kpfdhmmocieeejruffuy"


class SafeHostedError(RuntimeError):
    """A sanitized hosted test diagnostic without connection or row data."""
WEIGHTS = {
    "service_fit": 25,
    "technology_fit": 15,
    "commercial_potential": 20,
    "client_quality": 15,
    "market_potential": 10,
    "engagement_potential": 10,
    "feasibility": 5,
}
RULES = {
    "allowed_services": [
        "web_development", "mobile_applications", "custom_software",
        "saas_development", "ai_ml", "ui_ux",
    ],
    "priority_bands": {"high": 80, "medium": 65, "low": 50},
    "minimum_qualification_score": 65,
    "minimum_description_chars": 40,
    "reject_expired": True,
}


def _sql_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _set_isolated_test_environment() -> None:
    # Only this verification process receives the write gate. Root .env and any
    # hosted application process remain unchanged.
    os.environ["ENVIRONMENT"] = "test"
    os.environ["APP_ENV"] = "test"
    os.environ["AUTH_MODE"] = "supabase"
    os.environ["AUTH_REQUIRED"] = "true"
    os.environ["ALLOW_GUEST_AUTH"] = "false"
    os.environ["PERSISTENCE_MODE"] = "supabase"
    os.environ["SCHEDULER_ENABLED"] = "false"
    os.environ["QUALIFICATION_ATOMIC_RPC_ENABLED"] = "true"
    os.environ["QUALIFICATION_GEMINI_SEMANTICS_ENABLED"] = "false"


def _database_environment() -> dict[str, str]:
    dsn = urlsplit(os.environ.get("DATABASE_URL", ""))
    if dsn.scheme not in {"postgres", "postgresql"} or not all(
        (dsn.hostname, dsn.username, dsn.password, dsn.path)
    ):
        raise RuntimeError("database connection configuration is unavailable")
    user = unquote(dsn.username)
    if PROJECT_REF not in dsn.hostname and not dsn.hostname.endswith("pooler.supabase.com"):
        raise RuntimeError("database target does not match the confirmed project")
    if not user.endswith("." + PROJECT_REF) and not dsn.hostname.startswith("db." + PROJECT_REF + "."):
        raise RuntimeError("database user does not identify the confirmed project")
    env = os.environ.copy()
    for name in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE"):
        env.pop(name, None)
    env.update(
        PGHOST=dsn.hostname,
        PGPORT=str(dsn.port or 5432),
        PGUSER=user,
        PGPASSWORD=unquote(dsn.password),
        PGDATABASE=dsn.path.lstrip("/").split("/", 1)[0],
        PGSSLMODE="require",
    )
    return env


def _sql(statement: str, *, read_only: bool = False) -> str:
    psql = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
    if not psql.is_file():
        raise RuntimeError("PostgreSQL 17 psql is unavailable")
    wrapped = ("BEGIN READ ONLY; " + statement + " COMMIT;") if read_only else statement
    result = subprocess.run(
        [str(psql), "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-At", "-c", wrapped],
        capture_output=True,
        text=True,
        env=_database_environment(),
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        # Keep the useful PostgreSQL error class/message, but redact SQL string
        # literals and never emit DETAIL/CONTEXT or connection information.
        first_error = next(
            (line for line in result.stderr.splitlines() if line.startswith("ERROR:")),
            "ERROR: database operation failed",
        )
        safe_error = re.sub(r"'(?:''|[^'])*'", "'[redacted]'", first_error)
        raise SafeHostedError(safe_error[:240])
    return result.stdout.strip()


def _load_app_and_clients():
    from supabase import create_client

    url = os.environ["SUPABASE_URL"].rstrip("/")
    service = create_client(url, os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    public = create_client(url, os.environ["SUPABASE_ANON_KEY"])
    from backend.main import app
    from src.platforms.router import configure_platform_client

    configure_platform_client(service)
    return app, service, public


def _create_identity(service, public, run_id: str, role_label: str) -> dict[str, str]:
    email = f"scrapescout-qual-{run_id}-{role_label}@example.invalid"
    password = secrets.token_urlsafe(36)
    response = service.auth.admin.create_user({
        "email": email,
        "password": password,
        "email_confirm": True,
        "user_metadata": {"full_name": f"Synthetic Qualification {role_label.title()}"},
    })
    user = getattr(response, "user", None)
    user_id = getattr(user, "id", None) if user is not None else None
    if not user_id:
        raise RuntimeError("synthetic Auth identity creation failed")
    session_response = public.auth.sign_in_with_password({"email": email, "password": password})
    session = getattr(session_response, "session", None)
    token = getattr(session, "access_token", None) if session is not None else None
    if not isinstance(token, str) or not token:
        raise RuntimeError("synthetic Auth sign-in failed")
    return {"id": str(user_id), "email": email, "token": token}


def _setup_sql(run_id, org_a, org_b, users, memberships, associations, projects):
    lines = ["BEGIN;"]
    for label in ("admin_a", "viewer_a", "admin_b"):
        u = users[label]
        lines.append(
            "INSERT INTO public.users(id,email,full_name,role) VALUES ("
            f"{_sql_quote(u['id'])}::uuid,{_sql_quote(u['email'])},"
            f"{_sql_quote('Synthetic qualification '+label+' '+run_id[:8])},'Viewer');"
        )
    lines += [
        "INSERT INTO public.organizations(id,slug,name,status) VALUES "
        f"({_sql_quote(org_a)}::uuid,{_sql_quote('scrapescout-qual-'+run_id+'-a')},"
        f"{_sql_quote('Synthetic qualification '+run_id[:8]+' A')},'active'),"
        f"({_sql_quote(org_b)}::uuid,{_sql_quote('scrapescout-qual-'+run_id+'-b')},"
        f"{_sql_quote('Synthetic qualification '+run_id[:8]+' B')},'active');",
        "INSERT INTO public.organization_memberships(id,organization_id,user_id,role,status,created_via,invited_by) VALUES "
        f"({_sql_quote(memberships['admin_a'])}::uuid,{_sql_quote(org_a)}::uuid,{_sql_quote(users['admin_a']['id'])}::uuid,'admin','active','owner_bootstrap',NULL),"
        f"({_sql_quote(memberships['viewer_a'])}::uuid,{_sql_quote(org_a)}::uuid,{_sql_quote(users['viewer_a']['id'])}::uuid,'viewer','active','admin_action',{_sql_quote(users['admin_a']['id'])}::uuid),"
        f"({_sql_quote(memberships['admin_b'])}::uuid,{_sql_quote(org_b)}::uuid,{_sql_quote(users['admin_b']['id'])}::uuid,'admin','active','owner_bootstrap',NULL);",
        "INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,after_values) "
        f"SELECT organization_id,id,'user',{_sql_quote(users['admin_a']['id'])}::uuid,'owner_bootstrap',"
        "jsonb_build_object('role',role,'status',status) FROM public.organization_memberships "
        f"WHERE organization_id={_sql_quote(org_a)}::uuid;",
        "INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,after_values) "
        f"SELECT organization_id,id,'user',{_sql_quote(users['admin_b']['id'])}::uuid,'owner_bootstrap',"
        "jsonb_build_object('role',role,'status',status) FROM public.organization_memberships "
        f"WHERE organization_id={_sql_quote(org_b)}::uuid;",
    ]
    for index, project_id in enumerate(projects):
        slug = run_id + ("-approved" if index == 0 else "-rejected")
        title = "Synthetic QA web application " + slug[-16:]
        description = (
            "Synthetic validation only: develop a web application for a fictional workflow. "
            "No client, commercial, market, or delivery facts are represented."
        )
        lines.append(
            "INSERT INTO public.projects(id,title,description,original_url) VALUES ("
            f"{_sql_quote(project_id)}::uuid,{_sql_quote(title)},{_sql_quote(description)},"
            f"{_sql_quote('https://www.truelancer.com/freelance-project/scrapescout-synthetic-'+slug)});"
        )
        lines.append(
            "INSERT INTO public.organization_opportunity_associations(id,organization_id,canonical_project_id,linked_by,idempotency_key) VALUES ("
            f"{_sql_quote(associations[index])}::uuid,{_sql_quote(org_a)}::uuid,{_sql_quote(project_id)}::uuid,"
            f"{_sql_quote(users['admin_a']['id'])}::uuid,{_sql_quote('synthetic-qualification-'+run_id+'-'+str(index))});"
        )
    lines.append("COMMIT;")
    return "\n".join(lines)


def _after_restart(manifest_path: Path) -> int:
    _set_isolated_test_environment()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    app, _service, _public = _load_app_and_clients()
    from fastapi.testclient import TestClient

    headers = {"Authorization": "Bearer " + manifest["admin_token"]}
    with TestClient(app) as client:
        config = client.get("/platforms/qualification/config", headers=headers)
        history_a = client.get(
            f"/platforms/associations/{manifest['association_a']}/qualification/history",
            headers=headers,
        )
        history_b = client.get(
            f"/platforms/associations/{manifest['association_b']}/qualification/history",
            headers=headers,
        )
    if config.status_code != 200 or config.json().get("configuration", {}).get("version") != 2:
        print("HOSTED_FRESH_PROCESS_CONFIG_READBACK=FAIL", flush=True)
        return 1
    if history_a.status_code != 200 or len(history_a.json().get("items", [])) != 2:
        print("HOSTED_FRESH_PROCESS_HISTORY_A_READBACK=FAIL", flush=True)
        return 1
    if history_b.status_code != 200 or len(history_b.json().get("items", [])) != 2:
        print("HOSTED_FRESH_PROCESS_HISTORY_B_READBACK=FAIL", flush=True)
        return 1
    print("HOSTED_FRESH_PROCESS_CONFIG_READBACK=PASS", flush=True)
    print("HOSTED_FRESH_PROCESS_HISTORY_READBACK=PASS", flush=True)
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--after-restart":
        return _after_restart(Path(sys.argv[2]))

    _set_isolated_test_environment()
    required = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL")
    if any(not os.getenv(name, "").strip() for name in required):
        print("HOSTED_QUALIFICATION=BLOCKED_CONFIGURATION", flush=True)
        return 2
    parsed = urlsplit(os.environ["SUPABASE_URL"])
    if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.startswith(PROJECT_REF + "."):
        print("HOSTED_QUALIFICATION=BLOCKED_PROJECT_MISMATCH", flush=True)
        return 2

    run_id = uuid.uuid4().hex
    organization_a, organization_b = str(uuid.uuid4()), str(uuid.uuid4())
    membership_ids = {name: str(uuid.uuid4()) for name in ("admin_a", "viewer_a", "admin_b")}
    association_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    project_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    users: dict[str, dict[str, str]] = {}
    organization_created = False
    app = service = public = None
    temp_manifest: Path | None = None

    try:
        app, service, public = _load_app_and_clients()
        for label in ("admin_a", "viewer_a", "admin_b"):
            users[label] = _create_identity(service, public, run_id, label)
        print("HOSTED_SYNTHETIC_AUTH_USERS=3_CREATED", flush=True)

        print("HOSTED_SYNTHETIC_FIXTURE_SETUP=START", flush=True)
        _sql(_setup_sql(run_id, organization_a, organization_b, users,
                        membership_ids, association_ids, project_ids))
        organization_created = True
        print("HOSTED_SYNTHETIC_TENANTS=2_ISOLATED", flush=True)

        from fastapi.testclient import TestClient

        admin_headers = {"Authorization": "Bearer " + users["admin_a"]["token"]}
        viewer_headers = {"Authorization": "Bearer " + users["viewer_a"]["token"]}
        cross_tenant_headers = {"Authorization": "Bearer " + users["admin_b"]["token"]}
        config_payload = {
            "expected_version": 0,
            "mandatory_eligibility_rules": RULES,
            "commercial_scoring_weights": WEIGHTS,
            "enabled": True,
            "idempotency_key": "synthetic-qualification-config-" + run_id,
        }
        config_path = "/platforms/qualification/config"
        with TestClient(app) as client:
            config_write = client.put(config_path, headers=admin_headers, json=config_payload)
            if config_write.status_code != 200:
                raise RuntimeError(f"synthetic Admin config write failed ({config_write.status_code})")
            if config_write.json().get("configuration", {}).get("version") != 1:
                raise RuntimeError("synthetic qualification config version did not start at one")
            config_retry = client.put(config_path, headers=admin_headers, json=config_payload)
            if config_retry.status_code != 200 or config_retry.json().get("configuration", {}).get("version") != 1:
                raise RuntimeError("same-key hosted configuration retry was not idempotent")
            if client.put(config_path, headers=viewer_headers, json=config_payload).status_code != 403:
                raise RuntimeError("Viewer configuration write was not denied")
            print("HOSTED_QUALIFICATION_CONFIG_ADMIN_AND_VIEWER=PASS", flush=True)

            eval_path_a = f"/platforms/associations/{association_ids[0]}/qualification/evaluate"
            eval_key_a = "synthetic-qualification-eval-a-" + run_id
            evaluation_a = {"idempotency_key": eval_key_a}
            first_pending = client.post(eval_path_a, headers=admin_headers, json=evaluation_a)
            retry_pending = client.post(eval_path_a, headers=admin_headers, json=evaluation_a)
            if first_pending.status_code != 200 or retry_pending.status_code != 200:
                raise RuntimeError("hosted pending evaluation request failed")
            pending_decision = first_pending.json().get("evaluation", {})
            if (pending_decision.get("eligibility", {}).get("status") != "eligible"
                    or pending_decision.get("qualification", {}).get("status") != "pending"
                    or pending_decision.get("qualification", {}).get("score") is not None
                    or first_pending.json().get("association", {}).get("qualifying_status") != "pending"):
                raise RuntimeError("incomplete evidence did not remain pending")
            if retry_pending.json().get("evaluation") != pending_decision:
                raise RuntimeError("same-version hosted evaluation retry was not stable")
            print("HOSTED_QUALIFICATION_PENDING_AND_IDEMPOTENCY=PASS", flush=True)

            criteria_names = [
                "technology_fit", "commercial_potential", "client_quality",
                "market_potential", "engagement_potential", "feasibility",
            ]
            def evidence_payload(prefix: str, score: int) -> dict:
                return {
                    "idempotency_key": prefix + run_id,
                    "criteria": {
                        name: {
                            "score": score,
                            "rationale": "Synthetic QA evidence validates the configured scoring workflow only.",
                            "source_type": "manual_analysis",
                            "source_reference": f"synthetic-qa://{run_id}/{name}",
                        }
                        for name in criteria_names
                    },
                }

            evidence_path_a = f"/platforms/associations/{association_ids[0]}/qualification/evidence"
            evidence_a = evidence_payload("synthetic-qualification-evidence-a-", 80)
            approved = client.post(evidence_path_a, headers=admin_headers, json=evidence_a)
            if approved.status_code != 200:
                print(f"HOSTED_ADMIN_EVIDENCE_HTTP={approved.status_code}", flush=True)
                raise RuntimeError(f"authorized synthetic evidence write failed ({approved.status_code})")
            approved_eval = approved.json().get("evaluation", {})
            if (approved_eval.get("qualification", {}).get("status") != "approved"
                    or approved_eval.get("qualification", {}).get("score") != 80.0
                    or approved.json().get("association", {}).get("qualification_config_version") != 1):
                print(
                    "HOSTED_ADMIN_EVIDENCE_DECISION="
                    f"{approved_eval.get('eligibility', {}).get('status')}|"
                    f"{approved_eval.get('qualification', {}).get('status')}|"
                    f"{approved_eval.get('qualification', {}).get('score')}",
                    flush=True,
                )
                raise RuntimeError("complete synthetic evidence did not produce the expected approved score")
            if client.post(evidence_path_a, headers=viewer_headers, json=evidence_a).status_code != 403:
                raise RuntimeError("Viewer evidence submission was not denied")
            print("HOSTED_ADMIN_EVIDENCE_AND_APPROVED_SCORE=PASS", flush=True)

            eval_path_b = f"/platforms/associations/{association_ids[1]}/qualification/evaluate"
            pending_b = client.post(
                eval_path_b, headers=admin_headers,
                json={"idempotency_key": "synthetic-qualification-eval-b-" + run_id},
            )
            if pending_b.status_code != 200:
                raise RuntimeError("second synthetic pending evaluation failed")
            evidence_b = client.post(
                f"/platforms/associations/{association_ids[1]}/qualification/evidence",
                headers=admin_headers,
                json=evidence_payload("synthetic-qualification-evidence-b-", 30),
            )
            if evidence_b.status_code != 200:
                print(f"HOSTED_REJECTED_EVIDENCE_HTTP={evidence_b.status_code}", flush=True)
                raise RuntimeError("synthetic rejected evidence operation failed")
            rejected_eval = evidence_b.json().get("evaluation", {})
            if (rejected_eval.get("qualification", {}).get("status") != "rejected"
                    or rejected_eval.get("qualification", {}).get("score") != 42.5):
                print(
                    "HOSTED_REJECTED_EVIDENCE_DECISION="
                    f"{rejected_eval.get('eligibility', {}).get('status')}|"
                    f"{rejected_eval.get('qualification', {}).get('status')}|"
                    f"{rejected_eval.get('qualification', {}).get('score')}",
                    flush=True,
                )
                raise RuntimeError("weak synthetic evidence did not produce the expected rejection")
            print("HOSTED_QUALIFICATION_REJECTED_SCORE=PASS", flush=True)

            if client.post(eval_path_a, headers=viewer_headers, json=evaluation_a).status_code != 403:
                raise RuntimeError("Viewer evaluation was not denied")
            if client.post(eval_path_a, headers=cross_tenant_headers, json=evaluation_a).status_code != 404:
                raise RuntimeError("cross-organization evaluation was not denied")
            if client.get(
                f"/platforms/associations/{association_ids[0]}/qualification/history",
                headers=cross_tenant_headers,
            ).status_code != 404:
                raise RuntimeError("cross-organization history read was not denied")
            if client.post(eval_path_a, headers={"Authorization": "Bearer invalid"}, json=evaluation_a).status_code != 401:
                raise RuntimeError("invalid token was not rejected")
            print("HOSTED_QUALIFICATION_ROLE_TENANT_TOKEN_DENIALS=PASS", flush=True)

            history_a = client.get(
                f"/platforms/associations/{association_ids[0]}/qualification/history",
                headers=admin_headers,
            )
            history_b = client.get(
                f"/platforms/associations/{association_ids[1]}/qualification/history",
                headers=admin_headers,
            )
            if (history_a.status_code != 200 or len(history_a.json().get("items", [])) != 2
                    or history_b.status_code != 200 or len(history_b.json().get("items", [])) != 2):
                print(
                    "HOSTED_QUALIFICATION_HISTORY_COUNTS="
                    f"{history_a.status_code}:{len(history_a.json().get('items', []))}|"
                    f"{history_b.status_code}:{len(history_b.json().get('items', []))}",
                    flush=True,
                )
                raise RuntimeError("hosted qualification history did not persist expected entries")

            config_v2 = dict(config_payload)
            config_v2.update({
                "expected_version": 1,
                "idempotency_key": "synthetic-qualification-config-v2-" + run_id,
            })
            update_config = client.put(config_path, headers=admin_headers, json=config_v2)
            if update_config.status_code != 200 or update_config.json().get("configuration", {}).get("version") != 2:
                print(
                    "HOSTED_QUALIFICATION_CONFIG_V2="
                    f"{update_config.status_code}:{update_config.json().get('configuration', {}).get('version')}",
                    flush=True,
                )
                raise RuntimeError("hosted qualification config version did not advance")
            conflict = client.post(eval_path_a, headers=admin_headers, json=evaluation_a)
            if conflict.status_code != 409:
                print(f"HOSTED_QUALIFICATION_VERSION_REPLAY_HTTP={conflict.status_code}", flush=True)
                raise RuntimeError("migration 15 configuration-version idempotency conflict was not rejected")
            print("HOSTED_CONFIG_VERSION_HISTORY_AND_IDEMPOTENCY_CONFLICT=PASS", flush=True)

        readback = _sql(
            "SELECT concat_ws('|',"
            f"(SELECT count(*) FROM public.organization_qualification_configs WHERE organization_id={_sql_quote(organization_a)}::uuid AND version=2 AND enabled),"
            f"(SELECT count(*) FROM public.organization_qualification_config_history WHERE organization_id={_sql_quote(organization_a)}::uuid AND to_version IN (1,2)),"
            f"(SELECT count(*) FROM public.opportunity_qualification_history WHERE organization_id={_sql_quote(organization_a)}::uuid AND association_id={_sql_quote(association_ids[0])}::uuid),"
            f"(SELECT count(*) FROM public.opportunity_qualification_history WHERE organization_id={_sql_quote(organization_a)}::uuid AND association_id={_sql_quote(association_ids[1])}::uuid),"
            f"(SELECT count(*) FROM public.opportunity_qualification_history WHERE organization_id={_sql_quote(organization_a)}::uuid AND after_state #>> '{{evaluation,criteria,client_quality,provenance,reviewer_id}}'={_sql_quote(users['admin_a']['id'])})"
            ")",
            read_only=True,
        )
        if readback != "1|2|2|2|2":
            print(f"HOSTED_QUALIFICATION_AUDIT_COUNTS={readback}", flush=True)
            raise RuntimeError("read-only qualification/configuration audit verification failed")
        print("HOSTED_QUALIFICATION_AUDIT_READBACK=PASS", flush=True)

        manifest = {
            "admin_token": users["admin_a"]["token"],
            "association_a": association_ids[0],
            "association_b": association_ids[1],
        }
        fd, manifest_name = tempfile.mkstemp(prefix="scrapescout-qualification-restart-", suffix=".json")
        temp_manifest = Path(manifest_name)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)
        try:
            os.chmod(temp_manifest, 0o600)
        except OSError:
            pass
        restarted = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--after-restart", str(temp_manifest)],
            capture_output=True,
            text=True,
            env=os.environ.copy(),
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if restarted.returncode != 0 or "HOSTED_FRESH_PROCESS_HISTORY_READBACK=PASS" not in restarted.stdout:
            print(f"HOSTED_FRESH_PROCESS_EXIT={restarted.returncode}", flush=True)
            for line in restarted.stdout.splitlines():
                if line.startswith("HOSTED_FRESH_PROCESS_"):
                    print(line, flush=True)
            raise RuntimeError("fresh backend process did not verify hosted qualification persistence")
        # Child output is intentionally limited to result labels, never tokens or records.
        for line in restarted.stdout.splitlines():
            if line.startswith("HOSTED_FRESH_PROCESS_"):
                print(line, flush=True)
        print("HOSTED_QUALIFICATION_SYNTHETIC_VALIDATION=PASS", flush=True)
        return 0
    except SafeHostedError as exc:
        print(f"HOSTED_QUALIFICATION_SYNTHETIC_VALIDATION=FAIL {exc}", flush=True)
        return 1
    except Exception as exc:
        print(f"HOSTED_QUALIFICATION_SYNTHETIC_VALIDATION=FAIL error_type={type(exc).__name__}", flush=True)
        return 1
    finally:
        if temp_manifest is not None:
            try:
                temp_manifest.unlink(missing_ok=True)
            except OSError:
                pass
        if organization_created:
            try:
                actor_for = {organization_a: users["admin_a"]["id"], organization_b: users["admin_b"]["id"]}
                cleanup_values = ",".join(
                    f"({_sql_quote(org)}::uuid,{_sql_quote(actor)}::uuid)"
                    for org, actor in actor_for.items()
                )
                cleanup = f"""
BEGIN;
WITH actors(organization_id,actor_id) AS (VALUES {cleanup_values}), changed AS (
 UPDATE public.organization_memberships AS m SET status='inactive',updated_at=pg_catalog.now()
 FROM actors AS a WHERE m.organization_id=a.organization_id AND m.status='active'
 RETURNING m.id,m.organization_id,m.user_id,m.role,a.actor_id
)
INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,before_values,after_values)
SELECT organization_id,id,'user',actor_id,'membership_updated',
       jsonb_build_object('role',role,'status','active'),
       jsonb_build_object('role',role,'status','inactive') FROM changed
ON CONFLICT DO NOTHING;
UPDATE public.organizations SET status='inactive',updated_at=pg_catalog.now()
 WHERE id IN ({_sql_quote(organization_a)}::uuid,{_sql_quote(organization_b)}::uuid)
   AND slug LIKE 'scrapescout-qual-%';
COMMIT;
SELECT (SELECT count(*) FROM public.organizations WHERE id IN ({_sql_quote(organization_a)}::uuid,{_sql_quote(organization_b)}::uuid) AND status='inactive')||'|'||
       (SELECT count(*) FROM public.organization_memberships WHERE organization_id IN ({_sql_quote(organization_a)}::uuid,{_sql_quote(organization_b)}::uuid) AND status='active');
"""
                if _sql(cleanup) == "2|0":
                    print("HOSTED_SYNTHETIC_TENANT_CLEANUP=PASS (inactive; audit retained)", flush=True)
                else:
                    print("HOSTED_SYNTHETIC_TENANT_CLEANUP=FAIL (isolated tenant state retained)", flush=True)
            except Exception:
                print("HOSTED_SYNTHETIC_TENANT_CLEANUP=FAIL (isolated tenant state retained)", flush=True)
        auth_cleanup_ok = bool(users)
        for identity in users.values():
            try:
                if service is not None:
                    service.auth.admin.update_user_by_id(
                        identity["id"], {"ban_duration": "876000h"}
                    )
                else:
                    auth_cleanup_ok = False
            except Exception:
                auth_cleanup_ok = False
                print("HOSTED_SYNTHETIC_AUTH_DEACTIVATION=FAIL", flush=True)
        if auth_cleanup_ok:
            print("HOSTED_SYNTHETIC_AUTH_DEACTIVATION=PASS (test identities banned)", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
