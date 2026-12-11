-- PROPOSAL ONLY: organization-scoped platform events and manual-intake snapshots.
-- Do not execute until the organization schema and service-role permissions have
-- been verified against the target staging database and approved by its owner.
-- The approved ownership model uses private organization manual intake for 90
-- days, followed by deletion/redaction and minimal audit metadata. Platform
-- event rows store no manual payload, client names, contact information, or
-- free-text opportunity snapshots.
--
-- Depends on:
--   public.organizations(id)
--   public.organization_memberships(organization_id, user_id), with the
--   proposed UNIQUE (organization_id, user_id) constraint
--   the service_role used by the backend Supabase client
--
-- Transaction boundary:
--   Execute all statements between BEGIN and COMMIT as one transaction when
--   using a PostgreSQL client that supports explicit transactions. Some
--   Supabase SQL Editor or migration runners manage transactions themselves;
--   do not nest BEGIN/COMMIT there. If explicit transaction control is not
--   supported, run this complete proposal through the approved transactional
--   migration mechanism, not as independently committed statements.
--
-- This proposal does not add organization_id to shared public.projects or
-- publish private intake into the shared corpus. It records only aggregate
-- platform outcomes, linked atomically to organization-owned domain events.
-- It does not represent assignment state or copy opportunity/client payloads.

BEGIN;

DO $preflight$
BEGIN
    IF pg_catalog.to_regclass('public.organizations') IS NULL
       OR pg_catalog.to_regclass('public.organization_memberships') IS NULL THEN
        RAISE EXCEPTION 'platform_event_membership_schema_required';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_constraint AS constraint_row
        WHERE constraint_row.conrelid =
            pg_catalog.to_regclass('public.organization_memberships')
          AND constraint_row.contype IN ('u', 'p')
          AND constraint_row.conkey = ARRAY[
              (
                  SELECT attribute_row.attnum
                  FROM pg_catalog.pg_attribute AS attribute_row
                  WHERE attribute_row.attrelid =
                      pg_catalog.to_regclass('public.organization_memberships')
                    AND attribute_row.attname = 'organization_id'
                    AND NOT attribute_row.attisdropped
              ),
              (
                  SELECT attribute_row.attnum
                  FROM pg_catalog.pg_attribute AS attribute_row
                  WHERE attribute_row.attrelid =
                      pg_catalog.to_regclass('public.organization_memberships')
                    AND attribute_row.attname = 'user_id'
                    AND NOT attribute_row.attisdropped
              )
          ]::SMALLINT[]
    ) THEN
        RAISE EXCEPTION 'organization_membership_composite_key_required';
    END IF;

    IF pg_catalog.to_regclass('public.organization_platform_events') IS NOT NULL
       OR pg_catalog.to_regprocedure(
           'public.get_organization_platform_metrics(uuid)'
       ) IS NOT NULL
       OR pg_catalog.to_regprocedure(
           'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)'
       ) IS NOT NULL THEN
        RAISE EXCEPTION 'platform_event_object_name_collision';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_catalog.pg_roles
        WHERE rolname = 'service_role'
    ) THEN
        RAISE EXCEPTION 'supabase_service_role_required';
    END IF;

    IF pg_catalog.to_regclass('public.projects') IS NULL
       OR pg_catalog.to_regclass('public.sources') IS NULL
       OR pg_catalog.to_regclass('public.manual_opportunity_intakes') IS NULL
       OR pg_catalog.to_regclass('public.organization_opportunity_associations') IS NULL
       OR pg_catalog.to_regclass('public.opportunity_qualification_history') IS NULL
       OR pg_catalog.to_regclass('public.business_messages') IS NULL
       OR pg_catalog.to_regclass('public.business_proposal_audit') IS NULL
       OR pg_catalog.to_regclass('public.business_proposals') IS NULL
       OR pg_catalog.to_regclass('public.business_deals') IS NULL THEN
        RAISE EXCEPTION 'platform_outcome_lifecycle_schema_required';
    END IF;

    IF pg_catalog.to_regprocedure('public.platform_key_for_project(uuid)') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.record_platform_outcome_from_intake()') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.record_platform_outcome_from_qualification()') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.record_platform_outcome_from_message()') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.record_platform_outcome_from_proposal_audit()') IS NOT NULL
       OR pg_catalog.to_regprocedure('public.record_platform_outcome_from_deal()') IS NOT NULL THEN
        RAISE EXCEPTION 'platform_outcome_lifecycle_function_collision';
    END IF;
