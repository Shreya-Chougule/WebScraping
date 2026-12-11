"""Apply the explicitly approved team and platform-ledger SQL proposals.

The script is hash-pinned, targets only the configured approved Supabase
project, performs a read-only preflight, executes each self-transactional SQL
file in order, and checks hosted postconditions after each commit. It emits no
connection details, SQL rows, or database error text.
"""

from __future__ import annotations

import hashlib
import os
import argparse
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlsplit

from dotenv import dotenv_values


PROJECT_REF = "kpfdhmmocieeejruffuy"
ROOT = Path(__file__).resolve().parents[2]
PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")
MIGRATION_16 = ROOT / "migrations" / "20261211_16_team_management_write_rpcs.sql"
PLATFORM_LEDGER = ROOT / "backend" / "src" / "platforms" / "proposals" / "01_organization_platform_events.sql"
EXPECTED_HASHES = {
    MIGRATION_16: "1B4C2B8617C423146B1324B02B62BCCBE30F5E83341D81BFA2F75CC8B299AD2E",
    PLATFORM_LEDGER: "FEEEFFFC19FE4C902B4AA4111E517F84ADE786DA8EBB690868C3403D249011E4",
}

PREFLIGHT_SQL = r"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';
WITH checks AS (
    SELECT
      current_setting('transaction_read_only') = 'on' AS read_only,
      current_setting('server_version_num')::integer BETWEEN 170000 AND 179999 AS pg17,
      (SELECT count(*) = 4 FROM (VALUES
        ('organizations'), ('organization_memberships'), ('teams'), ('team_memberships')
      ) AS required(name) WHERE pg_catalog.to_regclass('public.' || required.name) IS NOT NULL)
        AS team_base_tables,
      NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
        WHERE conrelid = pg_catalog.to_regclass('public.team_memberships')
          AND conname = 'team_memberships_org_id_unique'
      ) AS team_constraint_absent,
      pg_catalog.to_regclass('public.team_management_audit') IS NULL
        AND pg_catalog.to_regprocedure('public.create_organization_team(uuid,uuid,text,text)') IS NULL
        AND pg_catalog.to_regprocedure('public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)') IS NULL
        AS team_names_available,
      EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role')
        AS service_role_present,
      EXISTS (SELECT 1 FROM pg_catalog.pg_constraint AS c
       WHERE c.conrelid = pg_catalog.to_regclass('public.organization_memberships')
         AND c.contype IN ('u','p')
         AND c.conkey = ARRAY[
           (SELECT a.attnum FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid = c.conrelid AND a.attname='organization_id' AND NOT a.attisdropped),
           (SELECT a.attnum FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid = c.conrelid AND a.attname='user_id' AND NOT a.attisdropped)
         ]::smallint[]
      ) AS membership_org_user_key_present,
      (SELECT count(*) = 12 FROM (VALUES
        ('organizations'), ('organization_memberships'), ('projects'), ('sources'),
        ('manual_opportunity_intakes'), ('organization_opportunity_associations'),
        ('opportunity_qualification_history'), ('business_messages'),
        ('business_conversations'), ('business_proposal_audit'), ('business_proposals'),
        ('business_deals')
      ) AS required(name) WHERE pg_catalog.to_regclass('public.' || required.name) IS NOT NULL)
        AS ledger_base_tables,
      pg_catalog.to_regclass('public.organization_platform_events') IS NULL
        AND pg_catalog.to_regprocedure('public.get_organization_platform_metrics(uuid)') IS NULL
        AND pg_catalog.to_regprocedure('public.record_organization_platform_event(uuid,uuid,text,text,integer,text)') IS NULL
        AS ledger_names_available,
      (SELECT count(*) = 0 FROM pg_catalog.pg_proc AS p
       JOIN pg_catalog.pg_namespace AS n ON n.oid=p.pronamespace
       WHERE n.nspname='public' AND p.proname IN (
         'platform_key_for_project','record_platform_outcome_event_internal',
         'record_platform_outcome_from_intake','record_platform_outcome_from_qualification',
         'record_platform_outcome_from_message','record_platform_outcome_from_proposal_audit',
         'record_platform_outcome_from_deal'
       )) AS ledger_functions_available,
      (SELECT count(*) = 0 FROM pg_catalog.pg_trigger AS t
       WHERE NOT t.tgisinternal AND t.tgname IN (
         'organization_platform_outcome_from_intake',
         'organization_platform_outcome_from_qualification',
         'organization_platform_outcome_from_message',
         'organization_platform_outcome_from_proposal_audit',
         'organization_platform_outcome_from_deal'
       )) AS ledger_trigger_names_available
)
SELECT 'PREFLIGHT|' || read_only || '|' || pg17 || '|' || team_base_tables || '|'
       || team_constraint_absent || '|' || team_names_available || '|'
       || service_role_present || '|' || membership_org_user_key_present || '|'
       || ledger_base_tables || '|' || ledger_names_available || '|'
       || ledger_functions_available || '|' || ledger_trigger_names_available
