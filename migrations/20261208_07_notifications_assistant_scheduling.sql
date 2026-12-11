-- Durable tenant notifications, assistant conversations, and schedule config.
-- Depends on 20261207_03, 20261207_04, 20261207_05, and 20261208_06. No scheduler is started.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.organizations') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL
       OR to_regclass('public.knowledge_document_versions') IS NULL THEN
        RAISE EXCEPTION 'Notification/assistant/scheduling dependencies are missing';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(ARRAY[
        'business_notification_events','business_notification_recipients',
        'assistant_conversations','assistant_messages','assistant_message_sources',
        'organization_schedule_configs','organization_schedule_config_history'
    ]) AS target(name) WHERE to_regclass(format('public.%I', target.name)) IS NOT NULL) THEN
        RAISE EXCEPTION 'Notification/assistant/scheduling target relation collision';
    END IF;
END;
$preflight$;

CREATE TABLE public.business_notification_events (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    event_key text NOT NULL,
    category text NOT NULL CHECK (category IN (
        'assignment','assignment_queue','reassignment','follow_up','reminder','escalation',
        'chat_escalation','deal_update','pricing_approval','proposal'
    )),
    resource_type text,
    resource_id uuid,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(payload)='object'),
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, event_key),
    FOREIGN KEY (organization_id, created_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX business_notification_events_org_created_idx
    ON public.business_notification_events (organization_id, created_at DESC);

CREATE TABLE public.business_notification_recipients (
    organization_id uuid NOT NULL,
    event_id uuid NOT NULL,
    user_id uuid NOT NULL,
    read_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, event_id, user_id),
    FOREIGN KEY (organization_id, event_id)
        REFERENCES public.business_notification_events(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX business_notification_recipient_unread_idx
    ON public.business_notification_recipients (organization_id, user_id, created_at DESC)
    WHERE read_at IS NULL;

CREATE TABLE public.assistant_conversations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    user_id uuid NOT NULL,
    title text NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id),
    FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX assistant_conversations_owner_idx
    ON public.assistant_conversations (organization_id, user_id, updated_at DESC);

CREATE TABLE public.assistant_messages (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('user','assistant','system')),
    content text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(metadata)='object'),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, id), UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id, conversation_id)
        REFERENCES public.assistant_conversations(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX assistant_messages_conversation_idx
    ON public.assistant_messages (organization_id, conversation_id, created_at);

CREATE TABLE public.assistant_message_sources (
    organization_id uuid NOT NULL,
    message_id uuid NOT NULL,
    document_id uuid NOT NULL,
    document_version_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, message_id, document_version_id),
    FOREIGN KEY (organization_id, message_id)
        REFERENCES public.assistant_messages(organization_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (document_version_id, document_id, organization_id)
        REFERENCES public.knowledge_document_versions(id, document_id, organization_id) ON DELETE RESTRICT
);

CREATE TABLE public.organization_schedule_configs (
    organization_id uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE RESTRICT,
    -- This is user configuration only; no worker reads/executes it until a
    -- separately reviewed operational activation gate is implemented.
    enabled boolean NOT NULL DEFAULT false,
    timezone_name text NOT NULL DEFAULT 'UTC',
    configuration jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (pg_catalog.jsonb_typeof(configuration)='object'),
    updated_by uuid NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, updated_by)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE TABLE public.organization_schedule_config_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('created','updated')),
    before_state jsonb,
    after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
    idempotency_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, idempotency_key),
    FOREIGN KEY (organization_id) REFERENCES public.organizations(id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_id) REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);

ALTER TABLE public.business_notification_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.business_notification_recipients ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assistant_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assistant_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.assistant_message_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_schedule_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_schedule_config_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.business_notification_events FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.business_notification_recipients FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.assistant_conversations FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.assistant_messages FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.assistant_message_sources FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.organization_schedule_configs FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.organization_schedule_config_history FOR ALL TO anon, authenticated USING(false) WITH CHECK(false);
REVOKE ALL ON public.business_notification_events, public.business_notification_recipients,
    public.assistant_conversations, public.assistant_messages, public.assistant_message_sources,
    public.organization_schedule_configs, public.organization_schedule_config_history FROM PUBLIC, anon, authenticated, service_role;

GRANT SELECT ON public.business_notification_events TO service_role;
GRANT SELECT ON public.business_notification_recipients TO service_role;
GRANT SELECT ON public.assistant_conversations TO service_role;
GRANT SELECT ON public.assistant_messages, public.assistant_message_sources TO service_role;
GRANT SELECT ON public.organization_schedule_configs, public.organization_schedule_config_history TO service_role;

