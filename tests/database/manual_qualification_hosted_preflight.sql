-- READ ONLY. Run against the confirmed hosted project before any migration.
-- Capture the final aggregates and compare them with the postcondition output.
\set ON_ERROR_STOP on
SELECT current_database() AS database_name,
       current_setting('server_version') AS postgres_version,
       inet_server_addr() AS server_address;

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; stop and review the candidate.';
    END IF;
    IF to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regclass('public.opportunity_qualification_history') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL
       OR to_regclass('public.projects') IS NULL THEN
        RAISE EXCEPTION 'Required qualification relations are missing.';
    END IF;
    IF to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NULL THEN
        RAISE EXCEPTION 'The approved automatic evaluation RPC is missing.';
    END IF;
    IF has_function_privilege('anon',
          'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)','EXECUTE')
       OR has_function_privilege('authenticated',
          'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)','EXECUTE')
       OR NOT has_function_privilege('service_role',
          'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)','EXECUTE') THEN
        RAISE EXCEPTION 'Automatic evaluation RPC grants differ from the reviewed least-privilege contract.';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
         WHERE attrelid = 'public.organization_opportunity_associations'::regclass
           AND attname IN ('qualification_method','manual_approval_reason','manual_approved_by','manual_approved_at')
           AND NOT attisdropped
    ) OR to_regprocedure('public.manually_approve_opportunity(uuid,uuid,uuid,text,boolean,text)') IS NOT NULL THEN
        RAISE EXCEPTION 'Manual qualification appears already installed; do not rerun migration 39.';
    END IF;
END;
$preflight$;

SELECT qualifying_status,
       eligibility_status,
       count(*) AS association_count,
       count(*) FILTER (WHERE qualification_score IS NOT NULL) AS scored_count,
       count(*) FILTER (WHERE qualification_score IS NULL) AS score_unknown_count
  FROM public.organization_opportunity_associations
 GROUP BY qualifying_status, eligibility_status
 ORDER BY qualifying_status, eligibility_status;

SELECT count(*) AS qualification_history_count,
       count(DISTINCT organization_id) AS organizations_with_history
  FROM public.opportunity_qualification_history;

SELECT 'MANUAL_QUALIFICATION_PREFLIGHT=PASS_READ_ONLY' AS result;
