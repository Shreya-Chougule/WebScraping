-- Batch B: organization-scoped action and automation policy configuration.
-- Local proposal only until explicitly approved for hosted execution.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17';
    END IF;
    IF to_regclass('public.organizations') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL THEN
        RAISE EXCEPTION 'Organization authorization dependencies are missing';
    END IF;
END;
$preflight$;

CREATE TABLE public.organization_agent_action_policies (
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    action_id text NOT NULL CHECK (action_id ~ '^[a-z][a-z0-9]*(?:[._][a-z0-9]+)+$'),
    enabled boolean NOT NULL DEFAULT true,
    execution_mode text NOT NULL CHECK (execution_mode IN ('automatic', 'approval_required', 'disabled')),
    allowed_roles text[] NOT NULL DEFAULT ARRAY['admin']::text[],
    approver_roles text[] NOT NULL DEFAULT ARRAY['admin']::text[],
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    updated_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, action_id),
    CHECK (allowed_roles <@ ARRAY['admin','team_manager','employee','viewer']::text[]),
    CHECK (approver_roles <@ ARRAY['admin','team_manager']::text[]),
    CHECK (execution_mode <> 'automatic' OR action_id IN ('opportunities.search','analytics.activity_summary')),
    CHECK (execution_mode <> 'automatic' OR approver_roles = ARRAY[]::text[])
);

CREATE TABLE public.organization_agent_action_policy_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    action_id text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    actor_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) BETWEEN 1 AND 200),
    policy jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(policy) = 'object'),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, idempotency_key),
    UNIQUE (organization_id, action_id, version)
);

CREATE TABLE public.organization_agent_automation_policies (
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    policy_id text NOT NULL CHECK (policy_id ~ '^[a-z][a-z0-9_.-]{1,79}$'),
    enabled boolean NOT NULL DEFAULT false,
    operationally_active boolean NOT NULL DEFAULT false CHECK (NOT operationally_active),
    permitted_actions text[] NOT NULL DEFAULT ARRAY[]::text[],
    configuration jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(configuration) = 'object'),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    updated_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    PRIMARY KEY (organization_id, policy_id),
    CHECK (permitted_actions <@ ARRAY['opportunities.search','analytics.activity_summary']::text[]),
    CHECK (enabled = false OR cardinality(permitted_actions) > 0)
);

CREATE TABLE public.organization_agent_automation_policy_history (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    policy_id text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    actor_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    idempotency_key text NOT NULL CHECK (length(btrim(idempotency_key)) BETWEEN 1 AND 200),
    policy jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(policy) = 'object'),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    UNIQUE (organization_id, idempotency_key),
    UNIQUE (organization_id, policy_id, version)
);

ALTER TABLE public.organization_agent_action_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_action_policies FORCE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_action_policy_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_action_policy_history FORCE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_automation_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_automation_policies FORCE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_automation_policy_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_agent_automation_policy_history FORCE ROW LEVEL SECURITY;

CREATE POLICY organization_agent_action_policies_deny_direct ON public.organization_agent_action_policies
    AS RESTRICTIVE FOR ALL TO PUBLIC USING (false) WITH CHECK (false);
CREATE POLICY organization_agent_action_policy_history_deny_direct ON public.organization_agent_action_policy_history
    AS RESTRICTIVE FOR ALL TO PUBLIC USING (false) WITH CHECK (false);
CREATE POLICY organization_agent_automation_policies_deny_direct ON public.organization_agent_automation_policies
    AS RESTRICTIVE FOR ALL TO PUBLIC USING (false) WITH CHECK (false);
CREATE POLICY organization_agent_automation_policy_history_deny_direct ON public.organization_agent_automation_policy_history
    AS RESTRICTIVE FOR ALL TO PUBLIC USING (false) WITH CHECK (false);

REVOKE ALL ON TABLE public.organization_agent_action_policies,
    public.organization_agent_action_policy_history,
    public.organization_agent_automation_policies,
    public.organization_agent_automation_policy_history FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.organization_agent_action_policies,
    public.organization_agent_action_policy_history,
    public.organization_agent_automation_policies,
    public.organization_agent_automation_policy_history TO service_role;

CREATE FUNCTION public.save_organization_agent_action_policy(
    p_organization_id uuid, p_actor_id uuid, p_expected_version integer,
    p_action_id text, p_enabled boolean, p_execution_mode text,
    p_allowed_roles text[], p_approver_roles text[], p_idempotency_key text
) RETURNS public.organization_agent_action_policies
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE existing public.organization_agent_action_policies;
        saved public.organization_agent_action_policies;
        next_version integer;
        payload jsonb;
