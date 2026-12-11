-- ScrapeScout identity, organization, invitation, team, and membership schema.
--
-- CANDIDATE MIGRATION: review and validate in staging before owner-approved
-- execution. This migration adds schema only; it does not backfill identities,
-- create an organization, promote users, send invitations, or seed an Admin.
-- It requires 20261207_01_public_api_security_hardening.sql to have succeeded.
-- No old numbered migration is assumed to have run.
--
-- The public.users profile changes preserve all existing values. The password
-- hash column is made nullable so Auth-owned identities can receive profiles
-- without fabricating a password hash. Keep its values and column until every
-- external consumer is retired. The Auth FK is NOT VALID to preserve existing
-- rows pending a private owner-led identity reconciliation; it enforces new and
-- changed rows. Do not VALIDATE until that reconciliation is reviewed.
--
-- SECURITY DEFINER RPCs below must be created/owned by the reviewed migration
-- owner. Their execute ACL is limited to service_role; application callers must
-- supply actor IDs only from verified CurrentUser context. service_role bypasses
-- RLS, so the RPCs repeat organization and role checks.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
DECLARE
    table_name text;
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; refresh and review this candidate migration';
    END IF;
    IF to_regrole('anon') IS NULL OR to_regrole('authenticated') IS NULL
       OR to_regrole('service_role') IS NULL THEN
        RAISE EXCEPTION 'Required Supabase roles are missing';
    END IF;
    IF to_regclass('auth.users') IS NULL
       OR to_regclass('public.users') IS NULL
       OR to_regclass('public.projects') IS NULL THEN
        RAISE EXCEPTION 'Auth users and catalog-confirmed public base tables are required';
    END IF;

    FOREACH table_name IN ARRAY ARRAY[
        'organizations', 'organization_memberships', 'organization_invitations',
        'teams', 'team_memberships', 'membership_audit'
    ] LOOP
        IF to_regclass(format('public.%I', table_name)) IS NOT NULL THEN
            RAISE EXCEPTION 'Target object public.% already exists; refresh and reconcile', table_name;
        END IF;
    END LOOP;

    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'id' AND NOT a.attisdropped
          AND a.atttypid = 'uuid'::regtype AND a.attnotnull
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'hashed_password' AND a.attnotnull AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'email' AND a.atttypid = 'varchar'::regtype
          AND a.attnotnull AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.users'::regclass
          AND c.contype IN ('p', 'u')
          AND c.conkey = ARRAY[(SELECT a.attnum FROM pg_attribute AS a
                                WHERE a.attrelid = 'public.users'::regclass
                                  AND a.attname = 'email' AND NOT a.attisdropped)]::smallint[]
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'full_name' AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'created_at' AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attrdef AS d
        JOIN pg_attribute AS a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
        WHERE d.adrelid = 'public.users'::regclass AND a.attname = 'id'
    ) OR EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'public.users'::regclass AND c.contype = 'f'
          AND c.confrelid = 'auth.users'::regclass
    ) THEN
        RAISE EXCEPTION 'public.users differs from the reviewed profile baseline; stop and reconcile';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint AS c
        WHERE c.conrelid = 'auth.users'::regclass
          AND c.contype IN ('p', 'u')
          AND c.conkey = ARRAY[
              (SELECT a.attnum FROM pg_attribute AS a
               WHERE a.attrelid = 'auth.users'::regclass AND a.attname = 'id'
                 AND NOT a.attisdropped)
          ]::smallint[]
    ) THEN
        RAISE EXCEPTION 'auth.users(id) is not a verified unique/primary-key target';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'auth.users'::regclass AND a.attname = 'email'
          AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'auth.users'::regclass AND a.attname = 'email_confirmed_at'
          AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'auth.users'::regclass AND a.attname = 'raw_user_meta_data'
          AND NOT a.attisdropped
    ) THEN
        RAISE EXCEPTION 'Auth profile-creation contract differs from catalog snapshot';
    END IF;
