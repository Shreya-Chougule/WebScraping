"""Race two versioned follow-up edits on disposable loopback PostgreSQL 17."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
ORG = "10000000-0000-0000-0000-000000000031"
EMPLOYEE = "20000000-0000-0000-0000-000000000032"
FOLLOW_UP = "47000000-0000-0000-0000-000000000031"


def psql(host: str, port: int, database: str, sql: str, *, timeout: int = 30):
    return subprocess.run([str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
        "-h", host, "-p", str(port), "-U", "postgres", "-d", database, "-c", sql],
        capture_output=True, text=True, timeout=timeout, check=False)


def require(condition: bool, label: str, detail: str = "") -> None:
    print(f"{label}={'PASS' if condition else 'FAIL'}")
    if not condition:
        if detail:
            print(detail[:1000])
        raise SystemExit(2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"} or not args.database.startswith("scrapescout_agentb_"):
        parser.error("refusing non-loopback or non-disposable target")
    if not PSQL.is_file():
        parser.error("PostgreSQL 17 psql.exe is unavailable")

    identity = psql(args.host, args.port, args.database,
        "SELECT inet_server_addr()::text||'|'||inet_server_port()||'|'||current_setting('server_version_num');")
    require(identity.returncode == 0 and identity.stdout.strip().startswith(f"127.0.0.1/32|{args.port}|17"),
        "POST_RESTART_LOOPBACK_PG17_TARGET", identity.stderr)
    expected_result = psql(args.host, args.port, args.database,
        f"SELECT updated_at::text FROM public.business_follow_ups WHERE organization_id='{ORG}' AND id='{FOLLOW_UP}';")
    require(expected_result.returncode == 0 and expected_result.stdout.strip(),
        "SYNTHETIC_FOLLOW_UP_FIXTURE", expected_result.stderr)
    expected = expected_result.stdout.strip().replace("'", "''")

    def call(label: str, due: str) -> list[str]:
        return ["BEGIN; SET LOCAL ROLE service_role; SELECT public.update_business_follow_up_task("
            f"'{ORG}','{EMPLOYEE}','{FOLLOW_UP}','{expected}'::timestamptz,'{due}'::timestamptz,"
            f"'{{\"body\":\"{label}\",\"stage\":1,\"max_retries\":2}}'::jsonb,'{label}-request'); COMMIT;"]

    first_sql, = call("Concurrent edit A", "2027-01-05T00:00:00Z")
    second_sql, = call("Concurrent edit B", "2027-01-06T00:00:00Z")
    first = subprocess.Popen([str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
        "-h", args.host, "-p", str(args.port), "-U", "postgres", "-d", args.database, "-c", first_sql],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    second = subprocess.Popen([str(PSQL), "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1",
        "-h", args.host, "-p", str(args.port), "-U", "postgres", "-d", args.database, "-c", second_sql],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out_a, err_a = first.communicate(timeout=30)
    out_b, err_b = second.communicate(timeout=30)
    successes = sum(code == 0 for code in (first.returncode, second.returncode))
    loser_error = (err_a if first.returncode else err_b).casefold()
    require(successes == 1 and "follow_up_version_conflict" in loser_error,
        "CONCURRENT_EDIT_SINGLE_WINNER", f"A={first.returncode} {err_a[:400]} B={second.returncode} {err_b[:400]}")
    after = psql(args.host, args.port, args.database,
        f"SELECT count(*)||'|'||(SELECT data->>'body' FROM public.business_follow_ups WHERE id='{FOLLOW_UP}') "
        f"FROM public.business_follow_up_history WHERE organization_id='{ORG}' AND follow_up_id='{FOLLOW_UP}' AND action='updated';")
    require(after.returncode == 0 and after.stdout.strip().startswith("1|Concurrent edit "),
        "CONCURRENT_EDIT_ATOMIC_HISTORY", after.stderr or after.stdout)
    print("FOLLOW_UP_UPDATE_CONCURRENCY=PASS")
    print("HOSTED_DATABASE_ACCESSED=False")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
