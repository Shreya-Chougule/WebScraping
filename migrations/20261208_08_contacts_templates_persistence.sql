-- Context-bound contact and versioned-template write RPCs.
-- Depends on 20261208_06 and 20261208_07 plus 20261207_05 Knowledge Base.
-- The RPCs use the backend service role but independently validate active
-- membership, organization, assignment scope where representable, and Admin
-- authority for verification/template/reconsent actions. No dispatch occurs.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.business_contacts') IS NULL
       OR to_regclass('public.business_templates') IS NULL
       OR to_regclass('public.business_template_versions') IS NULL
       OR to_regclass('public.knowledge_document_versions') IS NULL
       OR to_regclass('public.knowledge_documents') IS NULL THEN
        RAISE EXCEPTION 'Contact/template persistence dependencies are missing';
    END IF;
    IF to_regclass('public.business_contact_audit_events') IS NOT NULL
       OR to_regclass('public.business_template_audit_events') IS NOT NULL
       OR to_regclass('public.business_template_knowledge_sources') IS NOT NULL THEN
        RAISE EXCEPTION 'Contact/template persistence target relation collision';
    END IF;
END;
$preflight$;

ALTER TABLE public.business_templates
    ADD COLUMN template_type text NOT NULL DEFAULT 'introduction'
        CHECK (template_type IN ('introduction','proposal_cover','follow_up','interested_response')),
    ADD COLUMN template_data jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (pg_catalog.jsonb_typeof(template_data)='object'),
    ADD COLUMN idempotency_key text;
UPDATE public.business_templates SET idempotency_key=id::text WHERE idempotency_key IS NULL;
ALTER TABLE public.business_templates ALTER COLUMN idempotency_key SET NOT NULL;
ALTER TABLE public.business_templates ADD CONSTRAINT business_templates_org_idempotency_unique
    UNIQUE (organization_id,idempotency_key);
CREATE UNIQUE INDEX business_templates_org_name_ci_unique
    ON public.business_templates (organization_id,pg_catalog.lower(name));

ALTER TABLE public.business_template_versions
    ADD COLUMN subject_template text,
    ADD COLUMN placeholders jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (pg_catalog.jsonb_typeof(placeholders)='array'),
    ADD COLUMN change_note text,
    ADD COLUMN idempotency_key text;
UPDATE public.business_template_versions
   SET idempotency_key=template_id::text||':'||version::text
 WHERE idempotency_key IS NULL;
ALTER TABLE public.business_template_versions ALTER COLUMN idempotency_key SET NOT NULL;
ALTER TABLE public.business_template_versions ADD CONSTRAINT business_template_versions_org_idempotency_unique
    UNIQUE (organization_id,template_id,idempotency_key);
CREATE UNIQUE INDEX business_contacts_org_opportunity_email_ci_unique
    ON public.business_contacts(organization_id,opportunity_id,pg_catalog.lower(email)) WHERE email IS NOT NULL;
CREATE UNIQUE INDEX business_contacts_org_opportunity_handle_ci_unique
    ON public.business_contacts(organization_id,opportunity_id,pg_catalog.lower(data->>'platform_handle'),
      pg_catalog.lower(coalesce(data->>'platform_key',''))) WHERE nullif(data->>'platform_handle','') IS NOT NULL;

-- This helper is private to the SECURITY DEFINER template write functions.
CREATE FUNCTION public.assert_template_knowledge_versions(p_organization_id uuid,p_version_ids uuid[])
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
BEGIN
    IF EXISTS(SELECT 1 FROM unnest(coalesce(p_version_ids,'{}'::uuid[])) AS x(version_id)
      LEFT JOIN public.knowledge_document_versions v ON v.organization_id=p_organization_id AND v.id=x.version_id
      LEFT JOIN public.knowledge_documents d ON d.organization_id=p_organization_id AND d.id=v.document_id
      WHERE v.id IS NULL OR v.processing_status<>'completed' OR v.approval_status<>'approved' OR d.status<>'active') THEN
      RAISE EXCEPTION 'template_knowledge_must_be_active_approved_and_processed' USING ERRCODE='42501'; END IF;
    RETURN true;
