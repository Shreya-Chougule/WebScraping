-- Durable deal, proposal, and negotiation mutations.
-- Candidate only: depends on 20261208_06_business_operations_persistence.sql.
-- These narrowly scoped SECURITY DEFINER routines are intended for the
-- service-role API adapter after separate schema review and authorization tests.
-- They do not enable routes, external proposal delivery, or database access
-- directly from anon/authenticated clients.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.organization_memberships') IS NULL
       OR to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regclass('public.opportunity_assignments') IS NULL
       OR to_regclass('public.business_deals') IS NULL
       OR to_regclass('public.business_proposals') IS NULL
       OR to_regclass('public.business_proposal_audit') IS NULL
       OR to_regclass('public.business_negotiations') IS NULL
       OR to_regclass('public.business_counteroffers') IS NULL THEN
        RAISE EXCEPTION 'Required deal/proposal persistence schema is missing';
    END IF;
    IF to_regprocedure('public.create_business_deal(uuid,uuid,uuid,uuid,text)') IS NOT NULL
       OR to_regprocedure('public.transition_business_deal_stage(uuid,uuid,uuid,text,text)') IS NOT NULL
       OR to_regprocedure('public.set_business_deal_hold(uuid,uuid,uuid,boolean,text,text)') IS NOT NULL
       OR to_regprocedure('public.reopen_business_deal(uuid,uuid,uuid,text,text,text)') IS NOT NULL
       OR to_regprocedure('public.add_business_deal_note(uuid,uuid,uuid,text,text)') IS NOT NULL
       OR to_regprocedure('public.create_business_proposal(uuid,uuid,uuid,text,jsonb,text)') IS NOT NULL
       OR to_regprocedure('public.transition_business_proposal(uuid,uuid,uuid,text,text,text)') IS NOT NULL
       OR to_regprocedure('public.create_business_negotiation(uuid,uuid,uuid,jsonb,text)') IS NOT NULL
       OR to_regprocedure('public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text)') IS NOT NULL THEN
        RAISE EXCEPTION 'Deal/proposal RPC name collision';
    END IF;
END;
$preflight$;

