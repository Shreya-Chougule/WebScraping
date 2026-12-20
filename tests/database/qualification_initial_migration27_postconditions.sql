-- Read-only hosted postconditions for owner-approved migration 27 execution.
-- Run as an authorized database owner after verifying the candidate SHA-256.
DO $postconditions$
DECLARE
    function_oid oid := pg_catalog.to_regprocedure(
      'public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'
    );
    definition text;
    config text[];
BEGIN
    IF function_oid IS NULL THEN
        RAISE EXCEPTION 'record_initial_opportunity_evaluation_missing';
    END IF;
    SELECT pg_catalog.pg_get_functiondef(function_oid), p.proconfig
      INTO definition, config
      FROM pg_catalog.pg_proc p
     WHERE p.oid = function_oid;
    IF NOT (SELECT prosecdef FROM pg_catalog.pg_proc WHERE oid = function_oid)
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.unnest(config) AS cfg(value)
           WHERE cfg.value = 'search_path=pg_catalog, public, pg_temp'
       )
       OR has_function_privilege('anon', function_oid, 'EXECUTE')
       OR has_function_privilege('authenticated', function_oid, 'EXECUTE')
       OR NOT has_function_privilege('service_role', function_oid, 'EXECUTE') THEN
        RAISE EXCEPTION 'record_initial_opportunity_evaluation_privilege_or_configuration_mismatch';
    END IF;
    IF definition NOT ILIKE '%FOR UPDATE%'
       OR definition NOT ILIKE '%record_opportunity_evaluation%'
       OR definition NOT ILIKE '%opportunity_qualification_history%'
       OR definition NOT ILIKE '%idempotency_key%'
       OR definition NOT ILIKE '%active_admin_required%' THEN
        RAISE EXCEPTION 'record_initial_opportunity_evaluation_definition_postcondition_failed';
    END IF;
    IF pg_catalog.to_regprocedure(
       'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'
    ) IS NULL THEN
        RAISE EXCEPTION 'underlying_atomic_evaluation_rpc_missing';
    END IF;
END;
$postconditions$;

SELECT
  pg_catalog.to_regprocedure('public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NOT NULL AS migration_27_function_present,
  pg_catalog.pg_get_userbyid(p.proowner) AS function_owner,
  p.prosecdef AS security_definer,
  p.proconfig AS safe_function_configuration,
  has_function_privilege('anon',p.oid,'EXECUTE') AS anon_can_execute,
  has_function_privilege('authenticated',p.oid,'EXECUTE') AS authenticated_can_execute,
  has_function_privilege('service_role',p.oid,'EXECUTE') AS service_role_can_execute
FROM pg_catalog.pg_proc p
WHERE p.oid = 'public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure;
