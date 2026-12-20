-- Candidate migration: persist verified employee skills for assignment fit.
-- No hosted execution is authorized by this file's presence.
-- Depends on migrations 20261207_03 and 20261208_06.

BEGIN;

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('public.organization_workforce_settings') IS NULL
       OR pg_catalog.to_regclass('public.team_memberships') IS NULL
       OR pg_catalog.to_regclass('public.teams') IS NULL THEN
        RAISE EXCEPTION 'workforce_skill_profile_dependencies_missing';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.organization_workforce_settings'::regclass
          AND attname = 'skills' AND NOT attisdropped
    ) OR pg_catalog.to_regclass('public.organization_workforce_profile_audit') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.list_organization_workforce(uuid,uuid)') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.set_organization_workforce_profile(uuid,uuid,uuid,text,integer,text[])') IS NOT NULL THEN
        RAISE EXCEPTION 'workforce_skill_profile_object_collision';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        RAISE EXCEPTION 'supabase_service_role_required';
    END IF;
END;
$preflight$;

ALTER TABLE public.organization_workforce_settings
    ADD COLUMN skills text[];
ALTER TABLE public.organization_workforce_settings
    ADD CONSTRAINT organization_workforce_skills_shape CHECK (
        skills IS NULL OR (
            pg_catalog.cardinality(skills) <= 30
            AND pg_catalog.array_position(skills, NULL) IS NULL
        )
    );

CREATE TABLE public.organization_workforce_profile_audit (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    target_user_id uuid NOT NULL,
    actor_user_id uuid NOT NULL,
    before_values jsonb,
    after_values jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(after_values) = 'object'),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, target_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (organization_id, actor_user_id)
        REFERENCES public.organization_memberships(organization_id, user_id) ON DELETE RESTRICT
);
CREATE INDEX organization_workforce_profile_audit_org_created_idx
    ON public.organization_workforce_profile_audit(organization_id, created_at DESC);
ALTER TABLE public.organization_workforce_profile_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.organization_workforce_profile_audit FORCE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.organization_workforce_profile_audit FROM PUBLIC, anon, authenticated, service_role;

CREATE FUNCTION public.list_organization_workforce(
    p_organization_id uuid, p_actor_id uuid
) RETURNS TABLE (
    organization_id uuid, user_id uuid, email text, full_name text,
    availability text, capacity integer, current_workload integer, skills text[]
)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, auth, pg_temp
AS $function$
DECLARE actor_role text;
BEGIN
    SELECT m.role INTO actor_role
      FROM public.organization_memberships m
      JOIN public.organizations o ON o.id = m.organization_id
     WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id
       AND m.status = 'active' AND o.status = 'active'
     FOR SHARE OF m;
    IF actor_role IS NULL OR actor_role NOT IN ('admin', 'team_manager') THEN
        RAISE EXCEPTION 'active_workforce_manager_required' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY
    SELECT m.organization_id, m.user_id, u.email::text, u.full_name::text,
           w.availability, w.capacity, w.current_workload, w.skills
      FROM public.organization_memberships m
      JOIN public.users u ON u.id = m.user_id
      JOIN public.organization_workforce_settings w
        ON w.organization_id = m.organization_id AND w.user_id = m.user_id
     WHERE m.organization_id = p_organization_id
       AND m.status = 'active' AND m.role = 'employee'
       AND (actor_role = 'admin' OR EXISTS (
            SELECT 1
              FROM public.team_memberships manager_team
              JOIN public.teams t
                ON t.organization_id = manager_team.organization_id
               AND t.id = manager_team.team_id AND t.status = 'active'
              JOIN public.team_memberships employee_team
                ON employee_team.organization_id = manager_team.organization_id
               AND employee_team.team_id = manager_team.team_id
               AND employee_team.status = 'active' AND employee_team.role = 'member'
             WHERE manager_team.organization_id = p_organization_id
               AND manager_team.user_id = p_actor_id
               AND manager_team.status = 'active' AND manager_team.role = 'manager'
               AND employee_team.user_id = m.user_id
       ))
     ORDER BY u.full_name NULLS LAST, m.user_id;
END;
$function$;

CREATE FUNCTION public.set_organization_workforce_profile(
    p_organization_id uuid, p_actor_id uuid, p_user_id uuid,
    p_availability text, p_capacity integer, p_skills text[]
) RETURNS public.organization_workforce_settings
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    actor_role text;
    result_row public.organization_workforce_settings;
    before_values jsonb;