END;
$function$;

CREATE TABLE public.business_contact_audit_events (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    contact_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('created','updated','verified','opted_out','reconsented')),
    changed_fields text[] NOT NULL DEFAULT '{}',
    before_state jsonb,
    after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
    idempotency_key text NOT NULL,
    request_fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id,idempotency_key),
    FOREIGN KEY (organization_id,contact_id)
        REFERENCES public.business_contacts(organization_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id,actor_id)
        REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);
CREATE INDEX business_contact_audit_scope_idx
    ON public.business_contact_audit_events(organization_id,contact_id,created_at DESC);

CREATE TABLE public.business_template_audit_events (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    template_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('created','version_created','retired','reactivated')),
    before_state jsonb,
    after_state jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_state)='object'),
    idempotency_key text NOT NULL,
    request_fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id,idempotency_key),
    FOREIGN KEY (organization_id,template_id)
        REFERENCES public.business_templates(organization_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id,actor_id)
        REFERENCES public.organization_memberships(organization_id,user_id) ON DELETE RESTRICT
);
CREATE INDEX business_template_audit_scope_idx
    ON public.business_template_audit_events(organization_id,template_id,created_at DESC);

CREATE TABLE public.business_template_knowledge_sources (
    organization_id uuid NOT NULL,
    template_id uuid NOT NULL,
    template_version integer NOT NULL,
    document_id uuid NOT NULL,
    document_version_id uuid NOT NULL,
    PRIMARY KEY (organization_id,template_id,template_version,document_version_id),
    FOREIGN KEY (organization_id,template_id,template_version)
        REFERENCES public.business_template_versions(organization_id,template_id,version) ON DELETE RESTRICT,
    FOREIGN KEY (document_version_id,document_id,organization_id)
        REFERENCES public.knowledge_document_versions(id,document_id,organization_id) ON DELETE RESTRICT
);
CREATE INDEX business_template_knowledge_lookup_idx
    ON public.business_template_knowledge_sources(organization_id,template_id,template_version);

ALTER TABLE public.business_contact_audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.business_template_audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.business_template_knowledge_sources ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_api ON public.business_contact_audit_events
    FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.business_template_audit_events
    FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY deny_direct_api ON public.business_template_knowledge_sources
    FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
REVOKE ALL ON public.business_contact_audit_events,public.business_template_audit_events,
    public.business_template_knowledge_sources FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT ON public.business_contact_audit_events,public.business_template_audit_events,
    public.business_template_knowledge_sources TO service_role;

