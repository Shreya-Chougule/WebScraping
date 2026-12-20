-- Batch G candidate: durable, tenant-scoped agent automation controls and queue.
-- Local rehearsal only. Do not apply to hosted Supabase without separate approval.
BEGIN;

CREATE TABLE public.agent_automation_global_state (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  engine_enabled boolean NOT NULL DEFAULT false,
  emergency_stopped boolean NOT NULL DEFAULT false,
  stop_reason text CHECK (stop_reason IS NULL OR length(stop_reason)<=500),
  version integer NOT NULL DEFAULT 1 CHECK (version>0),
  updated_by uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.now()
);
CREATE TABLE public.agent_automation_global_history (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  actor_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  version integer NOT NULL CHECK (version>0),
  engine_enabled boolean NOT NULL,
  emergency_stopped boolean NOT NULL,
  reason text,
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  UNIQUE(version)
);
INSERT INTO public.agent_automation_global_state(singleton,engine_enabled,emergency_stopped)
VALUES(true,false,false);

CREATE TABLE public.agent_automation_organization_settings (
  organization_id uuid PRIMARY KEY REFERENCES public.organizations(id) ON DELETE RESTRICT,
  enabled boolean NOT NULL DEFAULT false,
  paused boolean NOT NULL DEFAULT false,
  emergency_stopped boolean NOT NULL DEFAULT false,
  daily_execution_budget integer NOT NULL DEFAULT 0 CHECK (daily_execution_budget BETWEEN 0 AND 1000),
  max_concurrent_runs smallint NOT NULL DEFAULT 1 CHECK (max_concurrent_runs BETWEEN 1 AND 10),
  provider_request_budget integer NOT NULL DEFAULT 0 CHECK (provider_request_budget BETWEEN 0 AND 1000),
  timezone_name text NOT NULL DEFAULT 'Asia/Kolkata' CHECK (length(timezone_name) BETWEEN 1 AND 100),
  quiet_hours jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(quiet_hours)='object' AND pg_catalog.octet_length(quiet_hours::text)<=4096),
  version integer NOT NULL DEFAULT 1 CHECK (version>0),
  updated_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.now()
);

CREATE TABLE public.agent_automation_jobs (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
  job_key text NOT NULL CHECK (job_key ~ '^[a-z][a-z0-9_.-]{1,79}$'),
  name text NOT NULL CHECK (length(pg_catalog.btrim(name)) BETWEEN 1 AND 120),
  description text NOT NULL DEFAULT '' CHECK (length(description)<=500),
  trigger_type text NOT NULL CHECK (trigger_type IN ('schedule','event')),
  event_type text CHECK (event_type IS NULL OR event_type IN ('opportunity.qualified','opportunity.assigned','communication.reply_recorded','follow_up.due','proposal.review_requested','deal.updated','workflow.completed')),
  schedule_config jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(schedule_config)='object' AND pg_catalog.octet_length(schedule_config::text)<=4096),
  workflow_template text NOT NULL CHECK (workflow_template ~ '^[a-z][a-z0-9_.-]{1,79}$'),
  workflow_instruction text NOT NULL CHECK (length(pg_catalog.btrim(workflow_instruction)) BETWEEN 1 AND 4000),
  delegated_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  created_by uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  enabled boolean NOT NULL DEFAULT false,
  state text NOT NULL DEFAULT 'configured' CHECK (state IN ('configured','enabled','paused','suspended','disabled')),
  next_run_at timestamptz,
  consecutive_failures smallint NOT NULL DEFAULT 0 CHECK (consecutive_failures BETWEEN 0 AND 10),
  max_consecutive_failures smallint NOT NULL DEFAULT 3 CHECK (max_consecutive_failures BETWEEN 1 AND 10),
  retry_limit smallint NOT NULL DEFAULT 0 CHECK (retry_limit BETWEEN 0 AND 3),
  max_runs_per_day smallint NOT NULL DEFAULT 10 CHECK (max_runs_per_day BETWEEN 1 AND 100),
  execution_timeout_seconds smallint NOT NULL DEFAULT 30 CHECK (execution_timeout_seconds BETWEEN 1 AND 30),
  provider_request_budget smallint NOT NULL DEFAULT 0 CHECK (provider_request_budget=0),
  version integer NOT NULL DEFAULT 1 CHECK (version>0),
  last_run_at timestamptz,
  last_run_status text CHECK (last_run_status IS NULL OR last_run_status IN ('queued','running','paused','awaiting_approval','completed','partially_completed','failed','cancelled')),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  UNIQUE (organization_id,job_key),
  UNIQUE (organization_id,id),
  CHECK ((trigger_type='schedule' AND event_type IS NULL) OR (trigger_type='event' AND event_type IS NOT NULL)),
  CHECK ((state='enabled') = enabled),
  CHECK (NOT enabled OR trigger_type='event' OR next_run_at IS NOT NULL)
);

CREATE TABLE public.agent_automation_events (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
  event_type text NOT NULL CHECK (event_type IN ('opportunity.qualified','opportunity.assigned','communication.reply_recorded','follow_up.due','proposal.review_requested','deal.updated','workflow.completed')),
  record_reference text NOT NULL CHECK (length(pg_catalog.btrim(record_reference)) BETWEEN 1 AND 200),
  actor_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  idempotency_key text NOT NULL CHECK (length(pg_catalog.btrim(idempotency_key)) BETWEEN 8 AND 200),
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','materialized','ignored')),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  UNIQUE (organization_id,idempotency_key),
  UNIQUE (organization_id,id)
);

