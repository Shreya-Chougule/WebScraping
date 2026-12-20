-- Batch F: durable, bounded agent workflows layered over the action ledger.
-- Local candidate only. Do not apply to hosted Supabase without separate approval.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.agent_action_executions') IS NULL
     OR to_regclass('public.agent_action_execution_events') IS NULL
     OR to_regclass('public.organizations') IS NULL
     OR to_regclass('public.organization_memberships') IS NULL THEN
    RAISE EXCEPTION 'Agent workflow migration dependencies are missing';
  END IF;
  IF to_regclass('public.agent_workflows') IS NOT NULL
     OR to_regclass('public.agent_workflow_steps') IS NOT NULL
     OR to_regclass('public.agent_workflow_events') IS NOT NULL THEN
    RAISE EXCEPTION 'Agent workflow objects already exist; reconcile before applying';
  END IF;
END;
$preflight$;

CREATE TABLE public.agent_workflows (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
  requester_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  template_id text NOT NULL CHECK (template_id ~ '^[a-z][a-z0-9_.-]{1,79}$'),
  title text NOT NULL CHECK (length(pg_catalog.btrim(title)) BETWEEN 1 AND 200),
  request_text text NOT NULL CHECK (length(pg_catalog.btrim(request_text)) BETWEEN 1 AND 4000),
  plan_hash text NOT NULL CHECK (plan_hash ~ '^[0-9a-f]{64}$'),
  idempotency_key text NOT NULL CHECK (length(pg_catalog.btrim(idempotency_key)) BETWEEN 8 AND 200),
  status text NOT NULL CHECK (status IN ('draft','awaiting_approval','queued','running','paused','completed','partially_completed','failed','cancelled')),
  cancel_requested boolean NOT NULL DEFAULT false,
  pause_requested boolean NOT NULL DEFAULT false,
  lease_token uuid,
  lease_expires_at timestamptz,
  max_iterations integer NOT NULL DEFAULT 5 CHECK (max_iterations BETWEEN 1 AND 5),
  max_duration_seconds integer NOT NULL DEFAULT 30 CHECK (max_duration_seconds BETWEEN 1 AND 30),
  version integer NOT NULL DEFAULT 1 CHECK (version > 0),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  completed_at timestamptz,
  UNIQUE (organization_id, requester_user_id, idempotency_key),
  UNIQUE (organization_id, id),
  CHECK ((status='running') = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)),
  CHECK ((status IN ('completed','partially_completed','failed','cancelled')) = (completed_at IS NOT NULL))
);

CREATE TABLE public.agent_workflow_steps (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  workflow_id uuid NOT NULL,
  step_key text NOT NULL CHECK (step_key ~ '^[a-z][a-z0-9_-]{0,59}$'),
  ordinal smallint NOT NULL CHECK (ordinal BETWEEN 1 AND 12),
  action_id text NOT NULL CHECK (action_id ~ '^[a-z][a-z0-9]*(?:[._][a-z0-9]+)+$'),
  arguments jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(arguments)='object' AND pg_catalog.octet_length(arguments::text)<=32768),
  depends_on text[] NOT NULL DEFAULT ARRAY[]::text[] CHECK (cardinality(depends_on)<=12),
  input_bindings jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(input_bindings)='object' AND pg_catalog.octet_length(input_bindings::text)<=4096),
  each_binding jsonb CHECK (each_binding IS NULL OR (pg_catalog.jsonb_typeof(each_binding)='object' AND pg_catalog.octet_length(each_binding::text)<=2048)),
  condition jsonb CHECK (condition IS NULL OR (pg_catalog.jsonb_typeof(condition)='object' AND pg_catalog.octet_length(condition::text)<=2048)),
  status text NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','queued','running','awaiting_approval','completed','failed','skipped','cancelled')),
  action_execution_ids uuid[] NOT NULL DEFAULT ARRAY[]::uuid[] CHECK (cardinality(action_execution_ids)<=5),
  iteration_cursor smallint NOT NULL DEFAULT 0 CHECK (iteration_cursor BETWEEN 0 AND 5),
  iteration_results jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (pg_catalog.jsonb_typeof(iteration_results)='array' AND pg_catalog.octet_length(iteration_results::text)<=65536),
  result jsonb CHECK (result IS NULL OR (pg_catalog.jsonb_typeof(result)='object' AND pg_catalog.octet_length(result::text)<=65536)),
  error_code text CHECK (error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_]{1,79}$'),
  error_message text CHECK (error_message IS NULL OR length(error_message)<=500),
  version integer NOT NULL DEFAULT 1 CHECK (version>0),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  FOREIGN KEY (organization_id,workflow_id) REFERENCES public.agent_workflows(organization_id,id) ON DELETE RESTRICT,
  UNIQUE (organization_id,workflow_id,step_key),
  UNIQUE (organization_id,workflow_id,ordinal),
  UNIQUE (organization_id,workflow_id,id)
);

