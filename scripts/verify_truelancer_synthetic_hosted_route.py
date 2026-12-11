"""Validate fetch-first Truelancer persistence using synthetic HTML only.

Authentication, membership resolution, PostgREST reads, the hosted intake RPC,
and database readback are real. The platform adapter is the existing
TruelancerAdapter/parser with an injected fixture fetcher. HTTP egress is
restricted to the confirmed Supabase host and the in-process TestClient host.
The script never calls Truelancer, ScraperAPI, Gemini, or another provider.

Synthetic organizations and Auth users are deactivated in a finally block.
Private intake and append-only audit rows remain isolated in those inactive
tenants for auditability; no canonical project or organization association is
created.

Run from the integration workspace with Python 3.13:
  C:\\Python313\\python.exe scripts\\verify_truelancer_synthetic_hosted_route.py
Use --preflight-only for an offline parser/fixture check.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

PROJECT_REF = "kpfdhmmocieeejruffuy"
START_URL = "https://www.truelancer.com/freelance-jobs"
VALID_CASES = (
    ("relevant", "Synthetic website development for a fictional booking flow",
     "Develop a fictional website booking workflow with no real client data.", ["React"]),
    ("relevant", "Build synthetic web application for a fictional inventory",
     "Build a web application for synthetic inventory records.", ["Python"]),
    ("relevant", "Synthetic mobile app implementation for a demo workflow",
     "Develop a mobile app for a fictional demonstration.", ["Flutter"]),
    ("relevant", "Synthetic SaaS workflow platform build",
     "Implement a SaaS platform for a fictional process.", ["TypeScript"]),
    ("relevant", "Synthetic AI chatbot integration for a demo service",
     "Build an AI chatbot for fictional synthetic support content.", ["Python"]),
    ("irrelevant", "Synthetic thesis assistance for fictional image research",
     "This synthetic academic assignment asks for thesis editing.", ["Python"]),
    ("irrelevant", "Synthetic training session for software learners",
     "Provide training sessions to fictional students.", ["Python"]),
    ("irrelevant", "Synthetic PCB design for a fictional controller",
     "PCB design and circuit layout only; no software deliverable.", ["Electronics"]),
    ("irrelevant", "Synthetic content writer for a fictional blog",
     "Write blog articles for a fictional publication.", []),
    ("irrelevant", "Synthetic sales specialist needed for lead generation",
     "Sales and lead generation role for a fictional company.", []),
    ("pending", "Synthetic web application skills reference",
     "Portfolio notes provide no scope and the requested work is unspecified.", ["React"]),
    ("pending", "Synthetic website portfolio entry",
     "Reference notes are incomplete and scope details are absent.", []),
    ("pending", "Synthetic AI bot capability note",
     "Skills overview only; no task has been described.", ["Python"]),
    ("pending", "Synthetic SaaS overview listing",
     "A fictional portfolio description with unspecified details.", []),
    ("pending", "Synthetic UI/UX capabilities reference",
     "A short capability note without a described task.", []),
)
EXPECTED_RELEVANCE = {"relevant": 5, "irrelevant": 5, "pending": 5}


def _synthetic_records(run_id: str) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    urls: list[str] = []
    for index, (_expected, title, description, skills) in enumerate(VALID_CASES, 1):
        slug = f"scrapescout-task3-hosted-{run_id}-{index:02d}"
        url = f"https://www.truelancer.com/freelance-project/{slug}"
        urls.append(url)
        record: dict[str, Any] = {
            "title": title,
            "description": f"{description} Synthetic test marker {run_id[:10]}.",
            "link": url,
            "created_at": "2026-12-10T00:00:00Z",
            "skills": [{"tagName": skill} for skill in skills],
            "jobTypeName": "Synthetic fixed-scope test",
            "availability": "open",
        }
        if index % 3 != 1:
            record["budget"] = f"{100 * index} - {200 * index} USD"
            record["currency"] = "USD"
        records.append(record)

    # A duplicate canonical URL, an invalid host/path, and malformed content
    # exercise parser and route rejection without copying real listings.
    duplicate = dict(records[0])
    duplicate["title"] = "Synthetic duplicate of the first QA listing"
    records.extend([
        duplicate,
        {
            "title": "Synthetic invalid listing URL test",
            "description": "Synthetic content with a URL outside the approved platform.",
            "link": f"https://example.invalid/listing/{run_id}",
        },
        {
            "title": " ",
            "description": "Synthetic malformed listing without a title.",
            "link": f"https://www.truelancer.com/freelance-project/scrapescout-task3-hosted-{run_id}-missing-title",
        },
    ])
    return records, urls


def _synthetic_html(run_id: str) -> tuple[str, list[str]]:
    records, urls = _synthetic_records(run_id)
    page = {"props": {"pageProps": {"data": {"projects": {"data": records}}}}}
    return (
        '<!doctype html><html><head></head><body><script id="__NEXT_DATA__" '
        'type="application/json">'
        + json.dumps(page, separators=(",", ":"), ensure_ascii=True)
        + "</script></body></html>",
        urls,
    )


def _offline_preflight() -> int:
    """Parse and classify only local synthetic content; performs no I/O."""
    from src.platforms.relevance import evaluate_company_relevance
    from src.platforms.truelancer_adapter import TruelancerAdapter, build_truelancer_profile
    from src.truelancer_parser import canonicalize_url

    run_id = uuid.uuid4().hex
    html, expected_urls = _synthetic_html(run_id)
    fetched: list[str] = []

    def fixture_fetcher(url: str) -> str:
        if url != START_URL:
            raise RuntimeError("fixture adapter requested an unexpected URL")
        fetched.append(url)
        return html

    metrics: dict[str, int] = {}
    adapter = TruelancerAdapter(profile=build_truelancer_profile())
    result = adapter.discover(
        max_pages=1,
        min_request_interval=0,
        provider="scraperapi",
        fetcher=fixture_fetcher,
        sleep_fn=lambda _seconds: None,
    )
    counts = {status: 0 for status in EXPECTED_RELEVANCE}
    for project in result.projects:
        if canonicalize_url(project.original_url) is None:
            continue
        relevance = evaluate_company_relevance(project)
        counts[relevance["status"]] += 1
    expected_metrics = (
        result.records_examined == 18
        and len(result.projects) == 16
        and result.skipped_duplicate_in_batch == 1
        and result.skipped_invalid_record == 1
        and result.skipped_invalid_url == 1
        and fetched == [START_URL]
        and len(expected_urls) == 15
        and counts == EXPECTED_RELEVANCE
    )
    if not expected_metrics:
        print("SYNTHETIC_DISCOVERY_PREFLIGHT=FAIL")
        return 1
    print("SYNTHETIC_DISCOVERY_PREFLIGHT=PASS")
    print("SYNTHETIC_VALID_UNIQUE_LISTINGS=15")
    print("SYNTHETIC_DUPLICATES=1")
    print("SYNTHETIC_INVALID_OR_MALFORMED=2")
    print("SYNTHETIC_RELEVANCE_COUNTS=relevant:5|irrelevant:5|pending:5")
    print("EXTERNAL_REQUESTS=0")
    return 0


class _NetworkGuard:
    """Permit only Supabase API traffic and in-process TestClient requests."""

    def __init__(self, supabase_host: str):
        self.allowed = {
            supabase_host.lower(),
            "testserver",
            "localhost",
            "127.0.0.1",
            "::1",
        }
        self.blocked_attempts = 0
        self.provider_fetch_attempts = 0
        self._originals: list[tuple[Any, str, Any]] = []

    def _check(self, host: str | None) -> None:
        if not host or host.lower() not in self.allowed:
            self.blocked_attempts += 1
            raise RuntimeError("External network is disabled in this synthetic validation.")

    def install(self) -> None:
        import httpx
        import requests

        original = requests.sessions.Session.request

        def guarded_requests(session, method, url, *args, **kwargs):
            self._check(urlsplit(str(url)).hostname)
            return original(session, method, url, *args, **kwargs)

        self._originals.append((requests.sessions.Session, "request", original))
        requests.sessions.Session.request = guarded_requests

        for cls in (httpx.Client, httpx.AsyncClient):
            original_send = cls.send

            def make_guarded_send(original_send):
                def guarded_send(client, request, *args, **kwargs):
                    self._check(getattr(request.url, "host", None))
                    return original_send(client, request, *args, **kwargs)
                return guarded_send

            self._originals.append((cls, "send", original_send))
            cls.send = make_guarded_send(original_send)

        from src.scraperapi_provider import ScraperAPIClient

        original_fetch = ScraperAPIClient.fetch

        def guarded_provider_fetch(_client, *_args, **_kwargs):
            self.provider_fetch_attempts += 1
            raise RuntimeError("Real ScraperAPI use is disabled in this synthetic validation.")

        self._originals.append((ScraperAPIClient, "fetch", original_fetch))
        ScraperAPIClient.fetch = guarded_provider_fetch

    def restore(self) -> None:
        for owner, name, original in reversed(self._originals):
            setattr(owner, name, original)
        self._originals.clear()


class _SyntheticFixtureAdapter:
    """Use the real TruelancerAdapter/parser with a synthetic-only fetcher."""

    def __init__(self, run_id: str):
        from src.platforms.truelancer_adapter import TruelancerAdapter, build_truelancer_profile

        class Adapter(TruelancerAdapter):
            def __init__(self, fixture_run_id: str):
                super().__init__(profile=build_truelancer_profile())
                self.fixture_html, self.expected_urls = _synthetic_html(fixture_run_id)
                self.provider_choices: list[str] = []
                self.fetch_urls: list[str] = []

            def discover(self, *, query, max_pages, provider, **kwargs):
                self.provider_choices.append(provider)

                def fixture_fetcher(url: str) -> str:
                    if url != START_URL:
                        raise RuntimeError("synthetic fetcher rejected an unexpected target")
                    self.fetch_urls.append(url)
                    return self.fixture_html

                return super().discover(
                    query=query,
                    max_pages=max_pages,
                    provider=provider,
                    fetcher=fixture_fetcher,
                    sleep_fn=lambda _seconds: None,
                    min_request_interval=0,
                )

        self.adapter = Adapter(run_id)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _fixture_setup_sql(run_id: str, organizations: dict[str, str], users: dict[str, dict[str, str]],
                       memberships: dict[str, str]) -> str:
    lines = ["BEGIN;"]
    for label in ("admin_a", "viewer_a", "admin_b"):
        identity = users[label]
        lines.append(
            "INSERT INTO public.users(id,email,full_name,role) VALUES ("
            f"{_quote(identity['id'])}::uuid,{_quote(identity['email'])},"
            f"{_quote('Synthetic Discovery '+label+' '+run_id[:8])},'Viewer');"
        )
    for suffix, org_id in organizations.items():
        slug = f"scrapescout-task3-discovery-{run_id}-{suffix}"
        lines.append(
            "INSERT INTO public.organizations(id,slug,name,status) VALUES ("
            f"{_quote(org_id)}::uuid,{_quote(slug)},"
            f"{_quote('Synthetic discovery '+run_id[:8]+' '+suffix)},'active');"
        )
    lines.append(
        "INSERT INTO public.organization_memberships"
        "(id,organization_id,user_id,role,status,created_via,invited_by) VALUES "
        f"({_quote(memberships['admin_a'])}::uuid,{_quote(organizations['a'])}::uuid,"
        f"{_quote(users['admin_a']['id'])}::uuid,'admin','active','owner_bootstrap',NULL),"
        f"({_quote(memberships['viewer_a'])}::uuid,{_quote(organizations['a'])}::uuid,"
        f"{_quote(users['viewer_a']['id'])}::uuid,'viewer','active','admin_action',"
        f"{_quote(users['admin_a']['id'])}::uuid),"
        f"({_quote(memberships['admin_b'])}::uuid,{_quote(organizations['b'])}::uuid,"
        f"{_quote(users['admin_b']['id'])}::uuid,'admin','active','owner_bootstrap',NULL);"
    )
    for suffix, org_id in organizations.items():
        actor = users["admin_a"]["id"] if suffix == "a" else users["admin_b"]["id"]
        lines.append(
            "INSERT INTO public.membership_audit"
            "(organization_id,target_membership_id,actor_type,actor_user_id,action,after_values) "
            "SELECT organization_id,id,'user',"
            f"{_quote(actor)}::uuid,"
            "CASE WHEN role='admin' THEN 'owner_bootstrap' ELSE 'membership_updated' END,"
            "jsonb_build_object('role',role,'status',status) "
            f"FROM public.organization_memberships WHERE organization_id={_quote(org_id)}::uuid;"
        )
    lines.append("COMMIT;")
    return "\n".join(lines)


def _readback_counts(
    sql, organization_id: str, foreign_organization_id: str, run_id: str
) -> dict[str, str]:
    org = f"{_quote(organization_id)}::uuid"
    intake = sql(
        "SELECT concat_ws('|',"
        "count(*),count(DISTINCT canonical_url_hash),"
        "count(*) FILTER (WHERE status='pending_review'),"
        "count(*) FILTER (WHERE expires_at > pg_catalog.now()),"
        "count(*) FILTER (WHERE payload->>'source_key'='truelancer' "
        "AND payload->>'discovery_provider'='scraperapi'),"
        "count(*) FILTER (WHERE payload->>'eligibility_status'='not_evaluated' "
        "AND payload->>'qualification_status'='not_evaluated' "
        "AND payload->>'is_assignable'='false'),"
        "count(*) FILTER (WHERE payload ?| ARRAY['client_name','clientName','contact_info',"
        "'contact_email','personal_email','phone','email','client_email','client_phone']),"
        "count(*) FILTER (WHERE payload ?| ARRAY['qualification_score','commercial_score','score']),"
        "count(*) FILTER (WHERE payload->>'original_url' LIKE "
        f"{_quote('https://www.truelancer.com/freelance-project/scrapescout-task3-hosted-'+run_id+'-%')})) "
        f"FROM public.manual_opportunity_intakes WHERE organization_id={org};",
        read_only=True,
    )
    audit = sql(
        "SELECT concat_ws('|',count(*),count(DISTINCT manual_intake_id),"
        "count(*) FILTER (WHERE action='submitted'),count(DISTINCT idempotency_key)) "
        f"FROM public.manual_opportunity_audit_events WHERE organization_id={org};",
        read_only=True,
    )
    canonical = sql(
        "SELECT concat_ws('|',"
        f"(SELECT count(*) FROM public.projects WHERE original_url LIKE "
        f"{_quote('https://www.truelancer.com/freelance-project/scrapescout-task3-hosted-'+run_id+'-%')}),"
        f"(SELECT count(*) FROM public.organization_opportunity_associations WHERE organization_id={org}));",
        read_only=True,
    )
    ids = sql(
        "SELECT COALESCE(string_agg(id::text,',' ORDER BY id::text),'') "
        f"FROM public.manual_opportunity_intakes WHERE organization_id={org} "
        "AND status='pending_review';",
        read_only=True,
    )
    foreign_intakes = sql(
        "SELECT count(*)::text FROM public.manual_opportunity_intakes "
        f"WHERE organization_id={_quote(foreign_organization_id)}::uuid;",
        read_only=True,
    )
    return {
        "intake": intake,
        "audit": audit,
        "canonical": canonical,
        "ids": ids,
        "foreign_intakes": foreign_intakes,
    }


def _restore_environment(saved: dict[str, str | None]) -> None:
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def _hosted_validation() -> int:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=True)
    # Importing this already-reviewed helper loads the same root .env. Do that
    # before applying process-local test flags so it cannot reset the gate.
    from scripts.verify_qualification_synthetic_hosted import (
        _sql as sql,
    )

    keys = (
        "ENVIRONMENT", "APP_ENV", "AUTH_MODE", "AUTH_REQUIRED", "ALLOW_GUEST_AUTH",
        "PERSISTENCE_MODE", "SCHEDULER_ENABLED", "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED",
        "SCRAPING_PROVIDER", "SCRAPER_API_KEY", "QUALIFICATION_ATOMIC_RPC_ENABLED",
        "QUALIFICATION_GEMINI_SEMANTICS_ENABLED",
    )
    saved_environment = {key: os.environ.get(key) for key in keys}
    guard: _NetworkGuard | None = None
    users: dict[str, dict[str, str]] = {}
    organizations = {"a": str(uuid.uuid4()), "b": str(uuid.uuid4())}
    memberships = {label: str(uuid.uuid4()) for label in ("admin_a", "viewer_a", "admin_b")}
    run_id = uuid.uuid4().hex
    org_setup_attempted = False
    app = None
    platform_router = None
    previous_platform_client = None
    previous_registry_override = None
    registry_override_existed = False
    previous_relevance = None
    fixture_adapter = None
    validation_ok = False
    failure_stage = "configuration"
    cleanup_ok = True
    tenant_cleanup_ok = True
    auth_cleanup_ok = True
    service = public = None

    try:
        failure_stage = "configuration"
        required = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL")
        if any(not os.getenv(name, "").strip() for name in required):
            raise RuntimeError("required hosted configuration is unavailable")
        supabase_url = urlsplit(os.environ["SUPABASE_URL"])
        if supabase_url.scheme != "https" or not supabase_url.hostname \
                or not supabase_url.hostname.startswith(PROJECT_REF + "."):
            raise RuntimeError("Supabase target does not match the authorized project")

        os.environ.update({
            "ENVIRONMENT": "test",
            "APP_ENV": "test",
            "AUTH_MODE": "supabase",
            "AUTH_REQUIRED": "true",
            "ALLOW_GUEST_AUTH": "false",
            "PERSISTENCE_MODE": "supabase",
            "SCHEDULER_ENABLED": "false",
            "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED": "true",
            "SCRAPING_PROVIDER": "scraperapi",
            # The placeholder satisfies only the route's local configuration
            # precondition. The synthetic adapter never uses a provider key.
            "SCRAPER_API_KEY": "synthetic-validation-placeholder",
            "QUALIFICATION_ATOMIC_RPC_ENABLED": "false",
            "QUALIFICATION_GEMINI_SEMANTICS_ENABLED": "false",
        })

        failure_stage = "database-preflight"
        if sql("SELECT 1;", read_only=True) != "1":
            raise RuntimeError("hosted database connectivity preflight failed")

        from supabase import create_client

        guard = _NetworkGuard(supabase_url.hostname)
        guard.install()
        failure_stage = "supabase-client"
        service = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        public = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])

        failure_stage = "application-initialization"
        from fastapi.testclient import TestClient
        from backend.main import app as application
        from src.platforms import router as loaded_platform_router
        from src.platforms.registry import PlatformRegistry
        from src.platforms.router import get_platform_registry

        app = application
        platform_router = loaded_platform_router
        previous_platform_client = platform_router._platform_client
        platform_router.configure_platform_client(service)
        registry_override_existed = get_platform_registry in app.dependency_overrides
        previous_registry_override = app.dependency_overrides.get(get_platform_registry)

        fixture_adapter = _SyntheticFixtureAdapter(run_id).adapter
        registry = PlatformRegistry()
        registry.register(fixture_adapter)
        app.dependency_overrides[get_platform_registry] = lambda: registry

        failure_stage = "synthetic-auth-fixtures"
        for label in ("admin_a", "viewer_a", "admin_b"):
            email = f"scrapescout-task3-discovery-{run_id}-{label}@example.invalid"
            password = secrets.token_urlsafe(36)
            created = service.auth.admin.create_user({
                "email": email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"full_name": "Synthetic hosted discovery validation"},
            })
            user = getattr(created, "user", None)
            user_id = getattr(user, "id", None) if user is not None else None
            if not user_id:
                raise RuntimeError("synthetic Auth identity creation failed")
            identity = {
                "id": str(user_id),
                "email": email,
                "password": password,
                "token": "",
            }
            # Track immediately after creation so any later failure is cleaned.
            users[label] = identity
            session_response = public.auth.sign_in_with_password({
                "email": email,
                "password": password,
            })
            session = getattr(session_response, "session", None)
            token = getattr(session, "access_token", None) if session is not None else None
            if not isinstance(token, str) or not token:
                raise RuntimeError("synthetic Auth sign-in failed")
            identity["token"] = token
        print("HOSTED_SYNTHETIC_AUTH=3_IDENTITIES_CREATED_AND_SIGNED_IN", flush=True)

        failure_stage = "synthetic-tenant-fixtures"
        org_setup_attempted = True
        sql(_fixture_setup_sql(run_id, organizations, users, memberships))
        print("HOSTED_SYNTHETIC_TENANTS=2_ISOLATED", flush=True)
        failure_stage = "hosted-route-and-rpc-validation"

        import src.platforms.router as platform_router_module
        from src.platforms.relevance import evaluate_company_relevance as actual_relevance
        from src.truelancer_parser import canonicalize_url
        from src.platforms.opportunity_repository import MANUAL_INTAKE_TABLE

        evaluation_after_persist: list[str] = []
        baseline_keys: set[str] = set()
        for url in fixture_adapter.expected_urls:
            canonical = canonicalize_url(url)
            if canonical is None:
                raise RuntimeError("synthetic fixture contains an invalid canonical URL")
            import hashlib
            key = hashlib.sha256(
                "\n".join((organizations["a"], "truelancer", canonical)).encode("utf-8")
            ).hexdigest()
            baseline_keys.add(key)

        baseline = service.table(MANUAL_INTAKE_TABLE).select("idempotency_key").eq(
            "organization_id", organizations["a"]
        ).execute()
        if getattr(baseline, "error", None) is not None or baseline.data:
            raise RuntimeError("isolated discovery tenant was not empty before the run")

        def evaluate_only_after_rpc(project):
            original_url = (
                project.get("original_url")
                if isinstance(project, dict)
                else getattr(project, "original_url", None)
            )
            canonical = canonicalize_url(original_url)
            if canonical is None:
                raise RuntimeError("relevance evaluation received a noncanonical listing")
            import hashlib
            key = hashlib.sha256(
                "\n".join((organizations["a"], "truelancer", canonical)).encode("utf-8")
            ).hexdigest()
            if key not in baseline_keys:
                raise RuntimeError("relevance evaluation received a listing outside the fixture batch")
            row = service.table(MANUAL_INTAKE_TABLE).select("id").eq(
                "organization_id", organizations["a"]
            ).eq("idempotency_key", key).limit(1).execute()
            if getattr(row, "error", None) is not None or not row.data:
                raise RuntimeError("company relevance ran before the hosted intake RPC persisted the row")
            evaluation_after_persist.append(key)
            return actual_relevance(project)

        previous_relevance = platform_router_module.evaluate_company_relevance
        platform_router_module.evaluate_company_relevance = evaluate_only_after_rpc

        body = {"query": "synthetic validation only", "max_pages": 1}
        headers_a = {"Authorization": "Bearer " + users["admin_a"]["token"]}
        headers_viewer = {"Authorization": "Bearer " + users["viewer_a"]["token"]}
        headers_b = {"Authorization": "Bearer " + users["admin_b"]["token"]}
        failure_stage = "hosted-route-and-rpc-validation"
        with TestClient(app) as client:
            unauthenticated = client.post("/platforms/truelancer/discover", json=body)
            invalid_token = client.post(
                "/platforms/truelancer/discover",
                headers={"Authorization": "Bearer invalid.synthetic.token"},
                json=body,
            )
            viewer_discovery = client.post(
                "/platforms/truelancer/discover", headers=headers_viewer, json=body
            )
            viewer_read = client.get("/platforms/intakes", headers=headers_viewer)
            if (unauthenticated.status_code != 401 or invalid_token.status_code != 401
                    or viewer_discovery.status_code != 403 or viewer_read.status_code != 403):
                raise RuntimeError("unauthenticated, invalid-token, or Viewer access check failed")
            if fixture_adapter.fetch_urls or guard.provider_fetch_attempts or guard.blocked_attempts:
                raise RuntimeError("a denied request reached an external provider")
            print("HOSTED_AUTH_INVALID_TOKEN_VIEWER_DENIAL=PASS", flush=True)

            first = client.post("/platforms/truelancer/discover", headers=headers_a, json=body)
            if first.status_code != 200:
                raise RuntimeError("synthetic Admin discovery request failed")
            first_body = first.json()
            if fixture_adapter.provider_choices[-1:] != ["scraperapi"]:
                raise RuntimeError("route did not explicitly select the configured ScraperAPI provider")
            if (first_body.get("records_examined") != 18
                    or first_body.get("records_extracted") != 15
                    or first_body.get("records_normalized") != 15
                    or first_body.get("records_queued_for_review") != 15
                    or first_body.get("records_skipped_invalid_record") != 1
                    or first_body.get("records_skipped_invalid_url") != 1
                    or first_body.get("records_skipped_duplicate_in_batch") != 1
                    or first_body.get("records_persistence_succeeded") != 15
                    or first_body.get("records_persistence_failed") != 0
                    or first_body.get("records_existing_before_run") != 0
                    or first_body.get("records_newly_persisted") is not None):
                raise RuntimeError("first hosted discovery response counts were inaccurate")
            first_ids = first_body.get("manual_intake_ids")
            if not isinstance(first_ids, list) or len(first_ids) != 15 or len(set(first_ids)) != 15:
                raise RuntimeError("first hosted discovery did not return 15 unique private intake ids")
            if (first_body.get("records_relevant") != 5
                    or first_body.get("records_irrelevant") != 5
                    or first_body.get("records_relevance_pending") != 5):
                raise RuntimeError("first hosted discovery relevance counts were incorrect")
            if (fixture_adapter.provider_choices != ["scraperapi"]
                    or len(fixture_adapter.fetch_urls) != 1
                    or fixture_adapter.fetch_urls[0] != START_URL
                    or len(evaluation_after_persist) != 15):
                raise RuntimeError("bounded provider selection or persist-before-filter ordering failed")
            print("HOSTED_FETCH_FIRST_ROUTE=PASS", flush=True)
            print("HOSTED_DISCOVERY_COUNTS=examined:18|valid:15|invalid:2|in_batch_duplicates:1|persisted:15", flush=True)
            print("HOSTED_RELEVANCE_COUNTS=relevant:5|irrelevant:5|pending:5", flush=True)

            failure_stage = "idempotent-repeat-request"
            second = client.post("/platforms/truelancer/discover", headers=headers_a, json=body)
            if second.status_code != 200:
                print(f"HOSTED_REPEAT_HTTP_STATUS={second.status_code}", flush=True)
                raise RuntimeError("idempotent repeat discovery request failed")
            second_body = second.json()
            second_ids = second_body.get("manual_intake_ids")
            failure_stage = "idempotent-repeat-assertions"
            print(
                "HOSTED_REPEAT_CHECKS="
                f"same_ids:{isinstance(second_ids,list) and set(second_ids)==set(first_ids)}|"
                f"id_count:{len(second_ids) if isinstance(second_ids,list) else -1}|"
                f"existing:{second_body.get('records_existing_before_run')}|"
                f"count_available:{second_body.get('records_existing_count_available')}|"
                f"persisted:{second_body.get('records_persistence_succeeded')}|"
                f"new_count:{second_body.get('records_newly_persisted')}|"
                f"failed:{second_body.get('records_persistence_failed')}",
                flush=True,
            )
            if (not isinstance(second_ids, list) or set(second_ids) != set(first_ids)
                    or len(second_ids) != 15
                    or second_body.get("records_existing_before_run") != 15
                    or second_body.get("records_existing_count_available") is not True
                    or second_body.get("records_persistence_succeeded") != 15
                    or second_body.get("records_newly_persisted") is not None
                    or second_body.get("records_persistence_failed") != 0):
                raise RuntimeError("repeat hosted discovery did not reuse the same 15 private intake rows")
            if (fixture_adapter.provider_choices != ["scraperapi", "scraperapi"]
                    or fixture_adapter.fetch_urls != [START_URL, START_URL]
                    or len(evaluation_after_persist) != 30):
                raise RuntimeError("repeat request exceeded its one-page fixture retrieval bound")
            print("HOSTED_IDEMPOTENT_REPEAT=PASS", flush=True)

            failure_stage = "authorized-intake-readback-and-filters"
            readback = client.get("/platforms/intakes", headers=headers_a)
            if readback.status_code != 200 or not isinstance(readback.json().get("items"), list):
                print(f"HOSTED_INTAKE_READ_HTTP_STATUS={readback.status_code}", flush=True)
                raise RuntimeError("authenticated private intake read endpoint failed")
            items = readback.json()["items"]
            print(f"HOSTED_INTAKE_READ_COUNT={len(items)}", flush=True)
            if len(items) != 15 or {str(item.get("id")) for item in items} != set(first_ids):
                raise RuntimeError("authorized API readback did not return the 15 persisted rows")
            boundary_failures = sum(
                item.get("organization_id") != organizations["a"]
                or item.get("status") != "pending_review"
                for item in items
            )
            state_failures = sum(
                item.get("is_private_intake") is not True
                or item.get("is_assignable") is not False
                or item.get("eligibility_status") != "not_evaluated"
                or item.get("qualification_status") != "not_evaluated"
                or not item.get("company_relevance", {}).get("reasons")
                for item in items
            )
            print(
                f"HOSTED_INTAKE_BOUNDARY_FAILURES={boundary_failures}|"
                f"STATE_FAILURES={state_failures}",
                flush=True,
            )
            if boundary_failures or state_failures:
                raise RuntimeError("private intake scope or downstream-state separation failed")
            api_relevance_counts = {
                status: sum(item["company_relevance"]["status"] == status for item in items)
                for status in EXPECTED_RELEVANCE
            }
            if api_relevance_counts != EXPECTED_RELEVANCE:
                print(
                    "HOSTED_API_RELEVANCE_COUNTS="
                    + "|".join(f"{key}:{api_relevance_counts[key]}" for key in sorted(api_relevance_counts)),
                    flush=True,
                )
                raise RuntimeError("authorized API relevance-filter subsets did not match")
            title_search = [
                item for item in items
                if "synthetic website development" in (
                    str(item.get("payload", {}).get("title", "")).lower()
                    + " "
                    + str(item.get("payload", {}).get("description", "")).lower()
                )
            ]
            if len(title_search) != 1:
                print(f"HOSTED_TITLE_SEARCH_COUNT={len(title_search)}", flush=True)
                raise RuntimeError("authorized title/description search subset was incorrect")
            budget_filter = [
                item for item in items
                if "USD" in str(item.get("payload", {}).get("budget") or "")
            ]
            if len(budget_filter) != 10:
                print(f"HOSTED_BUDGET_FILTER_COUNT={len(budget_filter)}", flush=True)
                raise RuntimeError("authorized optional-budget filter subset was incorrect")
            print("HOSTED_INTAKE_API_READ_AND_FILTERS=PASS", flush=True)

            failure_stage = "cross-tenant-denials"
            other_org_read = client.get("/platforms/intakes", headers=headers_b)
            cross_match = client.get(
                f"/platforms/intakes/{first_ids[0]}/canonical-matches",
                headers=headers_b,
            )
            cross_link = client.post(
                f"/platforms/intakes/{first_ids[0]}/link",
                headers=headers_b,
                json={
                    "canonical_project_id": str(uuid.uuid4()),
                    "idempotency_key": "synthetic-cross-tenant-link-" + run_id,
                },
            )
            if (other_org_read.status_code != 200
                    or other_org_read.json().get("items") != []
                    or cross_match.status_code != 404
                    or cross_link.status_code not in {403, 404, 409, 503}):
                raise RuntimeError("cross-organization private-intake isolation failed")
            after_cross_attempt = client.get("/platforms/intakes", headers=headers_a)
            if (after_cross_attempt.status_code != 200
                    or len(after_cross_attempt.json().get("items", [])) != 15):
                raise RuntimeError("cross-organization link attempt changed the source tenant intake")
            if (fixture_adapter.fetch_urls != [START_URL, START_URL]
                    or guard.provider_fetch_attempts or guard.blocked_attempts):
                raise RuntimeError("unauthorized or cross-tenant requests reached an external provider")
            print("HOSTED_CROSS_TENANT_READ_AND_MUTATION_DENIAL=PASS", flush=True)

        failure_stage = "independent-database-readback"
        result = _readback_counts(sql, organizations["a"], organizations["b"], run_id)
        expected_intake = "15|15|15|15|15|15|0|0|15"
        expected_audit = "15|15|15|15"
        if result["intake"] != expected_intake or result["audit"] != expected_audit \
                or result["canonical"] != "0|0" or result["foreign_intakes"] != "0":
            raise RuntimeError("independent read-only hosted database assertions failed")
        database_ids = set(filter(None, result["ids"].split(",")))
        if database_ids != set(first_ids):
            raise RuntimeError("independent SQL and authenticated API readback IDs differ")
        print("HOSTED_INDEPENDENT_DATABASE_READBACK=15_UNIQUE_PENDING_ROWS", flush=True)
        print("HOSTED_AUDIT_IDEMPOTENCY=15_UNIQUE_SUBMISSION_EVENTS", flush=True)
        print("HOSTED_NO_CANONICAL_PUBLICATION_OR_ASSOCIATION=PASS", flush=True)
        print("HOSTED_PRIVATE_PAYLOAD_ALLOWLIST=PASS", flush=True)
        print("EXTERNAL_PROVIDER_CALLS=0", flush=True)
        validation_ok = True
        failure_stage = "complete"
    except Exception as exc:
        # Exception messages may contain request details; print only the type.
        if type(exc).__name__ == "SafeHostedError":
            print(f"HOSTED_SANITIZED_DATABASE_DIAGNOSTIC={str(exc)[:220]}", flush=True)
        print(f"HOSTED_SYNTHETIC_DISCOVERY=FAIL stage={failure_stage} error_type={type(exc).__name__}", flush=True)
    finally:
        if platform_router is not None:
            try:
                # A None prior client is the normal fail-closed state; direct
                # assignment restores that original process-local dependency.
                platform_router._platform_client = previous_platform_client
            except Exception:
                cleanup_ok = False
        if app is not None:
            try:
                from src.platforms.router import get_platform_registry
                if registry_override_existed:
                    app.dependency_overrides[get_platform_registry] = previous_registry_override
                else:
                    app.dependency_overrides.pop(get_platform_registry, None)
            except Exception:
                cleanup_ok = False
        if platform_router is not None and previous_relevance is not None:
            try:
                platform_router.evaluate_company_relevance = previous_relevance
            except Exception:
                cleanup_ok = False

        if service is not None:
            try:
                org_values = []
                for suffix, org_id in organizations.items():
                    slug = f"scrapescout-task3-discovery-{run_id}-{suffix}"
                    actor_label = "admin_a" if suffix == "a" else "admin_b"
                    actor_id = users.get(actor_label, {}).get("id")
                    if actor_id:
                        org_values.append(
                            f"({_quote(org_id)}::uuid,{_quote(slug)},{_quote(actor_id)}::uuid)"
                        )
                if org_values:
                    membership_cleanup = f"""
