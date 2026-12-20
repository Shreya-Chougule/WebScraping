-- Task 6: bounded, versioned organization Admin standing policy for routine internal actions.
-- Forward-only candidate. Rehearse locally; do not apply to hosted Supabase without explicit approval.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.organization_agent_action_policies') IS NULL
     OR to_regclass('public.agent_action_executions') IS NULL
     OR to_regprocedure('public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)') IS NULL
     OR to_regprocedure('public.create_agent_action_execution(uuid,uuid,text,text,boolean,text,text,jsonb,boolean,jsonb,text,timestamptz)') IS NULL
     OR to_regprocedure('public.claim_agent_action_execution(uuid,uuid,uuid,uuid,integer)') IS NULL
     OR to_regprocedure('public.retry_agent_action_execution(uuid,uuid,uuid)') IS NULL THEN
    RAISE EXCEPTION 'Task 6 standing-policy dependencies are missing';
  END IF;
END;
$preflight$;

CREATE OR REPLACE FUNCTION public.agent_action_standing_automatic_allowed(
    p_action_id text,p_action_category text,p_external_side_effect boolean
) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT SET search_path = ''
AS $function$
    SELECT p_external_side_effect IS FALSE AND (
      (p_action_id IN ('opportunities.search','analytics.activity_summary') AND p_action_category='read_only_retrieval')
      OR (p_action_id='discovery.run' AND p_action_category='internal_record_creation')
      OR (p_action_id IN ('qualification.evaluate','qualification.evaluate_batch',
                          'assignments.auto_assign_qualified') AND p_action_category='workflow_execution')
      OR (p_action_id IN ('communications.prepare_outreach','follow_ups.schedule')
          AND p_action_category='internal_record_creation')
    );
$function$;
REVOKE ALL ON FUNCTION public.agent_action_standing_automatic_allowed(text,text,boolean) FROM PUBLIC,anon,authenticated,service_role;

DO $constraints$
DECLARE c record;
BEGIN
  FOR c IN SELECT conname FROM pg_catalog.pg_constraint
    WHERE conrelid='public.organization_agent_action_policies'::regclass AND contype='c'
      AND pg_catalog.pg_get_constraintdef(oid) LIKE '%execution_mode <> ''automatic''%'
  LOOP
    EXECUTE pg_catalog.format('ALTER TABLE public.organization_agent_action_policies DROP CONSTRAINT %I',c.conname);
  END LOOP;
