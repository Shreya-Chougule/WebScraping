-- Candidate forward-only correction for migration 30 authorization, provider
-- replay safety, bounded worker timeouts, and worker-link compatibility.
-- Local rehearsal only; do not apply to hosted Supabase without separate approval.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer/10000<>17
     OR to_regclass('public.agent_automation_jobs') IS NULL
     OR to_regclass('public.agent_automation_job_runs') IS NULL
     OR to_regclass('public.agent_automation_history') IS NULL
     OR to_regclass('public.agent_automation_organization_settings') IS NULL
     OR to_regclass('public.agent_automation_provider_budget_reservations') IS NULL
     OR to_regclass('public.agent_workflows') IS NULL
     OR to_regprocedure('public.agent_automation_run_authorized(uuid,uuid,uuid)') IS NULL
     OR to_regprocedure('public.link_agent_automation_workflow(uuid,uuid,uuid,uuid)') IS NULL
     OR to_regprocedure('public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)') IS NULL THEN
    RAISE EXCEPTION 'One-time authorization correction dependencies are missing';
  END IF;
  IF EXISTS(SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='public.agent_automation_job_runs'::regclass
    AND attname='consumed_schedule_occurrence' AND NOT attisdropped) THEN
    RAISE EXCEPTION 'One-time consumed occurrence marker already exists';
  END IF;
END;
$preflight$;

ALTER TABLE public.agent_automation_job_runs
  ADD COLUMN consumed_schedule_occurrence boolean NOT NULL DEFAULT false,
  ADD CONSTRAINT agent_automation_run_consumed_schedule_check
    CHECK (NOT consumed_schedule_occurrence OR (scheduled_for IS NOT NULL AND source_event_id IS NULL));
-- Migration 30 may already have atomically consumed valid occurrences before
-- this correction is installed. Backfill only runs with the matching audit
-- event, job schedule and due timestamp; a manually disabled job has no such
-- provenance and remains false.
UPDATE public.agent_automation_job_runs r
SET consumed_schedule_occurrence=true
FROM public.agent_automation_jobs j
WHERE j.organization_id=r.organization_id AND j.id=r.job_id
  AND r.consumed_schedule_occurrence=false AND r.scheduled_for IS NOT NULL
  AND r.source_event_id IS NULL AND NOT j.enabled AND j.state='disabled'
  AND j.trigger_type='schedule' AND j.next_run_at IS NULL
  AND j.schedule_config->>'frequency'='once'
  AND pg_catalog.pg_input_is_valid(j.schedule_config->>'run_at','timestamptz')
  AND r.scheduled_for=(j.schedule_config->>'run_at')::timestamptz
  AND EXISTS(SELECT 1 FROM public.agent_automation_history h
    WHERE h.organization_id=r.organization_id AND h.job_id=r.job_id AND h.event_type='run_queued'
      AND h.detail->>'run_id'=r.id::text AND h.detail->>'scheduled_for' IS NOT NULL);
ALTER TABLE public.agent_automation_jobs
  DROP CONSTRAINT agent_automation_jobs_execution_timeout_seconds_check,
  ADD CONSTRAINT agent_automation_jobs_execution_timeout_seconds_check
    CHECK (execution_timeout_seconds BETWEEN 1 AND 270),
  ALTER COLUMN execution_timeout_seconds SET DEFAULT 270;
ALTER TABLE public.agent_workflows
  DROP CONSTRAINT agent_workflows_max_duration_seconds_check,
  ADD CONSTRAINT agent_workflows_max_duration_seconds_check
    CHECK (max_duration_seconds BETWEEN 1 AND 270),
  ALTER COLUMN max_duration_seconds SET DEFAULT 270;

CREATE OR REPLACE FUNCTION public.save_agent_automation_job(
  p_organization_id uuid,p_actor_id uuid,p_expected_version integer,p_job_id uuid,p_job_key text,p_name text,p_description text,
  p_trigger_type text,p_event_type text,p_schedule_config jsonb,p_workflow_template text,p_workflow_instruction text,
  p_delegated_user_id uuid,p_enabled boolean,p_next_run_at timestamptz,p_max_consecutive_failures integer,
  p_retry_limit integer,p_max_runs_per_day integer,p_execution_timeout_seconds integer,p_idempotency_key text
) RETURNS public.agent_automation_jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE existing public.agent_automation_jobs; saved public.agent_automation_jobs; prior public.agent_automation_history;
        next_version integer; payload jsonb; delegate_role text;
