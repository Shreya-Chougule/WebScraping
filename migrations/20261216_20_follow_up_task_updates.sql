-- Batch D only: atomic edits to pending, unapproved manual follow-up tasks.
-- Local candidate migration; do not run against hosted Supabase without owner approval.
-- Depends on 20261208_10_followups_persistence.sql and 20261216_19_reminder_resolution.sql.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.business_follow_ups') IS NULL
     OR to_regclass('public.business_follow_up_history') IS NULL
     OR to_regclass('public.business_conversations') IS NULL
     OR to_regclass('public.business_contacts') IS NULL
     OR to_regclass('public.organization_opportunity_associations') IS NULL
     OR to_regprocedure('public.update_business_follow_up_task(uuid,uuid,uuid,timestamptz,timestamptz,jsonb,text)') IS NOT NULL THEN
    RAISE EXCEPTION 'Follow-up update dependencies or target collision detected';
  END IF;
END;
$preflight$;

ALTER TABLE public.business_follow_up_history
  DROP CONSTRAINT business_follow_up_history_action_check;
ALTER TABLE public.business_follow_up_history
  ADD CONSTRAINT business_follow_up_history_action_check
  CHECK (action IN ('created','approved','claimed','sent','failed','cancelled','skipped','updated'));

CREATE FUNCTION public.update_business_follow_up_task(
  p_organization_id uuid,
  p_actor_id uuid,
  p_follow_up_id uuid,
  p_expected_updated_at timestamptz,
  p_due_at timestamptz,
  p_data_patch jsonb,
  p_idempotency_key text
) RETURNS public.business_follow_ups
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE old_row public.business_follow_ups;
        new_row public.business_follow_ups;
        association_row public.organization_opportunity_associations;
        conversation_row public.business_conversations;
        contact_row public.business_contacts;
        prior_event public.business_follow_up_history;
        request_payload jsonb;