END;
$constraints$;
ALTER TABLE public.organization_agent_action_policies
  ADD CONSTRAINT agent_action_automatic_allowlist_check CHECK (
    execution_mode <> 'automatic' OR action_id IN ('opportunities.search','analytics.activity_summary')
    OR (action_id IN ('discovery.run','qualification.evaluate','qualification.evaluate_batch',
                      'assignments.auto_assign_qualified','communications.prepare_outreach','follow_ups.schedule')
        AND allowed_roles=ARRAY['admin']::text[])
  ),
  ADD CONSTRAINT agent_action_automatic_no_approvers_check CHECK (
    execution_mode <> 'automatic' OR approver_roles=ARRAY[]::text[]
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

CREATE OR REPLACE FUNCTION public.create_agent_action_execution(
    p_organization_id uuid,p_actor_id uuid,p_action_id text,p_action_category text,
    p_external_side_effect boolean,p_idempotency_key text,p_request_hash text,p_arguments jsonb,
    p_requires_approval boolean,p_affected_records jsonb,p_expected_consequences text,p_expires_at timestamptz
) RETURNS public.agent_action_executions
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE membership_role text;
        org_status text;
        policy_row public.organization_agent_action_policies;
        policy_found boolean;
        policy_version_value integer := 0;
        mode_value text;
        approver_roles_value text[] := ARRAY[]::text[];
        prior public.agent_action_executions;
        saved public.agent_action_executions;
BEGIN
    IF p_action_id IS NULL OR p_action_id !~ '^[a-z][a-z0-9]*(?:[._][a-z0-9]+)+$'
       OR p_external_side_effect IS DISTINCT FROM false
       OR p_action_category NOT IN ('read_only_retrieval','internal_record_creation','internal_record_modification','workflow_execution','automation_configuration','sensitive_commercial')
       OR p_requires_approval IS DISTINCT FROM (p_action_category='sensitive_commercial' OR p_requires_approval)
       OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 1 AND 200
       OR p_request_hash IS NULL OR p_request_hash !~ '^[0-9a-f]{64}$'
       OR p_arguments IS NULL OR pg_catalog.jsonb_typeof(p_arguments)<>'object'
       OR p_affected_records IS NULL OR pg_catalog.jsonb_typeof(p_affected_records)<>'array'
       OR p_expected_consequences IS NULL OR length(pg_catalog.btrim(p_expected_consequences)) NOT BETWEEN 1 AND 1200
       OR p_expires_at IS NULL OR p_expires_at <= pg_catalog.clock_timestamp()
       OR p_expires_at > pg_catalog.clock_timestamp()+interval '7 days' THEN
        RAISE EXCEPTION 'invalid_agent_action_execution_request' USING ERRCODE='22023';
    END IF;
    SELECT o.status,m.role INTO org_status,membership_role
      FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
     WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
    IF NOT FOUND OR org_status<>'active' OR NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
          AND m.user_id=p_actor_id AND m.status='active'
    ) THEN RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;

    SELECT * INTO prior FROM public.agent_action_executions
     WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key FOR UPDATE;
    IF FOUND THEN
        IF prior.actor_user_id<>p_actor_id OR prior.action_id<>p_action_id OR prior.request_hash<>p_request_hash THEN
            RAISE EXCEPTION 'agent_action_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN prior;
    END IF;

    SELECT * INTO policy_row FROM public.organization_agent_action_policies
     WHERE organization_id=p_organization_id AND action_id=p_action_id FOR SHARE;
    policy_found:=FOUND;
    IF policy_found THEN
        IF NOT policy_row.enabled OR membership_role<>ALL(policy_row.allowed_roles) THEN
            RAISE EXCEPTION 'agent_action_policy_denied' USING ERRCODE='42501';
        END IF;
        mode_value:=policy_row.execution_mode;
        approver_roles_value:=policy_row.approver_roles;
        policy_version_value:=policy_row.version;
    ELSIF p_action_id IN ('opportunities.search','analytics.activity_summary') THEN
        mode_value:='automatic';
    ELSE
        RAISE EXCEPTION 'agent_action_policy_missing' USING ERRCODE='42501';
    END IF;
    IF mode_value='disabled' THEN RAISE EXCEPTION 'agent_action_disabled' USING ERRCODE='42501'; END IF;
    IF (mode_value='approval_required') IS DISTINCT FROM p_requires_approval
       OR (mode_value='automatic' AND NOT public.agent_action_standing_automatic_allowed(p_action_id,p_action_category,p_external_side_effect))
       OR (mode_value='approval_required' AND cardinality(approver_roles_value)=0) THEN
        RAISE EXCEPTION 'agent_action_approval_policy_mismatch' USING ERRCODE='42501';
    END IF;
    IF p_requires_approval AND p_action_category='sensitive_commercial' AND cardinality(approver_roles_value)=0 THEN
        RAISE EXCEPTION 'human_approval_required' USING ERRCODE='42501';
    END IF;

    INSERT INTO public.agent_action_executions(
      organization_id,actor_user_id,action_id,action_category,execution_mode,policy_version,idempotency_key,request_hash,
      arguments,affected_records,expected_consequences,required_approver_roles,status
    ) VALUES (
      p_organization_id,p_actor_id,p_action_id,p_action_category,mode_value,policy_version_value,p_idempotency_key,p_request_hash,
      p_arguments,p_affected_records,p_expected_consequences,approver_roles_value,
      CASE WHEN p_requires_approval THEN 'awaiting_approval' ELSE 'queued' END
    ) ON CONFLICT (organization_id,idempotency_key) DO NOTHING RETURNING * INTO saved;
    IF NOT FOUND THEN
        SELECT * INTO prior FROM public.agent_action_executions
         WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key FOR UPDATE;
        IF prior.actor_user_id<>p_actor_id OR prior.action_id<>p_action_id OR prior.request_hash<>p_request_hash THEN
            RAISE EXCEPTION 'agent_action_idempotency_conflict' USING ERRCODE='23505';
        END IF;
        RETURN prior;
    END IF;
    INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
      VALUES(p_organization_id,saved.id,p_actor_id,'requested',NULL,saved.status);
    IF p_requires_approval THEN
        INSERT INTO public.agent_action_approvals(organization_id,execution_id,requester_user_id,
          proposed_action,affected_records,expected_consequences,required_approver_roles,expires_at)
        VALUES(p_organization_id,saved.id,p_actor_id,
          pg_catalog.jsonb_build_object('action_id',p_action_id,'arguments',p_arguments),
          p_affected_records,p_expected_consequences,approver_roles_value,p_expires_at);
        INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
          VALUES(p_organization_id,saved.id,p_actor_id,'approval_created',saved.status,saved.status);
    ELSE
        INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
          VALUES(p_organization_id,saved.id,p_actor_id,'queued',saved.status,saved.status);
    END IF;
    RETURN saved;
