-- Migration 38 candidate: safe multi-Admin replay of automated Truelancer discovery.
-- Existing rows, prior attribution, tenant scope and manual mutation rules are preserved.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $patch1$
DECLARE
    f oid := to_regprocedure('public.submit_manual_opportunity_intake(uuid,uuid,text,text,jsonb)');
    source_text text;
    ddl text;
    owner_before oid;
    acl_before aclitem[];
    settings_before text[];
    old_hash text := 'ebf25bcd59f39d0114fb8415e0da5aa490918ca7d74973c80447c26b9f404bb3';
    new_hash text := '0eaf22a47b427c5c7a8ec5281de9e235e968013b26f1e56f637e399d7dbed79a';
    new_body text := $body1$
DECLARE result_row public.manual_opportunity_intakes;
        raw_url text;
        saved_raw_url text;
        canonical_url text;
        saved_canonical_url text;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.organizations o
        JOIN public.organization_memberships m ON m.organization_id = o.id
        WHERE o.id = p_organization_id AND o.status = 'active'
          AND m.user_id = p_actor_id AND m.status = 'active'
          AND m.role IN ('admin', 'employee', 'team_manager')
    ) THEN RAISE EXCEPTION 'active_membership_required' USING ERRCODE = '42501'; END IF;
    INSERT INTO public.manual_opportunity_intakes
        (organization_id, submitted_by, idempotency_key, expires_at, canonical_url_hash, payload)
    VALUES (p_organization_id, p_actor_id, p_idempotency_key,
            pg_catalog.now() + interval '90 days', p_canonical_url_hash, p_payload)
    ON CONFLICT (organization_id, idempotency_key) DO NOTHING;
    SELECT * INTO result_row FROM public.manual_opportunity_intakes
     WHERE organization_id = p_organization_id AND idempotency_key = p_idempotency_key;
    IF NOT FOUND THEN RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505'; END IF;

    -- Same-organization, automatic Truelancer replays only. Manual keys stay actor-bound.
    IF result_row.submitted_by IS DISTINCT FROM p_actor_id THEN
        PERFORM 1 FROM public.organizations o
        JOIN public.organization_memberships m ON m.organization_id = o.id
        WHERE o.id = p_organization_id AND o.status = 'active'
          AND m.user_id = p_actor_id AND m.status = 'active' AND m.role = 'admin'
        FOR SHARE OF o,m;
        IF NOT FOUND
           OR p_payload->>'source_key' IS DISTINCT FROM 'truelancer'
           OR p_payload->>'discovery_mode' IS DISTINCT FROM 'automated'
           OR p_payload->>'discovery_provider' IS DISTINCT FROM 'scraperapi'
           OR result_row.payload->>'source_key' IS DISTINCT FROM 'truelancer'
           OR result_row.payload->>'discovery_mode' IS DISTINCT FROM 'automated'
           OR result_row.payload->>'discovery_provider' IS DISTINCT FROM 'scraperapi'
           OR result_row.status NOT IN ('pending_review','linked')
           OR (result_row.status = 'pending_review' AND result_row.expires_at <= pg_catalog.now())
        THEN RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505'; END IF;
        raw_url := btrim(p_payload->>'original_url');
        saved_raw_url := btrim(result_row.payload->>'original_url');
        IF raw_url IS NULL OR saved_raw_url IS NULL
           OR position(chr(92) in raw_url) > 0 OR position(chr(92) in saved_raw_url) > 0
           OR raw_url ~ '[@[:cntrl:]]' OR saved_raw_url ~ '[@[:cntrl:]]'
           OR raw_url !~* '^https://(www\.)?truelancer\.com(:443)?/freelance-project/[^/?#[:space:]]+/?(\?[^#[:space:]]*)?$'
           OR saved_raw_url !~* '^https://(www\.)?truelancer\.com(:443)?/freelance-project/[^/?#[:space:]]+/?(\?[^#[:space:]]*)?$'
        THEN RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505'; END IF;
        canonical_url := lower(regexp_replace(regexp_replace(split_part(raw_url,'?',1),
            '^https://(www\.)?truelancer\.com(:443)?','https://truelancer.com','i'),'/+$',''));
        saved_canonical_url := lower(regexp_replace(regexp_replace(split_part(saved_raw_url,'?',1),
            '^https://(www\.)?truelancer\.com(:443)?','https://truelancer.com','i'),'/+$',''));
        IF canonical_url IS DISTINCT FROM saved_canonical_url
           OR p_canonical_url_hash IS DISTINCT FROM result_row.canonical_url_hash
           OR p_canonical_url_hash IS DISTINCT FROM encode(sha256(convert_to(canonical_url,'UTF8')),'hex')
           OR p_idempotency_key IS DISTINCT FROM encode(sha256(convert_to(
                p_organization_id::text || chr(10) || 'truelancer' || chr(10) || canonical_url,'UTF8')),'hex')
           OR NOT EXISTS (SELECT 1 FROM public.manual_opportunity_audit_events e
               WHERE e.organization_id = p_organization_id AND e.manual_intake_id = result_row.id
                 AND e.actor_id = result_row.submitted_by AND e.action = 'submitted'
                 AND e.idempotency_key = 'submitted:' || p_idempotency_key)
        THEN RAISE EXCEPTION 'idempotency_key_conflict' USING ERRCODE = '23505'; END IF;
        -- No mutation or new submitted event on a cross-Admin replay.
        RETURN result_row;
    END IF;
    INSERT INTO public.manual_opportunity_audit_events
        (organization_id, manual_intake_id, actor_id, action, idempotency_key)
    VALUES (p_organization_id, result_row.id, p_actor_id, 'submitted',
            'submitted:' || p_idempotency_key)
    ON CONFLICT DO NOTHING;
    RETURN result_row;
