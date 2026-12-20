"""Read-only project identity and migration-27 dependency preflight.

Loads the repository-root .env without displaying any values. The target is
pinned to the already-confirmed Supabase project ref and all SQL runs inside a
read-only transaction with short timeouts. No application rows are selected.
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
SET LOCAL statement_timeout = '12s';
SET LOCAL lock_timeout = '3s';
WITH required(table_name, column_name) AS (
    VALUES
      ('organizations','status'),
      ('organization_memberships','organization_id'),
      ('organization_memberships','user_id'),
      ('organization_memberships','role'),
      ('organization_memberships','status'),
      ('organization_qualification_configs','version'),
      ('organization_qualification_configs','enabled'),
      ('organization_opportunity_associations','qualification_config_version'),
      ('organization_opportunity_associations','eligibility_status'),
      ('organization_opportunity_associations','qualifying_status'),
      ('opportunity_qualification_history','association_id'),
      ('opportunity_qualification_history','idempotency_key'),
      ('manual_opportunity_intakes','payload')
),
deps AS (
    SELECT
      current_setting('transaction_read_only') = 'on' AS read_only,
      current_setting('server_version_num')::integer / 10000 = 17 AS pg17,
      (SELECT count(*) = 6 FROM (VALUES
        ('organizations'), ('organization_memberships'),
        ('organization_qualification_configs'),
        ('organization_opportunity_associations'),
        ('opportunity_qualification_history'), ('manual_opportunity_intakes')
      ) AS t(name) WHERE pg_catalog.to_regclass('public.' || t.name) IS NOT NULL) AS base_tables,
      (SELECT count(*) = 0 FROM required r
       WHERE NOT EXISTS (
         SELECT 1 FROM information_schema.columns c
         WHERE c.table_schema='public' AND c.table_name=r.table_name
           AND c.column_name=r.column_name
       )) AS required_columns,
      pg_catalog.to_regprocedure(
        'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'
      ) AS evaluation_oid,
      pg_catalog.to_regprocedure(
        'public.promote_automated_truelancer_intake(uuid,uuid,uuid,text)'
      ) AS promotion_oid,
      pg_catalog.to_regprocedure(
        'public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'
      ) IS NULL AS initial_rpc_absent
), checks AS (
    SELECT d.*,
      EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p
        WHERE p.oid=d.evaluation_oid AND p.prosecdef
          AND 'search_path=pg_catalog, public, pg_temp' = ANY(p.proconfig)
          AND NOT has_function_privilege('anon',p.oid,'EXECUTE')
          AND NOT has_function_privilege('authenticated',p.oid,'EXECUTE')
          AND has_function_privilege('service_role',p.oid,'EXECUTE')
          AND NOT EXISTS (
            SELECT 1 FROM pg_catalog.aclexplode(
              coalesce(p.proacl, pg_catalog.acldefault('f',p.proowner))
            ) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE'
          )
      ) AS evaluation_security,
      EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p
        WHERE p.oid=d.promotion_oid AND p.prosecdef
          AND 'search_path=""' = ANY(p.proconfig)
          AND NOT has_function_privilege('anon',p.oid,'EXECUTE')
          AND NOT has_function_privilege('authenticated',p.oid,'EXECUTE')
          AND has_function_privilege('service_role',p.oid,'EXECUTE')
          AND NOT EXISTS (
            SELECT 1 FROM pg_catalog.aclexplode(
              coalesce(p.proacl, pg_catalog.acldefault('f',p.proowner))
            ) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE'
          )
      ) AS promotion_security,
      (SELECT count(*)=6 AND bool_and(c.relrowsecurity)
       FROM pg_catalog.pg_class c
       JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname='public' AND c.relname IN (
         'organizations','organization_memberships','organization_qualification_configs',
         'organization_opportunity_associations','opportunity_qualification_history',
         'manual_opportunity_intakes'
       )) AS dependency_rls
    FROM deps d
)
SELECT 'CHECKS|' || read_only || '|' || pg17 || '|' || base_tables || '|'
       || required_columns || '|' || (evaluation_oid IS NOT NULL) || '|'
       || evaluation_security || '|' || (promotion_oid IS NOT NULL) || '|'
       || promotion_security || '|' || initial_rpc_absent || '|' || dependency_rls
FROM checks;
ROLLBACK;
"""


