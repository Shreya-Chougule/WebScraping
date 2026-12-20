-- Local-only Batch G outbox assertions. Requires the disposable synthetic
-- organization and job fixtures from agent_batch_g_automation.sql.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL ROLE service_role;
DO $test$
DECLARE intake public.manual_opportunity_intakes; retry public.manual_opportunity_intakes;
        event_row public.agent_automation_events; event_job public.agent_automation_jobs;
        materialized integer; before_events integer; before_intakes integer; report_event public.agent_automation_events;
BEGIN
  SELECT count(*) INTO before_events FROM public.agent_automation_events
   WHERE organization_id='b1000000-0000-4000-8000-000000000001';
  SELECT count(*) INTO before_intakes FROM public.manual_opportunity_intakes
   WHERE organization_id='b1000000-0000-4000-8000-000000000001';

  intake:=public.submit_manual_opportunity_intake(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'agent-g-outbox-intake-001',repeat('a',64),
    '{"title":"Synthetic event outbox project","source_key":"fixture","original_url":"https://example.invalid/project/1"}'::jsonb);
  event_row:=NULL;
  SELECT * INTO event_row FROM public.agent_automation_events
   WHERE organization_id=intake.organization_id AND record_reference=intake.id::text
     AND event_type='opportunity.intake_created';
  IF event_row.id IS NULL OR event_row.status<>'pending' THEN
    RAISE EXCEPTION 'committed private intake did not atomically publish its event'; END IF;

  retry:=public.submit_manual_opportunity_intake(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'agent-g-outbox-intake-001',repeat('a',64),
    '{"title":"Synthetic event outbox project","source_key":"fixture","original_url":"https://example.invalid/project/1"}'::jsonb);
  IF retry.id<>intake.id OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=intake.organization_id AND record_reference=intake.id::text
        AND event_type='opportunity.intake_created')<>1 THEN
    RAISE EXCEPTION 'idempotent intake retry duplicated the outbox event'; END IF;

  event_job:=public.save_agent_automation_job(
    intake.organization_id,'b2000000-0000-4000-8000-000000000001',0,NULL,
    'batch-g-intake-event','Synthetic private-intake event workflow','Disposable test only','event',
    'opportunity.intake_created','{}'::jsonb,'business-report','Summarize a synthetic intake event.',
    'b2000000-0000-4000-8000-000000000003',true,NULL,2,0,10,30,'agent-g-intake-event-job-01');
  materialized:=public.materialize_agent_automation_event(event_row.id,10);
  IF materialized<>1 OR (SELECT count(*) FROM public.agent_automation_job_runs
      WHERE organization_id=intake.organization_id AND source_event_id=event_row.id)<>1 THEN
    RAISE EXCEPTION 'committed source event was not consumed by its scoped workflow'; END IF;
  IF public.materialize_agent_automation_event(event_row.id,10)<>0 THEN
    RAISE EXCEPTION 'consumed event was materialized twice'; END IF;

  -- An exception after the source RPC aborts its source row, audit row and
  -- AFTER INSERT outbox write as a single transaction.
  BEGIN
    PERFORM public.submit_manual_opportunity_intake(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      'agent-g-outbox-rollback-01',repeat('b',64),
      '{"title":"Rolled back synthetic project","source_key":"fixture"}'::jsonb);
    RAISE EXCEPTION 'intentional_outbox_rollback' USING ERRCODE='ZX001';
  EXCEPTION WHEN SQLSTATE 'ZX001' THEN NULL; END;
  IF EXISTS (SELECT 1 FROM public.manual_opportunity_intakes WHERE organization_id=intake.organization_id
       AND idempotency_key='agent-g-outbox-rollback-01')
     OR EXISTS (SELECT 1 FROM public.agent_automation_events WHERE organization_id=intake.organization_id
       AND event_type='opportunity.intake_created' AND record_reference IN
         (SELECT id::text FROM public.manual_opportunity_intakes WHERE idempotency_key='agent-g-outbox-rollback-01')) THEN
    RAISE EXCEPTION 'transaction rollback left a source row or outbox event'; END IF;

  -- Agent workflow source writes use the wf: prefix and must not recursively
  -- enqueue another automation workflow.
  intake:=public.submit_manual_opportunity_intake(
    'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
    'wf:00000000-0000-4000-8000-000000000099:step:0',repeat('c',64),
    '{"title":"Synthetic workflow-originated record","source_key":"fixture"}'::jsonb);
  IF EXISTS (SELECT 1 FROM public.agent_automation_events WHERE organization_id=intake.organization_id
       AND record_reference=intake.id::text) THEN
    RAISE EXCEPTION 'workflow-originated write caused a recursive event'; END IF;

  -- Discovery completion uses the same tenant-checked, idempotent publisher.
  report_event:=public.emit_agent_automation_event(intake.organization_id,'b2000000-0000-4000-8000-000000000001',
    'discovery.completed','synthetic-run-001','agent-g-discovery-run-001');
  IF report_event.event_type<>'discovery.completed' THEN RAISE EXCEPTION 'discovery completion event failed'; END IF;
  IF (public.emit_agent_automation_event(intake.organization_id,'b2000000-0000-4000-8000-000000000001',
       'discovery.completed','synthetic-run-001','agent-g-discovery-run-001')).id<>report_event.id THEN
    RAISE EXCEPTION 'discovery completion retry was not idempotent'; END IF;
  BEGIN
    PERFORM public.emit_agent_automation_event('b1000000-0000-4000-8000-000000000002',
      'b2000000-0000-4000-8000-000000000001','discovery.completed','cross-tenant-run','agent-g-cross-tenant-01');
    RAISE EXCEPTION 'cross-organization event was accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;

  IF (SELECT count(*) FROM public.manual_opportunity_intakes
      WHERE organization_id=intake.organization_id)<before_intakes+2
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=intake.organization_id)<>before_events+2 THEN
    RAISE EXCEPTION 'outbox source, rollback or deduplication counts are inconsistent'; END IF;
