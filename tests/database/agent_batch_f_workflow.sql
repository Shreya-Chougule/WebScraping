-- Local-only Batch F workflow persistence checks. Requires the Batch B synthetic principals.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
DO $test$
DECLARE v_workflow_id uuid; resumed public.agent_workflows; step public.agent_workflow_steps;
        lease uuid:='f3000000-0000-4000-8000-000000000001'; action_execution_id uuid;
        plan_hash text:=repeat('a',64); steps jsonb:='[
          {"step_key":"search","action_id":"opportunities.search","arguments":{"query":"synthetic","limit":5}},
          {"step_key":"report","action_id":"analytics.activity_summary","arguments":{"query":"weekly","limit":5},"depends_on":["search"]}
        ]'::jsonb;
BEGIN
  IF has_table_privilege('anon','public.agent_workflows','SELECT')
     OR has_table_privilege('authenticated','public.agent_workflows','SELECT')
     OR has_table_privilege('service_role','public.agent_workflows','INSERT')
     OR has_function_privilege('authenticated','public.create_agent_workflow(uuid,uuid,text,text,text,text,text,integer,integer,jsonb)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.create_agent_workflow(uuid,uuid,text,text,text,text,text,integer,integer,jsonb)','EXECUTE') THEN
    RAISE EXCEPTION 'workflow privileges are not restricted';
  END IF;
  IF (SELECT count(*) FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
       WHERE c.relname IN ('agent_workflows','agent_workflow_steps','agent_workflow_events') AND p.polname LIKE 'agent_workflow%service_read')<>3 THEN
    RAISE EXCEPTION 'service-role read policies are missing';
  END IF;
  SELECT id INTO action_execution_id FROM public.agent_action_executions
   WHERE organization_id='b1000000-0000-4000-8000-000000000001' AND actor_user_id='b2000000-0000-4000-8000-000000000003'
     AND action_id='opportunities.search' AND status='completed' LIMIT 1;
  IF action_execution_id IS NULL THEN RAISE EXCEPTION 'completed Batch B action fixture is missing'; END IF;
  BEGIN
    PERFORM public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
      'business-report','Atomic rollback','Synthetic rollback check.',repeat('9',64),'agent-batchf-atomic-rollback-0001',5,30,
      '[{"step_key":"first","action_id":"opportunities.search","arguments":{"query":"synthetic","limit":5}},{"step_key":"second","action_id":"analytics.activity_summary","arguments":{"query":"synthetic","limit":5},"depends_on":["first"],"each_binding":[]}]'::jsonb);
    RAISE EXCEPTION 'invalid step unexpectedly committed workflow data';
  EXCEPTION WHEN check_violation THEN NULL; END;
  IF EXISTS(SELECT 1 FROM public.agent_workflows WHERE idempotency_key='agent-batchf-atomic-rollback-0001') THEN
    RAISE EXCEPTION 'failed workflow creation left partial records';
  END IF;
  resumed:=public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'business-report','Synthetic workflow','Review synthetic reporting data.',plan_hash,'agent-batchf-idempotent-0001',5,30,steps);
  v_workflow_id:=resumed.id;
  IF resumed.status<>'queued' THEN RAISE EXCEPTION 'workflow was not queued'; END IF;
  IF (public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'business-report','Synthetic workflow','Review synthetic reporting data.',plan_hash,'agent-batchf-idempotent-0001',5,30,steps)).id<>v_workflow_id THEN
    RAISE EXCEPTION 'same workflow idempotency key did not return prior record';
  END IF;
  BEGIN
    PERFORM public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
      'business-report','Synthetic workflow','Changed request.',repeat('b',64),'agent-batchf-idempotent-0001',5,30,steps);
    RAISE EXCEPTION 'changed workflow payload unexpectedly reused idempotency key';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    PERFORM public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
      'business-report','Synthetic workflow','Review synthetic reporting data.',plan_hash,'agent-batchf-idempotent-0001',5,30,
      '[{"step_key":"search","action_id":"opportunities.search","arguments":{"query":"changed","limit":5}},{"step_key":"report","action_id":"analytics.activity_summary","arguments":{"query":"weekly synthetic","limit":5},"depends_on":["search"]}]'::jsonb);
    RAISE EXCEPTION 'changed step arguments unexpectedly reused idempotency key';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    PERFORM public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000006',
      'business-report','Cross-tenant','Forbidden.',repeat('c',64),'agent-batchf-cross-tenant-0001',5,30,steps);
    RAISE EXCEPTION 'cross-organization workflow creation unexpectedly succeeded';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  resumed:=public.claim_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,lease,30);
  IF resumed.status<>'running' OR resumed.lease_token<>lease THEN RAISE EXCEPTION 'workflow lease was not claimed'; END IF;
  BEGIN
    PERFORM public.claim_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,'f3000000-0000-4000-8000-000000000002',30);
    RAISE EXCEPTION 'duplicate active workflow claim unexpectedly succeeded';
  EXCEPTION WHEN serialization_failure THEN NULL; END;
  BEGIN
    PERFORM public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,lease,'search',9,'running',NULL,0,'[]'::jsonb,NULL,NULL,NULL);
    RAISE EXCEPTION 'stale workflow step version unexpectedly updated';
  EXCEPTION WHEN serialization_failure THEN NULL; END;
  IF (SELECT s.version FROM public.agent_workflow_steps s WHERE s.organization_id='b1000000-0000-4000-8000-000000000001'
       AND s.workflow_id=(SELECT w.id FROM public.agent_workflows w WHERE w.idempotency_key='agent-batchf-idempotent-0001') AND s.step_key='search')<>1 THEN
    RAISE EXCEPTION 'failed stale update modified the persisted workflow step'; END IF;
  step:=public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,lease,'search',1,'running',NULL,0,'[]'::jsonb,NULL,NULL,NULL);
  step:=public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,lease,'search',2,'completed',action_execution_id,0,'[]'::jsonb,'{"status":"completed"}'::jsonb,NULL,NULL);
  IF step.status<>'completed' OR action_execution_id<>ALL(step.action_execution_ids) THEN RAISE EXCEPTION 'action ledger link was not persisted'; END IF;
  step:=public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,lease,'report',1,'skipped',NULL,0,'[]'::jsonb,NULL,'dependency_unavailable','A dependent capability is unavailable.');
  resumed:=public.finish_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',v_workflow_id,lease,'completed','{"test":"local"}'::jsonb);
  IF resumed.status<>'completed' OR resumed.completed_at IS NULL THEN RAISE EXCEPTION 'workflow completion was not recorded'; END IF;
  IF (SELECT count(*) FROM public.agent_workflow_events e WHERE e.organization_id=resumed.organization_id AND e.workflow_id=resumed.id)<6 THEN RAISE EXCEPTION 'workflow audit events are incomplete'; END IF;

  -- A running pause is cooperative; cancellation leaves completed work intact and cancels only remaining steps.
  resumed:=public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'business-report','Pause test','Synthetic pause test.',repeat('d',64),'agent-batchf-pause-0001',5,30,
    '[{"step_key":"search","action_id":"opportunities.search","arguments":{"query":"synthetic","limit":5}}]'::jsonb);
  resumed:=public.claim_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,'f3000000-0000-4000-8000-000000000003',30);
  resumed:=public.request_agent_workflow_pause('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id);
  IF resumed.pause_requested IS DISTINCT FROM true THEN RAISE EXCEPTION 'running workflow pause request was not persisted'; END IF;
  resumed:=public.finish_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'paused','{}'::jsonb);
  IF resumed.status<>'paused' THEN RAISE EXCEPTION 'workflow pause was not finalized'; END IF;

  resumed:=public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'business-report','Cancel test','Synthetic cancellation test.',repeat('f',64),'agent-batchf-cancel-0001',5,30,
    '[{"step_key":"search","action_id":"opportunities.search","arguments":{"query":"synthetic","limit":5}}]'::jsonb);
  resumed:=public.claim_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,'f3000000-0000-4000-8000-000000000005',30);
  resumed:=public.cancel_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id);
  IF resumed.cancel_requested IS DISTINCT FROM true THEN RAISE EXCEPTION 'running workflow cancellation request was not recorded'; END IF;
  PERFORM public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'search',1,'cancelled',NULL,0,'[]'::jsonb,NULL,'workflow_cancelled','No action was run.');
  resumed:=public.finish_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'cancelled','{}'::jsonb);
  IF resumed.status<>'cancelled' OR (SELECT s.status FROM public.agent_workflow_steps s WHERE s.workflow_id=resumed.id AND s.step_key='search')<>'cancelled' THEN
    RAISE EXCEPTION 'running workflow cancellation did not close pending work'; END IF;

  resumed:=public.create_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'business-report','Retry test','Synthetic retry test.',repeat('e',64),'agent-batchf-retry-0001',5,30,steps);
  resumed:=public.claim_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,'f3000000-0000-4000-8000-000000000004',30);
  PERFORM public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'search',1,'running',NULL,0,'[]'::jsonb,NULL,NULL,NULL);
  PERFORM public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'search',2,'failed',NULL,0,'[]'::jsonb,NULL,'handler_failed','Synthetic failure.');
  PERFORM public.update_agent_workflow_step('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'report',1,'skipped',NULL,0,'[]'::jsonb,NULL,'dependency_not_completed','A dependency failed.');
  resumed:=public.finish_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id,resumed.lease_token,'failed','{}'::jsonb);
  resumed:=public.retry_agent_workflow('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',resumed.id);
  IF resumed.status<>'queued' OR (SELECT count(*) FROM public.agent_workflow_steps s WHERE s.workflow_id=resumed.id AND s.status='planned' AND s.iteration_cursor=1)<>2 THEN
    RAISE EXCEPTION 'eligible failed steps were not safely prepared for retry'; END IF;
END;
$test$;
RESET ROLE;
COMMIT;
SELECT 'AGENT_BATCH_F_WORKFLOW_PERSISTENCE=PASS' AS result;
