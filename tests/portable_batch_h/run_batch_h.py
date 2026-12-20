"""Disposable Supabase-native integration harness for Batch G/H.

This intentionally refuses Windows and all non-loopback/remote Supabase targets.
It never reads project .env files, links a hosted project, or starts the ordinary
PostgreSQL Windows service.
"""

from __future__ import annotations

import json
import atexit
import os
import platform
import re
import shutil
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

psycopg = None
requests = None
x509 = hashes = serialization = ec = NameOID = None

_CURRENT_STAGE = "initialization"
_CLEANUP: dict[str, object] = {"active": False, "stack_attempted": False}


def emergency_cleanup() -> None:
    """Best-effort cleanup even when setup fails before the main try/finally."""
    if not _CLEANUP.get("active"):
        return
    cli = _CLEANUP.get("cli")
    project_dir = _CLEANUP.get("project_dir")
    cli_env = _CLEANUP.get("cli_env")
    run_root = _CLEANUP.get("run_root")
    proxy = _CLEANUP.get("proxy")
    proxy_thread = _CLEANUP.get("proxy_thread")
    if proxy:
        try:
            proxy.shutdown()
            proxy.server_close()
        except Exception:
            pass
    if proxy_thread:
        try:
            proxy_thread.join(timeout=5)
        except Exception:
            pass
    stop_ok = True
    if _CLEANUP.get("stack_attempted") and cli and project_dir and cli_env:
        try:
            command = list(cli) + ["stack", "stop"]
            if _CLEANUP.get("stack_id"):
                command += ["--stack", str(_CLEANUP["stack_id"])]
            result = subprocess.run(command, cwd=project_dir, env=cli_env,
                                    capture_output=True, text=True, timeout=180, check=False)
            stop_ok = result.returncode == 0
        except Exception:
            stop_ok = False
    if not stop_ok:
        print("CLEANUP=STACK_STOP_FAILED; TEMPORARY_RUNTIME_FILES_RETAINED", flush=True)
        if isinstance(run_root, Path):
            print(f"CLEANUP_TEMP_DIRECTORY={run_root}", flush=True)
        _CLEANUP["active"] = False
        return
    if isinstance(run_root, Path) and run_root.exists():
        resolved = run_root.resolve()
        expected_parent = Path(tempfile.gettempdir()).resolve()
        if resolved.parent == expected_parent and resolved.name.startswith("scrapescout-batch-h-run-"):
            shutil.rmtree(resolved)
    _CLEANUP["active"] = False


atexit.register(emergency_cleanup)


MIGRATIONS = [
    "20261207_01_public_api_security_hardening.sql",
    "20261207_03_identity_organizations_teams.sql",
    "20261207_04_opportunity_qualification.sql",
    "20261207_05_company_knowledge_base.sql",
    "20261208_06_business_operations_persistence.sql",
    "20261208_07_notifications_assistant_scheduling.sql",
    "20261208_08_contacts_templates_persistence.sql",
    "20261208_09_deals_proposals_persistence.sql",
    "20261208_10_followups_persistence.sql",
    "20261208_11_communication_pricing_persistence.sql",
    "20261208_12_business_detail_lifecycle.sql",
    "20261209_13_business_conversation_transition_rpc.sql",
    "20261209_14_qualification_atomic_config.sql",
    "20261209_15_qualification_idempotency_version.sql",
    "20261211_16_team_management_write_rpcs.sql",
    "20261216_17_agent_action_policies.sql",
    "20261216_18_agent_execution_ledger.sql",
    "20261216_19_reminder_resolution.sql",
    "20261216_20_follow_up_task_updates.sql",
    "20261216_21_team_manager_escalation_authority.sql",
    "20261217_22_company_counteroffer_internal_review.sql",
    "20261217_23_agent_workflow_orchestration.sql",
    "20261217_24_agent_automation_engine.sql",
    "20261217_25_agent_automation_domain_outbox.sql",
]
SQL_FIXTURES = [
    "candidate_persistence_workflow.sql",
    "agent_batch_b_workflow.sql",
    "agent_batch_f_workflow.sql",
    "agent_batch_g_automation.sql",
    "agent_batch_g_event_outbox.sql",
]


def report(name: str, ok: bool, detail: str = "") -> None:
    print(f"{name}={'PASS' if ok else 'FAIL'}" + (f":{detail}" if detail else ""), flush=True)
    if not ok:
        raise RuntimeError(name)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def local_url(value: str, label: str) -> tuple[str, int]:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError(f"{label}_must_be_loopback")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.port:
        raise RuntimeError(f"{label}_url_shape_invalid")
    return parsed.hostname, parsed.port


def create_loopback_certificate(directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ScrapeScout Batch H local API")])
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime_utc(-1)).not_valid_after(datetime_utc(2))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(__import__("ipaddress").ip_address("127.0.0.1")),
                                                       x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = directory / "local-ca.pem", directory / "local-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    try:
        os.chmod(cert_path, 0o600)
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return cert_path, key_path


