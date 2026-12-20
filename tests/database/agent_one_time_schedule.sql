-- Disposable PostgreSQL 17 assertions for consumed one-time schedules and
-- chargeable provider-request safety. Uses synthetic data; no external calls.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
-- Promote only the synthetic manually disabled run to a lease-shaped state
-- so the authorization guard's disabled-job clause is exercised directly.
-- Run this after provider concurrency tests so it does not consume their cap.
RESET ROLE;
UPDATE public.agent_automation_job_runs r SET status='running',
  lease_token='a3000000-0000-4000-8000-000000000046',
  lease_expires_at=pg_catalog.now()+interval '5 minutes',started_at=pg_catalog.now()
FROM public.agent_automation_jobs j
WHERE j.organization_id=r.organization_id AND j.id=r.job_id
  AND j.organization_id='b1000000-0000-4000-8000-000000000001'
  AND j.job_key='migration30-manual-disable' AND r.status='queued';
SET LOCAL ROLE service_role;
DO $test$
DECLARE job_row public.agent_automation_jobs;
        legacy_job public.agent_automation_jobs;
        legacy_run public.agent_automation_job_runs;
        legacy_claim public.agent_automation_job_runs;
        queued public.agent_automation_job_runs;
        claimed public.agent_automation_job_runs;
        cancelled_job public.agent_automation_jobs;
        cancelled_run public.agent_automation_job_runs;
        manual_job public.agent_automation_jobs;
        manual_run public.agent_automation_job_runs;
        revocation_job public.agent_automation_jobs;
        revocation_run public.agent_automation_job_runs;
        uncertain_job public.agent_automation_jobs;
        uncertain_run public.agent_automation_job_runs;
        lease uuid:=pg_catalog.gen_random_uuid();
        cancel_lease uuid:=pg_catalog.gen_random_uuid();
        revocation_lease uuid:='a3000000-0000-4000-8000-000000000041';
        uncertain_lease uuid:='a3000000-0000-4000-8000-000000000043';
        due_at timestamptz:=pg_catalog.now()-interval '1 second';
        once_config jsonb;
        reservation jsonb;