CREATE TABLE public.agent_automation_job_runs (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  job_id uuid NOT NULL,
  source_event_id uuid,
  scheduled_for timestamptz,
  idempotency_key text NOT NULL CHECK (length(pg_catalog.btrim(idempotency_key)) BETWEEN 8 AND 200),
  workflow_id uuid,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','paused','awaiting_approval','completed','partially_completed','failed','cancelled')),
  attempt_count smallint NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 4),
  next_attempt_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  lease_token uuid,
  lease_expires_at timestamptz,
  result_summary jsonb CHECK (result_summary IS NULL OR (pg_catalog.jsonb_typeof(result_summary)='object' AND pg_catalog.octet_length(result_summary::text)<=8192)),
  error_code text CHECK (error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_]{1,79}$'),
  started_at timestamptz,
  completed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  FOREIGN KEY (organization_id,job_id) REFERENCES public.agent_automation_jobs(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,source_event_id) REFERENCES public.agent_automation_events(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,workflow_id) REFERENCES public.agent_workflows(organization_id,id) ON DELETE RESTRICT,
  UNIQUE (organization_id,id),
  UNIQUE (organization_id,job_id,idempotency_key),
  CHECK ((scheduled_for IS NOT NULL) <> (source_event_id IS NOT NULL)),
  CHECK ((status='running') = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)),
  CHECK ((status IN ('completed','partially_completed','failed','cancelled')) = (completed_at IS NOT NULL))
);

CREATE TABLE public.agent_automation_history (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
  job_id uuid,
  actor_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  event_type text NOT NULL CHECK (event_type IN ('settings_saved','job_created','job_updated','job_enabled','job_paused','job_resumed','job_disabled','job_suspended','run_queued','run_claimed','run_paused','run_completed','run_failed','run_cancelled','global_stop')),
  version integer NOT NULL CHECK (version>0),
  idempotency_key text NOT NULL CHECK (length(pg_catalog.btrim(idempotency_key)) BETWEEN 8 AND 200),
  detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(detail)='object' AND pg_catalog.octet_length(detail::text)<=8192),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  FOREIGN KEY (organization_id,job_id) REFERENCES public.agent_automation_jobs(organization_id,id) ON DELETE RESTRICT,
  UNIQUE (organization_id,idempotency_key)
);

CREATE INDEX agent_automation_jobs_due_idx ON public.agent_automation_jobs(state,next_run_at) WHERE enabled AND trigger_type='schedule';
CREATE INDEX agent_automation_events_pending_idx ON public.agent_automation_events(status,created_at) WHERE status='pending';
CREATE INDEX agent_automation_runs_queue_idx ON public.agent_automation_job_runs(status,next_attempt_at,created_at);
CREATE INDEX agent_automation_runs_org_history_idx ON public.agent_automation_job_runs(organization_id,created_at DESC);

ALTER TABLE public.agent_automation_global_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_global_state FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_global_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_global_history FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_organization_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_organization_settings FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_jobs FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_events FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_job_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_job_runs FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_history ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_history FORCE ROW LEVEL SECURITY;

CREATE POLICY agent_automation_global_direct_deny ON public.agent_automation_global_state AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_global_history_direct_deny ON public.agent_automation_global_history AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_settings_direct_deny ON public.agent_automation_organization_settings AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_jobs_direct_deny ON public.agent_automation_jobs AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_events_direct_deny ON public.agent_automation_events AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_runs_direct_deny ON public.agent_automation_job_runs AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_history_direct_deny ON public.agent_automation_history AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_global_service_read ON public.agent_automation_global_state FOR SELECT TO service_role USING(true);
CREATE POLICY agent_automation_global_history_service_read ON public.agent_automation_global_history FOR SELECT TO service_role USING(true);
CREATE POLICY agent_automation_settings_service_read ON public.agent_automation_organization_settings FOR SELECT TO service_role USING(true);
CREATE POLICY agent_automation_jobs_service_read ON public.agent_automation_jobs FOR SELECT TO service_role USING(true);
CREATE POLICY agent_automation_events_service_read ON public.agent_automation_events FOR SELECT TO service_role USING(true);
CREATE POLICY agent_automation_runs_service_read ON public.agent_automation_job_runs FOR SELECT TO service_role USING(true);
CREATE POLICY agent_automation_history_service_read ON public.agent_automation_history FOR SELECT TO service_role USING(true);

REVOKE ALL ON public.agent_automation_global_state,public.agent_automation_global_history,public.agent_automation_organization_settings,
  public.agent_automation_jobs,public.agent_automation_events,public.agent_automation_job_runs,
  public.agent_automation_history FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT ON public.agent_automation_global_state,public.agent_automation_global_history,public.agent_automation_organization_settings,
  public.agent_automation_jobs,public.agent_automation_events,public.agent_automation_job_runs,
  public.agent_automation_history TO service_role;

CREATE FUNCTION public.save_agent_automation_organization_settings(
  p_organization_id uuid,p_actor_id uuid,p_expected_version integer,p_enabled boolean,p_paused boolean,
  p_emergency_stopped boolean,p_daily_execution_budget integer,p_max_concurrent_runs integer,
  p_provider_request_budget integer,p_timezone_name text,p_quiet_hours jsonb,p_idempotency_key text
) RETURNS public.agent_automation_organization_settings LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE existing public.agent_automation_organization_settings; saved public.agent_automation_organization_settings;
        prior public.agent_automation_history; next_version integer; payload jsonb;