END;
$preflight$;

CREATE TABLE public.organization_platform_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL
        REFERENCES public.organizations(id) ON DELETE RESTRICT,
    platform_key TEXT NOT NULL CHECK (
        platform_key IN (
            'upwork',
            'freelancer_com',
            'peopleperhour',
            'guru',
            'malt',
            'truelancer',
            'himalayas'
        )
    ),
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'opportunity_discovered',
            'manual_opportunity_ingested',
            'qualified_opportunity',
            'client_reply',
            'proposal_submitted',
            'successful_negotiation',
            'won_deal',
            'run_succeeded',
            'run_failed'
        )
    ),
    event_count INTEGER NOT NULL CHECK (event_count > 0),
    actor_id UUID NOT NULL,
    idempotency_key TEXT NOT NULL CHECK (
        length(btrim(idempotency_key)) BETWEEN 1 AND 128
        AND idempotency_key !~ '[[:cntrl:]]'
    ),
    payload JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_organization_platform_event_actor_membership
        FOREIGN KEY (organization_id, actor_id)
        REFERENCES public.organization_memberships(organization_id, user_id)
        ON DELETE RESTRICT,
    CONSTRAINT     chk_manual_platform_event_payload
        CHECK (
            (
                event_type = 'manual_opportunity_ingested'
                AND event_count = 1
                AND idempotency_key IS NOT NULL
                AND payload IS NULL
            )
            OR (
                event_type <> 'manual_opportunity_ingested'
                AND payload IS NULL
            )
        )
);

CREATE UNIQUE INDEX
    uq_organization_platform_event_idempotency
    ON public.organization_platform_events (
        organization_id,
        platform_key,
        event_type,
        idempotency_key
    );

CREATE INDEX
    idx_organization_platform_events_scope_created
    ON public.organization_platform_events (
        organization_id,
        platform_key,
        created_at DESC
    );

ALTER TABLE public.organization_platform_events ENABLE ROW LEVEL SECURITY;

CREATE POLICY deny_direct_platform_event_api
    ON public.organization_platform_events
    FOR ALL
    TO anon, authenticated
    USING (FALSE)
    WITH CHECK (FALSE);

REVOKE ALL ON TABLE public.organization_platform_events
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON TABLE public.organization_platform_events
    TO service_role;

CREATE FUNCTION public.record_organization_platform_event(
    p_organization_id UUID,
    p_actor_id UUID,
    p_platform_key TEXT,
    p_event_type TEXT,
    p_event_count INTEGER,
    p_idempotency_key TEXT
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    inserted_event_id UUID;
    saved_actor_id UUID;
    saved_count INTEGER;
BEGIN
    IF p_organization_id IS NULL OR p_actor_id IS NULL
       OR p_platform_key NOT IN (
           'upwork', 'freelancer_com', 'peopleperhour', 'guru', 'malt', 'truelancer', 'himalayas'
       ) OR p_platform_key IS NULL
       OR p_event_type NOT IN (
           'opportunity_discovered', 'manual_opportunity_ingested',
           'qualified_opportunity', 'client_reply', 'proposal_submitted',
           'successful_negotiation', 'won_deal', 'run_succeeded', 'run_failed'
       ) OR p_event_type IS NULL
       OR p_event_count IS NULL OR p_event_count < 1
       OR (p_event_type = 'manual_opportunity_ingested' AND p_event_count <> 1)
       OR p_idempotency_key IS NULL
       OR length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 1 AND 128
       OR p_idempotency_key ~ '[[:cntrl:]]' THEN
        RAISE EXCEPTION 'invalid_platform_event_request' USING ERRCODE = '22023';
    END IF;

    PERFORM 1 FROM public.organizations AS organization_row
    WHERE organization_row.id = p_organization_id
      AND organization_row.status = 'active'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_required' USING ERRCODE = '42501';
    END IF;
    PERFORM 1 FROM public.organization_memberships AS membership_row
    WHERE membership_row.organization_id = p_organization_id
      AND membership_row.user_id = p_actor_id
      AND membership_row.role = 'admin'
      AND membership_row.status = 'active'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_organization_admin_required' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.organization_platform_events (
        organization_id, platform_key, event_type, event_count,
        actor_id, idempotency_key, payload
    ) VALUES (
        p_organization_id, p_platform_key, p_event_type, p_event_count,
        p_actor_id, p_idempotency_key, NULL
    )
    ON CONFLICT (organization_id, platform_key, event_type, idempotency_key)
    DO NOTHING
    RETURNING id INTO inserted_event_id;
    IF inserted_event_id IS NOT NULL THEN
        RETURN TRUE;
    END IF;

    SELECT event_row.actor_id, event_row.event_count
      INTO saved_actor_id, saved_count
    FROM public.organization_platform_events AS event_row
    WHERE event_row.organization_id = p_organization_id
      AND event_row.platform_key = p_platform_key
      AND event_row.event_type = p_event_type
      AND event_row.idempotency_key = p_idempotency_key
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'platform_event_retry_not_found' USING ERRCODE = '40001';
    END IF;
    IF saved_actor_id IS DISTINCT FROM p_actor_id
       OR saved_count IS DISTINCT FROM p_event_count THEN
        RAISE EXCEPTION 'platform_event_idempotency_conflict' USING ERRCODE = '22023';
    END IF;
    RETURN FALSE;
