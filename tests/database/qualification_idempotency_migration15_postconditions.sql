-- Read-only postcondition assertions for migration 15. Run locally after the
-- complete candidate migration chain; safe to use as a hosted verification
-- query only after a separately approved migration execution.
DO $assert$
DECLARE
    definition text;
    config text[];
BEGIN
    IF to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NULL THEN
        RAISE EXCEPTION 'Evaluation RPC is missing';
    END IF;
    SELECT pg_get_functiondef('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure)
      INTO definition;
    IF definition NOT ILIKE '%prior_history.after_state #>>%'
       OR definition NOT ILIKE '%qualification,config_version%'
       OR definition NOT ILIKE '%p_expected_config_version::text%'
       OR definition NOT ILIKE '%FOR SHARE OF o, m%' THEN
        RAISE EXCEPTION 'Migration 15 idempotency or authorization-lock behavior is absent';
    END IF;
    SELECT p.proconfig INTO config
      FROM pg_proc p
     WHERE p.oid = 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure;
    IF NOT EXISTS (SELECT 1 FROM unnest(config) AS setting WHERE setting LIKE 'search_path=pg_catalog, public, pg_temp')
       OR (SELECT prosecdef FROM pg_proc WHERE oid='public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure) IS NOT TRUE THEN
        RAISE EXCEPTION 'Evaluation RPC security configuration is unsafe';
    END IF;
    IF has_function_privilege('anon', 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Evaluation RPC grants are not restricted to service_role';
    END IF;
END;
$assert$;
SELECT 'MIGRATION_15_POSTCONDITIONS=PASS' AS result;
