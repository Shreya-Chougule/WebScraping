-- Synthetic transaction workflow for candidate migrations 20261207_04 and
-- 20261208_06 through _12. It exercises tenant-scoped RPCs and rolls back.
-- Run only against a disposable local PostgreSQL database after applying the
-- candidate migration sequence. This entire test is rolled back at the end.
-- It inserts synthetic-only Auth-shaped identities and never targets Supabase.
BEGIN;
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('10000000-0000-0000-0000-000000000021','synthetic-a','Synthetic A','active'),
 ('10000000-0000-0000-0000-000000000022','synthetic-b','Synthetic B','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('20000000-0000-0000-0000-000000000021','admin-a@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000022','employee-a@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000023','reviewer-a@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000024','employee-b@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000025','employee-a2@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000026','manager-a@example.test',now(),now(),false,'{}'),
 ('20000000-0000-0000-0000-000000000027','manager-no-cap@example.test',now(),now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','admin','active','owner_bootstrap',NULL),
 ('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000026','team_manager','active','invitation','20000000-0000-0000-0000-000000000021'),
 ('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000027','team_manager','active','invitation','20000000-0000-0000-0000-000000000021'),
 ('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','employee','active','invitation','20000000-0000-0000-0000-000000000021'),
 ('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023','admin','active','invitation','20000000-0000-0000-0000-000000000021'),
 ('10000000-0000-0000-0000-000000000022','20000000-0000-0000-0000-000000000024','employee','active','owner_bootstrap',NULL),
 ('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','employee','active','invitation','20000000-0000-0000-0000-000000000021');
INSERT INTO public.projects(id,original_url) VALUES ('30000000-0000-0000-0000-000000000021','https://synthetic.example.test/opportunity/1');
SELECT public.submit_manual_opportunity_intake('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','intake-key','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','{"title":"Synthetic opportunity","original_url":"https://synthetic.example.test/opportunity/1"}'::jsonb);
SELECT public.link_manual_opportunity_intake('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',(SELECT id FROM public.manual_opportunity_intakes WHERE idempotency_key='intake-key'),'30000000-0000-0000-0000-000000000021','link-key');
INSERT INTO public.business_contacts(id,organization_id,opportunity_id,owner_user_id,verified,consent_source,consented_at,idempotency_key)
 VALUES ('40000000-0000-0000-0000-000000000021','10000000-0000-0000-0000-000000000021',
  (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000021' LIMIT 1),'20000000-0000-0000-0000-000000000022',true,'synthetic-test',now(),'contact-seed');
INSERT INTO public.business_conversations(id,organization_id,opportunity_id,contact_id,owner_user_id,channel,status)
 VALUES ('45000000-0000-0000-0000-000000000021','10000000-0000-0000-0000-000000000021',
  (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000021' LIMIT 1),
  '40000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','manual','open');
INSERT INTO public.business_messages(id,organization_id,conversation_id,actor_id,direction,kind,delivery_status,idempotency_key,body)
 VALUES ('46000000-0000-0000-0000-000000000021','10000000-0000-0000-0000-000000000021',
  '45000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','outbound','synthetic','sent','outbound-seed','Synthetic confirmed outbound');
INSERT INTO public.business_deals(id,organization_id,opportunity_id,contact_id,owner_user_id,stage,status,idempotency_key)
 VALUES ('60000000-0000-0000-0000-000000000021','10000000-0000-0000-0000-000000000021',
  (SELECT id FROM public.organization_opportunity_associations WHERE organization_id='10000000-0000-0000-0000-000000000021' LIMIT 1),'40000000-0000-0000-0000-000000000021',
  '20000000-0000-0000-0000-000000000022','DISCOVERY','open','deal-seed');
INSERT INTO public.business_proposals(id,organization_id,deal_id,created_by,status,pricing_status,currency,idempotency_key)
 VALUES ('70000000-0000-0000-0000-000000000021','10000000-0000-0000-0000-000000000021',
  '60000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','DRAFT','NOT_SUBMITTED','USD','proposal-seed');
DO $$ BEGIN
  BEGIN
    INSERT INTO public.business_contacts(id,organization_id,opportunity_id,owner_user_id,idempotency_key)
    VALUES ('40000000-0000-0000-0000-000000000022','10000000-0000-0000-0000-000000000021',
      '50000000-0000-0000-0000-000000000099','20000000-0000-0000-0000-000000000022','cross-tenant');
    RAISE EXCEPTION 'cross tenant relationship unexpectedly accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
END $$;
SET LOCAL ROLE service_role;
SELECT public.set_organization_member_capability('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','assignment_recipient',true);
SELECT public.set_organization_member_capability('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023','pricing_approval_review',true);
SELECT public.set_organization_member_capability('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023','20000000-0000-0000-0000-000000000023','escalation_recipient',true);
SELECT public.set_organization_member_capability('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000026','escalation_recipient',true);
SELECT public.save_organization_qualification_config('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',1,'{"must_be_open":true}'::jsonb,'{"commercial_fit":1}'::jsonb,true);
SELECT public.record_opportunity_eligibility('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'eligible','verified synthetic eligibility','eligibility-key');
SELECT public.record_opportunity_qualification('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'approved',82.5,'synthetic score','qualification-key');
SELECT public.set_organization_workforce_settings('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','available',2);
DO $$ BEGIN
  BEGIN
    PERFORM public.transition_opportunity_assignment('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'20000000-0000-0000-0000-000000000022','manual',NULL,'unauthorized synthetic assignment','unauthorized-assignment-key','{}'::jsonb);
    RAISE EXCEPTION 'non-admin assignment unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SELECT public.transition_opportunity_assignment('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'20000000-0000-0000-0000-000000000022','manual',NULL,'synthetic assignment','assignment-key','{}'::jsonb);
SELECT public.create_business_follow_up('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '47000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),
 '40000000-0000-0000-0000-000000000021','45000000-0000-0000-0000-000000000021','46000000-0000-0000-0000-000000000021',
 now()+interval '1 day','follow-up-create','{"mode":"manual","stage":1}'::jsonb);
DO $$
DECLARE v_expected timestamptz; v_due timestamptz; v_result public.business_follow_ups;
BEGIN
  SELECT updated_at INTO v_expected FROM public.business_follow_ups
   WHERE id='47000000-0000-0000-0000-000000000021';
  v_due:=now()+interval '2 days';
  v_result := public.update_business_follow_up_task(
    '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
    '47000000-0000-0000-0000-000000000021',v_expected,v_due,
    '{"body":"Revised synthetic follow-up","stage":2,"max_retries":2}'::jsonb,'follow-up-update'
  );
  IF v_result.data->>'body'<>'Revised synthetic follow-up' OR v_result.data->>'stage'<>'2' OR v_result.due_at<>v_due THEN
    RAISE EXCEPTION 'follow-up edit values did not persist';
  END IF;
  v_result := public.update_business_follow_up_task(
    '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
    '47000000-0000-0000-0000-000000000021',v_expected,v_due,
    '{"body":"Revised synthetic follow-up","stage":2,"max_retries":2}'::jsonb,'follow-up-update'
  );
  IF v_result.updated_at IS NULL THEN RAISE EXCEPTION 'follow-up idempotent result missing'; END IF;
  BEGIN
    PERFORM public.update_business_follow_up_task(
      '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',
      '47000000-0000-0000-0000-000000000021',v_expected,v_due,
      '{"body":"Unauthorized employee edit"}'::jsonb,'follow-up-unauthorized-edit'
    );
    RAISE EXCEPTION 'unassigned employee follow-up edit unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN
    PERFORM public.update_business_follow_up_task(
      '10000000-0000-0000-0000-000000000022','20000000-0000-0000-0000-000000000024',
      '47000000-0000-0000-0000-000000000021',v_expected,v_due,
      '{"body":"Cross-tenant employee edit"}'::jsonb,'follow-up-cross-tenant-edit'
    );
    RAISE EXCEPTION 'cross-tenant follow-up edit unexpectedly accepted';
  EXCEPTION WHEN no_data_found THEN NULL; END;
  BEGIN
    PERFORM public.update_business_follow_up_task(
      '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
      '47000000-0000-0000-0000-000000000021',v_expected,v_due,
      '{"body":"Conflicting synthetic follow-up","stage":2,"max_retries":2}'::jsonb,'follow-up-update'
    );
    RAISE EXCEPTION 'follow-up idempotency payload conflict unexpectedly accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    PERFORM public.update_business_follow_up_task(
      '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
      '47000000-0000-0000-0000-000000000021',v_expected,v_due+interval '1 hour',
      '{"body":"Stale synthetic follow-up"}'::jsonb,'follow-up-stale-update'
    );
    RAISE EXCEPTION 'stale follow-up version unexpectedly accepted';
  EXCEPTION WHEN serialization_failure THEN NULL; END;
END $$;
SELECT public.transition_business_follow_up('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '47000000-0000-0000-0000-000000000021','cancel','follow-up-cancel','synthetic reply',NULL,NULL);
DO $$ DECLARE v_updated timestamptz; BEGIN
  SELECT updated_at INTO v_updated FROM public.business_follow_ups WHERE id='47000000-0000-0000-0000-000000000021';
  BEGIN
    PERFORM public.update_business_follow_up_task(
      '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
      '47000000-0000-0000-0000-000000000021',v_updated,now()+interval '3 days',
      '{"body":"Edit after cancellation"}'::jsonb,'follow-up-after-cancel'
    );
    RAISE EXCEPTION 'cancelled follow-up edit unexpectedly accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  IF (SELECT data->>'body' FROM public.business_follow_ups WHERE id='47000000-0000-0000-0000-000000000021')<>'Revised synthetic follow-up' THEN
    RAISE EXCEPTION 'failed follow-up operation modified the saved row';
  END IF;
END $$;
SELECT public.create_business_reminder('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '48000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),
 '20000000-0000-0000-0000-000000000022','due_follow_up','{"title":"Synthetic reminder"}'::jsonb,'reminder-create');
SELECT public.acknowledge_business_reminder('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '48000000-0000-0000-0000-000000000021','reminder-ack');
SELECT public.resolve_business_reminder('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '48000000-0000-0000-0000-000000000021','Synthetic reminder completed.','reminder-resolve');
SELECT public.resolve_business_reminder('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '48000000-0000-0000-0000-000000000021','Synthetic reminder completed.','reminder-resolve');
DO $$ BEGIN
  BEGIN
    PERFORM public.resolve_business_reminder('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
      '48000000-0000-0000-0000-000000000021','Changed resolution.','reminder-resolve');
    RAISE EXCEPTION 'changed reminder idempotency payload unexpectedly accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  BEGIN
    PERFORM public.resolve_business_reminder('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000024',
      '48000000-0000-0000-0000-000000000021','Cross-tenant probe.','reminder-cross-tenant');
    RAISE EXCEPTION 'cross-tenant reminder resolution unexpectedly accepted';
  EXCEPTION WHEN no_data_found THEN NULL; END;
END $$;
SELECT public.create_business_escalation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '49000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),
 '40000000-0000-0000-0000-000000000021','47000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023',
 '{"reason":"client_response_attention","severity":"medium"}'::jsonb,'escalation-create');
SELECT public.transition_business_escalation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023',
 '49000000-0000-0000-0000-000000000021','resolved','synthetic review','escalation-resolve');
DO $$ BEGIN
  BEGIN
    PERFORM public.create_business_escalation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
     '49000000-0000-0000-0000-000000000023',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),
     NULL,NULL,'20000000-0000-0000-0000-000000000027',
     '{"reason":"long_inactive_opportunity","severity":"low"}'::jsonb,'manager-no-cap');
    RAISE EXCEPTION 'manager without escalation capability was selected';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SELECT public.create_business_escalation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '49000000-0000-0000-0000-000000000022',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),
 NULL,NULL,'20000000-0000-0000-0000-000000000026',
 '{"reason":"long_inactive_opportunity","severity":"medium"}'::jsonb,'manager-escalation-create');
SELECT public.transition_business_escalation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000026',
 '49000000-0000-0000-0000-000000000022','acknowledged',NULL,'manager-escalation-ack');
SELECT public.transition_business_escalation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000026',
 '49000000-0000-0000-0000-000000000022','resolved','manager synthetic review','manager-escalation-resolve');
