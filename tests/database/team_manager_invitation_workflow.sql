-- Synthetic acceptance test for migration 20261220_34. Run only in the
-- disposable local PostgreSQL rehearsal database; all rows are rolled back.
BEGIN;

INSERT INTO auth.users(id,email,email_confirmed_at,confirmed_at,raw_user_meta_data) VALUES
 ('21000000-0000-4000-8000-000000000001','invite-admin@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('21000000-0000-4000-8000-000000000002','invite-manager@example.test',pg_catalog.now(),pg_catalog.now(),'{}'),
 ('21000000-0000-4000-8000-000000000003','invite-employee@example.test',pg_catalog.now(),pg_catalog.now(),'{}');

INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('22000000-0000-4000-8000-000000000001','mgr-invite-rehearsal','Manager Invitation Rehearsal','active');
INSERT INTO public.users(id,email,full_name) VALUES
 ('21000000-0000-4000-8000-000000000001','invite-admin@example.test','Synthetic Admin');
INSERT INTO public.organization_memberships(
 organization_id,user_id,role,status,created_via,invited_by
) VALUES
 ('22000000-0000-4000-8000-000000000001','21000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('22000000-0000-4000-8000-000000000001','21000000-0000-4000-8000-000000000003','employee','active','admin_action','21000000-0000-4000-8000-000000000001');

SET ROLE service_role;
SELECT public.create_organization_team(
 '22000000-0000-4000-8000-000000000001','21000000-0000-4000-8000-000000000001',
 'Integration Team','manager-invite-team-01'
);
RESET ROLE;

DO $setup$
DECLARE created_team uuid;
BEGIN
 SELECT id INTO created_team FROM public.teams
  WHERE organization_id='22000000-0000-4000-8000-000000000001' AND normalized_name='integration team';
 IF created_team IS NULL THEN RAISE EXCEPTION 'synthetic_team_not_created'; END IF;
 PERFORM pg_catalog.set_config('scrapescout.test_team_id',created_team::text,true);
END;
$setup$;

SET ROLE service_role;
SELECT public.create_organization_team_manager_invitation(
 '22000000-0000-4000-8000-000000000001','21000000-0000-4000-8000-000000000001',
 'INVITE-MANAGER@example.test',
 pg_catalog.current_setting('scrapescout.test_team_id')::uuid,
 repeat('a',64),pg_catalog.now()+interval '1 day','manager-invite-create-01'
);
SELECT public.accept_organization_invitation_with_team_assignment(
 repeat('a',64),'21000000-0000-4000-8000-000000000002','manager-invite-accept-01'
);
RESET ROLE;

DO $accepted_checks$
DECLARE expected_team uuid; manager_membership uuid; invitation_row public.organization_invitations%ROWTYPE;
BEGIN
 expected_team:=pg_catalog.current_setting('scrapescout.test_team_id')::uuid;
 SELECT * INTO invitation_row FROM public.organization_invitations WHERE token_digest=repeat('a',64);
 SELECT id INTO manager_membership FROM public.organization_memberships
  WHERE organization_id=invitation_row.organization_id AND user_id='21000000-0000-4000-8000-000000000002'
    AND role='team_manager' AND status='active';
 IF invitation_row.status<>'accepted' OR invitation_row.team_id<>expected_team OR manager_membership IS NULL THEN
   RAISE EXCEPTION 'manager_invitation_acceptance_not_atomic';
 END IF;
 IF NOT EXISTS (
   SELECT 1 FROM public.team_memberships tm WHERE tm.organization_id=invitation_row.organization_id
    AND tm.team_id=expected_team AND tm.user_id='21000000-0000-4000-8000-000000000002'
    AND tm.role='manager' AND tm.status='active'
 ) THEN RAISE EXCEPTION 'manager_team_assignment_missing'; END IF;
 IF NOT EXISTS (SELECT 1 FROM public.membership_audit
       WHERE invitation_id=invitation_row.id AND action='invitation_created')
    OR NOT EXISTS (SELECT 1 FROM public.membership_audit
       WHERE target_membership_id=manager_membership AND action='invitation_accepted') THEN
   RAISE EXCEPTION 'invitation_audit_missing';
 END IF;
 IF (SELECT pg_catalog.count(*) FROM public.team_management_audit
      WHERE organization_id=invitation_row.organization_id AND team_id=expected_team
       AND target_user_id='21000000-0000-4000-8000-000000000002' AND action='team_member_assigned')<>1 THEN
   RAISE EXCEPTION 'team_assignment_audit_missing';
 END IF;
 IF invitation_row.token_digest=encode(pg_catalog.convert_to('raw-token-not-stored','UTF8'),'hex') THEN
   RAISE EXCEPTION 'unexpected_token_digest_test_setup';
 END IF;
END;
$accepted_checks$;


-- Rehearse historical API compatibility without bypassing team assignment.

INSERT INTO auth.users(
    id,email,email_confirmed_at,confirmed_at,raw_user_meta_data
) VALUES
(
    '21000000-0000-4000-8000-000000000004',
    'legacy-manager@example.test',
    pg_catalog.now(),pg_catalog.now(),'{}'
),
(
    '21000000-0000-4000-8000-000000000005',
    'legacy-viewer@example.test',
    pg_catalog.now(),pg_catalog.now(),'{}'
);

SET ROLE service_role;

SELECT public.create_organization_team_manager_invitation(
    '22000000-0000-4000-8000-000000000001',
    '21000000-0000-4000-8000-000000000001',
    'legacy-manager@example.test',
    pg_catalog.current_setting('scrapescout.test_team_id')::uuid,
    repeat('d',64),
    pg_catalog.now()+interval '1 day',
    'legacy-manager-create'
);

DO $core_denial$
BEGIN
    IF has_function_privilege(
        current_user,
        'public.accept_organization_invitation_core_34(text,uuid,text)',
        'EXECUTE'
    ) THEN
        RAISE EXCEPTION 'private_core_execution_allowed';
    END IF;

    BEGIN
        PERFORM public.accept_organization_invitation_core_34(
            repeat('d',64),
            '21000000-0000-4000-8000-000000000004',
            'private-core-direct-attempt'
        );

        RAISE EXCEPTION 'private_core_invocation_succeeded';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
END;
$core_denial$;

SELECT public.accept_organization_invitation(
    repeat('d',64),
    '21000000-0000-4000-8000-000000000004',
    'legacy-manager-accept'
);

SELECT public.create_organization_invitation(
    '22000000-0000-4000-8000-000000000001',
    '21000000-0000-4000-8000-000000000001',
    'legacy-viewer@example.test',
    'viewer',
    repeat('e',64),
    pg_catalog.now()+interval '1 day',
    'legacy-viewer-create'
);

SELECT public.accept_organization_invitation(
    repeat('e',64),
    '21000000-0000-4000-8000-000000000005',
    'legacy-viewer-accept'
);

DO $legacy_creation_denied$
BEGIN
    BEGIN
        PERFORM public.create_organization_invitation(
            '22000000-0000-4000-8000-000000000001',
            '21000000-0000-4000-8000-000000000001',
            'no-team-manager@example.test',
            'team_manager',
            repeat('f',64),
            pg_catalog.now()+interval '1 day',
            'legacy-manager-without-team'
        );

        RAISE EXCEPTION 'manager_invitation_without_team_allowed';
    EXCEPTION WHEN check_violation THEN
        NULL;
    END;
END;
$legacy_creation_denied$;

RESET ROLE;

DO $legacy_compatibility_checks$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships
        WHERE organization_id='22000000-0000-4000-8000-000000000001'
          AND user_id='21000000-0000-4000-8000-000000000004'
          AND role='team_manager' AND status='active'
    ) OR NOT EXISTS (
        SELECT 1 FROM public.team_memberships
        WHERE organization_id='22000000-0000-4000-8000-000000000001'
          AND user_id='21000000-0000-4000-8000-000000000004'
          AND team_id=pg_catalog.current_setting(
              'scrapescout.test_team_id'
          )::uuid
          AND role='manager' AND status='active'
    ) THEN
        RAISE EXCEPTION 'legacy_manager_atomic_assignment_failed';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships
        WHERE organization_id='22000000-0000-4000-8000-000000000001'
          AND user_id='21000000-0000-4000-8000-000000000005'
          AND role='viewer' AND status='active'
    ) OR EXISTS (
        SELECT 1 FROM public.team_memberships
        WHERE organization_id='22000000-0000-4000-8000-000000000001'
          AND user_id='21000000-0000-4000-8000-000000000005'
    ) THEN
        RAISE EXCEPTION 'legacy_viewer_compatibility_failed';
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.organization_invitations
        WHERE token_digest=repeat('f',64)
    ) THEN
        RAISE EXCEPTION 'invalid_manager_invitation_persisted';
    END IF;

    RAISE NOTICE 'LEGACY_MANAGER_ATOMIC_ASSIGNMENT=PASS';
    RAISE NOTICE 'PRIVATE_ACCEPTANCE_CORE_DENIAL=PASS';
    RAISE NOTICE 'LEGACY_VIEWER_COMPATIBILITY=PASS';
    RAISE NOTICE 'TEAMLESS_MANAGER_INVITATION_DENIAL=PASS';
