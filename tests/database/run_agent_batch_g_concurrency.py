"""Validate a single automation lease winner on disposable loopback PG17."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ORG = "b1000000-0000-4000-8000-000000000001"
ADMIN = "b2000000-0000-4000-8000-000000000001"


def command(host: str, port: int, database: str, sql: str) -> list[str]:
    return [str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1", "-h", host,
            "-p", str(port), "-U", "postgres", "-d", database, "-c", sql]


def run(host: str, port: int, database: str, sql: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command(host, port, database, sql), capture_output=True,
                          text=True, timeout=30, check=False)


def require(condition: bool, name: str, detail: str = "") -> None:
    if not condition:
        print(f"{name}=FAIL")
        if detail:
            print(detail[:1000])
        raise SystemExit(2)
    print(f"{name}=PASS")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"} or not args.database.startswith("scrapescout_agentb_"):
        parser.error("refusing a non-loopback or non-disposable database target")
    if not PSQL.is_file():
        parser.error("PostgreSQL 17 psql utility is unavailable")
    identity = run(args.host, args.port, args.database,
        "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(identity.returncode == 0 and identity.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
            "AGENT_AUTOMATION_RACE_DATABASE_TARGET", identity.stderr)

    create = run(args.host, args.port, args.database,
        "SET ROLE service_role; SELECT id FROM public.enqueue_manual_agent_automation_job("
        f"'{ORG}','{ADMIN}',(SELECT id FROM public.agent_automation_jobs WHERE organization_id='{ORG}' AND job_key='batch-g-event'),"
        "'agent-g-concurrent-run-01');")
    require(create.returncode == 0, "AGENT_AUTOMATION_CONCURRENT_RUN_QUEUED", create.stderr)
    run_id = create.stdout.strip().splitlines()[-1].strip()
    require(len(run_id) == 36 and run_id.count("-") == 4, "AGENT_AUTOMATION_CONCURRENT_RUN_ID", run_id)

    lease_a = "a3000000-0000-4000-8000-000000000021"
    lease_b = "a3000000-0000-4000-8000-000000000022"
    sql_a = (f"SET ROLE service_role; SELECT id FROM public.claim_agent_automation_run('{ORG}','{run_id}','{lease_a}',30);")
    sql_b = (f"SET ROLE service_role; SELECT id FROM public.claim_agent_automation_run('{ORG}','{run_id}','{lease_b}',30);")
    proc_a = subprocess.Popen(command(args.host, args.port, args.database, sql_a),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    proc_b = subprocess.Popen(command(args.host, args.port, args.database, sql_b),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out_a, err_a = proc_a.communicate(timeout=30)
    out_b, err_b = proc_b.communicate(timeout=30)
    successes = [(proc_a.returncode, out_a, err_a), (proc_b.returncode, out_b, err_b)]
    successful_ids = [line.strip() for code, output, _ in successes if code == 0
                      for line in output.splitlines() if line.strip() == run_id]
    require(len(successful_ids) == 1, "AGENT_AUTOMATION_SINGLE_CONCURRENT_LEASE", repr(successes))

    state = run(args.host, args.port, args.database,
        f"SELECT status||'|'||attempt_count||'|'||(lease_token IS NOT NULL)::text FROM public.agent_automation_job_runs WHERE id='{run_id}';")
    require(state.returncode == 0 and state.stdout.strip() == "running|1|true",
            "AGENT_AUTOMATION_CLAIM_ATOMIC_STATE", state.stderr + state.stdout)
    print("HOSTED_DATABASE_ACCESSED=False")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
