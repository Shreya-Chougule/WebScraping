-- Tenant-scoped follow-up lifecycle, internal reminders, and escalations.
-- Depends on 20261207_03, 20261207_04, 20261208_06 and 20261208_07.
-- This migration stores configuration/history only. It creates no scheduler,
-- worker, external delivery, or automation activation.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.business_follow_ups') IS NULL
     OR to_regclass('public.business_reminders') IS NULL
     OR to_regclass('public.business_escalations') IS NULL
     OR to_regclass('public.business_messages') IS NULL
     OR to_regclass('public.opportunity_assignments') IS NULL
     OR to_regclass('public.organizations') IS NULL
     OR to_regclass('public.organization_memberships') IS NULL
     OR to_regclass('public.organization_opportunity_associations') IS NULL
     OR to_regclass('public.opportunity_assignment_collaborators') IS NULL
     OR to_regclass('public.organization_member_capabilities') IS NULL
     OR to_regclass('public.organization_automation_settings') IS NULL
     OR to_regclass('public.opportunity_automation_overrides') IS NULL
     OR to_regclass('public.business_follow_up_history') IS NOT NULL
     OR to_regclass('public.business_reminder_history') IS NOT NULL
     OR to_regclass('public.business_escalation_history') IS NOT NULL THEN
    RAISE EXCEPTION 'Follow-up persistence dependencies or target collision detected';
  END IF;
END;
$preflight$;

-- Add idempotency and trusted creator attribution without guessing who created
-- legacy rows. Existing rows retain NULL created_by; every new RPC write sets
-- it from the verified actor parameter. The FK constrains populated actors.
ALTER TABLE public.business_follow_ups ADD COLUMN created_by uuid;
ALTER TABLE public.business_follow_ups ADD CONSTRAINT business_follow_ups_created_by_membership_fk
  FOREIGN KEY (organization_id,created_by)
  REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT;

ALTER TABLE public.business_reminders ADD COLUMN idempotency_key text;
UPDATE public.business_reminders SET idempotency_key='legacy-reminder:'||id::text WHERE idempotency_key IS NULL;
ALTER TABLE public.business_reminders ALTER COLUMN idempotency_key SET NOT NULL;
ALTER TABLE public.business_reminders ADD CONSTRAINT business_reminders_idempotency_key_unique
  UNIQUE (organization_id,idempotency_key);

ALTER TABLE public.business_escalations ADD COLUMN idempotency_key text;
UPDATE public.business_escalations SET idempotency_key='legacy-escalation:'||id::text WHERE idempotency_key IS NULL;
ALTER TABLE public.business_escalations ALTER COLUMN idempotency_key SET NOT NULL;
ALTER TABLE public.business_escalations ADD CONSTRAINT business_escalations_idempotency_key_unique
  UNIQUE (organization_id,idempotency_key);

CREATE TABLE public.business_follow_up_history (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  follow_up_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  action text NOT NULL CHECK (action IN ('created','approved','claimed','sent','failed','cancelled','skipped')),
  before_state jsonb,
  after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
  idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  UNIQUE (organization_id,idempotency_key),
  FOREIGN KEY (organization_id,follow_up_id)
    REFERENCES public.business_follow_ups(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,actor_id)
    REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);
CREATE INDEX business_follow_up_history_scope_idx
  ON public.business_follow_up_history(organization_id,follow_up_id,created_at DESC);

CREATE TABLE public.business_reminder_history (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  reminder_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  action text NOT NULL CHECK (action IN ('created','acknowledged')),
  before_state jsonb,
  after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
  idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  UNIQUE (organization_id,idempotency_key),
  FOREIGN KEY (organization_id,reminder_id)
    REFERENCES public.business_reminders(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,actor_id)
    REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);

CREATE TABLE public.business_escalation_history (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  escalation_id uuid NOT NULL,
  actor_id uuid NOT NULL,
  action text NOT NULL CHECK (action IN ('created','acknowledged','resolved')),
  before_state jsonb,
  after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
  idempotency_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  UNIQUE (organization_id,idempotency_key),
  FOREIGN KEY (organization_id,escalation_id)
    REFERENCES public.business_escalations(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,actor_id)
    REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);

ALTER TABLE public.business_follow_up_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.business_reminder_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.business_escalation_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.business_follow_up_history FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.business_reminder_history FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.business_escalation_history FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
REVOKE ALL ON public.business_follow_up_history,public.business_reminder_history,public.business_escalation_history
  FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT ON public.business_follow_up_history,public.business_reminder_history,public.business_escalation_history TO service_role;