END;
$legacy_compatibility_checks$;

-- An employee cannot create a manager invitation even though service_role can
-- invoke the SECURITY DEFINER RPC; the actor is revalidated in the function.
SET ROLE service_role;
DO $unauthorized_create$
BEGIN
 BEGIN
  PERFORM public.create_organization_team_manager_invitation(
   '22000000-0000-4000-8000-000000000001','21000000-0000-4000-8000-000000000003',
   'forbidden@example.test',pg_catalog.current_setting('scrapescout.test_team_id')::uuid,
   repeat('b',64),pg_catalog.now()+interval '1 day','manager-invite-denied-01'
  );
  RAISE EXCEPTION 'employee_manager_invite_was_allowed';
 EXCEPTION WHEN insufficient_privilege THEN NULL;
 END;
END;
$unauthorized_create$;
RESET ROLE;

-- If the selected team becomes inactive before acceptance, the whole acceptance
-- must roll back and leave no organization membership or accepted invitation.
UPDATE public.teams SET status='active'
 WHERE organization_id='22000000-0000-4000-8000-000000000001'
   AND id=pg_catalog.current_setting('scrapescout.test_team_id')::uuid;
SET ROLE service_role;
SELECT public.create_organization_team_manager_invitation(
 '22000000-0000-4000-8000-000000000001','21000000-0000-4000-8000-000000000001',
 'second-manager@example.test',pg_catalog.current_setting('scrapescout.test_team_id')::uuid,
 repeat('c',64),pg_catalog.now()+interval '1 day','manager-invite-inactive-team-02'
);
RESET ROLE;
UPDATE public.teams SET status='inactive'
 WHERE organization_id='22000000-0000-4000-8000-000000000001'
   AND id=pg_catalog.current_setting('scrapescout.test_team_id')::uuid;
SET ROLE service_role;
DO $inactive_acceptance$
BEGIN
 BEGIN
  PERFORM public.accept_organization_invitation_with_team_assignment(
   repeat('c',64),'21000000-0000-4000-8000-000000000003','manager-invite-inactive-accept-01'
  );
  RAISE EXCEPTION 'inactive_team_invitation_was_accepted';
 EXCEPTION WHEN no_data_found THEN NULL;
 END;
 IF EXISTS (SELECT 1 FROM public.organization_memberships
    WHERE organization_id='22000000-0000-4000-8000-000000000001'
      AND user_id='21000000-0000-4000-8000-000000000003' AND role='team_manager') THEN
   RAISE EXCEPTION 'failed_acceptance_left_partial_membership';
 END IF;
 IF (SELECT status FROM public.organization_invitations WHERE token_digest=repeat('c',64))<>'pending' THEN
   RAISE EXCEPTION 'failed_acceptance_consumed_invitation';
 END IF;
END;
$inactive_acceptance$;
RESET ROLE;

ROLLBACK;
