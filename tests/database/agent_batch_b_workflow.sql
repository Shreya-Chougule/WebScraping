-- Local-only Batch B workflow assertions for migrations 17 and 18.
-- Run only in the fresh disposable PG17 rehearsal database.
\set ON_ERROR_STOP on

BEGIN;
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('b1000000-0000-4000-8000-000000000001','agent-b-test-a','Synthetic agent test A','active'),
 ('b1000000-0000-4000-8000-000000000002','agent-b-test-b','Synthetic agent test B','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('b2000000-0000-4000-8000-000000000001','agent-admin-a@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000002','agent-manager@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000003','agent-employee@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000004','agent-viewer@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000005','agent-admin-b@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000006','agent-other-org-admin@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000002','team_manager','active','invitation','b2000000-0000-4000-8000-000000000001'),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003','employee','active','invitation','b2000000-0000-4000-8000-000000000001'),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000004','viewer','active','invitation','b2000000-0000-4000-8000-000000000001'),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000005','admin','active','invitation','b2000000-0000-4000-8000-000000000001'),
 ('b1000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000006','admin','active','owner_bootstrap',NULL);

SET LOCAL ROLE service_role;
DO $test$
DECLARE policy public.organization_agent_action_policies;
        automation public.organization_agent_automation_policies;
        execution public.agent_action_executions;
        approval public.agent_action_approvals;
        approval_id uuid;
        execution_id uuid;
        lease uuid;
        qualification_approval_id uuid;
        expired_count integer;
        observed_approval_status text;
        observed_execution_status text;