BEGIN
  IF p_organization_id IS NULL OR p_actor_id IS NULL OR p_expected_version<0
     OR p_job_key IS NULL OR p_job_key !~ '^[a-z][a-z0-9_.-]{1,79}$'
     OR p_name IS NULL OR length(pg_catalog.btrim(p_name)) NOT BETWEEN 1 AND 120
     OR p_description IS NULL OR length(p_description)>500
     OR p_trigger_type NOT IN ('schedule','event')
     OR p_event_type IS NOT NULL AND p_event_type NOT IN (
       'opportunity.intake_created','opportunity.intake_linked','discovery.completed','discovery.failed',
       'opportunity.qualified','opportunity.qualification_changed','opportunity.assigned','opportunity.reassigned',
       'communication.reply_recorded','follow_up.created','follow_up.due','follow_up.status_changed',
       'proposal.created','proposal.review_requested','proposal.review_decided','deal.updated','workflow.completed')
     OR (p_trigger_type='schedule' AND p_event_type IS NOT NULL) OR (p_trigger_type='event' AND p_event_type IS NULL)
     OR p_schedule_config IS NULL OR pg_catalog.jsonb_typeof(p_schedule_config)<>'object'
     OR pg_catalog.octet_length(p_schedule_config::text)>4096
     OR p_workflow_template IS NULL OR p_workflow_template !~ '^[a-z][a-z0-9_.-]{1,79}$'
     OR p_workflow_instruction IS NULL OR length(pg_catalog.btrim(p_workflow_instruction)) NOT BETWEEN 1 AND 4000
     OR p_delegated_user_id IS NULL OR p_max_consecutive_failures NOT BETWEEN 1 AND 10
     OR p_retry_limit NOT BETWEEN 0 AND 3 OR p_max_runs_per_day NOT BETWEEN 1 AND 100
     OR p_execution_timeout_seconds NOT BETWEEN 1 AND 270
     OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200
     OR (p_enabled AND p_trigger_type='schedule' AND p_next_run_at IS NULL) THEN
    RAISE EXCEPTION 'invalid_agent_automation_job' USING ERRCODE='22023';
  END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
   FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
  SELECT m.role INTO delegate_role FROM public.organization_memberships m JOIN public.organizations o ON o.id=m.organization_id
   WHERE m.organization_id=p_organization_id AND m.user_id=p_delegated_user_id AND m.status='active' AND o.status='active' FOR SHARE OF m,o;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_delegated_membership_required' USING ERRCODE='42501'; END IF;
  PERFORM 1 FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'automation_settings_required' USING ERRCODE='23503'; END IF;
  payload:=pg_catalog.jsonb_build_object('job_key',p_job_key,'name',p_name,'description',p_description,'trigger_type',p_trigger_type,
    'event_type',p_event_type,'schedule_config',p_schedule_config,'workflow_template',p_workflow_template,
    'workflow_instruction',p_workflow_instruction,'delegated_user_id',p_delegated_user_id,'enabled',p_enabled,
    'next_run_at',p_next_run_at,'max_consecutive_failures',p_max_consecutive_failures,'retry_limit',p_retry_limit,
    'max_runs_per_day',p_max_runs_per_day,'execution_timeout_seconds',p_execution_timeout_seconds);
  SELECT * INTO prior FROM public.agent_automation_history WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.detail->'job' IS DISTINCT FROM payload THEN RAISE EXCEPTION 'automation_idempotency_conflict' USING ERRCODE='23505'; END IF;
    SELECT * INTO saved FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=prior.job_id;
    RETURN saved;
  END IF;
  IF p_job_id IS NOT NULL THEN
    SELECT * INTO existing FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=p_job_id FOR UPDATE;
    IF NOT FOUND OR existing.version<>p_expected_version THEN RAISE EXCEPTION 'automation_job_version_conflict' USING ERRCODE='40001'; END IF;
    IF existing.created_by<>p_actor_id OR existing.delegated_user_id<>p_delegated_user_id THEN
      RAISE EXCEPTION 'automation_job_delegation_immutable' USING ERRCODE='42501'; END IF;
    next_version:=existing.version+1;
    UPDATE public.agent_automation_jobs SET job_key=p_job_key,name=p_name,description=p_description,trigger_type=p_trigger_type,
      event_type=p_event_type,schedule_config=p_schedule_config,workflow_template=p_workflow_template,
      workflow_instruction=p_workflow_instruction,enabled=p_enabled,state=CASE WHEN p_enabled THEN 'enabled' ELSE 'configured' END,
      next_run_at=p_next_run_at,max_consecutive_failures=p_max_consecutive_failures,retry_limit=p_retry_limit,
      max_runs_per_day=p_max_runs_per_day,execution_timeout_seconds=p_execution_timeout_seconds,
      consecutive_failures=0,version=next_version,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_job_id RETURNING * INTO saved;
  ELSE
    IF p_expected_version<>0 THEN RAISE EXCEPTION 'automation_job_version_conflict' USING ERRCODE='40001'; END IF;
    next_version:=1;
    INSERT INTO public.agent_automation_jobs(organization_id,job_key,name,description,trigger_type,event_type,schedule_config,
      workflow_template,workflow_instruction,delegated_user_id,created_by,enabled,state,next_run_at,max_consecutive_failures,
      retry_limit,max_runs_per_day,execution_timeout_seconds,version)
    VALUES(p_organization_id,p_job_key,p_name,p_description,p_trigger_type,p_event_type,p_schedule_config,p_workflow_template,
      p_workflow_instruction,p_delegated_user_id,p_actor_id,p_enabled,CASE WHEN p_enabled THEN 'enabled' ELSE 'configured' END,
      p_next_run_at,p_max_consecutive_failures,p_retry_limit,p_max_runs_per_day,p_execution_timeout_seconds,next_version)
    RETURNING * INTO saved;
  END IF;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
   VALUES(p_organization_id,saved.id,p_actor_id,CASE WHEN p_job_id IS NULL THEN 'job_created' ELSE 'job_updated' END,
     next_version,p_idempotency_key,pg_catalog.jsonb_build_object('job',payload,'delegated_role',delegate_role));
  RETURN saved;