def main() -> int:
    values = dotenv_values(ROOT / ".env")
    supabase_url = values.get("SUPABASE_URL")
    database_url = values.get("DATABASE_URL")
    if not PSQL.is_file() or not isinstance(supabase_url, str) or not isinstance(database_url, str):
        print("HOSTED_PREFLIGHT=UNAVAILABLE; REQUIRED_LOCAL_CONFIGURATION_OR_PSQL_MISSING")
        return 2

    api = urlsplit(supabase_url)
    db = urlsplit(database_url)
    db_user = unquote(db.username or "")
    expected_api_host = f"{PROJECT_REF}.supabase.co"
    db_identity_match = (
        PROJECT_REF in (db.hostname or "").lower()
        or PROJECT_REF in db_user
    )
    target_match = (
        api.scheme == "https"
        and api.hostname == expected_api_host
        and db.scheme in {"postgres", "postgresql"}
        and db_identity_match
        and (db.path or "").strip("/") == "postgres"
        and bool(db.hostname and db_user and db.password)
    )
    print(f"EXPECTED_SUPABASE_PROJECT_REF={PROJECT_REF}")
    print(f"SUPABASE_URL_PROJECT_IDENTITY={'PASS' if api.hostname == expected_api_host else 'FAIL'}")
    print(f"DATABASE_URL_PROJECT_IDENTITY={'PASS' if db_identity_match else 'FAIL'}")
    print(f"EXPECTED_DATABASE_NAME={'PASS' if (db.path or '').strip('/') == 'postgres' else 'FAIL'}")
    if not target_match:
        print("HOSTED_CONNECTION=NOT_ATTEMPTED_TARGET_IDENTITY_MISMATCH")
        return 3
    print("HOSTED_TARGET_IDENTITY=PASS")

    child_env = os.environ.copy()
    child_env.update({
        "PGHOST": db.hostname or "",
        "PGPORT": str(db.port or 5432),
        "PGDATABASE": unquote(db.path.lstrip("/")),
        "PGUSER": db_user,
        "PGPASSWORD": unquote(db.password or ""),
        "PGSSLMODE": "require",
        "PGCONNECT_TIMEOUT": "8",
    })
    result = subprocess.run(
        [str(PSQL), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", SQL],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        print("HOSTED_READ_ONLY_PREFLIGHT=FAILED; DETAILS_SUPPRESSED")
        return result.returncode or 4
    row = next((line for line in result.stdout.splitlines() if line.startswith("CHECKS|")), "")
    parts = row.split("|")
    labels = (
        "READ_ONLY_TRANSACTION", "POSTGRESQL_17", "QUALIFICATION_DEPENDENCY_TABLES",
        "REQUIRED_COLUMNS", "MIGRATION15_EVALUATION_RPC", "EVALUATION_RPC_SECURITY",
        "MIGRATION26_PROMOTION_RPC", "PROMOTION_RPC_SECURITY",
        "MIGRATION27_NOT_ALREADY_INSTALLED", "DEPENDENCY_RLS_ENABLED",
    )
    if len(parts) != len(labels) + 1:
        print("HOSTED_READ_ONLY_PREFLIGHT=INCOMPLETE")
        return 4
    failures = 0
    for label, value in zip(labels, parts[1:]):
        passed = value.casefold() in {"t", "true", "on", "1"}
        print(f"{label}={'PASS' if passed else 'FAIL'}")
        failures += not passed
    if failures:
        print("MIGRATION27_HOSTED_COMPATIBILITY=FAIL")
        return 5
    print("APPLICATION_ROWS_READ=NO")
    print("HOSTED_MIGRATION_EXECUTED=NO")
    print("MIGRATION27_HOSTED_COMPATIBILITY=PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