-- An ordinary Employee may only create/update a contact for their active owned
-- assignment. Admins are organization-wide. Team Managers remain blocked here
-- until the schema carries an organization-owned opportunity/team relation.
CREATE FUNCTION public.create_business_contact(
    p_organization_id uuid,p_actor_id uuid,p_contact_id uuid,p_opportunity_id uuid,
    p_name text,p_email text,p_platform_handle text,p_platform_key text,p_source_name text,
    p_verified boolean,p_opted_out boolean,p_idempotency_key text
) RETURNS public.business_contacts
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE result_row public.business_contacts; request_fp text;
BEGIN
    IF length(btrim(coalesce(p_name,'')))=0 OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
      RAISE EXCEPTION 'contact_name_and_idempotency_required' USING ERRCODE='22023';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
        AND m.role IN ('admin','employee')) THEN
      RAISE EXCEPTION 'contact_mutation_membership_required' USING ERRCODE='42501'; END IF;
    IF p_verified AND NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
      RAISE EXCEPTION 'contact_verification_admin_required' USING ERRCODE='42501'; END IF;
    request_fp:=pg_catalog.md5(pg_catalog.jsonb_build_object('opportunity_id',p_opportunity_id,'name',pg_catalog.btrim(p_name),
      'email',nullif(pg_catalog.lower(pg_catalog.btrim(p_email)),''),'platform_handle',nullif(pg_catalog.btrim(p_platform_handle),''),
      'platform_key',nullif(pg_catalog.lower(pg_catalog.btrim(p_platform_key)),''),'source_name',nullif(pg_catalog.btrim(p_source_name),''),
      'verified',coalesce(p_verified,false),'opted_out',coalesce(p_opted_out,false))::text);
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin')
      AND NOT EXISTS(SELECT 1 FROM public.opportunity_assignments a
        WHERE a.organization_id=p_organization_id AND a.opportunity_id=p_opportunity_id
          AND a.is_current AND a.status='active' AND a.assigned_to=p_actor_id) THEN
      RAISE EXCEPTION 'contact_assignment_scope_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO result_row FROM public.business_contacts
      WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
    IF FOUND THEN
      IF result_row.id<>p_contact_id OR result_row.opportunity_id<>p_opportunity_id
        OR result_row.owner_user_id<>p_actor_id OR result_row.email IS DISTINCT FROM nullif(pg_catalog.lower(pg_catalog.btrim(p_email)),'')
        OR result_row.data->>'name' IS DISTINCT FROM pg_catalog.btrim(p_name)
        OR result_row.data->>'platform_handle' IS DISTINCT FROM nullif(pg_catalog.btrim(p_platform_handle),'')
        OR result_row.data->>'platform_key' IS DISTINCT FROM nullif(pg_catalog.lower(pg_catalog.btrim(p_platform_key)),'')
        OR result_row.data->>'source_name' IS DISTINCT FROM nullif(pg_catalog.btrim(p_source_name),'')
        OR result_row.verified IS DISTINCT FROM coalesce(p_verified,false)
        OR result_row.opted_out IS DISTINCT FROM coalesce(p_opted_out,false) THEN
        RAISE EXCEPTION 'contact_idempotency_conflict' USING ERRCODE='23505'; END IF;
      RETURN result_row;
    END IF;
    INSERT INTO public.business_contacts(id,organization_id,opportunity_id,owner_user_id,email,verified,
      opted_out,data,idempotency_key)
    VALUES(p_contact_id,p_organization_id,p_opportunity_id,p_actor_id,nullif(pg_catalog.lower(pg_catalog.btrim(p_email)),''),
      coalesce(p_verified,false),coalesce(p_opted_out,false),
      pg_catalog.jsonb_build_object('name',pg_catalog.btrim(p_name),'platform_handle',nullif(pg_catalog.btrim(p_platform_handle),''),
        'platform_key',nullif(pg_catalog.lower(pg_catalog.btrim(p_platform_key)),''),
        'source_name',nullif(pg_catalog.btrim(p_source_name),''),'opted_out_at',
        CASE WHEN coalesce(p_opted_out,false) THEN pg_catalog.now() ELSE NULL END),p_idempotency_key)
    RETURNING * INTO result_row;
    INSERT INTO public.business_contact_audit_events(organization_id,contact_id,actor_id,action,changed_fields,
      before_state,after_state,idempotency_key,request_fingerprint)
    VALUES(p_organization_id,p_contact_id,p_actor_id,'created',ARRAY['name','email','platform_handle','platform_key','source_name','verified','opted_out'],
      NULL,pg_catalog.jsonb_build_object('verified',coalesce(p_verified,false),'opted_out',coalesce(p_opted_out,false)),p_idempotency_key,request_fp);
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.update_business_contact(
    p_organization_id uuid,p_actor_id uuid,p_contact_id uuid,p_name text,p_email text,
    p_platform_handle text,p_platform_key text,p_source_name text,p_verified boolean,
    p_opted_out boolean,p_idempotency_key text
) RETURNS public.business_contacts
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE contact_row public.business_contacts; before_state jsonb; changed text[]:='{}'; action_name text:='updated'; request_fp text; prior_event public.business_contact_audit_events;
BEGIN
    SELECT * INTO contact_row FROM public.business_contacts
      WHERE organization_id=p_organization_id AND id=p_contact_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'contact_not_found' USING ERRCODE='P0002'; END IF;
    IF length(btrim(coalesce(p_name,'')))=0 OR length(btrim(coalesce(p_idempotency_key,'')))=0
       OR p_verified IS NULL OR p_opted_out IS NULL THEN
      RAISE EXCEPTION 'contact_update_fields_required' USING ERRCODE='22023'; END IF;
    request_fp:=pg_catalog.md5(pg_catalog.jsonb_build_object('contact_id',p_contact_id,'name',pg_catalog.btrim(p_name),
      'email',nullif(pg_catalog.lower(pg_catalog.btrim(p_email)),''),'platform_handle',nullif(pg_catalog.btrim(p_platform_handle),''),
      'platform_key',nullif(pg_catalog.lower(pg_catalog.btrim(p_platform_key)),''),'source_name',nullif(pg_catalog.btrim(p_source_name),''),
      'verified',coalesce(p_verified,false),'opted_out',coalesce(p_opted_out,false))::text);
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
        AND (m.role='admin' OR (m.role='employee' AND contact_row.owner_user_id=p_actor_id))) THEN
      RAISE EXCEPTION 'contact_owner_or_admin_required' USING ERRCODE='42501'; END IF;
    IF p_verified IS DISTINCT FROM contact_row.verified AND NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
      RAISE EXCEPTION 'contact_verification_admin_required' USING ERRCODE='42501'; END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m
      WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin')
      AND NOT EXISTS(SELECT 1 FROM public.opportunity_assignments a
        WHERE a.organization_id=p_organization_id AND a.opportunity_id=contact_row.opportunity_id
          AND a.is_current AND a.status='active' AND a.assigned_to=p_actor_id) THEN
      RAISE EXCEPTION 'contact_assignment_scope_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO prior_event FROM public.business_contact_audit_events e
      WHERE e.organization_id=p_organization_id AND e.idempotency_key=p_idempotency_key;
    IF FOUND THEN
      IF prior_event.contact_id<>p_contact_id OR prior_event.actor_id<>p_actor_id
        OR prior_event.request_fingerprint<>request_fp THEN
        RAISE EXCEPTION 'contact_idempotency_conflict' USING ERRCODE='23505'; END IF;
      RETURN contact_row;
    END IF;
    IF contact_row.opted_out AND p_opted_out IS FALSE THEN
      RAISE EXCEPTION 'explicit_verified_reconsent_required' USING ERRCODE='42501'; END IF;
    before_state:=pg_catalog.jsonb_build_object('verified',contact_row.verified,'opted_out',contact_row.opted_out);
    IF contact_row.email IS DISTINCT FROM nullif(pg_catalog.lower(pg_catalog.btrim(p_email)),'') THEN changed:=pg_catalog.array_append(changed,'email'); END IF;
    IF contact_row.data->>'name' IS DISTINCT FROM pg_catalog.btrim(p_name) THEN changed:=pg_catalog.array_append(changed,'name'); END IF;
    IF contact_row.verified IS DISTINCT FROM p_verified THEN changed:=pg_catalog.array_append(changed,'verified'); action_name:='verified'; END IF;
    IF contact_row.opted_out IS DISTINCT FROM p_opted_out THEN changed:=pg_catalog.array_append(changed,'opted_out'); action_name:='opted_out'; END IF;
    IF contact_row.data->>'platform_handle' IS DISTINCT FROM nullif(pg_catalog.btrim(p_platform_handle),'') THEN changed:=pg_catalog.array_append(changed,'platform_handle'); END IF;
    IF contact_row.data->>'platform_key' IS DISTINCT FROM nullif(pg_catalog.lower(pg_catalog.btrim(p_platform_key)),'') THEN changed:=pg_catalog.array_append(changed,'platform_key'); END IF;
    IF contact_row.data->>'source_name' IS DISTINCT FROM nullif(pg_catalog.btrim(p_source_name),'') THEN changed:=pg_catalog.array_append(changed,'source_name'); END IF;
    UPDATE public.business_contacts SET email=nullif(pg_catalog.lower(pg_catalog.btrim(p_email)),''),verified=coalesce(p_verified,false),
      opted_out=coalesce(p_opted_out,false),updated_at=pg_catalog.now(),
      data=data||pg_catalog.jsonb_build_object('name',pg_catalog.btrim(p_name),
        'platform_handle',nullif(pg_catalog.btrim(p_platform_handle),''),
        'platform_key',nullif(pg_catalog.lower(pg_catalog.btrim(p_platform_key)),''),
        'source_name',nullif(pg_catalog.btrim(p_source_name),''),
        'opted_out_at',CASE WHEN coalesce(p_opted_out,false) THEN coalesce(data->>'opted_out_at',pg_catalog.now()::text) ELSE NULL END)
      WHERE organization_id=p_organization_id AND id=p_contact_id RETURNING * INTO contact_row;
    IF coalesce(p_opted_out,false) THEN
      UPDATE public.business_conversations SET status='opted_out',updated_at=pg_catalog.now()
       WHERE organization_id=p_organization_id AND contact_id=p_contact_id AND status<>'opted_out';
    END IF;
    INSERT INTO public.business_contact_audit_events(organization_id,contact_id,actor_id,action,changed_fields,before_state,after_state,idempotency_key,request_fingerprint)
    VALUES(p_organization_id,p_contact_id,p_actor_id,action_name,changed,before_state,
      pg_catalog.jsonb_build_object('verified',contact_row.verified,'opted_out',contact_row.opted_out),p_idempotency_key,request_fp);
    RETURN contact_row;
