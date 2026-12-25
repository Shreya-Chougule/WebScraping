-- Synthetic assertions for migration 39. Run only on a disposable database
-- after the approved local migration chain through migration 39.
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO public.organizations(id, slug, name, status) VALUES
 ('b1000000-0000-4000-8000-000000000001','manual-qualification-a','Synthetic Manual Qualification A','active'),
 ('b1000000-0000-4000-8000-000000000002','manual-qualification-b','Synthetic Manual Qualification B','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('b2000000-0000-4000-8000-000000000001','manual-admin-a@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000002','manual-admin-a2@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000003','manual-viewer-a@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000004','manual-admin-b@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('b2000000-0000-4000-8000-000000000005','manual-inactive-a@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000002','admin','active','admin_action','b2000000-0000-4000-8000-000000000001'),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003','viewer','active','invitation','b2000000-0000-4000-8000-000000000001'),
 ('b1000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000004','admin','active','owner_bootstrap',NULL),
 ('b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000005','admin','inactive','admin_action','b2000000-0000-4000-8000-000000000001');

INSERT INTO public.projects(id,title,description,original_url,required_technologies,deadline) VALUES
 ('b3000000-0000-4000-8000-000000000001','Eligible pending synthetic project','Eligible scope with incomplete client and market evidence.','https://synthetic.example.test/manual-eligible-1',ARRAY['Python'],pg_catalog.now()+interval '20 days'),
 ('b3000000-0000-4000-8000-000000000002','Ineligible synthetic project','Hardware-only work outside configured services.','https://synthetic.example.test/manual-ineligible',ARRAY['CAD'],NULL),
 ('b3000000-0000-4000-8000-000000000003','Closed synthetic project','Previously closed work.','https://synthetic.example.test/manual-closed',ARRAY[]::text[],NULL),
 ('b3000000-0000-4000-8000-000000000004','Expired synthetic project','Known expired opportunity.','https://synthetic.example.test/manual-expired',ARRAY['React'],pg_catalog.now()-interval '1 day'),
 ('b3000000-0000-4000-8000-000000000005','Rollback synthetic project','Eligible row for outer transaction rollback.','https://synthetic.example.test/manual-rollback',ARRAY['React'],NULL),
 ('b3000000-0000-4000-8000-000000000006','Automatic qualification regression','Complete evidence uses the existing score path.','https://synthetic.example.test/automatic-approved',ARRAY['Python'],NULL),
 ('b3000000-0000-4000-8000-000000000007','Cross organization synthetic project','Other tenant row.','https://synthetic.example.test/manual-tenant-b',ARRAY['Python'],NULL);

INSERT INTO public.organization_opportunity_associations(
 id,organization_id,canonical_project_id,linked_by,eligibility_status,qualifying_status,workflow_status,idempotency_key
) VALUES
 ('b4000000-0000-4000-8000-000000000001','b1000000-0000-4000-8000-000000000001','b3000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001','eligible','pending','open','manual-assoc-eligible'),
 ('b4000000-0000-4000-8000-000000000002','b1000000-0000-4000-8000-000000000001','b3000000-0000-4000-8000-000000000002','b2000000-0000-4000-8000-000000000001','ineligible','pending','open','manual-assoc-ineligible'),
 ('b4000000-0000-4000-8000-000000000003','b1000000-0000-4000-8000-000000000001','b3000000-0000-4000-8000-000000000003','b2000000-0000-4000-8000-000000000001','eligible','pending','closed','manual-assoc-closed'),
 ('b4000000-0000-4000-8000-000000000004','b1000000-0000-4000-8000-000000000001','b3000000-0000-4000-8000-000000000004','b2000000-0000-4000-8000-000000000001','eligible','pending','open','manual-assoc-expired'),
 ('b4000000-0000-4000-8000-000000000005','b1000000-0000-4000-8000-000000000001','b3000000-0000-4000-8000-000000000005','b2000000-0000-4000-8000-000000000001','eligible','pending','open','manual-assoc-rollback'),
 ('b4000000-0000-4000-8000-000000000006','b1000000-0000-4000-8000-000000000001','b3000000-0000-4000-8000-000000000006','b2000000-0000-4000-8000-000000000001','pending','pending','open','manual-assoc-auto'),
 ('b4000000-0000-4000-8000-000000000007','b1000000-0000-4000-8000-000000000002','b3000000-0000-4000-8000-000000000007','b2000000-0000-4000-8000-000000000004','eligible','pending','open','manual-assoc-tenant-b');

INSERT INTO public.opportunity_qualification_history(
 organization_id,association_id,actor_id,action,before_state,after_state,idempotency_key
) VALUES (
 'b1000000-0000-4000-8000-000000000001','b4000000-0000-4000-8000-000000000001',
 'b2000000-0000-4000-8000-000000000001','eligibility_recorded',NULL,
 '{"eligibility_status":"eligible","qualification":{"status":"pending","score":null,"missing_evidence":["commercial_potential","client_quality"]},"evidence":{"source":"synthetic listing"}}',
 'manual-prior-evidence-0001'
);

DO $test$
DECLARE
    result_row public.organization_opportunity_associations;
    retry_row public.organization_opportunity_associations;
    auto_row public.organization_opportunity_associations;
    rules jsonb := '{"allowed_services":["web_development","mobile_applications","custom_software","saas_development","ai_ml","ui_ux"],"priority_bands":{"high":80,"medium":65,"low":50},"minimum_qualification_score":65,"minimum_description_chars":40,"reject_expired":true}'::jsonb;
    weights jsonb := '{"service_fit":25,"technology_fit":15,"commercial_potential":20,"client_quality":15,"market_potential":10,"engagement_potential":10,"feasibility":5}'::jsonb;
    evaluation jsonb := '{"eligibility":{"status":"eligible","reasons":[],"matched_services":["web_development"]},"qualification":{"status":"approved","score":74,"priority":"medium","config_version":1},"criteria":{"service_fit":{"score":80}}}'::jsonb;
    manual_reason text := 'The recorded scope matches our service capability; Admin accepts incomplete client evidence for controlled assignment review.';
    history_before jsonb;
BEGIN
    PERFORM public.save_organization_qualification_config_cas(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      0,rules,weights,true,'manual-test-config-0001');

    result_row := public.manually_approve_opportunity(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      'b4000000-0000-4000-8000-000000000001',manual_reason,true,'manual-approval-test-0001');
    IF result_row.qualifying_status <> 'approved'
       OR result_row.eligibility_status <> 'eligible'
       OR result_row.qualification_method <> 'manual'
       OR result_row.qualification_score IS NOT NULL
       OR result_row.manual_approval_reason IS DISTINCT FROM manual_reason
       OR result_row.manual_approved_by <> 'b2000000-0000-4000-8000-000000000001'
       OR result_row.manual_approved_at IS NULL THEN
        RAISE EXCEPTION 'manual approval did not persist the explicit score-free Admin decision';
    END IF;
    IF (SELECT count(*) FROM public.opportunity_qualification_history
         WHERE organization_id='b1000000-0000-4000-8000-000000000001'
           AND association_id='b4000000-0000-4000-8000-000000000001') <> 2 THEN
        RAISE EXCEPTION 'manual approval history was not appended atomically';
    END IF;
    SELECT before_state INTO history_before FROM public.opportunity_qualification_history
     WHERE organization_id='b1000000-0000-4000-8000-000000000001'
       AND idempotency_key='manual-approval-test-0001';
    IF history_before->>'qualification_reason' IS DISTINCT FROM result_row.qualification_reason
       OR NOT EXISTS (
           SELECT 1 FROM public.opportunity_qualification_history
            WHERE organization_id='b1000000-0000-4000-8000-000000000001'
              AND idempotency_key='manual-prior-evidence-0001'
              AND after_state #> '{qualification,missing_evidence}' = '["commercial_potential","client_quality"]'::jsonb
       ) THEN
        RAISE EXCEPTION 'prior missing-evidence history was not preserved';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_opportunity_associations
         WHERE organization_id='b1000000-0000-4000-8000-000000000001'
           AND id='b4000000-0000-4000-8000-000000000001'
           AND qualifying_status='approved' AND qualification_score IS NULL
    ) THEN
        RAISE EXCEPTION 'manually approved opportunity is not visible to approved-status downstream queries';
    END IF;

    retry_row := public.manually_approve_opportunity(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      'b4000000-0000-4000-8000-000000000001',manual_reason,true,'manual-approval-test-0001');
    IF retry_row.qualifying_status <> 'approved' OR retry_row.qualification_score IS NOT NULL
       OR (SELECT count(*) FROM public.opportunity_qualification_history
            WHERE organization_id='b1000000-0000-4000-8000-000000000001'
              AND idempotency_key='manual-approval-test-0001') <> 1 THEN
        RAISE EXCEPTION 'exact manual approval retry was not idempotent';
    END IF;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000001',manual_reason || ' Changed payload.',true,'manual-approval-test-0001');
      RAISE EXCEPTION 'manual approval idempotency key accepted a changed rationale';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000002',
        'b4000000-0000-4000-8000-000000000001',manual_reason,true,'manual-approval-test-0001');
      RAISE EXCEPTION 'manual approval idempotency key accepted a different reviewer';
    EXCEPTION WHEN unique_violation THEN NULL; END;

    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000003',
        'b4000000-0000-4000-8000-000000000005',manual_reason,true,'manual-viewer-denial-0001');
      RAISE EXCEPTION 'Viewer manually approved an opportunity';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000005',
        'b4000000-0000-4000-8000-000000000005',manual_reason,true,'manual-inactive-denial-01');
      RAISE EXCEPTION 'Inactive Admin manually approved an opportunity';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000007',manual_reason,true,'manual-cross-tenant-0001');
      RAISE EXCEPTION 'Cross-organization association was visible';
    EXCEPTION WHEN no_data_found THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000002',manual_reason,true,'manual-ineligible-0001');
      RAISE EXCEPTION 'Ineligible opportunity was manually approved';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000003',manual_reason,true,'manual-closed-000001');
      RAISE EXCEPTION 'Closed opportunity was manually approved';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000004',manual_reason,true,'manual-expired-00001');
      RAISE EXCEPTION 'Expired opportunity was manually approved';
    EXCEPTION WHEN check_violation THEN NULL; END;
    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000005','too short',false,'manual-invalid-input-01');
      RAISE EXCEPTION 'Unconfirmed or unjustified manual approval was accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL; END;

    BEGIN
      PERFORM public.manually_approve_opportunity(
        'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
        'b4000000-0000-4000-8000-000000000005',manual_reason,true,'manual-rollback-approval-01');
      RAISE EXCEPTION 'synthetic outer rollback probe';
    EXCEPTION WHEN raise_exception THEN NULL; END;
    IF (SELECT qualifying_status FROM public.organization_opportunity_associations
         WHERE id='b4000000-0000-4000-8000-000000000005') <> 'pending'
       OR EXISTS (SELECT 1 FROM public.opportunity_qualification_history
                   WHERE organization_id='b1000000-0000-4000-8000-000000000001'
                     AND idempotency_key='manual-rollback-approval-01') THEN
        RAISE EXCEPTION 'manual decision and audit did not roll back together';
    END IF;

    auto_row := public.record_opportunity_evaluation(
      'b1000000-0000-4000-8000-000000000001','b2000000-0000-4000-8000-000000000001',
      'b4000000-0000-4000-8000-000000000006',1,'eligible',74,evaluation,'auto-regression-0001');
    IF auto_row.qualifying_status <> 'approved'
       OR auto_row.qualification_method <> 'automated'
       OR auto_row.qualification_score <> 74 THEN
        RAISE EXCEPTION 'existing automated score-based approval path regressed';
    END IF;
    BEGIN
      UPDATE public.organization_opportunity_associations
         SET qualification_score=74
       WHERE id='b4000000-0000-4000-8000-000000000001';
      RAISE EXCEPTION 'manual approval was overwritten with an automatic score';
    EXCEPTION WHEN check_violation THEN NULL; END;
END;
$test$;

DO $privileges$
BEGIN
    IF has_function_privilege('anon','public.manually_approve_opportunity(uuid,uuid,uuid,text,boolean,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.manually_approve_opportunity(uuid,uuid,uuid,text,boolean,text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.manually_approve_opportunity(uuid,uuid,uuid,text,boolean,text)','EXECUTE')
       OR has_table_privilege('service_role','public.organization_opportunity_associations','UPDATE')
       OR has_table_privilege('anon','public.opportunity_qualification_history','SELECT') THEN
        RAISE EXCEPTION 'manual qualification least-privilege postcondition failed';
    END IF;
END;
$privileges$;

ROLLBACK;
\echo MANUAL_OPPORTUNITY_QUALIFICATION_WORKFLOW=PASS