CREATE FUNCTION public.create_business_deal(
    p_organization_id uuid,
    p_actor_id uuid,
    p_opportunity_id uuid,
    p_contact_id uuid,
    p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    actor_role text;
    assignment_row public.opportunity_assignments;
    result_row public.business_deals;
    existing_row public.business_deals;
BEGIN
    IF p_organization_id IS NULL OR p_actor_id IS NULL OR p_opportunity_id IS NULL
       OR p_contact_id IS NULL OR length(btrim(coalesce(p_idempotency_key, ''))) = 0 THEN
        RAISE EXCEPTION 'deal_creation_arguments_required' USING ERRCODE = '22023';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(p_organization_id::text || ':' || p_idempotency_key, 0)
    );
    SELECT m.role INTO actor_role
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id
      AND m.status = 'active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin', 'employee') THEN
        RAISE EXCEPTION 'active_admin_or_employee_required' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO existing_row FROM public.business_deals AS d
    WHERE d.organization_id = p_organization_id AND d.idempotency_key = p_idempotency_key;
    IF FOUND THEN
        IF existing_row.opportunity_id <> p_opportunity_id
           OR existing_row.contact_id <> p_contact_id
           OR (actor_role <> 'admin' AND existing_row.owner_user_id <> p_actor_id) THEN
            RAISE EXCEPTION 'deal_idempotency_conflict' USING ERRCODE = '23505';
        END IF;
        RETURN existing_row;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM public.organization_opportunity_associations AS a
        WHERE a.organization_id = p_organization_id AND a.id = p_opportunity_id
          AND a.eligibility_status = 'eligible' AND a.qualifying_status = 'approved'
          AND a.workflow_status = 'open'
    ) THEN
        RAISE EXCEPTION 'approved_open_organization_opportunity_required' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.business_contacts AS c
        WHERE c.organization_id = p_organization_id AND c.id = p_contact_id
          AND c.opportunity_id = p_opportunity_id
    ) THEN
        RAISE EXCEPTION 'same_organization_opportunity_contact_required' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO assignment_row FROM public.opportunity_assignments AS a
    WHERE a.organization_id = p_organization_id AND a.opportunity_id = p_opportunity_id
      AND a.is_current AND a.status = 'active' AND a.assigned_to IS NOT NULL
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_responsible_assignment_required' USING ERRCODE = '23514';
    END IF;
    IF actor_role = 'employee' AND assignment_row.assigned_to <> p_actor_id THEN
        RAISE EXCEPTION 'assigned_employee_required' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.business_deals (
        organization_id, opportunity_id, contact_id, owner_user_id,
        stage, status, idempotency_key, data
    ) VALUES (
        p_organization_id, p_opportunity_id, p_contact_id, assignment_row.assigned_to,
        'NEW', 'open', p_idempotency_key, '{}'::jsonb
    ) RETURNING * INTO result_row;
    INSERT INTO public.business_deal_history (
        organization_id, deal_id, actor_id, action, after_state, idempotency_key
    ) VALUES (
        p_organization_id, result_row.id, p_actor_id, 'created',
        pg_catalog.to_jsonb(result_row), p_idempotency_key
    );
    INSERT INTO public.business_deal_activities (
        organization_id, deal_id, actor_id, activity_type, data
    ) VALUES (
        p_organization_id, result_row.id, p_actor_id, 'deal_created',
        pg_catalog.jsonb_build_object('opportunity_id', p_opportunity_id, 'owner_user_id', assignment_row.assigned_to)
    );
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.transition_business_deal_stage(
    p_organization_id uuid, p_deal_id uuid, p_actor_id uuid,
    p_target_stage text, p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    actor_role text;
    old_row public.business_deals;
    new_row public.business_deals;
    stages constant text[] := ARRAY['NEW','CONTACTED','INTERESTED','QUALIFIED','DISCOVERY','PROPOSAL_IN_PROGRESS','NEGOTIATION'];
    old_index integer;
    new_index integer;
    prior_action public.business_deal_history;
BEGIN
    IF length(btrim(coalesce(p_idempotency_key, ''))) = 0 THEN
        RAISE EXCEPTION 'deal_idempotency_key_required' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO old_row FROM public.business_deals AS d
    WHERE d.organization_id = p_organization_id AND d.id = p_deal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE = 'P0002'; END IF;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id AND m.status = 'active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role = 'employee' AND old_row.owner_user_id <> p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO prior_action FROM public.business_deal_history AS h
    WHERE h.organization_id = p_organization_id AND h.idempotency_key = p_idempotency_key;
    IF FOUND THEN
        IF prior_action.deal_id <> p_deal_id OR prior_action.actor_id <> p_actor_id
           OR prior_action.action <> 'stage_changed' THEN
            RAISE EXCEPTION 'deal_idempotency_conflict' USING ERRCODE = '23505';
        END IF;
        RETURN old_row;
    END IF;
    old_index := pg_catalog.array_position(stages, old_row.stage);
    new_index := pg_catalog.array_position(stages, p_target_stage);
    IF old_row.status <> 'open' OR old_index IS NULL OR new_index <> old_index + 1 THEN
        RAISE EXCEPTION 'invalid_deal_stage_transition' USING ERRCODE = '23514';
    END IF;
    UPDATE public.business_deals AS d SET stage = p_target_stage, updated_at = pg_catalog.now()
    WHERE d.organization_id = p_organization_id AND d.id = p_deal_id RETURNING * INTO new_row;
    INSERT INTO public.business_deal_history (
        organization_id, deal_id, actor_id, action, before_state, after_state, idempotency_key
    ) VALUES (p_organization_id, p_deal_id, p_actor_id, 'stage_changed',
        pg_catalog.to_jsonb(old_row), pg_catalog.to_jsonb(new_row), p_idempotency_key);
    INSERT INTO public.business_deal_activities (organization_id,deal_id,actor_id,activity_type,data)
    VALUES (p_organization_id,p_deal_id,p_actor_id,'stage_changed',
        pg_catalog.jsonb_build_object('from',old_row.stage,'to',new_row.stage));
    RETURN new_row;
END;
$function$;

CREATE FUNCTION public.set_business_deal_hold(
    p_organization_id uuid, p_deal_id uuid, p_actor_id uuid,
    p_hold boolean, p_reason text, p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE actor_role text; old_row public.business_deals; new_row public.business_deals;
        prior_action public.business_deal_history; restored_stage text;
BEGIN
    IF p_hold IS NULL OR length(btrim(coalesce(p_idempotency_key, ''))) = 0 THEN
        RAISE EXCEPTION 'hold_action_and_idempotency_key_required' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO old_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=p_deal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND old_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO prior_action FROM public.business_deal_history AS h
    WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF prior_action.deal_id<>p_deal_id OR prior_action.actor_id<>p_actor_id
           OR prior_action.action IS DISTINCT FROM (CASE WHEN p_hold THEN 'held' ELSE 'resumed' END) THEN
            RAISE EXCEPTION 'deal_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN old_row;
    END IF;
    IF p_hold THEN
        IF old_row.status<>'open' THEN RAISE EXCEPTION 'open_deal_required' USING ERRCODE='23514'; END IF;
        UPDATE public.business_deals AS d SET status='on_hold',stage='ON_HOLD',
          data=d.data || pg_catalog.jsonb_build_object('_pre_hold_stage',old_row.stage,'hold_reason',coalesce(p_reason,'')),
          updated_at=pg_catalog.now()
        WHERE d.organization_id=p_organization_id AND d.id=p_deal_id RETURNING * INTO new_row;
    ELSE
        restored_stage := old_row.data->>'_pre_hold_stage';
        IF old_row.status<>'on_hold' OR restored_stage NOT IN
          ('NEW','CONTACTED','INTERESTED','QUALIFIED','DISCOVERY','PROPOSAL_IN_PROGRESS','NEGOTIATION') THEN
            RAISE EXCEPTION 'held_deal_with_valid_previous_stage_required' USING ERRCODE='23514';
        END IF;
        UPDATE public.business_deals AS d SET status='open',stage=restored_stage,
          data=d.data - '_pre_hold_stage' - 'hold_reason',updated_at=pg_catalog.now()
        WHERE d.organization_id=p_organization_id AND d.id=p_deal_id RETURNING * INTO new_row;
    END IF;
    INSERT INTO public.business_deal_history(organization_id,deal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_deal_id,p_actor_id,CASE WHEN p_hold THEN 'held' ELSE 'resumed' END,
      pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key);
    INSERT INTO public.business_deal_activities(organization_id,deal_id,actor_id,activity_type,data)
    VALUES(p_organization_id,p_deal_id,p_actor_id,CASE WHEN p_hold THEN 'deal_held' ELSE 'deal_resumed' END,
      pg_catalog.jsonb_build_object('reason',coalesce(p_reason,'')));
    RETURN new_row;
END;
$function$;

CREATE FUNCTION public.reopen_business_deal(
    p_organization_id uuid, p_deal_id uuid, p_actor_id uuid,
    p_target_stage text, p_reason text, p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE actor_role text; old_row public.business_deals; new_row public.business_deals;
        prior_action public.business_deal_history;
BEGIN
    IF p_target_stage IS NULL OR p_target_stage NOT IN ('NEW','CONTACTED','INTERESTED','QUALIFIED','DISCOVERY','PROPOSAL_IN_PROGRESS','NEGOTIATION')
       OR length(btrim(coalesce(p_reason,'')))=0 OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'valid_reopen_stage_reason_and_key_required' USING ERRCODE='22023';
    END IF;
    SELECT * INTO old_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=p_deal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND old_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO prior_action FROM public.business_deal_history AS h
    WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF prior_action.deal_id<>p_deal_id OR prior_action.actor_id<>p_actor_id OR prior_action.action<>'reopened' THEN
            RAISE EXCEPTION 'deal_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN old_row;
    END IF;
    IF old_row.status NOT IN ('won','lost') THEN RAISE EXCEPTION 'closed_deal_required' USING ERRCODE='23514'; END IF;
    UPDATE public.business_deals AS d SET status='open',stage=p_target_stage,
      closure_reason=NULL,closed_by=NULL,closed_at=NULL,
      data=d.data || pg_catalog.jsonb_build_object('reopen_reason',p_reason),updated_at=pg_catalog.now()
    WHERE d.organization_id=p_organization_id AND d.id=p_deal_id RETURNING * INTO new_row;
    INSERT INTO public.business_deal_history(organization_id,deal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'reopened',pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key);
    INSERT INTO public.business_deal_activities(organization_id,deal_id,actor_id,activity_type,data)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'deal_reopened',pg_catalog.jsonb_build_object('reason',p_reason,'stage',p_target_stage));
    RETURN new_row;
END;
$function$;

CREATE FUNCTION public.add_business_deal_note(
    p_organization_id uuid,p_deal_id uuid,p_actor_id uuid,p_body text,p_idempotency_key text
) RETURNS public.business_deal_notes
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE actor_role text; deal_row public.business_deals; result_row public.business_deal_notes;
BEGIN
    IF length(btrim(coalesce(p_body,'')))=0 OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'note_and_idempotency_key_required' USING ERRCODE='22023';
    END IF;
    SELECT * INTO deal_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=p_deal_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    IF EXISTS(SELECT 1 FROM public.business_deal_history AS h
      WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key) THEN
        SELECT n.* INTO result_row FROM public.business_deal_notes AS n
        JOIN public.business_deal_history AS h ON h.organization_id=n.organization_id
        WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key
          AND h.deal_id=p_deal_id AND h.actor_id=p_actor_id AND h.action='note_added'
          AND n.organization_id=p_organization_id AND n.id=(h.after_state->>'id')::uuid
          AND n.deal_id=p_deal_id AND n.actor_id=p_actor_id AND n.body=p_body
        LIMIT 1;
        IF result_row.id IS NULL THEN RAISE EXCEPTION 'deal_idempotency_conflict' USING ERRCODE='23505'; END IF;
        RETURN result_row;
    END IF;
    INSERT INTO public.business_deal_notes(organization_id,deal_id,actor_id,body)
    VALUES(p_organization_id,p_deal_id,p_actor_id,p_body) RETURNING * INTO result_row;
    INSERT INTO public.business_deal_history(organization_id,deal_id,actor_id,action,after_state,idempotency_key)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'note_added',pg_catalog.to_jsonb(result_row),p_idempotency_key);
    INSERT INTO public.business_deal_activities(organization_id,deal_id,actor_id,activity_type,data)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'internal_note_added',pg_catalog.jsonb_build_object('note_id',result_row.id));
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.create_business_proposal(
    p_organization_id uuid,p_actor_id uuid,p_deal_id uuid,p_currency text,
    p_snapshot jsonb,p_idempotency_key text
) RETURNS public.business_proposals
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE actor_role text; deal_row public.business_deals; result_row public.business_proposals;
        existing_row public.business_proposals; snapshot_row public.business_proposal_versions;