-- Team Manager authorization stays closed until the opportunity-team relation
-- is persisted. Employees need a current assignment or verified collaboration.
CREATE FUNCTION public._can_manage_follow_up_opportunity(
  p_organization_id uuid,p_actor_id uuid,p_opportunity_id uuid
) RETURNS boolean
LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog,public,pg_temp
AS $function$
  SELECT EXISTS (
    SELECT 1 FROM public.organization_memberships m
    JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
      AND m.role='admin'
  ) OR EXISTS (
    SELECT 1 FROM public.organization_memberships m
    JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
      AND m.status='active' AND m.role='employee'
      AND (
        EXISTS (SELECT 1 FROM public.opportunity_assignments a
          WHERE a.organization_id=p_organization_id AND a.opportunity_id=p_opportunity_id
            AND a.is_current AND a.status='active' AND a.assigned_to=p_actor_id)
        OR EXISTS (SELECT 1 FROM public.opportunity_assignment_collaborators c
          WHERE c.organization_id=p_organization_id AND c.opportunity_id=p_opportunity_id AND c.user_id=p_actor_id)
      )
  );
$function$;

CREATE FUNCTION public.create_business_follow_up(
  p_organization_id uuid,p_actor_id uuid,p_follow_up_id uuid,
  p_opportunity_id uuid,p_contact_id uuid,p_conversation_id uuid,
  p_confirmed_outbound_message_id uuid,p_due_at timestamptz,
  p_idempotency_key text,p_data jsonb
) RETURNS public.business_follow_ups
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE conversation_row public.business_conversations; contact_row public.business_contacts;
        assignment_row public.opportunity_assignments; message_row public.business_messages;
        result_row public.business_follow_ups; existing_row public.business_follow_ups;
        stored_data jsonb;
