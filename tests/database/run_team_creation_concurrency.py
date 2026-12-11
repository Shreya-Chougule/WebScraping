"""Rehearse migration 16's concurrent idempotent team creation locally."""

from __future__ import annotations

import argparse
import ipaddress
import subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

ORGANIZATION_ID = "10000000-0000-4000-8000-000000000001"
ADMIN_ID = "00000000-0000-4000-8000-000000000001"
PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")


def _create_team(host: str, port: int, database: str) -> str:
    sql = (
        "SELECT public.create_organization_team("
        f"'{ORGANIZATION_ID}', '{ADMIN_ID}', 'Concurrency Team', 'concurrent-rehearsal');"
    )
    result = subprocess.run(
        [str(PSQL), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-h", host,
         "-p", str(port), "-U", "postgres", "-d", database, "-c", sql],
        capture_output=True, text=True, timeout=20, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Local psql team creation request failed.")
    value = result.stdout.strip()
    if len(value) != 36:
        raise RuntimeError("Local psql team creation returned an invalid identifier.")
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if not ipaddress.ip_address(args.host).is_loopback:
        raise SystemExit("TEAM_CONCURRENCY=FAIL target must be loopback.")
    if not PSQL.is_file():
        raise SystemExit("TEAM_CONCURRENCY=FAIL PostgreSQL 17 psql was not found.")

    with ThreadPoolExecutor(max_workers=4) as pool:
        team_ids = list(pool.map(
            lambda _: _create_team(args.host, args.port, args.database), range(8)
        ))
    if len(set(team_ids)) != 1:
        raise SystemExit("TEAM_CONCURRENCY=FAIL distinct IDs returned")

    verify_sql = (
        "SELECT count(DISTINCT team.id)::text || '|' || count(DISTINCT audit.id)::text "
        "FROM public.teams AS team LEFT JOIN public.team_management_audit AS audit "
        "ON audit.organization_id=team.organization_id AND audit.team_id=team.id "
        f"WHERE team.organization_id='{ORGANIZATION_ID}' "
        "AND team.normalized_name='concurrency team';"
    )
    result = subprocess.run(
        [str(PSQL), "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-h", args.host,
         "-p", str(args.port), "-U", "postgres", "-d", args.database, "-c", verify_sql],
        capture_output=True, text=True, timeout=20, check=False,
    )
    if result.returncode != 0 or result.stdout.strip() != "1|1":
        raise SystemExit("TEAM_CONCURRENCY=FAIL duplicate row or audit")
    print("TEAM_CONCURRENCY=PASS requests=8 workers=4 unique_team=1 audit_events=1")


if __name__ == "__main__":
    main()