END; $function$;

CREATE OR REPLACE FUNCTION public.create_agent_workflow(
  p_organization_id uuid,p_actor_id uuid,p_template_id text,p_title text,p_request_text text,
  p_plan_hash text,p_idempotency_key text,p_max_iterations integer,p_max_duration_seconds integer,p_steps jsonb
) RETURNS public.agent_workflows LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE saved public.agent_workflows; item jsonb; prior public.agent_workflows; step_ids text[]; ordinal_value integer:=0;
        prior_steps jsonb; requested_steps jsonb;
BEGIN
  IF p_template_id IS NULL OR p_template_id !~ '^[a-z][a-z0-9_.-]{1,79}$'
     OR p_title IS NULL OR length(pg_catalog.btrim(p_title)) NOT BETWEEN 1 AND 200
     OR p_request_text IS NULL OR length(pg_catalog.btrim(p_request_text)) NOT BETWEEN 1 AND 4000
     OR p_plan_hash IS NULL OR p_plan_hash !~ '^[0-9a-f]{64}$'
     OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200
     OR p_max_iterations NOT BETWEEN 1 AND 5
     OR p_max_duration_seconds NOT BETWEEN 1 AND 270
     OR p_steps IS NULL OR pg_catalog.jsonb_typeof(p_steps)<>'array'
     OR pg_catalog.jsonb_array_length(p_steps) NOT BETWEEN 1 AND 12
     OR pg_catalog.octet_length(p_steps::text)>131072 THEN
    RAISE EXCEPTION 'invalid_agent_workflow' USING ERRCODE='22023';
  END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
      WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501';
  END IF;
  SELECT COALESCE(jsonb_agg(jsonb_build_object(
      'step_key', input_row.item_json->>'step_key','action_id',input_row.item_json->>'action_id','arguments',input_row.item_json->'arguments',
      'depends_on',COALESCE(input_row.item_json->'depends_on','[]'::jsonb),
      'input_bindings',COALESCE(input_row.item_json->'input_bindings','{}'::jsonb),
      'each_binding',input_row.item_json->'each_binding','condition',input_row.item_json->'condition'
    ) ORDER BY input_row.input_ordinal),'[]'::jsonb)
    INTO requested_steps FROM jsonb_array_elements(p_steps) WITH ORDINALITY AS input_row(item_json,input_ordinal);
  SELECT * INTO prior FROM public.agent_workflows WHERE organization_id=p_organization_id
      AND requester_user_id=p_actor_id AND idempotency_key=p_idempotency_key FOR UPDATE;
  IF FOUND THEN
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
        'step_key',s.step_key,'action_id',s.action_id,'arguments',s.arguments,
        'depends_on',to_jsonb(s.depends_on),'input_bindings',s.input_bindings,
        'each_binding',s.each_binding,'condition',s.condition
      ) ORDER BY s.ordinal),'[]'::jsonb)
      INTO prior_steps FROM public.agent_workflow_steps s
      WHERE s.organization_id=p_organization_id AND s.workflow_id=prior.id;
    IF prior.plan_hash IS DISTINCT FROM p_plan_hash OR prior.template_id IS DISTINCT FROM p_template_id
       OR prior.title IS DISTINCT FROM p_title OR prior.request_text IS DISTINCT FROM p_request_text
       OR prior.max_iterations IS DISTINCT FROM p_max_iterations
       OR prior.max_duration_seconds IS DISTINCT FROM p_max_duration_seconds
       OR prior_steps IS DISTINCT FROM requested_steps THEN
      RAISE EXCEPTION 'workflow_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN prior;
  END IF;
  FOR item IN SELECT value FROM pg_catalog.jsonb_array_elements(p_steps) LOOP
    ordinal_value:=ordinal_value+1;
    IF pg_catalog.jsonb_typeof(item)<>'object'
       OR item->>'step_key' !~ '^[a-z][a-z0-9_-]{0,59}$'
       OR item->>'action_id' !~ '^[a-z][a-z0-9]*(?:[._][a-z0-9]+)+$'
       OR pg_catalog.jsonb_typeof(item->'arguments')<>'object'
       OR (item ? 'input_bindings' AND pg_catalog.jsonb_typeof(item->'input_bindings')<>'object')
       OR (item ? 'depends_on' AND pg_catalog.jsonb_typeof(item->'depends_on')<>'array') THEN
      RAISE EXCEPTION 'invalid_agent_workflow_step' USING ERRCODE='22023';
    END IF;
    IF item->>'step_key'=ANY(step_ids) THEN RAISE EXCEPTION 'duplicate_agent_workflow_step' USING ERRCODE='23505'; END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.jsonb_array_elements_text(COALESCE(item->'depends_on','[]'::jsonb)) dep
       WHERE dep.value= item->>'step_key' OR NOT (dep.value=ANY(step_ids))) THEN
      RAISE EXCEPTION 'invalid_agent_workflow_dependency' USING ERRCODE='22023';
    END IF;
    step_ids:=array_append(COALESCE(step_ids,ARRAY[]::text[]),item->>'step_key');
  END LOOP;
  BEGIN
    INSERT INTO public.agent_workflows(organization_id,requester_user_id,template_id,title,request_text,
        plan_hash,idempotency_key,status,max_iterations,max_duration_seconds)
      VALUES(p_organization_id,p_actor_id,p_template_id,p_title,p_request_text,p_plan_hash,p_idempotency_key,'queued',p_max_iterations,p_max_duration_seconds)
      RETURNING * INTO saved;
  EXCEPTION WHEN unique_violation THEN
    -- A concurrent identical request can both observe no row above. Let the
    -- organization/requester/key constraint serialize them, then return the
    -- winner only when every persisted plan field matches exactly.
    SELECT * INTO prior FROM public.agent_workflows WHERE organization_id=p_organization_id
        AND requester_user_id=p_actor_id AND idempotency_key=p_idempotency_key FOR UPDATE;
    IF NOT FOUND THEN RAISE; END IF;
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
        'step_key',s.step_key,'action_id',s.action_id,'arguments',s.arguments,
        'depends_on',to_jsonb(s.depends_on),'input_bindings',s.input_bindings,
        'each_binding',s.each_binding,'condition',s.condition
      ) ORDER BY s.ordinal),'[]'::jsonb)
      INTO prior_steps FROM public.agent_workflow_steps s
      WHERE s.organization_id=p_organization_id AND s.workflow_id=prior.id;
    IF prior.plan_hash IS DISTINCT FROM p_plan_hash OR prior.template_id IS DISTINCT FROM p_template_id
       OR prior.title IS DISTINCT FROM p_title OR prior.request_text IS DISTINCT FROM p_request_text
       OR prior.max_iterations IS DISTINCT FROM p_max_iterations
       OR prior.max_duration_seconds IS DISTINCT FROM p_max_duration_seconds
       OR prior_steps IS DISTINCT FROM requested_steps THEN
      RAISE EXCEPTION 'workflow_idempotency_conflict' USING ERRCODE='23505';
    END IF;
    RETURN prior;
  END;
  ordinal_value:=0;
  FOR item IN SELECT value FROM pg_catalog.jsonb_array_elements(p_steps) LOOP
    ordinal_value:=ordinal_value+1;
    INSERT INTO public.agent_workflow_steps(organization_id,workflow_id,step_key,ordinal,action_id,arguments,
      depends_on,input_bindings,each_binding,condition)
    VALUES(p_organization_id,saved.id,item->>'step_key',ordinal_value,item->>'action_id',item->'arguments',
      ARRAY(SELECT jsonb_array_elements_text(COALESCE(item->'depends_on','[]'::jsonb))),
      COALESCE(item->'input_bindings','{}'::jsonb),item->'each_binding',item->'condition');
  END LOOP;
  INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,to_status,detail)
    VALUES(p_organization_id,saved.id,p_actor_id,'created','queued',jsonb_build_object('template_id',p_template_id,'step_count',ordinal_value));
  RETURN saved;