BEGIN
    p_currency := pg_catalog.upper(pg_catalog.btrim(p_currency));
    IF p_currency IS NULL OR p_currency !~ '^[A-Z]{3}$'
       OR pg_catalog.jsonb_typeof(p_snapshot) IS DISTINCT FROM 'object'
       OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'valid_currency_snapshot_and_key_required' USING ERRCODE='22023';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(p_organization_id::text || ':' || p_idempotency_key, 0)
    );
    SELECT * INTO deal_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=p_deal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    IF deal_row.status NOT IN ('open','on_hold') THEN RAISE EXCEPTION 'open_deal_required' USING ERRCODE='23514'; END IF;
    SELECT * INTO existing_row FROM public.business_proposals AS p
    WHERE p.organization_id=p_organization_id AND p.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        SELECT * INTO snapshot_row FROM public.business_proposal_versions AS v
        WHERE v.organization_id=p_organization_id AND v.proposal_id=existing_row.id AND v.version=1;
        IF NOT FOUND OR existing_row.deal_id<>p_deal_id OR existing_row.created_by<>p_actor_id
           OR existing_row.currency<>p_currency OR snapshot_row.snapshot<>p_snapshot THEN
            RAISE EXCEPTION 'proposal_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN existing_row;
    END IF;
    IF EXISTS(SELECT 1 FROM public.business_proposals AS p
      WHERE p.organization_id=p_organization_id AND p.deal_id=p_deal_id
        AND p.status NOT IN ('REJECTED','WITHDRAWN','EXPIRED')) THEN
        RAISE EXCEPTION 'active_proposal_exists' USING ERRCODE='23505';
    END IF;
    INSERT INTO public.business_proposals(
      organization_id,deal_id,created_by,current_version,status,pricing_status,currency,idempotency_key,data
    ) VALUES(p_organization_id,p_deal_id,p_actor_id,1,'DRAFT','NOT_SUBMITTED',p_currency,p_idempotency_key,p_snapshot)
    RETURNING * INTO result_row;
    INSERT INTO public.business_proposal_versions(
      organization_id,proposal_id,version,snapshot,created_by,idempotency_key
    ) VALUES(p_organization_id,result_row.id,1,p_snapshot,p_actor_id,p_idempotency_key||':v1');
    INSERT INTO public.business_proposal_audit(
      organization_id,proposal_id,actor_id,action,after_state,idempotency_key
    ) VALUES(p_organization_id,result_row.id,p_actor_id,'created',pg_catalog.to_jsonb(result_row),p_idempotency_key||':created');
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.transition_business_proposal(
    p_organization_id uuid,p_proposal_id uuid,p_actor_id uuid,
    p_action text,p_reason text,p_idempotency_key text
) RETURNS public.business_proposals
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; deal_row public.business_deals;
        actor_role text; previous_state jsonb; result_row public.business_proposals;
        prior_action public.business_proposal_audit;