BEGIN
  PERFORM public.save_agent_automation_organization_settings(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    (SELECT version FROM public.agent_automation_organization_settings
      WHERE organization_id='b1000000-0000-4000-8000-000000000001'),
    true,false,false,100,2,100,'UTC','{}'::jsonb,'once-schedule-settings-001');
  PERFORM public.set_agent_automation_global_state('b2000000-0000-4000-8000-000000000001',true,false,NULL);

  -- Migration 31 must backfill a migration-30 occurrence using its persisted
  -- run_queued audit provenance before the corrected worker guard executes.
  SELECT * INTO legacy_job FROM public.agent_automation_jobs
    WHERE organization_id='b1000000-0000-4000-8000-000000000001' AND job_key='migration30-backfill-once';
  SELECT * INTO legacy_run FROM public.agent_automation_job_runs
    WHERE organization_id=legacy_job.organization_id AND job_id=legacy_job.id;
  IF NOT FOUND OR NOT legacy_run.consumed_schedule_occurrence THEN
    RAISE EXCEPTION 'migration 31 failed to backfill audited migration-30 one-time consumption'; END IF;
  SELECT r.* INTO manual_run FROM public.agent_automation_job_runs r
    JOIN public.agent_automation_jobs j ON j.organization_id=r.organization_id AND j.id=r.job_id
    WHERE j.organization_id='b1000000-0000-4000-8000-000000000001'
      AND j.job_key='migration30-manual-disable';
  IF NOT FOUND OR manual_run.consumed_schedule_occurrence
     OR public.agent_automation_run_authorized(manual_run.organization_id,manual_run.id,manual_run.lease_token) THEN
    RAISE EXCEPTION 'manually disabled one-time job without consumption provenance was authorized'; END IF;
  PERFORM public.finish_agent_automation_run(manual_run.organization_id,manual_run.id,
    manual_run.lease_token,'cancelled',NULL,NULL,NULL);
  legacy_claim:=public.claim_agent_automation_run(legacy_run.organization_id,legacy_run.id,
    'a3000000-0000-4000-8000-000000000045',300);
  IF NOT public.agent_automation_run_authorized(legacy_claim.organization_id,
       legacy_claim.id,legacy_claim.lease_token) THEN
    RAISE EXCEPTION 'backfilled migration-30 occurrence failed actual authorization'; END IF;
  reservation:=public.reserve_agent_automation_provider_requests(legacy_claim.organization_id,
    legacy_claim.id,legacy_claim.lease_token,1,'migration30-backfill-provider-001');
  IF reservation->>'reserved'<>'true' THEN
    RAISE EXCEPTION 'backfilled one-time Truelancer run failed its provider reservation: %',reservation; END IF;
  PERFORM public.finish_agent_automation_run(legacy_claim.organization_id,legacy_claim.id,
    legacy_claim.lease_token,'completed',NULL,'{"synthetic_provider_execution_count":1}'::jsonb,NULL);

  once_config:=pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',due_at,
    'discovery_max_pages',1);
  job_row:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'one-time-truelancer','One-time synthetic discovery','Disposable test only','schedule',NULL,
    once_config,'truelancer-discovery','Discover one synthetic Truelancer page. No provider call is made.',
    'b2000000-0000-4000-8000-000000000001',true,due_at,3,0,100,270,'once-schedule-job-001');
  queued:=public.enqueue_due_agent_automation_job(job_row.organization_id,job_row.id,
    pg_catalog.now(),pg_catalog.now()+interval '5 seconds');
  IF queued.status<>'queued' OR NOT queued.consumed_schedule_occurrence THEN
    RAISE EXCEPTION 'due one-time occurrence was not marked and queued'; END IF;
  SELECT * INTO job_row FROM public.agent_automation_jobs
    WHERE organization_id=job_row.organization_id AND id=job_row.id;
  IF job_row.next_run_at IS NOT NULL OR job_row.enabled OR job_row.state<>'disabled' THEN
    RAISE EXCEPTION 'consumed one-time schedule was not disabled atomically'; END IF;
  claimed:=public.claim_agent_automation_run(queued.organization_id,queued.id,lease,300);
  IF claimed.status<>'running' OR NOT public.agent_automation_run_authorized(
       claimed.organization_id,claimed.id,claimed.lease_token) THEN
    RAISE EXCEPTION 'claimed consumed one-time run failed actual authorization'; END IF;

  reservation:=public.reserve_agent_automation_provider_requests(
    claimed.organization_id,claimed.id,claimed.lease_token,1,'once-provider-run-001');
  IF reservation->>'reserved'<>'true' OR (reservation->>'request_count')::integer<>1 THEN
    RAISE EXCEPTION 'one-time Truelancer run could not reserve its one-page provider budget: %',reservation; END IF;
  reservation:=public.reserve_agent_automation_provider_requests(
    claimed.organization_id,claimed.id,claimed.lease_token,1,'once-provider-run-001');
  IF reservation->>'reserved'<>'false' OR reservation->>'reason'<>'provider_budget_already_reserved' THEN
    RAISE EXCEPTION 'one-time provider dispatch permit replay was not blocked: %',reservation; END IF;

  PERFORM public.finish_agent_automation_run(claimed.organization_id,claimed.id,claimed.lease_token,
    'completed',NULL,'{"synthetic_provider_execution_count":1}'::jsonb,NULL);
  IF public.agent_automation_run_authorized(claimed.organization_id,claimed.id,claimed.lease_token) THEN
    RAISE EXCEPTION 'completed run remained authorized'; END IF;
  IF public.enqueue_due_agent_automation_job(job_row.organization_id,job_row.id,
      pg_catalog.now(),pg_catalog.now()+interval '5 seconds') IS NOT NULL THEN
    RAISE EXCEPTION 'one-time schedule queued a duplicate occurrence'; END IF;
  IF (SELECT count(*) FROM public.agent_automation_job_runs
      WHERE organization_id=job_row.organization_id AND job_id=job_row.id)<>1
     OR (SELECT status FROM public.agent_automation_job_runs WHERE id=claimed.id)<>'completed'
     OR (SELECT count(*) FROM public.agent_automation_provider_budget_reservations
         WHERE organization_id=job_row.organization_id AND run_id=claimed.id)<>1 THEN
    RAISE EXCEPTION 'one-time provider workflow was not durably executed exactly once'; END IF;

  -- Simulate a worker that received a reservation but crashed before it could
  -- durably record the provider response. The reservation is not replayable.
  uncertain_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'once-uncertain-provider','Uncertain one-time discovery','Disposable test only','schedule',NULL,
    pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',due_at+interval '1 second',
      'discovery_max_pages',1),
    'truelancer-discovery','Synthetic provider execution only.','b2000000-0000-4000-8000-000000000001',true,
    due_at+interval '1 second',3,0,100,270,'once-uncertain-job-001');
  uncertain_run:=public.enqueue_due_agent_automation_job(uncertain_job.organization_id,uncertain_job.id,
    pg_catalog.now(),pg_catalog.now()+interval '5 seconds');
  uncertain_run:=public.claim_agent_automation_run(uncertain_run.organization_id,
    uncertain_run.id,uncertain_lease,300);
  reservation:=public.reserve_agent_automation_provider_requests(uncertain_run.organization_id,
    uncertain_run.id,uncertain_run.lease_token,1,'once-uncertain-provider-001');
  IF reservation->>'reserved'<>'true' THEN
    RAISE EXCEPTION 'uncertain one-time run could not acquire its first dispatch permit: %',reservation; END IF;

  -- Explicit cancellation must deny subsequent execution authorization.
  cancelled_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'once-cancelled','Cancelled one-time report','Disposable test only','schedule',NULL,
    pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',due_at),
    'business-report','Prepare a synthetic report.','b2000000-0000-4000-8000-000000000001',true,
    due_at,3,0,100,60,'once-cancelled-job-001');
  cancelled_run:=public.enqueue_due_agent_automation_job(cancelled_job.organization_id,cancelled_job.id,
    pg_catalog.now(),pg_catalog.now()+interval '5 seconds');
  cancelled_run:=public.cancel_agent_automation_run(cancelled_run.organization_id,
    'b2000000-0000-4000-8000-000000000001',cancelled_run.id,'queued','once-cancel-run-001');
  IF cancelled_run.status<>'cancelled' OR public.agent_automation_run_authorized(
       cancelled_run.organization_id,cancelled_run.id,cancel_lease) THEN
    RAISE EXCEPTION 'cancelled one-time occurrence remained authorized'; END IF;

  -- A manually disabled recurring job has no consumed-occurrence provenance.
  manual_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'manual-disable-denied','Manually disabled daily report','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC"}'::jsonb,
    'business-report','Prepare a synthetic report.','b2000000-0000-4000-8000-000000000001',true,
    due_at,3,0,100,60,'manual-disable-job-001');
  manual_run:=public.enqueue_due_agent_automation_job(manual_job.organization_id,manual_job.id,
    pg_catalog.now(),pg_catalog.now()+interval '1 day');
  manual_job:=public.set_agent_automation_job_state(manual_job.organization_id,
    'b2000000-0000-4000-8000-000000000001',manual_job.id,1,'disable',NULL,'manual-disable-state-01');
  IF manual_run.consumed_schedule_occurrence OR public.agent_automation_run_authorized(
       manual_run.organization_id,manual_run.id,lease) THEN
    RAISE EXCEPTION 'manual disable was mistaken for a consumed one-time occurrence'; END IF;
  BEGIN
    PERFORM public.claim_agent_automation_run(manual_run.organization_id,manual_run.id,
      'a3000000-0000-4000-8000-000000000042',300);
    RAISE EXCEPTION 'manually disabled queued job was claimable';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;

  -- Leave one active claimed run for the outer SQL block to revoke its delegate.
  revocation_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'once-revocation','Revocation one-time report','Disposable test only','schedule',NULL,
    pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',due_at),
    'business-report','Prepare a synthetic report.','b2000000-0000-4000-8000-000000000003',true,
    due_at,3,0,100,60,'once-revocation-job-001');
  revocation_run:=public.enqueue_due_agent_automation_job(revocation_job.organization_id,revocation_job.id,
    pg_catalog.now(),pg_catalog.now()+interval '5 seconds');
  revocation_run:=public.claim_agent_automation_run(revocation_run.organization_id,
    revocation_run.id,revocation_lease,300);
  IF NOT public.agent_automation_run_authorized(revocation_run.organization_id,
       revocation_run.id,revocation_run.lease_token) THEN
    RAISE EXCEPTION 'active one-time mandate was not authorized before revocation'; END IF;
