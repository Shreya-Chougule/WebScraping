-- Two-session assignment and pricing idempotency checks.
-- Run only against a disposable local PostgreSQL 17 database that has the
-- candidate migration chain applied. This script commits synthetic records;
-- discard the whole disposable database after validation.
CREATE EXTENSION IF NOT EXISTS dblink;

INSERT INTO public.organizations(id,slug,name,status)
VALUES ('11000000-0000-0000-0000-000000000001','concurrency-a','Synthetic concurrency','active');
INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,is_anonymous,raw_user_meta_data) VALUES
 ('21000000-0000-0000-0000-000000000001','concurrency-admin@example.test',now(),now(),false,'{}'),
 ('21000000-0000-0000-0000-000000000002','concurrency-employee-a@example.test',now(),now(),false,'{}'),
 ('21000000-0000-0000-0000-000000000003','concurrency-employee-b@example.test',now(),now(),false,'{}');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000001','admin','active','owner_bootstrap',NULL),
 ('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000002','employee','active','invitation','21000000-0000-0000-0000-000000000001'),
 ('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000003','employee','active','invitation','21000000-0000-0000-0000-000000000001');
INSERT INTO public.projects(id,original_url) VALUES
 ('31000000-0000-0000-0000-000000000001','https://synthetic.example.test/race-assignment'),
 ('31000000-0000-0000-0000-000000000002','https://synthetic.example.test/race-pricing');
INSERT INTO public.organization_opportunity_associations(organization_id,canonical_project_id,linked_by,
  eligibility_status,qualifying_status,qualification_score,qualification_config_version,
  qualification_reason,workflow_status,idempotency_key) VALUES
 ('11000000-0000-0000-0000-000000000001','31000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000001','eligible','approved',80,1,'synthetic concurrency fixture','open','race-assignment-opp'),
 ('11000000-0000-0000-0000-000000000001','31000000-0000-0000-0000-000000000002','21000000-0000-0000-0000-000000000001','eligible','approved',80,1,'synthetic concurrency fixture','open','race-pricing-opp');
SELECT public.set_organization_workforce_settings('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000002','available',5);
SELECT public.set_organization_workforce_settings('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000003','available',5);
SELECT public.transition_opportunity_assignment('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000001',
  (SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='race-pricing-opp'),
  '21000000-0000-0000-0000-000000000002','manual',NULL,'pricing fixture assignment','pricing-fixture-assignment','{}'::jsonb);
SELECT public.create_business_contact('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000002',
  '41000000-0000-0000-0000-000000000001',(SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='race-pricing-opp'),
  'Synthetic contact','pricing@example.test',NULL,NULL,'synthetic',false,false,'pricing-fixture-contact');
SELECT public.create_business_deal_details('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000002',
  (SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='race-pricing-opp'),
  '41000000-0000-0000-0000-000000000001','pricing-fixture-deal','{"title":"Synthetic pricing race"}'::jsonb);
SELECT public.create_business_proposal('11000000-0000-0000-0000-000000000001','21000000-0000-0000-0000-000000000002',
  (SELECT id FROM public.business_deals WHERE idempotency_key='pricing-fixture-deal'),'USD',
  '{"title":"Synthetic pricing race proposal"}'::jsonb,'pricing-fixture-proposal');

CREATE FUNCTION public.task1_try_assignment_race(p_target uuid,p_key text) RETURNS text
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $function$
BEGIN
  PERFORM public.transition_opportunity_assignment('11000000-0000-0000-0000-000000000001',
    '21000000-0000-0000-0000-000000000001',
    (SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='race-assignment-opp'),
    p_target,'manual',NULL,'parallel synthetic assignment',p_key,'{}'::jsonb);
  RETURN 'assigned';
EXCEPTION WHEN unique_violation THEN RETURN 'occupied';
END;
$function$;

SELECT dblink_connect('task1_assignment_a', format(
  'host=127.0.0.1 port=%s dbname=%s user=postgres', :'task1_port', :'task1_database'));
SELECT dblink_connect('task1_assignment_b', format(
  'host=127.0.0.1 port=%s dbname=%s user=postgres', :'task1_port', :'task1_database'));