BEGIN
    p_action := pg_catalog.lower(pg_catalog.btrim(p_action));
    IF p_action IS NULL OR p_action NOT IN ('submit','approve','reject','ready','accept','withdraw')
       OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'unsupported_proposal_action_or_missing_key' USING ERRCODE='22023';
    END IF;
    SELECT * INTO proposal_row FROM public.business_proposals AS p
    WHERE p.organization_id=p_organization_id AND p.id=p_proposal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO deal_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=proposal_row.deal_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'proposal_deal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO prior_action FROM public.business_proposal_audit AS a
    WHERE a.organization_id=p_organization_id AND a.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF prior_action.proposal_id<>p_proposal_id OR prior_action.actor_id<>p_actor_id
           OR prior_action.action<>p_action THEN
            RAISE EXCEPTION 'proposal_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN proposal_row;
    END IF;
    previous_state := pg_catalog.to_jsonb(proposal_row);
    IF p_action='submit' THEN
        IF proposal_row.status<>'DRAFT' THEN RAISE EXCEPTION 'draft_proposal_required' USING ERRCODE='23514'; END IF;
        UPDATE public.business_proposals SET status='PENDING_APPROVAL',updated_at=pg_catalog.now()
        WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
    ELSIF p_action IN ('approve','reject') THEN
        IF actor_role<>'admin' THEN RAISE EXCEPTION 'admin_proposal_review_required' USING ERRCODE='42501'; END IF;
        IF proposal_row.created_by=p_actor_id THEN RAISE EXCEPTION 'proposal_self_approval_denied' USING ERRCODE='42501'; END IF;
        IF proposal_row.status<>'PENDING_APPROVAL' THEN RAISE EXCEPTION 'pending_proposal_review_required' USING ERRCODE='23514'; END IF;
        UPDATE public.business_proposals SET status=CASE WHEN p_action='approve' THEN 'APPROVED' ELSE 'REJECTED' END,
          updated_at=pg_catalog.now(),data=CASE WHEN p_reason IS NULL THEN data ELSE data||pg_catalog.jsonb_build_object('review_reason',p_reason) END
        WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
    ELSIF p_action='ready' THEN
        IF actor_role<>'admin' THEN RAISE EXCEPTION 'admin_proposal_readiness_required' USING ERRCODE='42501'; END IF;
        IF proposal_row.status<>'APPROVED' THEN RAISE EXCEPTION 'approved_proposal_required' USING ERRCODE='23514'; END IF;
        IF EXISTS(SELECT 1 FROM public.business_pricing_lines AS l
          WHERE l.organization_id=p_organization_id AND l.proposal_id=p_proposal_id AND l.version=proposal_row.current_version)
          AND proposal_row.pricing_status<>'APPROVED' THEN
            RAISE EXCEPTION 'approved_pricing_required' USING ERRCODE='42501';
        END IF;
        UPDATE public.business_proposals SET status='READY_FOR_CLIENT',updated_at=pg_catalog.now()
        WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
    ELSIF p_action='accept' THEN
        IF proposal_row.status NOT IN ('SHARED','APPROVED','READY_FOR_CLIENT') THEN
            RAISE EXCEPTION 'approved_ready_or_shared_proposal_required' USING ERRCODE='23514';
        END IF;
        -- Acceptance is recorded on the proposal only. It never closes the deal.
        UPDATE public.business_proposals SET status='ACCEPTED',updated_at=pg_catalog.now()
        WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
    ELSE
        IF proposal_row.status IN ('ACCEPTED','WITHDRAWN','EXPIRED') THEN
            RAISE EXCEPTION 'proposal_not_withdrawable' USING ERRCODE='23514';
        END IF;
        UPDATE public.business_proposals SET status='WITHDRAWN',updated_at=pg_catalog.now()
        WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
    END IF;
    INSERT INTO public.business_proposal_audit(
      organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key
    ) VALUES(p_organization_id,p_proposal_id,p_actor_id,p_action,previous_state,pg_catalog.to_jsonb(result_row),p_idempotency_key);
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.create_business_negotiation(
    p_organization_id uuid,p_proposal_id uuid,p_actor_id uuid,p_data jsonb,p_idempotency_key text
) RETURNS public.business_negotiations
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; deal_row public.business_deals;
        actor_role text; result_row public.business_negotiations; existing_row public.business_negotiations;
