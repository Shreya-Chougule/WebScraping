-- READ ONLY. Run only after separately approved migration 39 activation.
-- Compare aggregate counts with the owner-recorded preflight output.
\set ON_ERROR_STOP on
DO $postconditions$
DECLARE
    f oid := to_regprocedure('public.manually_approve_opportunity(uuid,uuid,uuid,text,boolean,text)');
BEGIN
    IF f IS NULL
       OR NOT (SELECT prosecdef FROM pg_catalog.pg_proc WHERE oid = f)
       OR has_function_privilege('anon', f, 'EXECUTE')
       OR has_function_privilege('authenticated', f, 'EXECUTE')
       OR NOT has_function_privilege('service_role', f, 'EXECUTE') THEN
        RAISE EXCEPTION 'Manual approval RPC is missing or has unsafe execution grants.';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
         WHERE conrelid = 'public.organization_opportunity_associations'::regclass
           AND conname = 'association_qualification_consistency'
           AND convalidated
           AND pg_catalog.pg_get_constraintdef(oid) ILIKE '%qualification_method%'
    ) THEN
        RAISE EXCEPTION 'Score-aware automated and manual qualification constraint is absent or unvalidated.';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_trigger
         WHERE tgrelid = 'public.organization_opportunity_associations'::regclass
           AND tgname = 'prevent_manual_qualification_rewrite'
           AND NOT tgisinternal
           AND tgenabled <> 'D'
    ) THEN
        RAISE EXCEPTION 'Manual qualification immutability trigger is absent or disabled.';
    END IF;
    IF has_table_privilege('service_role','public.organization_opportunity_associations','UPDATE')
       OR has_table_privilege('service_role','public.opportunity_qualification_history','INSERT')
       OR has_table_privilege('anon','public.opportunity_qualification_history','SELECT')
       OR has_table_privilege('authenticated','public.opportunity_qualification_history','SELECT') THEN
        RAISE EXCEPTION 'Direct table privileges exceed the reviewed least-privilege contract.';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.organization_opportunity_associations
         WHERE (qualifying_status = 'approved' AND eligibility_status <> 'eligible')
            OR (qualification_method = 'automated' AND qualifying_status = 'approved'
                AND (qualification_score IS NULL OR qualification_config_version IS NULL))
            OR (qualification_method = 'manual' AND qualifying_status <> 'approved')
            OR (qualification_method = 'manual' AND
                (qualification_score IS NOT NULL OR manual_approval_reason IS NULL
                 OR length(btrim(manual_approval_reason)) NOT BETWEEN 20 AND 2000
                 OR manual_approved_by IS NULL OR manual_approved_at IS NULL))
            OR (qualification_method = 'automated' AND
                (manual_approval_reason IS NOT NULL OR manual_approved_by IS NOT NULL OR manual_approved_at IS NOT NULL))
            OR qualification_method NOT IN ('automated','manual')
    ) THEN
        RAISE EXCEPTION 'Qualification association data violates the reviewed manual/automated state model.';
    END IF;
END;
$postconditions$;

SELECT qualifying_status,
       eligibility_status,
       qualification_method,
       count(*) AS association_count,
       count(*) FILTER (WHERE qualification_score IS NOT NULL) AS scored_count,
       count(*) FILTER (WHERE qualification_score IS NULL) AS score_unknown_count
  FROM public.organization_opportunity_associations
 GROUP BY qualifying_status, eligibility_status, qualification_method
 ORDER BY qualifying_status, eligibility_status, qualification_method;

SELECT 'MANUAL_QUALIFICATION_POSTCONDITIONS=PASS_READ_ONLY' AS result;