CREATE TABLE public.agent_workflow_events (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  workflow_id uuid NOT NULL,
  step_id uuid,
  actor_user_id uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
  event_type text NOT NULL CHECK (event_type IN ('created','queued','claimed','step_started','step_waiting_approval','step_completed','step_failed','step_skipped','paused','resumed','cancel_requested','cancelled','completed','partially_completed','failed','recovered')),
  from_status text,
  to_status text NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(detail)='object' AND pg_catalog.octet_length(detail::text)<=8192),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  FOREIGN KEY (organization_id,workflow_id) REFERENCES public.agent_workflows(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,workflow_id,step_id) REFERENCES public.agent_workflow_steps(organization_id,workflow_id,id) ON DELETE RESTRICT
);

CREATE INDEX agent_workflows_org_requester_created_idx ON public.agent_workflows(organization_id,requester_user_id,created_at DESC);
CREATE INDEX agent_workflows_org_status_updated_idx ON public.agent_workflows(organization_id,status,updated_at DESC);
CREATE INDEX agent_workflow_steps_workflow_order_idx ON public.agent_workflow_steps(organization_id,workflow_id,ordinal);
CREATE INDEX agent_workflow_events_workflow_created_idx ON public.agent_workflow_events(organization_id,workflow_id,created_at);

ALTER TABLE public.agent_workflows ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_workflows FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_workflow_steps ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_workflow_steps FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_workflow_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_workflow_events FORCE ROW LEVEL SECURITY;
CREATE POLICY agent_workflows_deny_direct ON public.agent_workflows AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_workflow_steps_deny_direct ON public.agent_workflow_steps AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_workflow_events_deny_direct ON public.agent_workflow_events AS RESTRICTIVE FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_workflows_service_read ON public.agent_workflows AS PERMISSIVE FOR SELECT TO service_role USING(true);
CREATE POLICY agent_workflow_steps_service_read ON public.agent_workflow_steps AS PERMISSIVE FOR SELECT TO service_role USING(true);
CREATE POLICY agent_workflow_events_service_read ON public.agent_workflow_events AS PERMISSIVE FOR SELECT TO service_role USING(true);
REVOKE ALL ON public.agent_workflows,public.agent_workflow_steps,public.agent_workflow_events FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT ON public.agent_workflows,public.agent_workflow_steps,public.agent_workflow_events TO service_role;

