BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17
       OR to_regclass('public.projects') IS NULL
       OR to_regclass('public.manual_opportunity_intakes') IS NULL
       OR to_regclass('public.organization_opportunity_associations') IS NULL
       OR to_regprocedure(
           'public.link_manual_opportunity_intake(uuid,uuid,uuid,uuid,text)'
       ) IS NULL
       OR to_regprocedure(
           'public.promote_automated_truelancer_intake(uuid,uuid,uuid,text)'
       ) IS NOT NULL
    THEN
        RAISE EXCEPTION 'intake_promotion_schema_mismatch';
    END IF;
END;
$preflight$;

CREATE FUNCTION public.promote_automated_truelancer_intake(
    p_organization_id uuid,
    p_actor_id uuid,
    p_intake_id uuid,
    p_idempotency_key text
)
RETURNS public.organization_opportunity_associations

LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''

AS $function$
DECLARE
    intake_row public.manual_opportunity_intakes;
    association_row public.organization_opportunity_associations;
    payload jsonb;
    raw_url text;
    canonical_url text;
    canonical_id uuid;
    matching_ids uuid[];
    source_ids uuid[];
    source_id_value uuid;
    title_value text;
    description_value text;
    category_value text;
    location_value text;
    tech_values text[];
    budget_value text;
    currency_value text;
    deadline_value timestamptz;
    posted_value timestamptz;
    key_value text;

