-- Candidate persistence RPCs missing from the first reviewed schema sequence.
-- Apply only after 20261208_10. Writes stay behind service-role-only RPCs;
-- this migration does not enable routes, dispatch, or scheduler execution.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.business_conversations') IS NULL
     OR to_regclass('public.business_messages') IS NULL
     OR to_regclass('public.business_contacts') IS NULL
     OR to_regclass('public.organization_opportunity_associations') IS NULL
     OR to_regclass('public.business_pricing_lines') IS NULL
     OR to_regclass('public.business_proposal_audit') IS NULL THEN
    RAISE EXCEPTION 'Communication/pricing persistence dependencies are missing';
  END IF;
  IF to_regprocedure('public.open_business_conversation(uuid,uuid,uuid,uuid,text)') IS NOT NULL
     OR to_regprocedure('public.append_business_message(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)') IS NOT NULL
     OR to_regprocedure('public.replace_business_pricing_lines(uuid,uuid,uuid,integer,text,text,jsonb,text)') IS NOT NULL
     OR to_regprocedure('public.create_business_deal_details(uuid,uuid,uuid,uuid,text,jsonb)') IS NOT NULL
     OR to_regprocedure('public.close_business_deal_record(uuid,uuid,uuid,text,text,text)') IS NOT NULL THEN
    RAISE EXCEPTION 'Communication/pricing RPC name collision';
  END IF;
END;
$preflight$;

