-- Disposable local-only behavior checks for migration 16 and the platform
-- outcome ledger proposal. Run only in a fresh rehearsal database.
BEGIN;

INSERT INTO auth.users (id, email) VALUES
    ('00000000-0000-4000-8000-000000000001', 'team-admin-a@example.invalid'),
    ('00000000-0000-4000-8000-000000000002', 'team-manager-a@example.invalid'),
    ('00000000-0000-4000-8000-000000000003', 'team-employee-a@example.invalid'),
    ('00000000-0000-4000-8000-000000000004', 'team-viewer-a@example.invalid'),
    ('00000000-0000-4000-8000-000000000005', 'team-admin-b@example.invalid'),
    ('00000000-0000-4000-8000-000000000006', 'team-employee-b@example.invalid'),
    ('00000000-0000-4000-8000-000000000007', 'team-admin-a-second@example.invalid');

INSERT INTO public.organizations (id, slug, name, status) VALUES
    ('10000000-0000-4000-8000-000000000001', 'rehearsal-team-a', 'Rehearsal Team A', 'active'),
    ('10000000-0000-4000-8000-000000000002', 'rehearsal-team-b', 'Rehearsal Team B', 'active'),
    ('10000000-0000-4000-8000-000000000003', 'rehearsal-team-inactive', 'Inactive Rehearsal Org', 'inactive');

INSERT INTO public.organization_memberships (
    organization_id, user_id, role, status, created_via, invited_by
) VALUES
    ('10000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000001', 'admin', 'active', 'owner_bootstrap', NULL),
    ('10000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002', 'team_manager', 'active', 'admin_action', '00000000-0000-4000-8000-000000000001'),
    ('10000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000003', 'employee', 'active', 'admin_action', '00000000-0000-4000-8000-000000000001'),
    ('10000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000004', 'viewer', 'active', 'admin_action', '00000000-0000-4000-8000-000000000001'),
    ('10000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000007', 'admin', 'active', 'admin_action', '00000000-0000-4000-8000-000000000001'),
    ('10000000-0000-4000-8000-000000000002', '00000000-0000-4000-8000-000000000005', 'admin', 'active', 'owner_bootstrap', NULL),
    ('10000000-0000-4000-8000-000000000002', '00000000-0000-4000-8000-000000000006', 'employee', 'active', 'admin_action', '00000000-0000-4000-8000-000000000005'),
    ('10000000-0000-4000-8000-000000000003', '00000000-0000-4000-8000-000000000005', 'admin', 'inactive', 'owner_bootstrap', NULL);

-- Execute the actual management RPCs using the API service role. The actor is
-- still an Authenticated organization Admin, checked inside each definer RPC.
SET ROLE service_role;
SELECT public.create_organization_team(
    '10000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', 'Product', 'rehearsal-create-1'
);
SELECT public.create_organization_team(
    '10000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', ' product ', 'rehearsal-create-retry'
);
RESET ROLE;

SET ROLE service_role;
DO $team_checks$
DECLARE
    v_team_id uuid;
    membership_id uuid;
    audit_count integer;