BEGIN
  IF p_organization_id IS NULL OR p_actor_id IS NULL OR p_expected_version<0
     OR p_daily_execution_budget NOT BETWEEN 0 AND 1000 OR p_max_concurrent_runs NOT BETWEEN 1 AND 10
     OR p_provider_request_budget NOT BETWEEN 0 AND 1000 OR p_timezone_name IS NULL
     OR length(pg_catalog.btrim(p_timezone_name)) NOT BETWEEN 1 AND 100
     OR NOT EXISTS(SELECT 1 FROM pg_catalog.pg_timezone_names z WHERE z.name=p_timezone_name)
     OR p_quiet_hours IS NULL OR pg_catalog.jsonb_typeof(p_quiet_hours)<>'object'
     OR pg_catalog.octet_length(p_quiet_hours::text)>4096
     OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid_agent_automation_settings' USING ERRCODE='22023';
  END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
   FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
  payload:=pg_catalog.jsonb_build_object('enabled',p_enabled,'paused',p_paused,'emergency_stopped',p_emergency_stopped,
    'daily_execution_budget',p_daily_execution_budget,'max_concurrent_runs',p_max_concurrent_runs,
    'provider_request_budget',p_provider_request_budget,'timezone_name',p_timezone_name,'quiet_hours',p_quiet_hours);
  SELECT * INTO prior FROM public.agent_automation_history WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.detail->'settings' IS DISTINCT FROM payload THEN RAISE EXCEPTION 'automation_idempotency_conflict' USING ERRCODE='23505'; END IF;
    SELECT * INTO saved FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id;
    RETURN saved;
  END IF;
  SELECT * INTO existing FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id FOR UPDATE;
  IF p_expected_version=0 THEN
    IF FOUND THEN RAISE EXCEPTION 'automation_settings_version_conflict' USING ERRCODE='40001'; END IF;
    next_version:=1;
    INSERT INTO public.agent_automation_organization_settings(organization_id,enabled,paused,emergency_stopped,daily_execution_budget,
      max_concurrent_runs,provider_request_budget,timezone_name,quiet_hours,version,updated_by)
    VALUES(p_organization_id,p_enabled,p_paused,p_emergency_stopped,p_daily_execution_budget,p_max_concurrent_runs,
      p_provider_request_budget,p_timezone_name,p_quiet_hours,next_version,p_actor_id) RETURNING * INTO saved;
  ELSE
    IF NOT FOUND OR existing.version<>p_expected_version THEN RAISE EXCEPTION 'automation_settings_version_conflict' USING ERRCODE='40001'; END IF;
    next_version:=existing.version+1;
    UPDATE public.agent_automation_organization_settings SET enabled=p_enabled,paused=p_paused,emergency_stopped=p_emergency_stopped,
      daily_execution_budget=p_daily_execution_budget,max_concurrent_runs=p_max_concurrent_runs,
      provider_request_budget=p_provider_request_budget,timezone_name=p_timezone_name,quiet_hours=p_quiet_hours,
      version=next_version,updated_by=p_actor_id,updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id RETURNING * INTO saved;
  END IF;
  INSERT INTO public.agent_automation_history(organization_id,actor_id,event_type,version,idempotency_key,detail)
   VALUES(p_organization_id,p_actor_id,'settings_saved',next_version,p_idempotency_key,pg_catalog.jsonb_build_object('settings',payload));
  RETURN saved;
END; $function$;

