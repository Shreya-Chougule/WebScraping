-- Local-only transactional assertions for 20261209_14_qualification_atomic_config.sql.
-- Run on a disposable PostgreSQL 17 database with the candidate migrations and
-- synthetic Auth-shaped rows. The entire script rolls back its test data.
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO public.organizations(id, slug, name, status) VALUES
 ('a1000000-0000-4000-8000-000000000001','qualification-test-a','Synthetic qualification A','active'),
 ('a1000000-0000-4000-8000-000000000002','qualification-test-b','Synthetic qualification B','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('a2000000-0000-4000-8000-000000000001','qa-admin@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('a2000000-0000-4000-8000-000000000002','qa-viewer@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('a2000000-0000-4000-8000-000000000003','qb-admin@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('a2000000-0000-4000-8000-000000000004','qa-inactive-admin@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}'),
 ('a2000000-0000-4000-8000-000000000005','qa-second-admin@example.test',pg_catalog.now(),pg_catalog.now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000002','viewer','active','invitation','a2000000-0000-4000-8000-000000000001'),
 ('a1000000-0000-4000-8000-000000000002','a2000000-0000-4000-8000-000000000003','admin','active','owner_bootstrap',NULL),
 ('a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000004','admin','inactive','admin_action','a2000000-0000-4000-8000-000000000001'),
 ('a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000005','admin','active','admin_action','a2000000-0000-4000-8000-000000000001');
INSERT INTO public.projects(id, original_url) VALUES
 ('a3000000-0000-4000-8000-000000000001','https://synthetic.example.test/qualification-a'),
 ('a3000000-0000-4000-8000-000000000002','https://synthetic.example.test/qualification-b'),
 ('a3000000-0000-4000-8000-000000000003','https://synthetic.example.test/qualification-a-second');
INSERT INTO public.organization_opportunity_associations(
 organization_id,canonical_project_id,linked_by,idempotency_key
) VALUES
 ('a1000000-0000-4000-8000-000000000001','a3000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001','qa-association-a'),
 ('a1000000-0000-4000-8000-000000000002','a3000000-0000-4000-8000-000000000002','a2000000-0000-4000-8000-000000000003','qa-association-b'),
 ('a1000000-0000-4000-8000-000000000001','a3000000-0000-4000-8000-000000000003','a2000000-0000-4000-8000-000000000001','qa-association-a-second');

DO $test$
DECLARE
    config_row public.organization_qualification_configs;
    association_row public.organization_opportunity_associations;
    association_id uuid;
    legacy_decision jsonb;
    rules jsonb := '{"allowed_services":["web_development","mobile_applications","custom_software","saas_development","ai_ml","ui_ux"],"priority_bands":{"high":80,"medium":65,"low":50},"minimum_qualification_score":65,"minimum_description_chars":40,"reject_expired":true}'::jsonb;
    weights jsonb := '{"service_fit":25,"technology_fit":15,"commercial_potential":20,"client_quality":15,"market_potential":10,"engagement_potential":10,"feasibility":5}'::jsonb;
    evaluation jsonb := '{"eligibility":{"status":"eligible","reasons":[],"matched_services":["web_development"]},"qualification":{"status":"approved","score":72,"priority":"medium","config_version":1},"criteria":{}}'::jsonb;
    evaluation_73 jsonb := '{"eligibility":{"status":"eligible","reasons":[],"matched_services":["web_development"]},"qualification":{"status":"approved","score":73,"priority":"medium","config_version":1},"criteria":{}}'::jsonb;
BEGIN
    SELECT id INTO association_id FROM public.organization_opportunity_associations
     WHERE organization_id='a1000000-0000-4000-8000-000000000001';
    config_row := public.save_organization_qualification_config_cas(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',0,
      rules, weights,
      true,'qa-config-create-1');
    IF config_row.version <> 1 THEN RAISE EXCEPTION 'configuration version did not start at 1'; END IF;
    BEGIN
      PERFORM public.save_organization_qualification_config_cas(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',1,
        rules, pg_catalog.jsonb_set(weights, '{service_fit}', '24'::jsonb), true, 'qa-invalid-weights');
      RAISE EXCEPTION 'unsupported scoring weights unexpectedly accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
    IF (SELECT version FROM public.organization_qualification_configs
        WHERE organization_id='a1000000-0000-4000-8000-000000000001') <> 1
       OR (SELECT count(*) FROM public.organization_qualification_config_history
           WHERE organization_id='a1000000-0000-4000-8000-000000000001') <> 1 THEN
        RAISE EXCEPTION 'invalid configuration caused a partial write';
    END IF;
    config_row := public.save_organization_qualification_config_cas(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',0,
      rules, weights,
      true,'qa-config-create-1');
    IF config_row.version <> 1 THEN RAISE EXCEPTION 'configuration retry was not idempotent'; END IF;
    IF (SELECT count(*) FROM public.organization_qualification_config_history
        WHERE organization_id='a1000000-0000-4000-8000-000000000001') <> 1 THEN
        RAISE EXCEPTION 'configuration history is not idempotent';
    END IF;
    BEGIN
      PERFORM public.save_organization_qualification_config_cas(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',0,
        pg_catalog.jsonb_set(rules, '{minimum_qualification_score}', '66'::jsonb), weights,
        true,'qa-config-create-1');
      RAISE EXCEPTION 'configuration idempotency key accepted a different payload';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    legacy_decision := pg_catalog.jsonb_set(evaluation, '{qualification}',
      '{"status":"approved","score":72,"priority":"medium"}'::jsonb);
    INSERT INTO public.opportunity_qualification_history(
      organization_id,association_id,actor_id,action,after_state,idempotency_key
    ) VALUES (
      'a1000000-0000-4000-8000-000000000001', association_id,
      'a2000000-0000-4000-8000-000000000001', 'eligibility_recorded',
      pg_catalog.jsonb_build_object('eligibility_status','eligible','qualification_score',72,
                                    'evaluation',legacy_decision),
      'qa-legacy-eval-no-version'
    );
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        association_id,1,'eligible',72,legacy_decision,'qa-legacy-eval-no-version');
      RAISE EXCEPTION 'legacy history without config version was guessed during retry';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
      PERFORM public.save_organization_qualification_config_cas(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',0,
        rules, weights,
        true,'qa-config-stale');
      RAISE EXCEPTION 'stale config version unexpectedly accepted';
    EXCEPTION WHEN serialization_failure THEN NULL; END;

    association_row := public.record_opportunity_evaluation(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
      association_id,1,'eligible',72,evaluation,'qa-eval-1');
    IF association_row.qualifying_status <> 'approved' OR association_row.qualification_score <> 72
       OR association_row.qualification_config_version <> 1 THEN
        RAISE EXCEPTION 'authorized evaluation did not persist the approved score';
    END IF;
    UPDATE public.organization_opportunity_associations SET
      eligibility_status='pending', qualifying_status='pending',
      qualification_score=NULL, qualification_config_version=NULL
     WHERE id=association_id;
    association_row := public.record_opportunity_evaluation(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
      association_id,1,'eligible',72,evaluation,'qa-eval-1');
    IF association_row.qualifying_status <> 'approved' OR association_row.qualification_score <> 72 THEN
        RAISE EXCEPTION 'evaluation retry did not return the original idempotent result';
    END IF;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        association_id,2,'eligible',72,evaluation,'qa-eval-1');
      RAISE EXCEPTION 'same idempotency key was accepted with a different expected config version';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000005',
        association_id,1,'eligible',72,evaluation,'qa-eval-1');
      RAISE EXCEPTION 'same idempotency key was accepted for a different actor';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        (SELECT id FROM public.organization_opportunity_associations
         WHERE canonical_project_id='a3000000-0000-4000-8000-000000000003'),
        1,'eligible',72,evaluation,'qa-eval-1');
      RAISE EXCEPTION 'same idempotency key was accepted for a different association';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    IF (SELECT qualifying_status FROM public.organization_opportunity_associations WHERE id=association_id) <> 'pending' THEN
        RAISE EXCEPTION 'evaluation retry rewrote state after a later operation';
    END IF;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        association_id,1,'eligible',72,
        pg_catalog.jsonb_set(evaluation, '{qualification,status}', '"rejected"'::jsonb),
        'qa-eval-inconsistent');
      RAISE EXCEPTION 'inconsistent decision payload unexpectedly accepted';
    EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
    IF (SELECT qualifying_status FROM public.organization_opportunity_associations WHERE id=association_id) <> 'pending'
       OR EXISTS (SELECT 1 FROM public.opportunity_qualification_history
                  WHERE organization_id='a1000000-0000-4000-8000-000000000001'
                    AND idempotency_key='qa-eval-inconsistent') THEN
        RAISE EXCEPTION 'failed evaluation was not rolled back atomically';
    END IF;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        association_id,1,'eligible',73,evaluation_73,'qa-eval-1');
      RAISE EXCEPTION 'evaluation idempotency key accepted a different payload';
    EXCEPTION WHEN unique_violation THEN NULL; END;
    IF (SELECT count(*) FROM public.opportunity_qualification_history
        WHERE organization_id='a1000000-0000-4000-8000-000000000001' AND idempotency_key='qa-eval-1') <> 1 THEN
        RAISE EXCEPTION 'evaluation retry created duplicate history';
    END IF;
    IF (SELECT after_state -> 'evaluation' -> 'qualification' ->> 'config_version'
        FROM public.opportunity_qualification_history
        WHERE organization_id='a1000000-0000-4000-8000-000000000001'
          AND idempotency_key='qa-eval-1') <> '1' THEN
        RAISE EXCEPTION 'evaluation audit does not preserve the configuration version';
    END IF;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        association_id,2,'eligible',72,evaluation,'qa-eval-stale');
      RAISE EXCEPTION 'stale configuration version unexpectedly accepted';
    EXCEPTION WHEN serialization_failure THEN NULL; END;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        'a3000000-0000-4000-8000-000000000002',1,'eligible',72,evaluation,'qa-cross-tenant');
      RAISE EXCEPTION 'cross-tenant association unexpectedly accepted';
    EXCEPTION WHEN no_data_found THEN NULL; END;
    BEGIN
      PERFORM public.save_organization_qualification_config_cas(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000002',1,
        rules, weights,
        true,'qa-viewer-denied');
      RAISE EXCEPTION 'viewer configuration write unexpectedly accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000002',
        association_id,1,'eligible',72,evaluation,'qa-viewer-eval-denied');
      RAISE EXCEPTION 'viewer evaluation write unexpectedly accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    BEGIN
      PERFORM public.save_organization_qualification_config_cas(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000004',1,
        rules,weights,true,'qa-inactive-membership-denied');
      RAISE EXCEPTION 'inactive Admin membership unexpectedly authorized';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    UPDATE public.organizations SET status='inactive'
     WHERE id='a1000000-0000-4000-8000-000000000002';
    BEGIN
      PERFORM public.save_organization_qualification_config_cas(
        'a1000000-0000-4000-8000-000000000002','a2000000-0000-4000-8000-000000000003',0,
        rules,weights,true,'qa-inactive-organization-denied');
      RAISE EXCEPTION 'inactive organization unexpectedly authorized';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    config_row := public.save_organization_qualification_config_cas(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',1,
      pg_catalog.jsonb_set(rules, '{minimum_qualification_score}', '66'::jsonb),
      weights, true, 'qa-config-version-2');
    IF config_row.version <> 2
       OR (SELECT from_version FROM public.organization_qualification_config_history
           WHERE organization_id='a1000000-0000-4000-8000-000000000001' AND to_version=2) <> 1
       OR (SELECT count(*) FROM public.organization_qualification_config_history
           WHERE organization_id='a1000000-0000-4000-8000-000000000001') <> 2 THEN
        RAISE EXCEPTION 'configuration version history is inconsistent';
    END IF;
    config_row := public.save_organization_qualification_config_cas(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',2,
      pg_catalog.jsonb_set(rules, '{minimum_qualification_score}', '66'::jsonb),
      weights, false, 'qa-config-disabled');
    IF config_row.version <> 3 OR config_row.enabled THEN
        RAISE EXCEPTION 'disabled configuration state was not persisted';
    END IF;
    BEGIN
      PERFORM public.record_opportunity_evaluation(
        'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',
        association_id,3,'eligible',72,
        pg_catalog.jsonb_set(evaluation, '{qualification,config_version}', '3'::jsonb),
        'qa-disabled-config-evaluation');
      RAISE EXCEPTION 'evaluation succeeded with a disabled organization configuration';
    EXCEPTION WHEN serialization_failure THEN NULL; END;
    IF EXISTS (SELECT 1 FROM public.opportunity_qualification_history
               WHERE organization_id='a1000000-0000-4000-8000-000000000001'
                 AND idempotency_key='qa-disabled-config-evaluation') THEN
        RAISE EXCEPTION 'disabled configuration created a qualification history entry';
    END IF;
    config_row := public.save_organization_qualification_config_cas(
      'a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',3,
      pg_catalog.jsonb_set(rules, '{minimum_qualification_score}', '66'::jsonb),
      weights, true, 'qa-config-reenabled');
    IF config_row.version <> 4 OR NOT config_row.enabled THEN
        RAISE EXCEPTION 'configuration re-enable did not advance the version';
    END IF;