CREATE FUNCTION public.create_agent_workflow(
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
     OR p_max_duration_seconds NOT BETWEEN 1 AND 30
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

CREATE FUNCTION public.claim_agent_workflow(p_organization_id uuid,p_actor_id uuid,p_workflow_id uuid,p_lease_token uuid,p_lease_seconds integer DEFAULT 90)
RETURNS public.agent_workflows LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_workflow public.agent_workflows; old_status text;
BEGIN
  IF p_lease_token IS NULL OR p_lease_seconds NOT BETWEEN 5 AND 300 THEN RAISE EXCEPTION 'invalid_agent_workflow_lease' USING ERRCODE='22023'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
       WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO row_workflow FROM public.agent_workflows WHERE organization_id=p_organization_id AND id=p_workflow_id FOR UPDATE;
  IF NOT FOUND OR row_workflow.requester_user_id<>p_actor_id THEN RAISE EXCEPTION 'workflow_not_found' USING ERRCODE='P0002'; END IF;
  old_status:=row_workflow.status;
  IF old_status='running' AND row_workflow.lease_expires_at>pg_catalog.clock_timestamp() THEN RAISE EXCEPTION 'workflow_already_claimed' USING ERRCODE='40001'; END IF;
  IF old_status NOT IN ('queued','paused','running','awaiting_approval') OR row_workflow.cancel_requested THEN RAISE EXCEPTION 'workflow_not_runnable' USING ERRCODE='40001'; END IF;
  UPDATE public.agent_workflows SET status='running',lease_token=p_lease_token,
    lease_expires_at=pg_catalog.clock_timestamp()+pg_catalog.make_interval(secs=>p_lease_seconds),
    pause_requested=CASE WHEN old_status='paused' THEN false ELSE pause_requested END,
    version=version+1,updated_at=pg_catalog.now() WHERE id=p_workflow_id RETURNING * INTO row_workflow;
  INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,from_status,to_status)
    VALUES(p_organization_id,p_workflow_id,p_actor_id,CASE WHEN old_status='running' THEN 'recovered' WHEN old_status='paused' THEN 'resumed' ELSE 'claimed' END,old_status,'running');
  RETURN row_workflow;
END;
$function$;