BEGIN;
WITH targets(organization_id, expected_slug, actor_id) AS
 (VALUES {",".join(org_values)}), changed AS (
   UPDATE public.organization_memberships AS m
      SET status='inactive', updated_at=pg_catalog.now()
     FROM targets AS t
    WHERE m.organization_id=t.organization_id AND m.status='active'
      AND EXISTS (
        SELECT 1 FROM public.organizations AS o
         WHERE o.id=t.organization_id AND o.slug=t.expected_slug
      )
   RETURNING m.id,m.organization_id,m.role
 )
INSERT INTO public.membership_audit
 (organization_id,target_membership_id,actor_type,actor_user_id,action,before_values,after_values)
SELECT c.organization_id,c.id,'user',t.actor_id,'membership_updated',
       jsonb_build_object('role',c.role,'status','active'),
       jsonb_build_object('role',c.role,'status','inactive')
  FROM changed AS c JOIN targets AS t USING (organization_id)
ON CONFLICT DO NOTHING;
UPDATE public.organizations
   SET status='inactive', updated_at=pg_catalog.now()
 WHERE id IN ({",".join(_quote(org_id)+"::uuid" for org_id in organizations.values())})
   AND slug IN ({",".join(_quote("scrapescout-task3-discovery-"+run_id+"-"+suffix)
                           for suffix in organizations)})
   AND status='active';