END;
$test$;
RESET ROLE;
UPDATE public.organization_memberships SET status='inactive'
 WHERE organization_id='b1000000-0000-4000-8000-000000000001'
   AND user_id='b2000000-0000-4000-8000-000000000003';
UPDATE public.agent_automation_job_runs r SET lease_expires_at=pg_catalog.clock_timestamp()-interval '1 second'
 FROM public.agent_automation_jobs j
 WHERE j.organization_id=r.organization_id AND j.id=r.job_id
   AND j.organization_id='b1000000-0000-4000-8000-000000000001' AND j.job_key='once-uncertain-provider';
SET LOCAL ROLE service_role;
DO $timeout$
DECLARE j public.agent_automation_jobs; rejected boolean:=false;
BEGIN
  SELECT * INTO j FROM public.agent_automation_jobs
    WHERE organization_id='b1000000-0000-4000-8000-000000000001' AND job_key='one-time-truelancer';
  IF j.execution_timeout_seconds<>270 THEN RAISE EXCEPTION 'bounded 270-second discovery timeout was not stored'; END IF;
  BEGIN
    PERFORM public.save_agent_automation_job(
      j.organization_id,'b2000000-0000-4000-8000-000000000001',0,NULL,
      'timeout-over-bound','Invalid timeout','Disposable test only','schedule',NULL,
      '{"frequency":"once","timezone":"UTC","run_at":"2030-01-01T00:00:00Z"}'::jsonb,
      'business-report','Invalid timeout bound.','b2000000-0000-4000-8000-000000000001',false,NULL,
      3,0,100,271,'timeout-over-bound-001');
  EXCEPTION WHEN invalid_parameter_value THEN rejected:=true; END;
  IF NOT rejected THEN RAISE EXCEPTION 'automation timeout above 270 seconds was accepted'; END IF;
