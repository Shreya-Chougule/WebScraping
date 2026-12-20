-- Local-only assertions for migration 28. Requires the committed fixtures from
-- agent_batch_b_workflow.sql and a disposable PostgreSQL 17 database.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
DO $test$
DECLARE policy public.organization_agent_action_policies;
        execution public.agent_action_executions;
        duplicate_execution public.agent_action_executions;
        claimed public.agent_action_executions;
        versioned_policy public.organization_agent_action_policies;
        versioned_execution public.agent_action_executions;
        lease uuid := 'f6000000-0000-4000-8000-000000000028';
BEGIN
  policy:=public.save_organization_agent_action_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    'discovery.run',true,'automatic',ARRAY['admin']::text[],ARRAY[]::text[],
    'task6-standing-discovery-policy-0001');
  IF policy.execution_mode<>'automatic' OR policy.version<>1 OR policy.allowed_roles<>ARRAY['admin']::text[] THEN
    RAISE EXCEPTION 'Admin automatic discovery policy was not saved exactly';
  END IF;
  IF (SELECT count(*) FROM public.organization_agent_action_policy_history
      WHERE organization_id=policy.organization_id AND action_id='discovery.run' AND version=1)<>1 THEN
    RAISE EXCEPTION 'Standing policy audit history was not persisted';
  END IF;

  BEGIN
    PERFORM public.save_organization_agent_action_policy(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
      'deals.close',true,'automatic',ARRAY['admin']::text[],ARRAY[]::text[],
      'task6-standing-sensitive-policy-0001');
    RAISE EXCEPTION 'Sensitive deal closure was allowed in automatic mode';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;

  BEGIN
    PERFORM public.save_organization_agent_action_policy(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
      'qualification.evaluate',true,'automatic',ARRAY['admin','employee']::text[],ARRAY[]::text[],
      'task6-standing-role-expansion-0001');
    RAISE EXCEPTION 'Automatic mutation policy expanded beyond Admin';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;

  BEGIN
    PERFORM public.save_organization_agent_action_policy(
      'b1000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000001',0,
      'discovery.run',true,'automatic',ARRAY['admin']::text[],ARRAY[]::text[],
      'task6-standing-cross-tenant-0001');
    RAISE EXCEPTION 'Cross-tenant policy write unexpectedly succeeded';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;

  execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'discovery.run','internal_record_creation',false,'task6-auto-discovery-execution-0001',repeat('a',64),
    '{"max_pages":1,"platform":"truelancer"}'::jsonb,false,'[]'::jsonb,
    'Save bounded public listing results to this organization private intake.',pg_catalog.now()+interval '1 hour');
  IF execution.status<>'queued' OR execution.execution_mode<>'automatic' OR execution.policy_version<>1 THEN
    RAISE EXCEPTION 'Standing-policy action was not durably queued under the saved version';
  END IF;
  duplicate_execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'discovery.run','internal_record_creation',false,'task6-auto-discovery-execution-0001',repeat('a',64),
    '{"max_pages":1,"platform":"truelancer"}'::jsonb,false,'[]'::jsonb,
    'Save bounded public listing results to this organization private intake.',pg_catalog.now()+interval '1 hour');
  IF duplicate_execution.id<>execution.id THEN
    RAISE EXCEPTION 'Same-key automatic action retry created a duplicate ledger row';
  END IF;
  claimed:=public.claim_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    execution.id,lease,60);
  IF claimed.status<>'running' OR claimed.attempts<>1 THEN
    RAISE EXCEPTION 'Automatic routine action did not pass current-policy claim validation';
  END IF;

  versioned_policy:=public.save_organization_agent_action_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',0,
    'qualification.evaluate_batch',true,'automatic',ARRAY['admin']::text[],ARRAY[]::text[],
    'task6-qualification-policy-version-0001');
  versioned_execution:=public.create_agent_action_execution(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'qualification.evaluate_batch','workflow_execution',false,'task6-auto-qualification-version-0001',repeat('c',64),
    '{"opportunity_reference":"synthetic-association"}'::jsonb,false,'[]'::jsonb,
    'Evaluate one organization-scoped synthetic opportunity under the saved rubric.',pg_catalog.now()+interval '1 hour');
  PERFORM public.save_organization_agent_action_policy(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',versioned_policy.version,
    'qualification.evaluate_batch',false,'disabled',ARRAY['admin']::text[],ARRAY['admin']::text[],
    'task6-qualification-policy-version-0002');
  BEGIN
    PERFORM public.claim_agent_action_execution(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      versioned_execution.id,'f6000000-0000-4000-8000-000000000029',60);
    RAISE EXCEPTION 'Queued action passed claim after authorization policy changed';
  EXCEPTION WHEN serialization_failure THEN NULL; END;
  IF (SELECT status FROM public.agent_action_executions WHERE id=versioned_execution.id)<>'queued' THEN
    RAISE EXCEPTION 'Authorization revocation changed the queued action unexpectedly';
  END IF;

  BEGIN
    PERFORM public.create_agent_action_execution(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      'discovery.run','internal_record_creation',true,'task6-auto-discovery-external-0001',repeat('b',64),
      '{"max_pages":1}'::jsonb,false,'[]'::jsonb,'Must reject external-side-effect classification.',pg_catalog.now()+interval '1 hour');
    RAISE EXCEPTION 'External-side-effect action request unexpectedly succeeded';
  EXCEPTION WHEN insufficient_privilege OR invalid_parameter_value THEN NULL; END;

  IF has_function_privilege('authenticated',
      'public.agent_action_standing_automatic_allowed(text,text,boolean)','EXECUTE')
     OR has_function_privilege('anon',
      'public.agent_action_standing_automatic_allowed(text,text,boolean)','EXECUTE') THEN
    RAISE EXCEPTION 'Internal automatic-action predicate is exposed to client roles';
  END IF;
END;
$test$;
RESET ROLE;
COMMIT;
SELECT 'TASK6_STANDING_AUTOMATIC_POLICY=PASS' AS result;