CREATE FUNCTION public.update_agent_workflow_step(
  p_organization_id uuid,p_actor_id uuid,p_workflow_id uuid,p_lease_token uuid,p_step_key text,
  p_expected_version integer,p_status text,p_action_execution_id uuid,p_iteration_cursor integer,
  p_iteration_results jsonb,p_result jsonb,p_error_code text,p_error_message text
) RETURNS public.agent_workflow_steps LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_workflow public.agent_workflows; row_step public.agent_workflow_steps; old_status text; event_name text;
BEGIN
  IF p_status NOT IN ('queued','running','awaiting_approval','completed','failed','skipped','cancelled')
     OR p_iteration_cursor NOT BETWEEN 0 AND 5
     OR p_iteration_results IS NULL OR pg_catalog.jsonb_typeof(p_iteration_results)<>'array'
     OR pg_catalog.octet_length(p_iteration_results::text)>65536
     OR (p_result IS NOT NULL AND (pg_catalog.jsonb_typeof(p_result)<>'object' OR pg_catalog.octet_length(p_result::text)>65536))
     OR (p_error_code IS NOT NULL AND p_error_code !~ '^[a-z][a-z0-9_]{1,79}$')
     OR (p_error_message IS NOT NULL AND length(p_error_message)>500) THEN
    RAISE EXCEPTION 'invalid_agent_workflow_step_update' USING ERRCODE='22023';
  END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
      WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501';
  END IF;
  SELECT * INTO row_workflow FROM public.agent_workflows WHERE organization_id=p_organization_id AND id=p_workflow_id FOR UPDATE;
  IF NOT FOUND OR row_workflow.requester_user_id<>p_actor_id OR row_workflow.status<>'running'
     OR row_workflow.lease_token IS DISTINCT FROM p_lease_token OR row_workflow.lease_expires_at<=pg_catalog.clock_timestamp() THEN
    RAISE EXCEPTION 'workflow_lease_conflict' USING ERRCODE='40001';
  END IF;
  SELECT * INTO row_step FROM public.agent_workflow_steps WHERE organization_id=p_organization_id
      AND workflow_id=p_workflow_id AND step_key=p_step_key FOR UPDATE;
  IF NOT FOUND OR row_step.version<>p_expected_version THEN RAISE EXCEPTION 'workflow_step_version_conflict' USING ERRCODE='40001'; END IF;
  old_status:=row_step.status;
  IF NOT ((old_status='planned' AND p_status IN ('running','skipped','cancelled'))
     OR (old_status='queued' AND p_status IN ('running','failed','skipped','cancelled'))
     OR (old_status='running' AND p_status IN ('queued','awaiting_approval','completed','failed','skipped','cancelled'))
     OR (old_status='awaiting_approval' AND p_status IN ('queued','running','failed','cancelled'))
     OR (old_status=p_status AND p_status IN ('running','queued'))) THEN
    RAISE EXCEPTION 'invalid_agent_workflow_step_transition' USING ERRCODE='40001';
  END IF;
  IF p_action_execution_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.agent_action_executions e
       WHERE e.organization_id=p_organization_id AND e.id=p_action_execution_id
         AND e.actor_user_id=p_actor_id AND e.action_id=row_step.action_id) THEN
    RAISE EXCEPTION 'workflow_action_execution_mismatch' USING ERRCODE='42501';
  END IF;
  IF p_status='completed' AND (p_action_execution_id IS NULL OR NOT EXISTS(
       SELECT 1 FROM public.agent_action_executions e WHERE e.organization_id=p_organization_id
         AND e.id=p_action_execution_id AND e.actor_user_id=p_actor_id AND e.action_id=row_step.action_id AND e.status='completed')) THEN
    RAISE EXCEPTION 'completed_action_execution_required' USING ERRCODE='23514'; END IF;
  IF p_status='awaiting_approval' AND (p_action_execution_id IS NULL OR NOT EXISTS(
       SELECT 1 FROM public.agent_action_executions e WHERE e.organization_id=p_organization_id
         AND e.id=p_action_execution_id AND e.actor_user_id=p_actor_id AND e.action_id=row_step.action_id AND e.status='awaiting_approval')) THEN
    RAISE EXCEPTION 'pending_action_approval_required' USING ERRCODE='23514'; END IF;
  event_name:=CASE p_status WHEN 'awaiting_approval' THEN 'step_waiting_approval' WHEN 'completed' THEN 'step_completed'
      WHEN 'failed' THEN 'step_failed' WHEN 'skipped' THEN 'step_skipped' ELSE 'step_started' END;
  UPDATE public.agent_workflow_steps SET status=p_status,
      action_execution_ids=CASE WHEN p_action_execution_id IS NULL OR p_action_execution_id=ANY(action_execution_ids)
          THEN action_execution_ids ELSE array_append(action_execution_ids,p_action_execution_id) END,
      iteration_cursor=p_iteration_cursor,iteration_results=p_iteration_results,result=p_result,
      error_code=p_error_code,error_message=p_error_message,version=version+1,updated_at=pg_catalog.now()
    WHERE id=row_step.id RETURNING * INTO row_step;
  INSERT INTO public.agent_workflow_events(organization_id,workflow_id,step_id,actor_user_id,event_type,from_status,to_status,detail)
    VALUES(p_organization_id,p_workflow_id,row_step.id,p_actor_id,event_name,old_status,p_status,
      jsonb_build_object('iteration_cursor',p_iteration_cursor,'action_execution_id',p_action_execution_id));
  RETURN row_step;
END;
$function$;

