BEGIN;

DO $preflight$
BEGIN
  IF pg_catalog.to_regprocedure('public.transition_business_escalation(uuid,uuid,uuid,text,text,text)') IS NULL
     OR pg_catalog.to_regclass('public.organization_member_capabilities') IS NULL THEN
    RAISE EXCEPTION 'Batch D escalation prerequisites are missing';
  END IF;
END;
$preflight$;

-- Permit an explicitly authorized Team Manager to acknowledge or resolve an
-- escalation addressed to them. The trusted business service also validates
-- that the opportunity belongs to a team managed by that actor.
CREATE OR REPLACE FUNCTION public.transition_business_escalation(
  p_organization_id uuid,p_actor_id uuid,p_escalation_id uuid,p_action text,
  p_resolution text,p_idempotency_key text
) RETURNS public.business_escalations
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE old_row public.business_escalations; new_row public.business_escalations;
        prior_event public.business_escalation_history;
BEGIN
  IF p_action IS NULL OR p_action NOT IN ('acknowledged','resolved') OR p_idempotency_key IS NULL
     OR length(btrim(p_idempotency_key))=0 THEN
    RAISE EXCEPTION 'escalation_transition_invalid' USING ERRCODE='22023';
  END IF;
  SELECT * INTO old_row FROM public.business_escalations
   WHERE organization_id=p_organization_id AND id=p_escalation_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'escalation_not_found' USING ERRCODE='P0002'; END IF;
  IF NOT EXISTS(
      SELECT 1 FROM public.organization_memberships m
      JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
        AND (
          m.role='admin'
          OR (m.role='employee' AND old_row.recipient_user_id=p_actor_id)
          OR (m.role='team_manager' AND old_row.recipient_user_id=p_actor_id
              AND EXISTS(
                SELECT 1 FROM public.organization_member_capabilities c
                 WHERE c.organization_id=p_organization_id AND c.user_id=p_actor_id
                   AND c.capability='escalation_recipient'
              ))
        )
  ) THEN RAISE EXCEPTION 'escalation_recipient_or_admin_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO prior_event FROM public.business_escalation_history h
   WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior_event.actor_id<>p_actor_id OR prior_event.escalation_id<>p_escalation_id
       OR prior_event.action<>p_action THEN
      RAISE EXCEPTION 'escalation_transition_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN old_row;
  END IF;
  IF old_row.status='resolved' THEN RETURN old_row; END IF;
  IF p_action='acknowledged' THEN
    IF old_row.status='active' AND old_row.data->>'acknowledged_at' IS NULL THEN
      UPDATE public.business_escalations
         SET status='active',data=data||pg_catalog.jsonb_build_object(
           'acknowledged_by',p_actor_id,'acknowledged_at',pg_catalog.now())
       WHERE organization_id=p_organization_id AND id=p_escalation_id
       RETURNING * INTO new_row;
    ELSE new_row:=old_row; END IF;
  ELSE
    IF length(btrim(coalesce(p_resolution,'')))=0 THEN
      RAISE EXCEPTION 'resolution_required' USING ERRCODE='22023';
    END IF;
    UPDATE public.business_escalations
       SET status='resolved',resolution=left(p_resolution,1000),resolved_by=p_actor_id,
           resolved_at=pg_catalog.now(),data=data||pg_catalog.jsonb_build_object('resolved_by',p_actor_id)
     WHERE organization_id=p_organization_id AND id=p_escalation_id
     RETURNING * INTO new_row;
  END IF;
  INSERT INTO public.business_escalation_history(
    organization_id,escalation_id,actor_id,action,before_state,after_state,idempotency_key)
  VALUES(p_organization_id,p_escalation_id,p_actor_id,p_action,
    pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key);
  RETURN new_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.transition_business_escalation(uuid,uuid,uuid,text,text,text)
  FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.transition_business_escalation(uuid,uuid,uuid,text,text,text)
  TO service_role;

COMMIT;
