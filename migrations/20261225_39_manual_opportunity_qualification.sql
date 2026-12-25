-- Add an explicit human-reviewed approval path for eligible pending opportunities.
-- Automated qualification remains score- and configuration-version-bound.
-- This migration is a local review candidate and must not be applied to hosted
-- Supabase without a separate owner approval.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'manual_qualification_requires_postgresql_17';
    END IF;
    IF to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regclass('public.opportunity_qualification_history') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL
       OR to_regclass('public.organizations') IS NULL
       OR to_regclass('public.projects') IS NULL THEN
        RAISE EXCEPTION 'manual_qualification_dependency_missing';
    END IF;
    IF to_regprocedure('public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)') IS NULL
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_constraint
            WHERE conrelid = 'public.organization_opportunity_associations'::regclass
              AND conname = 'association_qualification_consistency'
       ) THEN
        RAISE EXCEPTION 'manual_qualification_existing_contract_missing';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
         WHERE attrelid = 'public.organization_opportunity_associations'::regclass
           AND attname IN ('qualification_method','manual_approval_reason',
                           'manual_approved_by','manual_approved_at')
           AND NOT attisdropped
    ) THEN
        RAISE EXCEPTION 'manual_qualification_columns_already_exist';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        RAISE EXCEPTION 'manual_qualification_service_role_missing';
    END IF;
END;
$preflight$;

ALTER TABLE public.organization_opportunity_associations
    ADD COLUMN qualification_method text NOT NULL DEFAULT 'automated',
    ADD COLUMN manual_approval_reason text,
    ADD COLUMN manual_approved_by uuid,
    ADD COLUMN manual_approved_at timestamptz;

ALTER TABLE public.organization_opportunity_associations
    ADD CONSTRAINT association_manual_reviewer_membership_fk
        FOREIGN KEY (organization_id, manual_approved_by)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT;

ALTER TABLE public.organization_opportunity_associations
    DROP CONSTRAINT association_qualification_consistency,
    ADD CONSTRAINT association_qualification_consistency CHECK (
        (
            qualifying_status = 'approved'
            AND eligibility_status = 'eligible'
            AND (
                (
                    qualification_method = 'automated'
                    AND qualification_score IS NOT NULL
                    AND qualification_config_version IS NOT NULL
                    AND manual_approval_reason IS NULL
                    AND manual_approved_by IS NULL
                    AND manual_approved_at IS NULL
                )
                OR
                (
                    qualification_method = 'manual'
                    AND qualification_score IS NULL
                    AND manual_approval_reason IS NOT NULL
                    AND length(btrim(manual_approval_reason)) BETWEEN 20 AND 2000
                    AND manual_approved_by IS NOT NULL
                    AND manual_approved_at IS NOT NULL
                )
            )
        )
        OR
        (
            qualifying_status <> 'approved'
            AND qualification_method = 'automated'
            AND manual_approval_reason IS NULL
            AND manual_approved_by IS NULL
            AND manual_approved_at IS NULL
        )
    );

CREATE FUNCTION public.prevent_manual_qualification_rewrite()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $function$
BEGIN
    IF OLD.qualification_method = 'manual'
       AND ROW(
           NEW.eligibility_status,
           NEW.qualifying_status,
           NEW.qualification_score,
           NEW.qualification_config_version,
           NEW.qualification_reason,
           NEW.qualification_method,
           NEW.manual_approval_reason,
           NEW.manual_approved_by,
           NEW.manual_approved_at
       ) IS DISTINCT FROM ROW(
           OLD.eligibility_status,
           OLD.qualifying_status,
           OLD.qualification_score,
           OLD.qualification_config_version,
           OLD.qualification_reason,
           OLD.qualification_method,
           OLD.manual_approval_reason,
           OLD.manual_approved_by,
           OLD.manual_approved_at
       ) THEN
        RAISE EXCEPTION 'manual_qualification_decision_is_immutable'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$function$;
REVOKE ALL ON FUNCTION public.prevent_manual_qualification_rewrite()
    FROM PUBLIC, anon, authenticated;

CREATE TRIGGER prevent_manual_qualification_rewrite
BEFORE UPDATE ON public.organization_opportunity_associations
FOR EACH ROW EXECUTE FUNCTION public.prevent_manual_qualification_rewrite();

CREATE FUNCTION public.manually_approve_opportunity(
    p_organization_id uuid,
    p_actor_id uuid,
    p_association_id uuid,
    p_justification text,
    p_confirmed boolean,
    p_idempotency_key text
) RETURNS public.organization_opportunity_associations
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    justification_value text;
    current_row public.organization_opportunity_associations;
    saved_row public.organization_opportunity_associations;
    history_row public.opportunity_qualification_history;
    project_deadline timestamptz;
    approved_at_value timestamptz;
    after_state_value jsonb;
