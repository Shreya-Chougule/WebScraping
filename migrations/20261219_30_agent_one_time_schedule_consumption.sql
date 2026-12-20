-- Candidate forward-only correction: make a persisted one-time schedule consume
-- its due occurrence atomically. Local rehearsal only; never host-apply without
-- separate review and owner approval.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.agent_automation_jobs') IS NULL
     OR to_regclass('public.agent_automation_job_runs') IS NULL
     OR to_regclass('public.agent_automation_global_state') IS NULL
     OR to_regclass('public.agent_automation_organization_settings') IS NULL
     OR to_regclass('public.agent_automation_history') IS NULL THEN
    RAISE EXCEPTION 'One-time automation dependencies are missing';
  END IF;
END;
$preflight$;

CREATE OR REPLACE FUNCTION public.enqueue_due_agent_automation_job(
  p_organization_id uuid,p_job_id uuid,p_now timestamptz,p_next_run_at timestamptz
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE state_row public.agent_automation_global_state; org_row public.agent_automation_organization_settings;
        job_row public.agent_automation_jobs; saved public.agent_automation_job_runs; occurrence timestamptz;
        run_key text; local_day timestamptz; run_count integer; job_run_count integer; one_time boolean;
BEGIN
  IF p_now IS NULL OR p_now>pg_catalog.clock_timestamp()+interval '1 minute'
     OR p_next_run_at IS NULL OR p_next_run_at<=p_now THEN
    RAISE EXCEPTION 'invalid_automation_run_time' USING ERRCODE='22023'; END IF;
  SELECT * INTO state_row FROM public.agent_automation_global_state WHERE singleton FOR SHARE;
  IF NOT FOUND OR NOT state_row.engine_enabled OR state_row.emergency_stopped THEN RETURN NULL; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=p_organization_id AND id=p_job_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND OR job_row.trigger_type<>'schedule' OR job_row.state<>'enabled' OR NOT job_row.enabled
     OR job_row.next_run_at IS NULL OR job_row.next_run_at>p_now THEN RETURN NULL; END IF;
  SELECT * INTO org_row FROM public.agent_automation_organization_settings
    WHERE organization_id=p_organization_id FOR SHARE;
  IF NOT FOUND OR NOT org_row.enabled OR org_row.paused OR org_row.emergency_stopped
     OR org_row.daily_execution_budget=0 THEN RETURN NULL; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m
       ON m.organization_id=o.id WHERE o.id=p_organization_id AND o.status='active'
       AND m.user_id=job_row.created_by AND m.status='active' AND m.role='admin')
     OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m
       WHERE m.organization_id=p_organization_id AND m.user_id=job_row.delegated_user_id AND m.status='active') THEN
    UPDATE public.agent_automation_jobs SET state='suspended',enabled=false,version=version+1,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_job_id;
    RETURN NULL;
  END IF;

  one_time := job_row.schedule_config->>'frequency'='once';
  occurrence:=job_row.next_run_at;
  IF one_time THEN
    IF job_row.schedule_config->>'run_at' IS NULL
       OR (job_row.schedule_config->>'run_at')::timestamptz IS DISTINCT FROM occurrence THEN
      RAISE EXCEPTION 'one_time_schedule_occurrence_mismatch' USING ERRCODE='22023';
    END IF;
  END IF;
  local_day:=pg_catalog.date_trunc('day',p_now AT TIME ZONE org_row.timezone_name)
    AT TIME ZONE org_row.timezone_name;
  SELECT count(*) INTO run_count FROM public.agent_automation_job_runs r
    WHERE r.organization_id=p_organization_id AND r.created_at>=local_day
      AND r.created_at<local_day+interval '1 day';
  SELECT count(*) INTO job_run_count FROM public.agent_automation_job_runs r
    WHERE r.organization_id=p_organization_id AND r.job_id=p_job_id
      AND r.created_at>=local_day AND r.created_at<local_day+interval '1 day';
  IF run_count>=org_row.daily_execution_budget OR job_run_count>=job_row.max_runs_per_day THEN
    IF NOT one_time THEN
      UPDATE public.agent_automation_jobs SET next_run_at=p_next_run_at,updated_at=pg_catalog.now()
        WHERE organization_id=p_organization_id AND id=p_job_id;
    END IF;
    RETURN NULL;
  END IF;

  IF one_time THEN
    -- Consuming this timestamp and adding the unique run share one transaction.
    -- A crash cannot leave both a due job and a committed duplicate run.
    UPDATE public.agent_automation_jobs SET next_run_at=NULL,enabled=false,state='disabled',
      updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_job_id;
  ELSE
    UPDATE public.agent_automation_jobs SET next_run_at=p_next_run_at,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_job_id;
  END IF;
  run_key:='schedule:'||p_job_id::text||':'||pg_catalog.to_char(occurrence AT TIME ZONE 'UTC','YYYYMMDDHH24MISSUS');
  INSERT INTO public.agent_automation_job_runs(organization_id,job_id,scheduled_for,idempotency_key,status)
    VALUES(p_organization_id,p_job_id,occurrence,run_key,'queued') ON CONFLICT DO NOTHING RETURNING * INTO saved;
  IF FOUND THEN
    INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
      VALUES(p_organization_id,p_job_id,job_row.created_by,'run_queued',job_row.version,'run-queued:'||saved.id::text,
        pg_catalog.jsonb_build_object('run_id',saved.id,'scheduled_for',occurrence));
    RETURN saved;
  END IF;
  SELECT * INTO saved FROM public.agent_automation_job_runs
    WHERE organization_id=p_organization_id AND job_id=p_job_id AND scheduled_for=occurrence;
  RETURN saved;