END;
$test$;
RESET ROLE;

-- Exercise every domain audit source after migration 25 installs its trigger.
-- This runs only inside the disposable local rehearsal database.
DO $source_triggers$
DECLARE v_organization_id uuid := 'b1000000-0000-4000-8000-000000000001';
        v_actor_id uuid := 'b2000000-0000-4000-8000-000000000001';
        v_intake_id uuid;
        v_association_id uuid := 'b5000000-0000-4000-8000-000000000001';
        v_project_id uuid := 'b3000000-0000-4000-8000-000000000001';
        v_contact_id uuid := 'b4000000-0000-4000-8000-000000000001';
        v_conversation_id uuid := 'b4500000-0000-4000-8000-000000000001';
        v_outbound_id uuid := 'b4600000-0000-4000-8000-000000000001';
        v_follow_up_id uuid := 'b4700000-0000-4000-8000-000000000001';
        v_deal_id uuid := 'b6000000-0000-4000-8000-000000000001';
        v_proposal_id uuid := 'b7000000-0000-4000-8000-000000000001';
        event_row public.agent_automation_events;
BEGIN
  SELECT i.id INTO v_intake_id FROM public.manual_opportunity_intakes i
   WHERE i.organization_id=v_organization_id AND i.idempotency_key='agent-g-outbox-intake-001';
  IF v_intake_id IS NULL THEN RAISE EXCEPTION 'synthetic intake source fixture is missing'; END IF;

  INSERT INTO public.projects(id,original_url)
  VALUES (v_project_id,'https://synthetic.example.invalid/agent-outbox/1');
  INSERT INTO public.organization_opportunity_associations(
    id,organization_id,canonical_project_id,linked_by,idempotency_key
  ) VALUES (v_association_id,v_organization_id,v_project_id,v_actor_id,'agent-g-outbox-association-01')
  RETURNING id INTO v_association_id;
  INSERT INTO public.business_contacts(
    id,organization_id,opportunity_id,owner_user_id,idempotency_key
  ) VALUES (v_contact_id,v_organization_id,v_association_id,v_actor_id,'agent-g-outbox-contact-01');
  INSERT INTO public.business_conversations(
    id,organization_id,opportunity_id,contact_id,owner_user_id,channel,status
  ) VALUES (v_conversation_id,v_organization_id,v_association_id,v_contact_id,v_actor_id,'manual','open');
  INSERT INTO public.business_messages(
    id,organization_id,conversation_id,actor_id,direction,kind,delivery_status,idempotency_key,body
  ) VALUES (v_outbound_id,v_organization_id,v_conversation_id,v_actor_id,
    'outbound','synthetic','dry_run_sent','agent-g-outbox-outbound-01','Synthetic confirmed outbound seed.');
  INSERT INTO public.business_follow_ups(
    id,organization_id,opportunity_id,contact_id,conversation_id,confirmed_outbound_message_id,
    assigned_to,status,due_at,idempotency_key
  ) VALUES (v_follow_up_id,v_organization_id,v_association_id,v_contact_id,v_conversation_id,v_outbound_id,
    v_actor_id,'pending',pg_catalog.now()+interval '1 day','agent-g-outbox-followup-seed-01');
  INSERT INTO public.business_deals(
    id,organization_id,opportunity_id,contact_id,owner_user_id,stage,status,idempotency_key
  ) VALUES (v_deal_id,v_organization_id,v_association_id,v_contact_id,v_actor_id,
    'DISCOVERY','open','agent-g-outbox-deal-seed-01');
  INSERT INTO public.business_proposals(
    id,organization_id,deal_id,created_by,status,pricing_status,currency,idempotency_key
  ) VALUES (v_proposal_id,v_organization_id,v_deal_id,v_actor_id,'DRAFT','NOT_SUBMITTED','USD','agent-g-outbox-proposal-seed-01');

  IF v_association_id IS NULL THEN
    RAISE EXCEPTION 'synthetic business source fixture could not be created';
  END IF;

  INSERT INTO public.manual_opportunity_audit_events(
    organization_id,manual_intake_id,actor_id,action,canonical_project_id,idempotency_key
  ) VALUES (v_organization_id,v_intake_id,v_actor_id,'linked_to_canonical',
    v_project_id,'g-outbox-link-trigger-01');
  INSERT INTO public.opportunity_qualification_history(
    organization_id,association_id,actor_id,action,after_state,idempotency_key
  ) VALUES (v_organization_id,v_association_id,v_actor_id,'qualified','{"status":"qualified"}'::jsonb,
    'g-outbox-qualification-trigger-01');
  INSERT INTO public.opportunity_assignment_history(
    organization_id,opportunity_id,actor_id,action,after_state,idempotency_key
  ) VALUES (v_organization_id,v_association_id,v_actor_id,'manual_assigned','{"status":"assigned"}'::jsonb,
    'g-outbox-assignment-trigger-01');
  INSERT INTO public.business_messages(
    organization_id,conversation_id,actor_id,direction,kind,delivery_status,idempotency_key,body
  ) VALUES (v_organization_id,v_conversation_id,v_actor_id,
    'inbound','synthetic','received','g-outbox-reply-trigger-01','Synthetic inbound reply for local test.');
  INSERT INTO public.business_follow_up_history(
    organization_id,follow_up_id,actor_id,action,after_state,idempotency_key
  ) VALUES (v_organization_id,v_follow_up_id,v_actor_id,
    'created','{"status":"pending"}'::jsonb,'g-outbox-followup-trigger-01');
  INSERT INTO public.business_proposal_audit(
    organization_id,proposal_id,actor_id,action,after_state,idempotency_key
  ) VALUES (v_organization_id,v_proposal_id,v_actor_id,
    'created','{}'::jsonb,'g-outbox-proposal-trigger-01');
  INSERT INTO public.business_deal_history(
    organization_id,deal_id,actor_id,action,after_state,idempotency_key
  ) VALUES (v_organization_id,v_deal_id,v_actor_id,
    'stage_changed','{}'::jsonb,'g-outbox-deal-trigger-01');

  IF (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='opportunity.intake_linked'
        AND record_reference=v_intake_id::text)<>1
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='opportunity.qualified'
        AND record_reference=v_association_id::text AND idempotency_key LIKE 'domain:opportunity_qualification_history:%')<>1
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='opportunity.assigned'
        AND record_reference=v_association_id::text)<>1
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='communication.reply_recorded'
        AND record_reference=v_conversation_id::text)<>1
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='follow_up.created'
        AND record_reference=v_follow_up_id::text)<>1
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='proposal.created'
        AND record_reference=v_proposal_id::text)<>1
     OR (SELECT count(*) FROM public.agent_automation_events
      WHERE organization_id=v_organization_id AND event_type='deal.updated'
        AND record_reference=v_deal_id::text)<>1 THEN
    RAISE EXCEPTION 'one or more source audit inserts did not publish the expected scoped event';
  END IF;

  event_row:=public.emit_agent_automation_event(v_organization_id,v_actor_id,
    'discovery.failed','synthetic-run-failed-001','agent-g-discovery-run-failed-001');
  IF event_row.event_type<>'discovery.failed'
     OR (public.emit_agent_automation_event(v_organization_id,v_actor_id,
       'discovery.failed','synthetic-run-failed-001','agent-g-discovery-run-failed-001')).id<>event_row.id THEN
    RAISE EXCEPTION 'discovery failure event or its idempotent retry failed';
  END IF;
END;
$source_triggers$;

COMMIT;
SELECT 'AGENT_DOMAIN_OUTBOX_ATOMICITY_IDEMPOTENCY_RECURSION_TENANT_WORKFLOW=PASS' AS result;