BEGIN
    SELECT t.id INTO v_team_id FROM public.teams AS t
    WHERE organization_id = '10000000-0000-4000-8000-000000000001'
      AND normalized_name = 'product';
    IF v_team_id IS NULL OR (SELECT count(*) FROM public.teams AS t
        WHERE organization_id = '10000000-0000-4000-8000-000000000001'
          AND t.normalized_name = 'product') <> 1 THEN
        RAISE EXCEPTION 'team_creation_not_idempotent';
    END IF;
    SELECT count(*) INTO audit_count FROM public.team_management_audit
    WHERE organization_id = '10000000-0000-4000-8000-000000000001'
      AND action = 'team_created';
    IF audit_count <> 1 THEN RAISE EXCEPTION 'team_create_audit_not_idempotent'; END IF;

    membership_id := public.set_organization_team_member(
        '10000000-0000-4000-8000-000000000001', v_team_id,
        '00000000-0000-4000-8000-000000000001',
        '00000000-0000-4000-8000-000000000002', 'active', 'rehearsal-member-manager'
    );
    PERFORM public.set_organization_team_member(
        '10000000-0000-4000-8000-000000000001', v_team_id,
        '00000000-0000-4000-8000-000000000001',
        '00000000-0000-4000-8000-000000000003', 'active', 'rehearsal-member-employee'
    );
    PERFORM public.set_organization_team_member(
        '10000000-0000-4000-8000-000000000001', v_team_id,
        '00000000-0000-4000-8000-000000000001',
        '00000000-0000-4000-8000-000000000003', 'active', 'rehearsal-member-retry'
    );
    IF (SELECT role FROM public.team_memberships WHERE id = membership_id) <> 'manager'
       OR (SELECT tm.role FROM public.team_memberships AS tm WHERE tm.organization_id = '10000000-0000-4000-8000-000000000001'
           AND tm.team_id = v_team_id AND tm.user_id = '00000000-0000-4000-8000-000000000003') <> 'member'
       OR (SELECT count(*) FROM public.team_memberships AS tm WHERE tm.organization_id = '10000000-0000-4000-8000-000000000001'
           AND tm.team_id = v_team_id AND tm.user_id = '00000000-0000-4000-8000-000000000003') <> 1 THEN
        RAISE EXCEPTION 'team_role_mapping_or_membership_retry_failed';
    END IF;

    BEGIN
        PERFORM public.create_organization_team(
            '10000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000004', 'Viewer Must Not Create', NULL
        );
        RAISE EXCEPTION 'viewer_team_creation_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '42501' THEN NULL;
    END;
    BEGIN
        PERFORM public.create_organization_team(
            '10000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000005', 'Cross Tenant Must Not Create', NULL
        );
        RAISE EXCEPTION 'cross_tenant_team_creation_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '42501' THEN NULL;
    END;
    BEGIN
        PERFORM public.create_organization_team(
            '10000000-0000-4000-8000-000000000003',
            '00000000-0000-4000-8000-000000000005', 'Inactive Org Must Not Create', NULL
        );
        RAISE EXCEPTION 'inactive_org_team_creation_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '42501' THEN NULL;
    END;
    BEGIN
        PERFORM public.set_organization_team_member(
            '10000000-0000-4000-8000-000000000001', v_team_id,
            '00000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000004', 'active', NULL
        );
        RAISE EXCEPTION 'viewer_assignment_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '42501' THEN NULL;
    END;
    IF EXISTS (SELECT 1 FROM public.teams WHERE name IN (
        'Viewer Must Not Create', 'Cross Tenant Must Not Create', 'Inactive Org Must Not Create'
    )) THEN RAISE EXCEPTION 'unauthorized_team_write_persisted'; END IF;
    IF EXISTS (SELECT 1 FROM public.team_memberships
        WHERE organization_id = '10000000-0000-4000-8000-000000000001'
          AND user_id = '00000000-0000-4000-8000-000000000004') THEN
        RAISE EXCEPTION 'viewer_membership_persisted';
    END IF;

    IF has_table_privilege('anon', 'public.team_management_audit', 'SELECT')
       OR has_table_privilege('authenticated', 'public.team_management_audit', 'SELECT')
       OR has_table_privilege('service_role', 'public.team_management_audit', 'INSERT')
       OR has_function_privilege('anon', 'public.create_organization_team(uuid,uuid,text,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.create_organization_team(uuid,uuid,text,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.create_organization_team(uuid,uuid,text,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'team_api_privileges_mismatch';
    END IF;
END;
$team_checks$;
RESET ROLE;

-- Trigger an audit failure after the team row insert and assert the function
-- statement rolls back both writes. These trigger objects live only in this
-- disposable database and are removed before completing the test.
CREATE FUNCTION public.rehearsal_fail_team_audit() RETURNS trigger
LANGUAGE plpgsql SET search_path = '' AS $function$
BEGIN
    RAISE EXCEPTION 'rehearsal_forced_audit_failure';
END;
$function$;
CREATE TRIGGER rehearsal_fail_team_audit
    BEFORE INSERT ON public.team_management_audit
    FOR EACH ROW EXECUTE FUNCTION public.rehearsal_fail_team_audit();
DO $rollback_check$
BEGIN
    BEGIN
        PERFORM public.create_organization_team(
            '10000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000001', 'Rollback Candidate', NULL
        );
        RAISE EXCEPTION 'team_audit_failure_unexpectedly_succeeded';
    EXCEPTION WHEN OTHERS THEN
        IF SQLERRM = 'team_audit_failure_unexpectedly_succeeded' THEN RAISE; END IF;
        IF SQLERRM <> 'rehearsal_forced_audit_failure' THEN RAISE; END IF;
    END;
    IF EXISTS (SELECT 1 FROM public.teams
        WHERE organization_id = '10000000-0000-4000-8000-000000000001'
          AND normalized_name = 'rollback candidate') THEN
        RAISE EXCEPTION 'team_insert_survived_audit_rollback';
    END IF;
END;
$rollback_check$;
DROP TRIGGER rehearsal_fail_team_audit ON public.team_management_audit;
DROP FUNCTION public.rehearsal_fail_team_audit();

SET ROLE service_role;
DO $event_checks$
DECLARE
    first_insert boolean;
    retry_insert boolean;
    metric_count bigint;
BEGIN
    first_insert := public.record_organization_platform_event(
        '10000000-0000-4000-8000-000000000001',
        '00000000-0000-4000-8000-000000000001', 'truelancer',
        'opportunity_discovered', 3, 'rehearsal-event-1'
    );
    retry_insert := public.record_organization_platform_event(
        '10000000-0000-4000-8000-000000000001',
        '00000000-0000-4000-8000-000000000001', 'truelancer',
        'opportunity_discovered', 3, 'rehearsal-event-1'
    );
    IF first_insert IS DISTINCT FROM TRUE OR retry_insert IS DISTINCT FROM FALSE THEN
        RAISE EXCEPTION 'platform_event_idempotency_failed';
    END IF;

    BEGIN
        PERFORM public.record_organization_platform_event(
            '10000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000001', 'truelancer',
            'opportunity_discovered', 4, 'rehearsal-event-1'
        );
        RAISE EXCEPTION 'platform_event_changed_count_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
    BEGIN
        PERFORM public.record_organization_platform_event(
            '10000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000007', 'truelancer',
            'opportunity_discovered', 3, 'rehearsal-event-1'
        );
        RAISE EXCEPTION 'platform_event_changed_actor_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '22023' THEN NULL;
    END;
    BEGIN
        PERFORM public.record_organization_platform_event(
            '10000000-0000-4000-8000-000000000002',
            '00000000-0000-4000-8000-000000000001', 'truelancer',
            'opportunity_discovered', 3, 'rehearsal-event-cross-tenant'
        );
        RAISE EXCEPTION 'platform_event_cross_tenant_unexpectedly_succeeded';
    EXCEPTION WHEN SQLSTATE '42501' THEN NULL;
    END;
    SELECT opportunities_discovered INTO metric_count
    FROM public.get_organization_platform_metrics('10000000-0000-4000-8000-000000000001')
    WHERE platform_key = 'truelancer';
    IF metric_count <> 3 THEN RAISE EXCEPTION 'platform_metrics_aggregation_failed'; END IF;
    IF has_table_privilege('service_role', 'public.organization_platform_events', 'INSERT')
       OR has_table_privilege('service_role', 'public.organization_platform_events', 'UPDATE')
       OR has_table_privilege('anon', 'public.organization_platform_events', 'SELECT')
       OR has_table_privilege('authenticated', 'public.organization_platform_events', 'SELECT')
       OR NOT has_table_privilege('service_role', 'public.organization_platform_events', 'SELECT')
       OR has_function_privilege('anon', 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'platform_event_api_privileges_mismatch';
    END IF;
END;
$event_checks$;
RESET ROLE;

-- Exercise the domain-table integrations that feed the outcome ledger. These
-- synthetic rows exist only inside this disposable rehearsal database.
INSERT INTO public.sources (id, name) VALUES
    ('20000000-0000-4000-8000-000000000001', 'Truelancer');
INSERT INTO public.projects (id, source_id, original_url) VALUES
    ('30000000-0000-4000-8000-000000000001',
     '20000000-0000-4000-8000-000000000001',
     'https://www.truelancer.com/freelance-project/rehearsal-1'),
    ('30000000-0000-4000-8000-000000000002',
     NULL,
     'https://unknown.example.invalid/project/rehearsal-2');

INSERT INTO public.manual_opportunity_intakes (
    id, organization_id, submitted_by, idempotency_key, expires_at,
    canonical_url_hash, payload
) VALUES (
    '40000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001',
    'rehearsal-automated-intake', now() + interval '90 days', repeat('a', 64),
    '{"source_key":"truelancer","discovery_mode":"automated","title":"Synthetic listing"}'::jsonb
);

INSERT INTO public.organization_opportunity_associations (
    id, organization_id, canonical_project_id, linked_by, eligibility_status,
    qualifying_status, qualification_score, qualification_config_version,
    idempotency_key
) VALUES
    ('50000000-0000-4000-8000-000000000001',
     '10000000-0000-4000-8000-000000000001',
     '30000000-0000-4000-8000-000000000001',
     '00000000-0000-4000-8000-000000000001', 'eligible', 'approved', 85, 1,
     'rehearsal-associated-qualified'),
    ('50000000-0000-4000-8000-000000000002',
     '10000000-0000-4000-8000-000000000001',
     '30000000-0000-4000-8000-000000000002',
     '00000000-0000-4000-8000-000000000001', 'eligible', 'approved', 85, 1,
     'rehearsal-associated-unknown-source');

INSERT INTO public.opportunity_qualification_history (
    id, organization_id, association_id, actor_id, action, after_state, idempotency_key
) VALUES
    ('60000000-0000-4000-8000-000000000001',
     '10000000-0000-4000-8000-000000000001',
     '50000000-0000-4000-8000-000000000001',
     '00000000-0000-4000-8000-000000000001', 'qualified', '{"score":85}'::jsonb,
     'rehearsal-qualification-event'),
    ('60000000-0000-4000-8000-000000000002',
     '10000000-0000-4000-8000-000000000001',
     '50000000-0000-4000-8000-000000000002',
     '00000000-0000-4000-8000-000000000001', 'qualified', '{"score":85}'::jsonb,
     'rehearsal-qualification-unknown-source');

INSERT INTO public.business_contacts (
    id, organization_id, opportunity_id, owner_user_id, idempotency_key
) VALUES (
    '70000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    '50000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', 'rehearsal-contact'
);
INSERT INTO public.business_conversations (
    id, organization_id, opportunity_id, contact_id, owner_user_id, channel
) VALUES (
    '80000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    '50000000-0000-4000-8000-000000000001',
    '70000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', 'platform'
);
INSERT INTO public.business_messages (
    id, organization_id, conversation_id, actor_id, direction, kind,
    delivery_status, idempotency_key, body
) VALUES (
    '90000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    '80000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', 'inbound', 'reply', 'received',
    'rehearsal-inbound-message', 'Synthetic client reply'
);

INSERT INTO public.business_deals (
    id, organization_id, opportunity_id, contact_id, owner_user_id, stage,
    status, idempotency_key
) VALUES (
    'a0000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    '50000000-0000-4000-8000-000000000001',
    '70000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', 'proposal', 'open', 'rehearsal-deal'
);
INSERT INTO public.business_proposals (
    id, organization_id, deal_id, created_by, status, currency, idempotency_key
) VALUES (
    'b0000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000001',
    'a0000000-0000-4000-8000-000000000001',
    '00000000-0000-4000-8000-000000000001', 'draft', 'USD', 'rehearsal-proposal'
);
INSERT INTO public.business_proposal_audit (
    organization_id, proposal_id, actor_id, action, after_state, idempotency_key
) VALUES
    ('10000000-0000-4000-8000-000000000001',
     'b0000000-0000-4000-8000-000000000001',
     '00000000-0000-4000-8000-000000000001', 'shared', '{}'::jsonb, 'rehearsal-shared'),
    ('10000000-0000-4000-8000-000000000001',
     'b0000000-0000-4000-8000-000000000001',
     '00000000-0000-4000-8000-000000000001', 'counteroffer_accepted', '{}'::jsonb,
     'rehearsal-counteroffer-accepted');
UPDATE public.business_deals
SET status = 'won', closed_by = '00000000-0000-4000-8000-000000000001',
    closed_at = now(), closure_reason = 'Synthetic rehearsal closure'
WHERE id = 'a0000000-0000-4000-8000-000000000001';

DO $outcome_trigger_checks$
DECLARE
    v_organization_id uuid := '10000000-0000-4000-8000-000000000001';
    v_admin_id uuid := '00000000-0000-4000-8000-000000000001';
    v_conversation_id uuid := '80000000-0000-4000-8000-000000000001';
    outcome_count integer;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
          AND event_type = 'opportunity_discovered'
          AND idempotency_key = 'discovered-intake:40000000-0000-4000-8000-000000000001')
       OR NOT EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
          AND event_type = 'qualified_opportunity'
          AND idempotency_key = 'qualified-association:50000000-0000-4000-8000-000000000001')
       OR NOT EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
          AND event_type = 'client_reply'
          AND idempotency_key = 'client-reply:90000000-0000-4000-8000-000000000001')
       OR NOT EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
          AND event_type = 'proposal_submitted'
          AND idempotency_key = 'proposal-shared:b0000000-0000-4000-8000-000000000001:1')
       OR NOT EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
          AND event_type = 'successful_negotiation'
          AND idempotency_key LIKE 'accepted-counteroffer:%')
       OR NOT EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
          AND event_type = 'won_deal'
          AND idempotency_key = 'won-deal:a0000000-0000-4000-8000-000000000001') THEN
        RAISE EXCEPTION 'domain_outcome_trigger_missing';
    END IF;

    SELECT count(*) INTO outcome_count FROM public.organization_platform_events
    WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
      AND event_type = 'qualified_opportunity';
    IF outcome_count <> 1 THEN
        RAISE EXCEPTION 'unknown_source_created_qualification_metric';
    END IF;

    -- A rolled-back parent message also rolls back its automatically inserted
    -- outcome, proving both records share the same transaction boundary.
    BEGIN
        INSERT INTO public.business_messages (
            id, organization_id, conversation_id, actor_id, direction, kind,
            delivery_status, idempotency_key, body
        ) VALUES (
            '90000000-0000-4000-8000-000000000002', v_organization_id,
            v_conversation_id, v_admin_id, 'inbound', 'reply', 'received',
            'rehearsal-rollback-inbound-message', 'Synthetic rollback reply'
        );
        RAISE EXCEPTION 'rollback_triggered';
    EXCEPTION WHEN SQLSTATE 'P0001' THEN
        IF SQLERRM <> 'rollback_triggered' THEN RAISE; END IF;
    END;
    IF EXISTS (SELECT 1 FROM public.business_messages
        WHERE id = '90000000-0000-4000-8000-000000000002')
       OR EXISTS (SELECT 1 FROM public.organization_platform_events
        WHERE organization_id = v_organization_id AND event_type = 'client_reply'
          AND idempotency_key = 'client-reply:90000000-0000-4000-8000-000000000002') THEN
        RAISE EXCEPTION 'outcome_or_parent_survived_rollback';
    END IF;

    -- Replaying qualification for the same association under another valid
    -- Admin retains one metric row and does not block the business write.
    INSERT INTO public.opportunity_qualification_history (
        organization_id, association_id, actor_id, action, after_state, idempotency_key
    ) VALUES (
        v_organization_id, '50000000-0000-4000-8000-000000000001',
        '00000000-0000-4000-8000-000000000007', 'qualified', '{"score":85}'::jsonb,
        'rehearsal-qualification-repeat'
    );
    SELECT count(*) INTO outcome_count FROM public.organization_platform_events
    WHERE organization_id = v_organization_id AND platform_key = 'truelancer'
      AND event_type = 'qualified_opportunity';
    IF outcome_count <> 1 THEN RAISE EXCEPTION 'qualification_metric_not_idempotent'; END IF;
END;
$outcome_trigger_checks$;

COMMIT;

SELECT 'TEAM_AND_PLATFORM_REHEARSAL=PASS' AS result;