BEGIN
  IF p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 OR p_due_at IS NULL
     OR pg_catalog.jsonb_typeof(coalesce(p_data,'{}'::jsonb)) <> 'object'
     OR coalesce(p_data->>'mode','manual') NOT IN ('manual','automatic')
     OR coalesce((p_data->>'stage')::integer,1) NOT BETWEEN 1 AND 100
     OR coalesce((p_data->>'max_retries')::integer,3) NOT BETWEEN 0 AND 20 THEN
    RAISE EXCEPTION 'follow_up_creation_inputs_invalid' USING ERRCODE='22023';
  END IF;
  IF NOT public._can_manage_follow_up_opportunity(p_organization_id,p_actor_id,p_opportunity_id) THEN
    RAISE EXCEPTION 'follow_up_actor_not_authorized' USING ERRCODE='42501';
  END IF;
  SELECT * INTO existing_row FROM public.business_follow_ups
    WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF existing_row.created_by IS DISTINCT FROM p_actor_id OR existing_row.opportunity_id<>p_opportunity_id
       OR existing_row.contact_id<>p_contact_id OR existing_row.conversation_id<>p_conversation_id
       OR existing_row.confirmed_outbound_message_id<>p_confirmed_outbound_message_id
       OR existing_row.due_at<>p_due_at THEN
      RAISE EXCEPTION 'follow_up_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN existing_row;
  END IF;
  PERFORM 1 FROM public.organization_opportunity_associations a
    WHERE a.organization_id=p_organization_id AND a.id=p_opportunity_id
      AND a.eligibility_status='eligible' AND a.qualifying_status='approved'
      AND a.workflow_status='open' FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'open_qualified_opportunity_required' USING ERRCODE='23514'; END IF;
  SELECT * INTO contact_row FROM public.business_contacts c
    WHERE c.organization_id=p_organization_id AND c.id=p_contact_id FOR UPDATE;
  IF NOT FOUND OR contact_row.opportunity_id<>p_opportunity_id OR NOT contact_row.verified
     OR contact_row.opted_out OR contact_row.consented_at IS NULL THEN
    RAISE EXCEPTION 'verified_consented_contact_required' USING ERRCODE='23514';
  END IF;
  SELECT * INTO conversation_row FROM public.business_conversations c
    WHERE c.organization_id=p_organization_id AND c.id=p_conversation_id FOR UPDATE;
  IF NOT FOUND OR conversation_row.opportunity_id<>p_opportunity_id
     OR conversation_row.contact_id<>p_contact_id
     OR conversation_row.status NOT IN ('open','awaiting_reply') THEN
    RAISE EXCEPTION 'active_matching_conversation_required' USING ERRCODE='23514';
  END IF;
  SELECT * INTO message_row FROM public.business_messages m
    WHERE m.organization_id=p_organization_id AND m.id=p_confirmed_outbound_message_id
      AND m.conversation_id=p_conversation_id AND m.direction='outbound'
      AND m.delivery_status IN ('sent','delivered','manual_sent') FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'confirmed_outbound_message_required' USING ERRCODE='23514'; END IF;
  SELECT * INTO assignment_row FROM public.opportunity_assignments a
    WHERE a.organization_id=p_organization_id AND a.opportunity_id=p_opportunity_id
      AND a.is_current AND a.status='active'
      AND EXISTS(SELECT 1 FROM public.organization_memberships owner_membership
        WHERE owner_membership.organization_id=a.organization_id
          AND owner_membership.user_id=a.assigned_to AND owner_membership.status='active'
          AND owner_membership.role='employee') FOR SHARE;
  IF NOT FOUND OR assignment_row.assigned_to IS NULL THEN
    RAISE EXCEPTION 'active_responsible_assignment_required' USING ERRCODE='23514';
  END IF;
  stored_data := coalesce(p_data,'{}'::jsonb) - 'lifecycle_status' - 'created_by'
      || pg_catalog.jsonb_build_object('lifecycle_status','pending','channel',conversation_row.channel,
          'mode',coalesce(p_data->>'mode','manual'),'created_by',p_actor_id,'retry_count',0,
          'stage',coalesce((p_data->>'stage')::integer,1),'max_retries',coalesce((p_data->>'max_retries')::integer,3));
  INSERT INTO public.business_follow_ups(
    id,organization_id,opportunity_id,contact_id,conversation_id,confirmed_outbound_message_id,
    assigned_to,created_by,status,due_at,idempotency_key,data
  ) VALUES (
    coalesce(p_follow_up_id,pg_catalog.gen_random_uuid()),p_organization_id,p_opportunity_id,
    p_contact_id,p_conversation_id,p_confirmed_outbound_message_id,assignment_row.assigned_to,
    p_actor_id,'pending',p_due_at,p_idempotency_key,stored_data
  ) RETURNING * INTO result_row;
  INSERT INTO public.business_follow_up_history(
    organization_id,follow_up_id,actor_id,action,before_state,after_state,idempotency_key
  ) VALUES(p_organization_id,result_row.id,p_actor_id,'created',NULL,
      pg_catalog.to_jsonb(result_row),p_idempotency_key||':created');
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.transition_business_follow_up(
  p_organization_id uuid,p_actor_id uuid,p_follow_up_id uuid,
  p_action text,p_idempotency_key text,p_reason text DEFAULT NULL,
  p_confirmed_follow_up_message_id uuid DEFAULT NULL,p_failure text DEFAULT NULL
) RETURNS public.business_follow_ups
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE row_before public.business_follow_ups; row_after public.business_follow_ups;
        lifecycle text; next_status text; next_lifecycle text; d jsonb; requested_action text;
        conversation_row public.business_conversations; contact_row public.business_contacts;
        confirmed_message public.business_messages; prior_event public.business_follow_up_history;
        association_row public.organization_opportunity_associations;
        automation_row public.organization_automation_settings; override_row public.opportunity_automation_overrides;
