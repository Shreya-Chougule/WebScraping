-- Local-only Batch G assertions. Requires migrations 1-24 and Batch B/F fixtures.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
DO $test$
DECLARE settings public.agent_automation_organization_settings;
        scheduled public.agent_automation_jobs; event_job public.agent_automation_jobs;
        retry_job public.agent_automation_jobs; run_row public.agent_automation_job_runs;
        event_run public.agent_automation_job_runs; manual_run public.agent_automation_job_runs;
        event_row public.agent_automation_events; made integer; replay public.agent_automation_job_runs;
        before_count integer;
BEGIN
  IF has_table_privilege('anon','public.agent_automation_jobs','SELECT')
     OR has_table_privilege('authenticated','public.agent_automation_jobs','SELECT')
     OR has_table_privilege('service_role','public.agent_automation_jobs','UPDATE')
     OR has_function_privilege('authenticated','public.save_agent_automation_job(uuid,uuid,integer,uuid,text,text,text,text,text,jsonb,text,text,uuid,boolean,timestamp with time zone,integer,integer,integer,integer,text)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.save_agent_automation_job(uuid,uuid,integer,uuid,text,text,text,text,text,jsonb,text,text,uuid,boolean,timestamp with time zone,integer,integer,integer,integer,text)','EXECUTE') THEN
    RAISE EXCEPTION 'automation privilege boundary failed';
  END IF;

  settings:=public.save_agent_automation_organization_settings(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    true,false,false,20,2,0,'UTC','{}'::jsonb,'agent-g-settings-create-01');
  IF settings.version<>1 OR settings.enabled IS DISTINCT FROM true THEN RAISE EXCEPTION 'organization settings create failed'; END IF;
  IF (public.save_agent_automation_organization_settings(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    true,false,false,20,2,0,'UTC','{}'::jsonb,'agent-g-settings-create-01')).version<>1 THEN
    RAISE EXCEPTION 'settings idempotency did not return original version'; END IF;
  BEGIN
    PERFORM public.save_agent_automation_organization_settings(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',1,
      true,false,false,20,2,0,'UTC','{}'::jsonb,'agent-g-settings-unauth-01');
    RAISE EXCEPTION 'non-admin organization settings write unexpectedly succeeded';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN
    PERFORM public.save_agent_automation_organization_settings(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',1,
      true,false,false,20,2,0,'Not/AZone','{}'::jsonb,'agent-g-settings-badzone-01');
    RAISE EXCEPTION 'invalid timezone unexpectedly succeeded';
  EXCEPTION WHEN invalid_parameter_value THEN NULL; END;

  PERFORM public.set_agent_automation_global_state('b2000000-0000-4000-8000-000000000001',true,false,NULL);
  scheduled:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'batch-g-scheduled','Synthetic scheduled read workflow','Disposable test only','schedule',NULL,'{}'::jsonb,
    'business-report','Summarize synthetic test activity.','b2000000-0000-4000-8000-000000000003',true,
    pg_catalog.now()-interval '1 second',2,1,10,30,'agent-g-job-schedule-01');
  IF scheduled.state<>'enabled' OR scheduled.enabled IS DISTINCT FROM true THEN RAISE EXCEPTION 'scheduled job not persisted'; END IF;
  run_row:=public.enqueue_due_agent_automation_job(scheduled.organization_id,scheduled.id,pg_catalog.now(),pg_catalog.now()+interval '1 day');
  IF run_row.status<>'queued' OR run_row.scheduled_for IS NULL THEN RAISE EXCEPTION 'due schedule was not queued'; END IF;
  SELECT * INTO replay FROM public.agent_automation_job_runs WHERE id=run_row.id;
  IF replay.idempotency_key<>run_row.idempotency_key THEN RAISE EXCEPTION 'scheduled occurrence key missing'; END IF;

  event_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'batch-g-event','Synthetic event workflow','Disposable test only','event','opportunity.qualified','{}'::jsonb,
    'business-report','Summarize a synthetic qualified opportunity event.','b2000000-0000-4000-8000-000000000003',true,
    NULL,2,0,10,30,'agent-g-job-event-01');
  event_row:=public.emit_agent_automation_event(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    'opportunity.qualified','synthetic-record-01','agent-g-event-once-01');
  IF (public.emit_agent_automation_event(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    'opportunity.qualified','synthetic-record-01','agent-g-event-once-01')).id<>event_row.id THEN
    RAISE EXCEPTION 'event idempotency failed'; END IF;
  BEGIN
    PERFORM public.emit_agent_automation_event(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
      'deal.updated','synthetic-record-02','agent-g-event-once-01');
    RAISE EXCEPTION 'changed event idempotency payload was accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  made:=public.materialize_agent_automation_event(event_row.id,10);
  IF made<>1 OR (SELECT count(*) FROM public.agent_automation_job_runs WHERE source_event_id=event_row.id)<>1 THEN
    RAISE EXCEPTION 'event was not atomically materialized once'; END IF;
  IF public.materialize_agent_automation_event(event_row.id,10)<>0 THEN RAISE EXCEPTION 'event materialized twice'; END IF;

  event_job:=public.set_agent_automation_job_state(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    event_job.id,1,'pause',NULL,'agent-g-job-pause-01');
  IF event_job.state<>'paused' OR event_job.version<>2 THEN RAISE EXCEPTION 'job pause transition failed'; END IF;
  event_job:=public.set_agent_automation_job_state(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    event_job.id,1,'pause',NULL,'agent-g-job-pause-01');
  IF event_job.version<>2 THEN RAISE EXCEPTION 'job state retry was not idempotent'; END IF;
  BEGIN
    PERFORM public.set_agent_automation_job_state(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
      event_job.id,1,'disable',NULL,'agent-g-job-pause-01');
    RAISE EXCEPTION 'changed job state idempotency payload was accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  event_job:=public.set_agent_automation_job_state(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    event_job.id,2,'resume',NULL,'agent-g-job-resume-01');
  IF event_job.state<>'enabled' OR event_job.version<>3 THEN RAISE EXCEPTION 'job resume transition failed'; END IF;
  BEGIN
    PERFORM public.save_agent_automation_job(
      'b1000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000001',0,NULL,
      'batch-g-cross-tenant','Cross tenant','Forbidden','event','deal.updated','{}'::jsonb,
      'business-report','Cross tenant request.','b2000000-0000-4000-8000-000000000001',false,NULL,2,0,10,30,'agent-g-cross-tenant-01');
    RAISE EXCEPTION 'cross-organization automation write unexpectedly succeeded';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;

  run_row:=public.claim_agent_automation_run(scheduled.organization_id,run_row.id,'a3000000-0000-4000-8000-000000000001',30);
  IF run_row.status<>'running' OR run_row.lease_token<>'a3000000-0000-4000-8000-000000000001' THEN RAISE EXCEPTION 'run lease claim failed'; END IF;
  IF NOT public.agent_automation_run_authorized(run_row.organization_id,run_row.id,run_row.lease_token) THEN
    RAISE EXCEPTION 'active run mandate unexpectedly denied'; END IF;
  BEGIN
    PERFORM public.claim_agent_automation_run(run_row.organization_id,run_row.id,'a3000000-0000-4000-8000-000000000002',30);
    RAISE EXCEPTION 'active lease was claimed twice';
  EXCEPTION WHEN serialization_failure THEN NULL; END;
  run_row:=public.finish_agent_automation_run(run_row.organization_id,run_row.id,run_row.lease_token,'completed',NULL,'{"steps_completed":0}'::jsonb,NULL);
  IF run_row.status<>'completed' OR run_row.completed_at IS NULL THEN RAISE EXCEPTION 'run completion was not persisted'; END IF;

  retry_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'batch-g-retry','Synthetic retry workflow','Disposable test only','schedule',NULL,'{}'::jsonb,
    'business-report','Retry a synthetic test failure.','b2000000-0000-4000-8000-000000000003',true,
    pg_catalog.now()-interval '1 second',1,1,10,30,'agent-g-job-retry-01');
  run_row:=public.enqueue_due_agent_automation_job(retry_job.organization_id,retry_job.id,pg_catalog.now(),pg_catalog.now()+interval '1 day');
  run_row:=public.claim_agent_automation_run(run_row.organization_id,run_row.id,'a3000000-0000-4000-8000-000000000003',30);
  run_row:=public.finish_agent_automation_run(run_row.organization_id,run_row.id,run_row.lease_token,'failed',NULL,NULL,'synthetic_failure');
  IF run_row.status<>'queued' OR run_row.attempt_count<>1 OR run_row.next_attempt_at<=pg_catalog.now() THEN
    RAISE EXCEPTION 'bounded failure retry was not backoff queued'; END IF;
  BEGIN
    PERFORM public.claim_agent_automation_run(run_row.organization_id,run_row.id,'a3000000-0000-4000-8000-000000000004',30);
    RAISE EXCEPTION 'retry bypassed its backoff';
  EXCEPTION WHEN serialization_failure THEN NULL; END;

  -- No partial row or audit remains when validation aborts a setting mutation.
  SELECT count(*) INTO before_count FROM public.agent_automation_history WHERE organization_id='b1000000-0000-4000-8000-000000000001';
  BEGIN
    PERFORM public.save_agent_automation_organization_settings(
      'b1000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000005',0,
      true,false,false,20,2,0,'Not/AZone','{}'::jsonb,'agent-g-rollback-01');
  EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
  IF EXISTS(SELECT 1 FROM public.agent_automation_organization_settings WHERE organization_id='b1000000-0000-4000-8000-000000000002')
     OR (SELECT count(*) FROM public.agent_automation_history WHERE organization_id='b1000000-0000-4000-8000-000000000001')<>before_count THEN
    RAISE EXCEPTION 'failed operation left partial persistence'; END IF;

  event_run:=public.claim_agent_automation_run(event_job.organization_id,
    (SELECT id FROM public.agent_automation_job_runs WHERE source_event_id=event_row.id),
    'a3000000-0000-4000-8000-000000000010',5);
  PERFORM pg_catalog.pg_sleep(5.1);
  event_run:=public.claim_agent_automation_run(event_run.organization_id,event_run.id,
    'a3000000-0000-4000-8000-000000000011',30);
  IF event_run.attempt_count<>2 THEN RAISE EXCEPTION 'expired lease was not recovered'; END IF;

  -- Configuration changes revoke an active run at the next safe boundary.
  settings:=public.save_agent_automation_organization_settings(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',1,
    true,true,false,20,2,0,'UTC','{}'::jsonb,'agent-g-pause-org-01');
  IF settings.version<>2 THEN RAISE EXCEPTION 'settings version did not advance'; END IF;
  IF public.agent_automation_run_authorized(event_run.organization_id,event_run.id,event_run.lease_token) THEN
    RAISE EXCEPTION 'organization pause did not revoke a running worker'; END IF;
  event_run:=public.finish_agent_automation_run(event_run.organization_id,event_run.id,event_run.lease_token,'paused',NULL,'{}'::jsonb,NULL);
  IF event_run.status<>'paused' THEN RAISE EXCEPTION 'safe-boundary pause was not persisted'; END IF;
  settings:=public.save_agent_automation_organization_settings(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',2,
    true,false,false,20,2,0,'UTC','{}'::jsonb,'agent-g-resume-org-01');
  event_run:=public.claim_agent_automation_run(event_run.organization_id,event_run.id,
    'a3000000-0000-4000-8000-000000000012',30);
  PERFORM public.set_agent_automation_global_state('b2000000-0000-4000-8000-000000000001',false,true,'Local test stop');
  IF public.agent_automation_run_authorized(event_run.organization_id,event_run.id,event_run.lease_token) THEN
    RAISE EXCEPTION 'global emergency stop did not revoke a running worker'; END IF;
  event_run:=public.finish_agent_automation_run(event_run.organization_id,event_run.id,event_run.lease_token,'paused',NULL,'{}'::jsonb,NULL);
  PERFORM public.set_agent_automation_global_state('b2000000-0000-4000-8000-000000000001',true,false,NULL);
  manual_run:=public.enqueue_manual_agent_automation_job(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    event_job.id,'agent-g-manual-run-01');
  IF manual_run.status<>'queued' THEN RAISE EXCEPTION 'manual run was not queued'; END IF;
  IF (public.enqueue_manual_agent_automation_job(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    event_job.id,'agent-g-manual-run-01')).id<>manual_run.id THEN RAISE EXCEPTION 'manual run was not idempotent'; END IF;
  manual_run:=public.cancel_agent_automation_run(event_job.organization_id,'b2000000-0000-4000-8000-000000000001',
    manual_run.id,'queued','agent-g-cancel-01');
  IF manual_run.status<>'cancelled' OR manual_run.completed_at IS NULL THEN RAISE EXCEPTION 'queued run cancellation failed'; END IF;
  IF (SELECT count(*) FROM public.agent_automation_global_history)<3 THEN RAISE EXCEPTION 'global stop audit history is missing'; END IF;
  IF (SELECT count(*) FROM public.agent_automation_history WHERE organization_id='b1000000-0000-4000-8000-000000000001')<10 THEN
    RAISE EXCEPTION 'organization automation audit history is incomplete'; END IF;
END;
$test$;
RESET ROLE;
COMMIT;
SELECT 'AGENT_BATCH_G_AUTOMATION_PERSISTENCE_SECURITY_RETRY_AUDIT=PASS' AS result;
