-- Creates migration-30-era state to prove migration 31 safely backfills only
-- audited consumed occurrences. Disposable PostgreSQL 17 only.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
DO $fixture$
DECLARE due_at timestamptz:=pg_catalog.now()-interval '1 second';
        once_job public.agent_automation_jobs;
        manually_disabled public.agent_automation_jobs;
        queued public.agent_automation_job_runs;
BEGIN
  once_job:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'migration30-backfill-once','Migration 30 one-time backfill','Disposable test only','schedule',NULL,
    pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',due_at,'discovery_max_pages',1),
    'truelancer-discovery','Synthetic migration 30 pre-existing queue row.','b2000000-0000-4000-8000-000000000001',true,
    due_at,3,0,100,30,'migration30-backfill-job-001');
  queued:=public.enqueue_due_agent_automation_job(once_job.organization_id,once_job.id,
    pg_catalog.now(),pg_catalog.now()+interval '5 seconds');
  IF queued.status<>'queued' THEN
    RAISE EXCEPTION 'migration-30-era fixture was not created as a queued occurrence'; END IF;

  manually_disabled:=public.save_agent_automation_job(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,NULL,
    'migration30-manual-disable','Manual disable must stay unmarked','Disposable test only','schedule',NULL,
    pg_catalog.jsonb_build_object('frequency','once','timezone','UTC','run_at',due_at),
    'business-report','This occurrence was never enqueued.','b2000000-0000-4000-8000-000000000001',true,
    due_at,3,0,100,30,'migration30-manual-disable-job-01');
  PERFORM public.set_agent_automation_job_state(manually_disabled.organization_id,
    'b2000000-0000-4000-8000-000000000001',manually_disabled.id,1,'disable',NULL,
    'migration30-manual-disable-state-01');
END;
$fixture$;
-- Model a pre-existing queued row whose one-time job was manually disabled,
-- without the run_queued audit provenance produced by schedule consumption.
-- The focused auth test leases this synthetic row after provider concurrency
-- tests. Direct fixture setup is limited to the disposable owner-created DB.
RESET ROLE;
INSERT INTO public.agent_automation_job_runs(
  organization_id,job_id,scheduled_for,idempotency_key,status)
SELECT organization_id,id,(schedule_config->>'run_at')::timestamptz,'manual-disabled-once-running-001',
  'queued'
FROM public.agent_automation_jobs
WHERE organization_id='b1000000-0000-4000-8000-000000000001'
  AND job_key='migration30-manual-disable';
SET LOCAL ROLE service_role;
COMMIT;
SELECT 'MIGRATION_30_EXISTING_ONCE_FIXTURE=PASS' AS result;