CREATE FUNCTION public.finish_agent_workflow(p_organization_id uuid,p_actor_id uuid,p_workflow_id uuid,p_lease_token uuid,p_status text,p_detail jsonb DEFAULT '{}'::jsonb)
RETURNS public.agent_workflows LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_workflow public.agent_workflows; counts record; old_status text; event_name text;
BEGIN
  IF p_status NOT IN ('awaiting_approval','queued','paused','completed','partially_completed','failed','cancelled')
     OR p_detail IS NULL OR pg_catalog.jsonb_typeof(p_detail)<>'object' OR pg_catalog.octet_length(p_detail::text)>8192 THEN
    RAISE EXCEPTION 'invalid_agent_workflow_status' USING ERRCODE='22023'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
      WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO row_workflow FROM public.agent_workflows WHERE organization_id=p_organization_id AND id=p_workflow_id FOR UPDATE;
  IF NOT FOUND OR row_workflow.requester_user_id<>p_actor_id OR row_workflow.status<>'running'
     OR row_workflow.lease_token IS DISTINCT FROM p_lease_token THEN RAISE EXCEPTION 'workflow_lease_conflict' USING ERRCODE='40001'; END IF;
  SELECT count(*) FILTER(WHERE status='completed') AS completed,
         count(*) FILTER(WHERE status='failed') AS failed,
         count(*) FILTER(WHERE status IN ('planned','queued','running','awaiting_approval')) AS active,
         count(*) AS total INTO counts FROM public.agent_workflow_steps
    WHERE organization_id=p_organization_id AND workflow_id=p_workflow_id;
  IF p_status IN ('completed','partially_completed','failed','cancelled') AND counts.active>0 THEN
    RAISE EXCEPTION 'workflow_has_active_steps' USING ERRCODE='40001'; END IF;
  IF p_status='completed' AND counts.failed>0 THEN RAISE EXCEPTION 'workflow_has_failed_steps' USING ERRCODE='40001'; END IF;
  IF p_status='completed' AND counts.completed=0 THEN RAISE EXCEPTION 'workflow_has_no_completed_steps' USING ERRCODE='23514'; END IF;
  IF p_status='partially_completed' AND (counts.completed=0 OR counts.failed=0) THEN RAISE EXCEPTION 'workflow_not_partial' USING ERRCODE='40001'; END IF;
  IF p_status='failed' AND counts.failed=0 THEN RAISE EXCEPTION 'workflow_has_no_failed_steps' USING ERRCODE='23514'; END IF;
  old_status:=row_workflow.status;
  UPDATE public.agent_workflows SET status=p_status,lease_token=NULL,lease_expires_at=NULL,
      version=version+1,updated_at=pg_catalog.now(),
      completed_at=CASE WHEN p_status IN ('completed','partially_completed','failed','cancelled') THEN pg_catalog.now() ELSE NULL END
    WHERE id=p_workflow_id RETURNING * INTO row_workflow;
  event_name:=CASE p_status WHEN 'awaiting_approval' THEN 'step_waiting_approval' WHEN 'paused' THEN 'paused'
      WHEN 'completed' THEN 'completed' WHEN 'partially_completed' THEN 'partially_completed'
      WHEN 'failed' THEN 'failed' WHEN 'cancelled' THEN 'cancelled' ELSE 'queued' END;
  INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,from_status,to_status,detail)
    VALUES(p_organization_id,p_workflow_id,p_actor_id,event_name,old_status,p_status,p_detail);
  RETURN row_workflow;
END;
$function$;

CREATE FUNCTION public.cancel_agent_workflow(p_organization_id uuid,p_actor_id uuid,p_workflow_id uuid)
RETURNS public.agent_workflows LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_workflow public.agent_workflows; actor_role text; org_status text; old_status text;
BEGIN
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
    WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO row_workflow FROM public.agent_workflows WHERE organization_id=p_organization_id AND id=p_workflow_id FOR UPDATE;
  IF NOT FOUND OR (row_workflow.requester_user_id<>p_actor_id AND actor_role<>'admin') THEN RAISE EXCEPTION 'workflow_not_found' USING ERRCODE='P0002'; END IF;
  old_status:=row_workflow.status;
  IF old_status IN ('completed','partially_completed','failed','cancelled') THEN RAISE EXCEPTION 'workflow_not_cancellable' USING ERRCODE='40001'; END IF;
  IF old_status='running' THEN
    UPDATE public.agent_workflows SET cancel_requested=true,updated_at=pg_catalog.now(),version=version+1 WHERE id=p_workflow_id RETURNING * INTO row_workflow;
    INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,from_status,to_status)
      VALUES(p_organization_id,p_workflow_id,p_actor_id,'cancel_requested','running','running');
  ELSE
    UPDATE public.agent_workflows SET status='cancelled',completed_at=pg_catalog.now(),updated_at=pg_catalog.now(),version=version+1 WHERE id=p_workflow_id RETURNING * INTO row_workflow;
    UPDATE public.agent_workflow_steps SET status='cancelled',version=version+1,updated_at=pg_catalog.now()
      WHERE organization_id=p_organization_id AND workflow_id=p_workflow_id AND status IN ('planned','queued','awaiting_approval');
    INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,from_status,to_status)
      VALUES(p_organization_id,p_workflow_id,p_actor_id,'cancelled',old_status,'cancelled');
  END IF;
  RETURN row_workflow;
