"""Run actual concurrent CAS/idempotency checks against a disposable local PG17 database."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import time


PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "tests" / "database" / "qualification_atomic_concurrency_seed.sql"


def run_psql(host: str, port: int, database: str, *, sql: str | None = None, file: Path | None = None):
    command = [
        str(PSQL), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
        "-h", host, "-p", str(port), "-U", "postgres", "-d", database,
    ]
    if sql is not None:
        command.extend(["-c", sql])
    elif file is not None:
        command.extend(["-f", str(file)])
    return subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)


def concurrent_pair(host: str, port: int, database: str, sql_a: str, sql_b: str):
    base = [
        str(PSQL), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
        "-h", host, "-p", str(port), "-U", "postgres", "-d", database, "-c",
    ]
    first = subprocess.Popen(base + [sql_a], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = subprocess.Popen(base + [sql_b], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out_a, err_a = first.communicate(timeout=30)
    out_b, err_b = second.communicate(timeout=30)
    return (first.returncode, out_a, err_a), (second.returncode, out_b, err_b)


def membership_race_after_rpc_lock(host: str, port: int, database: str, evaluation_sql: str,
                                   membership_sql: str):
    """Start membership revocation only after RPC is visibly inside its delay trigger."""
    base = [
        str(PSQL), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
        "-h", host, "-p", str(port), "-U", "postgres", "-d", database, "-c",
    ]
    evaluation = subprocess.Popen(base + [evaluation_sql], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 10
    observed_lock_window = False
    while time.monotonic() < deadline:
        if evaluation.poll() is not None:
            out, err = evaluation.communicate()
            return (evaluation.returncode, out, err), None
        probe = run_psql(host, port, database, sql=(
            "SELECT count(*) FROM pg_catalog.pg_stat_activity "
            "WHERE datname = current_database() AND state='active' "
            "AND wait_event='PgSleep' AND query LIKE '%race-auth-lock-eval%';"
        ))
        if probe.returncode == 0 and probe.stdout.strip() == "1":
            observed_lock_window = True
            break
        time.sleep(0.05)
    if not observed_lock_window:
        evaluation.kill()
        out, err = evaluation.communicate()
        return (evaluation.returncode or 1, out, "RPC authorization lock window was not observed. " + err), None
    membership = subprocess.Popen(base + [membership_sql], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
    out_a, err_a = evaluation.communicate(timeout=15)
    out_b, err_b = membership.communicate(timeout=15)
    return (evaluation.returncode, out_a, err_a), (membership.returncode, out_b, err_b)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("refusing non-loopback PostgreSQL host")
    if not args.database.startswith("scrapescout_m14_"):
        parser.error("database name must use the disposable scrapescout_m14_ prefix")
    if not (0 < args.port < 65536) or not PSQL.is_file():
        parser.error("invalid PostgreSQL port or expected PostgreSQL 17 psql.exe is missing")

    target = run_psql(args.host, args.port, args.database,
                      sql="SELECT current_database() || '|' || inet_server_addr() || '|' || inet_server_port() || '|' || current_setting('server_version_num');")
    expected = f"{args.database}|127.0.0.1/32|{args.port}|17"
    if target.returncode or not target.stdout.strip().startswith(expected):
        print("TARGET_CHECK=FAIL")
        return 2
    seed = run_psql(args.host, args.port, args.database, file=SEED)
    if seed.returncode:
        print("FIXTURE_SETUP=FAIL")
        print(seed.stderr.strip())
        return seed.returncode

    cfg_base = "'{\"allowed_services\":[\"web_development\",\"mobile_applications\",\"custom_software\",\"saas_development\",\"ai_ml\",\"ui_ux\"],\"priority_bands\":{\"high\":80,\"medium\":65,\"low\":50},\"minimum_qualification_score\":{threshold},\"minimum_description_chars\":40,\"reject_expired\":true}'::jsonb"
    weights = "'{\"service_fit\":25,\"technology_fit\":15,\"commercial_potential\":20,\"client_quality\":15,\"market_potential\":10,\"engagement_potential\":10,\"feasibility\":5}'::jsonb"
    org = "'c1000000-0000-4000-8000-000000000001'"
    actor = "'c2000000-0000-4000-8000-000000000001'"
    calls = []
    for threshold, key in ((66, "race-config-a"), (67, "race-config-b")):
        calls.append(
            "BEGIN; SELECT pg_catalog.pg_sleep(0.25); SELECT (public.save_organization_qualification_config_cas("
            f"{org},{actor},1,{cfg_base.replace('{threshold}', str(threshold))},{weights},true,'{key}'"
            ")).version; COMMIT;"
        )
    cfg_results = concurrent_pair(args.host, args.port, args.database, *calls)
    successes = sum(code == 0 for code, _, _ in cfg_results)
    stale_failures = sum(code != 0 and "qualification_config_version_conflict" in err
                         for code, _, err in cfg_results)
    if successes != 1 or stale_failures != 1:
        print("CONCURRENT_CONFIG_CAS=FAIL")
        for code, out, err in cfg_results:
            print(f"EXIT={code} OUT={out.strip()} ERROR={err.strip()}")
        return 3
    state = run_psql(args.host, args.port, args.database, sql=(
        "SELECT c.version || '|' || count(h.*) FROM public.organization_qualification_configs c "
        "JOIN public.organization_qualification_config_history h USING (organization_id) "
        f"WHERE c.organization_id={org} GROUP BY c.version;"
    ))
    if state.returncode or state.stdout.strip() != "2|2":
        print("CONCURRENT_CONFIG_HISTORY=FAIL")
        return 4
    print("CONCURRENT_CONFIG_CAS=PASS")
    print("CONFIG_VERSION_AND_AUDIT=PASS")

    association = run_psql(args.host, args.port, args.database, sql=(
        "SELECT id FROM public.organization_opportunity_associations "
        f"WHERE organization_id={org};"
    ))
    if association.returncode or not association.stdout.strip():
        print("ASSOCIATION_FIXTURE=FAIL")
        return 7
    association_id = association.stdout.strip().splitlines()[-1]
    decision = "'{\"eligibility\":{\"status\":\"eligible\",\"reasons\":[],\"matched_services\":[\"web_development\"]},\"qualification\":{\"status\":\"approved\",\"score\":80,\"priority\":\"high\",\"config_version\":2},\"criteria\":{}}'::jsonb"
    eval_sql = (
        "BEGIN; SELECT pg_catalog.pg_sleep(0.25); SELECT (public.record_opportunity_evaluation("
        f"{org},{actor},'{association_id}',2,'eligible',80,{decision},'race-eval-idempotent'"
        ")).qualifying_status; COMMIT;"
    )
    eval_results = concurrent_pair(args.host, args.port, args.database, eval_sql, eval_sql)
    if any(code != 0 for code, _, _ in eval_results):
        print("CONCURRENT_EVALUATION_IDEMPOTENCY=FAIL")
        for code, out, err in eval_results:
            print(f"EXIT={code} OUT={out.strip()} ERROR={err.strip()}")
        return 5
    state = run_psql(args.host, args.port, args.database, sql=(
        "SELECT a.qualifying_status || '|' || a.qualification_config_version || '|' || count(h.*) "
        "FROM public.organization_opportunity_associations a "
        "JOIN public.opportunity_qualification_history h ON h.association_id=a.id "
        f"WHERE a.organization_id={org} AND h.idempotency_key='race-eval-idempotent' "
        "GROUP BY a.qualifying_status,a.qualification_config_version;"
    ))
    if state.returncode or state.stdout.strip() != "approved|2|1":
        print("CONCURRENT_EVALUATION_HISTORY=FAIL")
        return 6
    print("CONCURRENT_EVALUATION_IDEMPOTENCY=PASS")
    print("QUALIFICATION_AUDIT_SINGLE_WRITE=PASS")

    trigger = run_psql(args.host, args.port, args.database, sql=(
        "CREATE FUNCTION public.__qa_delay_assoc_update() RETURNS trigger LANGUAGE plpgsql "
        "AS $f$ BEGIN PERFORM pg_catalog.pg_sleep(2); RETURN NEW; END $f$; "
        "CREATE TRIGGER __qa_delay_assoc_update BEFORE UPDATE ON public.organization_opportunity_associations "
        "FOR EACH ROW EXECUTE FUNCTION public.__qa_delay_assoc_update();"
    ))
    if trigger.returncode:
        print("AUTHORIZATION_LOCK_FIXTURE=FAIL")
        print(trigger.stderr.strip())
        return 8
    auth_lock_eval = (
        "BEGIN; SELECT (public.record_opportunity_evaluation("
        f"{org},{actor},'{association_id}',2,'eligible',80,{decision},'race-auth-lock-eval'"
        ")).qualifying_status; COMMIT;"
    )
    membership_change = (
        "BEGIN; SELECT pg_catalog.pg_sleep(0.1); UPDATE public.organization_memberships "
        f"SET status='inactive' WHERE organization_id={org} AND user_id={actor}; COMMIT;"
    )
    auth_results = membership_race_after_rpc_lock(args.host, args.port, args.database,
                                                  auth_lock_eval, membership_change)
    if auth_results[1] is None:
        print("AUTHORIZATION_MEMBERSHIP_LOCK=FAIL")
        code, out, err = auth_results[0]
        print(f"EVALUATION_EXIT={code} OUT={out.strip()} ERROR={err.strip()}")
        return 9
    if any(code != 0 for code, _, _ in auth_results):
        print("AUTHORIZATION_MEMBERSHIP_LOCK=FAIL")
        for code, out, err in auth_results:
            print(f"EXIT={code} OUT={out.strip()} ERROR={err.strip()}")
        return 9
    state = run_psql(args.host, args.port, args.database, sql=(
        "SELECT m.status || '|' || count(h.*) FROM public.organization_memberships m "
        "JOIN public.opportunity_qualification_history h ON h.organization_id=m.organization_id "
        "WHERE m.organization_id='c1000000-0000-4000-8000-000000000001' "
        "AND m.user_id='c2000000-0000-4000-8000-000000000001' "
        "AND h.idempotency_key='race-auth-lock-eval' GROUP BY m.status;"
    ))
    if state.returncode or state.stdout.strip() != "inactive|1":
        print("AUTHORIZATION_MEMBERSHIP_LOCK=FAIL")
        return 10
    restore = run_psql(args.host, args.port, args.database, sql=(
        f"UPDATE public.organization_memberships SET status='active' WHERE organization_id={org} AND user_id={actor};"
    ))
    if restore.returncode:
        print("AUTHORIZATION_MEMBERSHIP_FIXTURE_CLEANUP=FAIL")
        return 11
    print("AUTHORIZATION_MEMBERSHIP_LOCK=PASS")
    print("QUALIFICATION_CONCURRENCY=PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