END;
$function$;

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
  -- All scheduler RPCs acquire organization settings before job/run rows.
  -- This serializes enqueue against claim and provider reservation without a
  -- job-to-settings lock inversion.
  SELECT * INTO org_row FROM public.agent_automation_organization_settings
    WHERE organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR NOT org_row.enabled OR org_row.paused OR org_row.emergency_stopped
     OR org_row.daily_execution_budget=0 THEN RETURN NULL; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=p_organization_id AND id=p_job_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND OR job_row.trigger_type<>'schedule' OR job_row.state<>'enabled' OR NOT job_row.enabled
     OR job_row.next_run_at IS NULL OR job_row.next_run_at>p_now THEN RETURN NULL; END IF;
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
  INSERT INTO public.agent_automation_job_runs(organization_id,job_id,scheduled_for,idempotency_key,status,consumed_schedule_occurrence)
    VALUES(p_organization_id,p_job_id,occurrence,run_key,'queued',one_time) ON CONFLICT DO NOTHING RETURNING * INTO saved;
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
  one_time_consumed := FOUND AND run_row.consumed_schedule_occurrence
    AND NOT job_row.enabled AND job_row.state='disabled'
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

CREATE OR REPLACE FUNCTION public.agent_automation_run_authorized(p_organization_id uuid,p_run_id uuid,p_lease_token uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path='' AS $function$
  SELECT EXISTS(SELECT 1 FROM public.agent_automation_job_runs r
    JOIN public.agent_automation_jobs j ON j.organization_id=r.organization_id AND j.id=r.job_id
    JOIN public.agent_automation_organization_settings s ON s.organization_id=r.organization_id
    JOIN public.agent_automation_global_state g ON g.singleton
    JOIN public.organizations o ON o.id=r.organization_id
    JOIN public.organization_memberships creator ON creator.organization_id=r.organization_id AND creator.user_id=j.created_by
    JOIN public.organization_memberships delegate ON delegate.organization_id=r.organization_id AND delegate.user_id=j.delegated_user_id
    WHERE r.organization_id=p_organization_id AND r.id=p_run_id AND r.status='running'
      AND r.lease_token=p_lease_token AND r.lease_expires_at>pg_catalog.clock_timestamp()
      AND ((j.enabled AND j.state='enabled') OR
        (r.consumed_schedule_occurrence AND NOT j.enabled AND j.state='disabled'
          AND j.trigger_type='schedule' AND j.next_run_at IS NULL
          AND j.schedule_config->>'frequency'='once'
          AND r.scheduled_for=(j.schedule_config->>'run_at')::timestamptz))
      AND s.enabled AND NOT s.paused AND NOT s.emergency_stopped
      AND g.engine_enabled AND NOT g.emergency_stopped
      AND o.status='active' AND creator.status='active' AND creator.role='admin' AND delegate.status='active')
$function$;

CREATE OR REPLACE FUNCTION public.reserve_agent_automation_provider_requests(
  p_organization_id uuid,p_run_id uuid,p_lease_token uuid,p_discovery_pages integer,p_idempotency_key text
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE settings_row public.agent_automation_organization_settings;
        run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs;
        existing public.agent_automation_provider_budget_reservations;
        local_day date; requested_count integer; used_count integer;
BEGIN
  IF p_organization_id IS NULL OR p_run_id IS NULL OR p_lease_token IS NULL
     OR p_discovery_pages NOT BETWEEN 1 AND 3 OR p_idempotency_key IS NULL
     OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid provider budget reservation' USING ERRCODE='22023';
  END IF;
  -- Canonical scheduler lock order is global state (shared), organization
  -- settings, run, job, reservation. The settings row serializes provider
  -- budget changes with claim/enqueue before any run/job lock is acquired.
  PERFORM 1 FROM public.agent_automation_global_state
    WHERE singleton AND engine_enabled AND NOT emergency_stopped FOR SHARE;
  IF NOT FOUND THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','automation_global_gate_closed');
  END IF;
  SELECT * INTO settings_row FROM public.agent_automation_organization_settings
    WHERE organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR NOT settings_row.enabled OR settings_row.paused OR settings_row.emergency_stopped
     OR settings_row.provider_request_budget<=0 THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','provider_budget_not_enabled');
  END IF;
  SELECT * INTO run_row FROM public.agent_automation_job_runs
    WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE;
  IF NOT FOUND OR run_row.status<>'running' OR run_row.lease_token<>p_lease_token
     OR run_row.lease_expires_at<=pg_catalog.clock_timestamp() THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','run_not_authorized');
  END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  IF NOT FOUND OR job_row.workflow_template<>'truelancer-discovery' OR job_row.trigger_type<>'schedule' THEN
    RAISE EXCEPTION 'provider budget is limited to scheduled Truelancer discovery' USING ERRCODE='22023';
  END IF;
  IF NOT public.agent_automation_run_authorized(p_organization_id,p_run_id,p_lease_token) THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','authorization_revoked');
  END IF;
  requested_count:=p_discovery_pages*(job_row.retry_limit+1);
  IF requested_count NOT BETWEEN 1 AND 12 THEN
    RAISE EXCEPTION 'calculated provider request reservation is outside supported limits' USING ERRCODE='22023';
  END IF;
  local_day:=(pg_catalog.clock_timestamp() AT TIME ZONE settings_row.timezone_name)::date;
  SELECT * INTO existing FROM public.agent_automation_provider_budget_reservations
    WHERE organization_id=p_organization_id AND run_id=p_run_id FOR UPDATE;
  IF FOUND THEN
    IF existing.idempotency_key<>p_idempotency_key OR existing.discovery_pages<>p_discovery_pages
       OR existing.request_count<>requested_count THEN
      RAISE EXCEPTION 'provider budget idempotency payload conflict' USING ERRCODE='23505';
    END IF;
    -- The first reservation is a one-shot dispatch permit. Once its response
    -- may have been lost or a worker may have crashed, never replay a
    -- chargeable provider request under the same run/new lease.
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','provider_budget_already_reserved',
      'request_count',existing.request_count,'usage_date',existing.usage_date,'idempotent_replay',true);
  END IF;
  IF coalesce(job_row.schedule_config->>'discovery_max_pages','1') !~ '^[1-3]$'
     OR p_discovery_pages<>coalesce(job_row.schedule_config->>'discovery_max_pages','1')::integer THEN
    RAISE EXCEPTION 'discovery page count does not match the approved schedule' USING ERRCODE='22023';
  END IF;
  SELECT coalesce(pg_catalog.sum(request_count),0)::integer INTO used_count
    FROM public.agent_automation_provider_budget_reservations
    WHERE organization_id=p_organization_id AND usage_date=local_day;
  IF used_count+requested_count>settings_row.provider_request_budget THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','daily_provider_budget_exhausted',
      'usage_date',local_day,'used_requests',used_count,'request_budget',settings_row.provider_request_budget);
  END IF;
  INSERT INTO public.agent_automation_provider_budget_reservations(
    organization_id,job_id,run_id,actor_id,usage_date,discovery_pages,request_count,idempotency_key)
  VALUES(p_organization_id,job_row.id,run_row.id,job_row.delegated_user_id,local_day,p_discovery_pages,
    requested_count,p_idempotency_key) RETURNING * INTO existing;
  RETURN pg_catalog.jsonb_build_object('reserved',true,'request_count',existing.request_count,
    'usage_date',existing.usage_date,'used_requests',used_count+requested_count,
    'request_budget',settings_row.provider_request_budget,'idempotent_replay',false);