END;
$function$;

CREATE OR REPLACE FUNCTION public.claim_agent_action_execution(p_organization_id uuid,p_actor_id uuid,p_execution_id uuid,p_lease_token uuid,p_lease_seconds integer DEFAULT 90)
RETURNS public.agent_action_executions LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $function$
DECLARE execution public.agent_action_executions; actor_role text; org_status text; old_status text;
        policy_row public.organization_agent_action_policies;
BEGIN
  IF p_lease_token IS NULL OR p_lease_seconds NOT BETWEEN 5 AND 300 THEN RAISE EXCEPTION 'invalid_agent_execution_lease' USING ERRCODE='22023'; END IF;
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO execution FROM public.agent_action_executions WHERE id=p_execution_id AND organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'agent_execution_not_found' USING ERRCODE='P0002'; END IF;
  -- Execution always runs as the original requester so approval cannot widen
  -- a read action to the approver's broader organization role.
  IF execution.actor_user_id<>p_actor_id THEN RAISE EXCEPTION 'agent_execution_claim_denied' USING ERRCODE='42501'; END IF;
  SELECT * INTO policy_row FROM public.organization_agent_action_policies
   WHERE organization_id=p_organization_id AND action_id=execution.action_id FOR SHARE;
  IF execution.policy_version=0 THEN
    IF FOUND OR execution.action_id NOT IN ('opportunities.search','analytics.activity_summary')
       OR execution.execution_mode<>'automatic' THEN RAISE EXCEPTION 'agent_action_policy_changed' USING ERRCODE='40001'; END IF;
  ELSE
    IF NOT FOUND OR policy_row.version<>execution.policy_version OR NOT policy_row.enabled
       OR policy_row.execution_mode<>execution.execution_mode OR actor_role<>ALL(policy_row.allowed_roles)
       OR (policy_row.execution_mode='automatic' AND NOT public.agent_action_standing_automatic_allowed(execution.action_id,execution.action_category,false)) THEN
      RAISE EXCEPTION 'agent_action_policy_changed' USING ERRCODE='40001';
    END IF;
  END IF;
  IF execution.execution_mode='approval_required' AND NOT EXISTS(
      SELECT 1 FROM public.agent_action_approvals a WHERE a.organization_id=p_organization_id
       AND a.execution_id=execution.id AND a.status='approved' AND a.expires_at>pg_catalog.clock_timestamp()
  ) THEN RAISE EXCEPTION 'agent_approval_not_current' USING ERRCODE='42501'; END IF;
  old_status:=execution.status;
  IF old_status='running' AND execution.lease_expires_at<=pg_catalog.clock_timestamp() THEN
    IF execution.attempts>=execution.max_attempts THEN
      UPDATE public.agent_action_executions SET status='failed',lease_token=NULL,lease_expires_at=NULL,
        error_code='execution_lease_expired',error_message='The previous worker did not complete in time.',completed_at=pg_catalog.now(),updated_at=pg_catalog.now()
       WHERE id=p_execution_id RETURNING * INTO execution;
      INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
        VALUES(p_organization_id,p_execution_id,p_actor_id,'failed','running','failed');
      RETURN execution;
    END IF;
    old_status:='running';
  ELSIF old_status<>'queued' THEN RAISE EXCEPTION 'agent_execution_not_queued' USING ERRCODE='40001'; END IF;
  IF execution.attempts>=execution.max_attempts THEN RAISE EXCEPTION 'agent_execution_attempt_limit' USING ERRCODE='40001'; END IF;
  UPDATE public.agent_action_executions SET status='running',attempts=attempts+1,lease_token=p_lease_token,
    lease_expires_at=pg_catalog.clock_timestamp()+pg_catalog.make_interval(secs=>p_lease_seconds),updated_at=pg_catalog.now()
   WHERE id=p_execution_id RETURNING * INTO execution;
  INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
    VALUES(p_organization_id,p_execution_id,p_actor_id,'claimed',old_status,'running');
  RETURN execution;
