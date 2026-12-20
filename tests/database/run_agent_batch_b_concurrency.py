"""Race idempotent action creation, config CAS, approval decisions and execution claims on local PG17."""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ORG = "b1000000-0000-4000-8000-000000000001"
ADMIN_A = "b2000000-0000-4000-8000-000000000001"
MANAGER = "b2000000-0000-4000-8000-000000000002"
EMPLOYEE = "b2000000-0000-4000-8000-000000000003"
ADMIN_B = "b2000000-0000-4000-8000-000000000005"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def command(host: str, port: int, database: str, sql: str) -> list[str]:
    return [str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
            "-h", host, "-p", str(port), "-U", "postgres", "-d", database, "-c", sql]


def run(host: str, port: int, database: str, sql: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command(host, port, database, sql), capture_output=True,
                          text=True, timeout=30, check=False)


def race(host: str, port: int, database: str, sql_one: str, sql_two: str):
    first = subprocess.Popen(command(host, port, database, sql_one), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    second = subprocess.Popen(command(host, port, database, sql_two), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    out_one, err_one = first.communicate(timeout=30)
    out_two, err_two = second.communicate(timeout=30)
    return ((first.returncode, out_one, err_one), (second.returncode, out_two, err_two))


def require(ok: bool, name: str, detail: str = "") -> None:
    if not ok:
        print(f"{name}=FAIL")
        if detail:
            print(detail[:1200])
        raise SystemExit(2)
    print(f"{name}=PASS")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"} or not args.database.startswith("scrapescout_agentb_"):
        parser.error("refusing non-loopback or non-disposable target")
    if not PSQL.is_file():
        parser.error("PostgreSQL 17 psql.exe is unavailable at the established installation path")

    target = run(args.host, args.port, args.database,
                 "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(target.returncode == 0 and target.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
            "POST_RESTART_DATABASE_TARGET", target.stderr)

    # Two admin writes race on version 2. Exactly one CAS update may create v3.
    policy_calls = []
    for key in ("agent-race-policy-a-0001", "agent-race-policy-b-0001"):
        policy_calls.append(
            "BEGIN; SET LOCAL ROLE service_role; "
            "SELECT x.version FROM public.save_organization_agent_action_policy("
            f"'{ORG}','{ADMIN_A}',2,'opportunities.search',true,'approval_required',"
            "ARRAY['admin','team_manager','employee'],ARRAY['admin'],"
            f"'{key}') x; COMMIT;"
        )
    policy_results = race(args.host, args.port, args.database, *policy_calls)
    policy_successes = [row for row in policy_results if row[0] == 0 and row[1].strip() == "3"]
    policy_conflicts = [row for row in policy_results if row[0] != 0 and "agent_action_policy_version_conflict" in row[2]]
    require(len(policy_successes) == 1 and len(policy_conflicts) == 1,
            "CONCURRENT_POLICY_VERSION_CAS", repr(policy_results))
    persisted_policy = run(args.host, args.port, args.database,
        f"SELECT version||'|'||execution_mode FROM public.organization_agent_action_policies WHERE organization_id='{ORG}' AND action_id='opportunities.search';")
    require(persisted_policy.returncode == 0 and persisted_policy.stdout.strip() == "3|approval_required",
            "POLICY_VERSION_AND_HISTORY_SURVIVE_RESTART", persisted_policy.stderr)

    # Concurrent retries with one key must return the same durable request.
    create_sql = (
        "BEGIN; SET LOCAL ROLE service_role; "
        "SELECT x.id::text||'|'||x.status FROM public.create_agent_action_execution("
        f"'{ORG}','{EMPLOYEE}','opportunities.search','read_only_retrieval',false,"
        "'agent-concurrent-create-0001',repeat('4',64),'{\"query\":\"concurrent synthetic request\",\"limit\":5}'::jsonb,true,'[]'::jsonb,"
        "'Read records visible to the requester; no records will be changed.',now()+interval '1 day') x; COMMIT;"
    )
    create_results = race(args.host, args.port, args.database, create_sql, create_sql)
    create_rows = [UUID_RE.findall(row[1]) for row in create_results if row[0] == 0]
    create_ids = [values[0] for values in create_rows if values]
    count = run(args.host, args.port, args.database,
        f"SELECT count(*) FROM public.agent_action_executions WHERE organization_id='{ORG}' AND idempotency_key='agent-concurrent-create-0001';")
    require(len(create_ids) == 2 and create_ids[0] == create_ids[1]
            and count.returncode == 0 and count.stdout.strip() == "1",
            "CONCURRENT_IDEMPOTENT_REQUEST_CREATION", repr(create_results))
    execution_id = create_ids[0]
    approval_result = run(args.host, args.port, args.database,
        f"SELECT id::text FROM public.agent_action_approvals WHERE organization_id='{ORG}' AND execution_id='{execution_id}' AND status='pending';")
    require(approval_result.returncode == 0 and UUID_RE.fullmatch(approval_result.stdout.strip()) is not None,
            "CONCURRENT_REQUEST_APPROVAL_CREATED", approval_result.stderr)
    approval_id = approval_result.stdout.strip()

    # Exactly one of two authorized Admins may decide the same pending request.
    decision_template = (
        "BEGIN; SET LOCAL ROLE service_role; "
        f"SELECT x.status FROM public.decide_agent_action_approval('{ORG}','{{actor}}','{approval_id}','approved',NULL) x; COMMIT;"
    )
    decisions = race(args.host, args.port, args.database,
        decision_template.format(actor=ADMIN_A), decision_template.format(actor=ADMIN_B))
    decision_successes = [row for row in decisions if row[0] == 0 and row[1].strip() == "approved"]
    decision_conflicts = [row for row in decisions if row[0] != 0 and "agent_approval_not_pending" in row[2]]
    require(len(decision_successes) == 1 and len(decision_conflicts) == 1,
            "CONCURRENT_APPROVAL_DECISION", repr(decisions))
    check = run(args.host, args.port, args.database,
        f"SELECT a.status||'|'||e.status FROM public.agent_action_approvals a JOIN public.agent_action_executions e ON e.id=a.execution_id AND e.organization_id=a.organization_id WHERE a.organization_id='{ORG}' AND a.id='{approval_id}';")
    require(check.returncode == 0 and check.stdout.strip() == "approved|queued",
            "APPROVAL_AND_EXECUTION_TRANSITION_ATOMIC", check.stderr)

    # Competing claims for the queued row must grant one lease only.
    leases = ["b3000000-0000-4000-8000-000000000101", "b3000000-0000-4000-8000-000000000102"]
    claim_template = (
        "BEGIN; SET LOCAL ROLE service_role; "
        "SELECT x.status||'|'||x.lease_token::text FROM public.claim_agent_action_execution("
        f"'{ORG}','{EMPLOYEE}','{execution_id}','{{lease}}',90) x; COMMIT;"
    )
    claims = race(args.host, args.port, args.database,
        claim_template.format(lease=leases[0]), claim_template.format(lease=leases[1]))
    winners = [row for row in claims if row[0] == 0 and "running|" in row[1]]
    losers = [row for row in claims if row[0] != 0 and "agent_execution_not_queued" in row[2]]
    require(len(winners) == 1 and len(losers) == 1, "CONCURRENT_EXECUTION_CLAIM", repr(claims))
    winning_lease = winners[0][1].strip().split("|", 1)[1]
    finish = run(args.host, args.port, args.database,
        "BEGIN; SET LOCAL ROLE service_role; "
        f"SELECT x.status FROM public.finish_agent_action_execution('{ORG}','{EMPLOYEE}','{execution_id}','{winning_lease}',"
        "'completed','{\"records\":[],\"intent\":\"opportunity_search\"}'::jsonb,NULL,NULL,false) x; COMMIT;")
    require(finish.returncode == 0 and finish.stdout.strip() == "completed",
            "CONCURRENT_CLAIM_COMPLETION", finish.stderr)
    durable = run(args.host, args.port, args.database,
        f"SELECT e.status||'|'||count(ev.id)::text FROM public.agent_action_executions e JOIN public.agent_action_execution_events ev ON ev.execution_id=e.id AND ev.organization_id=e.organization_id WHERE e.organization_id='{ORG}' AND e.id='{execution_id}' GROUP BY e.status;")
    require(durable.returncode == 0 and durable.stdout.strip().startswith("completed|"),
            "EXECUTION_AND_AUDIT_SURVIVE_FRESH_CONNECTION", durable.stderr)
    print("CONCURRENT_POLICY_APPROVAL_IDEMPOTENCY_CLAIM=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
