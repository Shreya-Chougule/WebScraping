-- Disposable local-only acceptance checks for migrations 32 and 33.
-- Exercises real PostgreSQL RPCs, persistence, tenant scope and audit history.
BEGIN;

INSERT INTO auth.users(id,email) VALUES
 ('31000000-0000-4000-8000-000000000001','workforce-admin@example.test'),
 ('31000000-0000-4000-8000-000000000002','workforce-manager@example.test'),
 ('31000000-0000-4000-8000-000000000003','workforce-in-team@example.test'),
 ('31000000-0000-4000-8000-000000000004','workforce-out-team@example.test'),
 ('31000000-0000-4000-8000-000000000005','workforce-viewer@example.test'),
 ('31000000-0000-4000-8000-000000000006','workforce-other-org-admin@example.test');

INSERT INTO public.users(id,email,full_name) VALUES
 ('31000000-0000-4000-8000-000000000001','workforce-admin@example.test','Synthetic Admin'),
 ('31000000-0000-4000-8000-000000000002','workforce-manager@example.test','Synthetic Manager'),
 ('31000000-0000-4000-8000-000000000003','workforce-in-team@example.test','Synthetic Teammate'),
 ('31000000-0000-4000-8000-000000000004','workforce-out-team@example.test','Synthetic Outside Employee'),
 ('31000000-0000-4000-8000-000000000005','workforce-viewer@example.test','Synthetic Viewer'),
 ('31000000-0000-4000-8000-000000000006','workforce-other-org-admin@example.test','Other Org Admin');

INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('32000000-0000-4000-8000-000000000001','workforce-scope-a','Workforce Scope A','active'),
 ('32000000-0000-4000-8000-000000000002','workforce-scope-b','Workforce Scope B','active');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002','team_manager','active','admin_action','31000000-0000-4000-8000-000000000001'),
 ('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000003','employee','active','admin_action','31000000-0000-4000-8000-000000000001'),
 ('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000004','employee','active','admin_action','31000000-0000-4000-8000-000000000001'),
 ('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000005','viewer','active','admin_action','31000000-0000-4000-8000-000000000001'),
 ('32000000-0000-4000-8000-000000000002','31000000-0000-4000-8000-000000000006','admin','active','owner_bootstrap',NULL);

SET ROLE service_role;
SELECT public.create_organization_team('32000000-0000-4000-8000-000000000001',
 '31000000-0000-4000-8000-000000000001','Managed Team','workforce-team-create-01');
RESET ROLE;

DO $team_id$
DECLARE v_team uuid;
BEGIN
 SELECT id INTO v_team FROM public.teams WHERE organization_id='32000000-0000-4000-8000-000000000001'
  AND normalized_name='managed team';
 IF v_team IS NULL THEN RAISE EXCEPTION 'workforce_team_missing'; END IF;
 PERFORM pg_catalog.set_config('scrapescout.test_workforce_team',v_team::text,true);
END;
$team_id$;

SET ROLE service_role;
SELECT public.set_organization_team_member('32000000-0000-4000-8000-000000000001',
 pg_catalog.current_setting('scrapescout.test_workforce_team')::uuid,
 '31000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002','active','workforce-team-manager-01');
SELECT public.set_organization_team_member('32000000-0000-4000-8000-000000000001',
 pg_catalog.current_setting('scrapescout.test_workforce_team')::uuid,
 '31000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000003','active','workforce-team-member-01');
SELECT public.set_organization_workforce_profile('32000000-0000-4000-8000-000000000001',
 '31000000-0000-4000-8000-000000000002','31000000-0000-4000-8000-000000000003',
 'available',3,ARRAY['Python','React']);
SELECT public.set_organization_workforce_profile('32000000-0000-4000-8000-000000000001',
 '31000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000004',
 'available',2,ARRAY['PostgreSQL']);
RESET ROLE;

DO $profile_scope$
DECLARE visible_count integer; skill_list text[];
BEGIN
 SELECT count(*) INTO visible_count
  FROM public.list_organization_workforce('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002');
 SELECT skills INTO skill_list
  FROM public.list_organization_workforce('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002')
  LIMIT 1;
 IF visible_count<>1 OR skill_list IS DISTINCT FROM ARRAY['Python','React']::text[] THEN
  RAISE EXCEPTION 'manager_workforce_scope_or_skills_failed';
 END IF;
 IF (SELECT count(*) FROM public.organization_workforce_profile_audit
      WHERE organization_id='32000000-0000-4000-8000-000000000001')<>2 THEN
  RAISE EXCEPTION 'workforce_profile_audit_missing';
 END IF;
 BEGIN
  PERFORM public.list_organization_workforce(
   '32000000-0000-4000-8000-000000000002','31000000-0000-4000-8000-000000000002');
  RAISE EXCEPTION 'cross_tenant_workforce_query_was_allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN
  PERFORM public.set_organization_workforce_profile('32000000-0000-4000-8000-000000000001',
   '31000000-0000-4000-8000-000000000002','31000000-0000-4000-8000-000000000004',
   'available',3,ARRAY['Go']);
  RAISE EXCEPTION 'manager_updated_employee_outside_team';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN
  PERFORM public.list_organization_workforce('32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000005');
  RAISE EXCEPTION 'viewer_read_workforce';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END;
$profile_scope$;

