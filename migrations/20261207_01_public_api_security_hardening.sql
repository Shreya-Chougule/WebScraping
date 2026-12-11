-- ScrapeScout public API security hardening — owner-review migration.
--
-- REVIEW STATUS: prepared from the private 1,570-row PostgreSQL 17.11 catalog
-- export supplied on 2026-12-07. NOT EXECUTED. Refresh the catalog immediately
-- before owner-approved execution. This file is deliberately not referenced by
-- an automatic migration runner and does not establish project migration history.
--
-- Scope is limited to the six catalog-verified public application tables and
-- the single public.rls_auto_enable() event-trigger helper. No Auth, Storage,
-- Realtime, Vault, extensions, non-public objects, records, memberships, or
-- existing migrations are changed. PostgREST exposed schemas were not verified.
--
-- The two owners with schema-specific public default ACLs in the export are
-- postgres and supabase_admin. This migration does not change global defaults.
-- PostgreSQL's implicit PUBLIC EXECUTE default for new functions is isolated in
-- 20261207_02_global_function_default_public_execute.sql because it changes
-- future function creation in every schema. Until that separate migration is
-- approved, each new function migration must explicitly revoke PUBLIC EXECUTE.
--
-- Apply only as a reviewed, manually approved database-owner operation. Run the
-- whole file as one transaction. If any pre/postcondition fails, the transaction
-- aborts and all changes roll back. Do not run the older migrations 01–06 as a
-- substitute; their history is not established by this catalog.
--
-- Recovery: before execution, take the normal provider-approved backup and
-- retain a private preflight/export of ACL/default-ACL metadata. Do not restore
-- the old broad anon/authenticated/service_role grants as a rollback. If a
-- required backend permission is found missing, stop and issue a narrow,
-- separately reviewed GRANT. The old public.rls_auto_enable() EXECUTE grant may
-- be restored only after proving a legitimate direct caller; its event-trigger
-- binding remains intact and does not require ordinary SQL EXECUTE permission.

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $preflight$
DECLARE
    actual_relations text[];
    expected_relations constant text[] := ARRAY[
        'duplicate_records', 'keywords', 'projects', 'scraping_runs', 'sources', 'users'
    ];
    public_default_owners text[];
