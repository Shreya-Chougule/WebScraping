-- Forward-only candidate: multi-Admin management and opt-in email delivery.
-- Depends on migrations 03, 16, 34, 35 and 36. Hosted execution requires
-- separate owner approval. No email is sent by this migration.
BEGIN;

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR pg_catalog.to_regclass('public.organizations') IS NULL
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('public.organization_invitations') IS NULL
       OR pg_catalog.to_regclass('public.membership_audit') IS NULL
       OR pg_catalog.to_regclass('public.business_notification_recipients') IS NULL
       OR pg_catalog.to_regprocedure('public.change_organization_membership(uuid,uuid,uuid,text,text,text)') IS NULL
       OR pg_catalog.to_regprocedure('public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)') IS NULL
       OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='service_role') THEN
        RAISE EXCEPTION 'multi_admin_email_delivery_dependencies_missing';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
        WHERE attrelid='public.organization_invitations'::regclass
          AND attname IN ('email_delivery_status','email_provider_reference','email_delivery_attempts','email_delivery_updated_at')
          AND NOT attisdropped
    ) OR pg_catalog.to_regclass('public.organization_member_email_preferences') IS NOT NULL
      OR EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
        WHERE attrelid='public.business_notification_recipients'::regclass
          AND attname IN ('email_delivery_status','email_provider_reference','email_delivery_attempts','email_delivery_updated_at')
          AND NOT attisdropped
      ) THEN
        RAISE EXCEPTION 'multi_admin_email_delivery_object_collision';
    END IF;
END;
$preflight$;

ALTER TABLE public.organization_invitations
    DROP CONSTRAINT organization_invitations_role_check,
    ADD CONSTRAINT organization_invitations_role_check
        CHECK (role IN ('admin','employee','team_manager','viewer')),
    ADD COLUMN email_delivery_status text NOT NULL DEFAULT 'manual_pending'
        CHECK (email_delivery_status IN ('manual_pending','accepted','failed')),
    ADD COLUMN email_provider_reference text,
    ADD COLUMN email_delivery_attempts integer NOT NULL DEFAULT 0
        CHECK (email_delivery_attempts >= 0),
    ADD COLUMN email_delivery_updated_at timestamptz;

ALTER TABLE public.business_notification_recipients
    ADD COLUMN email_delivery_status text NOT NULL DEFAULT 'not_requested'
        CHECK (email_delivery_status IN ('not_requested','accepted','failed','skipped')),
    ADD COLUMN email_provider_reference text,
    ADD COLUMN email_delivery_attempts integer NOT NULL DEFAULT 0
        CHECK (email_delivery_attempts >= 0),
    ADD COLUMN email_delivery_updated_at timestamptz;

-- The new invitation RPCs must remain inside the existing append-only audit
-- contract. Retry and provider result events are invitation-scoped.
ALTER TABLE public.membership_audit
    DROP CONSTRAINT membership_audit_action_check,
    DROP CONSTRAINT membership_audit_target_shape,
    ADD CONSTRAINT membership_audit_action_check CHECK (action IN (
        'owner_bootstrap','invitation_created','invitation_accepted',
        'membership_updated','invitation_revoked','invitation_delivery_retry',
        'invitation_email_delivery_updated'
    )),
    ADD CONSTRAINT membership_audit_target_shape CHECK (
        (action IN ('invitation_created','invitation_revoked','invitation_delivery_retry','invitation_email_delivery_updated')
            AND invitation_id IS NOT NULL AND target_membership_id IS NULL)
        OR (action IN ('owner_bootstrap','invitation_accepted','membership_updated')
            AND target_membership_id IS NOT NULL AND invitation_id IS NULL)
    );

ALTER TABLE public.business_notification_events
    DROP CONSTRAINT business_notification_events_category_check,
    ADD CONSTRAINT business_notification_events_category_check
        CHECK (category IN (
            'assignment','assignment_queue','reassignment','follow_up','reminder','escalation',
            'chat_escalation','deal_update','pricing_approval','proposal',
            'qualification_review','workflow_summary'
        ));