CREATE FUNCTION public.save_agent_automation_job(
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
     OR p_event_type IS NOT NULL AND p_event_type NOT IN ('opportunity.qualified','opportunity.assigned','communication.reply_recorded','follow_up.due','proposal.review_requested','deal.updated','workflow.completed')
     OR (p_trigger_type='schedule' AND p_event_type IS NOT NULL) OR (p_trigger_type='event' AND p_event_type IS NULL)
     OR p_schedule_config IS NULL OR pg_catalog.jsonb_typeof(p_schedule_config)<>'object'
     OR pg_catalog.octet_length(p_schedule_config::text)>4096
     OR p_workflow_template IS NULL OR p_workflow_template !~ '^[a-z][a-z0-9_.-]{1,79}$'
     OR p_workflow_instruction IS NULL OR length(pg_catalog.btrim(p_workflow_instruction)) NOT BETWEEN 1 AND 4000
     OR p_delegated_user_id IS NULL OR p_max_consecutive_failures NOT BETWEEN 1 AND 10
     OR p_retry_limit NOT BETWEEN 0 AND 3 OR p_max_runs_per_day NOT BETWEEN 1 AND 100
     OR p_execution_timeout_seconds NOT BETWEEN 1 AND 30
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
    IF existing.created_by<>p_actor_id OR existing.delegated_user_id<>p_delegated_user_id THEN RAISE EXCEPTION 'automation_job_delegation_immutable' USING ERRCODE='42501'; END IF;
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

CREATE FUNCTION public.set_agent_automation_job_state(
  p_organization_id uuid,p_actor_id uuid,p_job_id uuid,p_expected_version integer,p_operation text,
  p_next_run_at timestamptz,p_idempotency_key text
) RETURNS public.agent_automation_jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_job public.agent_automation_jobs; saved public.agent_automation_jobs; prior public.agent_automation_history;
        old_state text; new_state text; request_payload jsonb;
BEGIN
  IF p_operation NOT IN ('enable','pause','resume','disable','suspend') OR p_idempotency_key IS NULL
     OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 OR p_expected_version<1 THEN
    RAISE EXCEPTION 'invalid_agent_automation_job_state' USING ERRCODE='22023';
  END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
   FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
  request_payload:=pg_catalog.jsonb_build_object('job_id',p_job_id,'operation',p_operation);
  SELECT * INTO prior FROM public.agent_automation_history WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.detail->'request' IS DISTINCT FROM request_payload THEN RAISE EXCEPTION 'automation_idempotency_conflict' USING ERRCODE='23505'; END IF;
    SELECT * INTO saved FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=p_job_id;
    RETURN saved;
  END IF;
  SELECT * INTO row_job FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=p_job_id FOR UPDATE;
  IF NOT FOUND OR row_job.version<>p_expected_version THEN RAISE EXCEPTION 'automation_job_version_conflict' USING ERRCODE='40001'; END IF;
  IF row_job.created_by<>p_actor_id THEN RAISE EXCEPTION 'automation_job_owner_required' USING ERRCODE='42501'; END IF;
  old_state:=row_job.state;
  new_state:=CASE p_operation WHEN 'enable' THEN 'enabled' WHEN 'resume' THEN 'enabled' WHEN 'pause' THEN 'paused'
    WHEN 'disable' THEN 'disabled' ELSE 'suspended' END;
  IF p_operation IN ('enable','resume') AND row_job.trigger_type='schedule' AND p_next_run_at IS NULL THEN
    RAISE EXCEPTION 'automation_schedule_next_run_required' USING ERRCODE='22023'; END IF;
  UPDATE public.agent_automation_jobs SET state=new_state,enabled=(new_state='enabled'),
    next_run_at=CASE WHEN new_state='enabled' AND trigger_type='schedule' THEN p_next_run_at ELSE next_run_at END,
    version=version+1,updated_at=pg_catalog.now() WHERE organization_id=p_organization_id AND id=p_job_id RETURNING * INTO saved;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
   VALUES(p_organization_id,p_job_id,p_actor_id,CASE p_operation WHEN 'enable' THEN 'job_enabled' WHEN 'resume' THEN 'job_resumed'
      WHEN 'pause' THEN 'job_paused' WHEN 'disable' THEN 'job_disabled' ELSE 'job_suspended' END,
       saved.version,p_idempotency_key,pg_catalog.jsonb_build_object('from',old_state,'to',new_state,'request',request_payload));
  RETURN saved;
END; $function$;

CREATE FUNCTION public.set_agent_automation_global_state(
  p_actor_id uuid,p_engine_enabled boolean,p_emergency_stopped boolean,p_stop_reason text
) RETURNS public.agent_automation_global_state LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE saved public.agent_automation_global_state;
BEGIN
  IF p_actor_id IS NULL OR p_engine_enabled IS NULL OR p_emergency_stopped IS NULL
     OR p_stop_reason IS NOT NULL AND length(p_stop_reason)>500 THEN RAISE EXCEPTION 'invalid_global_automation_state' USING ERRCODE='22023'; END IF;
  UPDATE public.agent_automation_global_state SET engine_enabled=p_engine_enabled,emergency_stopped=p_emergency_stopped,
    stop_reason=CASE WHEN p_emergency_stopped THEN COALESCE(NULLIF(pg_catalog.btrim(p_stop_reason),''),'Emergency stop requested.') ELSE NULL END,
    version=version+1,updated_by=p_actor_id,updated_at=pg_catalog.now() WHERE singleton RETURNING * INTO saved;
  IF NOT FOUND THEN RAISE EXCEPTION 'global_automation_state_missing' USING ERRCODE='55000'; END IF;
  INSERT INTO public.agent_automation_global_history(actor_id,version,engine_enabled,emergency_stopped,reason)
    VALUES(p_actor_id,saved.version,p_engine_enabled,p_emergency_stopped,saved.stop_reason);
  RETURN saved;
END; $function$;

CREATE FUNCTION public.emit_agent_automation_event(
  p_organization_id uuid,p_actor_id uuid,p_event_type text,p_record_reference text,p_idempotency_key text
) RETURNS public.agent_automation_events LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE saved public.agent_automation_events; prior public.agent_automation_events;
BEGIN
  IF p_event_type NOT IN ('opportunity.qualified','opportunity.assigned','communication.reply_recorded','follow_up.due','proposal.review_requested','deal.updated','workflow.completed')
     OR p_record_reference IS NULL OR length(pg_catalog.btrim(p_record_reference)) NOT BETWEEN 1 AND 200
     OR p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid_agent_automation_event' USING ERRCODE='22023'; END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active'
   FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  INSERT INTO public.agent_automation_events(organization_id,event_type,record_reference,actor_id,idempotency_key)
   VALUES(p_organization_id,p_event_type,p_record_reference,p_actor_id,p_idempotency_key)
   ON CONFLICT(organization_id,idempotency_key) DO NOTHING RETURNING * INTO saved;
  IF FOUND THEN RETURN saved; END IF;
  SELECT * INTO prior FROM public.agent_automation_events WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF prior.event_type<>p_event_type OR prior.record_reference<>p_record_reference OR prior.actor_id<>p_actor_id THEN
    RAISE EXCEPTION 'automation_event_idempotency_conflict' USING ERRCODE='23505'; END IF;
  RETURN prior;
END; $function$;

CREATE FUNCTION public.enqueue_due_agent_automation_job(
  p_organization_id uuid,p_job_id uuid,p_now timestamptz,p_next_run_at timestamptz
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE state_row public.agent_automation_global_state; org_row public.agent_automation_organization_settings;
        job_row public.agent_automation_jobs; saved public.agent_automation_job_runs; occurrence timestamptz; run_key text;
        local_day timestamptz; run_count integer;
BEGIN
  IF p_now IS NULL OR p_now>pg_catalog.clock_timestamp()+interval '1 minute' OR p_next_run_at IS NULL OR p_next_run_at<=p_now THEN
    RAISE EXCEPTION 'invalid_automation_run_time' USING ERRCODE='22023'; END IF;
  SELECT * INTO state_row FROM public.agent_automation_global_state WHERE singleton FOR SHARE;
  IF NOT FOUND OR NOT state_row.engine_enabled OR state_row.emergency_stopped THEN RETURN NULL; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=p_job_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND OR job_row.trigger_type<>'schedule' OR job_row.state<>'enabled' OR NOT job_row.enabled OR job_row.next_run_at IS NULL OR job_row.next_run_at>p_now THEN RETURN NULL; END IF;
  SELECT * INTO org_row FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id FOR SHARE;
  IF NOT FOUND OR NOT org_row.enabled OR org_row.paused OR org_row.emergency_stopped OR org_row.daily_execution_budget=0 THEN RETURN NULL; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
      WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=job_row.created_by AND m.status='active' AND m.role='admin')
     OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
      AND m.user_id=job_row.delegated_user_id AND m.status='active') THEN
    UPDATE public.agent_automation_jobs SET state='suspended',enabled=false,version=version+1,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=p_job_id;
    RETURN NULL;
  END IF;
  occurrence:=job_row.next_run_at;
  local_day:=pg_catalog.date_trunc('day',p_now AT TIME ZONE org_row.timezone_name) AT TIME ZONE org_row.timezone_name;
  SELECT count(*) INTO run_count FROM public.agent_automation_job_runs r WHERE r.organization_id=p_organization_id
    AND r.created_at>=local_day AND r.created_at<local_day+interval '1 day';
  UPDATE public.agent_automation_jobs SET next_run_at=p_next_run_at,updated_at=pg_catalog.now() WHERE organization_id=p_organization_id AND id=p_job_id;
  IF run_count>=org_row.daily_execution_budget OR run_count>=job_row.max_runs_per_day THEN RETURN NULL; END IF;
  run_key:='schedule:'||p_job_id::text||':'||pg_catalog.to_char(occurrence AT TIME ZONE 'UTC','YYYYMMDDHH24MISSUS');
  INSERT INTO public.agent_automation_job_runs(organization_id,job_id,scheduled_for,idempotency_key,status)
    VALUES(p_organization_id,p_job_id,occurrence,run_key,'queued') ON CONFLICT DO NOTHING RETURNING * INTO saved;
  IF FOUND THEN
    INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
      VALUES(p_organization_id,p_job_id,job_row.created_by,'run_queued',job_row.version,'run-queued:'||saved.id::text,
        pg_catalog.jsonb_build_object('run_id',saved.id,'scheduled_for',occurrence));
    RETURN saved;
  END IF;
  SELECT * INTO saved FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND job_id=p_job_id AND scheduled_for=occurrence;
  RETURN saved;
