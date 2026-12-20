-- Batch B: durable action requests, human approvals, execution transitions and audit.
-- Local proposal only until separately approved for hosted execution.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.organization_agent_action_policies') IS NULL
       OR to_regclass('public.organization_memberships') IS NULL
       OR to_regclass('public.organizations') IS NULL THEN
        RAISE EXCEPTION 'Agent execution migration dependencies are missing';
    END IF;
END;
$preflight$;

CREATE TABLE public.agent_action_executions (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL REFERENCES public.organizations(id) ON DELETE RESTRICT,
    actor_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    action_id text NOT NULL,
    action_category text NOT NULL CHECK (action_category IN ('read_only_retrieval','internal_record_creation','internal_record_modification','workflow_execution','automation_configuration','external_communication','sensitive_commercial')),
    execution_mode text NOT NULL CHECK (execution_mode IN ('automatic','approval_required')),
    policy_version integer NOT NULL DEFAULT 0 CHECK (policy_version >= 0),
    idempotency_key text NOT NULL CHECK (length(pg_catalog.btrim(idempotency_key)) BETWEEN 1 AND 200),
    request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
    arguments jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(arguments) = 'object' AND pg_catalog.octet_length(arguments::text) <= 32768),
    affected_records jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (pg_catalog.jsonb_typeof(affected_records) = 'array' AND pg_catalog.jsonb_array_length(affected_records) <= 20),
    expected_consequences text NOT NULL CHECK (length(pg_catalog.btrim(expected_consequences)) BETWEEN 1 AND 1200),
    required_approver_roles text[] NOT NULL DEFAULT ARRAY[]::text[] CHECK (required_approver_roles <@ ARRAY['admin','team_manager']::text[]),
    status text NOT NULL CHECK (status IN ('pending','awaiting_approval','queued','running','completed','failed','cancelled')),
    result jsonb CHECK (result IS NULL OR (pg_catalog.jsonb_typeof(result) = 'object' AND pg_catalog.octet_length(result::text) <= 65536)),
    error_code text CHECK (error_code IS NULL OR error_code ~ '^[a-z][a-z0-9_]{1,79}$'),
    error_message text CHECK (error_message IS NULL OR length(error_message) <= 500),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    max_attempts integer NOT NULL DEFAULT 2 CHECK (max_attempts BETWEEN 1 AND 3),
    cancel_requested boolean NOT NULL DEFAULT false,
    lease_token uuid,
    lease_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    updated_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    completed_at timestamptz,
    UNIQUE (organization_id, idempotency_key),
    UNIQUE (organization_id, id),
    CHECK ((status = 'running') = (lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CHECK ((status IN ('completed','failed','cancelled')) = (completed_at IS NOT NULL)),
    CHECK (action_category <> 'sensitive_commercial' OR execution_mode = 'approval_required'),
    CHECK (action_category <> 'external_communication')
);

CREATE TABLE public.agent_action_approvals (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    execution_id uuid NOT NULL,
    requester_user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    proposed_action jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(proposed_action) = 'object' AND pg_catalog.octet_length(proposed_action::text) <= 32768),
    affected_records jsonb NOT NULL CHECK (pg_catalog.jsonb_typeof(affected_records) = 'array' AND pg_catalog.jsonb_array_length(affected_records) <= 20),
    expected_consequences text NOT NULL CHECK (length(pg_catalog.btrim(expected_consequences)) BETWEEN 1 AND 1200),
    required_approver_roles text[] NOT NULL CHECK (cardinality(required_approver_roles) > 0 AND required_approver_roles <@ ARRAY['admin','team_manager']::text[]),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','expired','cancelled')),
    expires_at timestamptz NOT NULL,
    decided_by uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
    decision_reason text CHECK (decision_reason IS NULL OR length(decision_reason) <= 500),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    decided_at timestamptz,
    FOREIGN KEY (organization_id, execution_id)
        REFERENCES public.agent_action_executions(organization_id, id) ON DELETE RESTRICT,
    UNIQUE (execution_id),
    CHECK ((status = 'pending') = (decided_at IS NULL)),
    CHECK ((status IN ('approved','rejected')) = (decided_by IS NOT NULL))
);