CREATE OR REPLACE FUNCTION public.create_business_notification(
    p_organization_id uuid, p_actor_id uuid, p_event_key text, p_category text,
    p_resource_type text, p_resource_id uuid, p_payload jsonb,
    p_recipient_ids uuid[], p_team_id uuid DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE event_id uuid; recipient uuid; required_capability text; recipient_role text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active') THEN
      RAISE EXCEPTION 'active_actor_membership_required' USING ERRCODE='42501'; END IF;
    IF p_category NOT IN ('assignment','assignment_queue','reassignment','follow_up','reminder',
       'escalation','chat_escalation','deal_update','pricing_approval','proposal',
       'qualification_review','workflow_summary')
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
      SELECT m.role INTO recipient_role FROM public.organization_memberships m
       WHERE m.organization_id=p_organization_id AND m.user_id=recipient AND m.status='active';
      IF recipient_role IS NULL THEN
        RAISE EXCEPTION 'notification_recipient_not_active' USING ERRCODE='42501'; END IF;
      IF p_category='qualification_review' AND recipient_role<>'admin' THEN
        RAISE EXCEPTION 'qualification_review_admin_required' USING ERRCODE='42501'; END IF;
      IF p_category='workflow_summary' AND recipient<>p_actor_id THEN
        RAISE EXCEPTION 'workflow_summary_requester_required' USING ERRCODE='42501'; END IF;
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

CREATE TABLE public.organization_member_email_preferences (
    organization_id uuid NOT NULL,
    user_id uuid NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id,user_id),
    FOREIGN KEY (organization_id,user_id)
        REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);
ALTER TABLE public.organization_member_email_preferences ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.organization_member_email_preferences
    FOR ALL TO anon,authenticated USING (false) WITH CHECK (false);
REVOKE ALL ON TABLE public.organization_member_email_preferences FROM PUBLIC,anon,authenticated;
GRANT SELECT ON TABLE public.organization_member_email_preferences TO service_role;