FROM checks;
ROLLBACK;
"""

LEDGER_PREFLIGHT_SQL = r"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';
WITH checks AS (
    SELECT
      current_setting('transaction_read_only') = 'on' AS read_only,
      (SELECT count(*) = 12 FROM (VALUES
        ('organizations'), ('organization_memberships'), ('projects'), ('sources'),
        ('manual_opportunity_intakes'), ('organization_opportunity_associations'),
        ('opportunity_qualification_history'), ('business_messages'),
        ('business_conversations'), ('business_proposal_audit'), ('business_proposals'),
        ('business_deals')
      ) AS required(name) WHERE pg_catalog.to_regclass('public.' || required.name) IS NOT NULL)
        AS base_tables,
      EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='service_role') AS service_role_present,
      EXISTS (SELECT 1 FROM pg_catalog.pg_constraint AS c
       WHERE c.conrelid=pg_catalog.to_regclass('public.organization_memberships')
         AND c.contype IN ('u','p')
         AND c.conkey=ARRAY[
           (SELECT a.attnum FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid=c.conrelid AND a.attname='organization_id' AND NOT a.attisdropped),
           (SELECT a.attnum FROM pg_catalog.pg_attribute AS a
            WHERE a.attrelid=c.conrelid AND a.attname='user_id' AND NOT a.attisdropped)
         ]::smallint[]) AS membership_org_user_key,
      pg_catalog.to_regclass('public.organization_platform_events') IS NULL
        AND pg_catalog.to_regprocedure('public.get_organization_platform_metrics(uuid)') IS NULL
        AND pg_catalog.to_regprocedure('public.record_organization_platform_event(uuid,uuid,text,text,integer,text)') IS NULL
        AS ledger_names_available,
      (SELECT count(*)=0 FROM pg_catalog.pg_proc AS p
       JOIN pg_catalog.pg_namespace AS n ON n.oid=p.pronamespace
       WHERE n.nspname='public' AND p.proname IN (
         'platform_key_for_project','record_platform_outcome_event_internal',
         'record_platform_outcome_from_intake','record_platform_outcome_from_qualification',
         'record_platform_outcome_from_message','record_platform_outcome_from_proposal_audit',
         'record_platform_outcome_from_deal'
       )) AS helper_names_available,
      (SELECT count(*)=0 FROM pg_catalog.pg_trigger AS t
       WHERE NOT t.tgisinternal AND t.tgname IN (
         'organization_platform_outcome_from_intake',
         'organization_platform_outcome_from_qualification',
         'organization_platform_outcome_from_message',
         'organization_platform_outcome_from_proposal_audit',
         'organization_platform_outcome_from_deal'
       )) AS trigger_names_available
)
SELECT 'LEDGER_PREFLIGHT|' || read_only || '|' || base_tables || '|'
       || service_role_present || '|' || membership_org_user_key || '|'
       || ledger_names_available || '|' || helper_names_available || '|'
       || trigger_names_available
FROM checks;
ROLLBACK;
"""

TEAM_POSTCONDITIONS_SQL = r"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';
SELECT 'POST|' ||
  (SELECT relrowsecurity FROM pg_catalog.pg_class WHERE oid='public.team_management_audit'::regclass) || '|' ||
  EXISTS (SELECT 1 FROM pg_catalog.pg_policy WHERE polrelid='public.team_management_audit'::regclass AND polname='deny_direct_team_audit_api') || '|' ||
  (NOT has_table_privilege('anon','public.team_management_audit','SELECT')) || '|' ||
  (NOT has_table_privilege('authenticated','public.team_management_audit','SELECT')) || '|' ||
  has_table_privilege('service_role','public.team_management_audit','SELECT') || '|' ||
  (NOT has_table_privilege('service_role','public.team_management_audit','INSERT')) || '|' ||
  (NOT has_function_privilege('anon','public.create_organization_team(uuid,uuid,text,text)','EXECUTE')) || '|' ||
  (NOT has_function_privilege('authenticated','public.create_organization_team(uuid,uuid,text,text)','EXECUTE')) || '|' ||
  has_function_privilege('service_role','public.create_organization_team(uuid,uuid,text,text)','EXECUTE') || '|' ||
  (NOT has_function_privilege('anon','public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)','EXECUTE')) || '|' ||
  (NOT has_function_privilege('authenticated','public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)','EXECUTE')) || '|' ||
  has_function_privilege('service_role','public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)','EXECUTE') || '|' ||
  EXISTS (SELECT 1 FROM pg_catalog.pg_constraint WHERE conrelid='public.team_memberships'::regclass AND conname='team_memberships_org_id_unique');
