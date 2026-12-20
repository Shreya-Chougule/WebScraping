-- Candidate migration: align assignment RPCs with the existing managed-team
-- service authorization. Team Managers cannot create organization-wide queue
-- entries. Hosted execution requires separate owner approval.
-- Depends on migrations 20261207_03, 20261208_06 and 20261211_16.

BEGIN;

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL
       OR pg_catalog.to_regclass('public.team_memberships') IS NULL
       OR pg_catalog.to_regclass('public.teams') IS NULL
       OR pg_catalog.to_regclass('public.opportunity_assignments') IS NULL
       OR pg_catalog.to_regprocedure('public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)') IS NULL
       OR pg_catalog.to_regprocedure('public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean)') IS NULL THEN
        RAISE EXCEPTION 'team_manager_assignment_dependencies_missing';
    END IF;
END;
$preflight$;

CREATE OR REPLACE FUNCTION public.transition_opportunity_assignment(
    p_organization_id uuid, p_actor_id uuid, p_opportunity_id uuid,
    p_target_user_id uuid, p_mode text, p_close_status text,
    p_reason text, p_idempotency_key text, p_details jsonb DEFAULT '{}'::jsonb
) RETURNS public.opportunity_assignments
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE
    selected_user uuid;
    actor_role text;
    current_row public.opportunity_assignments;
    new_row public.opportunity_assignments;
    target_settings public.organization_workforce_settings;
    last_user uuid;