CREATE TABLE public.agent_action_execution_events (
    id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
    organization_id uuid NOT NULL,
    execution_id uuid NOT NULL,
    actor_user_id uuid REFERENCES auth.users(id) ON DELETE RESTRICT,
    event_type text NOT NULL CHECK (event_type IN ('requested','approval_created','approved','rejected','expired','queued','claimed','completed','failed','cancel_requested','cancelled','retried')),
    from_status text,
    to_status text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (pg_catalog.jsonb_typeof(detail) = 'object' AND pg_catalog.octet_length(detail::text) <= 8192),
    created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
    FOREIGN KEY (organization_id, execution_id)
        REFERENCES public.agent_action_executions(organization_id, id) ON DELETE RESTRICT
);

CREATE INDEX agent_action_executions_org_created_idx ON public.agent_action_executions(organization_id,created_at DESC);
CREATE INDEX agent_action_executions_org_status_idx ON public.agent_action_executions(organization_id,status,updated_at DESC);
CREATE INDEX agent_action_approvals_org_status_idx ON public.agent_action_approvals(organization_id,status,created_at DESC);
CREATE INDEX agent_action_events_org_execution_idx ON public.agent_action_execution_events(organization_id,execution_id,created_at);

ALTER TABLE public.agent_action_executions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_action_executions FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_action_approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_action_approvals FORCE ROW LEVEL SECURITY;
ALTER TABLE public.agent_action_execution_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_action_execution_events FORCE ROW LEVEL SECURITY;
CREATE POLICY agent_action_executions_deny_direct ON public.agent_action_executions AS RESTRICTIVE FOR ALL TO PUBLIC USING(false) WITH CHECK(false);
CREATE POLICY agent_action_approvals_deny_direct ON public.agent_action_approvals AS RESTRICTIVE FOR ALL TO PUBLIC USING(false) WITH CHECK(false);
CREATE POLICY agent_action_events_deny_direct ON public.agent_action_execution_events AS RESTRICTIVE FOR ALL TO PUBLIC USING(false) WITH CHECK(false);
REVOKE ALL ON TABLE public.agent_action_executions,public.agent_action_approvals,public.agent_action_execution_events FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT ON TABLE public.agent_action_executions,public.agent_action_approvals,public.agent_action_execution_events TO service_role;