SELECT public.create_business_contact('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '40000000-0000-0000-0000-000000000022',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),
 'Synthetic second contact','second@example.test',NULL,NULL,'synthetic',false,false,'contact-rpc-create');
SELECT public.update_business_contact('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
 '40000000-0000-0000-0000-000000000022','Synthetic second contact','second@example.test',NULL,NULL,'synthetic',false,false,'contact-rpc-update');
DO $$ BEGIN
  BEGIN
    PERFORM public.update_business_contact('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',
     '40000000-0000-0000-0000-000000000022','Synthetic second contact','second@example.test',NULL,NULL,'synthetic',true,false,'employee-verify-denial');
    RAISE EXCEPTION 'employee contact verification unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SELECT public.update_business_contact('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
 '40000000-0000-0000-0000-000000000022','Synthetic second contact','second@example.test',NULL,NULL,'synthetic',true,false,'admin-verify');
SELECT public.create_business_template('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
 '90000000-0000-0000-0000-000000000021','Synthetic intro','introduction','manual','Hello','Synthetic body','[]'::jsonb,
 true,true,'{}'::uuid[],'template-create');
SELECT public.update_business_template_version('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
 '90000000-0000-0000-0000-000000000021',2,'Synthetic intro','introduction','manual','Hello','Updated synthetic body','[]'::jsonb,
 true,true,'{}'::uuid[],'synthetic update','template-update-v2');