BEGIN
  IF has_table_privilege('anon','public.agent_action_executions','SELECT')
     OR has_table_privilege('authenticated','public.agent_action_executions','SELECT')
     OR has_table_privilege('service_role','public.agent_action_executions','INSERT')
     OR has_function_privilege('anon','public.decide_agent_action_approval(uuid,uuid,uuid,text,text)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.decide_agent_action_approval(uuid,uuid,uuid,text,text)','EXECUTE') THEN
    RAISE EXCEPTION 'direct privileges are not restricted';
  END IF;

  EXECUTE 'SET LOCAL ROLE service_role';
  policy:=public.save_organization_agent_action_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    'opportunities.search',true,'approval_required',ARRAY['admin','team_manager','employee'],ARRAY['admin'],'agent-policy-create-0001');
  IF policy.version<>1 THEN RAISE EXCEPTION 'policy version did not start at one'; END IF;

  BEGIN
    PERFORM public.save_organization_agent_action_policy(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',1,
      'opportunities.search',true,'automatic',ARRAY['employee'],ARRAY[]::text[],'agent-policy-unauthorized-01');
    RAISE EXCEPTION 'non-admin policy write unexpectedly succeeded';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN
    PERFORM public.save_organization_agent_action_policy(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
      'opportunities.assign',true,'automatic',ARRAY['admin'],ARRAY[]::text[],'agent-policy-unsafe-auto-01');
    RAISE EXCEPTION 'unverified mutation unexpectedly became automatic';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN
    PERFORM public.save_organization_agent_action_policy(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
      'opportunities.search',true,'automatic',ARRAY['admin'],ARRAY['admin'],'agent-policy-unsafe-approver-01');
    RAISE EXCEPTION 'automatic policy with approval roles unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  IF (SELECT count(*) FROM public.organization_agent_action_policy_history WHERE organization_id='b1000000-0000-4000-8000-000000000001')<>1 THEN
    RAISE EXCEPTION 'failed policy writes created history';
  END IF;

  automation:=public.save_organization_agent_automation_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    'read-only-summary',true,ARRAY['opportunities.search','analytics.activity_summary'],'{"interval":"daily"}'::jsonb,'agent-auto-policy-0001');
  IF automation.enabled IS DISTINCT FROM true OR automation.operationally_active IS DISTINCT FROM false THEN
    RAISE EXCEPTION 'automation policy configuration enabled execution unexpectedly';
  END IF;
  BEGIN
    PERFORM public.save_organization_agent_automation_policy(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',1,
      'external-outreach',true,ARRAY['communication.dispatch'],'{}'::jsonb,'agent-auto-policy-unsafe-01');
    RAISE EXCEPTION 'unsupported external action was permitted in automation';
  EXCEPTION WHEN invalid_parameter_value THEN NULL; END;

  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-approval-pending-0001',repeat('a',64),
    '{"query":"synthetic opportunities","limit":5}'::jsonb,true,'[]'::jsonb,
    'Read records visible to the requester; no records will be changed.',pg_catalog.now()+interval '1 day');
  execution_id:=execution.id;
  SELECT a.id INTO approval_id FROM public.agent_action_approvals a WHERE a.execution_id=execution.id;
  IF execution.status<>'awaiting_approval' OR approval_id IS NULL THEN RAISE EXCEPTION 'approval request was not persisted'; END IF;
  IF (public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-approval-pending-0001',repeat('a',64),
    '{"query":"synthetic opportunities","limit":5}'::jsonb,true,'[]'::jsonb,
    'Read records visible to the requester; no records will be changed.',pg_catalog.now()+interval '1 day')).id<>execution_id THEN
    RAISE EXCEPTION 'same idempotency key did not return the original execution';
  END IF;
  BEGIN
    PERFORM public.create_agent_action_execution(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
      'opportunities.search','read_only_retrieval',false,'agent-approval-pending-0001',repeat('b',64),
      '{"query":"different payload"}'::jsonb,true,'[]'::jsonb,'Changed request.',pg_catalog.now()+interval '1 day');
    RAISE EXCEPTION 'changed idempotency payload unexpectedly accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    PERFORM public.create_agent_action_execution(
      'b1000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000003',
      'opportunities.search','read_only_retrieval',false,'agent-cross-tenant-0001',repeat('c',64),
      '{"query":"other tenant"}'::jsonb,true,'[]'::jsonb,'Cross tenant attempt.',pg_catalog.now()+interval '1 day');
    RAISE EXCEPTION 'cross-organization execution unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN
    PERFORM public.create_agent_action_execution(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000004',
      'opportunities.search','read_only_retrieval',false,'agent-viewer-denied-0001',repeat('d',64),
      '{"query":"viewer attempt"}'::jsonb,true,'[]'::jsonb,'Unauthorized role.',pg_catalog.now()+interval '1 day');
    RAISE EXCEPTION 'viewer action request unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN
    PERFORM public.decide_agent_action_approval('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000002',approval_id,'approved',NULL);
    RAISE EXCEPTION 'manager outside approver roles unexpectedly approved';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  approval:=public.decide_agent_action_approval('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',approval_id,'approved','Reviewed synthetic read request.');
  IF approval.status<>'approved' OR (SELECT status FROM public.agent_action_executions WHERE id=execution_id)<>'queued' THEN
    RAISE EXCEPTION 'approval did not atomically queue execution';
  END IF;
  BEGIN
    PERFORM public.claim_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',execution_id,
      'b3000000-0000-4000-8000-000000000009',90);
    RAISE EXCEPTION 'approver executed the request using a broader role';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  lease:='b3000000-0000-4000-8000-000000000001';
  execution:=public.claim_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution_id,lease,90);
  IF execution.status<>'running' OR execution.attempts<>1 THEN RAISE EXCEPTION 'execution claim failed'; END IF;
  execution:=public.finish_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution_id,lease,'completed','{"records":[],"intent":"opportunity_search"}'::jsonb,NULL,NULL,false);
  IF execution.status<>'completed' OR execution.completed_at IS NULL THEN RAISE EXCEPTION 'handler completion was not persisted'; END IF;

  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-approval-rejected-01',repeat('e',64),
    '{"query":"reject test"}'::jsonb,true,'[]'::jsonb,'Read-only request.',pg_catalog.now()+interval '1 day');
  SELECT a.id INTO approval_id FROM public.agent_action_approvals a WHERE a.execution_id=execution.id;
  approval:=public.decide_agent_action_approval('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',approval_id,'rejected','Declined for test.');
  IF approval.status<>'rejected' OR (SELECT status FROM public.agent_action_executions WHERE id=execution.id)<>'cancelled' THEN RAISE EXCEPTION 'rejection state was not persisted'; END IF;

  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-approval-cancel-01',repeat('f',64),
    '{"query":"cancel test"}'::jsonb,true,'[]'::jsonb,'Read-only request.',pg_catalog.now()+interval '1 day');
  SELECT a.id INTO approval_id FROM public.agent_action_approvals a WHERE a.execution_id=execution.id;
  execution:=public.cancel_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id);
  IF execution.status<>'cancelled' OR (SELECT status FROM public.agent_action_approvals WHERE id=approval_id)<>'cancelled' THEN RAISE EXCEPTION 'requester cancellation failed'; END IF;

  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-approval-expire-01',repeat('1',64),
    '{"query":"expiry test"}'::jsonb,true,'[]'::jsonb,'Read-only request.',pg_catalog.now()+interval '1 second');
  SELECT a.id INTO approval_id FROM public.agent_action_approvals a WHERE a.execution_id=execution.id;
  PERFORM pg_catalog.pg_sleep(1.1);
  expired_count:=public.expire_agent_action_approvals('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003');
  SELECT a.status INTO observed_approval_status FROM public.agent_action_approvals a WHERE a.id=approval_id;
  SELECT e.status INTO observed_execution_status FROM public.agent_action_executions e WHERE e.id=execution.id;
  RAISE NOTICE 'EXPIRATION_DIAGNOSTIC=count %, approval %, execution %',expired_count,observed_approval_status,observed_execution_status;
  IF expired_count<>1 OR observed_approval_status<>'expired' OR observed_execution_status<>'cancelled' THEN
    RAISE EXCEPTION 'approval expiration was not atomic';
  END IF;

  policy:=public.save_organization_agent_action_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',1,
    'opportunities.search',true,'automatic',ARRAY['admin','employee'],ARRAY[]::text[],'agent-policy-auto-0001');
  IF policy.version<>2 THEN RAISE EXCEPTION 'action policy version did not increment'; END IF;
  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-auto-complete-0001',repeat('2',64),
    '{"query":"auto test"}'::jsonb,false,'[]'::jsonb,'Read-only lookup.',pg_catalog.now()+interval '1 day');
  IF execution.status<>'queued' OR execution.policy_version<>2 THEN RAISE EXCEPTION 'configured automatic read-only action not queued'; END IF;
  IF (public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-auto-complete-0001',repeat('2',64),
    '{"query":"auto test"}'::jsonb,false,'[]'::jsonb,'Read-only lookup.',pg_catalog.now()+interval '1 day')).id<>execution.id THEN
    RAISE EXCEPTION 'same-key execution retry created a second request';
  END IF;
  lease:='b3000000-0000-4000-8000-000000000002';
  execution:=public.claim_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,90);
  execution:=public.finish_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,'failed',NULL,'handler_failed','Safe failure message.',false);
  IF execution.status<>'failed' OR execution.result IS NOT NULL THEN RAISE EXCEPTION 'failed handler was reported as successful'; END IF;
  execution:=public.retry_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id);
  lease:='b3000000-0000-4000-8000-000000000003';
  execution:=public.claim_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,90);
  execution:=public.finish_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,'completed','{"records":[]}'::jsonb,NULL,NULL,false);
  IF execution.status<>'completed' OR execution.attempts<>2 THEN RAISE EXCEPTION 'bounded retry did not complete'; END IF;

  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
    'opportunities.search','read_only_retrieval',false,'agent-running-cancel-01',repeat('3',64),
    '{"query":"cancel running"}'::jsonb,false,'[]'::jsonb,'Read-only lookup.',pg_catalog.now()+interval '1 day');
  lease:='b3000000-0000-4000-8000-000000000004';
  execution:=public.claim_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,90);
  execution:=public.cancel_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id);
  IF execution.status<>'running' OR NOT execution.cancel_requested THEN RAISE EXCEPTION 'running cancellation was unsafe or unrecorded'; END IF;
  execution:=public.finish_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,'completed','{"records":[]}'::jsonb,NULL,NULL,true);
  IF execution.status<>'cancelled' THEN RAISE EXCEPTION 'safe read cancellation did not finish as cancelled'; END IF;

  -- Batch C qualification actions use the existing durable approval ledger.
  -- This verifies the action category and requester boundary without writing
  -- any real qualification record.
  policy:=public.save_organization_agent_action_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    'qualification.evaluate',true,'approval_required',ARRAY['admin'],ARRAY['admin'],'agent-c-qualification-policy-01');
  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'qualification.evaluate','workflow_execution',false,'agent-c-qualification-request-01',repeat('4',64),
    '{"opportunity_reference":"synthetic-association-01"}'::jsonb,true,
    '[{"type":"opportunity_association","id":"synthetic-association-01"}]'::jsonb,
    'Evaluate one opportunity using the current saved rubric; persist its result and history atomically.',
    pg_catalog.now()+interval '1 day');
  SELECT a.id INTO qualification_approval_id FROM public.agent_action_approvals a WHERE a.execution_id=execution.id;
  IF execution.status<>'awaiting_approval' OR qualification_approval_id IS NULL THEN
    RAISE EXCEPTION 'qualification action did not enter the approval queue';
  END IF;
  BEGIN
    PERFORM public.decide_agent_action_approval(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000002',
      qualification_approval_id,'approved','Manager lacks the configured approval role.');
    RAISE EXCEPTION 'unauthorized manager approved qualification action';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  approval:=public.decide_agent_action_approval(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000005',
    qualification_approval_id,'approved','Synthetic database workflow approval.');
  IF approval.status<>'approved' OR (SELECT status FROM public.agent_action_executions WHERE id=execution.id)<>'queued' THEN
    RAISE EXCEPTION 'approved qualification action was not queued';
  END IF;
  BEGIN
    PERFORM public.claim_agent_action_execution(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000005',
      execution.id,'b3000000-0000-4000-8000-000000000007',90);
    RAISE EXCEPTION 'approver widened requester authority while claiming qualification action';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  lease:='b3000000-0000-4000-8000-000000000006';
  execution:=public.claim_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    execution.id,lease,90);
  IF execution.status<>'running' THEN RAISE EXCEPTION 'requester could not claim approved qualification action'; END IF;
  execution:=public.finish_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    execution.id,lease,'completed','{"available":true,"items":[],"message":"Synthetic evaluation result."}'::jsonb,NULL,NULL,false);
  IF execution.status<>'completed' THEN RAISE EXCEPTION 'approved qualification execution did not finish'; END IF;

  BEGIN
    PERFORM public.finish_agent_action_execution('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',execution.id,lease,'completed','[]'::jsonb,NULL,NULL,false);
    RAISE EXCEPTION 'invalid result unexpectedly accepted';
  EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
  IF (SELECT count(*) FROM public.agent_action_execution_events WHERE organization_id='b1000000-0000-4000-8000-000000000001')<15 THEN
    RAISE EXCEPTION 'execution audit trail is incomplete';
  END IF;
END;
$test$;
RESET ROLE;
COMMIT;

SELECT 'AGENT_BATCH_B_WORKFLOW=PASS' AS result;