BEGIN
    IF p_mode NOT IN ('manual', 'automatic') THEN
        RAISE EXCEPTION 'invalid_assignment_mode' USING ERRCODE='22023';
    END IF;
    SELECT m.role INTO actor_role
      FROM public.organization_memberships m
      JOIN public.organizations o ON o.id=m.organization_id
     WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
       AND m.status='active' AND o.status='active'
       AND m.role IN ('admin','team_manager')
     FOR SHARE OF m;
    IF actor_role IS NULL THEN
        RAISE EXCEPTION 'active_assignment_manager_required' USING ERRCODE='42501';
    END IF;

    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_organization_id::text, 0));
    SELECT * INTO new_row FROM public.opportunity_assignments
     WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
    IF FOUND THEN
        IF new_row.opportunity_id <> p_opportunity_id OR new_row.assigned_by <> p_actor_id THEN
            RAISE EXCEPTION 'assignment_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        IF actor_role='team_manager' THEN
            PERFORM 1
              FROM public.team_memberships manager_team
              JOIN public.teams t ON t.organization_id=manager_team.organization_id
                AND t.id=manager_team.team_id AND t.status='active'
              JOIN public.team_memberships employee_team
                ON employee_team.organization_id=manager_team.organization_id
               AND employee_team.team_id=manager_team.team_id
               AND employee_team.status='active' AND employee_team.role='member'
             WHERE manager_team.organization_id=p_organization_id
               AND manager_team.user_id=p_actor_id AND manager_team.status='active'
               AND manager_team.role='manager' AND employee_team.user_id=new_row.assigned_to
             ORDER BY manager_team.team_id
             FOR SHARE OF manager_team, t, employee_team LIMIT 1;
            IF NOT FOUND THEN RAISE EXCEPTION 'assignment_outside_managed_team_scope' USING ERRCODE='42501'; END IF;
        END IF;
        RETURN new_row;
    END IF;

    PERFORM 1 FROM public.organization_opportunity_associations a
     WHERE a.organization_id=p_organization_id AND a.id=p_opportunity_id
       AND a.eligibility_status='eligible' AND a.qualifying_status='approved'
       AND a.workflow_status='open' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'qualified_opportunity_required' USING ERRCODE='23514'; END IF;
    SELECT * INTO current_row FROM public.opportunity_assignments
     WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND is_current FOR UPDATE;
    IF current_row.id IS NOT NULL AND p_close_status IS NULL THEN
        RAISE EXCEPTION 'active_assignment_already_exists' USING ERRCODE='23505';
    END IF;
    IF current_row.id IS NOT NULL AND p_close_status NOT IN ('released','reassigned') THEN
        RAISE EXCEPTION 'invalid_assignment_transition' USING ERRCODE='22023';
    END IF;
    IF actor_role='team_manager' AND current_row.id IS NOT NULL THEN
        PERFORM 1
          FROM public.team_memberships manager_team
          JOIN public.teams t ON t.organization_id=manager_team.organization_id
            AND t.id=manager_team.team_id AND t.status='active'
          JOIN public.team_memberships employee_team
            ON employee_team.organization_id=manager_team.organization_id
           AND employee_team.team_id=manager_team.team_id
           AND employee_team.status='active' AND employee_team.role='member'
         WHERE manager_team.organization_id=p_organization_id
           AND manager_team.user_id=p_actor_id AND manager_team.status='active'
           AND manager_team.role='manager' AND employee_team.user_id=current_row.assigned_to
         ORDER BY manager_team.team_id
         FOR SHARE OF manager_team, t, employee_team LIMIT 1;
        IF NOT FOUND THEN RAISE EXCEPTION 'assignment_outside_managed_team_scope' USING ERRCODE='42501'; END IF;
    END IF;

    IF p_mode='automatic' THEN
        INSERT INTO public.organization_assignment_cursors(organization_id)
            VALUES(p_organization_id) ON CONFLICT(organization_id) DO NOTHING;
        SELECT c.last_assigned_user_id INTO last_user FROM public.organization_assignment_cursors c
         WHERE c.organization_id=p_organization_id FOR UPDATE;
        IF p_target_user_id IS NOT NULL THEN
            selected_user := p_target_user_id;
        ELSE
            SELECT m.user_id INTO selected_user FROM public.organization_memberships m
            JOIN public.organization_workforce_settings w
              ON w.organization_id=m.organization_id AND w.user_id=m.user_id
            WHERE m.organization_id=p_organization_id AND m.status='active' AND m.role='employee'
              AND w.availability='available' AND w.current_workload < w.capacity
              AND (current_row.assigned_to IS NULL OR m.user_id <> current_row.assigned_to)
              AND (actor_role='admin' OR EXISTS (
                    SELECT 1 FROM public.team_memberships manager_team
                    JOIN public.teams t ON t.organization_id=manager_team.organization_id
                      AND t.id=manager_team.team_id AND t.status='active'
                    JOIN public.team_memberships employee_team
                      ON employee_team.organization_id=manager_team.organization_id
                     AND employee_team.team_id=manager_team.team_id
                     AND employee_team.status='active' AND employee_team.role='member'
                    WHERE manager_team.organization_id=p_organization_id
                      AND manager_team.user_id=p_actor_id AND manager_team.status='active'
                      AND manager_team.role='manager' AND employee_team.user_id=m.user_id
              ))
            ORDER BY CASE WHEN last_user IS NULL OR m.user_id::text > last_user::text THEN 0 ELSE 1 END,
                     m.user_id
            FOR UPDATE OF w SKIP LOCKED LIMIT 1;
        END IF;
        IF selected_user IS NULL THEN RAISE EXCEPTION 'no_eligible_employee_available' USING ERRCODE='P0002'; END IF;
    ELSE
        selected_user := p_target_user_id;
    END IF;

    IF selected_user IS NULL THEN RAISE EXCEPTION 'target_employee_not_eligible' USING ERRCODE='42501'; END IF;
    IF actor_role='team_manager' THEN
        PERFORM 1
          FROM public.team_memberships manager_team
          JOIN public.teams t ON t.organization_id=manager_team.organization_id
            AND t.id=manager_team.team_id AND t.status='active'
          JOIN public.team_memberships employee_team
            ON employee_team.organization_id=manager_team.organization_id
           AND employee_team.team_id=manager_team.team_id
           AND employee_team.status='active' AND employee_team.role='member'
         WHERE manager_team.organization_id=p_organization_id
           AND manager_team.user_id=p_actor_id AND manager_team.status='active'
           AND manager_team.role='manager' AND employee_team.user_id=selected_user
         ORDER BY manager_team.team_id
         FOR SHARE OF manager_team, t, employee_team LIMIT 1;
        IF NOT FOUND THEN RAISE EXCEPTION 'target_outside_managed_team_scope' USING ERRCODE='42501'; END IF;
    END IF;
    SELECT * INTO target_settings FROM public.organization_workforce_settings w
     JOIN public.organization_memberships m ON m.organization_id=w.organization_id AND m.user_id=w.user_id
     WHERE w.organization_id=p_organization_id AND w.user_id=selected_user
       AND w.availability='available' AND w.current_workload < w.capacity
       AND m.status='active' AND m.role='employee' FOR UPDATE OF w;
    IF NOT FOUND THEN RAISE EXCEPTION 'target_employee_not_eligible' USING ERRCODE='42501'; END IF;

    IF current_row.id IS NOT NULL THEN
        UPDATE public.opportunity_assignments SET is_current=false,status=p_close_status,ended_at=pg_catalog.now()
         WHERE id=current_row.id AND organization_id=p_organization_id;
        UPDATE public.organization_workforce_settings SET current_workload=greatest(0,current_workload-1),updated_at=pg_catalog.now()
         WHERE organization_id=p_organization_id AND user_id=current_row.assigned_to;
    END IF;
    INSERT INTO public.opportunity_assignments(organization_id,opportunity_id,assigned_to,assigned_by,
        assignment_mode,status,is_current,reason,idempotency_key,details)
    VALUES(p_organization_id,p_opportunity_id,selected_user,p_actor_id,p_mode,'active',true,
           p_reason,p_idempotency_key,coalesce(p_details,'{}'::jsonb)) RETURNING * INTO new_row;
    UPDATE public.organization_workforce_settings SET current_workload=current_workload+1,updated_at=pg_catalog.now()
     WHERE organization_id=p_organization_id AND user_id=selected_user;
    INSERT INTO public.organization_assignment_cursors(organization_id,last_assigned_user_id,updated_at)
      VALUES(p_organization_id,selected_user,pg_catalog.now())
      ON CONFLICT(organization_id) DO UPDATE SET last_assigned_user_id=EXCLUDED.last_assigned_user_id,updated_at=EXCLUDED.updated_at;
    INSERT INTO public.opportunity_assignment_history(organization_id,opportunity_id,assignment_id,actor_id,
       action,before_state,after_state,idempotency_key)
    VALUES(p_organization_id,p_opportunity_id,new_row.id,p_actor_id,
       CASE WHEN current_row.id IS NULL AND p_mode='automatic' THEN 'auto_assigned'
            WHEN current_row.id IS NULL THEN 'manual_assigned' ELSE 'reassigned' END,
       CASE WHEN current_row.id IS NULL THEN NULL ELSE pg_catalog.to_jsonb(current_row) END,
       pg_catalog.to_jsonb(new_row),p_idempotency_key);
    RETURN new_row;