BEGIN
    IF current_setting('server_version_num')::integer / 10000 <> 17 THEN
        RAISE EXCEPTION 'Expected PostgreSQL 17; refresh and review this migration for the target version';
    END IF;

    IF to_regrole('anon') IS NULL OR to_regrole('authenticated') IS NULL
       OR to_regrole('service_role') IS NULL THEN
        RAISE EXCEPTION 'Required Supabase API roles are missing; stop for owner review';
    END IF;

    SELECT array_agg(c.relname::text ORDER BY c.relname)
      INTO actual_relations
      FROM pg_class AS c
      JOIN pg_namespace AS n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public'
       AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S');

    IF actual_relations IS DISTINCT FROM expected_relations THEN
        RAISE EXCEPTION 'Public relation inventory changed; refresh and review before execution';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM pg_class AS c
          JOIN pg_namespace AS n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relname = ANY(expected_relations)
           AND (c.relkind <> 'r' OR c.relowner <> 'postgres'::regrole)
    ) THEN
        RAISE EXCEPTION 'Expected public application tables or owners changed';
    END IF;

    IF (SELECT count(*) FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'S') <> 0 THEN
        RAISE EXCEPTION 'A public sequence appeared; review its ownership and consumers';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM pg_class AS c
          JOIN pg_namespace AS n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relname <> 'projects'
           AND c.relname = ANY(expected_relations)
           AND NOT c.relrowsecurity
    ) THEN
        RAISE EXCEPTION 'RLS state differs from the supplied catalog; refresh and review';
    END IF;

    IF EXISTS (
        SELECT 1
          FROM pg_policy AS p
          JOIN pg_class AS c ON c.oid = p.polrelid
          JOIN pg_namespace AS n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relname = ANY(expected_relations)
    ) THEN
        RAISE EXCEPTION 'A public application-table policy appeared; review before execution';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'hashed_password' AND a.attnotnull AND NOT a.attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute AS a
        JOIN pg_attrdef AS d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = 'public.users'::regclass
          AND a.attname = 'id' AND NOT a.attisdropped
    ) OR EXISTS (
        SELECT 1 FROM pg_constraint AS con
        WHERE con.conrelid = 'public.users'::regclass
          AND con.contype = 'f' AND con.confrelid = to_regclass('auth.users')
    ) THEN
        RAISE EXCEPTION 'public.users identity/password shape changed; this migration must not reconcile profiles';
    END IF;

    IF (SELECT count(*) FROM pg_constraint
        WHERE conrelid = 'public.projects'::regclass
          AND conname IN ('fk_projects_source', 'projects_source_id_fkey')) <> 2
       OR NOT EXISTS (
           SELECT 1 FROM pg_constraint
           WHERE conrelid = 'public.projects'::regclass
             AND contype = 'u' AND conkey = ARRAY[
                 (SELECT attnum FROM pg_attribute
                   WHERE attrelid = 'public.projects'::regclass
                     AND attname = 'original_url' AND NOT attisdropped)
             ]::smallint[]
       ) THEN
        RAISE EXCEPTION 'projects source or original_url constraints changed; refresh and review';
    END IF;

    IF (SELECT count(*) FROM pg_proc AS p
        JOIN pg_namespace AS n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public') <> 1
       OR to_regprocedure('public.rls_auto_enable()') IS NULL
       OR NOT EXISTS (
           SELECT 1 FROM pg_event_trigger AS et
           WHERE et.evtname = 'ensure_rls'
             AND et.evtfoid = to_regprocedure('public.rls_auto_enable()')
       ) THEN
        RAISE EXCEPTION 'Public function/event-trigger inventory changed; review direct EXECUTE handling';
    END IF;

    SELECT array_agg(DISTINCT r.rolname ORDER BY r.rolname)
      INTO public_default_owners
      FROM pg_default_acl AS d
      JOIN pg_namespace AS n ON n.oid = d.defaclnamespace
      JOIN pg_roles AS r ON r.oid = d.defaclrole
     WHERE n.nspname = 'public';

    IF public_default_owners IS DISTINCT FROM ARRAY['postgres', 'supabase_admin']::text[] THEN
        RAISE EXCEPTION 'Public default-ACL owners changed; refresh and review all owners';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_default_acl AS d
        WHERE d.defaclnamespace = 0
          AND d.defaclrole IN ('postgres'::regrole, 'supabase_admin'::regrole)
    ) THEN
        RAISE EXCEPTION 'Explicit global default ACLs now exist; review separately before execution';
    END IF;

    IF NOT (SELECT rolbypassrls FROM pg_roles WHERE rolname = 'service_role') THEN
        RAISE EXCEPTION 'service_role no longer bypasses RLS; review backend access behavior';
    END IF;
END;
$preflight$;

-- Existing shared application tables are accessible only through FastAPI.
-- RLS is enabled on all six; there are intentionally no direct-client policies.
ALTER TABLE public.duplicate_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.keywords ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scraping_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;

-- Restrictive false policies are defense in depth if a future table grant is
-- accidentally added. They do not replace ACL revocation, and service_role
-- bypasses them by design.
CREATE POLICY scrapescout_deny_direct_api ON public.duplicate_records
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.keywords
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.projects
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.scraping_runs
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.sources
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.users
    AS RESTRICTIVE FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

REVOKE ALL PRIVILEGES ON TABLE
    public.duplicate_records, public.keywords, public.projects,
    public.scraping_runs, public.sources, public.users
FROM PUBLIC, anon, authenticated, service_role;

-- Table-level REVOKE does not clear independently granted column ACLs.
-- Reset column-level privileges for the same principals using catalog-derived
-- identifiers, and do not touch any column grant to an unreviewed role.
DO $column_acl_reset$
DECLARE
    col record;