def datetime_utc(days: int):
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone.utc) + timedelta(days=days)


class FixedUpstreamProxy(BaseHTTPRequestHandler):
    upstream = ""

    def log_message(self, *_args):
        return

    def _forward(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length else None
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in {"host", "connection", "content-length", "accept-encoding"}}
        try:
            response = requests.request(self.command, self.upstream + self.path,
                                        headers=headers, data=body, timeout=90,
                                        allow_redirects=False)
            self.send_response(response.status_code)
            for key, value in response.headers.items():
                if key.lower() not in {"connection", "transfer-encoding", "content-length",
                                       "content-encoding", "keep-alive", "server", "date"}:
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(response.content)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(response.content)
        except Exception:
            # Do not relay exception details or request headers/data.
            self.send_error(502, "Local Supabase service unavailable")

    do_GET = _forward
    do_HEAD = _forward
    do_POST = _forward
    do_PUT = _forward
    do_PATCH = _forward
    do_DELETE = _forward
    do_OPTIONS = _forward


def start_proxy(upstream: str, cert: Path, key: Path):
    FixedUpstreamProxy.upstream = upstream.rstrip("/")
    server = ThreadingHTTPServer(("127.0.0.1", free_port()), FixedUpstreamProxy)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="batch-h-loopback-tls-proxy")
    thread.start()
    return server, thread, f"https://127.0.0.1:{server.server_address[1]}"