CREATE FUNCTION public.create_business_notification(
    p_organization_id uuid, p_actor_id uuid, p_event_key text, p_category text,
    p_resource_type text, p_resource_id uuid, p_payload jsonb,
    p_recipient_ids uuid[], p_team_id uuid DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE event_id uuid; recipient uuid; required_capability text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active') THEN
      RAISE EXCEPTION 'active_actor_membership_required' USING ERRCODE='42501'; END IF;
    IF p_category NOT IN ('assignment','assignment_queue','reassignment','follow_up','reminder',
       'escalation','chat_escalation','deal_update','pricing_approval','proposal')
       OR coalesce(array_length(p_recipient_ids,1),0)=0 THEN
      RAISE EXCEPTION 'authorized_recipient_required' USING ERRCODE='22023'; END IF;
    required_capability := CASE p_category
       WHEN 'pricing_approval' THEN 'pricing_approval_review'
       WHEN 'escalation' THEN 'escalation_recipient'
       WHEN 'chat_escalation' THEN 'escalation_recipient'
       WHEN 'assignment_queue' THEN 'assignment_queue_review'
       WHEN 'assignment' THEN 'assignment_recipient'
       WHEN 'reassignment' THEN 'assignment_recipient'
       WHEN 'follow_up' THEN 'follow_up_recipient'
       WHEN 'deal_update' THEN 'deal_update_recipient'
       ELSE NULL END;
    SELECT id INTO event_id FROM public.business_notification_events
      WHERE organization_id=p_organization_id AND event_key=p_event_key;
    IF event_id IS NOT NULL THEN RETURN event_id; END IF;
    INSERT INTO public.business_notification_events(organization_id,event_key,category,resource_type,resource_id,payload,created_by)
      VALUES(p_organization_id,p_event_key,p_category,p_resource_type,p_resource_id,coalesce(p_payload,'{}'::jsonb),p_actor_id)
      RETURNING id INTO event_id;
    FOREACH recipient IN ARRAY p_recipient_ids LOOP
      IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
          WHERE m.organization_id=p_organization_id AND m.user_id=recipient AND m.status='active') THEN
        RAISE EXCEPTION 'notification_recipient_not_active' USING ERRCODE='42501'; END IF;
      IF p_team_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.team_memberships tm
          WHERE tm.organization_id=p_organization_id AND tm.team_id=p_team_id AND tm.user_id=recipient AND tm.status='active') THEN
        RAISE EXCEPTION 'notification_recipient_outside_team' USING ERRCODE='42501'; END IF;
      IF required_capability IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.organization_member_capabilities c
          WHERE c.organization_id=p_organization_id AND c.user_id=recipient AND c.capability=required_capability) THEN
        RAISE EXCEPTION 'notification_recipient_capability_required' USING ERRCODE='42501'; END IF;
      INSERT INTO public.business_notification_recipients(organization_id,event_id,user_id)
        VALUES(p_organization_id,event_id,recipient) ON CONFLICT DO NOTHING;
    END LOOP;
    RETURN event_id;
END;
$function$;

CREATE FUNCTION public.append_assistant_message(
    p_organization_id uuid, p_user_id uuid, p_conversation_id uuid,
    p_role text, p_content text, p_idempotency_key text,
    p_sources jsonb DEFAULT '[]'::jsonb, p_metadata jsonb DEFAULT '{}'::jsonb
) RETURNS public.assistant_messages
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE conversation_row public.assistant_conversations; message_row public.assistant_messages;
        source_row jsonb;
BEGIN
    SELECT * INTO conversation_row FROM public.assistant_conversations
      WHERE organization_id=p_organization_id AND user_id=p_user_id AND id=p_conversation_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'conversation_not_found' USING ERRCODE='P0002'; END IF;
    IF p_role NOT IN ('user','assistant') OR pg_catalog.jsonb_typeof(p_sources) <> 'array'
       OR pg_catalog.jsonb_typeof(p_metadata) <> 'object' THEN
      RAISE EXCEPTION 'invalid_assistant_message' USING ERRCODE='22023'; END IF;
    INSERT INTO public.assistant_messages(organization_id,conversation_id,user_id,role,content,idempotency_key,metadata)
      VALUES(p_organization_id,p_conversation_id,p_user_id,p_role,p_content,p_idempotency_key,p_metadata)
      ON CONFLICT(organization_id,idempotency_key) DO NOTHING;
    SELECT * INTO message_row FROM public.assistant_messages
      WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key AND user_id=p_user_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'message_idempotency_conflict' USING ERRCODE='23505'; END IF;
    FOR source_row IN SELECT value FROM pg_catalog.jsonb_array_elements(p_sources) LOOP
      IF NOT EXISTS (SELECT 1 FROM public.knowledge_document_versions v
        JOIN public.knowledge_documents d ON d.id=v.document_id AND d.organization_id=v.organization_id
        WHERE v.organization_id=p_organization_id AND v.id=(source_row->>'version_id')::uuid
          AND d.id=(source_row->>'document_id')::uuid AND d.status='active'
          AND v.processing_status='completed' AND v.approval_status='approved') THEN
        RAISE EXCEPTION 'approved_knowledge_source_required' USING ERRCODE='42501'; END IF;
      INSERT INTO public.assistant_message_sources(organization_id,message_id,document_id,document_version_id)
        VALUES(p_organization_id,message_row.id,(source_row->>'document_id')::uuid,(source_row->>'version_id')::uuid)
        ON CONFLICT DO NOTHING;
    END LOOP;
    UPDATE public.assistant_conversations SET updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_conversation_id AND user_id=p_user_id;
    RETURN message_row;
