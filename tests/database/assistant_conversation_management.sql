BEGIN;

INSERT INTO auth.users(id, email, email_confirmed_at, confirmed_at, raw_user_meta_data) VALUES
 ('36000000-0000-4000-8000-000000000001','chat-owner@example.test',now(),now(),'{}'),
 ('36000000-0000-4000-8000-000000000002','other-member@example.test',now(),now(),'{}'),
 ('36000000-0000-4000-8000-000000000003','other-org-admin@example.test',now(),now(),'{}');
INSERT INTO public.organizations(id,slug,name,status) VALUES
 ('36000000-0000-4000-8000-000000000010','assistant-chat-owner','Assistant Chat Owner','active'),
 ('36000000-0000-4000-8000-000000000020','assistant-chat-other','Assistant Chat Other','active');
INSERT INTO public.users(id,email,full_name) VALUES
 ('36000000-0000-4000-8000-000000000001','chat-owner@example.test','Synthetic Chat Owner'),
 ('36000000-0000-4000-8000-000000000002','other-member@example.test','Synthetic Other Member'),
 ('36000000-0000-4000-8000-000000000003','other-org-admin@example.test','Synthetic Other Organization Admin');
INSERT INTO public.organization_memberships(organization_id,user_id,role,status,created_via,invited_by) VALUES
 ('36000000-0000-4000-8000-000000000010','36000000-0000-4000-8000-000000000001','admin','active','owner_bootstrap',NULL),
 ('36000000-0000-4000-8000-000000000010','36000000-0000-4000-8000-000000000002','employee','active','invitation','36000000-0000-4000-8000-000000000001'),
 ('36000000-0000-4000-8000-000000000020','36000000-0000-4000-8000-000000000003','admin','active','owner_bootstrap',NULL);

SET LOCAL ROLE service_role;

DO $test$
DECLARE
    org_id uuid := '36000000-0000-4000-8000-000000000010';
    other_org uuid := '36000000-0000-4000-8000-000000000020';
    actor uuid := '36000000-0000-4000-8000-000000000001';
    other_actor uuid := '36000000-0000-4000-8000-000000000002';
    v_conversation_id uuid := '36000000-0000-4000-8000-000000000011';
    action_execution_id uuid;
    saved public.assistant_conversations;
BEGIN
    saved := public.create_assistant_conversation(org_id,actor,v_conversation_id,'Conversation');
    PERFORM public.append_assistant_message(org_id,actor,v_conversation_id,'user',
        '  Review    the   synthetic project  ', 'assistant-chat-first-message-0001','[]'::jsonb,'{}'::jsonb);
    SELECT * INTO saved FROM public.assistant_conversations c WHERE c.id=v_conversation_id;
    IF saved.title <> 'Review the synthetic project' THEN
        RAISE EXCEPTION 'first prompt title was not normalized and saved';
    END IF;
    PERFORM public.append_assistant_message(org_id,actor,v_conversation_id,'user',
        'This later question must not replace the title', 'assistant-chat-second-message-0001','[]'::jsonb,'{}'::jsonb);
    SELECT * INTO saved FROM public.assistant_conversations c WHERE c.id=v_conversation_id;
    IF saved.title <> 'Review the synthetic project' THEN
        RAISE EXCEPTION 'later prompt overwrote the generated title';
    END IF;

    saved := public.rename_assistant_conversation(org_id,actor,v_conversation_id,'  Weekly   opportunity review  ');
    IF saved.title <> 'Weekly opportunity review' THEN
        RAISE EXCEPTION 'owner rename did not persist normalized title';
    END IF;

    BEGIN
        PERFORM public.rename_assistant_conversation(org_id,other_actor,v_conversation_id,'Other member title');
        RAISE EXCEPTION 'another member renamed the owner conversation';
    EXCEPTION WHEN no_data_found THEN NULL;
    END;
    BEGIN
        PERFORM public.rename_assistant_conversation(other_org,actor,v_conversation_id,'Cross organization title');
        RAISE EXCEPTION 'cross organization rename was authorized';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;

    action_execution_id := (public.create_agent_action_execution(
        org_id,actor,'opportunities.search','read_only_retrieval',false,
        'assistant-chat-independent-action-0001',repeat('a',64),'{"query":"synthetic"}'::jsonb,
        false,'[]'::jsonb,'Read a synthetic opportunity',now()+interval '1 hour'
    )).id;
    IF NOT public.delete_assistant_conversation(org_id,actor,v_conversation_id) THEN
        RAISE EXCEPTION 'owner conversation deletion was not confirmed';
    END IF;
    IF EXISTS (SELECT 1 FROM public.assistant_conversations c WHERE c.id=v_conversation_id)
       OR EXISTS (SELECT 1 FROM public.assistant_messages m WHERE m.conversation_id=v_conversation_id) THEN
        RAISE EXCEPTION 'conversation deletion left chat rows';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.agent_action_executions WHERE id=action_execution_id) THEN
        RAISE EXCEPTION 'conversation deletion removed independent business execution history';
    END IF;

    RAISE NOTICE 'FIRST_MESSAGE_TITLE_AND_OWNER_RENAME=PASS';
    RAISE NOTICE 'CROSS_MEMBER_AND_CROSS_ORGANIZATION_DENIAL=PASS';
    RAISE NOTICE 'DELETE_SCOPE_AND_INDEPENDENT_ACTION_HISTORY=PASS';
END;
$test$;

RESET ROLE;
UPDATE public.organization_memberships SET status='inactive'
 WHERE organization_id='36000000-0000-4000-8000-000000000010'
   AND user_id='36000000-0000-4000-8000-000000000001';
SET LOCAL ROLE service_role;
DO $revoked$
BEGIN
    BEGIN
        PERFORM public.create_assistant_conversation(
            '36000000-0000-4000-8000-000000000010',
            '36000000-0000-4000-8000-000000000001',
            '36000000-0000-4000-8000-000000000012','Revoked member');
        RAISE EXCEPTION 'inactive member created a conversation';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    RAISE NOTICE 'INACTIVE_MEMBERSHIP_DENIAL=PASS';
END;
$revoked$;

DO $privileges$
BEGIN
    IF has_function_privilege('anon','public.rename_assistant_conversation(uuid,uuid,uuid,text)','EXECUTE')
       OR has_function_privilege('authenticated','public.rename_assistant_conversation(uuid,uuid,uuid,text)','EXECUTE')
       OR has_function_privilege('anon','public.delete_assistant_conversation(uuid,uuid,uuid)','EXECUTE')
       OR has_function_privilege('authenticated','public.delete_assistant_conversation(uuid,uuid,uuid)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.rename_assistant_conversation(uuid,uuid,uuid,text)','EXECUTE')
       OR NOT has_function_privilege('service_role','public.delete_assistant_conversation(uuid,uuid,uuid)','EXECUTE') THEN
        RAISE EXCEPTION 'conversation RPC grants do not match the server-only boundary';
    END IF;
    RAISE NOTICE 'SERVICE_ROLE_ONLY_RPC_GRANTS=PASS';
END;
$privileges$;

ROLLBACK;