BEGIN
    justification_value := nullif(btrim(p_justification), '');
    IF p_confirmed IS DISTINCT FROM true
       OR justification_value IS NULL
       OR length(justification_value) NOT BETWEEN 20 AND 2000
       OR p_idempotency_key IS NULL
       OR length(btrim(p_idempotency_key)) NOT BETWEEN 8 AND 128
       OR btrim(p_idempotency_key) ~ '[[:cntrl:]]' THEN
        RAISE EXCEPTION 'invalid_manual_qualification_approval'
            USING ERRCODE = '22023';
    END IF;

    -- Keep the trusted organization and active Admin membership stable for
    -- the full approval and audit transaction.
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
        RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501';
    END IF;

    -- Serialize retries and competing reviewers for this association.
    SELECT * INTO current_row
      FROM public.organization_opportunity_associations
     WHERE id = p_association_id
       AND organization_id = p_organization_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'association_not_found' USING ERRCODE = 'P0002';
    END IF;

    -- Check payload-bound idempotency before the pending-state check so an
    -- exact retry returns the original persisted result without a second
    -- qualification-history row.
    SELECT * INTO history_row
      FROM public.opportunity_qualification_history
     WHERE organization_id = p_organization_id
       AND idempotency_key = btrim(p_idempotency_key);
    IF FOUND THEN
        IF history_row.actor_id IS DISTINCT FROM p_actor_id
           OR history_row.association_id IS DISTINCT FROM p_association_id
           OR history_row.action IS DISTINCT FROM 'qualified'
           OR history_row.after_state->>'qualification_method' IS DISTINCT FROM 'manual'
           OR history_row.after_state->>'manual_approval_reason' IS DISTINCT FROM justification_value THEN
            RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505';
        END IF;
        RETURN pg_catalog.jsonb_populate_record(
            NULL::public.organization_opportunity_associations,
            history_row.after_state
        );
    END IF;

    IF current_row.eligibility_status IS DISTINCT FROM 'eligible'
       OR current_row.qualifying_status IS DISTINCT FROM 'pending'
       OR current_row.workflow_status IS DISTINCT FROM 'open'
       OR current_row.qualification_method IS DISTINCT FROM 'automated'
       OR current_row.qualification_score IS NOT NULL THEN
        RAISE EXCEPTION 'manual_approval_requires_eligible_open_pending_opportunity'
            USING ERRCODE = '23514';
    END IF;

    -- A known expired canonical deadline is a hard denial. A missing deadline
    -- remains unknown; it is not converted into a fabricated date or score.
    SELECT p.deadline INTO project_deadline
      FROM public.projects p
     WHERE p.id = current_row.canonical_project_id
     FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'canonical_project_not_found' USING ERRCODE = 'P0002';
    END IF;
    IF project_deadline IS NOT NULL AND project_deadline <= pg_catalog.now() THEN
        RAISE EXCEPTION 'expired_opportunity_cannot_be_manually_approved'
            USING ERRCODE = '23514';
    END IF;

    approved_at_value := pg_catalog.clock_timestamp();
    UPDATE public.organization_opportunity_associations
       SET qualifying_status = 'approved',
           qualification_method = 'manual',
           manual_approval_reason = justification_value,
           manual_approved_by = p_actor_id,
           manual_approved_at = approved_at_value,
           updated_at = approved_at_value
     WHERE id = current_row.id
       AND organization_id = p_organization_id
    RETURNING * INTO saved_row;

    after_state_value := pg_catalog.to_jsonb(saved_row)
        || pg_catalog.jsonb_build_object(
            'decision_source', 'admin_manual_approval',
            'commercial_score_status', 'not_scored'
        );
    INSERT INTO public.opportunity_qualification_history(
        organization_id, association_id, actor_id, action,
        before_state, after_state, idempotency_key
    ) VALUES (
        p_organization_id, saved_row.id, p_actor_id, 'qualified',
        pg_catalog.to_jsonb(current_row), after_state_value,
        btrim(p_idempotency_key)
    );

    RETURN saved_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.manually_approve_opportunity(
    uuid, uuid, uuid, text, boolean, text
) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.manually_approve_opportunity(
    uuid, uuid, uuid, text, boolean, text
) TO service_role;

DO $postcondition$
DECLARE
    f oid := to_regprocedure('public.manually_approve_opportunity(uuid,uuid,uuid,text,boolean,text)');
BEGIN
    IF f IS NULL
       OR NOT (SELECT prosecdef FROM pg_catalog.pg_proc WHERE oid = f)
       OR has_function_privilege('anon', f, 'EXECUTE')
       OR has_function_privilege('authenticated', f, 'EXECUTE')
       OR NOT has_function_privilege('service_role', f, 'EXECUTE')
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_constraint
            WHERE conrelid = 'public.organization_opportunity_associations'::regclass
              AND conname = 'association_qualification_consistency'
       )
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_trigger
            WHERE tgrelid = 'public.organization_opportunity_associations'::regclass
              AND tgname = 'prevent_manual_qualification_rewrite'
              AND NOT tgisinternal
       ) THEN
        RAISE EXCEPTION 'manual_qualification_postcondition_failed';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.organization_opportunity_associations
         WHERE qualification_method <> 'automated'
            OR manual_approval_reason IS NOT NULL
            OR manual_approved_by IS NOT NULL
            OR manual_approved_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'manual_qualification_existing_records_changed';
    END IF;
END;
$postcondition$;

COMMIT;
