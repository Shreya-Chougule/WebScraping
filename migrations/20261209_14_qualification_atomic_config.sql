-- Candidate migration: version-safe organization qualification configuration
-- and atomic evaluation/history writes. Apply only after separate owner review.
-- Depends on 20261207_04_opportunity_qualification.sql.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; review this candidate migration';
    END IF;
    IF to_regclass('public.organization_qualification_configs') IS NULL
       OR to_regclass('public.opportunity_qualification_history') IS NULL
       OR to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL THEN
        RAISE EXCEPTION 'Qualification migration dependency is missing';
    END IF;
    IF to_regclass('public.organization_qualification_config_history') IS NOT NULL
       OR to_regprocedure('public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)') IS NOT NULL
       OR to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NOT NULL THEN
        RAISE EXCEPTION 'Qualification atomic objects already exist; reconcile before applying';
    END IF;
END;
$preflight$;

CREATE TABLE public.organization_qualification_config_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    actor_id uuid NOT NULL,
    from_version integer,
    to_version integer NOT NULL CHECK (to_version > 0),
    before_state jsonb CHECK (before_state IS NULL OR pg_catalog.jsonb_typeof(before_state) = 'object'),
    after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state) = 'object'),
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) > 0),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT qualification_config_history_actor_fk
        FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT qualification_config_history_org_idem_unique UNIQUE (organization_id, idempotency_key),
    CONSTRAINT qualification_config_history_org_version_unique UNIQUE (organization_id, to_version)
);
CREATE INDEX qualification_config_history_org_created_idx
    ON public.organization_qualification_config_history (organization_id, created_at DESC);
ALTER TABLE public.organization_qualification_config_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.organization_qualification_config_history
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
REVOKE ALL ON TABLE public.organization_qualification_config_history FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.organization_qualification_config_history TO service_role;

CREATE FUNCTION public.save_organization_qualification_config_cas(
    p_organization_id uuid,
    p_actor_id uuid,
    p_expected_version integer,
    p_mandatory_eligibility_rules jsonb,
    p_commercial_scoring_weights jsonb,
    p_enabled boolean,
    p_idempotency_key text
) RETURNS public.organization_qualification_configs
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    prior_history public.organization_qualification_config_history;
    before_row public.organization_qualification_configs;
    after_row public.organization_qualification_configs;
    current_version integer;