BEGIN
    IF pg_catalog.jsonb_typeof(p_data) IS DISTINCT FROM 'object' OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'negotiation_data_and_key_required' USING ERRCODE='22023';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(p_organization_id::text || ':' || p_idempotency_key, 0)
    );
    SELECT * INTO proposal_row FROM public.business_proposals AS p
    WHERE p.organization_id=p_organization_id AND p.id=p_proposal_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO deal_row FROM public.business_deals AS d WHERE d.organization_id=p_organization_id AND d.id=proposal_row.deal_id;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO existing_row FROM public.business_negotiations AS n
    WHERE n.organization_id=p_organization_id AND n.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF existing_row.proposal_id<>p_proposal_id OR existing_row.created_by<>p_actor_id
           OR (existing_row.data - 'proposal_version')<>p_data THEN
            RAISE EXCEPTION 'negotiation_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN existing_row;
    END IF;
    IF proposal_row.status NOT IN ('APPROVED','READY_FOR_CLIENT','SHARED') THEN
        RAISE EXCEPTION 'approved_proposal_required_for_negotiation' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.business_negotiations(
      organization_id,proposal_id,created_by,status,data,idempotency_key
    ) VALUES(p_organization_id,p_proposal_id,p_actor_id,'OPEN',
      p_data||pg_catalog.jsonb_build_object('proposal_version',proposal_row.current_version),p_idempotency_key)
    RETURNING * INTO result_row;
    INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,after_state,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p_actor_id,'negotiation_created',pg_catalog.to_jsonb(result_row),p_idempotency_key||':audit');
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.create_business_counteroffer(
    p_organization_id uuid,p_negotiation_id uuid,p_actor_id uuid,p_data jsonb,p_idempotency_key text
) RETURNS public.business_counteroffers
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE negotiation_row public.business_negotiations; proposal_row public.business_proposals;
        deal_row public.business_deals; actor_role text; result_row public.business_counteroffers;
        existing_row public.business_counteroffers;