END;
$function$;

REVOKE ALL ON FUNCTION public.record_organization_platform_event(UUID, UUID, TEXT, TEXT, INTEGER, TEXT)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.record_organization_platform_event(UUID, UUID, TEXT, TEXT, INTEGER, TEXT)
    TO service_role;

CREATE FUNCTION public.get_organization_platform_metrics(
    p_organization_id UUID
)
RETURNS TABLE (
    organization_id UUID,
    platform_key TEXT,
    opportunities_discovered BIGINT,
    qualified_opportunities BIGINT,
    client_replies BIGINT,
    proposals_submitted BIGINT,
    successful_negotiations BIGINT,
    won_deals BIGINT,
    successful_runs BIGINT,
    failed_runs BIGINT
)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = ''
AS $function$
BEGIN
    IF p_organization_id IS NULL THEN
        RAISE EXCEPTION 'organization_id_required';
    END IF;

    RETURN QUERY
    SELECT
        event.organization_id,
        event.platform_key,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type IN (
                'opportunity_discovered',
                'manual_opportunity_ingested'
            )
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'qualified_opportunity'
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'client_reply'
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'proposal_submitted'
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'successful_negotiation'
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'won_deal'
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'run_succeeded'
        ), 0)::BIGINT,
        COALESCE(SUM(event.event_count) FILTER (
            WHERE event.event_type = 'run_failed'
        ), 0)::BIGINT
    FROM public.organization_platform_events AS event
    WHERE event.organization_id = p_organization_id
    GROUP BY event.organization_id, event.platform_key;
END;
$function$;

REVOKE ALL ON FUNCTION public.get_organization_platform_metrics(UUID)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.get_organization_platform_metrics(UUID)
    TO service_role;

-- Attach organization-scoped outcomes to the domain transactions that create
-- them. These trigger paths keep the ledger atomic with qualification,
-- confirmed inbound messages, proposal sharing, accepted negotiations,
-- closed-won deals, and automated private intake. No free-text payload is
-- copied into the aggregate ledger.
CREATE FUNCTION public.platform_key_for_project(p_project_id UUID)
RETURNS TEXT
LANGUAGE SQL
STABLE
SECURITY DEFINER
SET search_path = ''
AS $function$
    SELECT CASE
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%truelancer%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('truelancer.com', 'www.truelancer.com')
            THEN 'truelancer'
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%freelancer.com%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('freelancer.com', 'www.freelancer.com')
            THEN 'freelancer_com'
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%peopleperhour%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('peopleperhour.com', 'www.peopleperhour.com')
            THEN 'peopleperhour'
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%upwork%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('upwork.com', 'www.upwork.com')
            THEN 'upwork'
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%guru%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('guru.com', 'www.guru.com')
            THEN 'guru'
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%malt%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('malt.com', 'www.malt.com')
            THEN 'malt'
        WHEN pg_catalog.lower(COALESCE(source_row.name, '')) LIKE '%himalayas%'
          OR pg_catalog.split_part(pg_catalog.regexp_replace(
              pg_catalog.lower(COALESCE(project_row.original_url, '')),
              '^https?://', ''), '/', 1) IN ('himalayas.app', 'www.himalayas.app')
            THEN 'himalayas'
        ELSE NULL
    END
    FROM public.projects AS project_row
    LEFT JOIN public.sources AS source_row ON source_row.id = project_row.source_id
    WHERE project_row.id = p_project_id
