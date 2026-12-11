-- Corrective candidate migration: preserve tenant-safe conversation state
-- updates without granting direct UPDATE privileges on business_conversations.
-- Do not apply to hosted Supabase without the separately required approval.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR pg_catalog.to_regclass('public.business_conversations') IS NULL
     OR pg_catalog.to_regclass('public.business_messages') IS NULL
     OR pg_catalog.to_regclass('public.organization_memberships') IS NULL THEN
    RAISE EXCEPTION 'Conversation transition dependencies are missing';
  END IF;
  IF pg_catalog.to_regprocedure(
       'public.transition_business_conversation(uuid,uuid,uuid,text,boolean)'
     ) IS NOT NULL THEN
    RAISE EXCEPTION 'Conversation transition RPC already exists';
  END IF;
END;
$preflight$;

CREATE FUNCTION public.transition_business_conversation(
  p_organization_id uuid,
  p_actor_id uuid,
  p_conversation_id uuid,
  p_target_status text,
  p_initial_outreach_sent boolean
) RETURNS public.business_conversations
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
  actor_role text;
  conversation_row public.business_conversations;
  has_initial_outbound boolean;
  last_outbound timestamptz;
  last_inbound timestamptz;
BEGIN
  IF p_target_status NOT IN
       ('open','awaiting_reply','replied','declined','opted_out','closed')
     OR p_initial_outreach_sent IS NULL THEN
    RAISE EXCEPTION 'invalid_conversation_transition' USING ERRCODE='22023';
  END IF;

  SELECT role INTO actor_role
    FROM public.organization_memberships
   WHERE organization_id=p_organization_id
     AND user_id=p_actor_id AND status='active';
  IF actor_role IS NULL OR actor_role NOT IN ('admin','employee') THEN
    RAISE EXCEPTION 'active_conversation_member_required' USING ERRCODE='42501';
  END IF;

  SELECT * INTO conversation_row
    FROM public.business_conversations
   WHERE organization_id=p_organization_id AND id=p_conversation_id
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'conversation_not_found' USING ERRCODE='P0002';
  END IF;
  IF actor_role <> 'admin' AND conversation_row.owner_user_id <> p_actor_id THEN
    RAISE EXCEPTION 'conversation_owner_or_admin_required' USING ERRCODE='42501';
  END IF;

  IF NOT (CASE conversation_row.status
    WHEN 'open' THEN p_target_status IN ('open','awaiting_reply','replied','declined','opted_out','closed')
    WHEN 'awaiting_reply' THEN p_target_status IN ('awaiting_reply','replied','declined','opted_out','closed')
    WHEN 'replied' THEN p_target_status IN ('replied','awaiting_reply','declined','opted_out','closed')
    WHEN 'declined' THEN p_target_status IN ('declined','closed')
    WHEN 'opted_out' THEN p_target_status IN ('opted_out','closed')
    WHEN 'closed' THEN p_target_status = 'closed'
    ELSE false
  END) THEN
    RAISE EXCEPTION 'invalid_conversation_transition' USING ERRCODE='23514';
  END IF;

  SELECT
    coalesce(bool_or(direction='outbound' AND kind <> 'follow_up'
      AND delivery_status IN ('sent','delivered','manual_sent')), false),
    max(CASE WHEN direction='outbound'
              AND delivery_status IN ('sent','delivered','manual_sent')
             THEN coalesce(nullif(data->>'sent_at','')::timestamptz, created_at) END),
    max(CASE WHEN direction='inbound'
             THEN coalesce(nullif(data->>'sent_at','')::timestamptz, created_at) END)
    INTO has_initial_outbound, last_outbound, last_inbound
    FROM public.business_messages
   WHERE organization_id=p_organization_id
     AND conversation_id=p_conversation_id;

  IF p_initial_outreach_sent AND NOT has_initial_outbound THEN
    RAISE EXCEPTION 'initial_outbound_message_required' USING ERRCODE='23514';
  END IF;
  IF conversation_row.data->>'initial_outreach_sent' = 'true'
     AND NOT p_initial_outreach_sent THEN
    RAISE EXCEPTION 'initial_outreach_state_is_immutable' USING ERRCODE='23514';
  END IF;

  UPDATE public.business_conversations
     SET status=p_target_status,
         data=data || pg_catalog.jsonb_build_object(
           'initial_outreach_sent',
           coalesce((data->>'initial_outreach_sent')::boolean, false)
             OR p_initial_outreach_sent,
           'last_outbound_at', last_outbound,
           'last_inbound_at', last_inbound
         ),
         updated_at=pg_catalog.now()
   WHERE organization_id=p_organization_id AND id=p_conversation_id
   RETURNING * INTO conversation_row;
  RETURN conversation_row;
END;
$function$;

REVOKE ALL ON FUNCTION
  public.transition_business_conversation(uuid,uuid,uuid,text,boolean)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION
  public.transition_business_conversation(uuid,uuid,uuid,text,boolean)
  TO service_role;

COMMIT;
