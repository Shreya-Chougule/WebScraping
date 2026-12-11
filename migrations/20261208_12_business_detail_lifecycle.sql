-- Fill reviewed persistence gaps for deal/proposal edits, ownership audit,
-- proposal sharing/expiry and negotiation/counteroffer history.
-- Candidate only. Every routine is service-role-only and repeats tenant,
-- active-membership, ownership, version and capability checks.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.business_deal_history') IS NULL
     OR to_regclass('public.business_proposal_audit') IS NULL
     OR to_regclass('public.business_counteroffers') IS NULL
     OR to_regclass('public.business_negotiations') IS NULL
     OR to_regclass('public.organization_member_capabilities') IS NULL THEN
    RAISE EXCEPTION 'Business detail lifecycle dependencies are missing';
  END IF;
  IF to_regprocedure('public.update_business_deal_details(uuid,uuid,uuid,jsonb,text)') IS NOT NULL
     OR to_regprocedure('public.reassign_business_deal_owner(uuid,uuid,uuid,uuid,text,text)') IS NOT NULL
     OR to_regprocedure('public.update_business_proposal_details(uuid,uuid,uuid,integer,jsonb,text,text)') IS NOT NULL
     OR to_regprocedure('public.revise_business_proposal(uuid,uuid,uuid,integer,jsonb,text,text)') IS NOT NULL
     OR to_regprocedure('public.record_business_proposal_share(uuid,uuid,uuid,text,text)') IS NOT NULL
     OR to_regprocedure('public.expire_business_proposal(uuid,uuid,uuid,text,text)') IS NOT NULL
     OR to_regprocedure('public.update_business_negotiation(uuid,uuid,uuid,jsonb,text)') IS NOT NULL
     OR to_regprocedure('public.decide_business_counteroffer(uuid,uuid,uuid,text,text,text)') IS NOT NULL
     OR to_regprocedure('public.revise_business_counteroffer(uuid,uuid,uuid,jsonb,text,text)') IS NOT NULL THEN
    RAISE EXCEPTION 'Business detail lifecycle RPC name collision';
  END IF;
END;
$preflight$;