DO $profile_atomicity$
DECLARE before_row public.organization_workforce_settings%ROWTYPE;
        after_row public.organization_workforce_settings%ROWTYPE;
BEGIN
 UPDATE public.organization_workforce_settings SET current_workload=2
  WHERE organization_id='32000000-0000-4000-8000-000000000001'
    AND user_id='31000000-0000-4000-8000-000000000003';
 SELECT * INTO before_row FROM public.organization_workforce_settings
  WHERE organization_id='32000000-0000-4000-8000-000000000001'
    AND user_id='31000000-0000-4000-8000-000000000003';
 BEGIN
  PERFORM public.set_organization_workforce_profile('32000000-0000-4000-8000-000000000001',
   '31000000-0000-4000-8000-000000000002','31000000-0000-4000-8000-000000000003',
   'available',1,ARRAY['Rust']);
  RAISE EXCEPTION 'capacity_below_workload_was_allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 SELECT * INTO after_row FROM public.organization_workforce_settings
  WHERE organization_id='32000000-0000-4000-8000-000000000001'
    AND user_id='31000000-0000-4000-8000-000000000003';
 IF after_row.capacity IS DISTINCT FROM before_row.capacity
    OR after_row.skills IS DISTINCT FROM before_row.skills
    OR (SELECT count(*) FROM public.organization_workforce_profile_audit
        WHERE organization_id='32000000-0000-4000-8000-000000000001')<>2 THEN
  RAISE EXCEPTION 'failed_workforce_profile_write_was_not_atomic';
 END IF;
 UPDATE public.organization_workforce_settings SET current_workload=0
  WHERE organization_id='32000000-0000-4000-8000-000000000001'
    AND user_id='31000000-0000-4000-8000-000000000003';
 BEGIN
  PERFORM public.set_organization_workforce_profile('32000000-0000-4000-8000-000000000001',
   '31000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000004',
   'available',2,ARRAY['Python',' python ']);
  RAISE EXCEPTION 'duplicate_normalized_skill_was_allowed';
 EXCEPTION WHEN invalid_parameter_value THEN NULL; END;
END;
$profile_atomicity$;

INSERT INTO public.projects(id,title,description,required_technologies,original_url,category)
VALUES ('33000000-0000-4000-8000-000000000001','Synthetic approved project',
 'Synthetic, already-approved project for local assignment-scope testing.',ARRAY['Python'],
 'https://example.test/projects/workforce-scope','Software Development');
INSERT INTO public.organization_opportunity_associations(
 id,organization_id,canonical_project_id,linked_by,eligibility_status,qualifying_status,
 qualification_score,qualification_config_version,qualification_reason,idempotency_key
) VALUES (
 '34000000-0000-4000-8000-000000000001','32000000-0000-4000-8000-000000000001',
 '33000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000001',
 'eligible','approved',82,1,'Synthetic verified local acceptance fixture','workforce-association-01'
);

SET ROLE service_role;
DO $assignment_scope$
DECLARE assignment_id uuid; retry_id uuid; assignment_count integer;
BEGIN
 BEGIN
  PERFORM public.transition_opportunity_assignment(
   '32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002',
   '34000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000004',
   'manual',NULL,'Must reject outside-team target','workforce-assign-denied-01','{}'::jsonb);
  RAISE EXCEPTION 'manager_assigned_outside_team_employee';
 EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 SELECT id INTO assignment_id FROM public.transition_opportunity_assignment(
  '32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002',
  '34000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000003',
  'manual',NULL,'Synthetic, scoped assignment','workforce-assign-once-01','{}'::jsonb);
 SELECT id INTO retry_id FROM public.transition_opportunity_assignment(
  '32000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000002',
  '34000000-0000-4000-8000-000000000001','31000000-0000-4000-8000-000000000003',
  'manual',NULL,'Synthetic, scoped assignment','workforce-assign-once-01','{}'::jsonb);
 IF assignment_id IS NULL OR assignment_id IS DISTINCT FROM retry_id THEN
  RAISE EXCEPTION 'assignment_retry_did_not_return_original';
 END IF;
 SELECT count(*) INTO assignment_count FROM public.opportunity_assignments
  WHERE organization_id='32000000-0000-4000-8000-000000000001'
    AND opportunity_id='34000000-0000-4000-8000-000000000001' AND is_current;
 IF assignment_count<>1 THEN RAISE EXCEPTION 'duplicate_current_assignment'; END IF;
 IF (SELECT current_workload FROM public.organization_workforce_settings
     WHERE organization_id='32000000-0000-4000-8000-000000000001'
       AND user_id='31000000-0000-4000-8000-000000000003')<>1 THEN
  RAISE EXCEPTION 'assignment_retry_incremented_workload';
 END IF;
 IF (SELECT count(*) FROM public.opportunity_assignment_history
     WHERE organization_id='32000000-0000-4000-8000-000000000001'
       AND idempotency_key='workforce-assign-once-01')<>1 THEN
  RAISE EXCEPTION 'assignment_history_retry_not_idempotent';
 END IF;
END;
$assignment_scope$;
RESET ROLE;

DO $rollback$
BEGIN
 IF (SELECT count(*) FROM public.opportunity_assignments
     WHERE organization_id='32000000-0000-4000-8000-000000000001')<>1 THEN
  RAISE EXCEPTION 'unauthorized_assignment_persisted';
 END IF;
END;
$rollback$;

ROLLBACK;