CREATE FUNCTION public.create_business_deal_details(
  p_organization_id uuid,p_actor_id uuid,p_opportunity_id uuid,p_contact_id uuid,
  p_idempotency_key text,p_data jsonb
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE result_row public.business_deals; existing_row public.business_deals;
BEGIN
  IF pg_catalog.jsonb_typeof(p_data) IS DISTINCT FROM 'object'
     OR length(btrim(coalesce(p_data->>'title','')))=0 THEN
    RAISE EXCEPTION 'deal_title_and_data_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO existing_row FROM public.business_deals
   WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key FOR UPDATE;
  IF FOUND THEN
    IF existing_row.opportunity_id<>p_opportunity_id OR existing_row.contact_id<>p_contact_id
       OR existing_row.data<>p_data THEN
      RAISE EXCEPTION 'deal_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN existing_row;
  END IF;
  PERFORM public.create_business_deal(p_organization_id,p_actor_id,p_opportunity_id,p_contact_id,p_idempotency_key);
  IF p_data ? 'requested_owner_user_id'
     AND nullif(p_data->>'requested_owner_user_id','') IS NOT NULL
     AND NOT EXISTS(SELECT 1 FROM public.business_deals d
       WHERE d.organization_id=p_organization_id AND d.idempotency_key=p_idempotency_key
         AND d.owner_user_id=(p_data->>'requested_owner_user_id')::uuid) THEN
    RAISE EXCEPTION 'requested_owner_must_match_authorized_current_assignment' USING ERRCODE='42501';
  END IF;
  UPDATE public.business_deals SET data=p_data,updated_at=pg_catalog.now()
   WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key
   RETURNING * INTO result_row;
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.close_business_deal_record(
  p_organization_id uuid,p_deal_id uuid,p_actor_id uuid,
  p_outcome text,p_reason text,p_idempotency_key text
) RETURNS public.business_deals
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE result_row public.business_deals;
BEGIN
  IF EXISTS(SELECT 1 FROM public.business_deal_history
      WHERE organization_id=p_organization_id AND deal_id=p_deal_id AND idempotency_key=p_idempotency_key) THEN
    SELECT * INTO result_row FROM public.business_deals
      WHERE organization_id=p_organization_id AND id=p_deal_id;
    RETURN result_row;
  END IF;
  result_row := public.close_business_deal(p_organization_id,p_deal_id,p_actor_id,p_outcome,p_reason,p_idempotency_key);
  UPDATE public.business_deals SET stage=pg_catalog.upper(p_outcome),updated_at=pg_catalog.now()
   WHERE organization_id=p_organization_id AND id=p_deal_id RETURNING * INTO result_row;
  UPDATE public.business_deal_history SET after_state=pg_catalog.to_jsonb(result_row)
   WHERE organization_id=p_organization_id AND deal_id=p_deal_id AND idempotency_key=p_idempotency_key;
  INSERT INTO public.business_deal_activities(organization_id,deal_id,actor_id,activity_type,data)
   VALUES(p_organization_id,p_deal_id,p_actor_id,CASE WHEN p_outcome='won' THEN 'deal_won' ELSE 'deal_lost' END,
     pg_catalog.jsonb_build_object('reason',p_reason));
  RETURN result_row;
END;
$function$;

ALTER TABLE public.business_messages
  ADD COLUMN data jsonb NOT NULL DEFAULT '{}'::jsonb
  CHECK (pg_catalog.jsonb_typeof(data) = 'object');

CREATE FUNCTION public.open_business_conversation(
  p_organization_id uuid, p_actor_id uuid, p_opportunity_id uuid,
  p_contact_id uuid, p_channel text
) RETURNS public.business_conversations
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE actor_role text; assignment_row public.opportunity_assignments;
        result_row public.business_conversations;
BEGIN
  IF p_channel NOT IN ('email','platform','manual') THEN
    RAISE EXCEPTION 'invalid_conversation_channel' USING ERRCODE='22023';
  END IF;
  PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
    p_organization_id::text||':'||p_opportunity_id::text||':'||p_contact_id::text||':'||p_channel,0));
  SELECT role INTO actor_role FROM public.organization_memberships
  WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF actor_role IS NULL OR actor_role NOT IN ('admin','employee') THEN
    RAISE EXCEPTION 'active_member_required' USING ERRCODE='42501';
  END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organization_opportunity_associations
    WHERE organization_id=p_organization_id AND id=p_opportunity_id
      AND eligibility_status='eligible' AND qualifying_status='approved')
     OR NOT EXISTS(SELECT 1 FROM public.business_contacts
       WHERE organization_id=p_organization_id AND id=p_contact_id AND opportunity_id=p_opportunity_id) THEN
    RAISE EXCEPTION 'approved_opportunity_contact_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO assignment_row FROM public.opportunity_assignments
  WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id
    AND is_current AND status='active';
  IF NOT FOUND OR (actor_role<>'admin' AND assignment_row.assigned_to<>p_actor_id
      AND NOT EXISTS(SELECT 1 FROM public.opportunity_assignment_collaborators
        WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id
          AND user_id=p_actor_id)) THEN
    RAISE EXCEPTION 'authorized_assignment_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO result_row FROM public.business_conversations
  WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id
    AND contact_id=p_contact_id AND channel=p_channel AND status NOT IN ('closed','opted_out')
  ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
  IF FOUND THEN RETURN result_row; END IF;
  INSERT INTO public.business_conversations(organization_id,opportunity_id,contact_id,owner_user_id,channel)
  VALUES(p_organization_id,p_opportunity_id,p_contact_id,assignment_row.assigned_to,p_channel)
  RETURNING * INTO result_row;
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.append_business_message(
  p_organization_id uuid, p_actor_id uuid, p_conversation_id uuid,
  p_message_id uuid, p_direction text, p_kind text, p_delivery_status text,
  p_idempotency_key text, p_data jsonb
) RETURNS public.business_messages
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE actor_role text; conversation_row public.business_conversations;
        existing_row public.business_messages; result_row public.business_messages;
        message_body text;