CREATE OR REPLACE FUNCTION public.change_organization_membership(
    p_organization_id uuid,
    p_membership_id uuid,
    p_actor_user_id uuid,
    p_new_role text,
    p_new_status text,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE
    actor_membership_id uuid;
    target_user_id uuid;
    old_role text;
    old_status text;
BEGIN
    IF p_organization_id IS NULL OR p_membership_id IS NULL OR p_actor_user_id IS NULL
       OR p_new_role NOT IN ('admin','employee','team_manager','viewer')
       OR p_new_status NOT IN ('active','inactive','suspended')
       OR p_new_role IS NULL OR p_new_status IS NULL
       OR (p_correlation_id IS NOT NULL AND
           (length(p_correlation_id) NOT BETWEEN 1 AND 100 OR p_correlation_id ~ '[[:cntrl:]]')) THEN
        RAISE EXCEPTION 'invalid_membership_change' USING ERRCODE='22023';
    END IF;

    -- The organization row is the serialization lock for every role/status
    -- mutation. Concurrent demotions and suspensions cannot both observe a
    -- stale two-Admin state and remove the final active administrator.
    PERFORM 1 FROM public.organizations o
     WHERE o.id=p_organization_id AND o.status='active' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE='42501';
    END IF;
    SELECT m.id INTO actor_membership_id
      FROM public.organization_memberships m
     WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_user_id
       AND m.role='admin' AND m.status='active' FOR UPDATE;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE='42501';
    END IF;
    SELECT m.user_id,m.role,m.status INTO target_user_id,old_role,old_status
      FROM public.organization_memberships m
     WHERE m.organization_id=p_organization_id AND m.id=p_membership_id FOR UPDATE;
    IF target_user_id IS NULL THEN
        RAISE EXCEPTION 'membership_not_found' USING ERRCODE='P0002';
    END IF;
    UPDATE public.organization_memberships
       SET role=p_new_role,status=p_new_status,updated_at=pg_catalog.now()
     WHERE organization_id=p_organization_id AND id=p_membership_id;
    UPDATE public.team_memberships
       SET status='inactive',updated_at=pg_catalog.now()
     WHERE organization_id=p_organization_id AND user_id=target_user_id AND status='active'
       AND (p_new_status<>'active'
            OR (role='manager' AND p_new_role<>'team_manager')
            OR (role='member' AND p_new_role<>'employee'));
    IF NOT EXISTS (SELECT 1 FROM public.organization_memberships m
                    WHERE m.organization_id=p_organization_id AND m.role='admin' AND m.status='active') THEN
        RAISE EXCEPTION 'organization_must_retain_active_admin' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.membership_audit(
        organization_id,target_membership_id,actor_type,actor_user_id,action,
        before_values,after_values,correlation_id
    ) VALUES (
        p_organization_id,p_membership_id,'user',p_actor_user_id,'membership_updated',
        pg_catalog.jsonb_build_object('role',old_role,'status',old_status),
        pg_catalog.jsonb_build_object('role',p_new_role,'status',p_new_status),p_correlation_id
    );
    RETURN p_membership_id;
END;
$function$;

CREATE OR REPLACE FUNCTION public.create_organization_invitation(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_email text,
    p_role text,
    p_token_digest text,
    p_expires_at timestamptz,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE actor_membership_id uuid; invitation_id uuid;
BEGIN
    IF p_role='team_manager' THEN
        -- Migration 34 keeps this legacy RPC from bypassing the scoped team
        -- invitation path. Preserve that guard when Admin invitations are added.
        RAISE EXCEPTION 'team_manager_invitations_require_scoped_team_rpc' USING ERRCODE='23514';
    END IF;
    IF p_organization_id IS NULL OR p_actor_user_id IS NULL
       OR p_email IS NULL OR length(pg_catalog.btrim(p_email)) NOT BETWEEN 3 AND 254
       OR p_email ~ '[[:cntrl:]]' OR p_email !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
       OR p_role NOT IN ('admin','employee','viewer') OR p_role IS NULL
       OR p_token_digest IS NULL OR p_token_digest !~ '^[0-9a-f]{64}$'
       OR p_expires_at IS NULL OR p_expires_at<=pg_catalog.clock_timestamp()
       OR (p_correlation_id IS NOT NULL AND
           (length(p_correlation_id) NOT BETWEEN 1 AND 100 OR p_correlation_id ~ '[[:cntrl:]]')) THEN
        RAISE EXCEPTION 'invalid_organization_invitation' USING ERRCODE='22023';
    END IF;
    PERFORM 1 FROM public.organizations o
     WHERE o.id=p_organization_id AND o.status='active' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE='42501';
    END IF;
    SELECT m.id INTO actor_membership_id FROM public.organization_memberships m
     WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_user_id
       AND m.role='admin' AND m.status='active' FOR UPDATE;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE='42501';
    END IF;
    INSERT INTO public.organization_invitations(
        organization_id,email,role,token_digest,expires_at,invited_by_membership_id
    ) VALUES (
        p_organization_id,pg_catalog.lower(pg_catalog.btrim(p_email)),p_role,p_token_digest,p_expires_at,actor_membership_id
    ) RETURNING id INTO invitation_id;
    INSERT INTO public.membership_audit(
        organization_id,invitation_id,actor_type,actor_user_id,action,after_values,correlation_id
    ) VALUES (
        p_organization_id,invitation_id,'user',p_actor_user_id,'invitation_created',
        pg_catalog.jsonb_build_object('email',pg_catalog.lower(pg_catalog.btrim(p_email)),
            'role',p_role,'expires_at',p_expires_at),p_correlation_id
    );
    RETURN invitation_id;
END;
$function$;

CREATE FUNCTION public.rotate_organization_invitation_token(
    p_organization_id uuid,p_actor_user_id uuid,p_invitation_id uuid,
    p_token_digest text,p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE invitation_role text;
BEGIN
    IF p_token_digest IS NULL OR p_token_digest !~ '^[0-9a-f]{64}$' OR p_invitation_id IS NULL THEN
        RAISE EXCEPTION 'invalid_invitation_delivery_retry' USING ERRCODE='22023';
    END IF;
    PERFORM 1 FROM public.organizations o WHERE o.id=p_organization_id AND o.status='active' FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m
        WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_user_id
          AND m.status='active' AND m.role='admin') THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE='42501';
    END IF;
    UPDATE public.organization_invitations i
       SET token_digest=p_token_digest,email_delivery_status='manual_pending',
           email_provider_reference=NULL,updated_at=pg_catalog.now(),email_delivery_updated_at=pg_catalog.now()
     WHERE i.organization_id=p_organization_id AND i.id=p_invitation_id
       AND i.status='pending' AND i.expires_at>pg_catalog.clock_timestamp()
     RETURNING i.role INTO invitation_role;
    IF invitation_role IS NULL THEN
        RAISE EXCEPTION 'pending_invitation_not_found' USING ERRCODE='P0002';
    END IF;
    INSERT INTO public.membership_audit(
        organization_id,invitation_id,actor_type,actor_user_id,action,after_values,correlation_id
    ) VALUES (p_organization_id,p_invitation_id,'user',p_actor_user_id,'invitation_delivery_retry',
        pg_catalog.jsonb_build_object('role',invitation_role,'token_rotated',true),p_correlation_id);
    RETURN p_invitation_id;
END;
$function$;

CREATE FUNCTION public.record_organization_invitation_email_delivery(
    p_organization_id uuid,p_actor_user_id uuid,p_invitation_id uuid,
    p_delivery_status text,p_provider_reference text DEFAULT NULL,p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
BEGIN
    IF p_delivery_status NOT IN ('accepted','failed','manual_pending') OR p_delivery_status IS NULL
       OR (p_provider_reference IS NOT NULL AND length(p_provider_reference)>200) THEN
        RAISE EXCEPTION 'invalid_invitation_email_delivery_status' USING ERRCODE='22023';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m
        ON m.organization_id=o.id WHERE o.id=p_organization_id AND o.status='active'
        AND m.user_id=p_actor_user_id AND m.role='admin' AND m.status='active') THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE='42501';
    END IF;
    UPDATE public.organization_invitations i SET
        email_delivery_status=p_delivery_status,
        email_provider_reference=CASE WHEN p_delivery_status='accepted' THEN p_provider_reference ELSE NULL END,
        email_delivery_attempts=email_delivery_attempts+CASE WHEN p_delivery_status IN ('accepted','failed') THEN 1 ELSE 0 END,
        email_delivery_updated_at=pg_catalog.now(),updated_at=pg_catalog.now()
     WHERE i.organization_id=p_organization_id AND i.id=p_invitation_id
       AND i.status='pending' AND i.expires_at>pg_catalog.clock_timestamp();
    IF NOT FOUND THEN RAISE EXCEPTION 'pending_invitation_not_found' USING ERRCODE='P0002'; END IF;
    INSERT INTO public.membership_audit(
        organization_id,invitation_id,actor_type,actor_user_id,action,after_values,correlation_id
    ) VALUES (p_organization_id,p_invitation_id,'user',p_actor_user_id,'invitation_email_delivery_updated',
        pg_catalog.jsonb_build_object('delivery_status',p_delivery_status,
            'provider_reference',p_provider_reference),p_correlation_id);
    RETURN p_invitation_id;
END;
$function$;

CREATE FUNCTION public.set_own_organization_email_preference(
    p_organization_id uuid,p_user_id uuid,p_enabled boolean
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
BEGIN
    IF p_organization_id IS NULL OR p_user_id IS NULL OR p_enabled IS NULL
       OR NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m
         ON m.organization_id=o.id WHERE o.id=p_organization_id AND o.status='active'
         AND m.user_id=p_user_id AND m.status='active') THEN
        RAISE EXCEPTION 'active_organization_membership_required' USING ERRCODE='42501';
    END IF;
    INSERT INTO public.organization_member_email_preferences(organization_id,user_id,enabled,updated_at)
      VALUES(p_organization_id,p_user_id,p_enabled,pg_catalog.now())
    ON CONFLICT(organization_id,user_id) DO UPDATE SET enabled=EXCLUDED.enabled,updated_at=EXCLUDED.updated_at;
    RETURN p_enabled;
END;
$function$;

CREATE FUNCTION public.get_own_organization_email_preference(
    p_organization_id uuid,p_user_id uuid
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE enabled_value boolean;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m
         ON m.organization_id=o.id WHERE o.id=p_organization_id AND o.status='active'
         AND m.user_id=p_user_id AND m.status='active') THEN
        RAISE EXCEPTION 'active_organization_membership_required' USING ERRCODE='42501';
    END IF;
    SELECT p.enabled INTO enabled_value FROM public.organization_member_email_preferences p
     WHERE p.organization_id=p_organization_id AND p.user_id=p_user_id;
    RETURN COALESCE(enabled_value,false);
END;
$function$;

CREATE FUNCTION public.record_business_notification_email_delivery(
    p_organization_id uuid,p_actor_user_id uuid,p_event_id uuid,p_recipient_user_id uuid,
    p_delivery_status text,p_provider_reference text DEFAULT NULL
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
BEGIN
    IF p_delivery_status NOT IN ('accepted','failed','skipped') OR p_delivery_status IS NULL
       OR (p_provider_reference IS NOT NULL AND length(p_provider_reference)>200) THEN
        RAISE EXCEPTION 'invalid_notification_email_delivery_status' USING ERRCODE='22023';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m
        ON m.organization_id=o.id WHERE o.id=p_organization_id AND o.status='active'
        AND m.user_id=p_actor_user_id AND m.status='active') THEN
        RAISE EXCEPTION 'active_organization_membership_required' USING ERRCODE='42501';
    END IF;
    UPDATE public.business_notification_recipients r SET
        email_delivery_status=p_delivery_status,
        email_provider_reference=CASE WHEN p_delivery_status='accepted' THEN p_provider_reference ELSE NULL END,
        email_delivery_attempts=email_delivery_attempts+CASE WHEN p_delivery_status IN ('accepted','failed') THEN 1 ELSE 0 END,
        email_delivery_updated_at=pg_catalog.now()
     WHERE r.organization_id=p_organization_id AND r.event_id=p_event_id AND r.user_id=p_recipient_user_id
       AND EXISTS(SELECT 1 FROM public.business_notification_events e
            WHERE e.organization_id=p_organization_id AND e.id=p_event_id);
    RETURN FOUND;
END;
$function$;

REVOKE ALL ON FUNCTION public.change_organization_membership(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.rotate_organization_invitation_token(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.record_organization_invitation_email_delivery(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.set_own_organization_email_preference(uuid,uuid,boolean) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.get_own_organization_email_preference(uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.record_business_notification_email_delivery(uuid,uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.change_organization_membership(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.rotate_organization_invitation_token(uuid,uuid,uuid,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.record_organization_invitation_email_delivery(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.set_own_organization_email_preference(uuid,uuid,boolean) TO service_role;
GRANT EXECUTE ON FUNCTION public.get_own_organization_email_preference(uuid,uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.record_business_notification_email_delivery(uuid,uuid,uuid,uuid,text,text) TO service_role;

DO $postconditions$
DECLARE fn text;
BEGIN
    IF NOT has_function_privilege('service_role','public.change_organization_membership(uuid,uuid,uuid,text,text,text)','EXECUTE')
       OR has_function_privilege('anon','public.change_organization_membership(uuid,uuid,uuid,text,text,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.change_organization_membership(uuid,uuid,uuid,text,text,text)','EXECUTE') THEN
        RAISE EXCEPTION 'multi_admin_membership_rpc_privilege_postcondition_failed';
    END IF;
    IF NOT has_function_privilege('service_role','public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)','EXECUTE')
       OR has_function_privilege('anon','public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)','EXECUTE') THEN
        RAISE EXCEPTION 'multi_admin_invitation_rpc_privilege_postcondition_failed';
    END IF;
    IF NOT (SELECT p.prosecdef FROM pg_catalog.pg_proc p
             WHERE p.oid='public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid)'::regprocedure)
       OR has_function_privilege('anon','public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid)','EXECUTE')
       OR has_function_privilege('authenticated','public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid)','EXECUTE') THEN
        RAISE EXCEPTION 'notification_email_rpc_postcondition_failed';
    END IF;
    IF NOT (SELECT relrowsecurity FROM pg_catalog.pg_class
             WHERE oid='public.organization_member_email_preferences'::regclass) THEN
        RAISE EXCEPTION 'email_preference_rls_postcondition_failed';
    END IF;
    FOREACH fn IN ARRAY ARRAY[
        'public.rotate_organization_invitation_token(uuid,uuid,uuid,text,text)',
        'public.record_organization_invitation_email_delivery(uuid,uuid,uuid,text,text,text)',
        'public.set_own_organization_email_preference(uuid,uuid,boolean)',
        'public.get_own_organization_email_preference(uuid,uuid)',
        'public.record_business_notification_email_delivery(uuid,uuid,uuid,uuid,text,text)'
    ] LOOP
        IF NOT has_function_privilege('service_role',fn,'EXECUTE')
           OR has_function_privilege('anon',fn,'EXECUTE')
           OR has_function_privilege('authenticated',fn,'EXECUTE') THEN
            RAISE EXCEPTION 'multi_admin_email_rpc_privilege_postcondition_failed';
        END IF;
    END LOOP;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint c
        WHERE c.conrelid='public.membership_audit'::regclass
          AND c.conname='membership_audit_action_check'
          AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%invitation_delivery_retry%'
          AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%invitation_email_delivery_updated%'
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint c
        WHERE c.conrelid='public.membership_audit'::regclass
          AND c.conname='membership_audit_target_shape'
          AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%invitation_email_delivery_updated%'
    ) THEN
        RAISE EXCEPTION 'invitation_delivery_audit_constraints_missing';
    END IF;
END;
$postconditions$;

COMMIT;