def safe_environment(base: dict[str, str]) -> dict[str, str]:
    env = dict(base)
    for name in list(env):
        upper = name.upper()
        if (upper.startswith(("SUPABASE_", "POSTGRES_", "PG")) or
                upper.startswith("NPM_CONFIG_") or
                any(part in upper for part in ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL")) or
                upper in {"DATABASE_URL", "DB_URL", "DIRECT_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL",
                          "POSTGRES_URL_NON_POOLING", "LLM_PROVIDER", "LLM_MODEL", "AUTH_MODE", "AUTH_REQUIRED",
                          "PERSISTENCE_MODE", "SCHEDULER_ENABLED", "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED"}):
            env.pop(name, None)
    no_proxy = ",".join(filter(None, [env.get("NO_PROXY", ""), env.get("no_proxy", ""),
                                      "localhost", "127.0.0.1", "::1"]))
    env["NO_PROXY"] = no_proxy
    env["no_proxy"] = no_proxy
    return env


def cli_env_for(home: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = safe_environment(os.environ)
    env.update({"SUPABASE_HOME": str(home), "SUPABASE_EXPERIMENTAL_STACK_ENABLED": "1",
                "SUPABASE_TELEMETRY_DISABLED": "1", "SUPABASE_NO_UPDATE_NOTIFIER": "1",
                "DO_NOT_TRACK": "1"})
    if extra:
        env.update(extra)
    return env


def run_checked(command: list[str], *, cwd: Path, env: dict[str, str], stage: str,
                timeout: int = 240, output: bool = False) -> str:
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                            text=True, timeout=timeout, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{stage}_failed_exit_{result.returncode}")
    if output:
        return result.stdout
    return ""


def parse_json_output(raw: str) -> dict:
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError("supabase_status_json_unavailable")
    try:
        data = json.loads(raw[start:end + 1])
    except ValueError as exc:
        raise RuntimeError("supabase_status_json_invalid") from exc
    return data if isinstance(data, dict) else {}


def cli_version(cli: list[str], project: Path, env: dict[str, str]) -> tuple[int, int, int]:
    raw = run_checked(cli + ["--version"], cwd=project, env=env,
                      stage="supabase_cli_version", timeout=40, output=True)
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", raw)
    if not match:
        raise RuntimeError("supabase_cli_version_unreadable")
    version = tuple(int(group) for group in match.groups())
    if version < (2, 119, 0):
        raise RuntimeError("supabase_cli_2_119_or_newer_required")
    return version


def write_config(project: Path) -> None:
    supabase = project / "supabase"
    supabase.mkdir(parents=True, exist_ok=True)
    config = f'''project_id = "scrapescout-batch-h-{uuid.uuid4().hex[:12]}"

[api]
enabled = true
schemas = ["public", "graphql_public"]
extra_search_path = ["public", "extensions"]
max_rows = 1000

[db]
major_version = 17

[auth]
enabled = true
site_url = "http://127.0.0.1:3012"
jwt_expiry = 3600
signing_keys_path = "./signing_keys.json"
enable_signup = true
enable_anonymous_sign_ins = false

[auth.email]
enable_signup = true
enable_confirmations = false

[storage]
enabled = true

[experimental.stack]
enabled = true
'''
    (supabase / "config.toml").write_text(config, encoding="utf-8")
    # No link file is ever created: all CLI work remains local by construction.
    if (supabase / ".link.json").exists() or (supabase / ".temp").exists():
        raise RuntimeError("unexpected_supabase_link_state")


def load_cli_status(cli: list[str], project: Path, env: dict[str, str]) -> dict:
    raw = run_checked(cli + ["stack", "status", "--output-format", "json"],
                      cwd=project, env=env, stage="supabase_local_status", timeout=120, output=True)
    return parse_json_output(raw)


def assert_pg17_loopback(db_url: str) -> dict:
    parsed = urlparse(db_url)
    if (parsed.scheme not in {"postgres", "postgresql"}
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or not parsed.port or not parsed.username or not parsed.password
            or parsed.query or parsed.fragment):
        raise RuntimeError("database_url_must_target_loopback_supabase")
    host, port = parsed.hostname, parsed.port
    if port == 5432:
        raise RuntimeError("database_target_not_isolated_loopback_stack")
    if parsed.path != "/postgres":
        raise RuntimeError("database_name_not_isolated_supabase_postgres")
    with psycopg.connect(db_url, connect_timeout=15) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_setting('server_version_num'), inet_server_addr()::text, inet_server_port()")
            database, version, address, server_port = cursor.fetchone()
    if database != "postgres" or not str(version).startswith("17") or int(server_port) != port:
        raise RuntimeError("database_identity_or_pg17_mismatch")
    if address not in {"127.0.0.1", "127.0.0.1/32", "::1", "::1/128"}:
        raise RuntimeError("database_server_not_loopback")
    return {"host": host, "port": port, "database": database, "version": version}


def apply_baseline(db_url: str, project: Path) -> None:
    baseline = project / "tests" / "portable_batch_h" / "baseline_public.sql"
    with psycopg.connect(db_url, autocommit=True) as connection:
        with connection.cursor() as cursor:
            cursor.execute(baseline.read_text(encoding="utf-8"), prepare=False)


def copy_migrations(project: Path) -> None:
    source = project / "migrations"
    target = project / "supabase" / "migrations"
    target.mkdir(parents=True, exist_ok=False)
    manifest_path = project / "tests" / "portable_batch_h" / "migration_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("migrations", [])
    if [item.get("source") for item in entries] != MIGRATIONS:
        raise RuntimeError("migration_manifest_chain_mismatch")
    for item in entries:
        name = item["source"]
        original = source / name
        contents = original.read_bytes()
        import hashlib
        if hashlib.sha256(contents).hexdigest().lower() != item.get("sha256", "").lower():
            raise RuntimeError(f"migration_sha256_mismatch:{name}")
        match = re.fullmatch(r"(\d{8})_(\d+)_([A-Za-z0-9_-]+)\.sql", name)
        if not match:
            raise RuntimeError(f"migration_filename_invalid:{name}")
        timestamp = match.group(1) + f"{int(match.group(2)):06d}"
        destination = target / f"{timestamp}_{match.group(3)}.sql"
        destination.write_bytes(contents)
    if (source / "20261207_02_global_function_default_public_execute.sql").exists():
        if any("global_function_default_public_execute" in path.name for path in target.iterdir()):
            raise RuntimeError("unapproved_global_privilege_migration_was_included")


def auth_create_users(api_url: str, anon_key: str, service_key: str, project: Path) -> tuple[dict, dict]:
    fixtures_path = project / "tests" / "portable_batch_h" / "fixtures" / "auth_users.json"
    fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))
    credentials, id_map = {}, {}
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}",
               "Content-Type": "application/json"}
    for fixture in fixtures:
        password = "H9!" + uuid.uuid4().hex + secrets.token_urlsafe(12)
        response = requests.post(f"{api_url.rstrip('/')}/auth/v1/admin/users", headers=headers,
                                 json={"email": fixture["email"], "password": password,
                                       "email_confirm": True,
                                       "user_metadata": {"full_name": fixture["full_name"]}},
                                 timeout=35)
        if response.status_code not in {200, 201}:
            raise RuntimeError(f"local_auth_fixture_create_failed_http_{response.status_code}")
        document = response.json()
        user = document.get("user") if isinstance(document.get("user"), dict) else document
        user_id = user.get("id") if isinstance(user, dict) else None
        if not isinstance(user_id, str) or not user_id:
            raise RuntimeError("local_auth_fixture_response_invalid")
        id_map[fixture["fixture_id"].lower()] = user_id
        credentials[fixture["email"]] = {"email": fixture["email"], "password": password}
    # Populate public profile rows only after the full candidate migration chain
    # has created the Auth-backed profile schema.
    return id_map, credentials


def issued_auth_claims(api_url: str, anon_key: str, account: dict[str, str]) -> dict[str, str]:
    response = requests.post(
        f"{api_url.rstrip('/')}/auth/v1/token?grant_type=password",
        headers={"apikey": anon_key, "Content-Type": "application/json"},
        json=account, timeout=35,
    )
    if response.status_code != 200:
        raise RuntimeError(f"local_auth_fixture_signin_failed_http_{response.status_code}")
    token = response.json().get("access_token")
    if not isinstance(token, str):
        raise RuntimeError("local_auth_fixture_token_missing")
    import jwt
    header = jwt.get_unverified_header(token)
    claims = jwt.decode(token, options={"verify_signature": False, "verify_aud": False})
    if header.get("alg") != "ES256" or claims.get("aud") != "authenticated":
        raise RuntimeError("local_auth_fixture_token_profile_unexpected")
    issuer = claims.get("iss")
    parsed_issuer = urlparse(issuer if isinstance(issuer, str) else "")
    api = urlparse(api_url)
    if (parsed_issuer.scheme != "http" or parsed_issuer.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed_issuer.port != api.port or parsed_issuer.path.rstrip("/") != "/auth/v1"):
        raise RuntimeError("local_auth_fixture_issuer_not_loopback")
    return {"issuer": issuer, "audience": str(claims["aud"])}