BEGIN
  IF p_action IS NULL OR p_action NOT IN ('approve','claim','sent','fail','cancel','skip')
     OR p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 THEN
    RAISE EXCEPTION 'follow_up_transition_inputs_invalid' USING ERRCODE='22023';
  END IF;
  requested_action := p_action;
  SELECT * INTO row_before FROM public.business_follow_ups
    WHERE organization_id=p_organization_id AND id=p_follow_up_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'follow_up_not_found' USING ERRCODE='P0002'; END IF;
  IF NOT public._can_manage_follow_up_opportunity(p_organization_id,p_actor_id,row_before.opportunity_id)
     AND NOT EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
       AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
    RAISE EXCEPTION 'follow_up_actor_not_authorized' USING ERRCODE='42501';
  END IF;
  SELECT * INTO prior_event FROM public.business_follow_up_history h
    WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior_event.actor_id<>p_actor_id
       OR coalesce(prior_event.after_state->>'_request_action',prior_event.action)<>requested_action THEN
      RAISE EXCEPTION 'follow_up_transition_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN row_before;
  END IF;
  lifecycle := coalesce(row_before.data->>'lifecycle_status',row_before.status);
  next_status := row_before.status; next_lifecycle := lifecycle; d := row_before.data;
  IF p_action='approve' THEN
    IF lifecycle<>'pending' THEN RAISE EXCEPTION 'follow_up_not_pending' USING ERRCODE='23514'; END IF;
    next_status:='approved'; next_lifecycle:='approved';
    d := d || pg_catalog.jsonb_build_object('approved_by',p_actor_id,'approved_at',pg_catalog.now());
  ELSIF p_action='claim' THEN
    IF lifecycle NOT IN ('pending','approved','failed','due') THEN
      RAISE EXCEPTION 'follow_up_not_executable' USING ERRCODE='23514'; END IF;
    IF d->>'mode' IS NULL OR d->>'mode' NOT IN ('manual','automatic') THEN
      RAISE EXCEPTION 'follow_up_mode_invalid' USING ERRCODE='23514'; END IF;
    IF d->>'mode'='manual' AND d->>'approved_at' IS NULL THEN
      RAISE EXCEPTION 'manual_follow_up_approval_required' USING ERRCODE='42501'; END IF;
    IF row_before.due_at>pg_catalog.now() THEN
      RAISE EXCEPTION 'follow_up_not_due' USING ERRCODE='23514'; END IF;
    IF lifecycle='failed' AND coalesce((d->>'retry_count')::integer,0)>
       coalesce((d->>'max_retries')::integer,3) THEN
      RAISE EXCEPTION 'follow_up_retry_limit_exceeded' USING ERRCODE='23514'; END IF;
    SELECT * INTO association_row FROM public.organization_opportunity_associations a
      WHERE a.organization_id=p_organization_id AND a.id=row_before.opportunity_id FOR SHARE;
    SELECT * INTO contact_row FROM public.business_contacts c
      WHERE c.organization_id=p_organization_id AND c.id=row_before.contact_id FOR SHARE;
    SELECT * INTO conversation_row FROM public.business_conversations c
      WHERE c.organization_id=p_organization_id AND c.id=row_before.conversation_id FOR UPDATE;
    SELECT * INTO confirmed_message FROM public.business_messages m
      WHERE m.organization_id=p_organization_id AND m.id=row_before.confirmed_outbound_message_id
        AND m.conversation_id=row_before.conversation_id AND m.direction='outbound'
        AND m.delivery_status IN ('sent','delivered','manual_sent');
    SELECT * INTO automation_row FROM public.organization_automation_settings s
      WHERE s.organization_id=p_organization_id;
    SELECT * INTO override_row FROM public.opportunity_automation_overrides o
      WHERE o.organization_id=p_organization_id AND o.opportunity_id=row_before.opportunity_id;
    IF association_row.id IS NULL OR contact_row.id IS NULL OR conversation_row.id IS NULL
       OR confirmed_message.id IS NULL
       OR association_row.workflow_status<>'open' OR association_row.eligibility_status<>'eligible'
       OR association_row.qualifying_status<>'approved' OR NOT contact_row.verified
       OR contact_row.opted_out OR contact_row.consented_at IS NULL
       OR conversation_row.status IN ('replied','declined','opted_out','closed')
       OR EXISTS(SELECT 1 FROM public.business_messages inbound
          JOIN public.business_conversations c ON c.organization_id=inbound.organization_id
            AND c.id=inbound.conversation_id
          WHERE inbound.organization_id=p_organization_id AND c.contact_id=row_before.contact_id
            AND inbound.direction='inbound' AND inbound.created_at>=confirmed_message.created_at)
       OR EXISTS(SELECT 1 FROM public.business_conversations c
          WHERE c.organization_id=p_organization_id AND c.contact_id=row_before.contact_id
            AND c.status IN ('replied','declined','opted_out','closed'))
       OR (nullif(d->>'expires_at','') IS NOT NULL
          AND (d->>'expires_at')::timestamptz<=pg_catalog.now())
       OR coalesce((automation_row.settings->>'global_paused')::boolean,false)
       OR coalesce((override_row.override->>'is_paused')::boolean,false) THEN
      next_status:='cancelled'; next_lifecycle:='cancelled';
      d := d || pg_catalog.jsonb_build_object('cancelled_at',pg_catalog.now(),
          'last_error','A follow-up stop condition is active.');
      p_action:='cancel';
    ELSE
      IF d->>'mode'='automatic' AND (
           coalesce(override_row.override->>'mode_override',automation_row.communication_mode)<>'automatic'
           OR automation_row.organization_id IS NULL OR NOT automation_row.enabled) THEN
        RAISE EXCEPTION 'automatic_follow_up_execution_disabled' USING ERRCODE='42501';
      END IF;
      IF d->>'execution_started_at' IS NOT NULL AND
         (pg_catalog.now()-(d->>'execution_started_at')::timestamptz)<interval '5 minutes' THEN
        RAISE EXCEPTION 'follow_up_execution_in_progress' USING ERRCODE='55P03';
      END IF;
      next_status:='approved'; next_lifecycle:='due';
      d := d || pg_catalog.jsonb_build_object('execution_started_at',pg_catalog.now());
    END IF;
  ELSIF p_action='sent' THEN
    IF lifecycle<>'due' OR p_confirmed_follow_up_message_id IS NULL THEN
      RAISE EXCEPTION 'claimed_follow_up_and_confirmed_message_required' USING ERRCODE='23514'; END IF;
    IF NOT EXISTS(SELECT 1 FROM public.business_messages m
      WHERE m.organization_id=p_organization_id AND m.id=p_confirmed_follow_up_message_id
        AND m.conversation_id=row_before.conversation_id AND m.direction='outbound'
        AND m.kind='follow_up' AND m.delivery_status IN ('sent','delivered','manual_sent')) THEN
      RAISE EXCEPTION 'confirmed_follow_up_delivery_required' USING ERRCODE='23514'; END IF;
    next_status:='completed'; next_lifecycle:='sent';
    d := d || pg_catalog.jsonb_build_object('sent_at',pg_catalog.now(),
      'confirmed_follow_up_message_id',p_confirmed_follow_up_message_id,'execution_started_at',NULL);
  ELSIF p_action='fail' THEN
    IF lifecycle NOT IN ('due','pending','approved','failed') THEN RAISE EXCEPTION 'follow_up_not_failable' USING ERRCODE='23514'; END IF;
    next_status:='failed'; next_lifecycle:='failed';
    d := d || pg_catalog.jsonb_build_object('last_error',left(coalesce(p_failure,'Delivery failed.'),1000),
      'retry_count',coalesce((d->>'retry_count')::integer,0)+1,'execution_started_at',NULL);
  ELSIF p_action='cancel' THEN
    IF lifecycle IN ('sent','completed','cancelled','skipped') THEN RAISE EXCEPTION 'follow_up_terminal' USING ERRCODE='23514'; END IF;
    next_status:='cancelled'; next_lifecycle:='cancelled';
    d := d || pg_catalog.jsonb_build_object('cancelled_at',pg_catalog.now(),'cancel_reason',left(coalesce(p_reason,''),500),
      'execution_started_at',NULL);
  ELSIF p_action='skip' THEN
    IF lifecycle NOT IN ('pending','approved','failed') THEN RAISE EXCEPTION 'follow_up_not_skippable' USING ERRCODE='23514'; END IF;
    next_status:='completed'; next_lifecycle:='skipped';
    d := d || pg_catalog.jsonb_build_object('skipped_at',pg_catalog.now(),'skip_reason',left(coalesce(p_reason,''),500));
  END IF;
  d := d || pg_catalog.jsonb_build_object('lifecycle_status',next_lifecycle,'updated_at',pg_catalog.now());
  UPDATE public.business_follow_ups SET status=next_status,data=d,updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_follow_up_id RETURNING * INTO row_after;
  INSERT INTO public.business_follow_up_history(
    organization_id,follow_up_id,actor_id,action,before_state,after_state,idempotency_key
  ) VALUES(p_organization_id,p_follow_up_id,p_actor_id,
    CASE p_action WHEN 'cancel' THEN 'cancelled' WHEN 'fail' THEN 'failed' ELSE p_action END,
    pg_catalog.to_jsonb(row_before),
    pg_catalog.to_jsonb(row_after)||pg_catalog.jsonb_build_object('_request_action',requested_action),p_idempotency_key);
  RETURN row_after;
