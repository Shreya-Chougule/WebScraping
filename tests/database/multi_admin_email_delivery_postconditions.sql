-- Read-only hosted postconditions for reviewed migration 37.
-- Run only after a separately approved hosted migration execution.
DO $postconditions$
DECLARE fn text; category_definition text;
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'unexpected_hosted_postgres_major_version';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint
        WHERE conrelid='public.organization_invitations'::regclass
          AND conname='organization_invitations_role_check'
          AND pg_catalog.pg_get_constraintdef(oid) LIKE '%admin%'
    ) THEN RAISE EXCEPTION 'multi_admin_invitation_role_constraint_missing'; END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_class
        WHERE oid='public.organization_member_email_preferences'::regclass AND relrowsecurity
    ) OR has_table_privilege('anon','public.organization_member_email_preferences','SELECT')
      OR has_table_privilege('authenticated','public.organization_member_email_preferences','SELECT')
      OR NOT has_table_privilege('service_role','public.organization_member_email_preferences','SELECT') THEN
        RAISE EXCEPTION 'email_preference_rls_or_privilege_postcondition_failed';
    END IF;
    FOREACH fn IN ARRAY ARRAY[
        'public.change_organization_membership(uuid,uuid,uuid,text,text,text)',
        'public.create_organization_invitation(uuid,uuid,text,text,text,timestamptz,text)',
        'public.rotate_organization_invitation_token(uuid,uuid,uuid,text,text)',
        'public.record_organization_invitation_email_delivery(uuid,uuid,uuid,text,text,text)',
        'public.set_own_organization_email_preference(uuid,uuid,boolean)',
        'public.get_own_organization_email_preference(uuid,uuid)',
        'public.record_business_notification_email_delivery(uuid,uuid,uuid,uuid,text,text)',
        'public.create_business_notification(uuid,uuid,text,text,text,uuid,jsonb,uuid[],uuid)'
    ] LOOP
        IF NOT has_function_privilege('service_role',fn,'EXECUTE')
           OR has_function_privilege('anon',fn,'EXECUTE')
           OR has_function_privilege('authenticated',fn,'EXECUTE') THEN
            RAISE EXCEPTION 'tenant_rpc_privilege_postcondition_failed';
        END IF;
    END LOOP;
    SELECT pg_catalog.pg_get_constraintdef(c.oid) INTO category_definition
      FROM pg_catalog.pg_constraint c
     WHERE c.conrelid='public.business_notification_events'::regclass
       AND c.conname='business_notification_events_category_check';
    IF category_definition IS NULL OR category_definition NOT LIKE '%qualification_review%'
       OR category_definition NOT LIKE '%workflow_summary%' THEN
        RAISE EXCEPTION 'notification_category_postcondition_failed';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
        WHERE attrelid='public.organization_invitations'::regclass
          AND attname='email_delivery_status' AND NOT attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_attribute
        WHERE attrelid='public.business_notification_recipients'::regclass
          AND attname='email_delivery_status' AND NOT attisdropped
    ) THEN RAISE EXCEPTION 'email_delivery_status_columns_missing'; END IF;
END;
$postconditions$;

SELECT 'MULTI_ADMIN_EMAIL_DELIVERY_POSTCONDITIONS=PASS' AS result;