END;
$function$;

REVOKE ALL ON FUNCTION public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz)
  FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz)
  TO service_role;

-- Keep the organization-wide execution budget and the per-job run budget on
-- separate counts. The older claim RPC compared the organization count to
-- each job's per-day limit, incorrectly starving a tenant's other jobs.
CREATE OR REPLACE FUNCTION public.claim_agent_automation_run(
  p_organization_id uuid,p_run_id uuid,p_lease_token uuid,p_lease_seconds integer DEFAULT 60
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE state_row public.agent_automation_global_state; org_row public.agent_automation_organization_settings;
        run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs; org_status text;
        ready_approval boolean:=false; running_count integer; organization_daily_count integer;
        job_daily_count integer; local_day timestamptz; one_time_consumed boolean;
BEGIN
  IF p_lease_token IS NULL OR p_lease_seconds NOT BETWEEN 5 AND 300 THEN
    RAISE EXCEPTION 'invalid_automation_lease' USING ERRCODE='22023'; END IF;
  SELECT * INTO state_row FROM public.agent_automation_global_state WHERE singleton FOR SHARE;
  IF NOT FOUND OR NOT state_row.engine_enabled OR state_row.emergency_stopped THEN
    RAISE EXCEPTION 'automation_global_gate_closed' USING ERRCODE='42501'; END IF;
  SELECT * INTO org_row FROM public.agent_automation_organization_settings
    WHERE organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR NOT org_row.enabled OR org_row.paused OR org_row.emergency_stopped
     OR org_row.daily_execution_budget=0 THEN
    RAISE EXCEPTION 'automation_organization_gate_closed' USING ERRCODE='42501'; END IF;
  SELECT * INTO run_row FROM public.agent_automation_job_runs
    WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN RAISE EXCEPTION 'automation_run_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  one_time_consumed := FOUND AND NOT job_row.enabled AND job_row.state='disabled'
    AND job_row.trigger_type='schedule' AND job_row.next_run_at IS NULL
    AND job_row.schedule_config->>'frequency'='once'
    AND run_row.scheduled_for=(job_row.schedule_config->>'run_at')::timestamptz;
  IF NOT FOUND OR ((NOT job_row.enabled OR job_row.state<>'enabled') AND NOT one_time_consumed) THEN
    RAISE EXCEPTION 'automation_job_disabled' USING ERRCODE='42501'; END IF;
  SELECT o.status INTO org_status FROM public.organizations o WHERE o.id=p_organization_id FOR SHARE;
  IF org_status<>'active'
     OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
       AND m.user_id=job_row.created_by AND m.status='active' AND m.role='admin')
     OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
       AND m.user_id=job_row.delegated_user_id AND m.status='active') THEN
    UPDATE public.agent_automation_jobs SET state='suspended',enabled=false,version=version+1,
      updated_at=pg_catalog.now() WHERE organization_id=p_organization_id AND id=job_row.id;
    RAISE EXCEPTION 'automation_mandate_revoked' USING ERRCODE='42501';
  END IF;
  IF run_row.status='awaiting_approval' AND run_row.workflow_id IS NOT NULL THEN
    SELECT EXISTS(SELECT 1 FROM public.agent_workflow_steps s
      JOIN LATERAL pg_catalog.unnest(s.action_execution_ids) x(execution_id) ON true
      JOIN public.agent_action_executions e ON e.organization_id=s.organization_id AND e.id=x.execution_id
      WHERE s.organization_id=p_organization_id AND s.workflow_id=run_row.workflow_id
        AND s.status='awaiting_approval' AND e.status='queued') INTO ready_approval;
  END IF;
  IF run_row.status NOT IN ('queued','paused','running')
     AND NOT (run_row.status='awaiting_approval' AND ready_approval) THEN
    RAISE EXCEPTION 'automation_run_not_claimable' USING ERRCODE='40001'; END IF;
  IF run_row.status='running' AND run_row.lease_expires_at>pg_catalog.clock_timestamp() THEN
    RAISE EXCEPTION 'automation_run_already_claimed' USING ERRCODE='40001'; END IF;
  IF run_row.status='queued' AND run_row.attempt_count>job_row.retry_limit THEN
    RAISE EXCEPTION 'automation_retry_limit_reached' USING ERRCODE='40001'; END IF;
  local_day:=pg_catalog.date_trunc('day',pg_catalog.now() AT TIME ZONE org_row.timezone_name)
    AT TIME ZONE org_row.timezone_name;
  SELECT count(*) INTO organization_daily_count FROM public.agent_automation_job_runs r
    WHERE r.organization_id=p_organization_id AND r.created_at>=local_day
      AND r.created_at<local_day+interval '1 day' AND r.status<>'cancelled';
  SELECT count(*) INTO job_daily_count FROM public.agent_automation_job_runs r
    WHERE r.organization_id=p_organization_id AND r.job_id=job_row.id AND r.created_at>=local_day
      AND r.created_at<local_day+interval '1 day' AND r.status<>'cancelled';
  IF organization_daily_count>org_row.daily_execution_budget
     OR job_daily_count>job_row.max_runs_per_day THEN
    RAISE EXCEPTION 'automation_daily_budget_exceeded' USING ERRCODE='42501'; END IF;
  IF run_row.status='queued' AND run_row.next_attempt_at>pg_catalog.clock_timestamp() THEN
    RAISE EXCEPTION 'automation_retry_backoff_active' USING ERRCODE='40001'; END IF;
  SELECT count(*) INTO running_count FROM public.agent_automation_job_runs r
    WHERE r.organization_id=p_organization_id AND r.status='running'
      AND r.lease_expires_at>pg_catalog.clock_timestamp() AND r.id<>run_row.id;
  IF running_count>=org_row.max_concurrent_runs THEN
    RAISE EXCEPTION 'automation_concurrency_limit' USING ERRCODE='40001'; END IF;
  UPDATE public.agent_automation_job_runs SET status='running',attempt_count=attempt_count+1,
    lease_token=p_lease_token,lease_expires_at=pg_catalog.clock_timestamp()+pg_catalog.make_interval(secs=>p_lease_seconds),
    started_at=COALESCE(started_at,pg_catalog.now()),updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_run_id RETURNING * INTO run_row;
  UPDATE public.agent_automation_jobs SET last_run_at=pg_catalog.now(),last_run_status='running',
    updated_at=pg_catalog.now() WHERE organization_id=p_organization_id AND id=job_row.id;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
    VALUES(p_organization_id,job_row.id,job_row.created_by,'run_claimed',job_row.version,
      'run-claim:'||run_row.id::text||':'||run_row.attempt_count,
      pg_catalog.jsonb_build_object('run_id',run_row.id,'attempt',run_row.attempt_count,
        'lease_expires_at',run_row.lease_expires_at));
  RETURN run_row;