END;
$function$;

-- Migration 24 referenced a nonexistent created_by field. The workflow owner is
-- requester_user_id; retain the same run lease, organization, delegated-actor,
-- active-workflow and one-link checks so durable workers can attach real runs.
CREATE OR REPLACE FUNCTION public.link_agent_automation_workflow(
  p_organization_id uuid,p_run_id uuid,p_lease_token uuid,p_workflow_id uuid
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs;
BEGIN
  SELECT * INTO run_row FROM public.agent_automation_job_runs
    WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE;
  IF NOT FOUND OR run_row.status<>'running' OR run_row.lease_token<>p_lease_token THEN
    RAISE EXCEPTION 'automation_run_lease_mismatch' USING ERRCODE='40001'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM public.agent_workflows w
      WHERE w.organization_id=p_organization_id AND w.id=p_workflow_id
        AND w.requester_user_id=job_row.delegated_user_id
        AND w.status IN ('queued','running','paused','awaiting_approval')) THEN
    RAISE EXCEPTION 'automation_workflow_mismatch' USING ERRCODE='42501'; END IF;
  IF run_row.workflow_id IS NOT NULL AND run_row.workflow_id<>p_workflow_id THEN
    RAISE EXCEPTION 'automation_workflow_already_linked' USING ERRCODE='23505'; END IF;
  UPDATE public.agent_automation_job_runs SET workflow_id=p_workflow_id,updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_run_id RETURNING * INTO run_row;
  RETURN run_row;
