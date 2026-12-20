BEGIN;

CREATE FUNCTION public.record_initial_opportunity_evaluation(
    p_organization_id uuid,
    p_actor_id uuid,
    p_association_id uuid,
    p_expected_config_version integer,
    p_eligibility_status text,
    p_score numeric,
    p_decision jsonb,
    p_idempotency_key text
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    current_row public.organization_opportunity_associations;
    saved_row public.organization_opportunity_associations;
BEGIN
    PERFORM 1
    FROM public.organizations o
    JOIN public.organization_memberships m
        ON m.organization_id = o.id
    WHERE o.id = p_organization_id
      AND o.status = 'active'
      AND m.user_id = p_actor_id
      AND m.status = 'active'
      AND m.role = 'admin'
    FOR SHARE OF o, m;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_admin_required'
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO current_row
    FROM public.organization_opportunity_associations
    WHERE id = p_association_id
      AND organization_id = p_organization_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'association_not_found'
            USING ERRCODE = 'P0002';
    END IF;

    -- If this key was already used, delegate to migration 15's payload-bound
    -- idempotency check before treating the row as an existing evaluation.
    -- This makes an exact retry safe while rejecting a reused key with a
    -- changed actor, association, config version, score, or decision.
    IF EXISTS (
        SELECT 1
        FROM public.opportunity_qualification_history h
        WHERE h.organization_id = p_organization_id
          AND h.idempotency_key = p_idempotency_key
    ) THEN
        SELECT * INTO saved_row
        FROM public.record_opportunity_evaluation(
            p_organization_id,
            p_actor_id,
            p_association_id,
            p_expected_config_version,
            p_eligibility_status,
            p_score,
            p_decision,
            p_idempotency_key
        );

        RETURN jsonb_build_object(
            'organization_id', p_organization_id,
            'association_id', p_association_id,
            'evaluation_applied', false,
            'qualification_status', saved_row.qualifying_status,
            'eligibility_status', saved_row.eligibility_status
        );
    END IF;

    IF current_row.qualification_config_version IS NOT NULL
       OR current_row.qualification_score IS NOT NULL
       OR current_row.eligibility_status IS DISTINCT FROM 'pending'
       OR current_row.qualifying_status IS DISTINCT FROM 'pending'
       OR EXISTS (
           SELECT 1
           FROM public.opportunity_qualification_history h
           WHERE h.organization_id = p_organization_id
             AND h.association_id = p_association_id
       )
    THEN
        RETURN jsonb_build_object(
            'organization_id', p_organization_id,
            'association_id', p_association_id,
            'evaluation_applied', false,
            'qualification_status', current_row.qualifying_status,
            'eligibility_status', current_row.eligibility_status
        );
    END IF;

    SELECT * INTO saved_row
    FROM public.record_opportunity_evaluation(
        p_organization_id,
        p_actor_id,
        p_association_id,
        p_expected_config_version,
        p_eligibility_status,
        p_score,
        p_decision,
        p_idempotency_key
    );

    RETURN jsonb_build_object(
        'organization_id', p_organization_id,
        'association_id', p_association_id,
        'evaluation_applied', true,
        'qualification_status', saved_row.qualifying_status,
        'eligibility_status', saved_row.eligibility_status
    );
END;
$function$;

REVOKE ALL ON FUNCTION
public.record_initial_opportunity_evaluation(
    uuid,uuid,uuid,integer,text,numeric,jsonb,text
) FROM PUBLIC, anon, authenticated, service_role;

GRANT EXECUTE ON FUNCTION
public.record_initial_opportunity_evaluation(
    uuid,uuid,uuid,integer,text,numeric,jsonb,text
) TO service_role;

COMMIT;