BEGIN
    FOR col IN
        SELECT n.nspname, c.relname, a.attname
          FROM pg_attribute AS a
          JOIN pg_class AS c ON c.oid = a.attrelid
          JOIN pg_namespace AS n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relname IN ('duplicate_records', 'keywords', 'projects',
                             'scraping_runs', 'sources', 'users')
           AND a.attnum > 0 AND NOT a.attisdropped
           AND a.attacl IS NOT NULL
           AND EXISTS (
               SELECT 1 FROM aclexplode(a.attacl) AS x
               WHERE x.grantee = 0
                  OR x.grantee IN ('anon'::regrole, 'authenticated'::regrole,
                                   'service_role'::regrole)
           )
    LOOP
        EXECUTE format(
            'REVOKE ALL PRIVILEGES (%I) ON TABLE %I.%I FROM PUBLIC, anon, authenticated, service_role',
            col.attname, col.nspname, col.relname
        );
    END LOOP;
END;
$column_acl_reset$;

-- Backend source review establishes a narrower table-by-table service_role
-- matrix. No app-table trigger was present in the supplied catalog, and no
-- backend code directly accesses duplicate_records. RLS does not isolate this
-- service role, so routes remain unavailable until organization scoping exists.
-- No table receives TRUNCATE, REFERENCES, TRIGGER, or MAINTAIN.
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.projects, public.keywords
TO service_role;
GRANT SELECT, INSERT, UPDATE ON TABLE public.scraping_runs, public.sources
TO service_role;
GRANT SELECT, INSERT ON TABLE public.users TO service_role;

-- This helper is bound to the ensure_rls event trigger. Revoking ordinary SQL
-- EXECUTE blocks direct RPC exposure; PostgreSQL event-trigger dispatch remains
-- attached and is not authorized by an ordinary EXECUTE ACL.
REVOKE ALL PRIVILEGES ON FUNCTION public.rls_auto_enable()
FROM PUBLIC, anon, authenticated, service_role;

-- Public-schema future objects must receive no implicit Data API or broad
-- service-role grants. Feature migrations must grant exact required access.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL PRIVILEGES ON TABLES FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL PRIVILEGES ON SEQUENCES FROM PUBLIC, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    REVOKE ALL PRIVILEGES ON FUNCTIONS FROM PUBLIC, anon, authenticated, service_role;

-- supabase_admin is an internal Supabase role and its defaults are not
-- alterable by the project postgres role. They only affect objects that this
-- managed role creates in public. Keep this migration scoped to application
-- objects created by postgres, and fail closed if any managed-role-owned
-- object appears in public. Supabase extensions must remain in extensions or
-- their required schema, not public.
DO $supabase_admin_public_owner_guard$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM pg_class AS c
          JOIN pg_namespace AS n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relowner = 'supabase_admin'::regrole
           AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
    ) OR EXISTS (
        SELECT 1
          FROM pg_proc AS p
          JOIN pg_namespace AS n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public'
           AND p.proowner = 'supabase_admin'::regrole
    ) THEN
        RAISE EXCEPTION
            'supabase_admin owns objects in public; move or review those managed objects before hardening this application schema';
    END IF;
END;
$supabase_admin_public_owner_guard$;