BEGIN
    IF p_action_id IS NULL OR p_action_id !~ '^[a-z][a-z0-9]*(?:[._][a-z0-9]+)+$'
       OR p_execution_mode NOT IN ('automatic','approval_required','disabled')
       OR p_allowed_roles IS NULL OR cardinality(p_allowed_roles)=0
       OR NOT (p_allowed_roles <@ ARRAY['admin','team_manager','employee','viewer']::text[])
       OR p_approver_roles IS NULL OR NOT (p_approver_roles <@ ARRAY['admin','team_manager']::text[])
       OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 1 AND 200
       OR p_expected_version IS NULL OR p_expected_version < 0 THEN
        RAISE EXCEPTION 'invalid_agent_action_policy' USING ERRCODE = '22023';
    END IF;
    IF p_execution_mode = 'automatic'
       AND (p_action_id NOT IN ('opportunities.search','analytics.activity_summary') OR p_approver_roles <> ARRAY[]::text[]) THEN
        RAISE EXCEPTION 'automatic_mode_is_read_only_only' USING ERRCODE = '42501';
    END IF;
    IF p_execution_mode = 'approval_required' AND cardinality(p_approver_roles) = 0 THEN
        RAISE EXCEPTION 'approval_authority_required' USING ERRCODE = '22023';
    END IF;
    PERFORM 1 FROM public.organizations o
      JOIN public.organization_memberships m ON m.organization_id = o.id
     WHERE o.id = p_organization_id AND o.status = 'active'
       AND m.user_id = p_actor_id AND m.status = 'active' AND m.role = 'admin'
     FOR SHARE OF o, m;
    IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE = '42501'; END IF;

    SELECT * INTO existing FROM public.organization_agent_action_policies
     WHERE organization_id = p_organization_id AND action_id = p_action_id FOR UPDATE;
    payload := pg_catalog.jsonb_build_object('enabled',p_enabled,'execution_mode',p_execution_mode,
      'allowed_roles',p_allowed_roles,'approver_roles',p_approver_roles);
    IF p_expected_version = 0 THEN
        SELECT * INTO saved FROM public.organization_agent_action_policies
         WHERE organization_id=p_organization_id AND action_id=p_action_id;
        IF FOUND THEN RAISE EXCEPTION 'agent_action_policy_version_conflict' USING ERRCODE='40001'; END IF;
        next_version := 1;
        INSERT INTO public.organization_agent_action_policies(organization_id,action_id,enabled,execution_mode,allowed_roles,approver_roles,version,updated_by)
        VALUES(p_organization_id,p_action_id,p_enabled,p_execution_mode,p_allowed_roles,p_approver_roles,next_version,p_actor_id)
        RETURNING * INTO saved;
    ELSE
        IF NOT FOUND OR existing.version <> p_expected_version THEN
            RAISE EXCEPTION 'agent_action_policy_version_conflict' USING ERRCODE='40001';
        END IF;
        next_version := existing.version + 1;
        UPDATE public.organization_agent_action_policies SET enabled=p_enabled,execution_mode=p_execution_mode,
          allowed_roles=p_allowed_roles,approver_roles=p_approver_roles,version=next_version,
          updated_by=p_actor_id,updated_at=pg_catalog.now()
         WHERE organization_id=p_organization_id AND action_id=p_action_id RETURNING * INTO saved;
    END IF;
    INSERT INTO public.organization_agent_action_policy_history(organization_id,action_id,version,actor_id,idempotency_key,policy)
    VALUES(p_organization_id,p_action_id,next_version,p_actor_id,p_idempotency_key,payload);
    RETURN saved;
END;
$function$;

CREATE FUNCTION public.save_organization_agent_automation_policy(
    p_organization_id uuid, p_actor_id uuid, p_expected_version integer,
    p_policy_id text, p_enabled boolean, p_permitted_actions text[],
    p_configuration jsonb, p_idempotency_key text
) RETURNS public.organization_agent_automation_policies
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE existing public.organization_agent_automation_policies;
        saved public.organization_agent_automation_policies;
        next_version integer;
        payload jsonb;
