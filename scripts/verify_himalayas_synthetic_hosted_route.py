"""Exercise the real authenticated platform route with synthetic feed data.

The adapter is replaced only inside this verification process so no external
provider is called. Authentication, tenant resolution, PostgREST RPC writes,
idempotency, readback and tenant deactivation use the actual hosted project.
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
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env", override=True)


def q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def sql_run(statement: str, *, read_only: bool = False) -> str:
    dsn = urlsplit(os.environ.get("DATABASE_URL", ""))
    if dsn.scheme not in {"postgres", "postgresql"} or not all(
        (dsn.hostname, dsn.username, dsn.password)
    ):
        raise RuntimeError("database configuration missing")
    env = os.environ.copy()
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE"):
        env.pop(key, None)
    env.update(
        PGHOST=dsn.hostname,
        PGPORT=str(dsn.port or 5432),
        PGUSER=unquote(dsn.username),
        PGPASSWORD=unquote(dsn.password),
        PGDATABASE=dsn.path.lstrip("/") or "postgres",
        PGSSLMODE="require",
    )
    psql = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
    if not psql.is_file():
        raise RuntimeError("approved PostgreSQL client unavailable")
    prefix = "BEGIN READ ONLY; " if read_only else ""
    suffix = " COMMIT;" if read_only else ""
    result = subprocess.run(
        [str(psql), "-X", "-q", "-w", "-v", "ON_ERROR_STOP=1", "-At", "-c", prefix + statement + suffix],
        capture_output=True,
        text=True,
        env=env,
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError("hosted synthetic fixture SQL failed")
    return result.stdout.strip()


class _ObservedRPC:
    def __init__(self, inner, expected_organization_id: str | None):
        self._inner = inner
        self._expected_organization_id = expected_organization_id

    def execute(self):
        response = self._inner.execute()
        error = getattr(response, "error", None)
        code = getattr(error, "code", None) if error is not None else None
        if isinstance(code, str) and code.isascii() and code.isalnum() and len(code) <= 8:
            print(f"HOSTED_RPC_ERROR_CODE={code}", flush=True)
        if error is None:
            data = getattr(response, "data", None)
            if isinstance(data, list):
                shape = f"list:{len(data)}"
                first = data[0] if data and isinstance(data[0], dict) else None
            elif isinstance(data, dict):
                shape, first = "dict", data
            elif data is None:
                shape, first = "none", None
            else:
                shape, first = type(data).__name__, None
            organization_match = bool(
                first is not None
                and str(first.get("organization_id")) == str(self._expected_organization_id)
            )
            print(f"HOSTED_RPC_RESPONSE_SHAPE={shape}|organization_match={organization_match}", flush=True)
        return response


class _ObservedClient:
    def __init__(self, client):
        self._client = client

    def table(self, *args, **kwargs):
        return self._client.table(*args, **kwargs)

    def rpc(self, *args, **kwargs):
        params = args[1] if len(args) > 1 and isinstance(args[1], dict) else kwargs.get("params")
        organization_id = params.get("p_organization_id") if isinstance(params, dict) else None
        return _ObservedRPC(self._client.rpc(*args, **kwargs), organization_id)


def main() -> int:
    required = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL")
    if any(not os.getenv(name, "").strip() for name in required):
        print("SYNTHETIC_HOSTED_ROUTE=BLOCKED_MISSING_CONFIGURATION")
        return 2
    project_ref = os.environ["SUPABASE_URL"].split("//", 1)[-1].split(".", 1)[0]
    if project_ref != "kpfdhmmocieeejruffuy":
        print("SYNTHETIC_HOSTED_ROUTE=BLOCKED_UNEXPECTED_PROJECT")
        return 2

    from supabase import create_client

    run_id = uuid.uuid4().hex
    organization_id = str(uuid.uuid4())
    admin_membership_id = str(uuid.uuid4())
    viewer_membership_id = str(uuid.uuid4())
    organization_created = False
    admin_user_id = viewer_user_id = None
    service = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    public = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])

    try:
        users = {}
        for role in ("admin", "viewer"):
            email = f"scrapescout-task3-route-{run_id}-{role}@example.invalid"
            password = secrets.token_urlsafe(36)
            created = service.auth.admin.create_user({
                "email": email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"full_name": f"Synthetic Route {role.title()} QA"},
            })
            user = getattr(created, "user", None)
            if user is None or not getattr(user, "id", None):
                raise RuntimeError("synthetic Auth user creation failed")
            session = public.auth.sign_in_with_password({"email": email, "password": password})
            token = getattr(getattr(session, "session", None), "access_token", None)
            if not token:
                raise RuntimeError("synthetic Auth login failed")
            users[role] = {"id": str(user.id), "email": email, "token": token}

        admin_user_id, viewer_user_id = users["admin"]["id"], users["viewer"]["id"]
        slug = f"scrapescout-task3-route-{run_id}"
        setup = f"""