END;
$body1$;
BEGIN
    IF f IS NULL OR NOT (SELECT prosecdef FROM pg_proc WHERE oid=f)
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE') THEN
        RAISE EXCEPTION 'migration38_security_or_schema_mismatch_1';
    END IF;
    SELECT prosrc, proowner, proacl, proconfig INTO source_text, owner_before, acl_before, settings_before
        FROM pg_proc WHERE oid=f;
    IF source_text = new_body THEN RETURN; END IF;
    IF encode(sha256(convert_to(source_text,'UTF8')),'hex') <> old_hash THEN
        RAISE EXCEPTION 'migration38_unexpected_function_body_1';
    END IF;
    ddl := pg_get_functiondef(f);
    IF position(source_text in ddl) = 0 THEN RAISE EXCEPTION 'migration38_source_not_found_1'; END IF;
    EXECUTE replace(ddl,source_text,new_body);
    IF NOT EXISTS (SELECT 1 FROM pg_proc
        WHERE oid=f AND prosecdef AND proowner=owner_before
          AND proacl IS NOT DISTINCT FROM acl_before AND proconfig IS NOT DISTINCT FROM settings_before
          AND prosrc = new_body)
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE') THEN
        RAISE EXCEPTION 'migration38_postcondition_failed_1';
    END IF;
END;
$patch1$;