END;
$function$;

CREATE FUNCTION public.create_business_reminder(
  p_organization_id uuid,p_actor_id uuid,p_reminder_id uuid,p_opportunity_id uuid,
  p_recipient_id uuid,p_reminder_type text,p_data jsonb,p_idempotency_key text
) RETURNS public.business_reminders
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE result_row public.business_reminders; actor_role text;
BEGIN
  IF p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 OR p_opportunity_id IS NULL
     OR p_reminder_type NOT IN ('due_follow_up','overdue_follow_up','client_reply','failed_delivery',
        'pending_manual_approval','opportunity_attention')
     OR pg_catalog.jsonb_typeof(coalesce(p_data,'{}'::jsonb))<>'object' THEN
    RAISE EXCEPTION 'reminder_inputs_invalid' USING ERRCODE='22023'; END IF;
  SELECT role INTO actor_role FROM public.organization_memberships m
    WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active';
  IF actor_role IS NULL OR NOT public._can_manage_follow_up_opportunity(p_organization_id,p_actor_id,p_opportunity_id) THEN
    RAISE EXCEPTION 'reminder_actor_not_authorized' USING ERRCODE='42501'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_recipient_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_reminder_recipient_required' USING ERRCODE='42501'; END IF;
  IF p_recipient_id<>p_actor_id AND NOT (
      EXISTS(SELECT 1 FROM public.opportunity_assignments a WHERE a.organization_id=p_organization_id
        AND a.opportunity_id=p_opportunity_id AND a.is_current AND a.status='active' AND a.assigned_to=p_recipient_id)
      OR EXISTS(SELECT 1 FROM public.opportunity_assignment_collaborators c WHERE c.organization_id=p_organization_id
        AND c.opportunity_id=p_opportunity_id AND c.user_id=p_recipient_id)
      OR EXISTS(SELECT 1 FROM public.organization_member_capabilities c WHERE c.organization_id=p_organization_id
        AND c.user_id=p_recipient_id AND c.capability='follow_up_recipient')) THEN
    RAISE EXCEPTION 'reminder_recipient_not_authorized' USING ERRCODE='42501'; END IF;
  SELECT * INTO result_row FROM public.business_reminders WHERE organization_id=p_organization_id
    AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF result_row.created_by IS DISTINCT FROM p_actor_id OR result_row.recipient_user_id<>p_recipient_id
       OR result_row.opportunity_id<>p_opportunity_id OR result_row.reminder_type<>p_reminder_type
       OR result_row.data<>coalesce(p_data,'{}'::jsonb) THEN
      RAISE EXCEPTION 'reminder_idempotency_conflict' USING ERRCODE='23505'; END IF;
    RETURN result_row;
  END IF;
  INSERT INTO public.business_reminders(id,organization_id,opportunity_id,recipient_user_id,created_by,
    reminder_type,status,data,idempotency_key)
  VALUES(coalesce(p_reminder_id,pg_catalog.gen_random_uuid()),p_organization_id,p_opportunity_id,
    p_recipient_id,p_actor_id,p_reminder_type,'pending',coalesce(p_data,'{}'::jsonb),p_idempotency_key)
  RETURNING * INTO result_row;
  INSERT INTO public.business_reminder_history(organization_id,reminder_id,actor_id,action,before_state,after_state,idempotency_key)
  VALUES(p_organization_id,result_row.id,p_actor_id,'created',NULL,pg_catalog.to_jsonb(result_row),p_idempotency_key||':created');
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.acknowledge_business_reminder(
  p_organization_id uuid,p_actor_id uuid,p_reminder_id uuid,p_idempotency_key text
) RETURNS public.business_reminders
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE old_row public.business_reminders; new_row public.business_reminders;
        prior_event public.business_reminder_history;