BEGIN

    IF p_idempotency_key IS NULL
       OR length(btrim(p_idempotency_key)) NOT BETWEEN 8 AND 128
       OR p_idempotency_key ~ '[[:cntrl:]]'
    THEN
        RAISE EXCEPTION 'promotion_key_invalid'
            USING ERRCODE = '22023';
    END IF;

    key_value := btrim(p_idempotency_key);

    -- Verify and lock organization and Admin membership.

    PERFORM 1
    FROM public.organizations o
    JOIN public.organization_memberships m
        ON m.organization_id = o.id
    WHERE o.id = p_organization_id
      AND o.status = 'active'
      AND m.user_id = p_actor_id
      AND m.status = 'active'
      AND m.role = 'admin'
    FOR SHARE OF o,m;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_admin_required'
            USING ERRCODE = '42501';
    END IF;

    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(
            'intake-promotion-key:'
            || p_organization_id::text
            || ':' || key_value, 0
        )
    );

    SELECT *
    INTO intake_row
    FROM public.manual_opportunity_intakes
    WHERE id = p_intake_id
      AND organization_id = p_organization_id
    FOR UPDATE;

    IF NOT FOUND
       OR intake_row.status NOT IN ('pending_review','linked')
       OR (
           intake_row.status = 'pending_review'
           AND intake_row.expires_at <= pg_catalog.now()
       )
    THEN
        RAISE EXCEPTION 'promotion_intake_not_found_or_expired'
            USING ERRCODE = 'P0002';
    END IF;

    payload := intake_row.payload;

    -- Only server-provenanced automated public listings.

    IF payload->>'source_key' IS DISTINCT FROM 'truelancer'
       OR payload->>'discovery_mode' IS DISTINCT FROM 'automated'
       OR payload->>'discovery_provider' IS DISTINCT FROM 'scraperapi'
    THEN
        RAISE EXCEPTION 'promotion_requires_verified_public_listing'
            USING ERRCODE = '42501';
    END IF;

    raw_url := btrim(payload->>'original_url');

    IF raw_url IS NULL
       OR position(chr(92) in raw_url) > 0
       OR raw_url ~ '[@[:cntrl:]]'
       OR raw_url !~*
          '^https://(www\.)?truelancer\.com(:443)?/freelance-project/[^/?#[:space:]]+/?(\?[^#[:space:]]*)?$'
    THEN
        RAISE EXCEPTION 'promotion_invalid_source_url'
            USING ERRCODE = '22023';
    END IF;

    canonical_url := lower(
        regexp_replace(
            regexp_replace(
                split_part(raw_url,'?',1),
                '^https://(www\.)?truelancer\.com(:443)?',
                'https://truelancer.com',
                'i'
            ),
            '/+$',''
        )
    );

    IF intake_row.canonical_url_hash IS DISTINCT FROM
       encode(sha256(convert_to(canonical_url,'UTF8')),'hex')

       OR intake_row.idempotency_key IS DISTINCT FROM
       encode(
           sha256(
               convert_to(
                   p_organization_id::text
                   || chr(10)
                   || 'truelancer'
                   || chr(10)
                   || canonical_url,
                   'UTF8'
               )
           ),
           'hex'
       )
    THEN
        RAISE EXCEPTION 'promotion_provenance_mismatch'
            USING ERRCODE = '22023';
    END IF;

    -- Prevent reuse of an idempotency key for a different operation.

    IF EXISTS (
        SELECT 1
        FROM public.manual_opportunity_audit_events a
        WHERE a.organization_id = p_organization_id
          AND a.idempotency_key = key_value
          AND (
              a.manual_intake_id <> p_intake_id
              OR a.action <> 'linked_to_canonical'
              OR a.actor_id <> p_actor_id
          )
    )
    OR EXISTS (
        SELECT 1
        FROM public.organization_opportunity_associations a
        WHERE a.organization_id = p_organization_id
          AND a.idempotency_key = key_value
          AND NOT EXISTS (
              SELECT 1
              FROM public.manual_opportunity_audit_events e
              WHERE e.organization_id = p_organization_id
                AND e.idempotency_key = key_value
                AND e.manual_intake_id = p_intake_id
                AND e.canonical_project_id = a.canonical_project_id
          )
    )
    THEN
        RAISE EXCEPTION 'promotion_idempotency_conflict'
            USING ERRCODE = '23505';
    END IF;

    IF intake_row.status = 'pending_review'
       AND EXISTS (
           SELECT 1
           FROM public.manual_opportunity_audit_events a
           WHERE a.organization_id = p_organization_id
             AND a.idempotency_key = key_value
       )
    THEN
        RAISE EXCEPTION 'promotion_pending_audit_conflict'
            USING ERRCODE = '23505';
    END IF;

    -- Serialize canonical creation and safely reuse existing URLs.

    PERFORM pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(
            'truelancer-canonical:' || canonical_url, 0
        )
    );

    SELECT array_agg(p.id ORDER BY p.id)
    INTO matching_ids
    FROM public.projects p
    WHERE p.original_url ~*
        '^https?://(www\.)?truelancer\.com(:80|:443)?/freelance-project/[^/?#[:space:]]+/?(\?[^#[:space:]]*)?$'

      AND lower(
          regexp_replace(
              regexp_replace(
                  split_part(p.original_url,'?',1),
                  '^https?://(www\.)?truelancer\.com(:80|:443)?',
                  'https://truelancer.com',
                  'i'
              ),
              '/+$',''
          )
      ) = canonical_url;

    IF coalesce(cardinality(matching_ids),0) > 1 THEN
        RAISE EXCEPTION 'promotion_ambiguous_canonical_match'
            USING ERRCODE = '23505';
    END IF;

    canonical_id := matching_ids[1];

    IF intake_row.status = 'linked' THEN

        IF canonical_id IS NULL
           OR intake_row.linked_canonical_project_id
                IS DISTINCT FROM canonical_id
        THEN
            RAISE EXCEPTION 'promotion_existing_link_conflict'
                USING ERRCODE = '23505';
        END IF;

        SELECT *
        INTO association_row
        FROM public.organization_opportunity_associations
        WHERE organization_id = p_organization_id
          AND canonical_project_id = canonical_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'promotion_existing_association_missing'
                USING ERRCODE = 'P0002';
        END IF;

        RETURN association_row;

    END IF;

    -- Reject known unavailable or expired listings.

    IF lower(coalesce(payload->>'availability','')) IN (
        'closed','expired','unavailable','cancelled',
        'canceled','awarded','completed'
    )
    THEN
        RAISE EXCEPTION 'promotion_listing_closed'
            USING ERRCODE = '22023';
    END IF;

    IF nullif(btrim(payload->>'deadline'),'') IS NOT NULL
       AND pg_catalog.pg_input_is_valid(
           payload->>'deadline',
           'timestamp with time zone'
       )
    THEN
        deadline_value := (payload->>'deadline')::timestamptz;

        IF deadline_value <= pg_catalog.now() THEN
            RAISE EXCEPTION 'promotion_listing_expired'
                USING ERRCODE = '22023';
        END IF;
    END IF;

    IF nullif(btrim(payload->>'posted_date'),'') IS NOT NULL
       AND pg_catalog.pg_input_is_valid(
           payload->>'posted_date',
           'timestamp with time zone'
       )
    THEN
        posted_value := (payload->>'posted_date')::timestamptz;
    END IF;

    IF canonical_id IS NULL THEN

        -- Preserve public project metadata only.
        -- Client names and contact details are excluded.

        title_value := btrim(
            regexp_replace(
                regexp_replace(
                    payload->>'title',
                    '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
                    '[email removed]', 'gi'
                ),
                '(^|[^[:alnum:]_])\+?[0-9][0-9 ().-]{7,}[0-9]($|[^[:alnum:]_])',
                '\1[phone removed]\2','g'
            )
        );

        IF title_value IS NULL
           OR length(title_value) NOT BETWEEN 1 AND 500
        THEN
            RAISE EXCEPTION 'promotion_invalid_title'
                USING ERRCODE = '22023';
        END IF;

        description_value := left(
            regexp_replace(
                regexp_replace(
                    payload->>'description',
                    '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
                    '[email removed]', 'gi'
                ),
                '(^|[^[:alnum:]_])\+?[0-9][0-9 ().-]{7,}[0-9]($|[^[:alnum:]_])',
                '\1[phone removed]\2','g'
            ),
            12000
        );

        category_value := left(
            regexp_replace(
                regexp_replace(
                    coalesce(payload->>'category',''),
                    '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
                    '[email removed]','gi'
                ),
                '(^|[^[:alnum:]_])\+?[0-9][0-9 ().-]{7,}[0-9]($|[^[:alnum:]_])',
                '\1[phone removed]\2','g'
            ),
            100
        );

        location_value := left(
            regexp_replace(
                regexp_replace(
                    coalesce(payload->>'location',''),
                    '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
                    '[email removed]','gi'
                ),
                '(^|[^[:alnum:]_])\+?[0-9][0-9 ().-]{7,}[0-9]($|[^[:alnum:]_])',
                '\1[phone removed]\2','g'
            ),
            255
        );

        budget_value := nullif(
            btrim(translate(payload->>'budget',chr(8211),'-')),
            ''
        );

        IF length(budget_value) > 100
           OR budget_value !~
               '^[0-9][0-9.,[:space:]]*(-[[:space:]]*[0-9][0-9.,[:space:]]*)?$'
        THEN
            budget_value := NULL;
        END IF;

        currency_value := upper(
            nullif(btrim(payload->>'currency'),'')
        );

        IF currency_value !~ '^[A-Z]{3}$' THEN
            currency_value := NULL;
        END IF;

        IF jsonb_typeof(payload->'required_technologies') = 'array'
        THEN
            SELECT coalesce(
                array_agg(value #>> '{}'),
                ARRAY[]::text[]
            )
            INTO tech_values
            FROM (
                SELECT DISTINCT value
                FROM jsonb_array_elements(
                    payload->'required_technologies'
                )
                WHERE jsonb_typeof(value) = 'string'
                  AND length(value #>> '{}') BETWEEN 1 AND 100
                  AND (value #>> '{}') !~ '[@<>]'
                  AND (value #>> '{}') !~
                      '(^|[^[:alnum:]_])\+?[0-9][0-9 ().-]{7,}[0-9]($|[^[:alnum:]_])'
                LIMIT 100
            ) technologies;

        ELSE
            tech_values := ARRAY[]::text[];
        END IF;

        SELECT array_agg(s.id)
        INTO source_ids
        FROM public.sources s
        WHERE lower(btrim(s.name)) = 'truelancer'
          AND lower(btrim(s.base_url)) ~
              '^https?://(www\.)?truelancer\.com/?$';

        IF cardinality(source_ids) = 1 THEN
            source_id_value := source_ids[1];
        END IF;

        INSERT INTO public.projects(
            id,
            source_id,
            title,
            description,
            project_type,
            required_technologies,
            client_name,
            contact_info,
            location,
            budget,
            currency,
            posted_date,
            deadline,
            original_url,
            category,
            confidence_score,
            is_duplicate
        )
        VALUES(
            pg_catalog.gen_random_uuid(),
            source_id_value,
            title_value,
            description_value,

            CASE
                WHEN payload->>'project_type' IN (
                    'Web','Mobile','Both','Unspecified'
                )
                THEN payload->>'project_type'
                ELSE 'Unspecified'
            END,

            tech_values,
            NULL,
            NULL,
            nullif(location_value,''),
            budget_value,
            currency_value,
            posted_value,
            deadline_value,
            canonical_url,
            nullif(category_value,''),
            NULL,
            false
        )

        ON CONFLICT (original_url) DO NOTHING
        RETURNING id INTO canonical_id;

        IF canonical_id IS NULL THEN
            SELECT id INTO canonical_id
            FROM public.projects
            WHERE original_url = canonical_url;
        END IF;

        IF canonical_id IS NULL THEN
            RAISE EXCEPTION 'promotion_canonical_write_failed';
        END IF;

    END IF;

    -- Reuse existing atomic association, intake and audit service.

    SELECT *
    INTO association_row
    FROM public.link_manual_opportunity_intake(
        p_organization_id,
        p_actor_id,
        p_intake_id,
        canonical_id,
        key_value
    );

    IF association_row.id IS NULL
       OR association_row.organization_id
            IS DISTINCT FROM p_organization_id
       OR association_row.canonical_project_id
            IS DISTINCT FROM canonical_id
    THEN
        RAISE EXCEPTION 'promotion_link_postcondition_failed';
    END IF;

    RETURN association_row;

END;
$function$;

REVOKE ALL ON FUNCTION
public.promote_automated_truelancer_intake(uuid,uuid,uuid,text)
FROM PUBLIC, anon, authenticated, service_role;

GRANT EXECUTE ON FUNCTION
public.promote_automated_truelancer_intake(uuid,uuid,uuid,text)
TO service_role;

DO $postflight$
DECLARE
    f oid := to_regprocedure(
        'public.promote_automated_truelancer_intake(uuid,uuid,uuid,text)'
    );
BEGIN

    IF f IS NULL
       OR NOT (
           SELECT prosecdef
              AND 'search_path=""' = ANY(proconfig)
           FROM pg_proc
           WHERE oid = f
       )
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE')
    THEN
        RAISE EXCEPTION 'promotion_rpc_security_postcondition_failed';
    END IF;

END;
$postflight$;

COMMIT;