BEGIN
    IF p_policy_id IS NULL OR p_policy_id !~ '^[a-z][a-z0-9_.-]{1,79}$'
       OR p_enabled IS NULL
       OR p_permitted_actions IS NULL OR NOT (p_permitted_actions <@ ARRAY['opportunities.search','analytics.activity_summary']::text[])
       OR p_configuration IS NULL OR pg_catalog.jsonb_typeof(p_configuration) <> 'object'
       OR p_expected_version IS NULL OR p_expected_version < 0
       OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION 'invalid_or_operationally_disabled_automation_policy' USING ERRCODE='22023';
    END IF;
    PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
     WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
     FOR SHARE OF o,m;
    IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO existing FROM public.organization_agent_automation_policies
     WHERE organization_id=p_organization_id AND policy_id=p_policy_id FOR UPDATE;
    payload := pg_catalog.jsonb_build_object('enabled',p_enabled,'operationally_active',false,'permitted_actions',p_permitted_actions,'configuration',p_configuration);
    IF p_expected_version=0 THEN
        IF FOUND THEN RAISE EXCEPTION 'agent_automation_policy_version_conflict' USING ERRCODE='40001'; END IF;
        next_version:=1;
        INSERT INTO public.organization_agent_automation_policies(organization_id,policy_id,enabled,operationally_active,permitted_actions,configuration,version,updated_by)
        VALUES(p_organization_id,p_policy_id,p_enabled,false,p_permitted_actions,p_configuration,next_version,p_actor_id) RETURNING * INTO saved;
    ELSE
        IF NOT FOUND OR existing.version<>p_expected_version THEN RAISE EXCEPTION 'agent_automation_policy_version_conflict' USING ERRCODE='40001'; END IF;
        next_version:=existing.version+1;
        UPDATE public.organization_agent_automation_policies SET enabled=p_enabled,operationally_active=false,permitted_actions=p_permitted_actions,
          configuration=p_configuration,version=next_version,updated_by=p_actor_id,updated_at=pg_catalog.now()
         WHERE organization_id=p_organization_id AND policy_id=p_policy_id RETURNING * INTO saved;
    END IF;
    INSERT INTO public.organization_agent_automation_policy_history(organization_id,policy_id,version,actor_id,idempotency_key,policy)
    VALUES(p_organization_id,p_policy_id,next_version,p_actor_id,p_idempotency_key,payload);
    RETURN saved;
END;
$function$;

REVOKE ALL ON FUNCTION public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text) TO service_role;
REVOKE ALL ON FUNCTION public.save_organization_agent_automation_policy(uuid,uuid,integer,text,boolean,text[],jsonb,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.save_organization_agent_automation_policy(uuid,uuid,integer,text,boolean,text[],jsonb,text) TO service_role;

DO $postflight$
DECLARE rel record;
        role_name text;
        privilege_name text;
        expected boolean;
BEGIN
    IF (SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
         WHERE n.nspname='public' AND c.relname=ANY(ARRAY[
           'organization_agent_action_policies','organization_agent_action_policy_history',
           'organization_agent_automation_policies','organization_agent_automation_policy_history']))<>4 THEN
      RAISE EXCEPTION 'An expected agent policy table is missing';
    END IF;
    FOR rel IN
      SELECT c.oid,c.relname,c.relrowsecurity,c.relforcerowsecurity
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname='public' AND c.relname=ANY(ARRAY[
         'organization_agent_action_policies','organization_agent_action_policy_history',
         'organization_agent_automation_policies','organization_agent_automation_policy_history'])
    LOOP
      IF NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity THEN
        RAISE EXCEPTION 'Agent policy table lacks forced row-level security: %',rel.relname;
      END IF;
      FOREACH role_name IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
        FOREACH privilege_name IN ARRAY ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'] LOOP
          expected:=role_name='service_role' AND privilege_name='SELECT';
          IF has_table_privilege(role_name,rel.oid,privilege_name) IS DISTINCT FROM expected THEN
            RAISE EXCEPTION 'Unexpected effective % privilege for % on public.%',privilege_name,role_name,rel.relname;
          END IF;
        END LOOP;
      END LOOP;
    END LOOP;
    IF EXISTS (
      SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) x
       WHERE n.nspname='public' AND c.relname=ANY(ARRAY[
         'organization_agent_action_policies','organization_agent_action_policy_history',
         'organization_agent_automation_policies','organization_agent_automation_policy_history'])
         AND x.grantee=0
    ) THEN RAISE EXCEPTION 'PUBLIC has a direct grant on an agent policy table'; END IF;
    IF has_function_privilege('anon','public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)','EXECUTE')
       OR has_function_privilege('authenticated','public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)','EXECUTE')
       OR has_function_privilege('anon','public.save_organization_agent_automation_policy(uuid,uuid,integer,text,boolean,text[],jsonb,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.save_organization_agent_automation_policy(uuid,uuid,integer,text,boolean,text[],jsonb,text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.save_organization_agent_automation_policy(uuid,uuid,integer,text,boolean,text[],jsonb,text)','EXECUTE') THEN
        RAISE EXCEPTION 'Agent policy RPC privileges are not restricted to service_role';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_default_acl d JOIN pg_catalog.pg_namespace n ON n.oid=d.defaclnamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) x
       WHERE n.nspname='public' AND d.defaclrole<>'supabase_admin'::regrole
         AND x.grantee IN (0,'anon'::regrole,'authenticated'::regrole,'service_role'::regrole)) THEN
        RAISE EXCEPTION 'Unexpected public default ACL detected';
    END IF;
END;
$postflight$;
COMMIT;