COMMIT;
"""
                    sql(membership_cleanup)
                    target_ids = ",".join(_quote(org_id) + "::uuid" for org_id in organizations.values())
                    cleanup_check = sql(
                        "SELECT concat_ws('|',"
                        f"(SELECT count(*) FROM public.organizations WHERE id IN ({target_ids}) AND status='active'),"
                        f"(SELECT count(*) FROM public.organization_memberships WHERE organization_id IN ({target_ids}) AND status='active'),"
                        f"(SELECT count(*) FROM public.organizations WHERE id IN ({target_ids})),"
                        f"(SELECT count(*) FROM public.organizations WHERE id IN ({target_ids}) AND status='inactive'));",
                        read_only=True,
                    )
                    cleanup_counts = cleanup_check.split("|")
                    if len(cleanup_counts) != 4 or cleanup_counts[:2] != ["0", "0"]:
                        cleanup_ok = False
                        tenant_cleanup_ok = False
                    elif cleanup_counts[2] not in {"0", "2"} or cleanup_counts[2] != cleanup_counts[3]:
                        cleanup_ok = False
                        tenant_cleanup_ok = False
            except Exception:
                cleanup_ok = False
                tenant_cleanup_ok = False
                print("HOSTED_SYNTHETIC_TENANT_CLEANUP=FAIL", flush=True)

            for identity in users.values():
                try:
                    updated = service.auth.admin.update_user_by_id(
                        identity["id"], {"ban_duration": "876000h"}
                    )
                    updated_user = getattr(updated, "user", None)
                    if getattr(updated_user, "id", None) is None:
                        cleanup_ok = False
                        auth_cleanup_ok = False
                    try:
                        from supabase import create_client
                        probe = create_client(
                            os.environ["SUPABASE_URL"],
                            os.environ["SUPABASE_ANON_KEY"],
                        )
                        attempt = probe.auth.sign_in_with_password({
                            "email": identity["email"],
                            "password": identity["password"],
                        })
                        if getattr(getattr(attempt, "session", None), "access_token", None):
                            cleanup_ok = False
                            auth_cleanup_ok = False
                            try:
                                probe.auth.sign_out()
                            except Exception:
                                pass
                    except Exception:
                        # A rejected Auth login after the ban is expected.
                        pass
                except Exception:
                    cleanup_ok = False
                    auth_cleanup_ok = False
            if users:
                print(
                    "HOSTED_SYNTHETIC_AUTH_DEACTIVATION="
                    + ("PASS" if auth_cleanup_ok else "FAIL"),
                    flush=True,
                )
            if org_setup_attempted:
                print(
                    "HOSTED_SYNTHETIC_TENANT_DEACTIVATION="
                    + ("PASS (audit retained)" if tenant_cleanup_ok else "FAIL"),
                    flush=True,
                )

        if guard is not None:
            guard.restore()
        _restore_environment(saved_environment)

    if validation_ok and cleanup_ok:
        print("HOSTED_SYNTHETIC_TRUELANCER_DISCOVERY=PASS", flush=True)
        return 0
    print("HOSTED_SYNTHETIC_TRUELANCER_DISCOVERY=FAIL", flush=True)
    return 1


def main() -> int:
    if "--preflight-only" in sys.argv[1:]:
        return _offline_preflight()
    return _hosted_validation()


if __name__ == "__main__":
    raise SystemExit(main())