$function$;

CREATE FUNCTION public.record_platform_outcome_event_internal(
    p_organization_id UUID,
    p_actor_id UUID,
    p_platform_key TEXT,
    p_event_type TEXT,
    p_event_count INTEGER,
    p_idempotency_key TEXT
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE
    inserted_event_id UUID;
    saved_count INTEGER;
BEGIN
    IF p_organization_id IS NULL OR p_actor_id IS NULL OR p_event_type IS NULL
       OR p_event_count IS NULL OR p_event_count < 1
       OR p_idempotency_key IS NULL
       OR pg_catalog.length(pg_catalog.btrim(p_idempotency_key)) NOT BETWEEN 1 AND 128
       OR p_idempotency_key ~ '[[:cntrl:]]' THEN
        RAISE EXCEPTION 'invalid_platform_outcome_event' USING ERRCODE = '22023';
    END IF;

    -- Unknown source metadata is not sufficient evidence to assign a platform;
    -- skip the metric rather than guessing or blocking a business transaction.
    IF p_platform_key IS NULL OR p_platform_key NOT IN (
        'upwork', 'freelancer_com', 'peopleperhour', 'guru', 'malt', 'truelancer', 'himalayas'
    ) THEN
        RETURN;
    END IF;

    INSERT INTO public.organization_platform_events (
        organization_id, platform_key, event_type, event_count,
        actor_id, idempotency_key, payload
    ) VALUES (
        p_organization_id, p_platform_key, p_event_type, p_event_count,
        p_actor_id, p_idempotency_key, NULL
    )
    ON CONFLICT (organization_id, platform_key, event_type, idempotency_key)
    DO NOTHING
    RETURNING id INTO inserted_event_id;

    IF inserted_event_id IS NULL THEN
        SELECT event_row.event_count
          INTO saved_count
        FROM public.organization_platform_events AS event_row
        WHERE event_row.organization_id = p_organization_id
          AND event_row.platform_key = p_platform_key
          AND event_row.event_type = p_event_type
          AND event_row.idempotency_key = p_idempotency_key
        FOR UPDATE;
        -- The internal key represents a single domain outcome. Replaying that
        -- outcome through a later actor must not abort the underlying business
        -- transaction; the first actor remains the audit attribution.
        IF NOT FOUND OR saved_count IS DISTINCT FROM p_event_count THEN
            RAISE EXCEPTION 'platform_event_idempotency_conflict' USING ERRCODE = '22023';
        END IF;
    END IF;
END;
$function$;

CREATE FUNCTION public.record_platform_outcome_from_intake()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
BEGIN
    IF NEW.payload->>'discovery_mode' = 'automated'
       AND NEW.payload->>'source_key' IS NOT NULL THEN
        PERFORM public.record_platform_outcome_event_internal(
            NEW.organization_id, NEW.submitted_by, NEW.payload->>'source_key',
            'opportunity_discovered', 1, 'discovered-intake:' || NEW.id::TEXT
        );
    END IF;
    RETURN NEW;
END;
$function$;

CREATE FUNCTION public.record_platform_outcome_from_qualification()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE canonical_project_id UUID; platform_key_value TEXT;
BEGIN
    IF NEW.action = 'qualified' THEN
        SELECT association_row.canonical_project_id
          INTO canonical_project_id
        FROM public.organization_opportunity_associations AS association_row
        WHERE association_row.organization_id = NEW.organization_id
          AND association_row.id = NEW.association_id;
        platform_key_value := public.platform_key_for_project(canonical_project_id);
        PERFORM public.record_platform_outcome_event_internal(
            NEW.organization_id, NEW.actor_id, platform_key_value,
            'qualified_opportunity', 1, 'qualified-association:' || NEW.association_id::TEXT
        );
    END IF;
    RETURN NEW;
END;
$function$;

CREATE FUNCTION public.record_platform_outcome_from_message()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE opportunity_id_value UUID; owner_user_id_value UUID;
        canonical_project_id UUID; platform_key_value TEXT;
BEGIN
    IF NEW.direction = 'inbound' THEN
        SELECT conversation_row.opportunity_id, conversation_row.owner_user_id
          INTO opportunity_id_value, owner_user_id_value
        FROM public.business_conversations AS conversation_row
        WHERE conversation_row.organization_id = NEW.organization_id
          AND conversation_row.id = NEW.conversation_id;
        SELECT association_row.canonical_project_id
          INTO canonical_project_id
        FROM public.organization_opportunity_associations AS association_row
        WHERE association_row.organization_id = NEW.organization_id
          AND association_row.id = opportunity_id_value;
        platform_key_value := public.platform_key_for_project(canonical_project_id);
        PERFORM public.record_platform_outcome_event_internal(
            NEW.organization_id, COALESCE(NEW.actor_id, owner_user_id_value),
            platform_key_value, 'client_reply', 1, 'client-reply:' || NEW.id::TEXT
        );
    END IF;
    RETURN NEW;
END;
$function$;

CREATE FUNCTION public.record_platform_outcome_from_proposal_audit()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE opportunity_id_value UUID; canonical_project_id UUID;
        platform_key_value TEXT; proposal_version INTEGER;
BEGIN
    IF NEW.action NOT IN ('shared', 'counteroffer_accepted') THEN
        RETURN NEW;
    END IF;

    SELECT deal_row.opportunity_id, association_row.canonical_project_id,
           proposal_row.current_version
      INTO opportunity_id_value, canonical_project_id, proposal_version
    FROM public.business_proposals AS proposal_row
    JOIN public.business_deals AS deal_row
      ON deal_row.organization_id = proposal_row.organization_id
     AND deal_row.id = proposal_row.deal_id
    JOIN public.organization_opportunity_associations AS association_row
      ON association_row.organization_id = deal_row.organization_id
     AND association_row.id = deal_row.opportunity_id
    WHERE proposal_row.organization_id = NEW.organization_id
      AND proposal_row.id = NEW.proposal_id;
    platform_key_value := public.platform_key_for_project(canonical_project_id);

    IF NEW.action = 'shared' THEN
        PERFORM public.record_platform_outcome_event_internal(
            NEW.organization_id, NEW.actor_id, platform_key_value,
            'proposal_submitted', 1,
            'proposal-shared:' || NEW.proposal_id::TEXT || ':' || proposal_version::TEXT
        );
    ELSE
        PERFORM public.record_platform_outcome_event_internal(
            NEW.organization_id, NEW.actor_id, platform_key_value,
            'successful_negotiation', 1,
            'accepted-counteroffer:' || pg_catalog.md5(NEW.idempotency_key)
        );
    END IF;
    RETURN NEW;
END;
$function$;

CREATE FUNCTION public.record_platform_outcome_from_deal()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $function$
DECLARE canonical_project_id UUID; platform_key_value TEXT;
BEGIN
    IF pg_catalog.lower(NEW.status) = 'won'
       AND pg_catalog.lower(OLD.status) IS DISTINCT FROM 'won' THEN
        SELECT association_row.canonical_project_id
          INTO canonical_project_id
        FROM public.organization_opportunity_associations AS association_row
        WHERE association_row.organization_id = NEW.organization_id
          AND association_row.id = NEW.opportunity_id;
        platform_key_value := public.platform_key_for_project(canonical_project_id);
        PERFORM public.record_platform_outcome_event_internal(
            NEW.organization_id, NEW.closed_by, platform_key_value,
            'won_deal', 1, 'won-deal:' || NEW.id::TEXT
        );
    END IF;
    RETURN NEW;
END;
$function$;

REVOKE ALL ON FUNCTION public.platform_key_for_project(UUID)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_platform_outcome_event_internal(UUID, UUID, TEXT, TEXT, INTEGER, TEXT)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_platform_outcome_from_intake()
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_platform_outcome_from_qualification()
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_platform_outcome_from_message()
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_platform_outcome_from_proposal_audit()
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_platform_outcome_from_deal()
    FROM PUBLIC, anon, authenticated, service_role;

CREATE TRIGGER organization_platform_outcome_from_intake
AFTER INSERT ON public.manual_opportunity_intakes
FOR EACH ROW EXECUTE FUNCTION public.record_platform_outcome_from_intake();
CREATE TRIGGER organization_platform_outcome_from_qualification
AFTER INSERT ON public.opportunity_qualification_history
FOR EACH ROW EXECUTE FUNCTION public.record_platform_outcome_from_qualification();
CREATE TRIGGER organization_platform_outcome_from_message
AFTER INSERT ON public.business_messages
FOR EACH ROW EXECUTE FUNCTION public.record_platform_outcome_from_message();
CREATE TRIGGER organization_platform_outcome_from_proposal_audit
AFTER INSERT ON public.business_proposal_audit
FOR EACH ROW EXECUTE FUNCTION public.record_platform_outcome_from_proposal_audit();
CREATE TRIGGER organization_platform_outcome_from_deal
AFTER UPDATE OF status ON public.business_deals
FOR EACH ROW EXECUTE FUNCTION public.record_platform_outcome_from_deal();

DO $postflight$
BEGIN
    IF NOT (SELECT relrowsecurity FROM pg_catalog.pg_class
            WHERE oid = 'public.organization_platform_events'::regclass)
       OR has_table_privilege('anon', 'public.organization_platform_events', 'SELECT')
       OR has_table_privilege('authenticated', 'public.organization_platform_events', 'SELECT')
       OR NOT has_table_privilege('service_role', 'public.organization_platform_events', 'SELECT')
       OR has_table_privilege('service_role', 'public.organization_platform_events', 'INSERT')
       OR has_table_privilege('service_role', 'public.organization_platform_events', 'UPDATE')
       OR has_table_privilege('service_role', 'public.organization_platform_events', 'DELETE') THEN
        RAISE EXCEPTION 'platform_event_privilege_mismatch';
    END IF;
    IF has_function_privilege('anon', 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)', 'EXECUTE')
       OR NOT has_function_privilege('service_role', 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'platform_event_rpc_privilege_mismatch';
    END IF;
    IF (SELECT prosecdef FROM pg_catalog.pg_proc
        WHERE oid = 'public.record_organization_platform_event(uuid,uuid,text,text,integer,text)'::regprocedure) IS DISTINCT FROM TRUE THEN
        RAISE EXCEPTION 'platform_event_rpc_security_mode_mismatch';
    END IF;
    IF (
        SELECT count(*)
        FROM pg_catalog.pg_trigger AS trigger_row
        WHERE NOT trigger_row.tgisinternal
          AND trigger_row.tgname IN (
              'organization_platform_outcome_from_intake',
              'organization_platform_outcome_from_qualification',
              'organization_platform_outcome_from_message',
              'organization_platform_outcome_from_proposal_audit',
              'organization_platform_outcome_from_deal'
          )
    ) <> 5 THEN
        RAISE EXCEPTION 'platform_outcome_lifecycle_trigger_mismatch';
    END IF;
    IF has_function_privilege('anon', 'public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)', 'EXECUTE')
       OR has_function_privilege('authenticated', 'public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)', 'EXECUTE')
       OR has_function_privilege('service_role', 'public.record_platform_outcome_event_internal(uuid,uuid,text,text,integer,text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'platform_outcome_internal_function_privilege_mismatch';
    END IF;
END;
$postflight$;

COMMIT;

-- Rollback guidance:
--   If this proposal has not been applied, no rollback is needed. If applied
--   but the table is verified empty and no application depends on it, an owner
--   may remove the named function, index, policy, and table in a reviewed
--   transaction. If any event or intake snapshot exists, preserve the table
--   and audit history: disable the application path/revoke grants and use a
--   forward migration instead of deleting records.