END;
$timeout$;
DO $restart$
DECLARE r public.agent_automation_job_runs; reclaimed public.agent_automation_job_runs; result jsonb;
BEGIN
  SELECT r0.* INTO r FROM public.agent_automation_job_runs r0
   JOIN public.agent_automation_jobs j ON j.organization_id=r0.organization_id AND j.id=r0.job_id
   WHERE j.organization_id='b1000000-0000-4000-8000-000000000001'
     AND j.job_key='once-uncertain-provider';
  IF public.agent_automation_run_authorized(r.organization_id,r.id,r.lease_token) THEN
    RAISE EXCEPTION 'expired worker lease remained authorized'; END IF;
  reclaimed:=public.claim_agent_automation_run(r.organization_id,r.id,
    'a3000000-0000-4000-8000-000000000044',300);
  IF NOT public.agent_automation_run_authorized(reclaimed.organization_id,reclaimed.id,reclaimed.lease_token) THEN
    RAISE EXCEPTION 'reclaimed worker lease was not authorized'; END IF;
  result:=public.reserve_agent_automation_provider_requests(reclaimed.organization_id,reclaimed.id,
    reclaimed.lease_token,1,'once-uncertain-provider-001');
  IF result->>'reserved'<>'false' OR result->>'reason'<>'provider_budget_already_reserved' THEN
    RAISE EXCEPTION 'worker restart could repeat an uncertain chargeable request: %',result; END IF;
  PERFORM public.finish_agent_automation_run(reclaimed.organization_id,reclaimed.id,reclaimed.lease_token,
    'failed',NULL,'{}'::jsonb,'provider_request_already_reserved');
  IF (SELECT count(*) FROM public.agent_automation_provider_budget_reservations
      WHERE organization_id=reclaimed.organization_id AND run_id=reclaimed.id)<>1 THEN
    RAISE EXCEPTION 'worker recovery duplicated its provider-budget reservation'; END IF;
END;
$restart$;
DO $revocation$
DECLARE r public.agent_automation_job_runs;
BEGIN
  SELECT r0.* INTO r FROM public.agent_automation_job_runs r0
   JOIN public.agent_automation_jobs j ON j.organization_id=r0.organization_id AND j.id=r0.job_id
   WHERE j.organization_id='b1000000-0000-4000-8000-000000000001'
     AND j.job_key='once-revocation';
  IF r.status<>'running' OR public.agent_automation_run_authorized(
       r.organization_id,r.id,r.lease_token) THEN
    RAISE EXCEPTION 'authorization revocation did not stop the claimed run'; END IF;
END;
$revocation$;
RESET ROLE;
UPDATE public.organization_memberships SET status='active'
 WHERE organization_id='b1000000-0000-4000-8000-000000000001'
   AND user_id='b2000000-0000-4000-8000-000000000003';
COMMIT;
SELECT 'AGENT_ONE_TIME_AUTH_AND_PROVIDER_SAFETY=PASS' AS result;
