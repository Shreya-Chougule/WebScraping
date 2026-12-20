-- Scoped assistant conversation titles and owner-managed history deletion.
-- Chat deletion removes chat messages and citations only; workflow executions,
-- business records and their audit ledgers are intentionally untouched.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

CREATE FUNCTION public.set_assistant_conversation_title_from_first_prompt()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE prompt_title text;
BEGIN
    IF NEW.role <> 'user' THEN RETURN NEW; END IF;
    prompt_title := left(pg_catalog.regexp_replace(pg_catalog.btrim(NEW.content), '\s+', ' ', 'g'), 80);
    IF prompt_title = '' THEN RETURN NEW; END IF;
    UPDATE public.assistant_conversations
       SET title = prompt_title
     WHERE organization_id = NEW.organization_id
       AND id = NEW.conversation_id
       AND user_id = NEW.user_id
       AND (title IS NULL OR title IN ('Conversation', 'New conversation', 'Saved conversation'));
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION public.set_assistant_conversation_title_from_first_prompt()
FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER assistant_conversation_title_from_first_prompt
AFTER INSERT ON public.assistant_messages
FOR EACH ROW EXECUTE FUNCTION public.set_assistant_conversation_title_from_first_prompt();

CREATE FUNCTION public.rename_assistant_conversation(
    p_organization_id uuid, p_user_id uuid, p_conversation_id uuid, p_title text
) RETURNS public.assistant_conversations
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE conversation_row public.assistant_conversations;
BEGIN
    IF p_title IS NULL OR length(pg_catalog.btrim(p_title)) NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION 'invalid_conversation_title' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m
         WHERE m.organization_id = p_organization_id
           AND m.user_id = p_user_id AND m.status = 'active'
    ) THEN
        RAISE EXCEPTION 'active_conversation_owner_required' USING ERRCODE = '42501';
    END IF;
    UPDATE public.assistant_conversations
       SET title = pg_catalog.left(pg_catalog.regexp_replace(pg_catalog.btrim(p_title), '\s+', ' ', 'g'), 200),
           updated_at = pg_catalog.now()
     WHERE organization_id = p_organization_id
       AND user_id = p_user_id
       AND id = p_conversation_id
     RETURNING * INTO conversation_row;
    IF NOT FOUND THEN RAISE EXCEPTION 'conversation_not_found' USING ERRCODE = 'P0002'; END IF;
    RETURN conversation_row;
END;
$function$;

CREATE FUNCTION public.delete_assistant_conversation(
    p_organization_id uuid, p_user_id uuid, p_conversation_id uuid
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
AS $function$
DECLARE message_ids uuid[];
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.organization_memberships m
         WHERE m.organization_id = p_organization_id
           AND m.user_id = p_user_id AND m.status = 'active'
    ) THEN
        RAISE EXCEPTION 'active_conversation_owner_required' USING ERRCODE = '42501';
    END IF;
    PERFORM 1 FROM public.assistant_conversations c
     WHERE c.organization_id = p_organization_id
       AND c.user_id = p_user_id AND c.id = p_conversation_id
     FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'conversation_not_found' USING ERRCODE = 'P0002'; END IF;

    SELECT coalesce(pg_catalog.array_agg(m.id), ARRAY[]::uuid[]) INTO message_ids
      FROM public.assistant_messages m
     WHERE m.organization_id = p_organization_id
       AND m.user_id = p_user_id AND m.conversation_id = p_conversation_id;
    DELETE FROM public.assistant_message_sources s
     WHERE s.organization_id = p_organization_id AND s.message_id = ANY(message_ids);
    DELETE FROM public.assistant_messages m
     WHERE m.organization_id = p_organization_id
       AND m.user_id = p_user_id AND m.conversation_id = p_conversation_id;
    DELETE FROM public.assistant_conversations c
     WHERE c.organization_id = p_organization_id
       AND c.user_id = p_user_id AND c.id = p_conversation_id;
    RETURN FOUND;
END;
$function$;

REVOKE ALL ON FUNCTION public.rename_assistant_conversation(uuid,uuid,uuid,text)
FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.delete_assistant_conversation(uuid,uuid,uuid)
FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.rename_assistant_conversation(uuid,uuid,uuid,text) TO service_role;
GRANT EXECUTE ON FUNCTION public.delete_assistant_conversation(uuid,uuid,uuid) TO service_role;

COMMIT;