END;
$preflight$;

-- Bind public profiles to the same canonical Auth identity. NOT VALID keeps
-- existing rows untouched for a separate owner-reviewed reconciliation.
ALTER TABLE public.users ALTER COLUMN hashed_password DROP NOT NULL;
ALTER TABLE public.users ALTER COLUMN id DROP DEFAULT;
ALTER TABLE public.users
    ADD CONSTRAINT users_auth_identity_fk
    FOREIGN KEY (id) REFERENCES auth.users(id)
    ON DELETE RESTRICT NOT VALID;

CREATE TABLE public.organizations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    slug text NOT NULL UNIQUE CHECK (slug = lower(btrim(slug)) AND length(slug) > 0),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive')),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now()
);

CREATE TABLE public.organization_memberships (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL
        REFERENCES public.organizations(id) ON DELETE RESTRICT,
    user_id uuid NOT NULL
        REFERENCES auth.users(id) ON DELETE RESTRICT,
    role text NOT NULL
        CHECK (role IN ('admin', 'employee', 'team_manager', 'viewer')),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive', 'suspended')),
    created_via text NOT NULL DEFAULT 'invitation'
        CHECK (created_via IN ('invitation', 'owner_bootstrap', 'admin_action')),
    invited_by uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT organization_memberships_inviter_check CHECK (
        (created_via = 'owner_bootstrap' AND invited_by IS NULL)
        OR (created_via <> 'owner_bootstrap' AND invited_by IS NOT NULL)
    ),
    CONSTRAINT organization_memberships_org_user_unique
        UNIQUE (organization_id, user_id),
    CONSTRAINT organization_memberships_org_id_unique
        UNIQUE (organization_id, id)
);

CREATE UNIQUE INDEX organization_memberships_one_active_org_per_user
    ON public.organization_memberships (user_id)
    WHERE status = 'active';
CREATE INDEX organization_memberships_user_status_idx
    ON public.organization_memberships (user_id, status);
CREATE INDEX organization_memberships_org_status_role_idx
    ON public.organization_memberships (organization_id, status, role);

CREATE TABLE public.teams (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL
        REFERENCES public.organizations(id) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    normalized_name text NOT NULL CHECK (
        normalized_name = lower(btrim(normalized_name))
        AND length(normalized_name) > 0
    ),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive')),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT teams_org_id_unique UNIQUE (organization_id, id),
    CONSTRAINT teams_org_name_unique UNIQUE (organization_id, normalized_name)
);

CREATE TABLE public.team_memberships (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    team_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('member', 'manager')),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive')),
    assigned_by uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT team_memberships_team_org_fk
        FOREIGN KEY (organization_id, team_id)
        REFERENCES public.teams(organization_id, id) ON DELETE RESTRICT,
    CONSTRAINT team_memberships_user_org_fk
        FOREIGN KEY (organization_id, user_id)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,
    CONSTRAINT team_memberships_team_user_unique UNIQUE (team_id, user_id)
);
CREATE INDEX team_memberships_active_user_org_idx
    ON public.team_memberships (user_id, organization_id, status);
CREATE INDEX team_memberships_org_team_status_idx
    ON public.team_memberships (organization_id, team_id, status);