BEGIN
    IF p_organization_id IS NULL OR p_actor_id IS NULL OR p_user_id IS NULL
       OR p_availability IS NULL OR p_availability NOT IN ('available', 'unavailable')
       OR p_capacity IS NULL OR p_capacity < 0 THEN
        RAISE EXCEPTION 'invalid_workforce_profile' USING ERRCODE = '22023';
    END IF;
    IF p_skills IS NOT NULL AND (
        pg_catalog.cardinality(p_skills) > 30
        OR pg_catalog.array_position(p_skills, NULL) IS NOT NULL
        OR EXISTS (
            SELECT 1 FROM pg_catalog.unnest(p_skills) AS item(value)
             WHERE pg_catalog.length(pg_catalog.btrim(item.value)) NOT BETWEEN 1 AND 60
                OR item.value ~ '[[:cntrl:]]'
        )
        OR pg_catalog.cardinality(p_skills) <> (
            SELECT pg_catalog.count(DISTINCT pg_catalog.lower(pg_catalog.btrim(item.value)))
              FROM pg_catalog.unnest(p_skills) AS item(value)
        )
    ) THEN
        RAISE EXCEPTION 'invalid_workforce_skill_list' USING ERRCODE = '22023';
    END IF;

    -- Follow the team-write RPC lock order (organization, memberships, team
    -- relationships, workforce row). This prevents a profile edit and a
    -- concurrent team-membership change from forming a lock cycle.
    PERFORM 1 FROM public.organizations o
     WHERE o.id = p_organization_id AND o.status = 'active'
     FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE = '42501';
    END IF;

    SELECT m.role INTO actor_role
      FROM public.organization_memberships m
      JOIN public.organizations o ON o.id = m.organization_id
     WHERE m.organization_id = p_organization_id AND m.user_id = p_actor_id
       AND m.status = 'active' AND o.status = 'active'
     FOR UPDATE OF m;
    IF actor_role IS NULL OR actor_role NOT IN ('admin', 'team_manager') THEN
        RAISE EXCEPTION 'active_workforce_manager_required' USING ERRCODE = '42501';
    END IF;
    PERFORM 1 FROM public.organization_memberships target
     WHERE target.organization_id = p_organization_id AND target.user_id = p_user_id
       AND target.status = 'active' AND target.role = 'employee'
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_employee_required' USING ERRCODE = '42501';
    END IF;
    IF actor_role = 'team_manager' AND NOT EXISTS (
        SELECT 1
          FROM public.team_memberships manager_team
          JOIN public.teams t
            ON t.organization_id = manager_team.organization_id
           AND t.id = manager_team.team_id AND t.status = 'active'
          JOIN public.team_memberships employee_team
            ON employee_team.organization_id = manager_team.organization_id
           AND employee_team.team_id = manager_team.team_id
           AND employee_team.status = 'active' AND employee_team.role = 'member'
         WHERE manager_team.organization_id = p_organization_id
           AND manager_team.user_id = p_actor_id
           AND manager_team.status = 'active' AND manager_team.role = 'manager'
           AND employee_team.user_id = p_user_id
    ) THEN
        RAISE EXCEPTION 'employee_outside_managed_team_scope' USING ERRCODE = '42501';
    END IF;

    SELECT pg_catalog.to_jsonb(w) INTO before_values
      FROM public.organization_workforce_settings w
     WHERE w.organization_id = p_organization_id AND w.user_id = p_user_id
     FOR UPDATE;
    INSERT INTO public.organization_workforce_settings(
        organization_id, user_id, availability, capacity, current_workload,
        updated_by, skills
    ) VALUES (
        p_organization_id, p_user_id, p_availability, p_capacity, 0,
        p_actor_id, p_skills
    )
    ON CONFLICT (organization_id, user_id) DO UPDATE
       SET availability = EXCLUDED.availability,
           capacity = EXCLUDED.capacity,
           skills = COALESCE(p_skills, organization_workforce_settings.skills),
           updated_by = p_actor_id,
           updated_at = pg_catalog.now()
     WHERE organization_workforce_settings.current_workload <= EXCLUDED.capacity
     RETURNING * INTO result_row;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'capacity_below_current_workload' USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.organization_workforce_profile_audit(
        organization_id, target_user_id, actor_user_id, before_values, after_values
    ) VALUES (
        p_organization_id, p_user_id, p_actor_id, before_values,
        pg_catalog.to_jsonb(result_row)
    );
    RETURN result_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.list_organization_workforce(uuid,uuid)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.set_organization_workforce_profile(uuid,uuid,uuid,text,integer,text[])
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.list_organization_workforce(uuid,uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.set_organization_workforce_profile(uuid,uuid,uuid,text,integer,text[]) TO service_role;

DO $postflight$
BEGIN
    IF NOT (SELECT relrowsecurity AND relforcerowsecurity
              FROM pg_catalog.pg_class
             WHERE oid = 'public.organization_workforce_profile_audit'::regclass) THEN
        RAISE EXCEPTION 'workforce_audit_rls_missing';
    END IF;
    IF has_table_privilege('anon', 'public.organization_workforce_profile_audit', 'SELECT')
       OR has_table_privilege('authenticated', 'public.organization_workforce_profile_audit', 'SELECT')
       OR has_table_privilege('service_role', 'public.organization_workforce_profile_audit', 'INSERT') THEN
        RAISE EXCEPTION 'workforce_audit_privilege_mismatch';
    END IF;
    IF has_function_privilege('anon', 'public.list_organization_workforce(uuid,uuid)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.list_organization_workforce(uuid,uuid)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.list_organization_workforce(uuid,uuid)', 'EXECUTE')
       OR has_function_privilege('anon', 'public.set_organization_workforce_profile(uuid,uuid,uuid,text,integer,text[])', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.set_organization_workforce_profile(uuid,uuid,uuid,text,integer,text[])', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.set_organization_workforce_profile(uuid,uuid,uuid,text,integer,text[])', 'EXECUTE') THEN
        RAISE EXCEPTION 'workforce_rpc_privilege_mismatch';
    END IF;
END;
$postflight$;

COMMIT;