BEGIN;
INSERT INTO public.users(id,email,full_name,role) VALUES
 ({q(admin_user_id)}::uuid,{q(users['admin']['email'])},{q('Synthetic Route Admin '+run_id[:10])},'Viewer'),
 ({q(viewer_user_id)}::uuid,{q(users['viewer']['email'])},{q('Synthetic Route Viewer '+run_id[:10])},'Viewer');
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ({q(organization_id)}::uuid,{q(slug)},{q('Synthetic Task3 Route '+run_id[:10])},'active');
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
        sql_run(setup)
        organization_created = True
        print("SYNTHETIC_HOSTED_FIXTURE=PASS", flush=True)

        from backend.main import app
        # main.py registers the backend-directory ``src`` namespace. Use that
        # exact module object for dependency overrides; importing backend.src
        # here would create a second router module and silently miss the route.
        from src.extraction_schema import ExtractedProject
        from src.platforms.himalayas_adapter import build_himalayas_profile
        from src.platforms.models import DiscoveryResult
        from src.platforms.registry import PlatformRegistry
        from src.platforms import router as platform_router
        from src.platforms.router import get_platform_registry, configure_platform_client
        from fastapi.testclient import TestClient

        class SyntheticAdapter:
            platform_key = "himalayas"
            display_name = "Himalayas"
            source_name = "Himalayas"
            profile = build_himalayas_profile()

            def discover(self, **kwargs):
                print("SYNTHETIC_ADAPTER_CALLED=PASS", flush=True)
                return DiscoveryResult(
                    platform_key="himalayas",
                    source_name="Himalayas",
                    mode="automated",
                    projects=[ExtractedProject(
                        title="Synthetic hosted persistence verification",
                        description="Synthetic QA record only; not a live listing.",
                        budget=None,
                        currency=None,
                        posted_date=None,
                        deadline=None,
                        technologies=["Python"],
                        project_type="Web",
                        source_name="Himalayas",
                        original_url=f"https://himalayas.app/jobs/scrapescout-synthetic-{run_id}",
                        category="Software",
                        confidence_score=0.91,
                        is_relevant=True,
                    )],
                )

        registry = PlatformRegistry()
        registry.register(SyntheticAdapter())
        app.dependency_overrides[get_platform_registry] = lambda: registry
        # Keep the real get_platform_opportunity_repository dependency and its
        # trusted membership context; inject only the actual hosted client.
        observed_client = _ObservedClient(service)
        configure_platform_client(observed_client)
        registered_discovery = next(
            route for included in app.routes if type(included).__name__ == "_IncludedRouter"
            for route in included.original_router.routes
            if getattr(route, "path", None) == "/platforms/{platform_key}/discover"
        )
        same_dependency_module = (
            registered_discovery.endpoint.__globals__.get("get_platform_opportunity_repository")
            is platform_router.get_platform_opportunity_repository
        )
        print(
            "SYNTHETIC_ROUTE_BINDINGS="
            f"dependency_module_match:{same_dependency_module}|"
            f"client_configured:{platform_router._platform_client is observed_client}",
            flush=True,
        )
        os.environ["HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED"] = "true"

        with TestClient(app) as http:
            viewer = http.post(
                "/platforms/himalayas/discover",
                headers={"Authorization": "Bearer " + users["viewer"]["token"]},
                json={"query": "synthetic hosted QA", "max_pages": 1},
            )
            if viewer.status_code != 403:
                raise RuntimeError(f"viewer denial failed ({viewer.status_code})")
            print("SYNTHETIC_ROUTE_VIEWER_DENIAL=PASS", flush=True)

            headers = {"Authorization": "Bearer " + users["admin"]["token"]}
            first = http.post("/platforms/himalayas/discover", headers=headers,
                              json={"query": "synthetic hosted QA", "max_pages": 1})
            if first.status_code != 200:
                detail = first.json().get("detail") if first.headers.get("content-type", "").startswith("application/json") else None
                print(f"SYNTHETIC_ROUTE_ADMIN=FAIL http={first.status_code} detail={detail}", flush=True)
                return 1
            second = http.post("/platforms/himalayas/discover", headers=headers,
                               json={"query": "synthetic hosted QA", "max_pages": 1})
            if second.status_code != 200:
                raise RuntimeError(f"idempotent repeat failed ({second.status_code})")
            first_body, second_body = first.json(), second.json()
            print(
                "SYNTHETIC_ROUTE_COUNTS="
                f"normalized:{first_body.get('records_normalized')}|"
                f"queued:{first_body.get('records_queued_for_review')}|"
                f"irrelevant:{first_body.get('records_classifier_irrelevant')}",
                flush=True,
            )
            if len(first_body.get("manual_intake_ids") or []) != 1:
                raise RuntimeError("synthetic route did not queue the expected relevant item")
            if first_body["manual_intake_ids"] != second_body["manual_intake_ids"]:
                raise RuntimeError("hosted idempotency did not return the same intake")
            print("SYNTHETIC_ROUTE_ADMIN=PASS", flush=True)
            print("SYNTHETIC_ROUTE_IDEMPOTENCY=PASS", flush=True)

        intake_id = first.json()["manual_intake_ids"][0]
        check = sql_run(f"""
SELECT concat_ws('|',
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE id={q(intake_id)}::uuid AND organization_id={q(organization_id)}::uuid AND status='pending_review'),
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE organization_id={q(organization_id)}::uuid),
 (SELECT count(*) FROM public.manual_opportunity_audit_events WHERE organization_id={q(organization_id)}::uuid AND action='submitted'),
 (SELECT count(*) FROM public.manual_opportunity_intakes WHERE organization_id={q(organization_id)}::uuid AND payload ?| ARRAY['client_name','contact_info','personal_email','phone','email'])
)
""", read_only=True)
        if check != "1|1|1|0":
            raise RuntimeError("synthetic hosted persistence readback failed")
        print("SYNTHETIC_HOSTED_RPC_READBACK=PASS", flush=True)
        print("SYNTHETIC_HOSTED_AUDIT=PASS", flush=True)
        print("SYNTHETIC_HOSTED_PII_ALLOWLIST=PASS", flush=True)
        print("SYNTHETIC_HIMALAYAS_ROUTE=PASS", flush=True)
        return 0
    except Exception as exc:
        print(f"SYNTHETIC_HIMALAYAS_ROUTE=FAIL error_type={type(exc).__name__}", flush=True)
        return 1
    finally:
        try:
            if organization_created:
                cleanup = f"""
BEGIN;
UPDATE public.organization_memberships SET status='inactive',updated_at=now()
 WHERE organization_id={q(organization_id)}::uuid AND status='active';
INSERT INTO public.membership_audit(organization_id,target_membership_id,actor_type,actor_user_id,action,before_values,after_values)
 SELECT organization_id,id,'user',{q(admin_user_id)}::uuid,'membership_updated',
        jsonb_build_object('role',role,'status','active'),jsonb_build_object('role',role,'status','inactive')
 FROM public.organization_memberships WHERE organization_id={q(organization_id)}::uuid
 ON CONFLICT DO NOTHING;
UPDATE public.organizations SET status='inactive',updated_at=now()
 WHERE id={q(organization_id)}::uuid AND slug LIKE 'scrapescout-task3-route-%';
COMMIT;
SELECT (SELECT count(*) FROM public.organizations WHERE id={q(organization_id)}::uuid AND status='inactive')||'|'||
       (SELECT count(*) FROM public.organization_memberships WHERE organization_id={q(organization_id)}::uuid AND status='active');
"""
                if sql_run(cleanup) == "1|0":
                    print("SYNTHETIC_HOSTED_TENANT_CLEANUP=PASS (inactive; audit retained)", flush=True)
                else:
                    print("SYNTHETIC_HOSTED_TENANT_CLEANUP=FAIL (tenant remains isolated)", flush=True)
        except Exception:
            print("SYNTHETIC_HOSTED_TENANT_CLEANUP=FAIL (tenant remains isolated)", flush=True)

        os.environ.pop("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", None)
        try:
            from src.platforms.router import get_platform_registry
            app.dependency_overrides.pop(get_platform_registry, None)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