BEGIN
  IF p_follow_up_id IS NULL OR p_expected_updated_at IS NULL
     OR p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0
     OR pg_catalog.jsonb_typeof(coalesce(p_data_patch,'{}'::jsonb))<>'object'
     OR p_data_patch='{}'::jsonb
     OR EXISTS(SELECT 1 FROM pg_catalog.jsonb_object_keys(coalesce(p_data_patch,'{}'::jsonb)) AS keys(key)
       WHERE key NOT IN ('stage','max_retries','subject','body','template_id'))
     OR (p_data_patch ? 'stage' AND (pg_catalog.jsonb_typeof(p_data_patch->'stage')<>'number'
       OR (p_data_patch->>'stage') !~ '^[1-9][0-9]{0,2}$' OR (p_data_patch->>'stage')::integer NOT BETWEEN 1 AND 100))
     OR (p_data_patch ? 'max_retries' AND (pg_catalog.jsonb_typeof(p_data_patch->'max_retries')<>'number'
       OR (p_data_patch->>'max_retries') !~ '^(0|[1-9][0-9]?)$' OR (p_data_patch->>'max_retries')::integer NOT BETWEEN 0 AND 20))
     OR (p_due_at IS NOT NULL AND p_due_at<=pg_catalog.now())
     OR length(coalesce(p_data_patch->>'subject',''))>300
     OR length(coalesce(p_data_patch->>'body',''))>12000 THEN
    RAISE EXCEPTION 'follow_up_update_inputs_invalid' USING ERRCODE='22023';
  END IF;

  SELECT * INTO old_row FROM public.business_follow_ups
   WHERE organization_id=p_organization_id AND id=p_follow_up_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'follow_up_not_found' USING ERRCODE='P0002'; END IF;
  IF NOT public._can_manage_follow_up_opportunity(p_organization_id,p_actor_id,old_row.opportunity_id)
     AND NOT EXISTS(SELECT 1 FROM public.organization_memberships m
       JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
       WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
         AND m.status='active' AND m.role='admin') THEN
    RAISE EXCEPTION 'follow_up_actor_not_authorized' USING ERRCODE='42501';
  END IF;
  SELECT * INTO prior_event FROM public.business_follow_up_history
   WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  request_payload := pg_catalog.jsonb_build_object(
    'expected_updated_at',p_expected_updated_at,
    'due_at',p_due_at,
    'data_patch',p_data_patch
  );
  IF FOUND THEN
    IF prior_event.actor_id IS DISTINCT FROM p_actor_id
       OR prior_event.follow_up_id IS DISTINCT FROM p_follow_up_id
       OR prior_event.action IS DISTINCT FROM 'updated'
       OR prior_event.after_state->'_request_payload' IS DISTINCT FROM request_payload THEN
      RAISE EXCEPTION 'follow_up_update_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN pg_catalog.jsonb_populate_record(NULL::public.business_follow_ups,
      prior_event.after_state - '_request_action' - '_request_payload');
  END IF;
  IF old_row.updated_at IS DISTINCT FROM p_expected_updated_at THEN
    RAISE EXCEPTION 'follow_up_version_conflict' USING ERRCODE='40001';
  END IF;
  IF old_row.status<>'pending' OR old_row.data->>'lifecycle_status'<>'pending'
     OR old_row.data->>'mode'<>'manual' OR old_row.data->>'approved_at' IS NOT NULL THEN
    RAISE EXCEPTION 'editable_pending_manual_follow_up_required' USING ERRCODE='23514';
  END IF;

  SELECT * INTO association_row FROM public.organization_opportunity_associations a
   WHERE a.organization_id=p_organization_id AND a.id=old_row.opportunity_id FOR SHARE;
  IF NOT FOUND OR association_row.eligibility_status<>'eligible'
     OR association_row.qualifying_status<>'approved' OR association_row.workflow_status<>'open' THEN
    RAISE EXCEPTION 'open_qualified_opportunity_required' USING ERRCODE='23514';
  END IF;
  SELECT * INTO contact_row FROM public.business_contacts c
   WHERE c.organization_id=p_organization_id AND c.id=old_row.contact_id FOR SHARE;
  IF NOT FOUND OR contact_row.opportunity_id<>old_row.opportunity_id OR NOT contact_row.verified
     OR contact_row.opted_out OR contact_row.consented_at IS NULL THEN
    RAISE EXCEPTION 'verified_consented_contact_required' USING ERRCODE='23514';
  END IF;
  SELECT * INTO conversation_row FROM public.business_conversations c
   WHERE c.organization_id=p_organization_id AND c.id=old_row.conversation_id FOR SHARE;
  IF NOT FOUND OR conversation_row.opportunity_id<>old_row.opportunity_id
     OR conversation_row.contact_id<>old_row.contact_id
     OR conversation_row.status NOT IN ('open','awaiting_reply') THEN
    RAISE EXCEPTION 'active_matching_conversation_required' USING ERRCODE='23514';
  END IF;

  UPDATE public.business_follow_ups SET
    due_at=coalesce(p_due_at,due_at),
    data=data||p_data_patch,
    -- `now()` is transaction-start time and is not a reliable optimistic
    -- version token for multiple edits inside one transaction.
    updated_at=pg_catalog.clock_timestamp()
   WHERE organization_id=p_organization_id AND id=p_follow_up_id
   RETURNING * INTO new_row;
  INSERT INTO public.business_follow_up_history(
    organization_id,follow_up_id,actor_id,action,before_state,after_state,idempotency_key
  ) VALUES (
    p_organization_id,p_follow_up_id,p_actor_id,'updated',pg_catalog.to_jsonb(old_row),
    pg_catalog.to_jsonb(new_row)||pg_catalog.jsonb_build_object(
      '_request_action','updated','_request_payload',request_payload),p_idempotency_key
  );
  RETURN new_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.update_business_follow_up_task(uuid,uuid,uuid,timestamptz,timestamptz,jsonb,text)
  FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.update_business_follow_up_task(uuid,uuid,uuid,timestamptz,timestamptz,jsonb,text)
  TO service_role;

COMMIT;