END;
$function$;

CREATE FUNCTION public.request_agent_workflow_pause(p_organization_id uuid,p_actor_id uuid,p_workflow_id uuid)
RETURNS public.agent_workflows LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_workflow public.agent_workflows; actor_role text; org_status text; old_status text;
BEGIN
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
    WHERE o.id=p_organization_id AND m.user_id=p_actor_id AND m.status='active' FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' THEN RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO row_workflow FROM public.agent_workflows WHERE organization_id=p_organization_id AND id=p_workflow_id FOR UPDATE;
  IF NOT FOUND OR (row_workflow.requester_user_id<>p_actor_id AND actor_role<>'admin') THEN RAISE EXCEPTION 'workflow_not_found' USING ERRCODE='P0002'; END IF;
  old_status:=row_workflow.status;
  IF old_status='running' THEN
    UPDATE public.agent_workflows SET pause_requested=true,updated_at=pg_catalog.now(),version=version+1 WHERE id=p_workflow_id RETURNING * INTO row_workflow;
  ELSIF old_status IN ('queued','awaiting_approval') THEN
    UPDATE public.agent_workflows SET status='paused',updated_at=pg_catalog.now(),version=version+1 WHERE id=p_workflow_id RETURNING * INTO row_workflow;
  ELSE RAISE EXCEPTION 'workflow_not_pausable' USING ERRCODE='40001'; END IF;
  INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,from_status,to_status)
    VALUES(p_organization_id,p_workflow_id,p_actor_id,'paused',old_status,row_workflow.status);
  RETURN row_workflow;
END;
$function$;