-- Fail the transaction if effective ACLs (including PUBLIC and inherited roles)
-- do not match the intended post-state. No role memberships are changed here.
DO $postflight$
DECLARE
    rel record;
    col record;
    role_name text;
    privilege_name text;
    expected_privilege boolean;
    fn_oid oid := to_regprocedure('public.rls_auto_enable()');
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relname <> 'projects'
          AND c.relrowsecurity = false
          AND c.relname IN ('duplicate_records', 'keywords', 'projects',
                            'scraping_runs', 'sources', 'users')
    ) THEN
        RAISE EXCEPTION 'RLS is not enabled on every protected application table';
    END IF;

    IF EXISTS (
        SELECT expected.relname
          FROM unnest(ARRAY['duplicate_records', 'keywords', 'projects',
                            'scraping_runs', 'sources', 'users']::text[]) AS expected(relname)
          LEFT JOIN pg_class AS c ON c.relnamespace = 'public'::regnamespace
                                 AND c.relname = expected.relname
          LEFT JOIN pg_policy AS p ON p.polrelid = c.oid
                                  AND p.polname = 'scrapescout_deny_direct_api'
         WHERE p.oid IS NULL OR p.polpermissive
            OR p.polcmd <> '*'
            OR pg_get_expr(p.polqual, p.polrelid) IS DISTINCT FROM 'false'
            OR pg_get_expr(p.polwithcheck, p.polrelid) IS DISTINCT FROM 'false'
            OR NOT ('anon'::regrole::oid = ANY(p.polroles))
            OR NOT ('authenticated'::regrole::oid = ANY(p.polroles))
    ) THEN
        RAISE EXCEPTION 'A restrictive deny-all policy is missing or misconfigured';
    END IF;

    FOR rel IN
        SELECT c.oid, c.relname FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname IN ('duplicate_records', 'keywords', 'projects',
                            'scraping_runs', 'sources', 'users')
    LOOP
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            FOREACH privilege_name IN ARRAY ARRAY[
                'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                'REFERENCES', 'TRIGGER', 'MAINTAIN'
            ] LOOP
                IF has_table_privilege(role_name, rel.oid, privilege_name) THEN
                    RAISE EXCEPTION 'Unintended effective table privilege remains for role %', role_name;
                END IF;
            END LOOP;
        END LOOP;

        FOREACH privilege_name IN ARRAY ARRAY[
            'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
            'REFERENCES', 'TRIGGER', 'MAINTAIN'
        ] LOOP
            expected_privilege := CASE rel.relname
                WHEN 'projects' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE', 'DELETE')
                WHEN 'keywords' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE', 'DELETE')
                WHEN 'sources' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE')
                WHEN 'scraping_runs' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE')
                WHEN 'users' THEN privilege_name IN ('SELECT', 'INSERT')
                ELSE false
            END;
            IF has_table_privilege('service_role', rel.oid, privilege_name)
               IS DISTINCT FROM expected_privilege THEN
                RAISE EXCEPTION 'service_role table privilege matrix mismatch on public.%', rel.relname;
            END IF;
        END LOOP;
    END LOOP;

    FOR col IN
        SELECT c.oid AS relid, a.attnum
          FROM pg_attribute AS a
          JOIN pg_class AS c ON c.oid = a.attrelid
          JOIN pg_namespace AS n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relname IN ('duplicate_records', 'keywords', 'projects',
                             'scraping_runs', 'sources', 'users')
           AND a.attnum > 0 AND NOT a.attisdropped
    LOOP
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            FOREACH privilege_name IN ARRAY ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES'] LOOP
                IF has_column_privilege(role_name, col.relid, col.attnum, privilege_name) THEN
                    RAISE EXCEPTION 'Unintended effective column privilege remains for role %', role_name;
                END IF;
            END LOOP;
        END LOOP;
        FOREACH privilege_name IN ARRAY ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES'] LOOP
            SELECT CASE c.relname
                WHEN 'projects' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE')
                WHEN 'keywords' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE')
                WHEN 'sources' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE')
                WHEN 'scraping_runs' THEN privilege_name IN ('SELECT', 'INSERT', 'UPDATE')
                WHEN 'users' THEN privilege_name IN ('SELECT', 'INSERT')
                ELSE false
            END
              INTO expected_privilege
              FROM pg_class AS c WHERE c.oid = col.relid;
            IF has_column_privilege('service_role', col.relid, col.attnum, privilege_name)
               IS DISTINCT FROM expected_privilege THEN
                RAISE EXCEPTION 'service_role column privilege matrix mismatch';
            END IF;
        END LOOP;
    END LOOP;

    IF has_function_privilege('anon', fn_oid, 'EXECUTE')
       OR has_function_privilege('authenticated', fn_oid, 'EXECUTE')
       OR has_function_privilege('service_role', fn_oid, 'EXECUTE') THEN
        RAISE EXCEPTION 'Unintended effective EXECUTE remains on public.rls_auto_enable()';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_default_acl AS d
        JOIN pg_namespace AS n ON n.oid = d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) AS x
        WHERE n.nspname = 'public'
          AND d.defaclrole <> 'supabase_admin'::regrole
          AND x.grantee IN (0, 'anon'::regrole, 'authenticated'::regrole,
                            'service_role'::regrole)
    ) THEN
        RAISE EXCEPTION 'Public-schema default ACL still grants to a restricted principal';
    END IF;

END;
$postflight$;

COMMIT;
