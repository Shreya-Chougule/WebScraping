-- Candidate migration: atomically bind Team Manager invitation acceptance to
-- the Admin-selected active team. Hosted execution requires separate approval.
-- Depends on migrations 20261207_03, 20261211_16, and 20261220_32.

BEGIN;

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR pg_catalog.to_regclass('public.organization_invitations') IS NULL
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('public.team_memberships') IS NULL
       OR pg_catalog.to_regclass('public.team_management_audit') IS NULL
       OR pg_catalog.to_regclass('public.teams') IS NULL
       OR pg_catalog.to_regprocedure('public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)') IS NULL
       OR pg_catalog.to_regprocedure('public.accept_organization_invitation(text,uuid,text)') IS NULL THEN
        RAISE EXCEPTION 'team_manager_invitation_dependencies_missing';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
         WHERE attrelid='public.organization_invitations'::regclass
           AND attname='team_id' AND NOT attisdropped
    ) OR pg_catalog.to_regprocedure('public.create_organization_team_manager_invitation(uuid,uuid,text,uuid,text,timestamptz,text)') IS NOT NULL
      OR pg_catalog.to_regprocedure('public.accept_organization_invitation_with_team_assignment(text,uuid,text)') IS NOT NULL THEN
        RAISE EXCEPTION 'team_manager_invitation_object_collision';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='service_role') THEN
        RAISE EXCEPTION 'supabase_service_role_required';
    END IF;
END;
$preflight$;

DO $legacy_preflight$
BEGIN
    IF pg_catalog.to_regprocedure(
        'public.accept_organization_invitation_core_34(text,uuid,text)'
    ) IS NOT NULL THEN
        RAISE EXCEPTION 'invitation_core_object_collision';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc
        WHERE oid = pg_catalog.to_regprocedure(
            'public.accept_organization_invitation(text,uuid,text)'
        )
        AND pg_catalog.pg_get_userbyid(proowner) = current_user
    ) THEN
        RAISE EXCEPTION 'invitation_function_owner_mismatch';
    END IF;
END;
$legacy_preflight$;

ALTER TABLE public.organization_invitations ADD COLUMN team_id uuid;
ALTER TABLE public.organization_invitations
    ADD CONSTRAINT organization_invitations_team_org_fk
        FOREIGN KEY (organization_id, team_id)
        REFERENCES public.teams(organization_id, id) ON DELETE RESTRICT,
    ADD CONSTRAINT organization_invitations_team_role_check
        CHECK (team_id IS NULL OR role='team_manager'),
    ADD CONSTRAINT organization_invitations_manager_pending_team_check
        CHECK (role<>'team_manager' OR status<>'pending' OR team_id IS NOT NULL);

CREATE INDEX organization_invitations_team_pending_idx
    ON public.organization_invitations(organization_id, team_id, expires_at)
    WHERE status='pending' AND role='team_manager';