CREATE FUNCTION public.create_agent_action_execution(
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
       OR (mode_value='automatic' AND p_action_category<>'read_only_retrieval')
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

CREATE FUNCTION public.decide_agent_action_approval(
    p_organization_id uuid,p_actor_id uuid,p_approval_id uuid,p_decision text,p_reason text DEFAULT NULL
) RETURNS public.agent_action_approvals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE approval public.agent_action_approvals;
        execution public.agent_action_executions;
        actor_role text;
        org_status text;
        new_status text;
BEGIN
    IF p_decision NOT IN ('approved','rejected') OR (p_reason IS NOT NULL AND length(p_reason)>500) THEN
      RAISE EXCEPTION 'invalid_agent_approval_decision' USING ERRCODE='22023'; END IF;
    SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o
      JOIN public.organization_memberships m ON m.organization_id=o.id
     WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
    IF NOT FOUND OR org_status<>'active' OR actor_role NOT IN ('admin','team_manager') OR NOT EXISTS(
      SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active'
    ) THEN RAISE EXCEPTION 'active_approver_required' USING ERRCODE='42501'; END IF;
    SELECT * INTO approval FROM public.agent_action_approvals WHERE id=p_approval_id AND organization_id=p_organization_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'agent_approval_not_found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO execution FROM public.agent_action_executions WHERE id=approval.execution_id AND organization_id=p_organization_id FOR UPDATE;
    IF approval.status<>'pending' OR execution.status<>'awaiting_approval' THEN RAISE EXCEPTION 'agent_approval_not_pending' USING ERRCODE='40001'; END IF;
    IF actor_role<>ALL(approval.required_approver_roles) THEN RAISE EXCEPTION 'agent_approver_role_denied' USING ERRCODE='42501'; END IF;
    IF approval.expires_at<=pg_catalog.clock_timestamp() THEN
      UPDATE public.agent_action_approvals SET status='expired',decided_at=pg_catalog.now(),decision_reason='Approval expired.' WHERE id=p_approval_id RETURNING * INTO approval;
      UPDATE public.agent_action_executions SET status='cancelled',completed_at=pg_catalog.now(),updated_at=pg_catalog.now() WHERE id=execution.id;
      INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
        VALUES(p_organization_id,execution.id,p_actor_id,'expired','awaiting_approval','cancelled');
      RETURN approval;
    END IF;
    new_status:=p_decision;
    UPDATE public.agent_action_approvals SET status=new_status,decided_by=p_actor_id,decided_at=pg_catalog.now(),decision_reason=p_reason WHERE id=p_approval_id RETURNING * INTO approval;
    IF p_decision='approved' THEN
      UPDATE public.agent_action_executions SET status='queued',updated_at=pg_catalog.now() WHERE id=execution.id;
      INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
        VALUES(p_organization_id,execution.id,p_actor_id,'approved','awaiting_approval','queued');
    ELSE
      UPDATE public.agent_action_executions SET status='cancelled',completed_at=pg_catalog.now(),updated_at=pg_catalog.now() WHERE id=execution.id;
      INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
        VALUES(p_organization_id,execution.id,p_actor_id,'rejected','awaiting_approval','cancelled');
    END IF;
    RETURN approval;
END;
$function$;

CREATE FUNCTION public.expire_agent_action_approvals(p_organization_id uuid,p_actor_id uuid)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $function$
DECLARE affected integer;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
     WHERE o.id=p_organization_id AND o.status='active' AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  WITH expired AS (
    UPDATE public.agent_action_approvals a SET status='expired',decided_at=pg_catalog.now(),decision_reason='Approval expired.'
     WHERE a.organization_id=p_organization_id AND a.status='pending' AND a.expires_at<=pg_catalog.clock_timestamp()
     RETURNING a.organization_id,a.execution_id
  ), cancelled AS (
    UPDATE public.agent_action_executions e SET status='cancelled',completed_at=pg_catalog.now(),updated_at=pg_catalog.now()
     FROM expired x WHERE e.organization_id=x.organization_id AND e.id=x.execution_id
     RETURNING e.organization_id,e.id
  )
  INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
    SELECT organization_id,id,NULL,'expired','awaiting_approval','cancelled' FROM cancelled;
  GET DIAGNOSTICS affected=ROW_COUNT;
  RETURN affected;
END;
$function$;

CREATE FUNCTION public.cancel_agent_action_execution(p_organization_id uuid,p_actor_id uuid,p_execution_id uuid)
RETURNS public.agent_action_executions LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $function$
DECLARE execution public.agent_action_executions; actor_role text; org_status text; old_status text;
BEGIN
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO execution FROM public.agent_action_executions WHERE id=p_execution_id AND organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'agent_execution_not_found' USING ERRCODE='P0002'; END IF;
  IF execution.actor_user_id<>p_actor_id AND actor_role<>'admin' THEN RAISE EXCEPTION 'agent_execution_cancel_denied' USING ERRCODE='42501'; END IF;
  old_status:=execution.status;
  IF old_status IN ('pending','awaiting_approval','queued') THEN
    UPDATE public.agent_action_executions SET status='cancelled',completed_at=pg_catalog.now(),updated_at=pg_catalog.now() WHERE id=p_execution_id RETURNING * INTO execution;
    UPDATE public.agent_action_approvals SET status='cancelled',decided_at=pg_catalog.now(),decision_reason='Request cancelled.'
      WHERE execution_id=p_execution_id AND status='pending';
    INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
      VALUES(p_organization_id,p_execution_id,p_actor_id,'cancelled',old_status,'cancelled');
  ELSIF old_status='running' THEN
    UPDATE public.agent_action_executions SET cancel_requested=true,updated_at=pg_catalog.now() WHERE id=p_execution_id RETURNING * INTO execution;
    INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
      VALUES(p_organization_id,p_execution_id,p_actor_id,'cancel_requested','running','running');
  ELSE RAISE EXCEPTION 'agent_execution_not_cancellable' USING ERRCODE='40001'; END IF;
  RETURN execution;
END;
$function$;

CREATE FUNCTION public.claim_agent_action_execution(p_organization_id uuid,p_actor_id uuid,p_execution_id uuid,p_lease_token uuid,p_lease_seconds integer DEFAULT 90)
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
       OR (policy_row.execution_mode='automatic' AND execution.action_category<>'read_only_retrieval') THEN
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

CREATE FUNCTION public.finish_agent_action_execution(
  p_organization_id uuid,p_actor_id uuid,p_execution_id uuid,p_lease_token uuid,
  p_status text,p_result jsonb,p_error_code text,p_error_message text,p_safe_cancelled boolean DEFAULT false
) RETURNS public.agent_action_executions LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $function$
DECLARE execution public.agent_action_executions; org_status text; actor_role text; final_status text;
BEGIN
  IF p_status NOT IN ('completed','failed') OR (p_status='completed' AND (p_result IS NULL OR pg_catalog.jsonb_typeof(p_result)<>'object'))
     OR (p_status='failed' AND (p_error_code IS NULL OR p_error_code !~ '^[a-z][a-z0-9_]{1,79}$'))
     OR (p_error_message IS NOT NULL AND length(p_error_message)>500) THEN RAISE EXCEPTION 'invalid_agent_execution_result' USING ERRCODE='22023'; END IF;
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO execution FROM public.agent_action_executions WHERE id=p_execution_id AND organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR execution.status<>'running' OR execution.lease_token IS DISTINCT FROM p_lease_token
     OR (execution.actor_user_id<>p_actor_id AND actor_role<>'admin') THEN RAISE EXCEPTION 'agent_execution_lease_conflict' USING ERRCODE='40001'; END IF;
  final_status:=CASE WHEN execution.cancel_requested AND p_safe_cancelled THEN 'cancelled' ELSE p_status END;
  IF execution.cancel_requested AND p_safe_cancelled AND execution.action_category<>'read_only_retrieval' THEN
    RAISE EXCEPTION 'unsafe_mid_execution_cancellation' USING ERRCODE='42501';
  END IF;
  UPDATE public.agent_action_executions SET status=final_status,
    result=CASE WHEN final_status='completed' THEN p_result ELSE NULL END,
    error_code=CASE WHEN final_status='failed' THEN p_error_code ELSE NULL END,
    error_message=CASE WHEN final_status='failed' THEN p_error_message ELSE NULL END,
    lease_token=NULL,lease_expires_at=NULL,completed_at=pg_catalog.now(),updated_at=pg_catalog.now()
   WHERE id=p_execution_id RETURNING * INTO execution;
  INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status,detail)
   VALUES(p_organization_id,p_execution_id,p_actor_id,
     CASE final_status WHEN 'completed' THEN 'completed' WHEN 'failed' THEN 'failed' ELSE 'cancelled' END,
     'running',final_status,CASE WHEN final_status='failed' THEN pg_catalog.jsonb_build_object('error_code',p_error_code) ELSE '{}'::jsonb END);
  RETURN execution;