END;
$function$;

CREATE FUNCTION public.create_assistant_conversation(
    p_organization_id uuid, p_user_id uuid, p_conversation_id uuid, p_title text
) RETURNS public.assistant_conversations
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE result_row public.assistant_conversations;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_user_id AND m.status='active') THEN
      RAISE EXCEPTION 'active_conversation_owner_required' USING ERRCODE='42501'; END IF;
    INSERT INTO public.assistant_conversations(organization_id,user_id,id,title)
      VALUES(p_organization_id,p_user_id,p_conversation_id,coalesce(nullif(btrim(p_title),''),'Conversation'))
      ON CONFLICT(organization_id,id) DO NOTHING;
    SELECT * INTO result_row FROM public.assistant_conversations
      WHERE organization_id=p_organization_id AND id=p_conversation_id AND user_id=p_user_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'conversation_id_conflict' USING ERRCODE='23505'; END IF;
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.save_organization_schedule_config(
    p_organization_id uuid, p_actor_id uuid, p_timezone text,
    p_configuration jsonb, p_enabled boolean DEFAULT false, p_idempotency_key text DEFAULT NULL
) RETURNS public.organization_schedule_configs
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE result_row public.organization_schedule_configs; previous_row public.organization_schedule_configs;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
      RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
    IF p_idempotency_key IS NULL OR length(btrim(p_idempotency_key))=0 THEN
      RAISE EXCEPTION 'schedule_idempotency_key_required' USING ERRCODE='22023'; END IF;
    IF EXISTS(SELECT 1 FROM public.organization_schedule_config_history h
      WHERE h.organization_id=p_organization_id AND h.idempotency_key=p_idempotency_key) THEN
      SELECT * INTO result_row FROM public.organization_schedule_configs WHERE organization_id=p_organization_id;
      RETURN result_row;
    END IF;
    SELECT * INTO previous_row FROM public.organization_schedule_configs WHERE organization_id=p_organization_id FOR UPDATE;
    INSERT INTO public.organization_schedule_configs(organization_id,enabled,timezone_name,configuration,updated_by)
      VALUES(p_organization_id,coalesce(p_enabled,false),p_timezone,coalesce(p_configuration,'{}'::jsonb),p_actor_id)
      ON CONFLICT(organization_id) DO UPDATE SET enabled=EXCLUDED.enabled,timezone_name=EXCLUDED.timezone_name,
        configuration=EXCLUDED.configuration,updated_by=EXCLUDED.updated_by,updated_at=pg_catalog.now()
      RETURNING * INTO result_row;
    INSERT INTO public.organization_schedule_config_history(organization_id,actor_id,action,before_state,after_state,idempotency_key)
      VALUES(p_organization_id,p_actor_id,CASE WHEN previous_row.organization_id IS NULL THEN 'created' ELSE 'updated' END,
        CASE WHEN previous_row.organization_id IS NULL THEN NULL ELSE pg_catalog.to_jsonb(previous_row) END,
        pg_catalog.to_jsonb(result_row),p_idempotency_key);
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.mark_business_notification_read(
    p_organization_id uuid, p_user_id uuid, p_event_id uuid
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE changed integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_user_id AND m.status='active') THEN
      RAISE EXCEPTION 'active_recipient_membership_required' USING ERRCODE='42501';
    END IF;
    UPDATE public.business_notification_recipients
      SET read_at=coalesce(read_at,pg_catalog.now())
      WHERE organization_id=p_organization_id AND event_id=p_event_id AND user_id=p_user_id;
    GET DIAGNOSTICS changed = ROW_COUNT;
    RETURN changed > 0;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.append_assistant_message(uuid,uuid,uuid,text,text,text,jsonb,jsonb) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.create_assistant_conversation(uuid,uuid,uuid,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.save_organization_schedule_config(uuid,uuid,text,jsonb,boolean,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.mark_business_notification_read(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.append_assistant_message(uuid,uuid,uuid,text,text,text,jsonb,jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_assistant_conversation(uuid,uuid,uuid,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.save_organization_schedule_config(uuid,uuid,text,jsonb,boolean,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.mark_business_notification_read(uuid,uuid,uuid) TO service_role;

COMMIT;