END;
$function$;

CREATE OR REPLACE FUNCTION public.mutate_opportunity_collaborator(
    p_organization_id uuid, p_actor_id uuid, p_opportunity_id uuid,
    p_user_id uuid, p_add boolean
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
AS $function$
DECLARE actor_role text; changed_user uuid; current_assignment_id uuid;
        current_owner uuid; action_key text;
BEGIN
    SELECT m.role INTO actor_role
      FROM public.organization_memberships m
      JOIN public.organizations o ON o.id=m.organization_id
     WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id
       AND m.status='active' AND o.status='active' AND m.role IN ('admin','team_manager')
     FOR SHARE OF m;
    IF actor_role IS NULL THEN RAISE EXCEPTION 'active_assignment_manager_required' USING ERRCODE='42501'; END IF;

    PERFORM 1 FROM public.organization_opportunity_associations a
     WHERE a.organization_id=p_organization_id AND a.id=p_opportunity_id;
    IF NOT FOUND OR NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m
         WHERE m.organization_id=p_organization_id AND m.user_id=p_user_id
    ) THEN
        RAISE EXCEPTION 'same_organization_opportunity_and_member_required' USING ERRCODE='42501';
    END IF;
    SELECT id,assigned_to INTO current_assignment_id,current_owner
      FROM public.opportunity_assignments
     WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND is_current
     FOR UPDATE;
    IF current_assignment_id IS NULL THEN RAISE EXCEPTION 'active_assignment_required' USING ERRCODE='23514'; END IF;

    IF actor_role='team_manager' THEN
        PERFORM 1
          FROM public.team_memberships manager_team
          JOIN public.teams t ON t.organization_id=manager_team.organization_id
            AND t.id=manager_team.team_id AND t.status='active'
          JOIN public.team_memberships owner_team
            ON owner_team.organization_id=manager_team.organization_id
           AND owner_team.team_id=manager_team.team_id
           AND owner_team.status='active' AND owner_team.role='member'
         WHERE manager_team.organization_id=p_organization_id
           AND manager_team.user_id=p_actor_id AND manager_team.status='active'
           AND manager_team.role='manager' AND owner_team.user_id=current_owner
         ORDER BY manager_team.team_id
         FOR SHARE OF manager_team, t, owner_team LIMIT 1;
        IF NOT FOUND THEN RAISE EXCEPTION 'assignment_outside_managed_team_scope' USING ERRCODE='42501'; END IF;
        IF p_add THEN
            PERFORM 1
              FROM public.team_memberships manager_team
              JOIN public.teams t ON t.organization_id=manager_team.organization_id
                AND t.id=manager_team.team_id AND t.status='active'
              JOIN public.team_memberships collaborator_team
                ON collaborator_team.organization_id=manager_team.organization_id
               AND collaborator_team.team_id=manager_team.team_id
               AND collaborator_team.status='active' AND collaborator_team.role='member'
              JOIN public.organization_memberships employee
                ON employee.organization_id=collaborator_team.organization_id
               AND employee.user_id=collaborator_team.user_id
               AND employee.status='active' AND employee.role='employee'
             WHERE manager_team.organization_id=p_organization_id
               AND manager_team.user_id=p_actor_id AND manager_team.status='active'
               AND manager_team.role='manager' AND collaborator_team.user_id=p_user_id
             ORDER BY manager_team.team_id
             FOR SHARE OF manager_team, t, collaborator_team, employee LIMIT 1;
            IF NOT FOUND THEN RAISE EXCEPTION 'collaborator_outside_managed_team_scope' USING ERRCODE='42501'; END IF;
        END IF;
    END IF;

    IF p_add THEN
        INSERT INTO public.opportunity_assignment_collaborators(organization_id,opportunity_id,user_id,added_by)
        VALUES(p_organization_id,p_opportunity_id,p_user_id,p_actor_id)
        ON CONFLICT DO NOTHING RETURNING user_id INTO changed_user;
    ELSE
        DELETE FROM public.opportunity_assignment_collaborators
        WHERE organization_id=p_organization_id AND opportunity_id=p_opportunity_id AND user_id=p_user_id
        RETURNING user_id INTO changed_user;
    END IF;
    IF changed_user IS NOT NULL THEN
        action_key := pg_catalog.gen_random_uuid()::text;
        INSERT INTO public.opportunity_assignment_history(organization_id,opportunity_id,assignment_id,actor_id,
          action,after_state,idempotency_key)
          VALUES(p_organization_id,p_opportunity_id,current_assignment_id,p_actor_id,
            CASE WHEN p_add THEN 'collaborator_added' ELSE 'collaborator_removed' END,
            pg_catalog.jsonb_build_object('user_id',p_user_id),action_key);
    END IF;
    RETURN p_add;
END;
$function$;

REVOKE ALL ON FUNCTION public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)
    FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)
    TO service_role;
GRANT EXECUTE ON FUNCTION public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean)
    TO service_role;

DO $postflight$
BEGIN
    IF has_function_privilege('anon', 'public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.transition_opportunity_assignment(uuid,uuid,uuid,uuid,text,text,text,text,jsonb)', 'EXECUTE')
       OR has_function_privilege('anon', 'public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.mutate_opportunity_collaborator(uuid,uuid,uuid,uuid,boolean)', 'EXECUTE') THEN
        RAISE EXCEPTION 'assignment_rpc_privilege_mismatch';
    END IF;
END;
$postflight$;

COMMIT;