BEGIN
  IF p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 THEN
    RAISE EXCEPTION 'reminder_idempotency_key_required' USING ERRCODE='22023'; END IF;
  SELECT * INTO old_row FROM public.business_reminders WHERE organization_id=p_organization_id
    AND id=p_reminder_id FOR UPDATE;
  IF NOT FOUND OR old_row.recipient_user_id<>p_actor_id THEN
    RAISE EXCEPTION 'reminder_not_found_for_recipient' USING ERRCODE='P0002'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_reminder_recipient_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO prior_event FROM public.business_reminder_history h
    WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior_event.actor_id<>p_actor_id OR prior_event.reminder_id<>p_reminder_id OR prior_event.action<>'acknowledged' THEN
      RAISE EXCEPTION 'reminder_ack_idempotency_conflict' USING ERRCODE='23505'; END IF;
    RETURN old_row;
  END IF;
  IF old_row.status='acknowledged' THEN RETURN old_row; END IF;
  UPDATE public.business_reminders SET status='acknowledged',acknowledged_at=coalesce(acknowledged_at,pg_catalog.now())
    WHERE organization_id=p_organization_id AND id=p_reminder_id RETURNING * INTO new_row;
  INSERT INTO public.business_reminder_history(organization_id,reminder_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_reminder_id,p_actor_id,'acknowledged',pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key);
  RETURN new_row;