-- Serialize pricing approval requests by organization and idempotency key.
-- Without this lock, two simultaneous calls can both miss the initial lookup;
-- the loser then receives a unique-constraint error instead of an idempotent
-- replay. CREATE OR REPLACE preserves the service_role-only ACL from migration 06.
CREATE OR REPLACE FUNCTION public.request_business_pricing_approval(
  p_organization_id uuid,p_proposal_id uuid,p_actor_id uuid,
  p_reason text,p_idempotency_key text
) RETURNS public.business_pricing_approvals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; result_row public.business_pricing_approvals;
BEGIN
  IF length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'pricing_idempotency_key_required' USING ERRCODE='22023';
  END IF;
  PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
    p_organization_id::text||':pricing-approval:'||p_idempotency_key,0));
  SELECT * INTO result_row FROM public.business_pricing_approvals
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF result_row.proposal_id<>p_proposal_id OR result_row.requested_by<>p_actor_id THEN
      RAISE EXCEPTION 'pricing_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN result_row;
  END IF;
  SELECT * INTO proposal_row FROM public.business_proposals
    WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
  IF NOT EXISTS (
    SELECT 1 FROM public.organization_memberships m
    JOIN public.business_deals d ON d.organization_id=m.organization_id AND d.id=proposal_row.deal_id
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
      AND (m.role='admin' OR d.owner_user_id=p_actor_id)
  ) THEN RAISE EXCEPTION 'proposal_owner_or_admin_required' USING ERRCODE='42501'; END IF;
  IF proposal_row.current_version<1 OR proposal_row.status IN ('ACCEPTED','REJECTED','WITHDRAWN','EXPIRED') THEN
    RAISE EXCEPTION 'proposal_not_reviewable' USING ERRCODE='23514';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.business_proposal_versions v
      WHERE v.organization_id=p_organization_id AND v.proposal_id=p_proposal_id
        AND v.version=proposal_row.current_version) THEN
    RAISE EXCEPTION 'proposal_version_required' USING ERRCODE='23514';
  END IF;
  INSERT INTO public.business_pricing_approvals(
    organization_id,proposal_id,version,requested_by,decision,reason,idempotency_key
  ) VALUES(p_organization_id,p_proposal_id,proposal_row.current_version,p_actor_id,
    'pending',p_reason,p_idempotency_key) RETURNING * INTO result_row;
  UPDATE public.business_proposals SET pricing_status='PENDING_APPROVAL',updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_proposal_id;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p_actor_id,'pricing_requested',pg_catalog.to_jsonb(proposal_row),
      pg_catalog.to_jsonb(result_row),p_idempotency_key);
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.update_business_deal_details(
  p_organization_id uuid, p_actor_id uuid, p_deal_id uuid,
  p_data jsonb, p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE old_row public.business_deals; new_row public.business_deals; actor_role text;
        prior public.business_deal_history;
BEGIN
  IF jsonb_typeof(p_data) IS DISTINCT FROM 'object'
     OR p_data - ARRAY['title','description','expected_close_at','next_action','next_action_due_at','internal_notes'] <> '{}'::jsonb
     OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'invalid_deal_update' USING ERRCODE='22023';
  END IF;
  SELECT * INTO old_row FROM public.business_deals
    WHERE organization_id=p_organization_id AND id=p_deal_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
  SELECT role INTO actor_role FROM public.organization_memberships
    WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
     OR (actor_role='employee' AND old_row.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO prior FROM public.business_deal_history
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.deal_id<>p_deal_id OR prior.actor_id<>p_actor_id OR prior.action<>'details_updated'
       OR prior.after_state->'changes'<>p_data THEN
      RAISE EXCEPTION 'deal_update_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN old_row;
  END IF;
  IF old_row.status NOT IN ('open','on_hold') THEN
    RAISE EXCEPTION 'open_deal_required_for_edit' USING ERRCODE='23514';
  END IF;
  UPDATE public.business_deals SET data=data||p_data, updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_deal_id RETURNING * INTO new_row;
  INSERT INTO public.business_deal_history(organization_id,deal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'details_updated',to_jsonb(old_row),
      jsonb_build_object('deal',to_jsonb(new_row),'changes',p_data),p_idempotency_key);
  INSERT INTO public.business_deal_activities(organization_id,deal_id,actor_id,activity_type,data)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'deal_updated',p_data);
  RETURN new_row;
END;
$function$;

CREATE FUNCTION public.reassign_business_deal_owner(
  p_organization_id uuid, p_actor_id uuid, p_deal_id uuid,
  p_new_owner_id uuid, p_reason text, p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE old_row public.business_deals; new_row public.business_deals; actor_role text;
        prior public.business_deal_history;
BEGIN
  IF p_new_owner_id IS NULL OR length(btrim(coalesce(p_reason,'')))=0
     OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'deal_owner_reason_and_key_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO old_row FROM public.business_deals
    WHERE organization_id=p_organization_id AND id=p_deal_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'deal_not_found' USING ERRCODE='P0002'; END IF;
  SELECT role INTO actor_role FROM public.organization_memberships
    WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF actor_role IS DISTINCT FROM 'admin' THEN
    RAISE EXCEPTION 'active_admin_required_for_deal_reassignment' USING ERRCODE='42501';
  END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organization_memberships
      WHERE organization_id=p_organization_id AND user_id=p_new_owner_id
        AND status='active' AND role='employee')
     OR NOT EXISTS(SELECT 1 FROM public.opportunity_assignments
      WHERE organization_id=p_organization_id AND opportunity_id=old_row.opportunity_id
        AND assigned_to=p_new_owner_id AND is_current AND status='active') THEN
    RAISE EXCEPTION 'new_owner_must_be_active_assignee' USING ERRCODE='42501';
  END IF;
  SELECT * INTO prior FROM public.business_deal_history
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.deal_id<>p_deal_id OR prior.actor_id<>p_actor_id
       OR prior.action<>'owner_reassigned'
       OR prior.after_state->>'owner_user_id'<>p_new_owner_id::text THEN
      RAISE EXCEPTION 'deal_reassignment_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN old_row;
  END IF;
  UPDATE public.business_deals SET owner_user_id=p_new_owner_id,updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_deal_id RETURNING * INTO new_row;
  INSERT INTO public.business_deal_history(organization_id,deal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'owner_reassigned',to_jsonb(old_row),
      to_jsonb(new_row)||jsonb_build_object('_reason',p_reason),p_idempotency_key);
  INSERT INTO public.business_deal_activities(organization_id,deal_id,actor_id,activity_type,data)
    VALUES(p_organization_id,p_deal_id,p_actor_id,'owner_reassigned',
      jsonb_build_object('from_owner_user_id',old_row.owner_user_id,'to_owner_user_id',p_new_owner_id,'reason',p_reason));
  RETURN new_row;
END;
$function$;

CREATE FUNCTION public.update_business_proposal_details(
  p_organization_id uuid, p_actor_id uuid, p_proposal_id uuid,
  p_expected_version integer, p_data jsonb, p_currency text, p_idempotency_key text
) RETURNS public.business_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; deal_row public.business_deals;
        actor_role text; result_row public.business_proposals; snapshot_row public.business_proposal_versions;
        prior public.business_proposal_audit;
BEGIN
  p_currency:=upper(btrim(p_currency));
  IF jsonb_typeof(p_data) IS DISTINCT FROM 'object'
     OR p_currency !~ '^[A-Z]{3}$' OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'valid_proposal_update_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO proposal_row FROM public.business_proposals
    WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
  IF NOT FOUND OR proposal_row.current_version<>p_expected_version OR proposal_row.status<>'DRAFT' THEN
    RAISE EXCEPTION 'current_draft_version_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO deal_row FROM public.business_deals
    WHERE organization_id=p_organization_id AND id=proposal_row.deal_id;
  SELECT role INTO actor_role FROM public.organization_memberships
    WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
     OR (actor_role='employee' AND deal_row.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO prior FROM public.business_proposal_audit
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.proposal_id<>p_proposal_id OR prior.actor_id<>p_actor_id
       OR prior.action<>'details_updated' OR prior.after_state->'changes'<>p_data THEN
      RAISE EXCEPTION 'proposal_update_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    SELECT p.* INTO result_row FROM public.business_proposals p
      WHERE p.organization_id=p_organization_id AND p.id=p_proposal_id;
    RETURN result_row;
  END IF;
  UPDATE public.business_proposals SET data=data||p_data,currency=p_currency,
      updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
  UPDATE public.business_proposal_versions SET snapshot=result_row.data
    WHERE organization_id=p_organization_id AND proposal_id=p_proposal_id AND version=p_expected_version
    RETURNING * INTO snapshot_row;
  IF NOT FOUND THEN RAISE EXCEPTION 'current_proposal_snapshot_missing' USING ERRCODE='23514'; END IF;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p_actor_id,'details_updated',to_jsonb(proposal_row),
      jsonb_build_object('proposal',to_jsonb(result_row),'changes',p_data),p_idempotency_key);
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.revise_business_proposal(
  p_organization_id uuid,p_actor_id uuid,p_proposal_id uuid,p_expected_version integer,
  p_snapshot jsonb,p_currency text,p_idempotency_key text
) RETURNS public.business_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE p public.business_proposals; d public.business_deals; role_name text;
        result_row public.business_proposals; version_row public.business_proposal_versions;
BEGIN
  p_currency:=upper(btrim(p_currency));
  IF jsonb_typeof(p_snapshot) IS DISTINCT FROM 'object' OR p_currency !~ '^[A-Z]{3}$'
     OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'valid_proposal_revision_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO p FROM public.business_proposals WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
  IF NOT FOUND OR p.current_version<>p_expected_version THEN RAISE EXCEPTION 'proposal_version_conflict' USING ERRCODE='40001'; END IF;
  SELECT * INTO d FROM public.business_deals WHERE organization_id=p_organization_id AND id=p.deal_id;
  SELECT role INTO role_name FROM public.organization_memberships WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF role_name IS NULL OR role_name NOT IN ('admin','employee') OR (role_name='employee' AND d.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  IF p.status IN ('ACCEPTED','REJECTED','WITHDRAWN','EXPIRED') THEN RAISE EXCEPTION 'terminal_proposal_immutable' USING ERRCODE='23514'; END IF;
  SELECT * INTO version_row FROM public.business_proposal_versions WHERE organization_id=p_organization_id
    AND proposal_id=p_proposal_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF version_row.created_by<>p_actor_id OR version_row.snapshot<>p_snapshot THEN
      RAISE EXCEPTION 'proposal_revision_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    SELECT * INTO result_row FROM public.business_proposals WHERE organization_id=p_organization_id AND id=p_proposal_id;
    RETURN result_row;
  END IF;
  INSERT INTO public.business_proposal_versions(organization_id,proposal_id,version,snapshot,created_by,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p.current_version+1,p_snapshot,p_actor_id,p_idempotency_key)
    RETURNING * INTO version_row;
  UPDATE public.business_proposals SET current_version=version_row.version,status='DRAFT',
    pricing_status='NOT_SUBMITTED',currency=p_currency,data=p_snapshot,updated_at=now()
    WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p_actor_id,'version_created',to_jsonb(p),to_jsonb(version_row),p_idempotency_key||':audit');
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.record_business_proposal_share(
  p_organization_id uuid,p_actor_id uuid,p_proposal_id uuid,p_reason text,p_idempotency_key text
) RETURNS public.business_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE p public.business_proposals; d public.business_deals; role_name text; result_row public.business_proposals;
        prior public.business_proposal_audit;
BEGIN
  SELECT * INTO p FROM public.business_proposals WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO d FROM public.business_deals WHERE organization_id=p_organization_id AND id=p.deal_id;
  SELECT role INTO role_name FROM public.organization_memberships WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF role_name IS NULL OR role_name NOT IN ('admin','employee') OR (role_name='employee' AND d.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  IF length(btrim(coalesce(p_idempotency_key,'')))=0 THEN RAISE EXCEPTION 'proposal_share_key_required' USING ERRCODE='22023'; END IF;
  SELECT * INTO prior FROM public.business_proposal_audit
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.proposal_id<>p_proposal_id OR prior.actor_id<>p_actor_id OR prior.action<>'shared' THEN
      RAISE EXCEPTION 'proposal_share_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    SELECT * INTO result_row FROM public.business_proposals WHERE organization_id=p_organization_id AND id=p_proposal_id;
    RETURN result_row;
  END IF;
  IF p.status NOT IN ('APPROVED','READY_FOR_CLIENT') OR
     coalesce((p.data->>'valid_until')::timestamptz,now()+interval '1 second')<=now() OR
     (EXISTS(SELECT 1 FROM public.business_pricing_lines WHERE organization_id=p_organization_id
       AND proposal_id=p_proposal_id AND version=p.current_version) AND p.pricing_status<>'APPROVED') THEN
    RAISE EXCEPTION 'approved_proposal_and_pricing_required' USING ERRCODE='23514';
  END IF;
  UPDATE public.business_proposals SET status='SHARED',data=data||jsonb_build_object('shared_at',now()),updated_at=now()
    WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p_actor_id,'shared',to_jsonb(p),
      jsonb_build_object('proposal',to_jsonb(result_row),'reason',p_reason),p_idempotency_key);
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.expire_business_proposal(
  p_organization_id uuid,p_actor_id uuid,p_proposal_id uuid,p_reason text,p_idempotency_key text
) RETURNS public.business_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE p public.business_proposals; d public.business_deals; role_name text; result_row public.business_proposals;
        prior public.business_proposal_audit;
BEGIN
  SELECT * INTO p FROM public.business_proposals WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'proposal_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO d FROM public.business_deals WHERE organization_id=p_organization_id AND id=p.deal_id;
  SELECT role INTO role_name FROM public.organization_memberships WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF role_name IS NULL OR role_name NOT IN ('admin','employee') OR (role_name='employee' AND d.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  IF length(btrim(coalesce(p_idempotency_key,'')))=0 THEN RAISE EXCEPTION 'proposal_expiry_key_required' USING ERRCODE='22023'; END IF;
  SELECT * INTO prior FROM public.business_proposal_audit
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.proposal_id<>p_proposal_id OR prior.actor_id<>p_actor_id OR prior.action<>'expired' THEN
      RAISE EXCEPTION 'proposal_expiry_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    SELECT * INTO result_row FROM public.business_proposals WHERE organization_id=p_organization_id AND id=p_proposal_id;
    RETURN result_row;
  END IF;
  IF coalesce((p.data->>'valid_until')::timestamptz,now()+interval '1 second')>now()
     OR p.status IN ('ACCEPTED','REJECTED','WITHDRAWN','EXPIRED') THEN
    RAISE EXCEPTION 'proposal_not_expired' USING ERRCODE='23514';
  END IF;
  UPDATE public.business_proposals SET status='EXPIRED',data=data||jsonb_build_object('expired_at',now()),updated_at=now()
    WHERE organization_id=p_organization_id AND id=p_proposal_id RETURNING * INTO result_row;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_proposal_id,p_actor_id,'expired',to_jsonb(p),
      jsonb_build_object('proposal',to_jsonb(result_row),'reason',p_reason),p_idempotency_key);
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.update_business_negotiation(
  p_organization_id uuid,p_actor_id uuid,p_negotiation_id uuid,p_data jsonb,p_idempotency_key text
) RETURNS public.business_negotiations
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE n public.business_negotiations; p public.business_proposals; d public.business_deals;
        role_name text; result_row public.business_negotiations; prior public.business_proposal_audit;
BEGIN
  IF jsonb_typeof(p_data) IS DISTINCT FROM 'object' OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'negotiation_data_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO n FROM public.business_negotiations WHERE organization_id=p_organization_id AND id=p_negotiation_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'negotiation_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO p FROM public.business_proposals WHERE organization_id=p_organization_id AND id=n.proposal_id;
  SELECT * INTO d FROM public.business_deals WHERE organization_id=p_organization_id AND id=p.deal_id;
  SELECT role INTO role_name FROM public.organization_memberships WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF role_name IS NULL OR role_name NOT IN ('admin','employee') OR (role_name='employee' AND d.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO prior FROM public.business_proposal_audit
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.proposal_id<>n.proposal_id OR prior.actor_id<>p_actor_id
       OR prior.action<>'negotiation_updated' OR prior.after_state->'changes'<>p_data THEN
      RAISE EXCEPTION 'negotiation_update_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    SELECT * INTO result_row FROM public.business_negotiations
      WHERE organization_id=p_organization_id AND id=p_negotiation_id;
    RETURN result_row;
  END IF;
  IF n.status IN ('AGREED','REJECTED','CLOSED') THEN RAISE EXCEPTION 'active_negotiation_required' USING ERRCODE='23514'; END IF;
  UPDATE public.business_negotiations SET data=data||p_data,updated_at=now()
    WHERE organization_id=p_organization_id AND id=p_negotiation_id RETURNING * INTO result_row;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,n.proposal_id,p_actor_id,'negotiation_updated',to_jsonb(n),
      jsonb_build_object('negotiation',to_jsonb(result_row),'changes',p_data),p_idempotency_key);
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.decide_business_counteroffer(
  p_organization_id uuid,p_actor_id uuid,p_counteroffer_id uuid,p_action text,p_reason text,p_idempotency_key text
) RETURNS public.business_counteroffers
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE c public.business_counteroffers; n public.business_negotiations; p public.business_proposals;
        d public.business_deals; reviewer boolean; result_row public.business_counteroffers;
        prior public.business_proposal_audit; member_active boolean;
BEGIN
  IF p_action NOT IN ('accepted','rejected') OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'valid_counteroffer_decision_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO c FROM public.business_counteroffers WHERE organization_id=p_organization_id AND id=p_counteroffer_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'counteroffer_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO n FROM public.business_negotiations WHERE organization_id=p_organization_id AND id=c.negotiation_id FOR UPDATE;
  SELECT * INTO p FROM public.business_proposals WHERE organization_id=p_organization_id AND id=n.proposal_id;
  SELECT * INTO d FROM public.business_deals WHERE organization_id=p_organization_id AND id=p.deal_id;
  SELECT EXISTS(SELECT 1 FROM public.organization_memberships
    WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active') INTO member_active;
  SELECT EXISTS(SELECT 1 FROM public.organization_memberships m JOIN public.organization_member_capabilities cap
    ON cap.organization_id=m.organization_id AND cap.user_id=m.user_id
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
      AND cap.capability='pricing_approval_review') AND c.created_by<>p_actor_id INTO reviewer;
  IF NOT member_active OR NOT reviewer THEN RAISE EXCEPTION 'authorized_independent_pricing_reviewer_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO prior FROM public.business_proposal_audit
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.proposal_id<>p.id OR prior.actor_id<>p_actor_id
       OR prior.action<>'counteroffer_'||p_action
       OR prior.after_state->>'id'<>p_counteroffer_id::text
       OR prior.after_state->>'status'<>upper(p_action) THEN
      RAISE EXCEPTION 'counteroffer_decision_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    SELECT * INTO result_row FROM public.business_counteroffers
      WHERE organization_id=p_organization_id AND id=p_counteroffer_id;
    RETURN result_row;
  END IF;
  IF c.status<>'PENDING_REVIEW' THEN RAISE EXCEPTION 'pending_counteroffer_required' USING ERRCODE='23514'; END IF;
  UPDATE public.business_counteroffers SET status=upper(p_action),
    data=data||jsonb_build_object('decision_maker',p_actor_id,'decision_at',now(),'review_comments',p_reason)
    WHERE organization_id=p_organization_id AND id=p_counteroffer_id RETURNING * INTO result_row;
  UPDATE public.business_negotiations SET status=CASE WHEN p_action='accepted' THEN 'AGREED' ELSE 'REJECTED' END,updated_at=now()
    WHERE organization_id=p_organization_id AND id=n.id;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p.id,p_actor_id,'counteroffer_'||p_action,to_jsonb(c),to_jsonb(result_row),p_idempotency_key);
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.revise_business_counteroffer(
  p_organization_id uuid,p_actor_id uuid,p_counteroffer_id uuid,p_data jsonb,p_idempotency_key text,p_reason text
) RETURNS public.business_counteroffers
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE c public.business_counteroffers; n public.business_negotiations; p public.business_proposals;
        d public.business_deals; role_name text; result_row public.business_counteroffers;
        existing_row public.business_counteroffers;
BEGIN
  SELECT * INTO c FROM public.business_counteroffers WHERE organization_id=p_organization_id AND id=p_counteroffer_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'counteroffer_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO n FROM public.business_negotiations WHERE organization_id=p_organization_id AND id=c.negotiation_id FOR UPDATE;
  SELECT * INTO p FROM public.business_proposals WHERE organization_id=p_organization_id AND id=n.proposal_id;
  SELECT * INTO d FROM public.business_deals WHERE organization_id=p_organization_id AND id=p.deal_id;
  SELECT role INTO role_name FROM public.organization_memberships WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF role_name IS NULL OR role_name NOT IN ('admin','employee') OR (role_name='employee' AND d.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'deal_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  IF c.status IN ('ACCEPTED','WITHDRAWN') OR jsonb_typeof(p_data) IS DISTINCT FROM 'object'
     OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'revisable_counteroffer_required' USING ERRCODE='23514';
  END IF;
  SELECT * INTO existing_row FROM public.business_counteroffers
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF existing_row.negotiation_id<>n.id OR existing_row.created_by<>p_actor_id
       OR existing_row.status<>'PENDING_REVIEW' OR existing_row.data<>p_data||
         jsonb_build_object('predecessor_id',c.id,'revision_reason',p_reason) THEN
      RAISE EXCEPTION 'counteroffer_revision_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    result_row := existing_row;
    RETURN result_row;
  END IF;
  UPDATE public.business_counteroffers SET status='REVISED'
    WHERE organization_id=p_organization_id AND id=p_counteroffer_id;
  INSERT INTO public.business_counteroffers(organization_id,negotiation_id,created_by,status,data,idempotency_key)
    VALUES(p_organization_id,n.id,p_actor_id,'PENDING_REVIEW',p_data||jsonb_build_object('predecessor_id',c.id,'revision_reason',p_reason),p_idempotency_key)
    RETURNING * INTO result_row;
  UPDATE public.business_negotiations SET status='COUNTEROFFER_SUBMITTED',updated_at=now()
    WHERE organization_id=p_organization_id AND id=n.id;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p.id,p_actor_id,'counteroffer_revised',to_jsonb(c),to_jsonb(result_row),p_idempotency_key||':audit');
  RETURN result_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.update_business_deal_details(uuid,uuid,uuid,jsonb,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.reassign_business_deal_owner(uuid,uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.update_business_proposal_details(uuid,uuid,uuid,integer,jsonb,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.revise_business_proposal(uuid,uuid,uuid,integer,jsonb,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.record_business_proposal_share(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.expire_business_proposal(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.update_business_negotiation(uuid,uuid,uuid,jsonb,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.decide_business_counteroffer(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.revise_business_counteroffer(uuid,uuid,uuid,jsonb,text,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.update_business_deal_details(uuid,uuid,uuid,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.reassign_business_deal_owner(uuid,uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.update_business_proposal_details(uuid,uuid,uuid,integer,jsonb,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.revise_business_proposal(uuid,uuid,uuid,integer,jsonb,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.record_business_proposal_share(uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.expire_business_proposal(uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.update_business_negotiation(uuid,uuid,uuid,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.decide_business_counteroffer(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.revise_business_counteroffer(uuid,uuid,uuid,jsonb,text,text) TO service_role;
COMMIT;
