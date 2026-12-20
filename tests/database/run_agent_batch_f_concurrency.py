"""Race workflow lease claims on the disposable loopback PostgreSQL 17 fixture."""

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


def run(host: str, port: int, database: str, sql: str):
    return subprocess.run(command(host, port, database, sql), capture_output=True, text=True,
                          timeout=30, check=False)


def race(host: str, port: int, database: str, sql_a: str, sql_b: str):
    a = subprocess.Popen(command(host, port, database, sql_a), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    b = subprocess.Popen(command(host, port, database, sql_b), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out_a, err_a = a.communicate(timeout=30)
    out_b, err_b = b.communicate(timeout=30)
    return (a.returncode, out_a, err_a), (b.returncode, out_b, err_b)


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
        parser.error("refusing non-loopback or non-disposable database target")
    if not PSQL.is_file():
        parser.error("PostgreSQL 17 psql utility is unavailable")
    target = run(args.host, args.port, args.database,
        "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(target.returncode == 0 and target.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
            "WORKFLOW_RACE_DATABASE_TARGET", target.stderr)
    idempotent_sql = (
        "SELECT id::text FROM public.create_agent_workflow("
        f"'{ORG}','{ADMIN}','business-report','Concurrent idempotency','Synthetic idempotency race.',repeat('8',64),"
        "'agent-batchf-concurrent-idempotency-0001',5,30,'[{\"step_key\":\"report\","
        "\"action_id\":\"analytics.activity_summary\",\"arguments\":{\"query\":\"synthetic\",\"limit\":5}}]'::jsonb);"
    )
    create_race = race(args.host, args.port, args.database,
        f"BEGIN; SET LOCAL ROLE service_role; {idempotent_sql} COMMIT;",
        f"BEGIN; SET LOCAL ROLE service_role; {idempotent_sql} COMMIT;")
    import re
    created_ids = [re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", output)
                   for code, output, _error in create_race if code == 0]
    require(len(created_ids) == 2 and len(created_ids[0]) == 1 and len(created_ids[1]) == 1
            and created_ids[0][0] == created_ids[1][0],
            "CONCURRENT_IDEMPOTENT_WORKFLOW_SINGLE_RECORD", repr(create_race))
    duplicate_state = run(args.host, args.port, args.database,
        "SELECT (SELECT count(*) FROM public.agent_workflows WHERE idempotency_key='agent-batchf-concurrent-idempotency-0001')"
        "||'|'||(SELECT count(*) FROM public.agent_workflow_steps WHERE workflow_id=(SELECT id FROM public.agent_workflows WHERE idempotency_key='agent-batchf-concurrent-idempotency-0001'))"
        "||'|'||(SELECT count(*) FROM public.agent_workflow_events WHERE workflow_id=(SELECT id FROM public.agent_workflows WHERE idempotency_key='agent-batchf-concurrent-idempotency-0001'));"
    )
    require(duplicate_state.returncode == 0 and duplicate_state.stdout.strip() == "1|1|1",
            "CONCURRENT_WORKFLOW_IDEMPOTENCY_ATOMIC", duplicate_state.stderr)
    conflicting = run(args.host, args.port, args.database,
        "SET ROLE service_role; SELECT id FROM public.create_agent_workflow("
        f"'{ORG}','{ADMIN}','business-report','Concurrent idempotency','Changed arguments.',repeat('8',64),"
        "'agent-batchf-concurrent-idempotency-0001',5,30,'[{\"step_key\":\"report\","
        "\"action_id\":\"analytics.activity_summary\",\"arguments\":{\"query\":\"different\",\"limit\":5}}]'::jsonb);"
    )
    require(conflicting.returncode != 0 and "workflow_idempotency_conflict" in conflicting.stderr,
            "IDEMPOTENCY_KEY_CHANGED_PAYLOAD_DENIED", conflicting.stderr)
    create = run(args.host, args.port, args.database,
        "BEGIN; SET LOCAL ROLE service_role; SELECT id FROM public.create_agent_workflow("
        f"'{ORG}','{ADMIN}','business-report','Concurrent claim','Synthetic lease race.',repeat('9',64),"
        "'agent-batchf-concurrent-claim-0001',5,30,'[{\"step_key\":\"report\",\"action_id\":\"analytics.activity_summary\","
        "\"arguments\":{\"query\":\"synthetic\",\"limit\":5}}]'::jsonb); COMMIT;")
    require(create.returncode == 0, "WORKFLOW_CONCURRENT_FIXTURE_CREATE", create.stderr)
    workflow_id = create.stdout.strip().splitlines()[-2] if create.stdout.strip().endswith("COMMIT") else create.stdout.strip().splitlines()[-1]
    lookup = run(args.host, args.port, args.database,
        "SELECT id::text FROM public.agent_workflows WHERE idempotency_key='agent-batchf-concurrent-claim-0001';")
    require(lookup.returncode == 0 and len(lookup.stdout.strip()) == 36, "WORKFLOW_FIXTURE_ID_LOOKUP", lookup.stderr)
    workflow_id = lookup.stdout.strip()
    tokens = ("f4000000-0000-4000-8000-000000000001", "f4000000-0000-4000-8000-000000000002")
    statements = [
        "BEGIN; SET LOCAL ROLE service_role; SELECT status FROM public.claim_agent_workflow("
        f"'{ORG}','{ADMIN}','{workflow_id}','{token}',30); COMMIT;" for token in tokens
    ]
    outcomes = race(args.host, args.port, args.database, *statements)
    successes = [result for result in outcomes if result[0] == 0 and "running" in result[1]]
    conflicts = [result for result in outcomes if result[0] != 0 and "workflow_already_claimed" in result[2]]
    require(len(successes) == 1 and len(conflicts) == 1, "CONCURRENT_WORKFLOW_SINGLE_LEASE", repr(outcomes))
    state = run(args.host, args.port, args.database,
        f"SELECT status||'|'||version FROM public.agent_workflows WHERE id='{workflow_id}';")
    require(state.returncode == 0 and state.stdout.strip() == "running|2", "WORKFLOW_CLAIM_STATE_ATOMIC", state.stderr)
    print("HOSTED_DATABASE_ACCESSED=False")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