END;
$function$;

CREATE FUNCTION public.retry_agent_action_execution(p_organization_id uuid,p_actor_id uuid,p_execution_id uuid)
RETURNS public.agent_action_executions LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $function$
DECLARE execution public.agent_action_executions; actor_role text; org_status text;
BEGIN
  SELECT o.status,m.role INTO org_status,actor_role FROM public.organizations o JOIN public.organization_memberships m ON m.organization_id=o.id
   WHERE o.id=p_organization_id AND m.user_id=p_actor_id FOR SHARE OF o,m;
  IF NOT FOUND OR org_status<>'active' OR NOT EXISTS(SELECT 1 FROM public.organization_memberships m WHERE m.organization_id=p_organization_id AND m.user_id=p_actor_id AND m.status='active') THEN
    RAISE EXCEPTION 'active_membership_required' USING ERRCODE='42501'; END IF;
  SELECT * INTO execution FROM public.agent_action_executions WHERE id=p_execution_id AND organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR execution.status<>'failed' OR execution.attempts>=execution.max_attempts
     OR execution.actor_user_id<>p_actor_id THEN RAISE EXCEPTION 'agent_execution_retry_denied' USING ERRCODE='42501'; END IF;
  IF execution.action_category<>'read_only_retrieval' THEN RAISE EXCEPTION 'automatic_retry_not_enabled_for_mutations' USING ERRCODE='42501'; END IF;
  UPDATE public.agent_action_executions SET status='queued',error_code=NULL,error_message=NULL,completed_at=NULL,updated_at=pg_catalog.now()
   WHERE id=p_execution_id RETURNING * INTO execution;
  INSERT INTO public.agent_action_execution_events(organization_id,execution_id,actor_user_id,event_type,from_status,to_status)
   VALUES(p_organization_id,p_execution_id,p_actor_id,'retried','failed','queued');
  RETURN execution;
END;
$function$;