BEGIN
    IF p_expected_version IS NULL OR p_expected_version < 0
       OR p_idempotency_key IS NULL OR length(btrim(p_idempotency_key)) = 0
       OR p_mandatory_eligibility_rules IS NULL
       OR pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules) <> 'object'
       OR p_commercial_scoring_weights IS NULL
       OR pg_catalog.jsonb_typeof(p_commercial_scoring_weights) <> 'object'
       OR p_enabled IS NULL THEN
        RAISE EXCEPTION 'invalid_qualification_configuration' USING ERRCODE = '22023';
    END IF;
    IF p_commercial_scoring_weights IS DISTINCT FROM pg_catalog.jsonb_build_object(
           'service_fit', 25, 'technology_fit', 15, 'commercial_potential', 20,
           'client_quality', 15, 'market_potential', 10,
           'engagement_potential', 10, 'feasibility', 5
       ) THEN
        RAISE EXCEPTION 'unsupported_commercial_scoring_weights' USING ERRCODE = '22023';
    END IF;
    IF (SELECT count(*) FROM pg_catalog.jsonb_object_keys(p_mandatory_eligibility_rules)) <> 5
       OR NOT (p_mandatory_eligibility_rules ?& ARRAY[
           'allowed_services', 'priority_bands', 'minimum_qualification_score',
           'minimum_description_chars', 'reject_expired'
       ]) THEN
        RAISE EXCEPTION 'invalid_mandatory_eligibility_rules' USING ERRCODE = '22023';
    END IF;
    IF pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules -> 'allowed_services') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'invalid_allowed_services' USING ERRCODE = '22023';
    END IF;
    IF pg_catalog.jsonb_array_length(p_mandatory_eligibility_rules -> 'allowed_services') = 0
       OR EXISTS (
           SELECT 1 FROM pg_catalog.jsonb_array_elements_text(
               p_mandatory_eligibility_rules -> 'allowed_services'
           ) AS service(value)
           WHERE service.value NOT IN (
               'web_development', 'mobile_applications', 'custom_software',
               'saas_development', 'ai_ml', 'ui_ux'
           )
       )
       OR (SELECT count(*) FROM pg_catalog.jsonb_array_elements_text(
               p_mandatory_eligibility_rules -> 'allowed_services'
           )) <> (SELECT count(DISTINCT value) FROM pg_catalog.jsonb_array_elements_text(
               p_mandatory_eligibility_rules -> 'allowed_services'
           ) AS services(value)) THEN
        RAISE EXCEPTION 'invalid_allowed_services' USING ERRCODE = '22023';
    END IF;
    IF pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules -> 'priority_bands') IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'invalid_priority_bands' USING ERRCODE = '22023';
    END IF;
    IF (SELECT count(*) FROM pg_catalog.jsonb_object_keys(p_mandatory_eligibility_rules -> 'priority_bands')) <> 3
       OR NOT ((p_mandatory_eligibility_rules -> 'priority_bands') ?& ARRAY['high', 'medium', 'low']) THEN
        RAISE EXCEPTION 'invalid_priority_bands' USING ERRCODE = '22023';
    END IF;
    IF pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules -> 'minimum_qualification_score') <> 'number'
       OR (p_mandatory_eligibility_rules ->> 'minimum_qualification_score') !~ '^(0|[1-9][0-9]*)$'
       OR pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules -> 'minimum_description_chars') <> 'number'
       OR (p_mandatory_eligibility_rules ->> 'minimum_description_chars') !~ '^(0|[1-9][0-9]*)$'
       OR pg_catalog.jsonb_typeof(p_mandatory_eligibility_rules -> 'reject_expired') <> 'boolean' THEN
        RAISE EXCEPTION 'invalid_mandatory_eligibility_rule_value' USING ERRCODE = '22023';
    END IF;
    IF (p_mandatory_eligibility_rules ->> 'minimum_qualification_score')::numeric NOT BETWEEN 0 AND 100
       OR (p_mandatory_eligibility_rules ->> 'minimum_description_chars')::numeric < 20 THEN
        RAISE EXCEPTION 'invalid_mandatory_eligibility_rule_value' USING ERRCODE = '22023';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.jsonb_each(p_mandatory_eligibility_rules -> 'priority_bands') AS band(name, value)
        WHERE pg_catalog.jsonb_typeof(value) IS DISTINCT FROM 'number'
           OR value::text !~ '^(0|[1-9][0-9]*)$'
    ) THEN
        RAISE EXCEPTION 'invalid_priority_bands' USING ERRCODE = '22023';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.jsonb_each_text(p_mandatory_eligibility_rules -> 'priority_bands') AS band(name, value)
        WHERE value::numeric > 100
    ) OR NOT (
        ((p_mandatory_eligibility_rules -> 'priority_bands' ->> 'high')::numeric
            > (p_mandatory_eligibility_rules -> 'priority_bands' ->> 'medium')::numeric)
        AND ((p_mandatory_eligibility_rules -> 'priority_bands' ->> 'medium')::numeric
            > (p_mandatory_eligibility_rules -> 'priority_bands' ->> 'low')::numeric)
    ) THEN
        RAISE EXCEPTION 'invalid_priority_bands' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.organizations o
        JOIN public.organization_memberships m ON m.organization_id = o.id
        WHERE o.id = p_organization_id AND o.status = 'active'
          AND m.user_id = p_actor_id AND m.status = 'active' AND m.role = 'admin'
    ) THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;

    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_organization_id::text, 0));
    SELECT * INTO prior_history FROM public.organization_qualification_config_history
     WHERE organization_id = p_organization_id AND idempotency_key = p_idempotency_key;
    IF FOUND THEN
        IF prior_history.actor_id <> p_actor_id
           OR prior_history.from_version IS DISTINCT FROM NULLIF(p_expected_version, 0)
           OR prior_history.after_state -> 'mandatory_eligibility_rules' IS DISTINCT FROM p_mandatory_eligibility_rules
           OR prior_history.after_state -> 'commercial_scoring_weights' IS DISTINCT FROM p_commercial_scoring_weights
           OR prior_history.after_state -> 'enabled' IS DISTINCT FROM pg_catalog.to_jsonb(p_enabled) THEN
            RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505';
        END IF;
        RETURN pg_catalog.jsonb_populate_record(NULL::public.organization_qualification_configs,
                                                 prior_history.after_state);
    END IF;

    SELECT * INTO before_row FROM public.organization_qualification_configs
     WHERE organization_id = p_organization_id FOR UPDATE;
    current_version := CASE WHEN FOUND THEN before_row.version ELSE 0 END;
    IF current_version <> p_expected_version THEN
        RAISE EXCEPTION 'qualification_config_version_conflict' USING ERRCODE = '40001';
    END IF;
    IF current_version >= 2147483647 THEN
        RAISE EXCEPTION 'qualification_config_version_exhausted' USING ERRCODE = '22003';
    END IF;

    INSERT INTO public.organization_qualification_configs (
        organization_id, version, mandatory_eligibility_rules,
        commercial_scoring_weights, enabled, updated_by, updated_at
    ) VALUES (
        p_organization_id, current_version + 1, p_mandatory_eligibility_rules,
        p_commercial_scoring_weights, p_enabled, p_actor_id, pg_catalog.now()
    ) ON CONFLICT (organization_id) DO UPDATE SET
        version = EXCLUDED.version,
        mandatory_eligibility_rules = EXCLUDED.mandatory_eligibility_rules,
        commercial_scoring_weights = EXCLUDED.commercial_scoring_weights,
        enabled = EXCLUDED.enabled,
        updated_by = EXCLUDED.updated_by,
        updated_at = EXCLUDED.updated_at
    RETURNING * INTO after_row;

    INSERT INTO public.organization_qualification_config_history (
        organization_id, actor_id, from_version, to_version,
        before_state, after_state, idempotency_key
    ) VALUES (
        p_organization_id, p_actor_id,
        CASE WHEN current_version = 0 THEN NULL ELSE current_version END,
        after_row.version,
        CASE WHEN current_version = 0 THEN NULL ELSE pg_catalog.to_jsonb(before_row) END,
        pg_catalog.to_jsonb(after_row), p_idempotency_key
    );
    RETURN after_row;
END;
$function$;

CREATE FUNCTION public.record_opportunity_evaluation(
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
    IF NOT EXISTS (
        SELECT 1 FROM public.organizations o
        JOIN public.organization_memberships m ON m.organization_id = o.id
        WHERE o.id = p_organization_id AND o.status = 'active'
          AND m.user_id = p_actor_id AND m.status = 'active' AND m.role = 'admin'
    ) THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;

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

REVOKE ALL ON FUNCTION public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)
    TO service_role;
GRANT EXECUTE ON FUNCTION public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)
    TO service_role;

COMMIT;