DO $patch2$
DECLARE
    f oid := to_regprocedure('public.promote_automated_truelancer_intake(uuid,uuid,uuid,text)');
    source_text text;
    ddl text;
    owner_before oid;
    acl_before aclitem[];
    settings_before text[];
    old_hash text := '84684a4580c0b576714f9aea24682a1db50e700702ce8e80db3e3d6d5013703f';
    new_hash text := '7af351aa197d493ea03e76b1e7a4e2286d3b0adfa3dc2ec356c086f03f274e5c';
    new_body text := $body2$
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
              OR (a.actor_id <> p_actor_id AND NOT (
                  key_value = 'automatic-initial-promotion:' || p_intake_id::text
                  AND intake_row.status = 'linked'
                  AND intake_row.linked_canonical_project_id IS NOT NULL
                  AND a.canonical_project_id IS NOT DISTINCT FROM intake_row.linked_canonical_project_id
              ))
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
$body2$;
BEGIN
    IF f IS NULL OR NOT (SELECT prosecdef FROM pg_proc WHERE oid=f)
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE') THEN
        RAISE EXCEPTION 'migration38_security_or_schema_mismatch_2';
    END IF;
    SELECT prosrc, proowner, proacl, proconfig INTO source_text, owner_before, acl_before, settings_before
        FROM pg_proc WHERE oid=f;
    IF source_text = new_body THEN RETURN; END IF;
    IF encode(sha256(convert_to(source_text,'UTF8')),'hex') <> old_hash THEN
        RAISE EXCEPTION 'migration38_unexpected_function_body_2';
    END IF;
    ddl := pg_get_functiondef(f);
    IF position(source_text in ddl) = 0 THEN RAISE EXCEPTION 'migration38_source_not_found_2'; END IF;
    EXECUTE replace(ddl,source_text,new_body);
    IF NOT EXISTS (SELECT 1 FROM pg_proc
        WHERE oid=f AND prosecdef AND proowner=owner_before
          AND proacl IS NOT DISTINCT FROM acl_before AND proconfig IS NOT DISTINCT FROM settings_before
          AND prosrc = new_body)
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE') THEN
        RAISE EXCEPTION 'migration38_postcondition_failed_2';
    END IF;
END;
$patch2$;

DO $patch3$
DECLARE
    f oid := to_regprocedure('public.record_initial_opportunity_evaluation(uuid,uuid,uuid,integer,text,numeric,jsonb,text)');
    source_text text;
    ddl text;
    owner_before oid;
    acl_before aclitem[];
    settings_before text[];
    old_hash text := 'd1b0dc79074d94cd3067bf4bc7c2088eea0bf8db604c44b8b2af24287f05e7f7';
    new_hash text := 'e661f23744f5e83359ddefdb87d3d6837c4559bf86522055393a7410fdbffc89';
    new_body text := $body3$
DECLARE
    current_row public.organization_opportunity_associations;
    saved_row public.organization_opportunity_associations;
