-- Candidate follow-on: durable daily request reservations for scheduled ScraperAPI discovery.
-- Local rehearsal only. Do not apply to hosted Supabase without separate owner approval.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';

DO $preflight$
BEGIN
  IF current_setting('server_version_num')::integer / 10000 <> 17
     OR to_regclass('public.agent_automation_organization_settings') IS NULL
     OR to_regclass('public.agent_automation_jobs') IS NULL
     OR to_regclass('public.agent_automation_job_runs') IS NULL
     OR to_regprocedure('public.agent_automation_run_authorized(uuid,uuid,uuid)') IS NULL THEN
    RAISE EXCEPTION 'Provider-budget reservation dependencies are missing';
  END IF;
END;
$preflight$;

CREATE TABLE public.agent_automation_provider_budget_reservations (
  id uuid PRIMARY KEY DEFAULT pg_catalog.gen_random_uuid(),
  organization_id uuid NOT NULL,
  job_id uuid NOT NULL,
  run_id uuid NOT NULL,
  actor_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
  usage_date date NOT NULL,
  discovery_pages smallint NOT NULL CHECK (discovery_pages BETWEEN 1 AND 3),
  request_count smallint NOT NULL CHECK (request_count BETWEEN 1 AND 12),
  idempotency_key text NOT NULL CHECK (length(pg_catalog.btrim(idempotency_key)) BETWEEN 8 AND 200),
  created_at timestamptz NOT NULL DEFAULT pg_catalog.now(),
  FOREIGN KEY (organization_id,job_id)
    REFERENCES public.agent_automation_jobs(organization_id,id) ON DELETE RESTRICT,
  FOREIGN KEY (organization_id,run_id)
    REFERENCES public.agent_automation_job_runs(organization_id,id) ON DELETE RESTRICT,
  UNIQUE (organization_id,run_id),
  UNIQUE (organization_id,idempotency_key)
);

CREATE INDEX agent_automation_provider_budget_day_idx
  ON public.agent_automation_provider_budget_reservations(organization_id,usage_date);

ALTER TABLE public.agent_automation_provider_budget_reservations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.agent_automation_provider_budget_reservations FORCE ROW LEVEL SECURITY;
CREATE POLICY agent_automation_provider_budget_direct_deny
  ON public.agent_automation_provider_budget_reservations AS RESTRICTIVE
  FOR ALL TO anon,authenticated USING(false) WITH CHECK(false);
CREATE POLICY agent_automation_provider_budget_service_read
  ON public.agent_automation_provider_budget_reservations
  FOR SELECT TO service_role USING(true);
REVOKE ALL ON TABLE public.agent_automation_provider_budget_reservations
  FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT ON TABLE public.agent_automation_provider_budget_reservations TO service_role;