DO $$ BEGIN
  BEGIN
    INSERT INTO public.opportunity_assignments(organization_id,opportunity_id,assigned_to,assigned_by,assignment_mode,status,is_current,idempotency_key)
    VALUES ('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'20000000-0000-0000-0000-000000000022','20000000-0000-0000-0000-000000000021','manual','active',true,'duplicate-current-probe');
    RAISE EXCEPTION 'duplicate current assignment unexpectedly accepted';
  -- API roles intentionally cannot insert assignment rows directly. If the
  -- hardened grant is present, that rejection is the expected outcome; if a
  -- privileged test role reaches the constraint, duplicate ownership must
  -- still fail with the unique constraint.
  EXCEPTION WHEN unique_violation OR insufficient_privilege THEN NULL; END;
END $$;
SET LOCAL ROLE service_role;
SELECT public.mutate_opportunity_collaborator('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'20000000-0000-0000-0000-000000000023',true);
SELECT public.create_business_notification('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','event-assignment','assignment',NULL,NULL,'{"title":"Synthetic"}'::jsonb,ARRAY['20000000-0000-0000-0000-000000000022'::uuid],NULL);
SELECT public.mark_business_notification_read('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022',(SELECT id FROM public.business_notification_events WHERE organization_id='10000000-0000-0000-0000-000000000021' AND event_key='event-assignment'));
DO $$ BEGIN
  BEGIN
    PERFORM public.create_business_notification('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','event-cross','assignment',NULL,NULL,'{}'::jsonb,ARRAY['20000000-0000-0000-0000-000000000024'::uuid],NULL);
    RAISE EXCEPTION 'cross-org notification unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SELECT public.create_assistant_conversation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','80000000-0000-0000-0000-000000000021','Synthetic conversation');
SELECT public.append_assistant_message('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','80000000-0000-0000-0000-000000000021','user','Synthetic prompt','message-key','[]'::jsonb,'{}'::jsonb);
DO $$ BEGIN
  BEGIN
    PERFORM public.append_assistant_message('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000024','80000000-0000-0000-0000-000000000021','user','cross-owner probe','cross-owner-key','[]'::jsonb,'{}'::jsonb);
    RAISE EXCEPTION 'cross-owner assistant write unexpectedly accepted';
  EXCEPTION WHEN no_data_found THEN NULL; END;
END $$;
SELECT public.create_business_proposal_version('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','{"title":"Synthetic version"}'::jsonb,'version-key');
SELECT public.transition_business_deal_stage('10000000-0000-0000-0000-000000000021','60000000-0000-0000-0000-000000000021',
 '20000000-0000-0000-0000-000000000022','PROPOSAL_IN_PROGRESS','deal-stage-change');
SELECT public.set_business_deal_hold('10000000-0000-0000-0000-000000000021','60000000-0000-0000-0000-000000000021',
 '20000000-0000-0000-0000-000000000022',true,'synthetic hold','deal-hold');
SELECT public.set_business_deal_hold('10000000-0000-0000-0000-000000000021','60000000-0000-0000-0000-000000000021',
 '20000000-0000-0000-0000-000000000022',false,'','deal-resume-invalid');
SELECT public.request_business_pricing_approval('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','synthetic request','pricing-request');
DO $$ BEGIN
  BEGIN
    PERFORM public.decide_business_pricing('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.business_pricing_approvals LIMIT 1),'20000000-0000-0000-0000-000000000022','approved','self approval probe');
    RAISE EXCEPTION 'self approval unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SELECT public.decide_business_pricing('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.business_pricing_approvals LIMIT 1),'20000000-0000-0000-0000-000000000023','approved','synthetic review');
