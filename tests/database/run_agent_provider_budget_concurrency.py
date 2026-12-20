"""Race two authorized provider reservations against one remaining local credit."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ORG = "b1000000-0000-4000-8000-000000000001"


def invoke(host: str, port: int, database: str, sql: str, *, wait: bool = True):
    command = [str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
               "-h", host, "-p", str(port), "-U", "postgres", "-d", database, "-c", sql]
    if wait:
        return subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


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

    identity = invoke(args.host, args.port, args.database,
        "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(identity.returncode == 0 and identity.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
            "AGENT_PROVIDER_BUDGET_RACE_DATABASE_TARGET", identity.stderr)

    rows = invoke(args.host, args.port, args.database,
        "SELECT job.job_key||'|'||run.id||'|'||run.lease_token "
        "FROM public.agent_automation_jobs job JOIN public.agent_automation_job_runs run "
        "ON run.organization_id=job.organization_id AND run.job_id=job.id "
        f"WHERE job.organization_id='{ORG}' AND job.job_key IN "
        "('provider-budget-race-a','provider-budget-race-b') ORDER BY job.job_key;")
    require(rows.returncode == 0, "AGENT_PROVIDER_BUDGET_RACE_FIXTURES", rows.stderr)
    parsed = [line.strip().split("|") for line in rows.stdout.splitlines() if line.strip()]
    require(len(parsed) == 2 and all(len(row) == 3 for row in parsed),
            "AGENT_PROVIDER_BUDGET_RACE_FIXTURE_COUNT", rows.stdout)

    processes = []
    for index, (job_key, run_id, lease_token) in enumerate(parsed, start=1):
        sql = ("SET ROLE service_role; SELECT public.reserve_agent_automation_provider_requests("
               f"'{ORG}','{run_id}','{lease_token}',1,'provider-budget-race-{index}-0001')->>'reserved';")
        processes.append(invoke(args.host, args.port, args.database, sql, wait=False))
    results = []
    for process in processes:
        out, err = process.communicate(timeout=30)
        results.append((process.returncode, out.strip().splitlines()[-1] if out.strip() else "", err))
    winners = sum(code == 0 and result == "true" for code, result, _ in results)
    losers = sum(code == 0 and result == "false" for code, result, _ in results)
    require(winners == 1 and losers == 1, "AGENT_PROVIDER_BUDGET_SINGLE_CONCURRENT_WINNER", repr(results))

    # Release both synthetic leases so later one-time schedule assertions are
    # independent of this deliberate two-worker concurrency scenario.
    for index, (_, run_id, lease_token) in enumerate(parsed, start=1):
        finished = invoke(args.host, args.port, args.database,
            "SET ROLE service_role; SELECT status FROM public.finish_agent_automation_run("
            f"'{ORG}','{run_id}','{lease_token}','completed',NULL,'{{}}'::jsonb,NULL);")
        require(finished.returncode == 0 and finished.stdout.strip().splitlines()[-1:] == ["completed"],
                f"AGENT_PROVIDER_BUDGET_RACE_LEASE_RELEASE_{index}", finished.stderr + finished.stdout)

    usage = invoke(args.host, args.port, args.database,
        "SELECT coalesce(sum(request_count),0)::int||'|'||count(*)::int "
        "FROM public.agent_automation_provider_budget_reservations "
        f"WHERE organization_id='{ORG}' AND usage_date=(now() AT TIME ZONE 'UTC')::date;")
    require(usage.returncode == 0 and usage.stdout.strip() == "7|3",
            "AGENT_PROVIDER_BUDGET_RACE_ATOMIC_DAILY_LIMIT", usage.stderr + usage.stdout)
    print("HOSTED_DATABASE_ACCESSED=False")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