END;
$test$;

SAVEPOINT qualification_external_transaction_rollback;
SELECT (public.record_opportunity_evaluation(
 'a1000000-0000-4000-8000-000000000001',
 'a2000000-0000-4000-8000-000000000001',
 (SELECT id FROM public.organization_opportunity_associations
  WHERE organization_id='a1000000-0000-4000-8000-000000000001'
    AND canonical_project_id='a3000000-0000-4000-8000-000000000001'),
 4, 'pending', NULL,
 '{"eligibility":{"status":"pending","reasons":["synthetic rollback probe"],"matched_services":[]},"qualification":{"status":"pending","score":null,"priority":null,"config_version":4},"criteria":{}}'::jsonb,
 'qa-eval-transaction-rollback'
)).id;
ROLLBACK TO SAVEPOINT qualification_external_transaction_rollback;
DO $rollback_assertion$
BEGIN
    IF (SELECT qualifying_status FROM public.organization_opportunity_associations
        WHERE organization_id='a1000000-0000-4000-8000-000000000001'
          AND canonical_project_id='a3000000-0000-4000-8000-000000000001') <> 'pending'
       OR EXISTS (SELECT 1 FROM public.opportunity_qualification_history
                  WHERE organization_id='a1000000-0000-4000-8000-000000000001'
                    AND idempotency_key='qa-eval-transaction-rollback') THEN
        RAISE EXCEPTION 'outer transaction rollback did not revert evaluation and audit together';
    END IF;