BEGIN
    PERFORM 1
    FROM public.organizations o
    JOIN public.organization_memberships m
        ON m.organization_id = o.id
    WHERE o.id = p_organization_id
      AND o.status = 'active'
      AND m.user_id = p_actor_id
      AND m.status = 'active'
      AND m.role = 'admin'
    FOR SHARE OF o, m;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'active_admin_required'
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO current_row
    FROM public.organization_opportunity_associations
    WHERE id = p_association_id
      AND organization_id = p_organization_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'association_not_found'
            USING ERRCODE = 'P0002';
    END IF;

    -- A deterministic initial discovery replay may return the current saved result
    -- for another active Admin. All non-automatic keys keep the strict checks below.
    IF p_expected_config_version > 0
       AND p_idempotency_key = encode(sha256(convert_to(
           'automatic-initial-qualification-v1' || chr(10) || p_organization_id::text
           || chr(10) || p_association_id::text || chr(10) || p_expected_config_version::text,
           'UTF8')),'hex')
       AND EXISTS (SELECT 1 FROM public.opportunity_qualification_history h
           WHERE h.organization_id = p_organization_id AND h.association_id = p_association_id
             AND h.idempotency_key = p_idempotency_key
             AND coalesce(h.after_state #>> '{evaluation,qualification,config_version}',
                          h.after_state->>'qualification_config_version') = p_expected_config_version::text
             AND h.after_state ? 'evaluation')
    THEN
        RETURN jsonb_build_object(
            'organization_id', p_organization_id, 'association_id', p_association_id,
            'evaluation_applied', false, 'qualification_status', current_row.qualifying_status,
            'eligibility_status', current_row.eligibility_status
        );
    END IF;

    -- If this key was already used, delegate to migration 15's payload-bound
    -- idempotency check before treating the row as an existing evaluation.
    -- This makes an exact retry safe while rejecting a reused key with a
    -- changed actor, association, config version, score, or decision.
    IF EXISTS (
        SELECT 1
        FROM public.opportunity_qualification_history h
        WHERE h.organization_id = p_organization_id
          AND h.idempotency_key = p_idempotency_key
    ) THEN
        SELECT * INTO saved_row
        FROM public.record_opportunity_evaluation(
            p_organization_id,
            p_actor_id,
            p_association_id,
            p_expected_config_version,
            p_eligibility_status,
            p_score,
            p_decision,
            p_idempotency_key
        );

        RETURN jsonb_build_object(
            'organization_id', p_organization_id,
            'association_id', p_association_id,
            'evaluation_applied', false,
            'qualification_status', saved_row.qualifying_status,
            'eligibility_status', saved_row.eligibility_status
        );
    END IF;

    IF current_row.qualification_config_version IS NOT NULL
       OR current_row.qualification_score IS NOT NULL
       OR current_row.eligibility_status IS DISTINCT FROM 'pending'
       OR current_row.qualifying_status IS DISTINCT FROM 'pending'
       OR EXISTS (
           SELECT 1
           FROM public.opportunity_qualification_history h
           WHERE h.organization_id = p_organization_id
             AND h.association_id = p_association_id
       )
    THEN
        RETURN jsonb_build_object(
            'organization_id', p_organization_id,
            'association_id', p_association_id,
            'evaluation_applied', false,
            'qualification_status', current_row.qualifying_status,
            'eligibility_status', current_row.eligibility_status
        );
    END IF;

    SELECT * INTO saved_row
    FROM public.record_opportunity_evaluation(
        p_organization_id,
        p_actor_id,
        p_association_id,
        p_expected_config_version,
        p_eligibility_status,
        p_score,
        p_decision,
        p_idempotency_key
    );

    RETURN jsonb_build_object(
        'organization_id', p_organization_id,
        'association_id', p_association_id,
        'evaluation_applied', true,
        'qualification_status', saved_row.qualifying_status,
        'eligibility_status', saved_row.eligibility_status
    );
END;
$body3$;
BEGIN
    IF f IS NULL OR NOT (SELECT prosecdef FROM pg_proc WHERE oid=f)
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE') THEN
        RAISE EXCEPTION 'migration38_security_or_schema_mismatch_3';
    END IF;
    SELECT prosrc, proowner, proacl, proconfig INTO source_text, owner_before, acl_before, settings_before
        FROM pg_proc WHERE oid=f;
    IF source_text = new_body THEN RETURN; END IF;
    IF encode(sha256(convert_to(source_text,'UTF8')),'hex') <> old_hash THEN
        RAISE EXCEPTION 'migration38_unexpected_function_body_3';
    END IF;
    ddl := pg_get_functiondef(f);
    IF position(source_text in ddl) = 0 THEN RAISE EXCEPTION 'migration38_source_not_found_3'; END IF;
    EXECUTE replace(ddl,source_text,new_body);
    IF NOT EXISTS (SELECT 1 FROM pg_proc
        WHERE oid=f AND prosecdef AND proowner=owner_before
          AND proacl IS NOT DISTINCT FROM acl_before AND proconfig IS NOT DISTINCT FROM settings_before
          AND prosrc = new_body)
       OR has_function_privilege('anon',f,'EXECUTE')
       OR has_function_privilege('authenticated',f,'EXECUTE')
       OR NOT has_function_privilege('service_role',f,'EXECUTE') THEN
        RAISE EXCEPTION 'migration38_postcondition_failed_3';
    END IF;
END;
$patch3$;

COMMIT;