CREATE TABLE public.organization_invitations (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL
        REFERENCES public.organizations(id) ON DELETE RESTRICT,
    email text NOT NULL CHECK (
        email = lower(btrim(email)) AND length(email) > 0
    ),
    role text NOT NULL CHECK (role IN ('employee', 'team_manager', 'viewer')),
    token_digest text NOT NULL UNIQUE CHECK (token_digest ~ '^[0-9a-f]{64}$'),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'revoked', 'expired')),
    expires_at timestamptz NOT NULL,
    invited_by_membership_id uuid NOT NULL,
    accepted_user_id uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
    accepted_at timestamptz,
    revoked_by_membership_id uuid,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT organization_invitations_inviter_org_fk
        FOREIGN KEY (organization_id, invited_by_membership_id)
        REFERENCES public.organization_memberships(organization_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT organization_invitations_revoker_org_fk
        FOREIGN KEY (organization_id, revoked_by_membership_id)
        REFERENCES public.organization_memberships(organization_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT organization_invitations_org_id_unique UNIQUE (organization_id, id),
    CONSTRAINT organization_invitations_expiry_check CHECK (expires_at > created_at),
    CONSTRAINT organization_invitations_acceptance_check CHECK (
        (status = 'accepted' AND accepted_user_id IS NOT NULL AND accepted_at IS NOT NULL)
        OR (status <> 'accepted' AND accepted_user_id IS NULL AND accepted_at IS NULL)
    ),
    CONSTRAINT organization_invitations_revocation_check CHECK (
        (status = 'revoked' AND revoked_by_membership_id IS NOT NULL AND revoked_at IS NOT NULL)
        OR (status <> 'revoked' AND revoked_by_membership_id IS NULL AND revoked_at IS NULL)
    )
);
CREATE UNIQUE INDEX organization_invitations_one_pending_email
    ON public.organization_invitations (organization_id, lower(email))
    WHERE status = 'pending';
CREATE INDEX organization_invitations_status_expiry_idx
    ON public.organization_invitations (status, expires_at);

CREATE TABLE public.membership_audit (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL
        REFERENCES public.organizations(id) ON DELETE RESTRICT,
    target_membership_id uuid,
    invitation_id uuid,
    actor_type text NOT NULL CHECK (actor_type IN ('user', 'system_operator')),
    actor_user_id uuid,
    actor_label text,
    action text NOT NULL CHECK (action IN (
        'owner_bootstrap', 'invitation_created', 'invitation_accepted',
        'membership_updated', 'invitation_revoked'
    )),
    before_values jsonb,
    after_values jsonb,
    correlation_id text,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    CONSTRAINT membership_audit_target_org_fk
        FOREIGN KEY (organization_id, target_membership_id)
        REFERENCES public.organization_memberships(organization_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT membership_audit_invitation_org_fk
        FOREIGN KEY (organization_id, invitation_id)
        REFERENCES public.organization_invitations(organization_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT membership_audit_user_actor_org_fk
        FOREIGN KEY (organization_id, actor_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,
    CONSTRAINT membership_audit_actor_shape CHECK (
        (actor_type = 'user' AND actor_user_id IS NOT NULL
            AND actor_label IS NULL)
        OR (actor_type = 'system_operator' AND actor_user_id IS NULL
            AND actor_label IS NOT NULL AND length(btrim(actor_label)) > 0)
    ),
    CONSTRAINT membership_audit_target_shape CHECK (
        (action IN ('invitation_created', 'invitation_revoked')
            AND invitation_id IS NOT NULL AND target_membership_id IS NULL)
        OR (action IN ('owner_bootstrap', 'invitation_accepted', 'membership_updated')
            AND target_membership_id IS NOT NULL AND invitation_id IS NULL)
    ),
    CONSTRAINT membership_audit_values_object CHECK (
        (before_values IS NULL OR jsonb_typeof(before_values) = 'object')
        AND (after_values IS NULL OR jsonb_typeof(after_values) = 'object')
    )
);
CREATE INDEX membership_audit_org_created_idx
    ON public.membership_audit (organization_id, created_at DESC);
CREATE INDEX membership_audit_target_created_idx
    ON public.membership_audit (target_membership_id, created_at DESC);
CREATE INDEX membership_audit_actor_created_idx
    ON public.membership_audit (actor_user_id, created_at DESC);

-- All tenant tables default to RLS plus a restrictive deny policy for direct
-- Data API roles. service_role bypasses RLS and is granted only listed rights.
ALTER TABLE public.organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.teams ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.team_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.membership_audit ENABLE ROW LEVEL SECURITY;

CREATE POLICY deny_direct_api ON public.organizations
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.organization_memberships
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.organization_invitations
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.teams
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.team_memberships
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY deny_direct_api ON public.membership_audit
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

REVOKE ALL PRIVILEGES ON TABLE
    public.organizations, public.organization_memberships,
    public.organization_invitations, public.teams,
    public.team_memberships, public.membership_audit
FROM PUBLIC, anon, authenticated, service_role;

GRANT SELECT ON TABLE public.organizations TO service_role;
GRANT SELECT ON TABLE public.organization_memberships TO service_role;
GRANT SELECT ON TABLE public.organization_invitations TO service_role;
GRANT SELECT ON TABLE public.teams TO service_role;
GRANT SELECT ON TABLE public.team_memberships TO service_role;
GRANT SELECT ON TABLE public.membership_audit TO service_role;

CREATE FUNCTION public.change_organization_membership(
    p_organization_id uuid,
    p_membership_id uuid,
    p_actor_user_id uuid,
    p_new_role text,
    p_new_status text,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    actor_membership_id uuid;
    target_user_id uuid;
    old_role text;
    old_status text;
    new_membership_id uuid;
BEGIN
    IF p_organization_id IS NULL OR p_membership_id IS NULL
       OR p_actor_user_id IS NULL
       OR p_new_role IS NULL OR p_new_role NOT IN ('employee', 'team_manager', 'viewer')
       OR p_new_status IS NULL OR p_new_status NOT IN ('active', 'inactive', 'suspended') THEN
        RAISE EXCEPTION 'invalid_membership_change' USING ERRCODE = '22023';
    END IF;

    PERFORM 1 FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id
      AND m.status = 'active' AND m.role = 'admin'
    ORDER BY m.id FOR UPDATE;

    SELECT m.id INTO actor_membership_id
    FROM public.organization_memberships AS m
    JOIN public.organizations AS o ON o.id = m.organization_id
    WHERE m.organization_id = p_organization_id
      AND m.user_id = p_actor_user_id
      AND m.status = 'active' AND m.role = 'admin' AND o.status = 'active'
    FOR UPDATE;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE = '42501';
    END IF;

    SELECT m.user_id, m.role, m.status
      INTO target_user_id, old_role, old_status
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id AND m.id = p_membership_id
    FOR UPDATE;
    IF target_user_id IS NULL THEN
        RAISE EXCEPTION 'membership_not_found' USING ERRCODE = 'P0002';
    END IF;
    IF old_role = 'admin' THEN
        RAISE EXCEPTION 'admin_role_changes_require_owner_bootstrap_process'
            USING ERRCODE = '42501';
    END IF;

    UPDATE public.organization_memberships
       SET role = p_new_role,
           status = p_new_status,
           updated_at = pg_catalog.now()
     WHERE organization_id = p_organization_id AND id = p_membership_id
     RETURNING id INTO new_membership_id;

    -- Remove stale team authority when membership role/status no longer grants it.
    UPDATE public.team_memberships
       SET status = 'inactive', updated_at = pg_catalog.now()
     WHERE organization_id = p_organization_id
       AND user_id = target_user_id
       AND status = 'active'
       AND (p_new_status <> 'active'
            OR (role = 'manager' AND p_new_role <> 'team_manager')
            OR (role = 'member' AND p_new_role <> 'employee'));

    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships AS m
        WHERE m.organization_id = p_organization_id
          AND m.role = 'admin' AND m.status = 'active'
    ) THEN
        RAISE EXCEPTION 'organization_must_retain_active_admin' USING ERRCODE = '23514';
    END IF;

    INSERT INTO public.membership_audit (
        organization_id, target_membership_id, actor_type, actor_user_id,
        action, before_values, after_values, correlation_id
    ) VALUES (
        p_organization_id, p_membership_id, 'user', p_actor_user_id,
        'membership_updated',
        pg_catalog.jsonb_build_object('role', old_role, 'status', old_status),
        pg_catalog.jsonb_build_object('role', p_new_role, 'status', p_new_status),
        p_correlation_id
    );
    RETURN new_membership_id;
END;
$function$;

CREATE FUNCTION public.create_organization_invitation(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_email text,
    p_role text,
    p_token_digest text,
    p_expires_at timestamptz,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    actor_membership_id uuid;
    invitation_id uuid;
BEGIN
    IF p_organization_id IS NULL OR p_actor_user_id IS NULL
       OR p_email IS NULL OR length(btrim(p_email)) = 0
       OR p_role IS NULL OR p_role NOT IN ('employee', 'team_manager', 'viewer')
       OR p_token_digest IS NULL OR p_token_digest !~ '^[0-9a-f]{64}$'
       OR p_expires_at IS NULL OR p_expires_at <= pg_catalog.now() THEN
        RAISE EXCEPTION 'invalid_organization_invitation' USING ERRCODE = '22023';
    END IF;

    SELECT m.id INTO actor_membership_id
    FROM public.organization_memberships AS m
    JOIN public.organizations AS o ON o.id = m.organization_id
    WHERE m.organization_id = p_organization_id
      AND m.user_id = p_actor_user_id
      AND m.role = 'admin' AND m.status = 'active'
      AND o.status = 'active'
    FOR UPDATE OF m;
    IF actor_membership_id IS NULL THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.organization_invitations (
        organization_id, email, role, token_digest, expires_at,
        invited_by_membership_id
    ) VALUES (
        p_organization_id, lower(btrim(p_email)), p_role, p_token_digest,
        p_expires_at, actor_membership_id
    ) RETURNING id INTO invitation_id;

    INSERT INTO public.membership_audit (
        organization_id, invitation_id, actor_type, actor_user_id,
        action, after_values, correlation_id
    ) VALUES (
        p_organization_id, invitation_id, 'user', p_actor_user_id,
        'invitation_created',
        pg_catalog.jsonb_build_object('email', lower(btrim(p_email)), 'role', p_role,
                                      'expires_at', p_expires_at),
        p_correlation_id
    );

    RETURN invitation_id;
END;
$function$;

CREATE FUNCTION public.accept_organization_invitation(
    p_token_digest text,
    p_auth_user_id uuid,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    invitation public.organization_invitations%ROWTYPE;
    auth_email text;
    auth_confirmed boolean;
    existing_profile_email text;
    profile_name text;
    membership_id uuid;
BEGIN
    IF p_token_digest IS NULL OR p_token_digest !~ '^[0-9a-f]{64}$'
       OR p_auth_user_id IS NULL THEN
        RAISE EXCEPTION 'invalid_invitation_acceptance' USING ERRCODE = '22023';
    END IF;

    SELECT i.* INTO invitation
    FROM public.organization_invitations AS i
    WHERE i.token_digest = p_token_digest
    FOR UPDATE;
    IF invitation.id IS NULL OR invitation.status <> 'pending'
       OR invitation.expires_at <= pg_catalog.now() THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE = 'P0002';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.organization_memberships AS inviter
        JOIN public.organizations AS organization_row
          ON organization_row.id = inviter.organization_id
        WHERE inviter.organization_id = invitation.organization_id
          AND inviter.id = invitation.invited_by_membership_id
          AND inviter.role = 'admin' AND inviter.status = 'active'
          AND organization_row.status = 'active'
    ) THEN
        RAISE EXCEPTION 'invitation_unavailable' USING ERRCODE = 'P0002';
    END IF;

    SELECT u.email,
           (u.email_confirmed_at IS NOT NULL OR u.confirmed_at IS NOT NULL),
           pg_catalog.left(COALESCE(u.raw_user_meta_data ->> 'full_name', ''), 100)
      INTO auth_email, auth_confirmed, profile_name
    FROM auth.users AS u
    WHERE u.id = p_auth_user_id AND u.deleted_at IS NULL
      AND u.is_anonymous = false
    FOR SHARE;
    IF auth_email IS NULL OR NOT auth_confirmed
       OR lower(btrim(auth_email)) <> invitation.email THEN
        RAISE EXCEPTION 'confirmed_auth_email_must_match_invitation'
            USING ERRCODE = '42501';
    END IF;

    SELECT u.email INTO existing_profile_email
    FROM public.users AS u WHERE u.id = p_auth_user_id FOR UPDATE;
    IF existing_profile_email IS NOT NULL THEN
        IF lower(btrim(existing_profile_email)) <> lower(btrim(auth_email)) THEN
            RAISE EXCEPTION 'profile_auth_identity_conflict' USING ERRCODE = '23505';
        END IF;
    ELSE
        IF EXISTS (
            SELECT 1 FROM public.users AS u
            WHERE lower(btrim(u.email)) = lower(btrim(auth_email))
              AND u.id <> p_auth_user_id
        ) THEN
            RAISE EXCEPTION 'profile_email_conflict_requires_owner_review'
                USING ERRCODE = '23505';
        END IF;
        INSERT INTO public.users (id, email, full_name)
        VALUES (p_auth_user_id, auth_email, profile_name);
    END IF;

    INSERT INTO public.organization_memberships (
        organization_id, user_id, role, status, created_via, invited_by
    ) VALUES (
        invitation.organization_id, p_auth_user_id, invitation.role,
        'active', 'invitation',
        (SELECT m.user_id FROM public.organization_memberships AS m
         WHERE m.organization_id = invitation.organization_id
           AND m.id = invitation.invited_by_membership_id)
    ) RETURNING id INTO membership_id;

    INSERT INTO public.membership_audit (
        organization_id, target_membership_id, actor_type, actor_user_id,
        action, after_values, correlation_id
    ) VALUES (
        invitation.organization_id, membership_id, 'user', p_auth_user_id,
        'invitation_accepted',
        pg_catalog.jsonb_build_object('role', invitation.role, 'status', 'active'),
        p_correlation_id
    );

    UPDATE public.organization_invitations
       SET status = 'accepted', accepted_user_id = p_auth_user_id,
           accepted_at = pg_catalog.now(), updated_at = pg_catalog.now()
     WHERE id = invitation.id;

    RETURN membership_id;
END;
$function$;

CREATE FUNCTION public.revoke_organization_invitation(
    p_organization_id uuid,
    p_invitation_id uuid,
    p_actor_user_id uuid,
    p_correlation_id text DEFAULT NULL
) RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    actor_membership_id uuid;
    invitation_role text;
BEGIN
    IF p_organization_id IS NULL OR p_invitation_id IS NULL OR p_actor_user_id IS NULL THEN
        RAISE EXCEPTION 'invalid_invitation_revocation' USING ERRCODE = '22023';
    END IF;

    PERFORM 1 FROM public.organization_memberships AS m
    JOIN public.organizations AS o ON o.id = m.organization_id
    WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_user_id
      AND m.role = 'admin' AND m.status = 'active' AND o.status = 'active'
    FOR UPDATE OF m;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE = '42501';
    END IF;

    SELECT i.role INTO invitation_role
    FROM public.organization_invitations AS i
    WHERE i.organization_id = p_organization_id AND i.id = p_invitation_id
      AND i.status = 'pending'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'pending_invitation_not_found' USING ERRCODE = 'P0002';
    END IF;

    SELECT m.id INTO actor_membership_id
    FROM public.organization_memberships AS m
    WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_user_id
      AND m.role = 'admin' AND m.status = 'active';

    UPDATE public.organization_invitations
       SET status = 'revoked', revoked_by_membership_id = actor_membership_id,
           revoked_at = pg_catalog.now(), updated_at = pg_catalog.now()
     WHERE organization_id = p_organization_id AND id = p_invitation_id;

    INSERT INTO public.membership_audit (
        organization_id, invitation_id, actor_type, actor_user_id,
        action, before_values, after_values, correlation_id
    ) VALUES (
        p_organization_id, p_invitation_id, 'user', p_actor_user_id,
        'invitation_revoked',
        pg_catalog.jsonb_build_object('role', invitation_role, 'status', 'pending'),
        pg_catalog.jsonb_build_object('role', invitation_role, 'status', 'revoked'),
        p_correlation_id
    );
    RETURN p_invitation_id;
END;
$function$;

REVOKE ALL PRIVILEGES ON FUNCTION public.change_organization_membership(
    uuid, uuid, uuid, text, text, text
) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL PRIVILEGES ON FUNCTION public.create_organization_invitation(
    uuid, uuid, text, text, text, timestamptz, text
) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL PRIVILEGES ON FUNCTION public.accept_organization_invitation(
    text, uuid, text
) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL PRIVILEGES ON FUNCTION public.revoke_organization_invitation(
    uuid, uuid, uuid, text
) FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.change_organization_membership(
    uuid, uuid, uuid, text, text, text
) TO service_role;
GRANT EXECUTE ON FUNCTION public.create_organization_invitation(
    uuid, uuid, text, text, text, timestamptz, text
) TO service_role;
GRANT EXECUTE ON FUNCTION public.accept_organization_invitation(
    text, uuid, text
) TO service_role;
GRANT EXECUTE ON FUNCTION public.revoke_organization_invitation(
    uuid, uuid, uuid, text
) TO service_role;

DO $postflight$
DECLARE
    relation_name text;
    privilege_name text;
    expected_privilege boolean;
BEGIN
    FOREACH relation_name IN ARRAY ARRAY[
        'organizations', 'organization_memberships', 'organization_invitations',
        'teams', 'team_memberships', 'membership_audit'
    ] LOOP
        IF NOT (SELECT relrowsecurity FROM pg_class
                WHERE oid = format('public.%I', relation_name)::regclass) THEN
            RAISE EXCEPTION 'RLS missing on public.%', relation_name;
        END IF;
        FOREACH privilege_name IN ARRAY ARRAY[
            'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
            'REFERENCES', 'TRIGGER', 'MAINTAIN'
        ] LOOP
            IF has_table_privilege('anon', format('public.%I', relation_name), privilege_name)
               OR has_table_privilege('authenticated', format('public.%I', relation_name), privilege_name) THEN
                RAISE EXCEPTION 'Direct API table privilege remains on public.%', relation_name;
            END IF;
            expected_privilege := privilege_name = 'SELECT';
            IF has_table_privilege('service_role', format('public.%I', relation_name), privilege_name)
               IS DISTINCT FROM expected_privilege THEN
                RAISE EXCEPTION 'Unexpected service_role table privilege on public.%', relation_name;
            END IF;
        END LOOP;
    END LOOP;

    IF has_function_privilege('anon', 'public.change_organization_membership(uuid,uuid,uuid,text,text,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.change_organization_membership(uuid,uuid,uuid,text,text,text)', 'EXECUTE')
       OR has_function_privilege('anon', 'public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)', 'EXECUTE')
       OR has_function_privilege('anon', 'public.accept_organization_invitation(text,uuid,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.accept_organization_invitation(text,uuid,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Direct API execution privilege remains on an identity RPC';
    END IF;
    IF NOT has_function_privilege('service_role', 'public.change_organization_membership(uuid,uuid,uuid,text,text,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.accept_organization_invitation(text,uuid,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Required service_role identity RPC privilege is missing';
    END IF;
    IF has_function_privilege('anon', 'public.revoke_organization_invitation(uuid,uuid,uuid,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.revoke_organization_invitation(uuid,uuid,uuid,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.revoke_organization_invitation(uuid,uuid,uuid,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Invitation revocation function ACL is misconfigured';
    END IF;
END;
$postflight$;

COMMIT;