CREATE FUNCTION public.retry_agent_workflow(p_organization_id uuid,p_actor_id uuid,p_workflow_id uuid)
RETURNS public.agent_workflows LANGUAGE plpgsql SECURITY DEFINER SET search_path='' AS $function$
DECLARE row_workflow public.agent_workflows; actor_role text; changed_count integer; old_status text;
BEGIN
  IF NOT EXISTS(SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
       WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT m.role INTO actor_role FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id;
  SELECT * INTO row_workflow FROM public.agent_workflows WHERE organization_id=p_organization_id AND id=p_workflow_id FOR UPDATE;
  IF NOT FOUND OR (row_workflow.requester_user_id<>p_actor_id AND actor_role<>'admin') THEN RAISE EXCEPTION 'workflow_not_found' USING ERRCODE='P0002'; END IF;
  IF row_workflow.status NOT IN ('failed','partially_completed') THEN RAISE EXCEPTION 'workflow_not_retryable' USING ERRCODE='40001'; END IF;
  old_status:=row_workflow.status;
  UPDATE public.agent_workflow_steps SET status='planned',iteration_cursor=iteration_cursor+1,
      error_code=NULL,error_message=NULL,result=NULL,version=version+1,updated_at=pg_catalog.now()
    WHERE organization_id=p_organization_id AND workflow_id=p_workflow_id
      AND status IN ('failed','skipped') AND (status='failed' OR error_code='dependency_not_completed')
      AND iteration_cursor<5;
  GET DIAGNOSTICS changed_count=ROW_COUNT;
  IF changed_count=0 THEN RAISE EXCEPTION 'workflow_has_no_retryable_steps' USING ERRCODE='40001'; END IF;
  UPDATE public.agent_workflows SET status='queued',cancel_requested=false,pause_requested=false,
      completed_at=NULL,updated_at=pg_catalog.now(),version=version+1
    WHERE organization_id=p_organization_id AND id=p_workflow_id RETURNING * INTO row_workflow;
  INSERT INTO public.agent_workflow_events(organization_id,workflow_id,actor_user_id,event_type,from_status,to_status,detail)
    VALUES(p_organization_id,p_workflow_id,p_actor_id,'queued',old_status,'queued',jsonb_build_object('retried_steps',changed_count));
  RETURN row_workflow;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_agent_workflow(uuid,uuid,text,text,text,text,text,integer,integer,jsonb) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.create_agent_workflow(uuid,uuid,text,text,text,text,text,integer,integer,jsonb) TO service_role;
REVOKE ALL ON FUNCTION public.claim_agent_workflow(uuid,uuid,uuid,uuid,integer) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.claim_agent_workflow(uuid,uuid,uuid,uuid,integer) TO service_role;
REVOKE ALL ON FUNCTION public.update_agent_workflow_step(uuid,uuid,uuid,uuid,text,integer,text,uuid,integer,jsonb,jsonb,text,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.update_agent_workflow_step(uuid,uuid,uuid,uuid,text,integer,text,uuid,integer,jsonb,jsonb,text,text) TO service_role;
REVOKE ALL ON FUNCTION public.finish_agent_workflow(uuid,uuid,uuid,uuid,text,jsonb) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.finish_agent_workflow(uuid,uuid,uuid,uuid,text,jsonb) TO service_role;
REVOKE ALL ON FUNCTION public.cancel_agent_workflow(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.cancel_agent_workflow(uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.request_agent_workflow_pause(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.request_agent_workflow_pause(uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.retry_agent_workflow(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.retry_agent_workflow(uuid,uuid,uuid) TO service_role;

DO $postflight$
DECLARE rel record; role_name text; privilege_name text; expected boolean; fn record; function_count integer;
BEGIN
  IF (SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname=ANY(ARRAY['agent_workflows','agent_workflow_steps','agent_workflow_events']))<>3 THEN
    RAISE EXCEPTION 'An agent workflow table is missing'; END IF;
  FOR rel IN SELECT c.oid,c.relname,c.relrowsecurity,c.relforcerowsecurity FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname=ANY(ARRAY['agent_workflows','agent_workflow_steps','agent_workflow_events']) LOOP
    IF NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity THEN RAISE EXCEPTION 'Workflow RLS is not forced on %',rel.relname; END IF;
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
      FOREACH privilege_name IN ARRAY ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'] LOOP
        expected:=role_name='service_role' AND privilege_name='SELECT';
        IF has_table_privilege(role_name,rel.oid,privilege_name) IS DISTINCT FROM expected THEN
          RAISE EXCEPTION 'Unexpected effective % privilege for % on %',privilege_name,role_name,rel.relname; END IF;
      END LOOP;
    END LOOP;
  END LOOP;
  SELECT count(*) INTO function_count FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
    WHERE n.nspname='public' AND p.proname=ANY(ARRAY['create_agent_workflow','claim_agent_workflow','update_agent_workflow_step','finish_agent_workflow','cancel_agent_workflow','request_agent_workflow_pause','retry_agent_workflow']);
  IF function_count<>7 THEN RAISE EXCEPTION 'An agent workflow RPC is missing'; END IF;
  FOR fn IN SELECT p.oid,p.proname FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
       WHERE n.nspname='public' AND p.proname=ANY(ARRAY['create_agent_workflow','claim_agent_workflow','update_agent_workflow_step','finish_agent_workflow','cancel_agent_workflow','request_agent_workflow_pause','retry_agent_workflow']) LOOP
    IF has_function_privilege('anon',fn.oid,'EXECUTE') OR has_function_privilege('authenticated',fn.oid,'EXECUTE')
       OR NOT has_function_privilege('service_role',fn.oid,'EXECUTE') THEN RAISE EXCEPTION 'Unexpected workflow RPC privileges for %',fn.proname; END IF;
    IF EXISTS(SELECT 1 FROM pg_catalog.pg_proc p CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(p.proacl,pg_catalog.acldefault('f',p.proowner))) x
      WHERE p.oid=fn.oid AND x.grantee=0) THEN RAISE EXCEPTION 'PUBLIC can execute workflow RPC %',fn.proname; END IF;
  END LOOP;
END;
$postflight$;
COMMIT;