END;
$function$;

CREATE FUNCTION public.record_admin_attested_contact_reconsent(
    p_organization_id uuid,p_actor_id uuid,p_contact_id uuid,p_consent_source text,
    p_verification_reference text,p_idempotency_key text
) RETURNS public.business_contacts
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE contact_row public.business_contacts; before_state jsonb; request_fp text; prior_event public.business_contact_audit_events;
BEGIN
    IF length(btrim(coalesce(p_consent_source,'')))=0 OR length(btrim(coalesce(p_verification_reference,'')))=0
       OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
      RAISE EXCEPTION 'verified_reconsent_evidence_required' USING ERRCODE='22023'; END IF;
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
      RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO contact_row FROM public.business_contacts WHERE organization_id=p_organization_id AND id=p_contact_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'contact_not_found' USING ERRCODE='P0002'; END IF;
    request_fp:=pg_catalog.md5(pg_catalog.jsonb_build_object('contact_id',p_contact_id,'consent_source',pg_catalog.btrim(p_consent_source),
      'verification_reference',pg_catalog.btrim(p_verification_reference))::text);
    SELECT * INTO prior_event FROM public.business_contact_audit_events e
      WHERE e.organization_id=p_organization_id AND e.idempotency_key=p_idempotency_key;
    IF FOUND THEN
      IF prior_event.contact_id<>p_contact_id OR prior_event.actor_id<>p_actor_id OR prior_event.request_fingerprint<>request_fp THEN
        RAISE EXCEPTION 'contact_idempotency_conflict' USING ERRCODE='23505'; END IF;
      RETURN contact_row;
    END IF;
    IF NOT contact_row.opted_out THEN RAISE EXCEPTION 'contact_is_not_opted_out' USING ERRCODE='23514'; END IF;
    before_state:=pg_catalog.jsonb_build_object('opted_out',true,'consent_source',contact_row.consent_source);
    UPDATE public.business_contacts SET opted_out=false,consent_source=pg_catalog.btrim(p_consent_source),
      consented_at=pg_catalog.now(),reconsented_at=pg_catalog.now(),updated_at=pg_catalog.now(),
      data=data||pg_catalog.jsonb_build_object('consent_verification_reference',pg_catalog.btrim(p_verification_reference),
       'opted_out_at',NULL)
      WHERE organization_id=p_organization_id AND id=p_contact_id RETURNING * INTO contact_row;
    INSERT INTO public.business_contact_audit_events(organization_id,contact_id,actor_id,action,changed_fields,
      before_state,after_state,idempotency_key,request_fingerprint)
    VALUES(p_organization_id,p_contact_id,p_actor_id,'reconsented',ARRAY['opted_out','consent_source','consented_at','reconsented_at'],
      before_state,pg_catalog.jsonb_build_object('opted_out',false,'consent_source',contact_row.consent_source),p_idempotency_key,request_fp);
    RETURN contact_row;