REVOKE ALL ON FUNCTION public.create_agent_action_execution(uuid,uuid,text,text,boolean,text,text,jsonb,boolean,jsonb,text,timestamptz) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.create_agent_action_execution(uuid,uuid,text,text,boolean,text,text,jsonb,boolean,jsonb,text,timestamptz) TO service_role;
REVOKE ALL ON FUNCTION public.decide_agent_action_approval(uuid,uuid,uuid,text,text) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.decide_agent_action_approval(uuid,uuid,uuid,text,text) TO service_role;
REVOKE ALL ON FUNCTION public.expire_agent_action_approvals(uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.expire_agent_action_approvals(uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.cancel_agent_action_execution(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.cancel_agent_action_execution(uuid,uuid,uuid) TO service_role;
REVOKE ALL ON FUNCTION public.claim_agent_action_execution(uuid,uuid,uuid,uuid,integer) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.claim_agent_action_execution(uuid,uuid,uuid,uuid,integer) TO service_role;
REVOKE ALL ON FUNCTION public.finish_agent_action_execution(uuid,uuid,uuid,uuid,text,jsonb,text,text,boolean) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.finish_agent_action_execution(uuid,uuid,uuid,uuid,text,jsonb,text,text,boolean) TO service_role;
REVOKE ALL ON FUNCTION public.retry_agent_action_execution(uuid,uuid,uuid) FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.retry_agent_action_execution(uuid,uuid,uuid) TO service_role;

DO $postflight$
DECLARE rel record;
        role_name text;
        privilege_name text;
        expected boolean;
        fn record;
BEGIN
  IF (SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname='public' AND c.relname=ANY(ARRAY[
         'agent_action_executions','agent_action_approvals','agent_action_execution_events']))<>3 THEN
    RAISE EXCEPTION 'An expected agent execution table is missing';
  END IF;
  IF (SELECT count(*) FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
       WHERE n.nspname='public' AND p.proname=ANY(ARRAY[
         'create_agent_action_execution','decide_agent_action_approval','expire_agent_action_approvals',
         'cancel_agent_action_execution','claim_agent_action_execution','finish_agent_action_execution',
         'retry_agent_action_execution']))<>7 THEN
    RAISE EXCEPTION 'An expected agent execution RPC is missing';
  END IF;
  FOR rel IN
    SELECT c.oid,c.relname,c.relrowsecurity,c.relforcerowsecurity
      FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
     WHERE n.nspname='public' AND c.relname=ANY(ARRAY[
       'agent_action_executions','agent_action_approvals','agent_action_execution_events'])
  LOOP
    IF NOT rel.relrowsecurity OR NOT rel.relforcerowsecurity THEN
      RAISE EXCEPTION 'Agent ledger table lacks forced row-level security: %',rel.relname;
    END IF;
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
      FOREACH privilege_name IN ARRAY ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'] LOOP
        expected:=role_name='service_role' AND privilege_name='SELECT';
        IF has_table_privilege(role_name,rel.oid,privilege_name) IS DISTINCT FROM expected THEN
          RAISE EXCEPTION 'Unexpected effective % privilege for % on public.%',privilege_name,role_name,rel.relname;
        END IF;
      END LOOP;
    END LOOP;
  END LOOP;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
     CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(c.relacl,pg_catalog.acldefault('r',c.relowner))) x
     WHERE n.nspname='public' AND c.relname=ANY(ARRAY[
       'agent_action_executions','agent_action_approvals','agent_action_execution_events'])
       AND x.grantee=0
  ) THEN RAISE EXCEPTION 'PUBLIC has a direct grant on an agent execution table'; END IF;
  FOR fn IN SELECT p.oid,p.proname,pg_catalog.pg_get_function_identity_arguments(p.oid) AS args
      FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
     WHERE n.nspname='public' AND p.proname=ANY(ARRAY[
       'create_agent_action_execution','decide_agent_action_approval','expire_agent_action_approvals',
       'cancel_agent_action_execution','claim_agent_action_execution','finish_agent_action_execution',
       'retry_agent_action_execution'])
  LOOP
    IF has_function_privilege('anon',fn.oid,'EXECUTE')
       OR has_function_privilege('authenticated',fn.oid,'EXECUTE')
       OR NOT has_function_privilege('service_role',fn.oid,'EXECUTE') THEN
      RAISE EXCEPTION 'Unexpected effective execution RPC privileges for %',fn.proname;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_proc p
      CROSS JOIN LATERAL pg_catalog.aclexplode(COALESCE(p.proacl,pg_catalog.acldefault('f',p.proowner))) x
      WHERE p.oid=fn.oid AND x.grantee=0) THEN
      RAISE EXCEPTION 'PUBLIC has a direct execute grant on %',fn.proname;
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_default_acl d JOIN pg_catalog.pg_namespace n ON n.oid=d.defaclnamespace
       CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) x
       WHERE n.nspname='public' AND d.defaclrole<>'supabase_admin'::regrole
         AND x.grantee IN (0,'anon'::regrole,'authenticated'::regrole,'service_role'::regrole)) THEN
    RAISE EXCEPTION 'Unexpected public default ACL detected';
  END IF;
END;
$postflight$;
COMMIT;