BEGIN
    IF pg_catalog.jsonb_typeof(p_data) IS DISTINCT FROM 'object' OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
        RAISE EXCEPTION 'counteroffer_data_and_key_required' USING ERRCODE='22023';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(p_organization_id::text || ':' || p_idempotency_key, 0)
    );
    SELECT * INTO negotiation_row FROM public.business_negotiations AS n
    WHERE n.organization_id=p_organization_id AND n.id=p_negotiation_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'negotiation_not_found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO proposal_row FROM public.business_proposals AS p
    WHERE p.organization_id=p_organization_id AND p.id=negotiation_row.proposal_id FOR UPDATE;
    SELECT * INTO deal_row FROM public.business_deals AS d
    WHERE d.organization_id=p_organization_id AND d.id=proposal_row.deal_id;
    SELECT m.role INTO actor_role FROM public.organization_memberships AS m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
    IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
       OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
        RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO existing_row FROM public.business_counteroffers AS c
    WHERE c.organization_id=p_organization_id AND c.idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF existing_row.negotiation_id<>p_negotiation_id OR existing_row.created_by<>p_actor_id OR existing_row.data<>p_data THEN
            RAISE EXCEPTION 'counteroffer_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN existing_row;
    END IF;
    IF negotiation_row.status IN ('AGREED','REJECTED','CLOSED') THEN
        RAISE EXCEPTION 'active_negotiation_required' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.business_counteroffers(
      organization_id,negotiation_id,created_by,status,data,idempotency_key
    ) VALUES(p_organization_id,p_negotiation_id,p_actor_id,'PENDING_REVIEW',p_data,p_idempotency_key)
    RETURNING * INTO result_row;
    UPDATE public.business_negotiations AS n SET status='COUNTEROFFER_SUBMITTED',updated_at=pg_catalog.now()
    WHERE n.organization_id=p_organization_id AND n.id=p_negotiation_id;
    INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,after_state,idempotency_key)
    VALUES(p_organization_id,proposal_row.id,p_actor_id,'counteroffer_created',pg_catalog.to_jsonb(result_row),p_idempotency_key||':audit');
    RETURN result_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_business_deal(uuid,uuid,uuid,uuid,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.transition_business_deal_stage(uuid,uuid,uuid,text,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.set_business_deal_hold(uuid,uuid,uuid,boolean,text,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.reopen_business_deal(uuid,uuid,uuid,text,text,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.add_business_deal_note(uuid,uuid,uuid,text,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.create_business_proposal(uuid,uuid,uuid,text,jsonb,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.transition_business_proposal(uuid,uuid,uuid,text,text,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.create_business_negotiation(uuid,uuid,uuid,jsonb,text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.create_business_deal(uuid,uuid,uuid,uuid,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.transition_business_deal_stage(uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.set_business_deal_hold(uuid,uuid,uuid,boolean,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.reopen_business_deal(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.add_business_deal_note(uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_proposal(uuid,uuid,uuid,text,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.transition_business_proposal(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_negotiation(uuid,uuid,uuid,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_counteroffer(uuid,uuid,uuid,jsonb,text) TO service_role;

COMMIT;
