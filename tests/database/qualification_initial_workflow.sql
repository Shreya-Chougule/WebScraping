-- Migration 26/27 local-only, synthetic fixtures and assertions.
-- Run only after the disposable chain through 25 and migrations 26/27.
\set ON_ERROR_STOP on

INSERT INTO public.organizations(id, slug, name, status) VALUES
 ('e1000000-0000-4000-8000-000000000001','auto-qualification-a','Synthetic Auto Qualification A','active'),
 ('e1000000-0000-4000-8000-000000000002','auto-qualification-b','Synthetic Auto Qualification B','active');
INSERT INTO auth.users(id, email, email_confirmed_at, confirmed_at, is_anonymous, raw_user_meta_data) VALUES
 ('e2000000-0000-4000-8000-000000000001','auto-admin-a@example.invalid',now(),now(),false,'{}'),
 ('e2000000-0000-4000-8000-000000000002','auto-viewer-a@example.invalid',now(),now(),false,'{}'),
 ('e2000000-0000-4000-8000-000000000003','auto-admin-b@example.invalid',now(),now(),false,'{}'),
 ('e2000000-0000-4000-8000-000000000004','auto-admin-a-second@example.invalid',now(),now(),false,'{}'),
 ('e2000000-0000-4000-8000-000000000005','auto-inactive-admin-a@example.invalid',now(),now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000002','viewer','active','admin_action','e2000000-0000-4000-8000-000000000001'),
 ('e1000000-0000-4000-8000-000000000002','e2000000-0000-4000-8000-000000000003','admin','active','owner_bootstrap',NULL),
 ('e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000004','admin','active','admin_action','e2000000-0000-4000-8000-000000000001'),
 ('e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000005','admin','inactive','admin_action','e2000000-0000-4000-8000-000000000001');
INSERT INTO public.sources(id,name,base_url)
VALUES ('e3000000-0000-4000-8000-000000000001','Truelancer','https://www.truelancer.com/');

SET ROLE service_role;
SELECT public.save_organization_qualification_config_cas(
 'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',0,
 '{"allowed_services":["web_development","mobile_applications","custom_software","saas_development","ai_ml","ui_ux"],"priority_bands":{"high":80,"medium":65,"low":50},"minimum_qualification_score":65,"minimum_description_chars":40,"reject_expired":true}'::jsonb,
 '{"service_fit":25,"technology_fit":15,"commercial_potential":20,"client_quality":15,"market_potential":10,"engagement_potential":10,"feasibility":5}'::jsonb,
 true,'auto-qualification-config-v1');
SELECT public.save_organization_qualification_config_cas(
 'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',1,
 '{"allowed_services":["web_development","mobile_applications","custom_software","saas_development","ai_ml","ui_ux"],"priority_bands":{"high":80,"medium":65,"low":50},"minimum_qualification_score":65,"minimum_description_chars":40,"reject_expired":true}'::jsonb,
 '{"service_fit":25,"technology_fit":15,"commercial_potential":20,"client_quality":15,"market_potential":10,"engagement_potential":10,"feasibility":5}'::jsonb,
 true,'auto-qualification-config-v2');

SELECT v.scenario, submitted.id
FROM (VALUES
 ('approved','Build synthetic React workflow application','Develop a secure React web application for business workflows, reporting and role-based access.','75000','https://truelancer.com/freelance-project/auto-qualification-approved'),
 ('pending','Build synthetic React workflow application','Develop a secure React web application for business workflows, reporting and role-based access.','75000','https://truelancer.com/freelance-project/auto-qualification-pending'),
 ('concurrent','Build synthetic React workflow application','Develop a secure React web application for business workflows, reporting and role-based access.','75000','https://truelancer.com/freelance-project/auto-qualification-concurrent')
) AS v(scenario,title,description,budget,url)
CROSS JOIN LATERAL public.submit_manual_opportunity_intake(
       'e1000000-0000-4000-8000-000000000001',
       'e2000000-0000-4000-8000-000000000001',
       encode(sha256(convert_to('e1000000-0000-4000-8000-000000000001'||chr(10)||'truelancer'||chr(10)||v.url,'UTF8')),'hex'),
       encode(sha256(convert_to(v.url,'UTF8')),'hex'),
       jsonb_build_object(
         'title',v.title,
         'description',v.description,
         'original_url',v.url,
         'budget',v.budget,
         'currency','INR',
         'posted_date',now()::text,
         'deadline',(now()+interval '30 days')::text,
         'required_technologies',jsonb_build_array('React','Python'),
         'project_type','Web',
         'category','Software Development',
         'availability','open',
         'source_key','truelancer',
         'source_name','Truelancer',
         'discovery_mode','automated',
         'discovery_provider','scraperapi'
       )
) AS submitted;
RESET ROLE;

SET ROLE service_role;
SELECT (public.promote_automated_truelancer_intake(
 'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
 (SELECT id FROM public.manual_opportunity_intakes WHERE canonical_url_hash=encode(sha256(convert_to('https://truelancer.com/freelance-project/auto-qualification-approved','UTF8')),'hex')),
 'auto-promote-approved-001')).id;
SELECT (public.promote_automated_truelancer_intake(
 'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
 (SELECT id FROM public.manual_opportunity_intakes WHERE canonical_url_hash=encode(sha256(convert_to('https://truelancer.com/freelance-project/auto-qualification-pending','UTF8')),'hex')),
 'auto-promote-pending-001')).id;
SELECT (public.promote_automated_truelancer_intake(
 'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
 (SELECT id FROM public.manual_opportunity_intakes WHERE canonical_url_hash=encode(sha256(convert_to('https://truelancer.com/freelance-project/auto-qualification-concurrent','UTF8')),'hex')),
 'auto-promote-concurrent-001')).id;
RESET ROLE;

-- Manual-evaluation preservation fixture: migration 27 must not overwrite it.
INSERT INTO public.projects(id,title,description,project_type,required_technologies,original_url,is_duplicate)
VALUES ('e4000000-0000-4000-8000-000000000001','Already reviewed synthetic project',
 'Synthetic manually reviewed project description long enough for qualification.','Web',ARRAY['React'],
 'https://synthetic.example.invalid/already-reviewed',false);
INSERT INTO public.organization_opportunity_associations(
 id,organization_id,canonical_project_id,linked_by,idempotency_key
) VALUES (
 'e5000000-0000-4000-8000-000000000001','e1000000-0000-4000-8000-000000000001',
 'e4000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001','auto-manual-association-001'
);

SET ROLE service_role;
DO $migration27_checks$
DECLARE
    approved_id uuid;
    pending_id uuid;
    concurrent_id uuid;
    manual_id uuid := 'e5000000-0000-4000-8000-000000000001';
    result jsonb;
    before_history bigint;
    decision_approved jsonb := '{"eligibility":{"status":"eligible","reasons":[],"matched_services":["web_development"]},"qualification":{"status":"approved","score":84,"priority":"high","config_version":2,"missing_evidence":[],"recommendation":"qualify"},"criteria":{}}'::jsonb;
    decision_pending jsonb := '{"eligibility":{"status":"eligible","reasons":[],"matched_services":["web_development"]},"qualification":{"status":"pending","score":null,"priority":null,"config_version":2,"missing_evidence":["client_quality"],"recommendation":"review"},"criteria":{}}'::jsonb;
BEGIN
    SELECT a.id INTO approved_id FROM public.organization_opportunity_associations a
    JOIN public.projects p ON p.id=a.canonical_project_id
    WHERE a.organization_id='e1000000-0000-4000-8000-000000000001'
      AND p.original_url='https://truelancer.com/freelance-project/auto-qualification-approved';
    SELECT a.id INTO pending_id FROM public.organization_opportunity_associations a
    JOIN public.projects p ON p.id=a.canonical_project_id
    WHERE a.organization_id='e1000000-0000-4000-8000-000000000001'
      AND p.original_url='https://truelancer.com/freelance-project/auto-qualification-pending';
    SELECT a.id INTO concurrent_id FROM public.organization_opportunity_associations a
    JOIN public.projects p ON p.id=a.canonical_project_id
    WHERE a.organization_id='e1000000-0000-4000-8000-000000000001'
      AND p.original_url='https://truelancer.com/freelance-project/auto-qualification-concurrent';
    IF approved_id IS NULL OR pending_id IS NULL OR concurrent_id IS NULL THEN
        RAISE EXCEPTION 'migration_26_promotion_associations_missing';
    END IF;

    result := public.record_initial_opportunity_evaluation(
      'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
      approved_id,2,'eligible',84,decision_approved,'auto-initial-approved-001'
    );
    IF result->>'evaluation_applied' <> 'true'
       OR (SELECT qualifying_status FROM public.organization_opportunity_associations WHERE id=approved_id) <> 'approved'
       OR (SELECT qualification_score FROM public.organization_opportunity_associations WHERE id=approved_id) <> 84
       OR (SELECT qualification_config_version FROM public.organization_opportunity_associations WHERE id=approved_id) <> 2
       OR (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=approved_id) <> 1 THEN
        RAISE EXCEPTION 'initial_approved_evaluation_persistence_failed';
    END IF;

    -- Exact retry is a no-op; same key with a different actor/config/payload conflicts.
    result := public.record_initial_opportunity_evaluation(
      'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
      approved_id,2,'eligible',84,decision_approved,'auto-initial-approved-001'
    );
    IF result->>'evaluation_applied' <> 'false'
       OR (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=approved_id) <> 1 THEN
        RAISE EXCEPTION 'initial_qualification_retry_not_idempotent';
    END IF;
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
          approved_id,1,'eligible',84,
          '{"eligibility":{"status":"eligible"},"qualification":{"status":"approved","score":84,"priority":"high","config_version":1},"criteria":{}}'::jsonb,
          'auto-initial-approved-001'
        );
        RAISE EXCEPTION 'reused_key_with_changed_config_unexpectedly_succeeded';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000004',
          approved_id,2,'eligible',84,decision_approved,'auto-initial-approved-001'
        );
        RAISE EXCEPTION 'reused_key_with_changed_actor_unexpectedly_succeeded';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
          approved_id,2,'eligible',85,
          '{"eligibility":{"status":"eligible"},"qualification":{"status":"approved","score":85,"priority":"high","config_version":2},"criteria":{}}'::jsonb,
          'auto-initial-approved-001'
        );
        RAISE EXCEPTION 'reused_key_with_changed_score_unexpectedly_succeeded';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;

    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
          concurrent_id,1,'eligible',84,
          '{"eligibility":{"status":"eligible"},"qualification":{"status":"approved","score":84,"priority":"high","config_version":1},"criteria":{}}'::jsonb,
          'auto-config-version-conflict-001'
        );
        RAISE EXCEPTION 'stale_configuration_version_unexpectedly_succeeded';
    EXCEPTION WHEN serialization_failure THEN NULL;
    END;

    -- Invalid decision rolls back without an association mutation or history row.
    SELECT count(*) INTO before_history FROM public.opportunity_qualification_history WHERE association_id=pending_id;
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
          pending_id,2,'eligible',84,decision_pending,'auto-initial-rollback-001'
        );
        RAISE EXCEPTION 'invalid_evaluation_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
    IF (SELECT qualifying_status FROM public.organization_opportunity_associations WHERE id=pending_id) <> 'pending'
       OR (SELECT qualification_config_version FROM public.organization_opportunity_associations WHERE id=pending_id) IS NOT NULL
       OR (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=pending_id) <> before_history THEN
        RAISE EXCEPTION 'invalid_evaluation_partial_write_survived';
    END IF;
    IF (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=concurrent_id) <> 0
       OR (SELECT qualification_config_version FROM public.organization_opportunity_associations WHERE id=concurrent_id) IS NOT NULL THEN
        RAISE EXCEPTION 'stale_config_version_created_partial_write';
    END IF;

    result := public.record_initial_opportunity_evaluation(
      'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
      pending_id,2,'eligible',NULL,decision_pending,'auto-initial-pending-001'
    );
    IF result->>'evaluation_applied' <> 'true'
       OR (SELECT qualifying_status FROM public.organization_opportunity_associations WHERE id=pending_id) <> 'pending'
       OR (SELECT qualification_score FROM public.organization_opportunity_associations WHERE id=pending_id) IS NOT NULL THEN
        RAISE EXCEPTION 'incomplete_evaluation_did_not_remain_pending';
    END IF;

    -- A prior manual result is left intact and receives no duplicate history.
    PERFORM public.record_opportunity_evaluation(
      'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
      manual_id,2,'eligible',84,decision_approved,'manual-evaluation-before-auto-001'
    );
    result := public.record_initial_opportunity_evaluation(
      'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000001',
      manual_id,2,'eligible',84,decision_approved,'auto-after-manual-001'
    );
    IF result->>'evaluation_applied' <> 'false'
       OR (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=manual_id) <> 1
       OR (SELECT qualification_score FROM public.organization_opportunity_associations WHERE id=manual_id) <> 84 THEN
        RAISE EXCEPTION 'existing_manual_evaluation_was_changed_or_duplicated';
    END IF;

    -- Tenant, role and inactive membership denials.
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000002','e2000000-0000-4000-8000-000000000003',
          approved_id,2,'eligible',84,decision_approved,'cross-org-auto-001'
        );
        RAISE EXCEPTION 'cross_organization_evaluation_unexpectedly_succeeded';
    EXCEPTION WHEN no_data_found THEN NULL;
    END;
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000002',
          concurrent_id,2,'eligible',84,decision_approved,'viewer-auto-001'
        );
        RAISE EXCEPTION 'viewer_evaluation_unexpectedly_succeeded';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM public.record_initial_opportunity_evaluation(
          'e1000000-0000-4000-8000-000000000001','e2000000-0000-4000-8000-000000000005',
          concurrent_id,2,'eligible',84,decision_approved,'inactive-admin-auto-001'
        );
        RAISE EXCEPTION 'inactive_admin_evaluation_unexpectedly_succeeded';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    RESET ROLE;

    IF has_function_privilege('anon','public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)','EXECUTE')
       OR (SELECT prosecdef FROM pg_catalog.pg_proc WHERE oid='public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure) IS NOT TRUE
       OR NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_proc p
           CROSS JOIN LATERAL pg_catalog.unnest(p.proconfig) AS cfg(value)
           WHERE p.oid='public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)'::regprocedure
             AND cfg.value='search_path=pg_catalog, public, pg_temp'
       ) THEN
        RAISE EXCEPTION 'migration_27_security_postcondition_failed';
    END IF;

    IF (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=approved_id) <> 1
       OR (SELECT count(*) FROM public.opportunity_qualification_history WHERE association_id=pending_id) <> 1 THEN
        RAISE EXCEPTION 'qualification_audit_history_count_incorrect';
    END IF;
END;
$migration27_checks$;
RESET ROLE;

SELECT 'INITIAL_QUALIFICATION_TRANSACTION_IDEMPOTENCY_TENANT_ROLE_AUDIT=PASS';