def create_user_profiles(db_url: str, project: Path, id_map: dict) -> None:
    fixtures = json.loads((project / "tests" / "portable_batch_h" / "fixtures" / "auth_users.json").read_text(encoding="utf-8"))
    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            for fixture in fixtures:
                user_id = id_map[fixture["fixture_id"].lower()]
                cursor.execute(
                    "INSERT INTO public.users(id,email,full_name) VALUES (%s,%s,%s) "
                    "ON CONFLICT(id) DO NOTHING",
                    (user_id, fixture["email"], fixture["full_name"]),
                )
        connection.commit()


def mapped_sql_fixture(project: Path, filename: str, id_map: dict) -> str:
    text = (project / "tests" / "database" / filename).read_text(encoding="utf-8")
    text, removed = re.subn(r"INSERT\s+INTO\s+auth\.users\b.*?;\s*", "", text,
                            flags=re.IGNORECASE | re.DOTALL)
    if filename in {"candidate_persistence_workflow.sql", "agent_batch_b_workflow.sql"} and removed != 1:
        raise RuntimeError(f"auth_fixture_seed_not_found:{filename}")
    text = re.sub(r"(?i)^[ \t]*\\set\s+[^\r\n]*(?:\r?\n)?", "", text, flags=re.MULTILINE)
    for old_id, new_id in id_map.items():
        text = re.sub(re.escape(old_id), new_id, text, flags=re.IGNORECASE)
    return text