SELECT dblink_send_query('task1_assignment_a', $$SELECT public.task1_try_assignment_race('21000000-0000-0000-0000-000000000002','race-assignment-a')$$);
SELECT dblink_send_query('task1_assignment_b', $$SELECT public.task1_try_assignment_race('21000000-0000-0000-0000-000000000003','race-assignment-b')$$);
CREATE TEMP TABLE task1_assignment_results(result text);
INSERT INTO task1_assignment_results SELECT result FROM dblink_get_result('task1_assignment_a') AS t(result text);
INSERT INTO task1_assignment_results SELECT result FROM dblink_get_result('task1_assignment_b') AS t(result text);
DO $assert_assignment_race$
BEGIN
  IF (SELECT count(*) FROM task1_assignment_results WHERE result='assigned')<>1
     OR (SELECT count(*) FROM task1_assignment_results WHERE result='occupied')<>1
     OR (SELECT count(*) FROM public.opportunity_assignments
         WHERE organization_id='11000000-0000-0000-0000-000000000001'
           AND opportunity_id=(SELECT id FROM public.organization_opportunity_associations WHERE idempotency_key='race-assignment-opp')
           AND is_current AND status='active')<>1 THEN
    RAISE EXCEPTION 'concurrent assignment did not preserve a single current owner';
  END IF;
END;
$assert_assignment_race$;
SELECT dblink_disconnect('task1_assignment_a');
SELECT dblink_disconnect('task1_assignment_b');
DROP FUNCTION public.task1_try_assignment_race(uuid,text);

SELECT dblink_connect('task1_pricing_a', format(
  'host=127.0.0.1 port=%s dbname=%s user=postgres', :'task1_port', :'task1_database'));
SELECT dblink_connect('task1_pricing_b', format(
  'host=127.0.0.1 port=%s dbname=%s user=postgres', :'task1_port', :'task1_database'));
SELECT dblink_send_query('task1_pricing_a', $$SELECT id::text FROM public.request_business_pricing_approval(
  '11000000-0000-0000-0000-000000000001',
  (SELECT id FROM public.business_proposals WHERE idempotency_key='pricing-fixture-proposal'),
  '21000000-0000-0000-0000-000000000002',
  'synthetic concurrent request','pricing-race-key')$$);
SELECT dblink_send_query('task1_pricing_b', $$SELECT id::text FROM public.request_business_pricing_approval(
  '11000000-0000-0000-0000-000000000001',
  (SELECT id FROM public.business_proposals WHERE idempotency_key='pricing-fixture-proposal'),
  '21000000-0000-0000-0000-000000000002',
  'synthetic concurrent request','pricing-race-key')$$);
CREATE TEMP TABLE task1_pricing_results(id text);
INSERT INTO task1_pricing_results SELECT id FROM dblink_get_result('task1_pricing_a') AS t(id text);
INSERT INTO task1_pricing_results SELECT id FROM dblink_get_result('task1_pricing_b') AS t(id text);
DO $assert_pricing_race$
BEGIN
  IF (SELECT count(*) FROM task1_pricing_results)<>2
     OR (SELECT count(DISTINCT id) FROM task1_pricing_results)<>1
     OR (SELECT count(*) FROM public.business_pricing_approvals WHERE idempotency_key='pricing-race-key')<>1 THEN
    RAISE EXCEPTION 'concurrent pricing request was not idempotent';
  END IF;
END;
$assert_pricing_race$;
SELECT dblink_disconnect('task1_pricing_a');
SELECT dblink_disconnect('task1_pricing_b');

-- A separate application/connection can observe the committed data, proving
-- that these rows are not process-local repository state.
DO $assert_restart_persistence$
BEGIN
  IF NOT EXISTS(SELECT 1 FROM public.business_proposals WHERE idempotency_key='pricing-fixture-proposal')
     OR NOT EXISTS(SELECT 1 FROM public.opportunity_assignments
       WHERE idempotency_key IN ('race-assignment-a','race-assignment-b') AND is_current AND status='active')
     OR NOT EXISTS(SELECT 1 FROM public.business_pricing_approvals WHERE idempotency_key='pricing-race-key') THEN
    RAISE EXCEPTION 'committed data was not visible to a new database connection';
  END IF;
END;
$assert_restart_persistence$;