END;
$function$;

CREATE FUNCTION public.create_business_escalation(
  p_organization_id uuid,p_actor_id uuid,p_escalation_id uuid,p_opportunity_id uuid,
  p_contact_id uuid,p_follow_up_id uuid,p_recipient_id uuid,p_data jsonb,p_idempotency_key text
) RETURNS public.business_escalations
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE result_row public.business_escalations;
BEGIN
  IF p_opportunity_id IS NULL OR p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0
     OR pg_catalog.jsonb_typeof(coalesce(p_data,'{}'::jsonb))<>'object'
     OR p_data->>'reason' NOT IN ('overdue_follow_up','repeated_delivery_failure','unassigned_opportunity',
        'client_response_attention','long_inactive_opportunity')
     OR coalesce(p_data->>'severity','medium') NOT IN ('low','medium','high','critical') THEN
    RAISE EXCEPTION 'escalation_inputs_invalid' USING ERRCODE='22023'; END IF;
  IF NOT public._can_manage_follow_up_opportunity(p_organization_id,p_actor_id,p_opportunity_id) THEN
    RAISE EXCEPTION 'escalation_actor_not_authorized' USING ERRCODE='42501'; END IF;
  IF p_recipient_id IS NULL OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_recipient_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_escalation_recipient_required' USING ERRCODE='42501'; END IF;
  IF p_contact_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.business_contacts c
      WHERE c.organization_id=p_organization_id AND c.id=p_contact_id AND c.opportunity_id=p_opportunity_id) THEN
    RAISE EXCEPTION 'escalation_contact_scope_invalid' USING ERRCODE='23514'; END IF;
  IF p_follow_up_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.business_follow_ups f
      WHERE f.organization_id=p_organization_id AND f.id=p_follow_up_id
        AND f.opportunity_id=p_opportunity_id AND (p_contact_id IS NULL OR f.contact_id=p_contact_id)) THEN
    RAISE EXCEPTION 'escalation_follow_up_scope_invalid' USING ERRCODE='23514'; END IF;
  IF p_recipient_id<>p_actor_id AND NOT (
      EXISTS(SELECT 1 FROM public.opportunity_assignments a WHERE a.organization_id=p_organization_id
        AND a.opportunity_id=p_opportunity_id AND a.is_current AND a.status='active' AND a.assigned_to=p_recipient_id)
      OR EXISTS(SELECT 1 FROM public.opportunity_assignment_collaborators c WHERE c.organization_id=p_organization_id
        AND c.opportunity_id=p_opportunity_id AND c.user_id=p_recipient_id)
      OR EXISTS(SELECT 1 FROM public.organization_member_capabilities c WHERE c.organization_id=p_organization_id
        AND c.user_id=p_recipient_id AND c.capability='escalation_recipient')) THEN
    RAISE EXCEPTION 'escalation_recipient_not_authorized' USING ERRCODE='42501'; END IF;
  SELECT * INTO result_row FROM public.business_escalations WHERE organization_id=p_organization_id
    AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF result_row.created_by IS DISTINCT FROM p_actor_id OR result_row.opportunity_id<>p_opportunity_id
       OR result_row.recipient_user_id<>p_recipient_id
       OR result_row.data->>'contact_id' IS DISTINCT FROM p_contact_id::text
       OR result_row.data->>'follow_up_id' IS DISTINCT FROM p_follow_up_id::text THEN
      RAISE EXCEPTION 'escalation_idempotency_conflict' USING ERRCODE='23505'; END IF;
    RETURN result_row;
  END IF;
  INSERT INTO public.business_escalations(id,organization_id,opportunity_id,recipient_user_id,created_by,status,data,idempotency_key)
  VALUES(coalesce(p_escalation_id,pg_catalog.gen_random_uuid()),p_organization_id,p_opportunity_id,p_recipient_id,p_actor_id,
    'active',coalesce(p_data,'{}'::jsonb)||pg_catalog.jsonb_build_object('contact_id',p_contact_id,'follow_up_id',p_follow_up_id),p_idempotency_key)
  RETURNING * INTO result_row;
  INSERT INTO public.business_escalation_history(organization_id,escalation_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,result_row.id,p_actor_id,'created',NULL,pg_catalog.to_jsonb(result_row),p_idempotency_key||':created');
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.transition_business_escalation(
  p_organization_id uuid,p_actor_id uuid,p_escalation_id uuid,p_action text,
  p_resolution text,p_idempotency_key text
) RETURNS public.business_escalations
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE old_row public.business_escalations; new_row public.business_escalations;
        prior_event public.business_escalation_history;
