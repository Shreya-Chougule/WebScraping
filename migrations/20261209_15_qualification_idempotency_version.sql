-- Migration 15: bind evaluation idempotency retries to the original config version.
-- Replaces only record_opportunity_evaluation from approved migration 14.
-- Existing history without an explicit saved configuration version is not guessed:
-- retries using those keys fail closed with idempotency_key_conflict.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
DECLARE
    existing_definition text;
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; review this candidate migration';
    END IF;
    IF to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regclass('public.opportunity_qualification_history') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL
       OR to_regclass('public.organizations') IS NULL
       OR to_regclass('public.organization_qualification_configs') IS NULL THEN
        RAISE EXCEPTION 'Qualification migration dependency is missing';
    END IF;
    IF to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NULL THEN
        RAISE EXCEPTION 'Migration 14 evaluation RPC is missing';
    END IF;
    SELECT pg_get_functiondef('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure)
      INTO existing_definition;
    IF existing_definition NOT ILIKE '%record_opportunity_evaluation%'
       OR existing_definition NOT ILIKE '%idempotency_key_conflict%'
       OR existing_definition ILIKE '%COALESCE(%qualification,config_version%' THEN
        RAISE EXCEPTION 'Current evaluation RPC is not the expected migration 14 version or migration 15 is already present';
    END IF;
END;
$preflight$;

CREATE OR REPLACE FUNCTION public.record_opportunity_evaluation(
    p_organization_id uuid,
    p_actor_id uuid,
    p_association_id uuid,
    p_expected_config_version integer,
    p_eligibility_status text,
    p_score numeric,
    p_decision jsonb,
    p_idempotency_key text
) RETURNS public.organization_opportunity_associations
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    config_row public.organization_qualification_configs;
    before_row public.organization_opportunity_associations;
    after_row public.organization_opportunity_associations;
    prior_history public.opportunity_qualification_history;
    result_status text;
    result_priority text;
    minimum_score numeric;
BEGIN
    IF p_expected_config_version IS NULL OR p_expected_config_version < 1
       OR p_eligibility_status IS NULL OR p_eligibility_status NOT IN ('pending', 'eligible', 'ineligible')
       OR p_score < 0 OR p_score > 100
       OR p_decision IS NULL OR pg_catalog.jsonb_typeof(p_decision) <> 'object'
       OR pg_catalog.jsonb_typeof(p_decision -> 'eligibility') IS DISTINCT FROM 'object'
       OR pg_catalog.jsonb_typeof(p_decision -> 'qualification') IS DISTINCT FROM 'object'
       OR p_decision -> 'eligibility' ->> 'status' IS DISTINCT FROM p_eligibility_status
       OR p_decision -> 'qualification' -> 'score'
            IS DISTINCT FROM COALESCE(pg_catalog.to_jsonb(p_score), 'null'::jsonb)
       OR p_idempotency_key IS NULL OR length(btrim(p_idempotency_key)) = 0 THEN
        RAISE EXCEPTION 'invalid_qualification_evaluation' USING ERRCODE = '22023';
    END IF;
    IF p_eligibility_status <> 'eligible' AND p_score IS NOT NULL THEN
        RAISE EXCEPTION 'noneligible_score_must_be_null' USING ERRCODE = '23514';
    END IF;
    -- Hold authorization rows stable through the evaluation/audit transaction.
    PERFORM 1 FROM public.organizations o
    JOIN public.organization_memberships m ON m.organization_id = o.id
    WHERE o.id = p_organization_id AND o.status = 'active'
      AND m.user_id = p_actor_id AND m.status = 'active' AND m.role = 'admin'
    FOR SHARE OF o, m;
    IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;

    SELECT * INTO before_row FROM public.organization_opportunity_associations
     WHERE id = p_association_id AND organization_id = p_organization_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'association_not_found' USING ERRCODE = 'P0002'; END IF;
    SELECT * INTO prior_history FROM public.opportunity_qualification_history
     WHERE organization_id = p_organization_id AND idempotency_key = p_idempotency_key;
    IF FOUND THEN
        IF prior_history.actor_id <> p_actor_id
           OR prior_history.association_id <> p_association_id
           OR prior_history.after_state ->> 'eligibility_status' IS DISTINCT FROM p_eligibility_status
           OR prior_history.after_state -> 'qualification_score'
                IS DISTINCT FROM COALESCE(pg_catalog.to_jsonb(p_score), 'null'::jsonb)
           OR COALESCE(
                prior_history.after_state #>> '{evaluation,qualification,config_version}',
                prior_history.after_state ->> 'qualification_config_version'
              ) IS DISTINCT FROM p_expected_config_version::text
           OR prior_history.after_state -> 'evaluation' IS DISTINCT FROM p_decision THEN
            RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505';
        END IF;
        RETURN pg_catalog.jsonb_populate_record(
            NULL::public.organization_opportunity_associations,
            prior_history.after_state - 'evaluation'
        );
    END IF;

    SELECT * INTO config_row FROM public.organization_qualification_configs
     WHERE organization_id = p_organization_id FOR SHARE;
    IF NOT FOUND OR NOT config_row.enabled OR config_row.commercial_scoring_weights IS NULL
       OR pg_catalog.jsonb_typeof(config_row.commercial_scoring_weights) <> 'object'
       OR config_row.version <> p_expected_config_version THEN
        RAISE EXCEPTION 'qualification_configuration_changed_or_disabled' USING ERRCODE = '40001';
    END IF;
    minimum_score := (config_row.mandatory_eligibility_rules ->> 'minimum_qualification_score')::numeric;
    IF minimum_score IS NULL OR minimum_score < 0 OR minimum_score > 100 THEN
        RAISE EXCEPTION 'invalid_qualification_threshold' USING ERRCODE = '23514';
    END IF;

    IF p_eligibility_status = 'ineligible' THEN
        IF p_score IS NOT NULL THEN RAISE EXCEPTION 'ineligible_score_must_be_null' USING ERRCODE = '23514'; END IF;
        result_status := 'rejected';
    ELSIF p_eligibility_status = 'pending' OR p_score IS NULL THEN
        result_status := 'pending';
    ELSIF p_score >= minimum_score THEN
        result_status := 'approved';
    ELSE
        result_status := 'rejected';
    END IF;

    IF p_score IS NULL THEN
        result_priority := NULL;
    ELSIF p_score >= (config_row.mandatory_eligibility_rules -> 'priority_bands' ->> 'high')::numeric THEN
        result_priority := 'high';
    ELSIF p_score >= (config_row.mandatory_eligibility_rules -> 'priority_bands' ->> 'medium')::numeric THEN
        result_priority := 'medium';
    ELSIF p_score >= (config_row.mandatory_eligibility_rules -> 'priority_bands' ->> 'low')::numeric THEN
        result_priority := 'low';
    ELSE
        result_priority := 'poor';
    END IF;
    IF p_decision -> 'qualification' ->> 'status' IS DISTINCT FROM result_status
       OR p_decision -> 'qualification' -> 'priority'
            IS DISTINCT FROM COALESCE(pg_catalog.to_jsonb(result_priority), 'null'::jsonb)
       OR p_decision -> 'qualification' -> 'config_version'
            IS DISTINCT FROM pg_catalog.to_jsonb(config_row.version) THEN
        RAISE EXCEPTION 'qualification_decision_does_not_match_persisted_result' USING ERRCODE = '22023';
    END IF;

    UPDATE public.organization_opportunity_associations SET
        eligibility_status = p_eligibility_status,
        qualifying_status = result_status,
        qualification_score = CASE WHEN result_status IN ('approved', 'rejected') AND p_eligibility_status = 'eligible' THEN p_score ELSE NULL END,
        qualification_config_version = config_row.version,
        qualification_reason = left(p_decision::text, 4000),
        updated_at = pg_catalog.now()
     WHERE id = p_association_id AND organization_id = p_organization_id
     RETURNING * INTO after_row;

    INSERT INTO public.opportunity_qualification_history (
        organization_id, association_id, actor_id, action, before_state, after_state, idempotency_key
    ) VALUES (
        p_organization_id, p_association_id, p_actor_id,
        CASE WHEN result_status = 'approved' THEN 'qualified'
             WHEN result_status = 'rejected' THEN 'rejected'
             ELSE 'eligibility_recorded' END,
        pg_catalog.to_jsonb(before_row),
        pg_catalog.to_jsonb(after_row) || pg_catalog.jsonb_build_object('evaluation', p_decision),
        p_idempotency_key
    );
    RETURN after_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)
    TO service_role;

DO $postflight$
DECLARE
    definition text;
BEGIN
    SELECT pg_get_functiondef('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure)
      INTO definition;
    IF definition NOT ILIKE '%COALESCE(%'
       OR definition NOT ILIKE '%qualification,config_version%'
       OR definition NOT ILIKE '%FOR SHARE OF o, m%' THEN
        RAISE EXCEPTION 'Migration 15 function postcondition failed';
    END IF;
    IF has_function_privilege('anon', 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Migration 15 execution grants are not restricted to service_role';
    END IF;
END;
$postflight$;

COMMIT;