CREATE FUNCTION public.reserve_agent_automation_provider_requests(
  p_organization_id uuid,
  p_run_id uuid,
  p_lease_token uuid,
  p_discovery_pages integer,
  p_idempotency_key text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=''
AS $function$
DECLARE run_row public.agent_automation_job_runs;
        job_row public.agent_automation_jobs;
        settings_row public.agent_automation_organization_settings;
        existing public.agent_automation_provider_budget_reservations;
        local_day date;
        requested_count integer;
        used_count integer;
BEGIN
  IF p_organization_id IS NULL OR p_run_id IS NULL OR p_lease_token IS NULL
     OR p_discovery_pages NOT BETWEEN 1 AND 3
     OR p_idempotency_key IS NULL
     OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 8 AND 200 THEN
    RAISE EXCEPTION 'invalid provider budget reservation' USING ERRCODE='22023';
  END IF;

  SELECT * INTO run_row FROM public.agent_automation_job_runs
    WHERE organization_id=p_organization_id AND id=p_run_id FOR UPDATE;
  IF NOT FOUND OR run_row.status<>'running' OR run_row.lease_token<>p_lease_token
     OR run_row.lease_expires_at<=pg_catalog.clock_timestamp() THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','run_not_authorized');
  END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=p_organization_id AND id=run_row.job_id FOR SHARE;
  IF NOT FOUND OR job_row.workflow_template<>'truelancer-discovery'
     OR job_row.trigger_type<>'schedule' THEN
    RAISE EXCEPTION 'provider budget is limited to scheduled Truelancer discovery'
      USING ERRCODE='22023';
  END IF;
  IF NOT public.agent_automation_run_authorized(p_organization_id,p_run_id,p_lease_token) THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','authorization_revoked');
  END IF;

  -- Serialize all reservations for an organization on its settings row. This
  -- prevents concurrent workers from exceeding the daily configured limit.
  SELECT * INTO settings_row FROM public.agent_automation_organization_settings
    WHERE organization_id=p_organization_id FOR UPDATE;
  IF NOT FOUND OR NOT settings_row.enabled OR settings_row.paused OR settings_row.emergency_stopped
     OR settings_row.provider_request_budget<=0 THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','provider_budget_not_enabled');
  END IF;
  IF NOT public.agent_automation_run_authorized(p_organization_id,p_run_id,p_lease_token) THEN
    RETURN pg_catalog.jsonb_build_object('reserved',false,'reason','authorization_revoked');
  END IF;

  requested_count := p_discovery_pages * (job_row.retry_limit + 1);
  IF requested_count NOT BETWEEN 1 AND 12 THEN
    RAISE EXCEPTION 'calculated provider request reservation is outside supported limits'
      USING ERRCODE='22023';
  END IF;
  local_day := (pg_catalog.clock_timestamp() AT TIME ZONE settings_row.timezone_name)::date;

  SELECT * INTO existing FROM public.agent_automation_provider_budget_reservations
    WHERE organization_id=p_organization_id AND run_id=p_run_id FOR UPDATE;
  IF FOUND THEN
    IF existing.idempotency_key<>p_idempotency_key
       OR existing.discovery_pages<>p_discovery_pages
       OR existing.request_count<>requested_count THEN
      RAISE EXCEPTION 'provider budget idempotency payload conflict' USING ERRCODE='23505';
    END IF;
    RETURN pg_catalog.jsonb_build_object(
      'reserved',true,'request_count',existing.request_count,'usage_date',existing.usage_date,
      'idempotent_replay',true
    );
  END IF;

  IF coalesce(job_row.schedule_config->>'discovery_max_pages','1') !~ '^[1-3]$'
     OR p_discovery_pages<>coalesce(job_row.schedule_config->>'discovery_max_pages','1')::integer THEN
    RAISE EXCEPTION 'discovery page count does not match the approved schedule'
      USING ERRCODE='22023';
  END IF;

  SELECT coalesce(pg_catalog.sum(request_count),0)::integer INTO used_count
    FROM public.agent_automation_provider_budget_reservations
    WHERE organization_id=p_organization_id AND usage_date=local_day;
  IF used_count + requested_count > settings_row.provider_request_budget THEN
    RETURN pg_catalog.jsonb_build_object(
      'reserved',false,'reason','daily_provider_budget_exhausted',
      'usage_date',local_day,'used_requests',used_count,
      'request_budget',settings_row.provider_request_budget
    );
  END IF;

  INSERT INTO public.agent_automation_provider_budget_reservations(
    organization_id,job_id,run_id,actor_id,usage_date,discovery_pages,request_count,idempotency_key
  ) VALUES (
    p_organization_id,job_row.id,run_row.id,job_row.delegated_user_id,
    local_day,p_discovery_pages,requested_count,p_idempotency_key
  ) RETURNING * INTO existing;
  RETURN pg_catalog.jsonb_build_object(
    'reserved',true,'request_count',existing.request_count,'usage_date',existing.usage_date,
    'used_requests',used_count+requested_count,
    'request_budget',settings_row.provider_request_budget,'idempotent_replay',false
  );
END;
$function$;
REVOKE ALL ON FUNCTION public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)
  FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)
  TO service_role;

DO $postflight$
BEGIN
  IF NOT (SELECT c.relrowsecurity AND c.relforcerowsecurity
          FROM pg_catalog.pg_class c
          WHERE c.oid='public.agent_automation_provider_budget_reservations'::regclass)
     OR has_table_privilege('anon','public.agent_automation_provider_budget_reservations','SELECT')
     OR has_table_privilege('authenticated','public.agent_automation_provider_budget_reservations','SELECT')
     OR has_table_privilege('authenticated','public.agent_automation_provider_budget_reservations','INSERT')
     OR NOT has_table_privilege('service_role','public.agent_automation_provider_budget_reservations','SELECT')
     OR has_function_privilege('anon','public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)','EXECUTE')
     OR has_function_privilege('authenticated','public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)','EXECUTE') THEN
    RAISE EXCEPTION 'Provider budget reservation security postcondition failed';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_proc p
    CROSS JOIN LATERAL pg_catalog.aclexplode(p.proacl) acl
    WHERE p.oid='public.reserve_agent_automation_provider_requests(uuid,uuid,uuid,integer,text)'::regprocedure
      AND acl.grantee=0 AND acl.privilege_type='EXECUTE'
  ) THEN
    RAISE EXCEPTION 'Provider budget RPC remains executable by PUBLIC';
  END IF;
END;
$postflight$;
COMMIT;
