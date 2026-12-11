-- Read-only catalog postconditions for owner-approved hosted migration 14.
-- No application rows are selected or modified.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';

WITH target AS (
    SELECT pg_catalog.to_regclass('public.organization_qualification_config_history') AS history_table,
           pg_catalog.to_regprocedure('public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)') AS config_rpc,
           pg_catalog.to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') AS evaluation_rpc
), checks AS (
    SELECT
      history_table IS NOT NULL AS history_table_created,
      config_rpc IS NOT NULL AS config_rpc_created,
      evaluation_rpc IS NOT NULL AS evaluation_rpc_created,
      COALESCE((SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid=history_table),false) AS history_rls_enabled,
      COALESCE((SELECT c.relforcerowsecurity FROM pg_catalog.pg_class c WHERE c.oid=history_table),false) AS history_rls_forced,
      COALESCE((SELECT pg_catalog.has_table_privilege('anon',history_table,'SELECT')),true)=false AS anon_history_select_denied,
      COALESCE((SELECT pg_catalog.has_table_privilege('authenticated',history_table,'SELECT')),true)=false AS authenticated_history_select_denied,
      COALESCE((SELECT pg_catalog.has_table_privilege('service_role',history_table,'SELECT')),false) AS service_role_history_select_allowed,
      COALESCE((SELECT pg_catalog.has_table_privilege('service_role',history_table,'INSERT')),true)=false AS service_role_direct_history_insert_denied,
      COALESCE((SELECT pg_catalog.has_function_privilege('anon',config_rpc,'EXECUTE')),true)=false AS anon_config_rpc_denied,
      COALESCE((SELECT pg_catalog.has_function_privilege('authenticated',config_rpc,'EXECUTE')),true)=false AS authenticated_config_rpc_denied,
      COALESCE((SELECT pg_catalog.has_function_privilege('service_role',config_rpc,'EXECUTE')),false) AS service_role_config_rpc_allowed,
      COALESCE((SELECT pg_catalog.has_function_privilege('anon',evaluation_rpc,'EXECUTE')),true)=false AS anon_evaluation_rpc_denied,
      COALESCE((SELECT pg_catalog.has_function_privilege('authenticated',evaluation_rpc,'EXECUTE')),true)=false AS authenticated_evaluation_rpc_denied,
      COALESCE((SELECT pg_catalog.has_function_privilege('service_role',evaluation_rpc,'EXECUTE')),false) AS service_role_evaluation_rpc_allowed,
      COALESCE((SELECT p.prosecdef AND p.proconfig @> ARRAY['search_path=pg_catalog, public, pg_temp']
                FROM pg_catalog.pg_proc p WHERE p.oid=config_rpc),false) AS config_rpc_safe_definer,
      COALESCE((SELECT p.prosecdef AND p.proconfig @> ARRAY['search_path=pg_catalog, public, pg_temp']
                FROM pg_catalog.pg_proc p WHERE p.oid=evaluation_rpc),false) AS evaluation_rpc_safe_definer,
      EXISTS (SELECT 1 FROM pg_catalog.pg_policy p
              WHERE p.polrelid=history_table AND p.polname='deny_direct_api' AND p.polcmd='*'
                AND 'anon'::regrole::oid=ANY(p.polroles)
                AND 'authenticated'::regrole::oid=ANY(p.polroles)) AS deny_direct_api_policy_present,
      (SELECT count(*)=2 FROM pg_catalog.pg_constraint c
       WHERE c.conrelid=history_table AND c.contype='u'
         AND c.conname IN ('qualification_config_history_org_idem_unique',
                           'qualification_config_history_org_version_unique')) AS unique_history_constraints_present
    FROM target
)
SELECT * FROM checks;

ROLLBACK;
