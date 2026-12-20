-- Forward-only candidate: explicit Admin-authorized read-only actions.
-- Does not activate policies or alter existing organization data.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';

CREATE OR REPLACE FUNCTION public.agent_action_standing_automatic_allowed(
    p_action_id text,p_action_category text,p_external_side_effect boolean
) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT SET search_path = ''
AS $function$
    SELECT p_external_side_effect IS FALSE AND (
      (p_action_id IN ('opportunities.search','analytics.activity_summary') AND p_action_category='read_only_retrieval')
      OR (p_action_id IN ('opportunities.rank','intakes.list','opportunities.check_duplicate','qualification.history','discovery.capabilities','discovery.compare_outcomes','team.eligible_employees','team.availability','assignments.unassigned','assignments.recommend','assignments.history','communications.contacts','communications.templates','communications.history','communications.review_reply','follow_ups.list','reminders.list','escalations.list','deals.read','deals.history','proposals.history','pricing.read','negotiations.list','analytics.business_summary','automation.get_config','execution.history') AND p_action_category='read_only_retrieval')
      OR (p_action_id='discovery.run' AND p_action_category='internal_record_creation')
      OR (p_action_id IN ('qualification.evaluate','qualification.evaluate_batch',
                          'assignments.auto_assign_qualified') AND p_action_category='workflow_execution')
      OR (p_action_id IN ('communications.prepare_outreach','follow_ups.schedule')
          AND p_action_category='internal_record_creation')
    );
$function$;

REVOKE ALL ON FUNCTION
public.agent_action_standing_automatic_allowed(text,text,boolean)
FROM PUBLIC,anon,authenticated,service_role;

ALTER TABLE public.organization_agent_action_policies
DROP CONSTRAINT agent_action_automatic_allowlist_check;

ALTER TABLE public.organization_agent_action_policies
ADD CONSTRAINT agent_action_automatic_allowlist_check CHECK (
    execution_mode <> 'automatic'
    OR action_id IN ('opportunities.search','analytics.activity_summary')
    OR (
        action_id IN ('discovery.run','qualification.evaluate','qualification.evaluate_batch','assignments.auto_assign_qualified','communications.prepare_outreach','follow_ups.schedule','opportunities.rank','intakes.list','opportunities.check_duplicate','qualification.history','discovery.capabilities','discovery.compare_outcomes','team.eligible_employees','team.availability','assignments.unassigned','assignments.recommend','assignments.history','communications.contacts','communications.templates','communications.history','communications.review_reply','follow_ups.list','reminders.list','escalations.list','deals.read','deals.history','proposals.history','pricing.read','negotiations.list','analytics.business_summary','automation.get_config','execution.history')
        AND allowed_roles=ARRAY['admin']::text[]
    )
);

CREATE OR REPLACE FUNCTION public.save_organization_agent_action_policy(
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
    IF p_execution_mode = 'automatic' THEN
        IF p_approver_roles <> ARRAY[]::text[] THEN
            RAISE EXCEPTION 'automatic_mode_must_not_have_approvers' USING ERRCODE = '42501';
        END IF;
        IF p_action_id IN ('opportunities.search','analytics.activity_summary') THEN
            NULL;
        ELSIF p_action_id IN ('opportunities.rank','intakes.list','opportunities.check_duplicate','qualification.history','discovery.capabilities','discovery.compare_outcomes','team.eligible_employees','team.availability','assignments.unassigned','assignments.recommend','assignments.history','communications.contacts','communications.templates','communications.history','communications.review_reply','follow_ups.list','reminders.list','escalations.list','deals.read','deals.history','proposals.history','pricing.read','negotiations.list','analytics.business_summary','automation.get_config','execution.history')
              AND p_allowed_roles=ARRAY['admin']::text[] THEN
            NULL;
        ELSIF p_action_id IN ('discovery.run','qualification.evaluate','qualification.evaluate_batch',
                              'assignments.auto_assign_qualified','communications.prepare_outreach','follow_ups.schedule')
              AND p_allowed_roles = ARRAY['admin']::text[] THEN
            NULL;
        ELSE
            RAISE EXCEPTION 'automatic_mode_action_not_allowlisted' USING ERRCODE = '42501';
        END IF;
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

DO $verify$
DECLARE action_name text;
BEGIN
    FOREACH action_name IN ARRAY ARRAY['opportunities.rank','intakes.list','opportunities.check_duplicate','qualification.history','discovery.capabilities','discovery.compare_outcomes','team.eligible_employees','team.availability','assignments.unassigned','assignments.recommend','assignments.history','communications.contacts','communications.templates','communications.history','communications.review_reply','follow_ups.list','reminders.list','escalations.list','deals.read','deals.history','proposals.history','pricing.read','negotiations.list','analytics.business_summary','automation.get_config','execution.history'] LOOP
        IF NOT public.agent_action_standing_automatic_allowed(
            action_name,'read_only_retrieval',false
        ) OR public.agent_action_standing_automatic_allowed(
            action_name,'internal_record_modification',false
        ) OR public.agent_action_standing_automatic_allowed(
            action_name,'read_only_retrieval',true
        ) THEN
            RAISE EXCEPTION 'Read-only category guard failed';
        END IF;
    END LOOP;

    IF public.agent_action_standing_automatic_allowed(
        'deals.close','sensitive_commercial',false
    ) THEN
        RAISE EXCEPTION 'Sensitive action guard failed';
    END IF;

    IF has_function_privilege(
        'authenticated',
        'public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)',
        'EXECUTE'
    ) OR has_function_privilege(
        'service_role',
        'public.agent_action_standing_automatic_allowed(text,text,boolean)',
        'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'Unsafe function privileges';
    END IF;
END;
$verify$;

COMMIT;
