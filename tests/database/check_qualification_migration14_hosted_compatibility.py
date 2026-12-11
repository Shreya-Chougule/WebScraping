"""Read-only, metadata-only compatibility check for candidate migration 14.

Requires the project's local .env and psql.exe. Never prints connection details.
The script refuses to connect unless DATABASE_URL identifies the approved
Supabase project reference in its hostname or pooler username.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlsplit

from dotenv import dotenv_values


PROJECT_REF = "kpfdhmmocieeejruffuy"
ROOT = Path(__file__).resolve().parents[2]
PSQL = Path(r"C:\Program Files\PostgreSQL\17\bin\psql.exe")

SQL = r"""
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';
WITH required(table_name, column_name) AS (
    VALUES
      ('organizations','status'),
      ('organization_memberships','user_id'),
      ('organization_memberships','role'),
      ('organization_memberships','status'),
      ('organization_qualification_configs','version'),
      ('organization_qualification_configs','mandatory_eligibility_rules'),
      ('organization_qualification_configs','commercial_scoring_weights'),
      ('organization_qualification_configs','enabled'),
      ('organization_opportunity_associations','eligibility_status'),
      ('organization_opportunity_associations','qualifying_status'),
      ('organization_opportunity_associations','qualification_score'),
      ('organization_opportunity_associations','qualification_config_version'),
      ('opportunity_qualification_history','organization_id'),
      ('opportunity_qualification_history','association_id'),
      ('opportunity_qualification_history','idempotency_key')
),
checks AS (
    SELECT
      current_setting('transaction_read_only') = 'on' AS read_only,
      current_setting('server_version_num')::integer BETWEEN 170000 AND 179999 AS pg17,
      (SELECT count(*) = 5 FROM (VALUES
        ('organizations'), ('organization_memberships'),
        ('organization_qualification_configs'),
        ('organization_opportunity_associations'),
        ('opportunity_qualification_history')
      ) AS t(name) WHERE pg_catalog.to_regclass('public.' || t.name) IS NOT NULL) AS base_tables_present,
      (SELECT count(*) = 0 FROM required r
       WHERE NOT EXISTS (
         SELECT 1 FROM information_schema.columns c
         WHERE c.table_schema='public' AND c.table_name=r.table_name AND c.column_name=r.column_name
       )) AS required_columns_present,
      pg_catalog.to_regclass('public.organization_qualification_config_history') IS NULL AS history_table_absent,
      pg_catalog.to_regprocedure('public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)') IS NULL AS config_rpc_absent,
      pg_catalog.to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NULL AS evaluation_rpc_absent,
      EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='service_role') AS service_role_present,
      (SELECT bool_and(c.relrowsecurity) FROM pg_catalog.pg_class c
       JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname='public' AND c.relname IN (
         'organization_memberships','organization_qualification_configs',
         'organization_opportunity_associations','opportunity_qualification_history'
       )) AS dependency_rls_enabled
)
SELECT 'CHECKS|' || read_only || '|' || pg17 || '|' || base_tables_present || '|'
       || required_columns_present || '|' || history_table_absent || '|'
       || config_rpc_absent || '|' || evaluation_rpc_absent || '|'
       || service_role_present || '|' || dependency_rls_enabled
FROM checks;
ROLLBACK;
"""


def main() -> int:
    env_path = ROOT / ".env"
    if not env_path.is_file() or not PSQL.is_file():
        print("HOSTED_READ_ONLY_CHECK=UNAVAILABLE")
        return 2
    values = dotenv_values(env_path)
    database_url = values.get("DATABASE_URL")
    if not isinstance(database_url, str):
        print("HOSTED_READ_ONLY_CHECK=UNAVAILABLE")
        return 2
    parsed = urlsplit(database_url)
    username = unquote(parsed.username or "")
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"postgres", "postgresql"} or "supabase" not in host or (
        PROJECT_REF not in host and PROJECT_REF not in username
    ):
        print("HOSTED_TARGET_IDENTITY=UNVERIFIED; NO CONNECTION ATTEMPTED")
        return 3
    if not parsed.hostname or not parsed.username or parsed.password is None or not parsed.path.strip("/"):
        print("HOSTED_READ_ONLY_CHECK=UNAVAILABLE")
        return 2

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
    result = subprocess.run(
        [str(PSQL), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", SQL],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    # Emit only an exit indicator; do not display libpq errors that can include
    # host, user, or other connection metadata.
    if result.returncode != 0:
        print("HOSTED_READ_ONLY_CHECK=FAILED; DETAILS_SUPPRESSED")
        return result.returncode
    row = next((line for line in result.stdout.splitlines() if line.startswith("CHECKS|")), "")
    parts = row.split("|")
    labels = (
        "READ_ONLY_TRANSACTION", "POSTGRESQL_17", "BASE_TABLES_PRESENT",
        "REQUIRED_COLUMNS_PRESENT", "MIGRATION14_HISTORY_ABSENT",
        "MIGRATION14_CONFIG_RPC_ABSENT", "MIGRATION14_EVALUATION_RPC_ABSENT",
        "SERVICE_ROLE_PRESENT", "DEPENDENCY_RLS_ENABLED",
    )
    if len(parts) != len(labels) + 1:
        print("HOSTED_READ_ONLY_CHECK=INCOMPLETE")
        return 4
    values = parts[1:]
    failures = 0
    for label, value in zip(labels, values):
        passed = value.lower() in {"t", "true", "on", "1"}
        print(f"{label}={'PASS' if passed else 'FAIL'}")
        failures += not passed
    if failures:
        print("HOSTED_MIGRATION14_COMPATIBILITY=FAIL")
        return 4
    print("HOSTED_TARGET_PROJECT_REF_MATCH=PASS")
    print("HOSTED_MIGRATION14_COMPATIBILITY=PASS")
    print("NO_APPLICATION_ROWS_READ=PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