END;
$function$;

CREATE FUNCTION public.create_business_template(
    p_organization_id uuid,p_actor_id uuid,p_template_id uuid,p_name text,p_template_type text,
    p_channel text,p_subject_template text,p_body_template text,p_placeholders jsonb,
    p_requires_approved_knowledge boolean,p_is_active boolean,p_knowledge_version_ids uuid[],p_idempotency_key text
) RETURNS public.business_templates
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE result_row public.business_templates; template_status text; request_fp text; prior_event public.business_template_audit_events;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
      RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
    IF length(btrim(coalesce(p_name,'')))=0 OR length(btrim(coalesce(p_body_template,'')))=0
      OR p_template_type IS NULL OR p_template_type NOT IN ('introduction','proposal_cover','follow_up','interested_response')
      OR coalesce(p_channel,'manual') NOT IN ('manual','email','platform')
      OR p_is_active IS NULL OR p_requires_approved_knowledge IS NULL
      OR pg_catalog.jsonb_typeof(coalesce(p_placeholders,'[]'::jsonb))<>'array'
      OR length(btrim(coalesce(p_idempotency_key,'')))=0 THEN
      RAISE EXCEPTION 'invalid_template' USING ERRCODE='22023'; END IF;
    request_fp:=pg_catalog.md5(pg_catalog.jsonb_build_object('name',pg_catalog.btrim(p_name),'type',p_template_type,
      'channel',coalesce(p_channel,'manual'),'subject',p_subject_template,'body',p_body_template,
      'placeholders',coalesce(p_placeholders,'[]'::jsonb),'requires_knowledge',coalesce(p_requires_approved_knowledge,true),
      'active',coalesce(p_is_active,true),'knowledge_versions',coalesce(p_knowledge_version_ids,'{}'::uuid[]))::text);
    SELECT * INTO result_row FROM public.business_templates WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
    IF FOUND THEN
      SELECT * INTO prior_event FROM public.business_template_audit_events e
        WHERE e.organization_id=p_organization_id AND e.idempotency_key=p_idempotency_key;
      IF NOT FOUND OR result_row.id<>p_template_id OR prior_event.template_id<>p_template_id
        OR prior_event.actor_id<>p_actor_id OR prior_event.request_fingerprint<>request_fp THEN
        RAISE EXCEPTION 'template_idempotency_conflict' USING ERRCODE='23505'; END IF;
      RETURN result_row;
    END IF;
    PERFORM public.assert_template_knowledge_versions(p_organization_id,p_knowledge_version_ids);
    template_status:=CASE WHEN coalesce(p_is_active,true) THEN 'active' ELSE 'draft' END;
    INSERT INTO public.business_templates(id,organization_id,name,channel,status,current_version,
      requires_approved_knowledge,created_by,template_type,template_data,idempotency_key)
    VALUES(p_template_id,p_organization_id,pg_catalog.btrim(p_name),coalesce(p_channel,'manual'),template_status,1,
      coalesce(p_requires_approved_knowledge,true),p_actor_id,p_template_type,
      pg_catalog.jsonb_build_object('subject_template',p_subject_template,'placeholders',coalesce(p_placeholders,'[]'::jsonb)),p_idempotency_key)
    RETURNING * INTO result_row;
    INSERT INTO public.business_template_versions(organization_id,template_id,version,body,knowledge_version_ids,
      created_by,subject_template,placeholders,change_note,idempotency_key)
    VALUES(p_organization_id,p_template_id,1,p_body_template,coalesce(p_knowledge_version_ids,'{}'::uuid[]),p_actor_id,
      p_subject_template,coalesce(p_placeholders,'[]'::jsonb),'Initial version',p_template_id::text||':1');
    INSERT INTO public.business_template_knowledge_sources(organization_id,template_id,template_version,document_id,document_version_id)
    SELECT p_organization_id,p_template_id,1,v.document_id,x.version_id
      FROM unnest(coalesce(p_knowledge_version_ids,'{}'::uuid[])) AS x(version_id)
      JOIN public.knowledge_document_versions v ON v.organization_id=p_organization_id AND v.id=x.version_id;
    INSERT INTO public.business_template_audit_events(organization_id,template_id,actor_id,action,after_state,idempotency_key,request_fingerprint)
    VALUES(p_organization_id,p_template_id,p_actor_id,'created',pg_catalog.jsonb_build_object('status',template_status,'version',1),p_idempotency_key,request_fp);
    RETURN result_row;