BEGIN
  IF p_direction NOT IN ('inbound','outbound')
     OR p_delivery_status NOT IN ('draft','dry_run_sent','sent','delivered','failed','manual_pending','manual_sent','received')
     OR length(btrim(coalesce(p_idempotency_key,'')))=0
     OR pg_catalog.jsonb_typeof(p_data) IS DISTINCT FROM 'object'
     OR length(coalesce(p_data->>'body',''))=0 THEN
    RAISE EXCEPTION 'valid_message_fields_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO conversation_row FROM public.business_conversations
  WHERE organization_id=p_organization_id AND id=p_conversation_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'conversation_not_found' USING ERRCODE='P0002'; END IF;
  IF p_data->>'opportunity_id' IS DISTINCT FROM conversation_row.opportunity_id::text
     OR p_data->>'contact_id' IS DISTINCT FROM conversation_row.contact_id::text
     OR p_data->>'channel' IS DISTINCT FROM conversation_row.channel THEN
    RAISE EXCEPTION 'message_conversation_relationship_mismatch' USING ERRCODE='23514';
  END IF;
  SELECT role INTO actor_role FROM public.organization_memberships
  WHERE organization_id=p_organization_id AND user_id=p_actor_id AND status='active';
  IF actor_role IS NULL OR actor_role NOT IN ('admin','employee')
     OR (actor_role='employee' AND conversation_row.owner_user_id<>p_actor_id) THEN
    RAISE EXCEPTION 'conversation_owner_or_admin_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO existing_row FROM public.business_messages
  WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF existing_row.conversation_id<>p_conversation_id OR existing_row.actor_id IS DISTINCT FROM p_actor_id
       OR existing_row.direction<>p_direction OR existing_row.kind<>p_kind
       OR existing_row.data<>p_data THEN
      RAISE EXCEPTION 'message_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN existing_row;
  END IF;
  message_body := p_data->>'body';
  INSERT INTO public.business_messages(organization_id,id,conversation_id,actor_id,direction,kind,
    delivery_status,idempotency_key,body,provider_message_id,data)
  VALUES(p_organization_id,coalesce(p_message_id,pg_catalog.gen_random_uuid()),p_conversation_id,
    p_actor_id,p_direction,p_kind,p_delivery_status,p_idempotency_key,message_body,
    p_data->>'external_message_id',p_data)
  RETURNING * INTO result_row;
  UPDATE public.business_conversations SET updated_at=pg_catalog.now(),
    data=data||CASE WHEN p_direction='outbound' THEN pg_catalog.jsonb_build_object('last_outbound_at',pg_catalog.now())
      WHEN p_direction='inbound' THEN pg_catalog.jsonb_build_object('last_inbound_at',pg_catalog.now()) ELSE '{}'::jsonb END
  WHERE organization_id=p_organization_id AND id=p_conversation_id;
  RETURN result_row;
END;
$function$;

CREATE FUNCTION public.replace_business_pricing_lines(
  p_organization_id uuid, p_actor_id uuid, p_proposal_id uuid,
  p_version integer, p_currency text, p_pricing_type text,
  p_lines jsonb, p_idempotency_key text
) RETURNS SETOF public.business_pricing_lines
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE proposal_row public.business_proposals; deal_row public.business_deals;
        actor_role text; line jsonb; prior public.business_proposal_audit;
