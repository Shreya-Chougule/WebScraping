-- PROPOSAL ONLY. Do not apply to hosted Supabase without explicit approval.
-- Adds audited, organization-scoped team creation and membership assignment.
-- Depends on migration 20261207_03_identity_organizations_teams.sql.
-- No existing rows are updated by this migration.

BEGIN;

DO $preflight$
BEGIN
    IF pg_catalog.to_regclass('public.organizations') IS NULL
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('public.teams') IS NULL
       OR pg_catalog.to_regclass('public.team_memberships') IS NULL THEN
        RAISE EXCEPTION 'organization_team_schema_required';
    END IF;
    IF pg_catalog.to_regclass('public.team_management_audit') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.create_organization_team(uuid,uuid,text,text)') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)') IS NOT NULL THEN
        RAISE EXCEPTION 'team_management_object_name_collision';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        RAISE EXCEPTION 'supabase_service_role_required';
    END IF;
END;
$preflight$;

ALTER TABLE public.team_memberships
    ADD CONSTRAINT team_memberships_org_id_unique UNIQUE (organization_id, id);

CREATE TABLE public.team_management_audit (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    team_id uuid NOT NULL,
    team_membership_id uuid,
    target_user_id uuid,
    actor_user_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN (
        'team_created', 'team_member_assigned', 'team_member_removed'
    )),
    before_values jsonb,
    after_values jsonb NOT NULL CHECK (jsonb_typeof(after_values) = 'object'),
    correlation_id text CHECK (
        correlation_id IS NULL OR
        (length(correlation_id) BETWEEN 1 AND 100 AND correlation_id !~ '[[:cntrl:]]')
    ),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT team_management_audit_team_fk
        FOREIGN KEY (organization_id, team_id)
        REFERENCES public.teams(organization_id, id) ON DELETE RESTRICT,
    CONSTRAINT team_management_audit_membership_fk
        FOREIGN KEY (organization_id, team_membership_id)
        REFERENCES public.team_memberships(organization_id, id) ON DELETE RESTRICT,
    CONSTRAINT team_management_audit_target_user_fk
        FOREIGN KEY (organization_id, target_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT team_management_audit_actor_fk
        FOREIGN KEY (organization_id, actor_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    CONSTRAINT team_management_audit_shape CHECK (
        (action = 'team_created' AND team_membership_id IS NULL AND target_user_id IS NULL
          AND before_values IS NULL)
        OR
        (action IN ('team_member_assigned', 'team_member_removed')
          AND team_membership_id IS NOT NULL AND target_user_id IS NOT NULL
          AND (before_values IS NULL OR jsonb_typeof(before_values) = 'object'))
    )
);
CREATE INDEX team_management_audit_org_created_idx
    ON public.team_management_audit (organization_id, created_at DESC);
CREATE INDEX team_management_audit_team_created_idx
    ON public.team_management_audit (organization_id, team_id, created_at DESC);

ALTER TABLE public.team_management_audit ENABLE ROW LEVEL SECURITY;
CREATE POLICY deny_direct_team_audit_api ON public.team_management_audit
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
REVOKE ALL PRIVILEGES ON TABLE public.team_management_audit
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.team_management_audit TO service_role;

CREATE FUNCTION public.create_organization_team(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_name text,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    actor_membership_id uuid;
    team_id uuid;
    team_status text;
    clean_name text;
    clean_normalized_name text;
BEGIN
    IF p_organization_id IS NULL OR p_actor_user_id IS NULL OR p_name IS NULL
       OR length(pg_catalog.btrim(p_name)) NOT BETWEEN 1 AND 100
       OR p_name ~ '[[:cntrl:]]'
       OR (p_correlation_id IS NOT NULL AND
           (length(p_correlation_id) NOT BETWEEN 1 AND 100 OR p_correlation_id ~ '[[:cntrl:]]')) THEN
        RAISE EXCEPTION 'invalid_team_request' USING ERRCODE = '22023';
    END IF;
    clean_name := pg_catalog.btrim(p_name);
    clean_normalized_name := pg_catalog.lower(clean_name);

    PERFORM 1 FROM public.organizations AS o
    WHERE o.id = p_organization_id AND o.status = 'active'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE = '42501';
    END IF;
    SELECT m.id INTO actor_membership_id
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id
      AND m.user_id = p_actor_user_id AND m.role = 'admin' AND m.status = 'active'
    FOR UPDATE;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.teams (organization_id, name, normalized_name, status)
    VALUES (p_organization_id, clean_name, clean_normalized_name, 'active')
    ON CONFLICT (organization_id, normalized_name) DO NOTHING
    RETURNING id INTO team_id;

    IF team_id IS NULL THEN
        SELECT t.id, t.status INTO team_id, team_status
        FROM public.teams AS t
        WHERE t.organization_id = p_organization_id
          AND t.normalized_name = clean_normalized_name;
        IF team_status <> 'active' THEN
            RAISE EXCEPTION 'team_name_unavailable' USING ERRCODE = '23505';
        END IF;
        RETURN team_id;
    END IF;

    INSERT INTO public.team_management_audit (
        organization_id, team_id, actor_user_id, action, after_values, correlation_id
    ) VALUES (
        p_organization_id, team_id, p_actor_user_id, 'team_created',
        pg_catalog.jsonb_build_object('name', clean_name, 'status', 'active'), p_correlation_id
    );
    RETURN team_id;
END;
$function$;

CREATE FUNCTION public.set_organization_team_member(
    p_organization_id uuid,
    p_team_id uuid,
    p_actor_user_id uuid,
    p_user_id uuid,
    p_status text,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    actor_membership_id uuid;
    target_role text;
    target_status text;
    team_membership_id uuid;
    old_status text;
    old_role text;
    derived_team_role text;
    did_change boolean := false;
    audit_action text;
BEGIN
    IF p_organization_id IS NULL OR p_team_id IS NULL OR p_actor_user_id IS NULL
       OR p_user_id IS NULL OR p_status NOT IN ('active', 'inactive')
       OR p_status IS NULL
       OR (p_correlation_id IS NOT NULL AND
           (length(p_correlation_id) NOT BETWEEN 1 AND 100 OR p_correlation_id ~ '[[:cntrl:]]')) THEN
        RAISE EXCEPTION 'invalid_team_membership_request' USING ERRCODE = '22023';
    END IF;

    PERFORM 1 FROM public.organizations AS o
    WHERE o.id = p_organization_id AND o.status = 'active'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE = '42501';
    END IF;
    SELECT m.id INTO actor_membership_id
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id
      AND m.user_id = p_actor_user_id AND m.role = 'admin' AND m.status = 'active'
    FOR UPDATE;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE = '42501';
    END IF;

    PERFORM 1 FROM public.teams AS t
    WHERE t.organization_id = p_organization_id AND t.id = p_team_id AND t.status = 'active'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'team_not_found' USING ERRCODE = 'P0002';
    END IF;

    SELECT m.role, m.status INTO target_role, target_status
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id AND m.user_id = p_user_id
    FOR UPDATE;
    IF target_status IS NULL THEN
        RAISE EXCEPTION 'organization_membership_not_found' USING ERRCODE = 'P0002';
    END IF;

    SELECT tm.id, tm.role, tm.status
      INTO team_membership_id, old_role, old_status
    FROM public.team_memberships AS tm
    WHERE tm.organization_id = p_organization_id
      AND tm.team_id = p_team_id AND tm.user_id = p_user_id
    FOR UPDATE;

    IF p_status = 'active' THEN
        IF target_status <> 'active' OR target_role NOT IN ('employee', 'team_manager') THEN
            RAISE EXCEPTION 'organization_membership_not_eligible' USING ERRCODE = '42501';
        END IF;
        derived_team_role := CASE WHEN target_role = 'team_manager' THEN 'manager' ELSE 'member' END;
        IF team_membership_id IS NULL THEN
            INSERT INTO public.team_memberships (
                organization_id, team_id, user_id, role, status, assigned_by
            ) VALUES (
                p_organization_id, p_team_id, p_user_id, derived_team_role, 'active', p_actor_user_id
            ) RETURNING id INTO team_membership_id;
            did_change := true;
        ELSIF old_role IS DISTINCT FROM derived_team_role OR old_status IS DISTINCT FROM 'active' THEN
            UPDATE public.team_memberships AS tm
               SET role = derived_team_role, status = 'active',
                   assigned_by = p_actor_user_id, updated_at = pg_catalog.now()
             WHERE tm.organization_id = p_organization_id AND tm.id = team_membership_id;
            did_change := true;
        END IF;
        audit_action := 'team_member_assigned';
    ELSE
        IF team_membership_id IS NULL THEN
            RAISE EXCEPTION 'team_membership_not_found' USING ERRCODE = 'P0002';
        END IF;
        IF old_status = 'active' THEN
            UPDATE public.team_memberships AS tm
               SET status = 'inactive', assigned_by = p_actor_user_id,
                   updated_at = pg_catalog.now()
             WHERE tm.organization_id = p_organization_id AND tm.id = team_membership_id;
            did_change := true;
        END IF;
        audit_action := 'team_member_removed';
    END IF;

    IF did_change THEN
        INSERT INTO public.team_management_audit (
            organization_id, team_id, team_membership_id, target_user_id,
            actor_user_id, action, before_values, after_values, correlation_id
        ) VALUES (
            p_organization_id, p_team_id, team_membership_id, p_user_id,
            p_actor_user_id, audit_action,
            CASE WHEN old_status IS NULL THEN NULL ELSE
                pg_catalog.jsonb_build_object('role', old_role, 'status', old_status) END,
            pg_catalog.jsonb_build_object('role',
                CASE WHEN p_status = 'active' THEN derived_team_role ELSE old_role END,
                'status', p_status), p_correlation_id
        );
    END IF;
    RETURN team_membership_id;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_organization_team(uuid, uuid, text, text)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.create_organization_team(uuid, uuid, text, text)
    TO service_role;
REVOKE ALL ON FUNCTION public.set_organization_team_member(uuid, uuid, uuid, uuid, text, text)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.set_organization_team_member(uuid, uuid, uuid, uuid, text, text)
    TO service_role;

DO $postflight$
BEGIN
    IF NOT (SELECT relrowsecurity FROM pg_catalog.pg_class
            WHERE oid = 'public.team_management_audit'::regclass) THEN
        RAISE EXCEPTION 'team_management_audit_rls_missing';
    END IF;
    IF has_table_privilege('anon', 'public.team_management_audit', 'SELECT')
       OR has_table_privilege('authenticated', 'public.team_management_audit', 'SELECT')
       OR has_table_privilege('service_role', 'public.team_management_audit', 'INSERT') THEN
        RAISE EXCEPTION 'team_management_audit_privilege_mismatch';
    END IF;
    IF has_function_privilege('anon', 'public.create_organization_team(uuid,uuid,text,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.create_organization_team(uuid,uuid,text,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.create_organization_team(uuid,uuid,text,text)', 'EXECUTE')
       OR has_function_privilege('anon', 'public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.set_organization_team_member(uuid,uuid,uuid,uuid,text,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'team_management_rpc_privilege_mismatch';
    END IF;
END;
$postflight$;

COMMIT;

-- This is a forward-only proposal. If a later defect is found, keep audit rows
-- and issue a narrowly scoped corrective migration; do not restore direct table writes.