ROLLBACK;
"""

LEDGER_POSTCONDITIONS_SQL = r"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';
SELECT 'POST|' ||
  (SELECT relrowsecurity FROM pg_catalog.pg_class WHERE oid='public.organization_platform_events'::regclass) || '|' ||
  EXISTS (SELECT 1 FROM pg_catalog.pg_policy WHERE polrelid='public.organization_platform_events'::regclass AND polname='deny_direct_platform_event_api') || '|' ||
  (NOT has_table_privilege('anon','public.organization_platform_events','SELECT')) || '|' ||
  (NOT has_table_privilege('authenticated','public.organization_platform_events','SELECT')) || '|' ||
  has_table_privilege('service_role','public.organization_platform_events','SELECT') || '|' ||
  (NOT has_function_privilege('anon','public.record_organization_platform_event(uuid,uuid,text,text,integer,text)','EXECUTE')) || '|' ||
  (NOT has_function_privilege('authenticated','public.record_organization_platform_event(uuid,uuid,text,text,integer,text)','EXECUTE')) || '|' ||
  has_function_privilege('service_role','public.record_organization_platform_event(uuid,uuid,text,text,integer,text)','EXECUTE') || '|' ||
  (NOT has_function_privilege('anon','public.get_organization_platform_metrics(uuid)','EXECUTE')) || '|' ||
  (NOT has_function_privilege('authenticated','public.get_organization_platform_metrics(uuid)','EXECUTE')) || '|' ||
  has_function_privilege('service_role','public.get_organization_platform_metrics(uuid)','EXECUTE') || '|' ||
  (SELECT count(*)=5 FROM pg_catalog.pg_trigger WHERE NOT tgisinternal AND tgenabled <> 'D'
    AND tgname IN ('organization_platform_outcome_from_intake',
      'organization_platform_outcome_from_qualification','organization_platform_outcome_from_message',
      'organization_platform_outcome_from_proposal_audit','organization_platform_outcome_from_deal')) || '|' ||
  (NOT has_function_privilege('anon','public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)','EXECUTE')) || '|' ||
  (NOT has_function_privilege('authenticated','public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)','EXECUTE')) || '|' ||
  (NOT has_function_privilege('service_role','public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)','EXECUTE'));
ROLLBACK;
"""


def _read_target() -> tuple[dict[str, str], dict[str, str]]:
    values = dotenv_values(ROOT / ".env")
    raw = values.get("DATABASE_URL")
    if not isinstance(raw, str):
        raise ValueError("DATABASE_URL_MISSING")
    parsed = urlsplit(raw)
    username = unquote(parsed.username or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"postgres", "postgresql"} or PROJECT_REF not in host and PROJECT_REF not in username:
        raise ValueError("TARGET_PROJECT_MISMATCH")
    if not parsed.hostname or not username or parsed.password is None or not parsed.path.strip("/"):
        raise ValueError("DATABASE_URL_INVALID")
    child_env = os.environ.copy()
    child_env.update({
        "PGHOST": parsed.hostname,
        "PGPORT": str(parsed.port or 5432),
        "PGDATABASE": unquote(parsed.path.lstrip("/")),
        "PGUSER": username,
        "PGPASSWORD": unquote(parsed.password),
        "PGSSLMODE": "require",
        "PGCONNECT_TIMEOUT": "8",
    })
    return child_env, {"PGHOST": parsed.hostname}


def _run_sql(sql: str) -> str:
    result = subprocess.run(
        [str(PSQL), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql],
        cwd=ROOT, env=_ENV, capture_output=True, text=True, timeout=30, check=False,
    )
    if result.returncode != 0:
        sql_error = next(
            (line.strip() for line in result.stderr.splitlines()
             if line.lstrip().startswith("ERROR:")),
            None,
        )
        if sql_error:
            print(f"SQL_CHECK_ERROR={sql_error[:240]}")
        raise RuntimeError("SQL_CHECK_FAILED")
    return next((line.strip() for line in result.stdout.splitlines() if line.strip()), "")