END;
$function$;

REVOKE ALL ON FUNCTION public.agent_automation_run_authorized(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.agent_automation_run_authorized(uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.link_agent_automation_workflow(uuid,uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.link_agent_automation_workflow(uuid,uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text) TO service_role;
DO $postflight$
DECLARE job_check text; workflow_check text;
BEGIN
  SELECT pg_catalog.pg_get_constraintdef(oid) INTO job_check FROM pg_catalog.pg_constraint
    WHERE conrelid='public.agent_automation_jobs'::regclass AND conname='agent_automation_jobs_execution_timeout_seconds_check';
  SELECT pg_catalog.pg_get_constraintdef(oid) INTO workflow_check FROM pg_catalog.pg_constraint
    WHERE conrelid='public.agent_workflows'::regclass AND conname='agent_workflows_max_duration_seconds_check';
  IF job_check IS NULL OR job_check NOT LIKE '%270%' OR workflow_check IS NULL OR workflow_check NOT LIKE '%270%' THEN
    RAISE EXCEPTION 'Automation timeout bound postcondition failed';
  END IF;
  IF NOT (SELECT attnotnull AND pg_catalog.pg_get_expr(adbin,adrelid)='false'
      FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
      WHERE a.attrelid='public.agent_automation_job_runs'::regclass AND a.attname='consumed_schedule_occurrence') THEN
    RAISE EXCEPTION 'Consumed occurrence provenance postcondition failed';
  END IF;
  IF has_function_privilege('anon','public.agent_automation_run_authorized(uuid,uuid,uuid)','EXECUTE')
     OR has_function_privilege('authenticated','public.agent_automation_run_authorized(uuid,uuid,uuid)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.agent_automation_run_authorized(uuid,uuid,uuid)','EXECUTE')
     OR has_function_privilege('anon','public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)','EXECUTE')
     OR has_function_privilege('authenticated','public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)','EXECUTE') THEN
    RAISE EXCEPTION 'Automation authorization RPC privilege postcondition failed';
  END IF;
  IF has_function_privilege('anon','public.link_agent_automation_workflow(uuid,uuid,uuid,uuid)','EXECUTE')
     OR has_function_privilege('authenticated','public.link_agent_automation_workflow(uuid,uuid,uuid,uuid)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.link_agent_automation_workflow(uuid,uuid,uuid,uuid)','EXECUTE') THEN
    RAISE EXCEPTION 'Automation workflow-link RPC privilege postcondition failed';
  END IF;
  IF NOT EXISTS(SELECT 1 FROM pg_catalog.pg_proc p
      WHERE p.oid='public.link_agent_automation_workflow(uuid,uuid,uuid,uuid)'::regprocedure
        AND p.prosecdef AND p.proconfig IS NOT NULL AND 'search_path=""'=ANY(p.proconfig)) THEN
    RAISE EXCEPTION 'Automation workflow-link RPC security postcondition failed';
  END IF;
END;
$postflight$;
COMMIT;