BEGIN
  IF p_action IS NULL OR p_action NOT IN ('acknowledged','resolved') OR p_idempotency_key IS NULL
     OR length(btrim(p_idempotency_key))=0 THEN RAISE EXCEPTION 'escalation_transition_invalid' USING ERRCODE='22023'; END IF;
  SELECT * INTO old_row FROM public.business_escalations WHERE organization_id=p_organization_id
    AND id=p_escalation_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'escalation_not_found' USING ERRCODE='P0002'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      JOIN public.organizations o ON o.id=m.organization_id AND o.status='active'
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
        AND (m.role='admin' OR (m.role='employee' AND old_row.recipient_user_id=p_actor_id))) THEN
    RAISE EXCEPTION 'escalation_recipient_or_admin_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO prior_event FROM public.business_escalation_history h
    WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior_event.actor_id<>p_actor_id OR prior_event.escalation_id<>p_escalation_id
       OR prior_event.action<>p_action THEN
      RAISE EXCEPTION 'escalation_transition_idempotency_conflict' USING ERRCODE='23505'; END IF;
    RETURN old_row;
  END IF;
  IF old_row.status='resolved' THEN RETURN old_row; END IF;
  IF p_action='acknowledged' THEN
    IF old_row.status='active' AND old_row.data->>'acknowledged_at' IS NULL THEN
      UPDATE public.business_escalations SET status='active',data=data||pg_catalog.jsonb_build_object('acknowledged_by',p_actor_id,'acknowledged_at',pg_catalog.now())
       WHERE organization_id=p_organization_id AND id=p_escalation_id RETURNING * INTO new_row;
    ELSE new_row:=old_row; END IF;
  ELSE
    IF length(btrim(coalesce(p_resolution,'')))=0 THEN RAISE EXCEPTION 'resolution_required' USING ERRCODE='22023'; END IF;
    UPDATE public.business_escalations SET status='resolved',resolution=left(p_resolution,1000),resolved_by=p_actor_id,
      resolved_at=pg_catalog.now(),data=data||pg_catalog.jsonb_build_object('resolved_by',p_actor_id)
      WHERE organization_id=p_organization_id AND id=p_escalation_id RETURNING * INTO new_row;
  END IF;
  INSERT INTO public.business_escalation_history(organization_id,escalation_id,actor_id,action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_escalation_id,p_actor_id,p_action,pg_catalog.to_jsonb(old_row),pg_catalog.to_jsonb(new_row),p_idempotency_key);
  RETURN new_row;
END;
$function$;

REVOKE ALL ON FUNCTION public._can_manage_follow_up_opportunity(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.create_business_follow_up(uuid,uuid,uuid,uuid,uuid,uuid,uuid,timestamptz,text,jsonb) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.transition_business_follow_up(uuid,uuid,uuid,text,text,text,uuid,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.create_business_reminder(uuid,uuid,uuid,uuid,uuid,text,jsonb,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.acknowledge_business_reminder(uuid,uuid,uuid,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.create_business_escalation(uuid,uuid,uuid,uuid,uuid,uuid,uuid,jsonb,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.transition_business_escalation(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.create_business_follow_up(uuid,uuid,uuid,uuid,uuid,uuid,uuid,timestamptz,text,jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.transition_business_follow_up(uuid,uuid,uuid,text,text,text,uuid,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_reminder(uuid,uuid,uuid,uuid,uuid,text,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.acknowledge_business_reminder(uuid,uuid,uuid,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_escalation(uuid,uuid,uuid,uuid,uuid,uuid,uuid,jsonb,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.transition_business_escalation(uuid,uuid,uuid,text,text,text) TO service_role;

COMMIT;