END;
$function$;

CREATE FUNCTION public.update_business_template_version(
    p_organization_id uuid,p_actor_id uuid,p_template_id uuid,p_expected_version integer,
    p_name text,p_template_type text,p_channel text,p_subject_template text,p_body_template text,
    p_placeholders jsonb,p_requires_approved_knowledge boolean,p_is_active boolean,
    p_knowledge_version_ids uuid[],p_change_note text,p_idempotency_key text
) RETURNS public.business_templates
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp
AS $function$
DECLARE template_row public.business_templates; before_state jsonb; status_value text; request_fp text; prior_event public.business_template_audit_events;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin') THEN
      RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO template_row FROM public.business_templates WHERE organization_id=p_organization_id AND id=p_template_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'template_not_found' USING ERRCODE='P0002'; END IF;
    request_fp:=pg_catalog.md5(pg_catalog.jsonb_build_object('template_id',p_template_id,'version',p_expected_version,
      'name',pg_catalog.btrim(p_name),'type',p_template_type,'channel',coalesce(p_channel,'manual'),
      'subject',p_subject_template,'body',p_body_template,'placeholders',coalesce(p_placeholders,'[]'::jsonb),
      'requires_knowledge',coalesce(p_requires_approved_knowledge,true),'active',coalesce(p_is_active,true),
      'knowledge_versions',coalesce(p_knowledge_version_ids,'{}'::uuid[]),'change_note',p_change_note)::text);
    SELECT * INTO prior_event FROM public.business_template_audit_events e
      WHERE e.organization_id=p_organization_id AND e.idempotency_key=p_idempotency_key;
    IF FOUND THEN
      IF prior_event.template_id<>p_template_id OR prior_event.actor_id<>p_actor_id
        OR prior_event.request_fingerprint<>request_fp THEN
        RAISE EXCEPTION 'template_idempotency_conflict' USING ERRCODE='23505'; END IF;
      RETURN template_row;
    END IF;
    IF p_expected_version<>template_row.current_version+1 THEN RAISE EXCEPTION 'template_version_conflict' USING ERRCODE='40001'; END IF;
    IF length(btrim(coalesce(p_name,'')))=0 OR length(btrim(coalesce(p_body_template,'')))=0
      OR p_template_type IS NULL OR p_template_type NOT IN ('introduction','proposal_cover','follow_up','interested_response')
      OR coalesce(p_channel,'manual') NOT IN ('manual','email','platform')
      OR p_is_active IS NULL OR p_requires_approved_knowledge IS NULL
      OR length(btrim(coalesce(p_idempotency_key,'')))=0
      OR pg_catalog.jsonb_typeof(coalesce(p_placeholders,'[]'::jsonb))<>'array' THEN
      RAISE EXCEPTION 'invalid_template' USING ERRCODE='22023'; END IF;
    PERFORM public.assert_template_knowledge_versions(p_organization_id,p_knowledge_version_ids);
    before_state:=pg_catalog.jsonb_build_object('status',template_row.status,'version',template_row.current_version);
    status_value:=CASE WHEN coalesce(p_is_active,true) THEN 'active' ELSE 'retired' END;
    UPDATE public.business_templates SET name=pg_catalog.btrim(p_name),template_type=p_template_type,
      channel=coalesce(p_channel,'manual'),status=status_value,current_version=p_expected_version,
      requires_approved_knowledge=coalesce(p_requires_approved_knowledge,true),
      template_data=pg_catalog.jsonb_build_object('subject_template',p_subject_template,'placeholders',coalesce(p_placeholders,'[]'::jsonb)),
      updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_template_id RETURNING * INTO template_row;
    INSERT INTO public.business_template_versions(organization_id,template_id,version,body,knowledge_version_ids,
      created_by,subject_template,placeholders,change_note,idempotency_key)
    VALUES(p_organization_id,p_template_id,p_expected_version,p_body_template,coalesce(p_knowledge_version_ids,'{}'::uuid[]),p_actor_id,
      p_subject_template,coalesce(p_placeholders,'[]'::jsonb),p_change_note,p_idempotency_key);
    INSERT INTO public.business_template_knowledge_sources(organization_id,template_id,template_version,document_id,document_version_id)
    SELECT p_organization_id,p_template_id,p_expected_version,v.document_id,x.version_id
      FROM unnest(coalesce(p_knowledge_version_ids,'{}'::uuid[])) AS x(version_id)
      JOIN public.knowledge_document_versions v ON v.organization_id=p_organization_id AND v.id=x.version_id;
    INSERT INTO public.business_template_audit_events(organization_id,template_id,actor_id,action,before_state,after_state,idempotency_key,request_fingerprint)
    VALUES(p_organization_id,p_template_id,p_actor_id,
      CASE WHEN status_value='retired' AND before_state->>'status'<>'retired' THEN 'retired'
           WHEN status_value='active' AND before_state->>'status'='retired' THEN 'reactivated' ELSE 'version_created' END,
      before_state,pg_catalog.jsonb_build_object('status',status_value,'version',p_expected_version),p_idempotency_key,request_fp);
    RETURN template_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_business_contact(uuid,uuid,uuid,uuid,text,text,text,text,text,boolean,boolean,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.update_business_contact(uuid,uuid,uuid,text,text,text,text,text,boolean,boolean,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.record_admin_attested_contact_reconsent(uuid,uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.assert_template_knowledge_versions(uuid,uuid[]) FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.create_business_template(uuid,uuid,uuid,text,text,text,text,text,jsonb,boolean,boolean,uuid[],text) FROM PUBLIC,anon,authenticated;
REVOKE ALL ON FUNCTION public.update_business_template_version(uuid,uuid,uuid,integer,text,text,text,text,text,jsonb,boolean,boolean,uuid[],text,text) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.create_business_contact(uuid,uuid,uuid,uuid,text,text,text,text,text,boolean,boolean,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.update_business_contact(uuid,uuid,uuid,text,text,text,text,text,boolean,boolean,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.record_admin_attested_contact_reconsent(uuid,uuid,uuid,text,text,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_business_template(uuid,uuid,uuid,text,text,text,text,text,jsonb,boolean,boolean,uuid[],text) TO service_role;
GRANT EXECUTE ON FUNCTION public.update_business_template_version(uuid,uuid,uuid,integer,text,text,text,text,text,jsonb,boolean,boolean,uuid[],text,text) TO service_role;

COMMIT;
