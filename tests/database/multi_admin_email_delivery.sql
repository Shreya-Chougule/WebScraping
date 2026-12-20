-- Disposable PostgreSQL 17 integration acceptance for migration 37.
-- Synthetic values only. The enclosing rehearsal drops the database afterward.
CREATE EXTENSION IF NOT EXISTS dblink;

INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,raw_user_meta_data) VALUES
 ('23000000-0000-4000-8000-000000000001','admin-a@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000002','admin-b@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000003','employee@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000004','invited-admin@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000005','mail-invite@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000006','race-admin-a@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000007','race-admin-b@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('23000000-0000-4000-8000-000000000008','notification-employee@example.test',pg_catalog.now(),pg_catalog.now(),'{}');
INSERT INTO public.users(id,email,full_name) VALUES
 ('23000000-0000-4000-8000-000000000001','admin-a@example.test','Synthetic Admin A'),
 ('23000000-0000-4000-8000-000000000002','admin-b@example.test','Synthetic Admin B'),
 ('23000000-0000-4000-8000-000000000003','employee@example.test','Synthetic Employee'),
 ('23000000-0000-4000-8000-000000000005','mail-invite@example.test','Synthetic Mail Invite'),
 ('23000000-0000-4000-8000-000000000006','race-admin-a@example.test','Synthetic Race Admin A'),
 ('23000000-0000-4000-8000-000000000007','race-admin-b@example.test','Synthetic Race Admin B'),
 ('23000000-0000-4000-8000-000000000008','notification-employee@example.test','Synthetic Notification Employee');
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('24000000-0000-4000-8000-000000000001','multi-admin-email-test','Synthetic Multi Admin Email','active'),
 ('24000000-0000-4000-8000-000000000002','multi-admin-race-test','Synthetic Concurrent Admin','active');
INSERT INTO public.organization_memberships(
 organization_id,user_id,role,status,created_via,invited_by
) VALUES
 ('24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000002','admin','active','admin_action','23000000-0000-4000-8000-000000000001'),
 ('24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000003','employee','active','admin_action','23000000-0000-4000-8000-000000000001'),
 ('24000000-0000-4000-8000-000000000002','23000000-0000-4000-8000-000000000006','admin','active','owner_bootstrap',NULL),
 ('24000000-0000-4000-8000-000000000002','23000000-0000-4000-8000-000000000007','admin','active','admin_action','23000000-0000-4000-8000-000000000006'),
 ('24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000008','employee','active','admin_action','23000000-0000-4000-8000-000000000001');

SET ROLE service_role;
SELECT public.change_organization_membership(
 '24000000-0000-4000-8000-000000000001',(SELECT id FROM public.organization_memberships
   WHERE organization_id='24000000-0000-4000-8000-000000000001' AND user_id='23000000-0000-4000-8000-000000000003'),
 '23000000-0000-4000-8000-000000000001','admin','active','multi-admin-promote-01');
SELECT public.create_organization_invitation(
 '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
 'INVITED-ADMIN@example.test','admin',repeat('1',64),pg_catalog.now()+interval '1 day','multi-admin-invite-01');
SELECT public.accept_organization_invitation(repeat('1',64),'23000000-0000-4000-8000-000000000004','multi-admin-accept-01');
SELECT public.create_organization_invitation(
 '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
 'mail-invite@example.test','employee',repeat('2',64),pg_catalog.now()+interval '1 day','email-invite-01');
SELECT public.rotate_organization_invitation_token(
 '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
 (SELECT id FROM public.organization_invitations WHERE token_digest=repeat('2',64)),repeat('3',64),'email-invite-retry-01');
SELECT public.record_organization_invitation_email_delivery(
 '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
 (SELECT id FROM public.organization_invitations WHERE token_digest=repeat('3',64)),
 'accepted','provider-synthetic-1','email-invite-accepted-01');
SELECT public.set_own_organization_email_preference('24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',true);
SELECT public.get_own_organization_email_preference('24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001');
SELECT public.create_business_notification(
 '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
 'qualification-review-synthetic-1','qualification_review',NULL,NULL,
 '{"title":"Synthetic qualification review"}'::jsonb,
 ARRAY['23000000-0000-4000-8000-000000000001']::uuid[],NULL);
SELECT public.create_business_notification(
 '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
 'workflow-summary-synthetic-1','workflow_summary',NULL,NULL,
 '{"title":"Synthetic workflow summary"}'::jsonb,
 ARRAY['23000000-0000-4000-8000-000000000001']::uuid[],NULL);
RESET ROLE;

DO $assertions$
DECLARE invited public.organization_invitations%ROWTYPE;
BEGIN
 IF (SELECT count(*) FROM public.organization_memberships
      WHERE organization_id='24000000-0000-4000-8000-000000000001' AND role='admin' AND status='active')<>4 THEN
   RAISE EXCEPTION 'multi_admin_promotion_or_invitation_acceptance_failed';
 END IF;
 SELECT * INTO invited FROM public.organization_invitations WHERE token_digest=repeat('3',64);
 IF invited.email_delivery_status<>'accepted' OR invited.email_delivery_attempts<>1
    OR invited.email_provider_reference<>'provider-synthetic-1' THEN
   RAISE EXCEPTION 'invitation_email_delivery_status_failed';
 END IF;
 IF public.get_own_organization_email_preference(
      '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001') IS DISTINCT FROM true THEN
   RAISE EXCEPTION 'email_preference_persistence_failed';
 END IF;
 IF has_table_privilege('anon','public.organization_member_email_preferences','SELECT')
    OR has_table_privilege('authenticated','public.organization_member_email_preferences','SELECT')
    OR NOT has_table_privilege('service_role','public.organization_member_email_preferences','SELECT') THEN
   RAISE EXCEPTION 'email_preference_table_privileges_failed';
 END IF;
 IF NOT EXISTS(SELECT 1 FROM public.membership_audit WHERE organization_id='24000000-0000-4000-8000-000000000001'
      AND action='membership_updated' AND after_values->>'role'='admin')
    OR NOT EXISTS(SELECT 1 FROM public.membership_audit WHERE organization_id='24000000-0000-4000-8000-000000000001'
      AND action='invitation_accepted') THEN
   RAISE EXCEPTION 'multi_admin_audit_history_missing';
 END IF;
 IF (SELECT count(*) FROM public.business_notification_events
     WHERE organization_id='24000000-0000-4000-8000-000000000001'
       AND category IN ('qualification_review','workflow_summary'))<>2 THEN
   RAISE EXCEPTION 'new_notification_categories_not_persisted';
 END IF;
END;
$assertions$;

DO $notification_recipient_denial$
BEGIN
 BEGIN
   PERFORM public.create_business_notification(
    '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
    'qualification-review-employee-denial','qualification_review',NULL,NULL,
    '{"title":"Synthetic restricted qualification review"}'::jsonb,
    ARRAY['23000000-0000-4000-8000-000000000008']::uuid[],NULL);
   RAISE EXCEPTION 'qualification_review_non_admin_recipient_allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
 BEGIN
   PERFORM public.create_business_notification(
    '24000000-0000-4000-8000-000000000001','23000000-0000-4000-8000-000000000001',
    'workflow-summary-cross-recipient-denial','workflow_summary',NULL,NULL,
    '{"title":"Synthetic restricted workflow summary"}'::jsonb,
    ARRAY['23000000-0000-4000-8000-000000000002']::uuid[],NULL);
   RAISE EXCEPTION 'workflow_summary_other_recipient_allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END;
$notification_recipient_denial$;

SET ROLE service_role;
SELECT public.change_organization_membership(
 '24000000-0000-4000-8000-000000000001',(SELECT id FROM public.organization_memberships
   WHERE organization_id='24000000-0000-4000-8000-000000000001' AND user_id='23000000-0000-4000-8000-000000000002'),
 '23000000-0000-4000-8000-000000000001','admin','suspended','multi-admin-suspend-01');
SELECT public.change_organization_membership(
 '24000000-0000-4000-8000-000000000001',(SELECT id FROM public.organization_memberships
   WHERE organization_id='24000000-0000-4000-8000-000000000001' AND user_id='23000000-0000-4000-8000-000000000003'),
 '23000000-0000-4000-8000-000000000001','admin','suspended','multi-admin-suspend-02');
SELECT public.change_organization_membership(
 '24000000-0000-4000-8000-000000000001',(SELECT id FROM public.organization_memberships
   WHERE organization_id='24000000-0000-4000-8000-000000000001' AND user_id='23000000-0000-4000-8000-000000000004'),
 '23000000-0000-4000-8000-000000000001','admin','suspended','multi-admin-suspend-03');
DO $last_admin$
BEGIN
 BEGIN
   PERFORM public.change_organization_membership(
    '24000000-0000-4000-8000-000000000001',(SELECT id FROM public.organization_memberships
      WHERE organization_id='24000000-0000-4000-8000-000000000001' AND user_id='23000000-0000-4000-8000-000000000001'),
    '23000000-0000-4000-8000-000000000001','admin','suspended','multi-admin-last-denial');
   RAISE EXCEPTION 'last_active_admin_change_was_allowed';
 EXCEPTION WHEN check_violation THEN NULL;
 END;
END;
$last_admin$;
RESET ROLE;

CREATE FUNCTION public.test_multi_admin_concurrent_change(p_actor uuid,p_target uuid) RETURNS text
LANGUAGE plpgsql SET search_path=''
AS $function$
BEGIN
  PERFORM pg_catalog.pg_sleep(0.25);
  PERFORM public.change_organization_membership(
    '24000000-0000-4000-8000-000000000002',
    (SELECT id FROM public.organization_memberships
      WHERE organization_id='24000000-0000-4000-8000-000000000002' AND user_id=p_target),
    p_actor,'admin','suspended','multi-admin-race');
  RETURN 'changed';
EXCEPTION WHEN OTHERS THEN
  RETURN 'denied:'||SQLSTATE;
END;
$function$;
SELECT public.dblink_connect('admin-race-a',format('dbname=%s host=127.0.0.1 port=%s user=postgres',current_database(),current_setting('port')));
SELECT public.dblink_connect('admin-race-b',format('dbname=%s host=127.0.0.1 port=%s user=postgres',current_database(),current_setting('port')));
SELECT public.dblink_send_query('admin-race-a',
 'SELECT public.test_multi_admin_concurrent_change(''23000000-0000-4000-8000-000000000006'',''23000000-0000-4000-8000-000000000007'')');
SELECT public.dblink_send_query('admin-race-b',
 'SELECT public.test_multi_admin_concurrent_change(''23000000-0000-4000-8000-000000000007'',''23000000-0000-4000-8000-000000000006'')');
SELECT * FROM public.dblink_get_result('admin-race-a') AS result(value text);
SELECT * FROM public.dblink_get_result('admin-race-b') AS result(value text);
DO $race_assertion$
DECLARE active_count integer; changed_count integer;
BEGIN
 SELECT count(*) INTO active_count FROM public.organization_memberships
  WHERE organization_id='24000000-0000-4000-8000-000000000002' AND role='admin' AND status='active';
 SELECT count(*) INTO changed_count FROM public.organization_memberships
  WHERE organization_id='24000000-0000-4000-8000-000000000002' AND role='admin' AND status='suspended';
 IF active_count<>1 OR changed_count<>1 THEN
   RAISE EXCEPTION 'concurrent_last_admin_protection_failed';
 END IF;
END;
$race_assertion$;
SELECT public.dblink_disconnect('admin-race-a');
SELECT public.dblink_disconnect('admin-race-b');
DROP FUNCTION public.test_multi_admin_concurrent_change(uuid,uuid);

DO $tenant_denial$
BEGIN
 BEGIN
   PERFORM public.set_own_organization_email_preference(
     '24000000-0000-4000-8000-000000000002','23000000-0000-4000-8000-000000000001',true);
   RAISE EXCEPTION 'cross_organization_email_preference_was_allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END;
$tenant_denial$;

\echo MULTI_ADMIN_PROMOTION_INVITATION_ACCEPTANCE_AND_AUDIT=PASS
\echo LAST_ACTIVE_ADMIN_PROTECTION_CONCURRENT=PASS
\echo EMAIL_PREFERENCE_AND_INVITATION_DELIVERY_STATUS=PASS