END;
$rollback_assertion$;

DO $privileges$
BEGIN
    IF has_function_privilege('anon',
          'public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)', 'EXECUTE')
       OR has_function_privilege('authenticated',
          'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role',
          'public.save_organization_qualification_config_cas(uuid,uuid,integer,jsonb,jsonb,boolean,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role',
          'public.record_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'qualification RPC execution grants are not restricted to service_role';
    END IF;
    IF has_table_privilege('anon','public.organization_qualification_config_history','SELECT')
       OR has_table_privilege('authenticated','public.organization_qualification_config_history','SELECT')
       OR NOT has_table_privilege('service_role','public.organization_qualification_config_history','SELECT')
       OR has_table_privilege('service_role','public.organization_qualification_config_history','INSERT') THEN
        RAISE EXCEPTION 'qualification history table privileges are not least-privilege';
    END IF;
    BEGIN
      EXECUTE 'SET LOCAL ROLE anon';
      PERFORM count(*) FROM public.organization_qualification_config_history;
      RAISE EXCEPTION 'anon read of private configuration history unexpectedly succeeded';
    EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    EXECUTE 'RESET ROLE';
    BEGIN
      EXECUTE 'SET LOCAL ROLE service_role';
      PERFORM count(*) FROM public.organization_qualification_config_history;
      BEGIN
        INSERT INTO public.organization_qualification_config_history
          (organization_id,actor_id,to_version,after_state,idempotency_key)
        VALUES ('a1000000-0000-4000-8000-000000000001','a2000000-0000-4000-8000-000000000001',99,'{}','direct-write-denied');
        RAISE EXCEPTION 'service role direct history write unexpectedly succeeded';
      EXCEPTION WHEN insufficient_privilege THEN NULL; END;
    END;
    EXECUTE 'RESET ROLE';
END;
$privileges$;

ROLLBACK;
\echo QUALIFICATION_ATOMIC_WORKFLOW=PASS