END;
$function$;

CREATE OR REPLACE FUNCTION public.retry_agent_action_execution(p_organization_id uuid,p_actor_id uuid,p_execution_id uuid)
RETURNS public.agent_action_executions LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $function$
DECLARE execution public.agent_action_executions; actor_role text; org_status text; policy_row public.organization_agent_action_policies;
BEGIN
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO execution FROM public.agent_action_executions WHERE id=p_execution_id AND organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR execution.status<>'failed' OR execution.attempts>=execution.max_attempts
     OR execution.actor_user_id<>p_actor_id THEN RAISE EXCEPTION 'agent_execution_retry_denied' USING ERRCODE='42501'; END IF;
  IF execution.execution_mode<>'automatic'
     OR NOT public.agent_action_standing_automatic_allowed(execution.action_id,execution.action_category,false)
     OR execution.action_id='discovery.run' THEN
    RAISE EXCEPTION 'automatic_retry_not_enabled_for_action' USING ERRCODE='42501';
  END IF;
  SELECT * INTO policy_row FROM public.organization_agent_action_policies
   WHERE organization_id=p_organization_id AND action_id=execution.action_id FOR SHARE;
  IF NOT FOUND OR NOT policy_row.enabled OR policy_row.execution_mode<>'automatic'
     OR policy_row.version<>execution.policy_version OR actor_role<>ALL(policy_row.allowed_roles)
     OR policy_row.allowed_roles<>ARRAY['admin']::text[] OR cardinality(policy_row.approver_roles)<>0 THEN
    RAISE EXCEPTION 'agent_action_policy_changed' USING ERRCODE='40001';
  END IF;
  UPDATE public.agent_action_executions SET status='queued',error_code=NULL,error_message=NULL,completed_at=NULL,updated_at=pg_catalog.now()
   WHERE id=p_execution_id RETURNING * INTO execution;
  INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
   VALUES(p_organization_id,p_execution_id,p_actor_id,'retried','failed','queued');
  RETURN execution;
END;
$function$;