BEGIN
  p_currency := pg_catalog.upper(pg_catalog.btrim(p_currency));
  IF pg_catalog.jsonb_typeof(p_lines) IS DISTINCT FROM 'array'
     OR p_currency !~ '^[A-Z]{3}$'
     OR p_pricing_type NOT IN ('fixed','hourly','milestone','custom')
     OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
    RAISE EXCEPTION 'pricing_lines_and_key_required' USING ERRCODE='22023';
  END IF;
  SELECT * INTO proposal_row FROM public.business_proposals
   WHERE organization_id=p_organization_id AND id=p_proposal_id FOR UPDATE;
  IF NOT FOUND OR proposal_row.current_version<>p_version OR proposal_row.status<>'DRAFT'
     OR proposal_row.pricing_status NOT IN ('NOT_SUBMITTED','REJECTED','CHANGES_REQUESTED') THEN
    RAISE EXCEPTION 'mutable_draft_proposal_required' USING ERRCODE='42501';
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
    IF prior.proposal_id<>p_proposal_id OR prior.actor_id<>p_actor_id OR prior.action<>'pricing_replaced' THEN
      RAISE EXCEPTION 'pricing_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN QUERY SELECT * FROM public.business_pricing_lines
      WHERE organization_id=p_organization_id AND proposal_id=p_proposal_id AND version=p_version;
    RETURN;
  END IF;
  IF EXISTS(SELECT 1 FROM public.business_pricing_approvals
      WHERE organization_id=p_organization_id AND proposal_id=p_proposal_id AND version=p_version) THEN
    RAISE EXCEPTION 'pricing_version_already_submitted' USING ERRCODE='42501';
  END IF;
  DELETE FROM public.business_pricing_lines
   WHERE organization_id=p_organization_id AND proposal_id=p_proposal_id AND version=p_version;
  UPDATE public.business_proposals SET currency=p_currency,
    data=data||pg_catalog.jsonb_build_object('pricing_type',p_pricing_type),
    pricing_status='NOT_SUBMITTED',updated_at=pg_catalog.now()
   WHERE organization_id=p_organization_id AND id=p_proposal_id;
  FOR line IN SELECT value FROM pg_catalog.jsonb_array_elements(p_lines) LOOP
    IF pg_catalog.jsonb_typeof(line)<>'object'
       OR length(btrim(coalesce(line->>'item_name','')))=0
       OR coalesce((line->>'quantity')::numeric,0)<=0
       OR coalesce((line->>'unit_price')::numeric,-1)<0
       OR coalesce((line->>'discount_percent')::numeric,-1) NOT BETWEEN 0 AND 100
       OR coalesce((line->>'tax_rate')::numeric,-1) NOT BETWEEN 0 AND 100 THEN
      RAISE EXCEPTION 'invalid_pricing_line' USING ERRCODE='22023';
    END IF;
    INSERT INTO public.business_pricing_lines(organization_id,proposal_id,version,item_name,
      quantity,unit_price,discount_percent,tax_rate,line_data)
    VALUES(p_organization_id,p_proposal_id,p_version,line->>'item_name',(line->>'quantity')::numeric,
      (line->>'unit_price')::numeric,(line->>'discount_percent')::numeric,(line->>'tax_rate')::numeric,
      coalesce(line-'item_name'-'quantity'-'unit_price'-'discount_percent'-'tax_rate','{}'::jsonb));
  END LOOP;
  INSERT INTO public.business_proposal_audit(organization_id,proposal_id,actor_id,action,
    before_state,after_state,idempotency_key)
  VALUES(p_organization_id,p_proposal_id,p_actor_id,'pricing_replaced',NULL,
    pg_catalog.jsonb_build_object('version',p_version,'line_count',pg_catalog.jsonb_array_length(p_lines)),p_idempotency_key);
  RETURN QUERY SELECT * FROM public.business_pricing_lines
    WHERE organization_id=p_organization_id AND proposal_id=p_proposal_id AND version=p_version;
END;
$function$;

REVOKE ALL ON FUNCTION public.open_business_conversation(uuid,uuid,uuid,uuid,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.append_business_message(uuid,uuid,uuid,uuid,text,text,text,text,jsonb) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.replace_business_pricing_lines(uuid,uuid,uuid,integer,text,text,jsonb,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.open_business_conversation(uuid,uuid,uuid,uuid,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.append_business_message(uuid,uuid,uuid,uuid,text,text,text,text,jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.replace_business_pricing_lines(uuid,uuid,uuid,integer,text,text,jsonb,text) TO service_role;
REVOKE ALL ON FUNCTION public.create_business_deal_details(uuid,uuid,uuid,uuid,text,jsonb) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.close_business_deal_record(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.create_business_deal_details(uuid,uuid,uuid,uuid,text,jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.close_business_deal_record(uuid,uuid,uuid,text,text,text) TO service_role;
COMMIT;