END;
$function$;
REVOKE ALL ON FUNCTION public.claim_agent_automation_run(uuid,uuid,uuid,integer)
  FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.claim_agent_automation_run(uuid,uuid,uuid,integer)
  TO service_role;

DO $postflight$
BEGIN
  IF has_function_privilege('anon',
       'public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz)','EXECUTE')
     OR has_function_privilege('authenticated',
       'public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz)','EXECUTE')
     OR NOT has_function_privilege('service_role',
       'public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz)','EXECUTE') THEN
    RAISE EXCEPTION 'One-time enqueue RPC privilege postcondition failed';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_proc p
    CROSS JOIN LATERAL pg_catalog.aclexplode(p.proacl) acl
    WHERE p.oid='public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz)'::regprocedure
      AND acl.grantee=0 AND acl.privilege_type='EXECUTE'
  ) THEN RAISE EXCEPTION 'One-time enqueue RPC remains executable by PUBLIC'; END IF;
  IF has_function_privilege('anon',
       'public.claim_agent_automation_run(uuid,uuid,uuid,integer)','EXECUTE')
     OR has_function_privilege('authenticated',
       'public.claim_agent_automation_run(uuid,uuid,uuid,integer)','EXECUTE')
     OR NOT has_function_privilege('service_role',
       'public.claim_agent_automation_run(uuid,uuid,uuid,integer)','EXECUTE') THEN
    RAISE EXCEPTION 'Corrected claim RPC privilege postcondition failed'; END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_proc p
    CROSS JOIN LATERAL pg_catalog.aclexplode(p.proacl) acl
    WHERE p.oid='public.claim_agent_automation_run(uuid,uuid,uuid,integer)'::regprocedure
      AND acl.grantee=0 AND acl.privilege_type='EXECUTE'
  ) THEN RAISE EXCEPTION 'Corrected claim RPC remains executable by PUBLIC'; END IF;
END;
$postflight$;
COMMIT;
