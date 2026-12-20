BEGIN;

INSERT INTO auth.users(
    id,email,email_confirmed_at,confirmed_at,raw_user_meta_data
) VALUES (
    '35000000-0000-4000-8000-000000000001',
    'assistant-admin@example.test',now(),now(),'{}'
);

INSERT INTO public.organizations(id,slug,name,status)
VALUES (
    '35000000-0000-4000-8000-000000000002',
    'assistant-read-rehearsal','Assistant Read Rehearsal','active'
);

INSERT INTO public.users(id,email,full_name)
VALUES (
    '35000000-0000-4000-8000-000000000001',
    'assistant-admin@example.test','Synthetic Admin'
);

INSERT INTO public.organization_memberships(
    organization_id,user_id,role,status,created_via,invited_by
) VALUES (
    '35000000-0000-4000-8000-000000000002',
    '35000000-0000-4000-8000-000000000001',
    'admin','active','owner_bootstrap',NULL
);

SET LOCAL ROLE service_role;

DO $test$
DECLARE
    org_id uuid := '35000000-0000-4000-8000-000000000002';
    actor_id uuid := '35000000-0000-4000-8000-000000000001';
    saved public.organization_agent_action_policies;
    execution public.agent_action_executions;
    claimed public.agent_action_executions;
BEGIN
    saved := public.save_organization_agent_action_policy(
        org_id,actor_id,0,'analytics.business_summary',
        true,'automatic',ARRAY['admin'],ARRAY[]::text[],
        'assistant-rehearsal-policy-01'
    );

    IF saved.version <> 1 OR saved.execution_mode <> 'automatic' THEN
        RAISE EXCEPTION 'Read policy save failed';
    END IF;

    execution := public.create_agent_action_execution(
        org_id,actor_id,'analytics.business_summary',
        'read_only_retrieval',false,
        'assistant-rehearsal-read-01',repeat('a',64),
        '{"period":"all"}',false,'[]',
        'Read authorized organization summary',now()+interval '1 hour'
    );

    claimed := public.claim_agent_action_execution(
        org_id,actor_id,execution.id,
        '35000000-0000-4000-8000-000000000003',60
    );

    IF claimed.status <> 'running' THEN
        RAISE EXCEPTION 'Read-only execution claim failed';
    END IF;

    BEGIN
        PERFORM public.save_organization_agent_action_policy(
            org_id,actor_id,0,'team.availability',
            true,'automatic',ARRAY['admin','employee'],
            ARRAY[]::text[],'assistant-rehearsal-denied-role'
        );
        RAISE EXCEPTION 'Non-Admin automatic expansion was allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;

    BEGIN
        PERFORM public.save_organization_agent_action_policy(
            org_id,actor_id,0,'deals.close',
            true,'automatic',ARRAY['admin'],
            ARRAY[]::text[],'assistant-rehearsal-denied-sensitive'
        );
        RAISE EXCEPTION 'Sensitive automatic mutation was allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;

    RAISE NOTICE 'ADMIN_READ_POLICY_SAVE_AND_CLAIM=PASS';
    RAISE NOTICE 'ROLE_EXPANSION_DENIAL=PASS';
    RAISE NOTICE 'SENSITIVE_AUTOMATIC_MUTATION_DENIAL=PASS';
END;
$test$;

ROLLBACK;