CREATE FUNCTION public.create_organization_team_manager_invitation(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_email text,
    p_team_id uuid,
    p_token_digest text,
    p_expires_at timestamptz,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE
    actor_membership_id uuid;
    invitation_id uuid;
BEGIN
    IF p_organization_id IS NULL OR p_actor_user_id IS NULL OR p_team_id IS NULL
       OR p_email IS NULL OR length(pg_catalog.btrim(p_email)) NOT BETWEEN 3 AND 254
       OR p_email ~ '[[:cntrl:]]' OR p_email !~ '^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$'
       OR p_token_digest IS NULL OR p_token_digest !~ '^[0-9a-f]{64}$'
       OR p_expires_at IS NULL OR p_expires_at<=pg_catalog.clock_timestamp()
       OR (p_correlation_id IS NOT NULL AND
           (length(p_correlation_id) NOT BETWEEN 1 AND 100 OR p_correlation_id ~ '[[:cntrl:]]')) THEN
        RAISE EXCEPTION 'invalid_team_manager_invitation' USING ERRCODE='22023';
    END IF;

    -- Match the established team-write lock order: organization, Admin
    -- membership, then team. This serializes invite creation with team and
    -- membership changes without exposing a partial invitation.
    PERFORM 1 FROM public.organizations o
     WHERE o.id=p_organization_id AND o.status='active' FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE='42501';
    END IF;
    SELECT m.id INTO actor_membership_id
      FROM public.organization_memberships m
     WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_user_id
       AND m.role='admin' AND m.status='active'
     FOR UPDATE;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE='42501';
    END IF;
    PERFORM 1 FROM public.teams t
     WHERE t.organization_id=p_organization_id AND t.id=p_team_id AND t.status='active'
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_team_required' USING ERRCODE='42501';
    END IF;

    INSERT INTO public.organization_invitations(
        organization_id,email,role,team_id,token_digest,expires_at,invited_by_membership_id
    ) VALUES (
        p_organization_id,pg_catalog.lower(pg_catalog.btrim(p_email)),'team_manager',p_team_id,
        p_token_digest,p_expires_at,actor_membership_id
    ) RETURNING id INTO invitation_id;

    INSERT INTO public.membership_audit(
        organization_id,invitation_id,actor_type,actor_user_id,action,after_values,correlation_id
    ) VALUES (
        p_organization_id,invitation_id,'user',p_actor_user_id,'invitation_created',
        pg_catalog.jsonb_build_object('email',pg_catalog.lower(pg_catalog.btrim(p_email)),
            'role','team_manager','team_id',p_team_id,'expires_at',p_expires_at),p_correlation_id
    );
    RETURN invitation_id;
END;
$function$;

ALTER FUNCTION public.accept_organization_invitation(text,uuid,text)
    RENAME TO accept_organization_invitation_core_34;

REVOKE ALL ON FUNCTION public.accept_organization_invitation_core_34(text,uuid,text)
    FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.accept_organization_invitation_with_team_assignment(
    p_token_digest text,
    p_auth_user_id uuid,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE
    invitation public.organization_invitations%ROWTYPE;
    initial_org_id uuid;
    initial_team_id uuid;
    initial_role text;
    membership_id uuid;
    inviter_user_id uuid;
    team_membership_id uuid;
BEGIN
    IF p_token_digest IS NULL OR p_token_digest !~ '^[0-9a-f]{64}$'
       OR p_auth_user_id IS NULL
       OR (p_correlation_id IS NOT NULL AND
           (length(p_correlation_id) NOT BETWEEN 1 AND 100 OR p_correlation_id ~ '[[:cntrl:]]')) THEN
        RAISE EXCEPTION 'invalid_invitation_acceptance' USING ERRCODE='22023';
    END IF;

    -- Read immutable scope, then lock in the business-write order before
    -- locking the invitation row. The old acceptance RPC is called only after
    -- revalidation and runs in this same database transaction.
    SELECT i.organization_id,i.team_id,i.role
      INTO initial_org_id,initial_team_id,initial_role
      FROM public.organization_invitations i WHERE i.token_digest=p_token_digest;
    IF initial_org_id IS NULL THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
    END IF;
    PERFORM 1 FROM public.organizations o
     WHERE o.id=initial_org_id AND o.status='active' FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
    END IF;
    IF initial_role='team_manager' THEN
        IF initial_team_id IS NULL THEN
            RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
        END IF;
        PERFORM 1 FROM public.teams t
         WHERE t.organization_id=initial_org_id AND t.id=initial_team_id AND t.status='active'
         FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
        END IF;
    END IF;

    SELECT i.* INTO invitation FROM public.organization_invitations i
     WHERE i.token_digest=p_token_digest FOR UPDATE;
    IF invitation.id IS NULL OR invitation.status<>'pending'
       OR invitation.expires_at<=pg_catalog.clock_timestamp()
       OR invitation.organization_id IS DISTINCT FROM initial_org_id
       OR invitation.role IS DISTINCT FROM initial_role
       OR invitation.team_id IS DISTINCT FROM initial_team_id THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
    END IF;
    IF invitation.role='team_manager' AND invitation.team_id IS NULL THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
    END IF;

    SELECT m.user_id INTO inviter_user_id
      FROM public.organization_memberships m
     WHERE m.organization_id=invitation.organization_id
       AND m.id=invitation.invited_by_membership_id
       AND m.role='admin' AND m.status='active';
    IF inviter_user_id IS NULL THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE='P0002';
    END IF;

    membership_id := public.accept_organization_invitation_core_34(
        p_token_digest,p_auth_user_id,p_correlation_id
    );

    IF invitation.role='team_manager' THEN
        INSERT INTO public.team_memberships(
            organization_id,team_id,user_id,role,status,assigned_by
        ) VALUES (
            invitation.organization_id,invitation.team_id,p_auth_user_id,'manager','active',inviter_user_id
        ) RETURNING id INTO team_membership_id;

        INSERT INTO public.team_management_audit(
            organization_id,team_id,team_membership_id,target_user_id,actor_user_id,
            action,before_values,after_values,correlation_id
        ) VALUES (
            invitation.organization_id,invitation.team_id,team_membership_id,p_auth_user_id,
            inviter_user_id,'team_member_assigned',NULL,
            pg_catalog.jsonb_build_object('role','manager','status','active','source','accepted_invitation'),
            p_correlation_id
        );
    END IF;
    RETURN membership_id;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_organization_team_manager_invitation(uuid,uuid,text,uuid,text,timestamptz,text)
    FROM PUBLIC,anon,authenticated,service_role;
REVOKE ALL ON FUNCTION public.accept_organization_invitation_with_team_assignment(text,uuid,text)
    FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.create_organization_team_manager_invitation(uuid,uuid,text,uuid,text,timestamptz,text)
    TO service_role;
GRANT EXECUTE ON FUNCTION public.accept_organization_invitation_with_team_assignment(text,uuid,text)
    TO service_role;

-- Preserve the legacy API while enforcing atomic team assignment.
CREATE FUNCTION public.accept_organization_invitation(
    p_token_digest text,
    p_auth_user_id uuid,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path=''
AS $legacy_facade$
    SELECT public.accept_organization_invitation_with_team_assignment(
        p_token_digest, p_auth_user_id, p_correlation_id
    );
$legacy_facade$;

REVOKE ALL ON FUNCTION public.accept_organization_invitation(text,uuid,text)
    FROM PUBLIC, anon, authenticated, service_role;

GRANT EXECUTE ON FUNCTION public.accept_organization_invitation(text,uuid,text)
    TO service_role;

DO $compatibility_postconditions$
BEGIN
    IF has_function_privilege(
        'service_role',
        'public.accept_organization_invitation_core_34(text,uuid,text)',
        'EXECUTE'
    ) OR has_function_privilege(
        'anon',
        'public.accept_organization_invitation_core_34(text,uuid,text)',
        'EXECUTE'
    ) OR has_function_privilege(
        'authenticated',
        'public.accept_organization_invitation_core_34(text,uuid,text)',
        'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'legacy_invitation_core_access_not_denied';
    END IF;

    IF NOT has_function_privilege(
        'service_role',
        'public.accept_organization_invitation(text,uuid,text)',
        'EXECUTE'
    ) OR has_function_privilege(
        'anon',
        'public.accept_organization_invitation(text,uuid,text)',
        'EXECUTE'
    ) OR has_function_privilege(
        'authenticated',
        'public.accept_organization_invitation(text,uuid,text)',
        'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'legacy_invitation_facade_privilege_mismatch';
    END IF;
END;
$compatibility_postconditions$;

DO $postconditions$
BEGIN
    IF NOT (SELECT relrowsecurity
              FROM pg_catalog.pg_class WHERE oid='public.organization_invitations'::regclass) THEN
        RAISE EXCEPTION 'team_manager_invitation_table_rls_postcondition_failed';
    END IF;
    IF has_function_privilege('anon','public.create_organization_team_manager_invitation(uuid,uuid,text,uuid,text,timestamptz,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.create_organization_team_manager_invitation(uuid,uuid,text,uuid,text,timestamptz,text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.create_organization_team_manager_invitation(uuid,uuid,text,uuid,text,timestamptz,text)','EXECUTE') THEN
        RAISE EXCEPTION 'team_manager_invitation_create_rpc_privilege_postcondition_failed';
    END IF;
    IF has_function_privilege('anon','public.accept_organization_invitation_with_team_assignment(text,uuid,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.accept_organization_invitation_with_team_assignment(text,uuid,text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.accept_organization_invitation_with_team_assignment(text,uuid,text)','EXECUTE') THEN
        RAISE EXCEPTION 'team_manager_invitation_accept_rpc_privilege_postcondition_failed';
    END IF;
END;
$postconditions$;

COMMIT;