END; $function$;

CREATE FUNCTION public.enqueue_manual_agent_automation_job(
  p_organization_id uuid,p_actor_id uuid,p_job_id uuid,p_idempotency_key text
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE global_row public.agent_automation_global_state; settings_row public.agent_automation_organization_settings;
        job_row public.agent_automation_jobs; saved public.agent_automation_job_runs; prior public.agent_automation_job_runs;
BEGIN
  IF p_idempotency_key IS NULL OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid_manual_automation_key' USING ERRCODE='22023'; END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
    WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
    FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO prior FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND job_id=p_job_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN RETURN prior; END IF;
  SELECT * INTO global_row FROM public.agent_automation_global_state WHERE singleton FOR SHARE;
  SELECT * INTO settings_row FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id FOR SHARE;
  SELECT * INTO job_row FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=p_job_id FOR SHARE;
  IF NOT FOUND OR job_row.created_by<>p_actor_id OR NOT job_row.enabled OR job_row.state<>'enabled'
     OR NOT global_row.engine_enabled OR global_row.emergency_stopped
     OR NOT settings_row.enabled OR settings_row.paused OR settings_row.emergency_stopped
     OR settings_row.daily_execution_budget=0 THEN
    RAISE EXCEPTION 'automation_manual_run_gated' USING ERRCODE='42501'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id
    AND m.user_id=job_row.delegated_user_id AND m.status='active') THEN
    RAISE EXCEPTION 'automation_mandate_revoked' USING ERRCODE='42501'; END IF;
  INSERT INTO public.agent_automation_job_runs(organization_id,job_id,scheduled_for,idempotency_key,status)
    VALUES(p_organization_id,p_job_id,pg_catalog.now(),p_idempotency_key,'queued') RETURNING * INTO saved;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
    VALUES(p_organization_id,p_job_id,p_actor_id,'run_queued',job_row.version,'manual-run:'||saved.id::text,
      pg_catalog.jsonb_build_object('run_id',saved.id,'manual',true));
  RETURN saved;
END; $function$;

CREATE FUNCTION public.materialize_agent_automation_event(p_event_id uuid,p_limit integer DEFAULT 50)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE event_row public.agent_automation_events; state_row public.agent_automation_global_state; org_row public.agent_automation_organization_settings;
        job_row public.agent_automation_jobs; made integer:=0; run_key text; created_run_id uuid;
BEGIN
  IF p_limit NOT BETWEEN 1 AND 100 THEN RAISE EXCEPTION 'invalid_automation_event_limit' USING ERRCODE='22023'; END IF;
  SELECT * INTO state_row FROM public.agent_automation_global_state WHERE singleton FOR SHARE;
  IF NOT FOUND OR NOT state_row.engine_enabled OR state_row.emergency_stopped THEN RETURN 0; END IF;
  SELECT * INTO event_row FROM public.agent_automation_events WHERE id=p_event_id AND status='pending' FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN RETURN 0; END IF;
  SELECT * INTO org_row FROM public.agent_automation_organization_settings WHERE organization_id=event_row.organization_id FOR SHARE;
  IF NOT FOUND OR NOT org_row.enabled OR org_row.paused OR org_row.emergency_stopped THEN
    UPDATE public.agent_automation_events SET status='ignored' WHERE id=p_event_id; RETURN 0; END IF;
  FOR job_row IN SELECT * FROM public.agent_automation_jobs j WHERE j.organization_id=event_row.organization_id
     AND j.trigger_type='event' AND j.event_type=event_row.event_type AND j.state='enabled' AND j.enabled
     ORDER BY j.created_at LIMIT p_limit FOR UPDATE SKIP LOCKED
  LOOP
    IF EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
      WHERE o.id=job_row.organization_id AND o.status='active' AND m.user_id=job_row.created_by AND m.status='active' AND m.role='admin')
       AND EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=job_row.organization_id
         AND m.user_id=job_row.delegated_user_id AND m.status='active') THEN
      run_key:='event:'||event_row.id::text||':'||job_row.id::text;
      INSERT INTO public.agent_automation_job_runs(organization_id,job_id,source_event_id,idempotency_key,status)
       VALUES(job_row.organization_id,job_row.id,event_row.id,run_key,'queued') ON CONFLICT DO NOTHING RETURNING id INTO created_run_id;
      IF FOUND THEN
        made:=made+1;
        INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
          VALUES(job_row.organization_id,job_row.id,event_row.actor_id,'run_queued',job_row.version,
            'run-queued:'||created_run_id::text,pg_catalog.jsonb_build_object('run_id',created_run_id,'event_id',event_row.id));
      END IF;
    ELSE
      UPDATE public.agent_automation_jobs SET state='suspended',enabled=false,version=version+1,updated_at=pg_catalog.now()
       WHERE organization_id=job_row.organization_id AND id=job_row.id;
    END IF;
  END LOOP;
  UPDATE public.agent_automation_events SET status='materialized' WHERE id=p_event_id;
  RETURN made;
END; $function$;

CREATE FUNCTION public.claim_agent_automation_run(p_organization_id uuid,p_run_id uuid,p_lease_token uuid,p_lease_seconds integer DEFAULT 60)
RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE state_row public.agent_automation_global_state; org_row public.agent_automation_organization_settings;
        run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs; org_status text;
        ready_approval boolean:=false; running_count integer; daily_count integer; local_day timestamptz;
