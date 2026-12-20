BEGIN;

-- Add a distinct, audited completion state while preserving read/acknowledged
-- semantics. A reminder remains private to its verified recipient.
ALTER TABLE public.business_reminders
  ADD COLUMN IF NOT EXISTS resolved_at timestamptz,
  ADD COLUMN IF NOT EXISTS resolved_by uuid;

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_catalog.pg_constraint
    WHERE conrelid='public.business_reminders'::regclass
      AND conname='business_reminders_resolved_by_membership_fk'
  ) THEN
    ALTER TABLE public.business_reminders
      ADD CONSTRAINT business_reminders_resolved_by_membership_fk
      FOREIGN KEY (organization_id,resolved_by)
      REFERENCES public.organization_memberships(organization_id,user_id)
      ON DELETE RESTRICT;
  END IF;
END;
$migration$;

ALTER TABLE public.business_reminder_history
  DROP CONSTRAINT IF EXISTS business_reminder_history_action_check;
ALTER TABLE public.business_reminder_history
  ADD CONSTRAINT business_reminder_history_action_check
  CHECK (action IN ('created','acknowledged','resolved'));

CREATE OR REPLACE FUNCTION public.resolve_business_reminder(
  p_organization_id uuid,
  p_actor_id uuid,
  p_reminder_id uuid,
  p_resolution text,
  p_idempotency_key text
) RETURNS public.business_reminders
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE
  old_row public.business_reminders;
  new_row public.business_reminders;
  prior_event public.business_reminder_history;
BEGIN
  IF p_resolution IS NULL OR length(btrim(p_resolution))=0 OR length(p_resolution)>500
     OR p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 THEN
    RAISE EXCEPTION 'reminder_resolution_inputs_invalid' USING ERRCODE='22023';
  END IF;

  SELECT * INTO old_row
  FROM public.business_reminders
  WHERE organization_id=p_organization_id AND id=p_reminder_id
  FOR UPDATE;
  IF NOT FOUND OR old_row.recipient_user_id IS DISTINCT FROM p_actor_id THEN
    RAISE EXCEPTION 'reminder_not_found_for_recipient' USING ERRCODE='P0002';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM public.organization_memberships m
    JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
  ) THEN
    RAISE EXCEPTION 'active_reminder_recipient_required' USING ERRCODE='42501';
  END IF;

  SELECT * INTO prior_event FROM public.business_reminder_history
  WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior_event.actor_id IS DISTINCT FROM p_actor_id
       OR prior_event.reminder_id IS DISTINCT FROM p_reminder_id
       OR prior_event.action IS DISTINCT FROM 'resolved'
       OR prior_event.after_state->'data'->>'resolution' IS DISTINCT FROM p_resolution THEN
      RAISE EXCEPTION 'reminder_resolution_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN old_row;
  END IF;

  IF old_row.status='resolved' THEN
    IF old_row.data->>'resolution' IS DISTINCT FROM p_resolution THEN
      RAISE EXCEPTION 'reminder_already_resolved_differently' USING ERRCODE='23505';
    END IF;
    RETURN old_row;
  END IF;

  UPDATE public.business_reminders
  SET status='resolved', resolved_at=pg_catalog.now(), resolved_by=p_actor_id,
      acknowledged_at=coalesce(acknowledged_at,pg_catalog.now()),
      data=data||pg_catalog.jsonb_build_object('resolution',p_resolution)
  WHERE organization_id=p_organization_id AND id=p_reminder_id
  RETURNING * INTO new_row;

  INSERT INTO public.business_reminder_history(
    organization_id,reminder_id,actor_id,action,before_state,after_state,idempotency_key
  ) VALUES (
    p_organization_id,p_reminder_id,p_actor_id,'resolved',
    pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key
  );
  RETURN new_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.resolve_business_reminder(uuid,uuid,uuid,text,text)
  FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.resolve_business_reminder(uuid,uuid,uuid,text,text)
  TO service_role;

COMMIT;