SELECT public.set_organization_workforce_settings('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','available',2);
SELECT public.transition_opportunity_assignment('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'20000000-0000-0000-0000-000000000025','manual','reassigned','synthetic ownership change','assignment-owner-change','{}'::jsonb);
SELECT public.update_business_deal_details('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','60000000-0000-0000-0000-000000000021','{"title":"Synthetic edited deal"}'::jsonb,'deal-details-edit');
SELECT public.reassign_business_deal_owner('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','60000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','synthetic authorized reassignment','deal-owner-change');
DO $$ BEGIN
  BEGIN
    PERFORM public.reassign_business_deal_owner('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','60000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000022','unauthorized employee reassignment','deal-owner-denial');
    RAISE EXCEPTION 'employee deal reassignment unexpectedly accepted';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SELECT public.update_business_proposal_details('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','70000000-0000-0000-0000-000000000021',2,'{"title":"Synthetic edited proposal"}'::jsonb,'USD','proposal-edit');
SELECT public.revise_business_proposal('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','70000000-0000-0000-0000-000000000021',2,'{"title":"Synthetic revised proposal","valid_until":"2027-01-01T00:00:00Z"}'::jsonb,'USD','proposal-revision-v3');
SELECT public.replace_business_pricing_lines('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','70000000-0000-0000-0000-000000000021',3,'USD','fixed','[{"item_name":"Synthetic service","quantity":1,"unit_price":100,"discount_percent":0,"tax_rate":0}]'::jsonb,'pricing-v3');
DO $pricing_atomic_rollback$
DECLARE before_count integer; before_currency text; before_type text;
BEGIN
  SELECT count(*) INTO before_count FROM public.business_pricing_lines
    WHERE proposal_id='70000000-0000-0000-0000-000000000021' AND version=3;
  SELECT currency, data->>'pricing_type' INTO before_currency, before_type
    FROM public.business_proposals WHERE id='70000000-0000-0000-0000-000000000021';
  BEGIN
    PERFORM public.replace_business_pricing_lines(
      '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',
      '70000000-0000-0000-0000-000000000021',3,'EUR','hourly',
      '[{"item_name":"","quantity":1,"unit_price":100,"discount_percent":0,"tax_rate":0}]'::jsonb,
      'pricing-rollback-probe');
    RAISE EXCEPTION 'invalid pricing line unexpectedly committed';
  EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
  IF (SELECT count(*) FROM public.business_pricing_lines
        WHERE proposal_id='70000000-0000-0000-0000-000000000021' AND version=3) <> before_count
     OR (SELECT currency FROM public.business_proposals WHERE id='70000000-0000-0000-0000-000000000021') <> before_currency
     OR (SELECT data->>'pricing_type' FROM public.business_proposals WHERE id='70000000-0000-0000-0000-000000000021') <> before_type THEN
    RAISE EXCEPTION 'pricing metadata or lines changed after RPC rollback';
  END IF;
END
$pricing_atomic_rollback$;
SELECT public.request_business_pricing_approval('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','synthetic pricing review','pricing-request-v3');
SELECT public.decide_business_pricing('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.business_pricing_approvals WHERE version=3 LIMIT 1),'20000000-0000-0000-0000-000000000023','approved','synthetic independent reviewer');
SELECT public.transition_business_proposal('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','submit','synthetic submit','proposal-submit-v3');
SELECT public.transition_business_proposal('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','submit','synthetic submit','proposal-submit-v3');
SELECT public.transition_business_proposal('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','approve','synthetic approval','proposal-approve-v3');
SELECT public.transition_business_proposal('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','approve','synthetic approval','proposal-approve-v3');
DO $$ BEGIN
  BEGIN
    PERFORM public.transition_business_proposal('10000000-0000-0000-0000-000000000021',
      '70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
      'reject','conflicting action','proposal-approve-v3');
    RAISE EXCEPTION 'proposal transition key accepted a conflicting action';
  EXCEPTION WHEN unique_violation THEN NULL; END;
END $$;
SELECT public.transition_business_proposal('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','ready','synthetic ready','proposal-ready-v3');
SELECT public.record_business_proposal_share('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','70000000-0000-0000-0000-000000000021','synthetic share state only','proposal-share-v3');
SELECT public.record_business_proposal_share('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','70000000-0000-0000-0000-000000000021','synthetic share state only','proposal-share-v3');
SELECT public.create_business_negotiation('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','{"round_number":1,"feedback":"synthetic"}'::jsonb,'negotiation-v3');
SELECT public.update_business_negotiation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',(SELECT id FROM public.business_negotiations WHERE idempotency_key='negotiation-v3'),'{"feedback":"synthetic revised feedback"}'::jsonb,'negotiation-update-v3');
SELECT public.create_business_counteroffer('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.business_negotiations WHERE idempotency_key='negotiation-v3'),'20000000-0000-0000-0000-000000000025','{"original_amount":100,"counteroffer_amount":90,"currency":"USD"}'::jsonb,'counteroffer-v3');
SELECT public.decide_business_counteroffer('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023',(SELECT id FROM public.business_counteroffers WHERE idempotency_key='counteroffer-v3'),'rejected','synthetic decision','counteroffer-decision-v3');
SELECT public.decide_business_counteroffer('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000023',(SELECT id FROM public.business_counteroffers WHERE idempotency_key='counteroffer-v3'),'rejected','synthetic decision','counteroffer-decision-v3');
SELECT public.revise_business_counteroffer('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',(SELECT id FROM public.business_counteroffers WHERE idempotency_key='counteroffer-v3'),'{"original_amount":100,"counteroffer_amount":95,"currency":"USD"}'::jsonb,'counteroffer-revision-v3','synthetic revision');
RESET ROLE;
INSERT INTO public.projects(id,original_url) VALUES ('30000000-0000-0000-0000-000000000022','https://synthetic.example.test/opportunity/2');
INSERT INTO public.organization_opportunity_associations(organization_id,canonical_project_id,linked_by,
  eligibility_status,qualifying_status,qualification_score,qualification_config_version,qualification_reason,
  workflow_status,idempotency_key)
VALUES ('10000000-0000-0000-0000-000000000021','30000000-0000-0000-0000-000000000022',
  '20000000-0000-0000-0000-000000000021','eligible','approved',80,1,'synthetic test approval','open','synthetic-opportunity-2');
SELECT public.transition_opportunity_assignment('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
  (SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='synthetic-opportunity-2'),
  '20000000-0000-0000-0000-000000000025','manual',NULL,'synthetic second assignment','assignment-opportunity-2','{}'::jsonb);
SELECT public.create_business_contact('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',
 '40000000-0000-0000-0000-000000000023',(SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='synthetic-opportunity-2'),
 'Synthetic expiry contact','expiry@example.test',NULL,NULL,'synthetic',false,false,'expiry-contact-create');
SELECT public.create_business_deal_details('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',(SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='synthetic-opportunity-2'),'40000000-0000-0000-0000-000000000023','deal-expiry-seed','{"title":"Synthetic expiry deal"}'::jsonb);
SELECT public.create_business_proposal('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',(SELECT id FROM public.business_deals WHERE idempotency_key='deal-expiry-seed'),'USD','{"title":"Synthetic expiring proposal","valid_until":"2020-01-01T00:00:00Z"}'::jsonb,'proposal-expiry-seed');
SELECT public.expire_business_proposal('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',(SELECT id FROM public.business_proposals WHERE idempotency_key='proposal-expiry-seed'),'synthetic expired','proposal-expire-v1');
SELECT public.open_business_conversation('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',
  (SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='synthetic-opportunity-2'),
  '40000000-0000-0000-0000-000000000023','email');
SELECT public.append_business_message('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',
  (SELECT id FROM public.business_conversations WHERE contact_id='40000000-0000-0000-0000-000000000023' AND channel='email'),
  '46000000-0000-0000-0000-000000000022','outbound','manual_log','dry_run_sent','message-persist-v1',
  jsonb_build_object('opportunity_id',(SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='synthetic-opportunity-2'),
    'contact_id','40000000-0000-0000-0000-000000000023','channel','email','body','synthetic dry-run message','message_kind','manual_log'));
DO $agent_inbound_idempotency$
DECLARE conversation_id uuid; first_message public.business_messages; replay public.business_messages;
        association_id uuid; inbound_payload jsonb;
BEGIN
  SELECT id INTO conversation_id FROM public.business_conversations
    WHERE contact_id='40000000-0000-0000-0000-000000000023' AND channel='email';
  SELECT id INTO association_id FROM public.organization_opportunity_associations
    WHERE idempotency_key='synthetic-opportunity-2';
  inbound_payload:=jsonb_build_object('opportunity_id',association_id,'contact_id','40000000-0000-0000-0000-000000000023',
    'channel','email','body','Synthetic inbound reply for idempotency.','message_kind','client_reply');
  SELECT * INTO first_message FROM public.append_business_message(
    '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',conversation_id,
    '46000000-0000-0000-0000-000000000023','inbound','client_reply','received','message-inbound-agent-v1',inbound_payload);
  SELECT * INTO replay FROM public.append_business_message(
    '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',conversation_id,
    '46000000-0000-0000-0000-000000000024','inbound','client_reply','received','message-inbound-agent-v1',inbound_payload);
  IF replay.id<>first_message.id THEN RAISE EXCEPTION 'inbound message retry did not return original row'; END IF;
  BEGIN
    PERFORM public.append_business_message(
      '10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025',conversation_id,
      '46000000-0000-0000-0000-000000000025','inbound','client_reply','received','message-inbound-agent-v1',
      inbound_payload||jsonb_build_object('body','Changed synthetic reply.'));
    RAISE EXCEPTION 'changed inbound idempotency payload unexpectedly accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  IF (SELECT count(*) FROM public.business_messages WHERE idempotency_key='message-inbound-agent-v1')<>1 THEN
    RAISE EXCEPTION 'inbound retry created duplicate message records';
  END IF;
END;
$agent_inbound_idempotency$;
SELECT public.save_business_operations_config('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
  'automation',NULL,'{"communication_mode":"manual","daily_limit":47,"global_paused":true,"permitted_channels":["manual"]}'::jsonb,false,'automation-config-key');
SELECT public.save_business_operations_config('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
  'opportunity_override',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'{"is_paused":true,"reason":"synthetic"}'::jsonb,true,'opportunity-override-key');
SELECT public.save_business_operations_config('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021',
  'follow_up',(SELECT id FROM public.organization_opportunity_associations LIMIT 1),'{"mode":"manual","interval_hours":[72,120],"max_retries":2}'::jsonb,true,'follow-up-config-key');
DO $$ BEGIN
  IF (SELECT owner_user_id FROM public.business_deals WHERE id='60000000-0000-0000-0000-000000000021') <> '20000000-0000-0000-0000-000000000025'::uuid
     OR NOT EXISTS(SELECT 1 FROM public.business_deal_history WHERE idempotency_key='deal-owner-change') THEN RAISE EXCEPTION 'deal owner history missing'; END IF;
  IF (SELECT status FROM public.business_proposals WHERE id='70000000-0000-0000-0000-000000000021') <> 'SHARED'
     OR (SELECT current_version FROM public.business_proposals WHERE id='70000000-0000-0000-0000-000000000021') <> 3
     OR NOT EXISTS(SELECT 1 FROM public.business_proposal_versions WHERE proposal_id='70000000-0000-0000-0000-000000000021' AND version=3)
     OR NOT EXISTS(SELECT 1 FROM public.business_proposal_audit WHERE idempotency_key='proposal-share-v3') THEN RAISE EXCEPTION 'proposal lifecycle did not persist'; END IF;
  IF (SELECT status FROM public.business_counteroffers WHERE idempotency_key='counteroffer-v3') IS DISTINCT FROM 'REVISED'
     OR (SELECT status FROM public.business_counteroffers WHERE idempotency_key='counteroffer-revision-v3') IS DISTINCT FROM 'PENDING_REVIEW' THEN
    RAISE EXCEPTION 'counteroffer decision/revision mismatch: % / %',
      (SELECT status FROM public.business_counteroffers WHERE idempotency_key='counteroffer-v3'),
      (SELECT status FROM public.business_counteroffers WHERE idempotency_key='counteroffer-revision-v3');
  END IF;
  IF (SELECT status FROM public.business_proposals WHERE idempotency_key='proposal-expiry-seed') <> 'EXPIRED'
     OR NOT EXISTS(SELECT 1 FROM public.business_proposal_audit WHERE idempotency_key='proposal-expire-v1') THEN RAISE EXCEPTION 'proposal expiry audit missing'; END IF;
END $$;
-- A company-authored counteroffer remains an internal draft and cannot be
-- represented as sent to the client. Exact retries are idempotent; changed
-- payload reuse is rejected by the RPC.
SET LOCAL ROLE service_role;
SELECT public.create_business_negotiation('10000000-0000-0000-0000-000000000021','70000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000025','{"round_number":2,"feedback":"internal synthetic review"}'::jsonb,'negotiation-company-draft');
SELECT public.create_business_counteroffer('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.business_negotiations WHERE idempotency_key='negotiation-company-draft'),'20000000-0000-0000-0000-000000000025','{"original_amount":100,"counteroffer_amount":95,"currency":"USD","submitted_by_party":"company"}'::jsonb,'counteroffer-company-draft');
SELECT public.create_business_counteroffer('10000000-0000-0000-0000-000000000021',(SELECT id FROM public.business_negotiations WHERE idempotency_key='negotiation-company-draft'),'20000000-0000-0000-0000-000000000025','{"original_amount":100,"counteroffer_amount":95,"currency":"USD","submitted_by_party":"company"}'::jsonb,'counteroffer-company-draft');
DO $$
DECLARE v_counteroffer public.business_counteroffers;
BEGIN
  SELECT * INTO v_counteroffer FROM public.business_counteroffers WHERE idempotency_key='counteroffer-company-draft';
  IF v_counteroffer.status <> 'PENDING_REVIEW'
     OR (SELECT status FROM public.business_negotiations WHERE idempotency_key='negotiation-company-draft') <> 'UNDER_INTERNAL_REVIEW'
     OR (SELECT count(*) FROM public.business_counteroffers WHERE idempotency_key='counteroffer-company-draft') <> 1
     OR (SELECT count(*) FROM public.business_proposal_audit WHERE idempotency_key='counteroffer-company-draft:audit') <> 1 THEN
    RAISE EXCEPTION 'company counteroffer draft was not internal, idempotent, and audited';
  END IF;
  BEGIN
    PERFORM public.create_business_counteroffer('10000000-0000-0000-0000-000000000021',v_counteroffer.negotiation_id,
      '20000000-0000-0000-0000-000000000025',
      '{"original_amount":100,"counteroffer_amount":94,"currency":"USD","submitted_by_party":"company"}'::jsonb,
      'counteroffer-company-draft');
    RAISE EXCEPTION 'company counteroffer payload conflict unexpectedly accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  IF (SELECT status FROM public.business_negotiations WHERE id=v_counteroffer.negotiation_id) <> 'UNDER_INTERNAL_REVIEW' THEN
    RAISE EXCEPTION 'conflicting retry changed negotiation state';
  END IF;
END $$;
RESET ROLE;
SAVEPOINT closure_rollback_probe;
SELECT public.close_business_deal('10000000-0000-0000-0000-000000000021','60000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','won','synthetic closure','close-rollback-key');
ROLLBACK TO SAVEPOINT closure_rollback_probe;
DO $$ BEGIN IF (SELECT status FROM public.business_deals WHERE id='60000000-0000-0000-0000-000000000021') <> 'open' THEN RAISE EXCEPTION 'rollback probe failed'; END IF; END $$;
SELECT public.close_business_deal('10000000-0000-0000-0000-000000000021','60000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','won','synthetic closure','close-key');
SELECT public.save_organization_schedule_config('10000000-0000-0000-0000-000000000021','20000000-0000-0000-0000-000000000021','Asia/Kolkata','{"daily_window":"synthetic"}'::jsonb,true,'schedule-key');
DO $$ BEGIN
  IF (SELECT count(*) FROM public.opportunity_assignment_history WHERE organization_id='10000000-0000-0000-0000-000000000021') < 2 THEN RAISE EXCEPTION 'assignment audit missing'; END IF;
  IF (SELECT status FROM public.business_follow_ups WHERE id='47000000-0000-0000-0000-000000000021') <> 'cancelled'
     OR (SELECT created_by FROM public.business_follow_ups WHERE id='47000000-0000-0000-0000-000000000021') <> '20000000-0000-0000-0000-000000000022'::uuid
     OR (SELECT count(*) FROM public.business_follow_up_history WHERE follow_up_id='47000000-0000-0000-0000-000000000021' AND action='updated') <> 1
     OR NOT EXISTS(SELECT 1 FROM public.business_follow_up_history WHERE follow_up_id='47000000-0000-0000-0000-000000000021' AND action='cancelled') THEN
    RAISE EXCEPTION 'follow-up persistence or trusted actor audit missing'; END IF;
  IF (SELECT current_version FROM public.business_templates WHERE id='90000000-0000-0000-0000-000000000021') <> 2
     OR NOT EXISTS(SELECT 1 FROM public.business_template_audit_events WHERE template_id='90000000-0000-0000-0000-000000000021') THEN
    RAISE EXCEPTION 'template version history missing'; END IF;
  IF (SELECT verified FROM public.business_contacts WHERE id='40000000-0000-0000-0000-000000000022') IS NOT TRUE THEN
    RAISE EXCEPTION 'Admin contact verification did not persist'; END IF;
  IF (SELECT acknowledged_at FROM public.business_reminders WHERE id='48000000-0000-0000-0000-000000000021') IS NULL THEN
    RAISE EXCEPTION 'reminder acknowledgement did not persist'; END IF;
  IF (SELECT status FROM public.business_reminders WHERE id='48000000-0000-0000-0000-000000000021') <> 'resolved'
     OR (SELECT data->>'resolution' FROM public.business_reminders WHERE id='48000000-0000-0000-0000-000000000021') <> 'Synthetic reminder completed.'
     OR (SELECT count(*) FROM public.business_reminder_history WHERE reminder_id='48000000-0000-0000-0000-000000000021' AND action='resolved') <> 1 THEN
    RAISE EXCEPTION 'reminder resolution or audit history did not persist'; END IF;
  IF (SELECT status FROM public.business_escalations WHERE id='49000000-0000-0000-0000-000000000021') <> 'resolved' THEN
    RAISE EXCEPTION 'escalation resolution did not persist'; END IF;
  IF (SELECT count(*) FROM public.business_configuration_history WHERE organization_id='10000000-0000-0000-0000-000000000021') <> 3
     OR (SELECT daily_limit FROM public.organization_automation_settings WHERE organization_id='10000000-0000-0000-0000-000000000021') <> 47
     OR (SELECT enabled FROM public.business_follow_up_configs WHERE organization_id='10000000-0000-0000-0000-000000000021') IS NOT TRUE THEN RAISE EXCEPTION 'automation configuration persistence failed'; END IF;
  IF NOT EXISTS(SELECT 1 FROM public.business_messages WHERE id='46000000-0000-0000-0000-000000000022'
      AND delivery_status='dry_run_sent' AND actor_id='20000000-0000-0000-0000-000000000025') THEN RAISE EXCEPTION 'communication history persistence failed'; END IF;
  IF has_table_privilege('anon','public.projects','SELECT') OR has_table_privilege('authenticated','public.projects','INSERT') THEN RAISE EXCEPTION 'direct API table privilege remains'; END IF;
  IF has_table_privilege('service_role','public.opportunity_assignments','INSERT') THEN RAISE EXCEPTION 'service role bypasses assignment RPC'; END IF;
  IF has_table_privilege('service_role','public.opportunity_assignment_history','UPDATE') THEN RAISE EXCEPTION 'assignment history is mutable'; END IF;
  IF has_column_privilege('service_role','public.business_notification_recipients','read_at','UPDATE') THEN RAISE EXCEPTION 'notification read state bypasses its scoped RPC'; END IF;
  IF has_function_privilege('anon','public.resolve_business_reminder(uuid,uuid,uuid,text,text)','EXECUTE')
     OR has_function_privilege('authenticated','public.resolve_business_reminder(uuid,uuid,uuid,text,text)','EXECUTE')
     OR NOT has_function_privilege('service_role','public.resolve_business_reminder(uuid,uuid,uuid,text,text)','EXECUTE') THEN
    RAISE EXCEPTION 'reminder resolution RPC execution privileges are not restricted'; END IF;
  IF (SELECT enabled FROM public.organization_schedule_configs WHERE organization_id='10000000-0000-0000-0000-000000000021') IS NOT TRUE THEN RAISE EXCEPTION 'schedule config did not persist'; END IF;
END $$;
ROLLBACK;