BEGIN
  IF p_lease_token IS NULL OR p_lease_seconds NOT BETWEEN 5 AND 300 THEN RAISE EXCEPTION 'invalid_automation_lease' USING ERRCODE='22023'; END IF;
  SELECT * INTO state_row FROM public.agent_automation_global_state WHERE singleton FOR SHARE;
  IF NOT FOUND OR NOT state_row.engine_enabled OR state_row.emergency_stopped THEN RAISE EXCEPTION 'automation_global_gate_closed' USING ERRCODE='42501'; END IF;
  SELECT * INTO org_row FROM public.agent_automation_organization_settings WHERE organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR NOT org_row.enabled OR org_row.paused OR org_row.emergency_stopped OR org_row.daily_execution_budget=0 THEN
    RAISE EXCEPTION 'automation_organization_gate_closed' USING ERRCODE='42501'; END IF;
  SELECT * INTO run_row FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN RAISE EXCEPTION 'automation_run_not_found' USING ERRCODE='P0002'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  IF NOT FOUND OR NOT job_row.enabled OR job_row.state<>'enabled' THEN RAISE EXCEPTION 'automation_job_disabled' USING ERRCODE='42501'; END IF;
  SELECT o.status INTO org_status FROM public.organizations o WHERE o.id=p_organization_id FOR SHARE;
  IF org_status<>'active'
     OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=job_row.created_by AND m.status='active' AND m.role='admin')
     OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=job_row.delegated_user_id AND m.status='active') THEN
    UPDATE public.agent_automation_jobs SET state='suspended',enabled=false,version=version+1,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=job_row.id;
    RAISE EXCEPTION 'automation_mandate_revoked' USING ERRCODE='42501';
  END IF;
  IF run_row.status='awaiting_approval' AND run_row.workflow_id IS NOT NULL THEN
    SELECT EXISTS(SELECT 1 FROM public.agent_workflow_steps s
      JOIN LATERAL pg_catalog.unnest(s.action_execution_ids) x(execution_id) ON true
      JOIN public.agent_action_executions e ON e.organization_id=s.organization_id AND e.id=x.execution_id
      WHERE s.organization_id=p_organization_id AND s.workflow_id=run_row.workflow_id
        AND s.status='awaiting_approval' AND e.status='queued') INTO ready_approval;
  END IF;
  IF run_row.status NOT IN ('queued','paused','running') AND NOT (run_row.status='awaiting_approval' AND ready_approval) THEN
    RAISE EXCEPTION 'automation_run_not_claimable' USING ERRCODE='40001'; END IF;
  IF run_row.status='running' AND run_row.lease_expires_at>pg_catalog.clock_timestamp() THEN
    RAISE EXCEPTION 'automation_run_already_claimed' USING ERRCODE='40001'; END IF;
  IF run_row.status='queued' AND run_row.attempt_count>job_row.retry_limit THEN
    RAISE EXCEPTION 'automation_retry_limit_reached' USING ERRCODE='40001'; END IF;
  local_day:=pg_catalog.date_trunc('day',pg_catalog.now() AT TIME ZONE org_row.timezone_name) AT TIME ZONE org_row.timezone_name;
  SELECT count(*) INTO daily_count FROM public.agent_automation_job_runs r
    WHERE r.organization_id=p_organization_id AND r.created_at>=local_day
      AND r.created_at<local_day+interval '1 day' AND r.status<>'cancelled';
  IF daily_count>org_row.daily_execution_budget OR daily_count>job_row.max_runs_per_day THEN
    RAISE EXCEPTION 'automation_daily_budget_exceeded' USING ERRCODE='42501'; END IF;
  IF run_row.status='queued' AND run_row.next_attempt_at>pg_catalog.clock_timestamp() THEN
    RAISE EXCEPTION 'automation_retry_backoff_active' USING ERRCODE='40001'; END IF;
  SELECT count(*) INTO running_count FROM public.agent_automation_job_runs r WHERE r.organization_id=p_organization_id
    AND r.status='running' AND r.lease_expires_at>pg_catalog.clock_timestamp() AND r.id<>run_row.id;
  IF running_count>=org_row.max_concurrent_runs THEN RAISE EXCEPTION 'automation_concurrency_limit' USING ERRCODE='40001'; END IF;
  UPDATE public.agent_automation_job_runs SET status='running',attempt_count=attempt_count+1,lease_token=p_lease_token,
    lease_expires_at=pg_catalog.clock_timestamp()+pg_catalog.make_interval(secs=>p_lease_seconds),
    started_at=COALESCE(started_at,pg_catalog.now()),updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_run_id RETURNING * INTO run_row;
  UPDATE public.agent_automation_jobs SET last_run_at=pg_catalog.now(),last_run_status='running',updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=job_row.id;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
    VALUES(p_organization_id,job_row.id,job_row.created_by,'run_claimed',job_row.version,
      'run-claim:'||run_row.id::text||':'||run_row.attempt_count,
      pg_catalog.jsonb_build_object('run_id',run_row.id,'attempt',run_row.attempt_count,'lease_expires_at',run_row.lease_expires_at));
  RETURN run_row;
END; $function$;

CREATE FUNCTION public.agent_automation_run_authorized(p_organization_id uuid,p_run_id uuid,p_lease_token uuid)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path='' AS $function$
  SELECT EXISTS(SELECT 1 FROM public.agent_automation_job_runs r
    JOIN public.agent_automation_jobs j ON j.organization_id=r.organization_id AND j.id=r.job_id
    JOIN public.agent_automation_organization_settings s ON s.organization_id=r.organization_id
    JOIN public.agent_automation_global_state g ON g.singleton
    JOIN public.organizations o ON o.id=r.organization_id
    JOIN public.organization_memberships creator ON creator.organization_id=r.organization_id AND creator.user_id=j.created_by
    JOIN public.organization_memberships delegate ON delegate.organization_id=r.organization_id AND delegate.user_id=j.delegated_user_id
    WHERE r.organization_id=p_organization_id AND r.id=p_run_id AND r.status='running' AND r.lease_token=p_lease_token
      AND r.lease_expires_at>pg_catalog.clock_timestamp() AND j.enabled AND j.state='enabled'
      AND s.enabled AND NOT s.paused AND NOT s.emergency_stopped AND g.engine_enabled AND NOT g.emergency_stopped
      AND o.status='active' AND creator.status='active' AND creator.role='admin' AND delegate.status='active')
$function$;