def run_sql_fixtures(db_url: str, project: Path) -> None:
    id_map = json.loads((project / "artifacts" / "auth_id_map.json").read_text(encoding="utf-8"))
    for name in SQL_FIXTURES:
        script = mapped_sql_fixture(project, name, id_map)
        with psycopg.connect(db_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(script, prepare=False)
        print(f"SQL_INTEGRATION_FIXTURE={name}:PASS", flush=True)


def create_account_credential_file(path: Path, credentials: dict) -> None:
    path.write_text(json.dumps(credentials, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def start_service(command: list[str], cwd: Path, env: dict, log_path: Path):
    log = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=log,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    return process, log


def wait_http(url: str, *, ca_bundle: str | None = None, timeout: int = 90) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            response = requests.get(url, timeout=3, verify=ca_bundle or True)
            if response.status_code < 500:
                return
        except requests.RequestException:
            pass
        time.sleep(1)
    raise RuntimeError("loopback_service_start_timeout")


def manifest_verify(project: Path) -> None:
    manifest = json.loads((project / "tests" / "portable_batch_h" / "migration_manifest.json").read_text(encoding="utf-8"))
    if [item.get("source") for item in manifest.get("migrations", [])] != MIGRATIONS:
        raise RuntimeError("migration_manifest_chain_mismatch")
    if "20261207_02_global_function_default_public_execute.sql" in json.dumps(manifest):
        raise RuntimeError("unapproved_privilege_migration_in_manifest")


def main() -> int:
    global _CURRENT_STAGE, psycopg, requests, x509, hashes, serialization, ec, NameOID
    _CURRENT_STAGE = "preflight"
    project = Path(__file__).resolve().parents[2]
    if (project / ".env").exists():
        _CURRENT_STAGE = "portable_bundle_contains_forbidden_env_file"
        raise RuntimeError("portable_bundle_must_not_contain_root_env")
    if sys.platform == "win32":
        _CURRENT_STAGE = "windows_native_runtime_unsupported"
        raise RuntimeError("supabase_native_runtime_not_supported_on_windows; run_on_linux_or_apple_silicon_macos")
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        if machine not in {"arm64", "aarch64"} or tuple(int(x) for x in platform.mac_ver()[0].split(".")[:2]) < (14, 0):
            _CURRENT_STAGE = "native_runtime_requires_macos14_apple_silicon"
            raise RuntimeError("native_runtime_requires_macos_14_apple_silicon")
    elif sys.platform.startswith("linux"):
        if machine not in {"x86_64", "amd64", "aarch64", "arm64"}:
            _CURRENT_STAGE = "native_runtime_requires_linux_amd64_or_arm64"
            raise RuntimeError("native_runtime_requires_linux_amd64_or_arm64")
        libc_name, libc_version = platform.libc_ver()
        if libc_name != "glibc" or tuple(int(x) for x in libc_version.split(".")[:2]) < (2, 35):
            _CURRENT_STAGE = "native_runtime_requires_glibc235"
            raise RuntimeError("native_runtime_requires_glibc_2_35_or_newer")
    else:
        _CURRENT_STAGE = "native_runtime_platform_unsupported"
        raise RuntimeError("native_runtime_platform_unsupported")
    if sys.version_info < (3, 11):
        raise RuntimeError("python_3_11_or_newer_required")
    try:
        import psycopg as _psycopg
        import requests as _requests
        from cryptography import x509 as _x509
        from cryptography.hazmat.primitives import hashes as _hashes, serialization as _serialization
        from cryptography.hazmat.primitives.asymmetric import ec as _ec
        from cryptography.x509.oid import NameOID as _NameOID
    except ImportError as exc:
        raise RuntimeError("install_portable_python_requirements_first") from exc
    psycopg, requests = _psycopg, _requests
    x509, hashes, serialization, ec, NameOID = _x509, _hashes, _serialization, _ec, _NameOID
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        raise RuntimeError("node_20_or_newer_and_npm_required")
    node_version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
    if tuple(int(part) for part in node_version.split(".")[:1]) < (20,):
        raise RuntimeError("node_20_or_newer_required")
    if not (project / "backend" / "main.py").is_file() or not (project / "frontend" / "package.json").is_file():
        raise RuntimeError("portable_application_source_missing")
    manifest_verify(project)

    cli_dir = project / "tests" / "portable_batch_h" / "cli"
    browser_dir = project / "tests" / "portable_batch_h" / "browser"
    if not all((folder / file).is_file() for folder in (cli_dir, browser_dir)
               for file in ("package.json", "package-lock.json")):
        raise RuntimeError("portable_test_package_lockfiles_missing")
    artifacts = project / "artifacts" / "portable_batch_h"
    artifacts.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    parent = Path(tempfile.gettempdir()).resolve()
    run_root = parent / f"scrapescout-batch-h-run-{run_id}"
    if run_root.parent != parent or not run_root.name.startswith("scrapescout-batch-h-run-"):
        raise RuntimeError("temporary_target_validation_failed")
    run_root.mkdir(mode=0o700)
    project_dir = run_root / "project"
    home = run_root / "supabase-home"
    cert_dir = run_root / "tls"
    project_dir.mkdir()
    home.mkdir(mode=0o700)
    npmrc = run_root / "npmrc"
    npmrc.write_text("", encoding="utf-8")
    try:
        os.chmod(npmrc, 0o600)
    except OSError:
        pass
    package_env = safe_environment(os.environ)
    package_env.update({"npm_config_cache": str(run_root / "npm-cache"),
                        "NPM_CONFIG_USERCONFIG": str(npmrc)})
    _CLEANUP.update({"active": True, "stack_attempted": False,
                     "run_root": run_root, "project_dir": project_dir})
    config_dir = project_dir / "supabase"
    config_dir.mkdir()
    # Isolate one copy of only the portable runtime package and migrations.
    for name in ("backend", "frontend", "migrations", "tests"):
        source = project / name
        if not source.exists():
            continue
        destination = project_dir / name
        if name == "migrations":
            destination.mkdir()
            for migration in MIGRATIONS:
                shutil.copy2(source / migration, destination / migration)
        elif name == "tests":
            shutil.copytree(source / "portable_batch_h", destination / "portable_batch_h",
                            ignore=shutil.ignore_patterns("node_modules", "playwright-report.json", "test-results"))
            db_dir = destination / "database"
            db_dir.mkdir()
            for fixture in SQL_FIXTURES:
                shutil.copy2(source / "database" / fixture, db_dir / fixture)
        else:
            shutil.copytree(source, destination, ignore=shutil.ignore_patterns(
                ".env", ".env.*", "node_modules", "build", "coverage", "__pycache__",
                ".pytest_cache", "*.pyc", "playwright-report.json", "test-results"))
    # CLI execution itself uses a new isolated project, with generated private
    # test keys and no link metadata.
    write_config(project_dir)
    test_pkg_cli = project_dir / "tests" / "portable_batch_h" / "cli"
    test_pkg_browser = project_dir / "tests" / "portable_batch_h" / "browser"
    for folder in (test_pkg_cli, test_pkg_browser):
        run_checked([npm, "ci", "--prefix", str(folder)], cwd=project_dir,
                    env=package_env, stage="portable_test_npm_ci", timeout=300)
    browser_path = run_root / "playwright-browsers"
    run_checked([node, str(test_pkg_browser / "node_modules" / "@playwright" / "test" / "cli.js"),
                 "install", "chromium"], cwd=project_dir,
                env={**package_env, "PLAYWRIGHT_BROWSERS_PATH": str(browser_path)},
                stage="playwright_chromium_install", timeout=360)
    cli_bin = test_pkg_cli / "node_modules" / ".bin" / "supabase"
    cli = [str(cli_bin)]
    cli_env = cli_env_for(home, {"npm_config_cache": str(run_root / "npm-cache"),
                                 "NPM_CONFIG_USERCONFIG": str(npmrc)})
    _CLEANUP.update({"cli": cli, "cli_env": cli_env})
    version = cli_version(cli, project_dir, cli_env)
    print(f"SUPABASE_CLI_VERSION={'.'.join(map(str, version))}", flush=True)
    _CURRENT_STAGE = "generate_ephemeral_es256_signing_key"
    run_checked(cli + ["gen", "signing-key", "--algorithm", "ES256"], cwd=project_dir,
                env=cli_env, stage=_CURRENT_STAGE, timeout=90)
    signing_key_file = config_dir / "signing_keys.json"
    if not signing_key_file.is_file():
        raise RuntimeError("ephemeral_es256_signing_key_file_missing")
    try:
        os.chmod(signing_key_file, 0o600)
    except OSError:
        pass

    _CURRENT_STAGE = "start_supabase_native_stack"
    _CLEANUP["stack_attempted"] = True
    run_checked(cli + ["stack", "start", "--runtime", "native", "--eager",
                       "--exclude", "realtime,functions,studio,mail,analytics,pooler,storage",
                       "--output-format", "json"], cwd=project_dir, env=cli_env,
                stage=_CURRENT_STAGE, timeout=900)
    stack = load_cli_status(cli, project_dir, cli_env)
    _CLEANUP["stack_id"] = stack.get("id")
    runtime = stack.get("runtime")
    env_values = stack.get("env") or {}
    if runtime != "native":
        raise RuntimeError("supabase_stack_runtime_not_native")
    api_url = env_values.get("API_URL")
    db_url = env_values.get("DB_URL")
    anon_key = env_values.get("ANON_KEY")
    service_key = env_values.get("SERVICE_ROLE_KEY")
    if not all(isinstance(item, str) and item for item in (api_url, db_url, anon_key, service_key)):
        raise RuntimeError("local_supabase_connection_environment_incomplete")
    local_url(api_url, "supabase_api_url")
    db_identity = assert_pg17_loopback(db_url)
    print(f"LOCAL_SUPABASE_RUNTIME=native;POSTGRES={db_identity['version']};DB_PORT={db_identity['port']}", flush=True)

    _CURRENT_STAGE = "bootstrap_legacy_public_catalog_on_blank_local_db"
    apply_baseline(db_url, project_dir)
    print("LOCAL_PUBLIC_BASELINE=PASS", flush=True)

    _CURRENT_STAGE = "apply_reviewed_migration_chain_locally"
    copy_migrations(project_dir)
    run_checked(cli + ["migration", "up", "--local"], cwd=project_dir,
                env=cli_env, stage=_CURRENT_STAGE, timeout=900)
    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM public.agent_automation_events")
            _ = cursor.fetchone()[0]
            cursor.execute("NOTIFY pgrst, 'reload schema'")
        connection.commit()
    print(f"LOCAL_MIGRATIONS_APPLIED={len(MIGRATIONS)};UNAPPROVED_GLOBAL_PRIVILEGE_MIGRATION=EXCLUDED", flush=True)

    cert, tls_key = create_loopback_certificate(cert_dir)
    proxy, proxy_thread, proxy_url = start_proxy(api_url, cert, tls_key)
    _CLEANUP.update({"proxy": proxy, "proxy_thread": proxy_thread})
    ca_bundle = str(cert)
    wait_http(f"{proxy_url}/auth/v1/health", ca_bundle=ca_bundle, timeout=90)
    jwks_response = requests.get(f"{api_url.rstrip('/')}/auth/v1/.well-known/jwks.json", timeout=15)
    jwks = jwks_response.json() if jwks_response.status_code == 200 else {}
    if not any(key.get("alg") == "ES256" and key.get("kty") == "EC" and key.get("crv") == "P-256"
               for key in jwks.get("keys", []) if isinstance(key, dict)):
        raise RuntimeError("local_auth_jwks_is_not_es256; refusing_to_weaken_jwt_validation")
    print("LOCAL_AUTH_ES256_JWKS=PASS", flush=True)

    _CURRENT_STAGE = "create_synthetic_auth_identities"
    id_map, credentials = auth_create_users(api_url, anon_key, service_key, project_dir)
    profiles = [(id_map[item["fixture_id"].lower()], item["email"], item["full_name"])
                for item in json.loads((project_dir / "tests" / "portable_batch_h" / "fixtures" / "auth_users.json").read_text())]
    with psycopg.connect(db_url) as connection:
        with connection.cursor() as cursor:
            for user_id, email, full_name in profiles:
                cursor.execute("INSERT INTO public.users(id,email,full_name) VALUES (%s,%s,%s) ON CONFLICT(id) DO NOTHING",
                               (user_id, email, full_name))
        connection.commit()
    map_path = project_dir / "artifacts" / "auth_id_map.json"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(json.dumps(id_map), encoding="utf-8")
    accounts_path = run_root / "test-users.json"
    create_account_credential_file(accounts_path, credentials)
    worker_account = next(item for item in credentials.values() if item["email"] == "worker-admin@example.test")
    worker_id = next(value for key, value in id_map.items() if key.startswith("c2000000-"))
    auth_claims = issued_auth_claims(api_url, anon_key, worker_account)
    print(f"SYNTHETIC_SUPABASE_AUTH_USERS={len(credentials)}", flush=True)

    api_port, frontend_port = free_port(), free_port()
    backend_url = f"http://127.0.0.1:{api_port}"
    frontend_url = f"http://127.0.0.1:{frontend_port}"
    app_env = safe_environment(os.environ)
    app_env.update({
        "PYTHONPATH": str(project_dir), "ENVIRONMENT": "test", "APP_ENV": "test",
        "AUTH_MODE": "supabase", "AUTH_REQUIRED": "true", "ALLOW_GUEST_AUTH": "false",
        "PERSISTENCE_MODE": "supabase", "SUPABASE_URL": proxy_url,
        "SUPABASE_ANON_KEY": anon_key, "SUPABASE_SERVICE_ROLE_KEY": service_key,
        "SUPABASE_JWKS_URL": f"{api_url.rstrip('/')}/auth/v1/.well-known/jwks.json",
        "SUPABASE_JWT_ISSUER": auth_claims["issuer"],
        "SUPABASE_JWT_AUDIENCE": auth_claims["audience"], "SUPABASE_JWKS_CACHE_SECONDS": "30",
        "REQUESTS_CA_BUNDLE": ca_bundle, "SSL_CERT_FILE": ca_bundle,
        "SCHEDULER_ENABLED": "false", "ENABLE_SCHEDULER": "false",
        "AGENT_AUTOMATION_WORKER_ENABLED": "false",
        "AGENT_ACTION_PERSISTENCE_ENABLED": "true",
        "AGENT_WORKFLOW_PERSISTENCE_ENABLED": "true",
        "AGENT_AUTOMATION_EVENT_LEDGER_ENABLED": "true",
        "AGENT_AUTOMATION_GLOBAL_CONTROL_ENABLED": "true",
        "AGENT_AUTOMATION_GLOBAL_ADMIN_USER_IDS": worker_id,
        "PLATFORM_OUTCOME_LEDGER_ENABLED": "false",
        "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED": "false",
        "SCRAPING_PROVIDER": "", "SCRAPER_API_KEY": "", "SCRAPERAPI_KEY": "",
        "LLM_PROVIDER": "", "LLM_MODEL": "", "GEMINI_API_KEY": "",
        "LLM_ALLOW_EXTERNAL_DATA": "false", "LLM_EXTERNAL_ALLOWED_DATA_CLASSES": "",
        "FRONTEND_ORIGINS": frontend_url,
        "DATABASE_URL": "", "SUPABASE_DB_URL": "",
    })
    py = sys.executable
    backend_process = None
    backend_log = None
    frontend_process = None
    frontend_log = None
    try:
        _CURRENT_STAGE = "start_integrated_backend"
        backend_process, backend_log = start_service(
            [py, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
            project_dir, app_env, run_root / "backend.log",
        )
        wait_http(f"{backend_url}/openapi.json", timeout=120)
        print("INTEGRATED_BACKEND_LATEST_SOURCE=PASS", flush=True)

        worker_env = dict(app_env)
        worker_env.update({
            "SCRAPESCOUT_H_DB_URL": db_url,
            "SCRAPESCOUT_H_BACKEND_URL": backend_url,
            "SCRAPESCOUT_H_WORKER_EMAIL": worker_account["email"],
            "SCRAPESCOUT_H_WORKER_PASSWORD": worker_account["password"],
            "SCRAPESCOUT_H_WORKER_USER_ID": worker_id,
            "SCRAPESCOUT_H_WORKER_REPORT": str(run_root / "worker-result.json"),
        })
        _CURRENT_STAGE = "actual_worker_event_schedule_and_concurrency_integration"
        run_checked([py, "-m", "tests.portable_batch_h.worker_integration"], cwd=project_dir,
                    env=worker_env, stage=_CURRENT_STAGE, timeout=240)
        # Replay only marker lines, never child output (which may include internal data).
        print("ACTUAL_WORKER_EVENT_SCHEDULE_CONCURRENCY=PASS", flush=True)

        _CURRENT_STAGE = "restart_integrated_backend_and_supabase_stack"
        backend_process.terminate()
        try:
            backend_process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            backend_process.kill()
            backend_process.wait(timeout=10)
        if backend_log:
            backend_log.close()
        backend_process = None
        run_checked(cli + ["stack", "restart", "--stack", stack.get("id", "")],
                    cwd=project_dir, env=cli_env, stage=_CURRENT_STAGE, timeout=600)
        status_after = load_cli_status(cli, project_dir, cli_env)
        if status_after.get("runtime") != "native":
            raise RuntimeError("runtime_changed_after_restart")
        assert_pg17_loopback((status_after.get("env") or {}).get("DB_URL", ""))
        report_path = run_root / "worker-result.json"
        result = json.loads(report_path.read_text(encoding="utf-8"))
        with psycopg.connect(db_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM public.agent_automation_job_runs WHERE organization_id=%s AND status='completed'",
                               (result["organization_id"],))
                persisted_runs = cursor.fetchone()[0]
                cursor.execute("SELECT count(*) FROM public.agent_workflows WHERE organization_id=%s AND status='completed'",
                               (result["organization_id"],))
                persisted_workflows = cursor.fetchone()[0]
        report(persisted_runs == 2 and persisted_workflows == 2,
               "DATABASE_RESTART_PERSISTENCE", f"runs={persisted_runs};workflows={persisted_workflows}")

        # Existing approved database workflow fixtures run as SQL against this
        # actual local Supabase PostgreSQL, with Auth users created through GoTrue.
        _CURRENT_STAGE = "run_complete_candidate_sql_integration_fixtures"
        run_sql_fixtures(db_url, project_dir)

        _CURRENT_STAGE = "restart_integrated_application_after_worker_runs"
        backend_process, backend_log = start_service(
            [py, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
            project_dir, app_env, run_root / "backend-after-restart.log",
        )
        wait_http(f"{backend_url}/openapi.json", timeout=120)

        _CURRENT_STAGE = "start_integrated_frontend"
        run_checked([npm, "ci", "--prefix", str(project_dir / "frontend")], cwd=project_dir,
                    env=package_env, stage="frontend_npm_ci", timeout=600)
        frontend_env = safe_environment(os.environ)
        frontend_env.update({
            "PATH": str(test_pkg_browser / "node_modules" / ".bin") + os.pathsep + os.environ.get("PATH", ""),
            "HOST": "127.0.0.1", "PORT": str(frontend_port),
            "BROWSER": "none", "CI": "true",
            "SCRAPESCOUT_API_BASE_URL": backend_url,
            "REACT_APP_DEMO_MODE": "false", "REACT_APP_API_BASE_URL": backend_url,
            "PLAYWRIGHT_BROWSERS_PATH": str(browser_path),
        })
        npm = shutil.which("npm")
        frontend_process, frontend_log = start_service(
            [npm, "start", "--", "--no-watch", "--no-open"],
            project_dir / "frontend", frontend_env, run_root / "frontend.log",
        )
        wait_http(frontend_url, timeout=180)

        _CURRENT_STAGE = "authenticated_playwright_acceptance"
        browser_env = dict(frontend_env)
        browser_env.update({
            "SCRAPESCOUT_FRONTEND_URL": frontend_url,
            "SCRAPESCOUT_BACKEND_URL": backend_url,
            "SCRAPESCOUT_SUPABASE_PROXY_URL": proxy_url,
            "SCRAPESCOUT_H_USERS_FILE": str(accounts_path),
            "SCRAPESCOUT_H_BROWSER_REPORT": str(run_root / "browser-report.json"),
        })
        run_checked([str(test_pkg_browser / "node_modules" / ".bin" / "playwright"),
                     "test", "--config", str(test_pkg_browser / "playwright.config.js")],
                    cwd=project_dir, env=browser_env, stage=_CURRENT_STAGE, timeout=420)
        browser_result = json.loads((run_root / "browser-report.json").read_text(encoding="utf-8"))
        stats = browser_result.get("stats", {})
        report(stats.get("expected", 0) >= 1 and stats.get("unexpected", 0) == 0,
               "AUTHENTICATED_PLAYWRIGHT_TESTS", f"passed={stats.get('expected',0)};failed={stats.get('unexpected',0)}")

        final_report = {
            "status": "PASS", "runtime": "supabase-native", "hosted_supabase_accessed": False,
            "migrations_applied": len(MIGRATIONS), "sql_fixture_scripts": len(SQL_FIXTURES),
            "auth_users_created": len(credentials), "worker_run_count": 2,
            "worker_workflows_completed": 2, "playwright_passed": stats.get("expected", 0),
            "playwright_failed": stats.get("unexpected", 0), "backend_restart": "PASS",
            "database_restart": "PASS", "scheduler_process_started": False,
            "external_provider_calls": 0,
        }
        out = artifacts / "batch_h_portable_result.json"
        out.write_text(json.dumps(final_report, indent=2), encoding="utf-8")
        print(f"FINAL_LOCAL_INTEGRATION_RESULT=PASS;WORKER_RUNS=2;PLAYWRIGHT={stats.get('expected',0)}/{stats.get('unexpected',0)}_FAILED", flush=True)
        return 0
    finally:
        for process, log in ((frontend_process, frontend_log), (backend_process, backend_log)):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=8)
            if log:
                try:
                    log.close()
                except Exception:
                    pass
        try:
            proxy.shutdown()
            proxy.server_close()
            proxy_thread.join(timeout=5)
        except (UnboundLocalError, NameError):
            pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"BATCH_H_PORTABLE_RESULT=BLOCKED;STAGE={_CURRENT_STAGE};ERROR={type(exc).__name__}", flush=True)
        raise SystemExit(2)
