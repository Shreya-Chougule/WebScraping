-- Disposable PostgreSQL 17 only. Exercises migration 29 using Batch G fixtures.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
DO $test$
DECLARE settings_row public.agent_automation_organization_settings;
        job_row public.agent_automation_jobs;
        run_row public.agent_automation_job_runs;
        reservation jsonb;
        run_a public.agent_automation_job_runs;
        run_b public.agent_automation_job_runs;
        rollback_job public.agent_automation_jobs;
        rollback_run public.agent_automation_job_runs;
        concurrent_job_a public.agent_automation_jobs;
        concurrent_job_b public.agent_automation_jobs;
        concurrent_run_a public.agent_automation_job_runs;
        concurrent_run_b public.agent_automation_job_runs;
BEGIN
  settings_row:=public.save_agent_automation_organization_settings(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    (SELECT version FROM public.agent_automation_organization_settings WHERE organization_id='b1000000-0000-4000-8000-000000000001'),
    true,false,false,1000,2,7,'UTC','{}'::jsonb,'provider-budget-test-settings-01');
  IF settings_row.provider_request_budget<>7 THEN RAISE EXCEPTION 'provider budget setting was not saved'; END IF;
  IF NOT settings_row.enabled OR settings_row.paused OR settings_row.emergency_stopped
     OR settings_row.daily_execution_budget<>1000 OR settings_row.max_concurrent_runs<>2 THEN
    RAISE EXCEPTION 'provider budget test did not open the synthetic organization gates: %',
      pg_catalog.to_jsonb(settings_row);
  END IF;
  PERFORM public.set_agent_automation_global_state('b2000000-0000-4000-8000-000000000001',true,false,NULL);

  job_row:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'provider-budget-primary','Provider budget test','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC","discovery_max_pages":2}'::jsonb,
    'truelancer-discovery','Discover Truelancer listings; fetch 2 pages.','b2000000-0000-4000-8000-000000000001',true,
    pg_catalog.now()-interval '1 minute',3,1,10,30,'provider-budget-job-primary-01');
  run_row:=public.enqueue_due_agent_automation_job(job_row.organization_id,job_row.id,
    pg_catalog.now(),pg_catalog.now()+interval '3650 days');
  run_row:=public.claim_agent_automation_run(run_row.organization_id,run_row.id,
    'a3000000-0000-4000-8000-000000000031',30);
  run_a:=run_row;
  reservation:=public.reserve_agent_automation_provider_requests(
    run_row.organization_id,run_row.id,run_row.lease_token,2,'provider-budget-run-primary-01');
  IF reservation->>'reserved'<>'true' OR (reservation->>'request_count')::integer<>4 THEN
    RAISE EXCEPTION 'maximum retry budget was not reserved conservatively: %',reservation; END IF;
  reservation:=public.reserve_agent_automation_provider_requests(
    run_row.organization_id,run_row.id,run_row.lease_token,2,'provider-budget-run-primary-01');
  IF reservation->>'reserved'<>'false' OR reservation->>'reason'<>'provider_budget_already_reserved'
     OR reservation->>'idempotent_replay'<>'true' THEN
    RAISE EXCEPTION 'chargeable request reservation replay was not blocked: %',reservation; END IF;
  BEGIN
    PERFORM public.reserve_agent_automation_provider_requests(
      run_row.organization_id,run_row.id,run_row.lease_token,1,'provider-budget-run-primary-01');
    RAISE EXCEPTION 'changed page count reused an idempotency key';
  EXCEPTION WHEN unique_violation THEN NULL; END;

  job_row:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'provider-budget-second','Provider budget second','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC","discovery_max_pages":2}'::jsonb,
    'truelancer-discovery','Discover Truelancer listings; fetch 2 pages.','b2000000-0000-4000-8000-000000000001',true,
    pg_catalog.now()-interval '1 minute',3,0,10,30,'provider-budget-job-second-01');
  run_row:=public.enqueue_due_agent_automation_job(job_row.organization_id,job_row.id,
    pg_catalog.now(),pg_catalog.now()+interval '3650 days');
  run_row:=public.claim_agent_automation_run(run_row.organization_id,run_row.id,
    'a3000000-0000-4000-8000-000000000032',30);
  run_b:=run_row;
  reservation:=public.reserve_agent_automation_provider_requests(
    run_row.organization_id,run_row.id,run_row.lease_token,2,'provider-budget-run-second-01');
  IF reservation->>'reserved'<>'true' OR (reservation->>'request_count')::integer<>2 THEN
    RAISE EXCEPTION 'second bounded reservation failed: %',reservation; END IF;
  PERFORM public.finish_agent_automation_run(run_a.organization_id,run_a.id,run_a.lease_token,
    'completed',NULL,'{}'::jsonb,NULL);
  PERFORM public.finish_agent_automation_run(run_b.organization_id,run_b.id,run_b.lease_token,
    'completed',NULL,'{}'::jsonb,NULL);

  job_row:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'provider-budget-third','Provider budget third','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC","discovery_max_pages":2}'::jsonb,
    'truelancer-discovery','Discover Truelancer listings; fetch 2 pages.','b2000000-0000-4000-8000-000000000001',true,
    pg_catalog.now()-interval '1 minute',3,0,10,30,'provider-budget-job-third-01');
  run_row:=public.enqueue_due_agent_automation_job(job_row.organization_id,job_row.id,
    pg_catalog.now(),pg_catalog.now()+interval '3650 days');
  run_row:=public.claim_agent_automation_run(run_row.organization_id,run_row.id,
    'a3000000-0000-4000-8000-000000000033',30);
  reservation:=public.reserve_agent_automation_provider_requests(
    run_row.organization_id,run_row.id,run_row.lease_token,2,'provider-budget-run-third-01');
  IF reservation->>'reserved'<>'false' OR reservation->>'reason'<>'daily_provider_budget_exhausted' THEN
    RAISE EXCEPTION 'daily provider budget was exceeded: %',reservation; END IF;
  PERFORM public.finish_agent_automation_run(run_row.organization_id,run_row.id,run_row.lease_token,
    'failed',NULL,NULL,'provider_budget_exhausted');

  IF public.reserve_agent_automation_provider_requests(
       'b1000000-0000-4000-8000-000000000002',run_row.id,run_row.lease_token,2,
       'provider-budget-cross-tenant-01')->>'reserved'<>'false' THEN
    RAISE EXCEPTION 'cross-organization run reservation was accepted'; END IF;
  IF (SELECT pg_catalog.sum(request_count) FROM public.agent_automation_provider_budget_reservations
      WHERE organization_id='b1000000-0000-4000-8000-000000000001'
        AND usage_date=(pg_catalog.now() AT TIME ZONE 'UTC')::date)<>6 THEN
    RAISE EXCEPTION 'daily reservation ledger has incorrect usage'; END IF;

  -- An exception rolls the reservation insert back atomically.
  rollback_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'provider-budget-rollback','Provider budget rollback','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC","discovery_max_pages":1}'::jsonb,
    'truelancer-discovery','Discover one page.','b2000000-0000-4000-8000-000000000001',true,
    pg_catalog.now()-interval '1 minute',3,0,10,30,'provider-budget-job-rollback-01');
  rollback_run:=public.enqueue_due_agent_automation_job(rollback_job.organization_id,rollback_job.id,
    pg_catalog.now(),pg_catalog.now()+interval '3650 days');
  rollback_run:=public.claim_agent_automation_run(rollback_run.organization_id,rollback_run.id,
    'a3000000-0000-4000-8000-000000000034',30);
  BEGIN
    PERFORM public.reserve_agent_automation_provider_requests(
      rollback_run.organization_id,rollback_run.id,rollback_run.lease_token,1,
      'provider-budget-run-rollback-01');
    RAISE EXCEPTION 'rollback the nested reservation';
  EXCEPTION WHEN raise_exception THEN NULL; END;
  IF EXISTS (SELECT 1 FROM public.agent_automation_provider_budget_reservations
      WHERE organization_id=rollback_run.organization_id AND run_id=rollback_run.id) THEN
    RAISE EXCEPTION 'rolled-back provider reservation persisted'; END IF;
  PERFORM public.finish_agent_automation_run(rollback_run.organization_id,rollback_run.id,rollback_run.lease_token,
    'completed',NULL,'{}'::jsonb,NULL);

  -- Leave one request in the daily budget. A separate runner races two
  -- distinct, already-authorized run leases for that final request.
  concurrent_job_a:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'provider-budget-race-a','Provider budget race A','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC","discovery_max_pages":1}'::jsonb,
    'truelancer-discovery','Discover one page.','b2000000-0000-4000-8000-000000000001',true,
    pg_catalog.now()-interval '1 minute',3,0,10,30,'provider-budget-job-race-a-01');
  concurrent_job_b:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'provider-budget-race-b','Provider budget race B','Disposable test only','schedule',NULL,
    '{"frequency":"daily","time_of_day":"09:00","timezone":"UTC","discovery_max_pages":1}'::jsonb,
    'truelancer-discovery','Discover one page.','b2000000-0000-4000-8000-000000000001',true,
    pg_catalog.now()-interval '1 minute',3,0,1,30,'provider-budget-job-race-b-01');
  concurrent_run_a:=public.enqueue_due_agent_automation_job(concurrent_job_a.organization_id,concurrent_job_a.id,
    pg_catalog.now(),pg_catalog.now()+interval '3650 days');
  IF concurrent_run_a.id IS NULL THEN
    RAISE EXCEPTION 'provider budget race A was not enqueued: org settings %, job %',
      (SELECT pg_catalog.to_jsonb(s) FROM public.agent_automation_organization_settings s
       WHERE s.organization_id=concurrent_job_a.organization_id),
      pg_catalog.to_jsonb(concurrent_job_a);
  END IF;
  concurrent_run_b:=public.enqueue_due_agent_automation_job(concurrent_job_b.organization_id,concurrent_job_b.id,
    pg_catalog.now(),pg_catalog.now()+interval '3650 days');
  IF concurrent_run_b.id IS NULL THEN
    RAISE EXCEPTION 'provider budget race B was not enqueued: org settings %, job %',
      (SELECT pg_catalog.to_jsonb(s) FROM public.agent_automation_organization_settings s
       WHERE s.organization_id=concurrent_job_b.organization_id),
      pg_catalog.to_jsonb(concurrent_job_b);
  END IF;
  concurrent_run_a:=public.claim_agent_automation_run(concurrent_run_a.organization_id,concurrent_run_a.id,
    'a3000000-0000-4000-8000-000000000041',30);
  concurrent_run_b:=public.claim_agent_automation_run(concurrent_run_b.organization_id,concurrent_run_b.id,
    'a3000000-0000-4000-8000-000000000042',30);
  IF concurrent_run_a.status<>'running' OR concurrent_run_b.status<>'running' THEN
    RAISE EXCEPTION 'concurrent budget runs were not both independently claimed'; END IF;
END;
$test$;
RESET ROLE;
COMMIT;
SELECT 'AGENT_PROVIDER_DAILY_BUDGET_RESERVATIONS=PASS' AS result;

SELECT job.job_key||'|'||run.id||'|'||run.lease_token
FROM public.agent_automation_jobs job
JOIN public.agent_automation_job_runs run
  ON run.organization_id=job.organization_id AND run.job_id=job.id
WHERE job.organization_id='b1000000-0000-4000-8000-000000000001'
  AND job.job_key IN ('provider-budget-race-a','provider-budget-race-b')
ORDER BY job.job_key;