CREATE FUNCTION public.link_agent_automation_workflow(
  p_organization_id uuid,p_run_id uuid,p_lease_token uuid,p_workflow_id uuid
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs;
BEGIN
  SELECT * INTO run_row FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE;
  IF NOT FOUND OR run_row.status<>'running' OR run_row.lease_token<>p_lease_token THEN
    RAISE EXCEPTION 'automation_run_lease_mismatch' USING ERRCODE='40001'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  IF NOT EXISTS(SELECT 1 FROM public.agent_workflows w WHERE w.organization_id=p_organization_id AND w.id=p_workflow_id
     AND w.created_by=job_row.delegated_user_id AND w.status IN ('queued','running','paused','awaiting_approval')) THEN
    RAISE EXCEPTION 'automation_workflow_mismatch' USING ERRCODE='42501'; END IF;
  IF run_row.workflow_id IS NOT NULL AND run_row.workflow_id<>p_workflow_id THEN
    RAISE EXCEPTION 'automation_workflow_already_linked' USING ERRCODE='23505'; END IF;
  UPDATE public.agent_automation_job_runs SET workflow_id=p_workflow_id,updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_run_id RETURNING * INTO run_row;
  RETURN run_row;
END; $function$;

CREATE FUNCTION public.cancel_agent_automation_run(
  p_organization_id uuid,p_actor_id uuid,p_run_id uuid,p_expected_status text,p_idempotency_key text
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs; prior public.agent_automation_history;
BEGIN
  IF p_expected_status NOT IN ('queued','paused','awaiting_approval') OR p_idempotency_key IS NULL
     OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid_automation_cancel_request' USING ERRCODE='22023'; END IF;
  PERFORM 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
    WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active' AND m.role='admin'
    FOR SHARE OF o,m;
  IF NOT FOUND THEN RAISE EXCEPTION 'active_admin_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO prior FROM public.agent_automation_history WHERE organization_id=p_organization_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF prior.detail->'run_id' IS DISTINCT FROM pg_catalog.to_jsonb(p_run_id) THEN RAISE EXCEPTION 'automation_idempotency_conflict' USING ERRCODE='23505'; END IF;
    SELECT * INTO run_row FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND id=p_run_id;
    RETURN run_row;
  END IF;
  SELECT * INTO run_row FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE;
  IF NOT FOUND OR run_row.status<>p_expected_status THEN RAISE EXCEPTION 'automation_run_state_conflict' USING ERRCODE='40001'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  IF job_row.created_by<>p_actor_id THEN RAISE EXCEPTION 'automation_job_owner_required' USING ERRCODE='42501'; END IF;
  UPDATE public.agent_automation_job_runs SET status='cancelled',completed_at=pg_catalog.now(),updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND id=p_run_id RETURNING * INTO run_row;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
    VALUES(p_organization_id,job_row.id,p_actor_id,'run_cancelled',job_row.version,p_idempotency_key,
      pg_catalog.jsonb_build_object('run_id',p_run_id,'status',p_expected_status));
  RETURN run_row;
END; $function$;

CREATE FUNCTION public.finish_agent_automation_run(
  p_organization_id uuid,p_run_id uuid,p_lease_token uuid,p_status text,p_workflow_id uuid,p_result_summary jsonb,p_error_code text
) RETURNS public.agent_automation_job_runs LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE run_row public.agent_automation_job_runs; job_row public.agent_automation_jobs; next_failures integer; final_status text; stored_status text;
BEGIN
  IF p_status NOT IN ('paused','awaiting_approval','completed','partially_completed','failed','cancelled')
     OR p_result_summary IS NOT NULL AND (pg_catalog.jsonb_typeof(p_result_summary)<>'object' OR pg_catalog.octet_length(p_result_summary::text)>8192)
     OR p_error_code IS NOT NULL AND p_error_code !~ '^[a-z][a-z0-9_]{1,79}$' THEN
    RAISE EXCEPTION 'invalid_automation_run_result' USING ERRCODE='22023'; END IF;
  SELECT * INTO run_row FROM public.agent_automation_job_runs WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE;
  IF NOT FOUND OR run_row.status<>'running' OR run_row.lease_token<>p_lease_token THEN RAISE EXCEPTION 'automation_run_lease_mismatch' USING ERRCODE='40001'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs WHERE organization_id=p_organization_id AND id=run_row.job_id FOR UPDATE;
  final_status:=p_status;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships c ON c.organization_id=o.id
       JOIN public.organization_memberships d ON d.organization_id=o.id
       WHERE o.id=p_organization_id AND o.status='active' AND c.user_id=job_row.created_by AND c.status='active' AND c.role='admin'
         AND d.user_id=job_row.delegated_user_id AND d.status='active') THEN
    final_status:='cancelled'; p_error_code:='automation_mandate_revoked';
  END IF;
  stored_status:=CASE WHEN final_status='failed' AND p_workflow_id IS NULL
    AND run_row.attempt_count<=job_row.retry_limit THEN 'queued' ELSE final_status END;
  UPDATE public.agent_automation_job_runs SET status=stored_status,workflow_id=COALESCE(p_workflow_id,workflow_id),
    result_summary=p_result_summary,error_code=p_error_code,lease_token=NULL,lease_expires_at=NULL,
    next_attempt_at=CASE WHEN stored_status='queued' THEN pg_catalog.now()+pg_catalog.make_interval(secs=>LEAST(300,5*(2^LEAST(run_row.attempt_count,6))::integer)) ELSE next_attempt_at END,
    completed_at=CASE WHEN stored_status IN ('completed','partially_completed','failed','cancelled') THEN pg_catalog.now() ELSE NULL END,
    updated_at=pg_catalog.now() WHERE organization_id=p_organization_id AND id=p_run_id RETURNING * INTO run_row;
  IF stored_status IN ('failed','partially_completed') THEN
    next_failures:=job_row.consecutive_failures+1;
    UPDATE public.agent_automation_jobs SET consecutive_failures=next_failures,
      enabled=CASE WHEN next_failures>=max_consecutive_failures THEN false ELSE enabled END,
      state=CASE WHEN next_failures>=max_consecutive_failures THEN 'suspended' ELSE state END,
      last_run_status=final_status,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=job_row.id;
  ELSIF final_status='completed' THEN
    UPDATE public.agent_automation_jobs SET consecutive_failures=0,last_run_status=final_status,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=job_row.id;
  ELSE
    UPDATE public.agent_automation_jobs SET last_run_status=final_status,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND id=job_row.id;
  END IF;
  INSERT INTO public.agent_automation_history(organization_id,job_id,actor_id,event_type,version,idempotency_key,detail)
    VALUES(p_organization_id,job_row.id,job_row.created_by,
      CASE stored_status WHEN 'completed' THEN 'run_completed' WHEN 'cancelled' THEN 'run_cancelled' WHEN 'paused' THEN 'run_paused' ELSE 'run_failed' END,
      job_row.version,'run-finish:'||p_run_id::text||':'||stored_status||':'||run_row.attempt_count,
      pg_catalog.jsonb_build_object('run_id',p_run_id,'status',stored_status,'retrying',stored_status='queued','error_code',p_error_code));
  RETURN run_row;
END; $function$;

REVOKE ALL ON FUNCTION public.save_agent_automation_organization_settings(uuid,uuid,integer,boolean,boolean,boolean,integer,integer,integer,text,jsonb,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.save_agent_automation_organization_settings(uuid,uuid,integer,boolean,boolean,boolean,integer,integer,integer,text,jsonb,text) TO service_role;
REVOKE ALL ON FUNCTION public.save_agent_automation_job(uuid,uuid,integer,uuid,text,text,text,text,text,jsonb,text,text,uuid,boolean,timestamptz,integer,integer,integer,integer,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.save_agent_automation_job(uuid,uuid,integer,uuid,text,text,text,text,text,jsonb,text,text,uuid,boolean,timestamptz,integer,integer,integer,integer,text) TO service_role;
REVOKE ALL ON FUNCTION public.set_agent_automation_job_state(uuid,uuid,uuid,integer,text,timestamptz,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.set_agent_automation_job_state(uuid,uuid,uuid,integer,text,timestamptz,text) TO service_role;
REVOKE ALL ON FUNCTION public.set_agent_automation_global_state(uuid,boolean,boolean,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.set_agent_automation_global_state(uuid,boolean,boolean,text) TO service_role;
REVOKE ALL ON FUNCTION public.emit_agent_automation_event(uuid,uuid,text,text,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.emit_agent_automation_event(uuid,uuid,text,text,text) TO service_role;
REVOKE ALL ON FUNCTION public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.enqueue_due_agent_automation_job(uuid,uuid,timestamptz,timestamptz) TO service_role;
REVOKE ALL ON FUNCTION public.enqueue_manual_agent_automation_job(uuid,uuid,uuid,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.enqueue_manual_agent_automation_job(uuid,uuid,uuid,text) TO service_role;
REVOKE ALL ON FUNCTION public.materialize_agent_automation_event(uuid,integer) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.materialize_agent_automation_event(uuid,integer) TO service_role;
REVOKE ALL ON FUNCTION public.claim_agent_automation_run(uuid,uuid,uuid,integer) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.claim_agent_automation_run(uuid,uuid,uuid,integer) TO service_role;
REVOKE ALL ON FUNCTION public.agent_automation_run_authorized(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.agent_automation_run_authorized(uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.link_agent_automation_workflow(uuid,uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.link_agent_automation_workflow(uuid,uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.cancel_agent_automation_run(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.cancel_agent_automation_run(uuid,uuid,uuid,text,text) TO service_role;
REVOKE ALL ON FUNCTION public.finish_agent_automation_run(uuid,uuid,uuid,text,uuid,jsonb,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.finish_agent_automation_run(uuid,uuid,uuid,text,uuid,jsonb,text) TO service_role;

DO $postflight$
DECLARE rel record; fn record;
BEGIN
  IF (SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relname=ANY(ARRAY['agent_automation_global_state','agent_automation_global_history','agent_automation_organization_settings','agent_automation_jobs','agent_automation_events','agent_automation_job_runs','agent_automation_history']))<>7 THEN
    RAISE EXCEPTION 'agent automation table postcondition failed'; END IF;
  FOR rel IN SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relname=ANY(ARRAY['agent_automation_global_state','agent_automation_global_history','agent_automation_organization_settings','agent_automation_jobs','agent_automation_events','agent_automation_job_runs','agent_automation_history'])
  LOOP
    IF NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity OR has_table_privilege('anon','public.'||rel.relname,'SELECT')
       OR has_table_privilege('authenticated','public.'||rel.relname,'SELECT') OR has_table_privilege('service_role','public.'||rel.relname,'INSERT')
       OR has_table_privilege('service_role','public.'||rel.relname,'UPDATE') OR has_table_privilege('service_role','public.'||rel.relname,'DELETE') THEN
      RAISE EXCEPTION 'agent automation table privilege/RLS postcondition failed: %',rel.relname; END IF;
  END LOOP;
  FOR fn IN SELECT p.oid,p.proname,p.prosecdef,p.proconfig,pg_catalog.pg_get_function_identity_arguments(p.oid) args FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname='public' AND p.proname LIKE '%agent_automation%'
  LOOP
    IF NOT (fn.proname IN ('agent_automation_run_authorized') OR fn.proname IN ('save_agent_automation_organization_settings','save_agent_automation_job','set_agent_automation_job_state','set_agent_automation_global_state','emit_agent_automation_event','enqueue_due_agent_automation_job','enqueue_manual_agent_automation_job','materialize_agent_automation_event','claim_agent_automation_run','link_agent_automation_workflow','finish_agent_automation_run','cancel_agent_automation_run'))
      THEN CONTINUE; END IF;
    IF NOT fn.prosecdef OR fn.proconfig IS NULL OR NOT ('search_path=""'=ANY(fn.proconfig))
       OR has_function_privilege('anon',fn.oid,'EXECUTE') OR has_function_privilege('authenticated',fn.oid,'EXECUTE') THEN
      RAISE EXCEPTION 'agent automation function security postcondition failed: %',fn.proname; END IF;
  END LOOP;
END; $postflight$;
COMMIT;