DO $postflight$
DECLARE definition text;
        function_oid oid;
        function_name text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint
      WHERE conrelid='public.organization_agent_action_policies'::regclass
        AND conname='agent_action_automatic_allowlist_check')
     OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint
      WHERE conrelid='public.organization_agent_action_policies'::regclass
        AND conname='agent_action_automatic_no_approvers_check') THEN
    RAISE EXCEPTION 'Automatic-action policy constraints are missing';
  END IF;
  FOR function_name IN SELECT unnest(ARRAY[
      'agent_action_standing_automatic_allowed',
      'save_organization_agent_action_policy',
      'create_agent_action_execution',
      'claim_agent_action_execution',
      'retry_agent_action_execution'
    ]) LOOP
    SELECT p.oid INTO function_oid FROM pg_catalog.pg_proc p
      JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
      WHERE n.nspname='public' AND p.proname=function_name
        AND ((function_name='agent_action_standing_automatic_allowed' AND p.pronargs=3)
          OR (function_name='save_organization_agent_action_policy' AND p.pronargs=9)
          OR (function_name='create_agent_action_execution' AND p.pronargs=12)
          OR (function_name='claim_agent_action_execution' AND p.pronargs=5)
          OR (function_name='retry_agent_action_execution' AND p.pronargs=3));
    IF function_oid IS NULL
       OR (function_name='agent_action_standing_automatic_allowed'
           AND (SELECT p.prosecdef FROM pg_catalog.pg_proc p WHERE p.oid=function_oid))
       OR (function_name<>'agent_action_standing_automatic_allowed'
           AND NOT (SELECT p.prosecdef FROM pg_catalog.pg_proc p WHERE p.oid=function_oid))
       OR NOT COALESCE((SELECT p.proconfig @> ARRAY['search_path=""']::text[]
                        FROM pg_catalog.pg_proc p WHERE p.oid=function_oid),false) THEN
      RAISE EXCEPTION 'Function security configuration is unsafe for %',function_name;
    END IF;
  END LOOP;
  IF has_function_privilege('anon','public.agent_action_standing_automatic_allowed(text,text,boolean)','EXECUTE')
     OR has_function_privilege('authenticated','public.agent_action_standing_automatic_allowed(text,text,boolean)','EXECUTE')
     OR has_function_privilege('service_role','public.agent_action_standing_automatic_allowed(text,text,boolean)','EXECUTE') THEN
    RAISE EXCEPTION 'Automatic-action predicate is unexpectedly executable by API roles';
  END IF;
  IF NOT has_function_privilege('service_role','public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)','EXECUTE')
     OR has_function_privilege('authenticated','public.save_organization_agent_action_policy(uuid,uuid,integer,text,boolean,text,text[],text[],text)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.create_agent_action_execution(uuid,uuid,text,text,boolean,text,text,jsonb,boolean,jsonb,text,timestamptz)','EXECUTE')
     OR has_function_privilege('authenticated','public.create_agent_action_execution(uuid,uuid,text,text,boolean,text,text,jsonb,boolean,jsonb,text,timestamptz)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.claim_agent_action_execution(uuid,uuid,uuid,uuid,integer)','EXECUTE')
     OR has_function_privilege('authenticated','public.claim_agent_action_execution(uuid,uuid,uuid,uuid,integer)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.retry_agent_action_execution(uuid,uuid,uuid)','EXECUTE')
     OR has_function_privilege('authenticated','public.retry_agent_action_execution(uuid,uuid,uuid)','EXECUTE') THEN
    RAISE EXCEPTION 'Agent RPC privileges do not match the service-role-only contract';
  END IF;
  IF (SELECT count(*) FROM public.organization_agent_action_policies WHERE execution_mode='automatic'
      AND action_id NOT IN ('opportunities.search','analytics.activity_summary',
        'discovery.run','qualification.evaluate','qualification.evaluate_batch',
        'assignments.auto_assign_qualified','communications.prepare_outreach','follow_ups.schedule'))>0 THEN
    RAISE EXCEPTION 'An automatic policy exists outside the approved action set';
  END IF;
END;
$postflight$;
COMMIT;