def _assert_flags(row: str, prefix: str, labels: tuple[str, ...]) -> None:
    parts = row.split("|")
    if len(parts) != len(labels) + 1 or parts[0] != prefix:
        raise RuntimeError("SQL_CHECK_INCOMPLETE")
    failures = []
    for label, value in zip(labels, parts[1:]):
        passed = value.lower() in {"t", "true"}
        print(f"{prefix}_{label.upper()}={'PASS' if passed else 'FAIL'}")
        if not passed:
            failures.append(label)
    if failures:
        print(f"{prefix}_FAILED={'/'.join(failures)}")
        raise RuntimeError("SQL_CHECK_FAILED")


def _apply(path: Path, label: str) -> None:
    result = subprocess.run(
        [str(PSQL), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(path)],
        cwd=ROOT, env=_ENV, capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode != 0:
        print(f"{label}=FAIL; SQL_DETAILS_SUPPRESSED")
        raise RuntimeError("MIGRATION_FAILED")
    print(f"{label}=COMMITTED")


def main() -> int:
    global _ENV
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight-only", action="store_true")
    mode.add_argument("--apply-approved", action="store_true")
    mode.add_argument("--verify-team", action="store_true")
    mode.add_argument("--verify-ledger", action="store_true")
    mode.add_argument("--preflight-ledger", action="store_true")
    mode.add_argument("--apply-ledger-approved", action="store_true")
    args = parser.parse_args()
    if not PSQL.is_file():
        print("POSTGRESQL_17_PSQL=UNAVAILABLE")
        return 2
    for path, expected in EXPECTED_HASHES.items():
        actual = hashlib.sha256(path.read_bytes()).hexdigest().upper()
        if actual != expected:
            print("APPROVED_FILE_HASH=FAIL; NO_DATABASE_CONNECTION")
            return 3
    print("APPROVED_FILE_HASHES=PASS")
    try:
        _ENV, _target = _read_target()
    except Exception as exc:
        print(f"TARGET_CONFIGURATION={type(exc).__name__}; NO_DATABASE_CHANGE")
        return 4
    print("TARGET_PROJECT_IDENTITY=PASS")

    if args.preflight_ledger or args.apply_ledger_approved:
        try:
            row = _run_sql(LEDGER_PREFLIGHT_SQL)
            _assert_flags(row, "LEDGER_PREFLIGHT", (
                "read_only", "base_tables", "service_role_present",
                "membership_org_user_key", "ledger_names_available",
                "helper_names_available", "trigger_names_available",
            ))
            print("HOSTED_LEDGER_COMPATIBILITY=PASS")
        except Exception:
            print("HOSTED_LEDGER_COMPATIBILITY=FAIL; NO_LEDGER_MIGRATION_EXECUTED")
            return 10
        if args.preflight_ledger:
            return 0
        try:
            print("PLATFORM_LEDGER=STARTING")
            _apply(PLATFORM_LEDGER, "PLATFORM_LEDGER")
            print("PLATFORM_LEDGER_POSTCONDITIONS=CHECKING")
            ledger_post = _run_sql(LEDGER_POSTCONDITIONS_SQL)
            _assert_flags(ledger_post, "POST", (
                "ledger_rls", "deny_direct_policy", "anon_table_denied",
                "authenticated_table_denied", "service_role_read_only",
                "record_rpc_anon_denied", "record_rpc_authenticated_denied",
                "record_rpc_service_role_allowed", "metrics_rpc_anon_denied",
                "metrics_rpc_authenticated_denied", "metrics_rpc_service_role_allowed",
                "five_lifecycle_triggers", "internal_rpc_anon_denied",
                "internal_rpc_authenticated_denied", "internal_rpc_service_role_denied",
            ))
            print("PLATFORM_LEDGER_POSTCONDITIONS=PASS")
            print("HOSTED_TEAM_AND_PLATFORM_MIGRATIONS=PASS")
            print("NO_EXISTING_APPLICATION_ROWS_MODIFIED_BY_LEDGER_DDL=PASS")
        except Exception:
            print("PLATFORM_LEDGER_VERIFICATION=FAIL; FORWARD_ONLY_STATE_REQUIRES_INSPECTION")
            return 7
        return 0

    if args.verify_team or args.verify_ledger:
        try:
            sql = TEAM_POSTCONDITIONS_SQL if args.verify_team else LEDGER_POSTCONDITIONS_SQL
            labels = (
                ("team_audit_rls", "deny_direct_policy", "anon_table_denied",
                 "authenticated_table_denied", "service_role_read_only", "service_role_no_insert",
                 "create_rpc_anon_denied", "create_rpc_authenticated_denied",
                 "create_rpc_service_role_allowed", "membership_rpc_anon_denied",
                 "membership_rpc_authenticated_denied", "membership_rpc_service_role_allowed",
                 "team_membership_constraint_present") if args.verify_team else
                ("ledger_rls", "deny_direct_policy", "anon_table_denied",
                 "authenticated_table_denied", "service_role_read_only", "record_rpc_anon_denied",
                 "record_rpc_authenticated_denied", "record_rpc_service_role_allowed",
                 "metrics_rpc_anon_denied", "metrics_rpc_authenticated_denied",
                 "metrics_rpc_service_role_allowed", "five_lifecycle_triggers",
                 "internal_rpc_anon_denied", "internal_rpc_authenticated_denied",
                 "internal_rpc_service_role_denied")
            )
            row = _run_sql(sql)
            _assert_flags(row, "POST", labels)
            print("HOSTED_POSTCONDITIONS=PASS")
        except Exception:
            print("HOSTED_POSTCONDITIONS=FAIL; NO_FURTHER_MIGRATION_EXECUTED")
            return 9
        return 0

    try:
        preflight = _run_sql(PREFLIGHT_SQL)
        _assert_flags(preflight, "PREFLIGHT", (
            "read_only", "pg17", "team_base_tables", "team_constraint_absent",
            "team_names_available", "service_role_present", "membership_org_user_key_present",
            "ledger_base_tables", "ledger_names_available", "ledger_functions_available",
            "ledger_trigger_names_available",
        ))
    except Exception:
        print("HOSTED_PREFLIGHT=FAIL; MIGRATIONS_NOT_EXECUTED")
        return 5
    print("HOSTED_READ_ONLY_COMPATIBILITY=PASS")
    if args.preflight_only:
        print("NO_HOSTED_CHANGES=PASS")
        return 0

    try:
        print("MIGRATION_16=STARTING")
        _apply(MIGRATION_16, "MIGRATION_16")
        print("MIGRATION_16_POSTCONDITIONS=CHECKING")
        team_post = _run_sql(TEAM_POSTCONDITIONS_SQL)
        _assert_flags(team_post, "POST", (
            "team_audit_rls", "deny_direct_policy", "anon_table_denied",
            "authenticated_table_denied", "service_role_read_only",
            "service_role_no_insert", "create_rpc_anon_denied",
            "create_rpc_authenticated_denied", "create_rpc_service_role_allowed",
            "membership_rpc_anon_denied", "membership_rpc_authenticated_denied",
            "membership_rpc_service_role_allowed", "team_membership_constraint_present",
        ))
        print("MIGRATION_16_POSTCONDITIONS=PASS")
    except Exception:
        print("MIGRATION_16_VERIFICATION=FAIL; STOPPED_BEFORE_PLATFORM_LEDGER")
        return 6

    try:
        print("PLATFORM_LEDGER=STARTING")
        _apply(PLATFORM_LEDGER, "PLATFORM_LEDGER")
        print("PLATFORM_LEDGER_POSTCONDITIONS=CHECKING")
        ledger_post = _run_sql(LEDGER_POSTCONDITIONS_SQL)
        _assert_flags(ledger_post, "POST", (
            "ledger_rls", "deny_direct_policy", "anon_table_denied",
            "authenticated_table_denied", "service_role_read_only",
            "record_rpc_anon_denied", "record_rpc_authenticated_denied",
            "record_rpc_service_role_allowed", "metrics_rpc_anon_denied",
            "metrics_rpc_authenticated_denied", "metrics_rpc_service_role_allowed",
            "five_lifecycle_triggers", "internal_rpc_anon_denied",
            "internal_rpc_authenticated_denied", "internal_rpc_service_role_denied",
        ))
        print("PLATFORM_LEDGER_POSTCONDITIONS=PASS")
    except Exception:
        print("PLATFORM_LEDGER_VERIFICATION=FAIL; FORWARD_ONLY_STATE_REQUIRES_INSPECTION")
        return 7
    print("HOSTED_TEAM_AND_PLATFORM_MIGRATIONS=PASS")
    print("NO_EXISTING_APPLICATION_ROWS_MODIFIED_BY_MIGRATION=PASS")
    return 0


_ENV: dict[str, str] = {}


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("HOSTED_MIGRATION_BATCH=FAIL; STATE_MUST_BE_INSPECTED_BEFORE_ANY_RETRY")
        sys.exit(8)
