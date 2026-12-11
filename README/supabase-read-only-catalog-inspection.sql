-- ScrapeScout metadata-only Supabase catalog inspection.
-- Review-only utility. It reads PostgreSQL catalogs and selected Supabase
-- configuration metadata; it never reads application rows or Storage objects.
-- Do not append remediation SQL. Before running, verify the selected Supabase
-- project and use the read-only execution instructions in the task handoff.
-- Single-quoted and dollar-quoted SQL string literals are redacted from returned
-- expressions. Identifiers, numeric constants, policy structure, search_path,
-- bucket configuration, and migration version/timestamp metadata remain visible;
-- these infrastructure/security details can still be sensitive. Treat exports
-- as private and review them before sharing. Function bodies and foreign-server
-- options are never returned.

BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '60s';

WITH RECURSIVE
targets(role_name) AS (
    VALUES ('anon'::text), ('authenticated'::text), ('service_role'::text)
),
recognized_migration_ledgers(schema_name, table_name, ledger_kind) AS (
    VALUES
        ('auth'::text, 'schema_migrations'::text, 'Supabase Auth system ledger'::text),
        ('realtime'::text, 'schema_migrations'::text, 'Supabase Realtime system ledger'::text),
        ('storage'::text, 'migrations'::text, 'Supabase Storage system ledger'::text),
        ('supabase_migrations'::text, 'schema_migrations'::text, 'Supabase CLI project ledger'::text),
        ('public'::text, 'schema_migrations'::text, 'possible ScrapeScout project ledger'::text)
),
target_roles AS (
    SELECT t.role_name, r.oid, r.rolsuper, r.rolinherit, r.rolbypassrls,
           r.rolcanlogin, r.rolreplication
    FROM targets AS t
    LEFT JOIN pg_roles AS r ON r.rolname = t.role_name
),
role_paths(target_oid, granted_oid, depth, oid_path, name_path) AS (
    SELECT r.oid, r.oid, 0, ARRAY[r.oid], ARRAY[r.rolname::text]
    FROM pg_roles AS r
    WHERE r.rolname IN ('anon', 'authenticated', 'service_role')
    UNION ALL
    SELECT p.target_oid, m.roleid, p.depth + 1,
           p.oid_path || m.roleid,
           p.name_path || granted.rolname::text
    FROM role_paths AS p
    JOIN pg_auth_members AS m ON m.member = p.granted_oid
    JOIN pg_roles AS granted ON granted.oid = m.roleid
    WHERE NOT m.roleid = ANY(p.oid_path)
),
relation_catalog AS (
    SELECT c.oid, n.nspname, c.relname, c.relkind, c.relowner,
           c.relrowsecurity, c.relforcerowsecurity, c.relpersistence,
           c.relispartition, c.reltablespace, c.relacl, c.reloptions
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
),
report AS (
    SELECT 'server'::text AS section, 'version'::text AS object_name,
           jsonb_build_object(
               'server_version', current_setting('server_version'),
               'server_version_num', current_setting('server_version_num'),
               'current_database', current_database(),
               'current_role', current_user,
               'transaction_read_only', current_setting('transaction_read_only'),
               'postgrest_exposed_schemas', current_setting('pgrst.db_schemas', true),
               'postgrest_extra_search_path', current_setting('pgrst.db_extra_search_path', true),
               'postgrest_visibility_note', 'NULL means this SQL session does not expose the setting; verify API exposure in Supabase settings'
           ) AS details

    UNION ALL
    SELECT 'schemas', n.nspname,
           jsonb_build_object(
               'owner', pg_get_userbyid(n.nspowner),
               'usage', to_jsonb(roles.role_privileges),
               'create', roles.schema_create
           )
    FROM pg_namespace AS n
    CROSS JOIN LATERAL (
        SELECT jsonb_object_agg(t.role_name, has_schema_privilege(t.role_name, n.oid, 'USAGE')) AS role_privileges,
               jsonb_object_agg(t.role_name, has_schema_privilege(t.role_name, n.oid, 'CREATE')) AS schema_create
        FROM targets AS t
        JOIN pg_roles AS r ON r.rolname = t.role_name
    ) AS roles
    WHERE n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'

    UNION ALL
    SELECT 'database_privileges', current_database(),
           jsonb_build_object(
               'direct_database_acl', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'grantor', pg_get_userbyid(x.grantor),
                       'grantee', CASE WHEN x.grantee = 0 THEN 'PUBLIC'
                                       ELSE pg_get_userbyid(x.grantee) END,
                       'privilege', x.privilege_type,
                       'grantable', x.is_grantable
                   ) ORDER BY x.grantee, x.privilege_type)
                   FROM aclexplode(COALESCE(db.datacl, acldefault('d', db.datdba))) AS x
               ), '[]'::jsonb),
               'effective_privileges', COALESCE((
                   SELECT jsonb_object_agg(t.role_name, p.privileges)
                   FROM target_roles AS t
                   CROSS JOIN LATERAL (
                       SELECT jsonb_object_agg(privilege_name,
                           has_database_privilege(t.role_name, db.oid, privilege_name)) AS privileges
                       FROM (VALUES ('CONNECT'), ('CREATE'), ('TEMP')) AS v(privilege_name)
                   ) AS p
                   WHERE t.oid IS NOT NULL
               ), '{}'::jsonb)
           )
    FROM pg_database AS db
    WHERE db.datname = current_database()

    UNION ALL
    SELECT 'relations', format('%I.%I', rc.nspname, rc.relname),
           jsonb_build_object(
               'kind', CASE rc.relkind
                   WHEN 'r' THEN 'table' WHEN 'p' THEN 'partitioned_table'
                   WHEN 'v' THEN 'view' WHEN 'm' THEN 'materialized_view'
                   WHEN 'f' THEN 'foreign_table' WHEN 'S' THEN 'sequence'
                   ELSE rc.relkind::text END,
               'owner', pg_get_userbyid(rc.relowner),
               'rls_enabled', rc.relrowsecurity,
               'rls_forced', rc.relforcerowsecurity,
               'persistence', rc.relpersistence,
               'is_partition', rc.relispartition,
               'view_security_invoker', CASE WHEN rc.relkind = 'v' THEN COALESCE((
                    SELECT split_part(relopt.setting, '=', 2)::boolean
                    FROM unnest(COALESCE(rc.reloptions, ARRAY[]::text[])) AS relopt(setting)
                    WHERE relopt.setting LIKE 'security_invoker=%'
                    LIMIT 1
                ), false) ELSE NULL END,
                'view_security_barrier', CASE WHEN rc.relkind = 'v' THEN COALESCE((
                    SELECT split_part(relopt.setting, '=', 2)::boolean
                    FROM unnest(COALESCE(rc.reloptions, ARRAY[]::text[])) AS relopt(setting)
                    WHERE relopt.setting LIKE 'security_barrier=%'
                    LIMIT 1
                ), false) ELSE NULL END,
               'tablespace', CASE WHEN rc.reltablespace = 0 THEN NULL
                                  ELSE ts.spcname END
           )
    FROM relation_catalog AS rc
    LEFT JOIN pg_tablespace AS ts ON ts.oid = rc.reltablespace

    UNION ALL
    SELECT 'object_owners', owner_role.rolname,
           jsonb_build_object(
               'owned_relations', COALESCE(jsonb_agg(
                   format('%I.%I [%s]', rc.nspname, rc.relname, rc.relkind)
                   ORDER BY rc.nspname, rc.relname
               ), '[]'::jsonb),
               'has_explicit_default_acl', EXISTS (
                   SELECT 1 FROM pg_default_acl AS d WHERE d.defaclrole = owner_role.oid
               )
           )
    FROM relation_catalog AS rc
    JOIN pg_roles AS owner_role ON owner_role.oid = rc.relowner
    GROUP BY owner_role.oid, owner_role.rolname

    UNION ALL
    SELECT 'default_acl_owners_without_current_relations', owner_role.rolname,
           jsonb_build_object(
               'has_explicit_default_acl', true,
               'note', 'Default ACL owner currently owns no relation in the inventoried schemas; preserve this owner in the preflight review.'
           )
    FROM pg_default_acl AS d
    JOIN pg_roles AS owner_role ON owner_role.oid = d.defaclrole
    WHERE NOT EXISTS (
        SELECT 1 FROM relation_catalog AS rc WHERE rc.relowner = d.defaclrole
    )
    GROUP BY owner_role.oid, owner_role.rolname

    UNION ALL
    SELECT 'columns', format('%I.%I.%I', n.nspname, c.relname, a.attname),
           jsonb_build_object(
               'type', format_type(a.atttypid, a.atttypmod),
               'nullable', NOT a.attnotnull,
                'default_expression_redacted', CASE WHEN ad.adbin IS NULL THEN NULL ELSE
                    regexp_replace(pg_get_expr(ad.adbin, ad.adrelid),
                                   $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$,
                                   '''[literal omitted]''', 'g') END,
                'default_literal_values_omitted', ad.adbin IS NOT NULL,
               'identity', a.attidentity,
               'generated', a.attgenerated,
               'collation', CASE WHEN a.attcollation = 0 THEN NULL
                                 ELSE coll.collname END
           )
    FROM pg_attribute AS a
    JOIN pg_class AS c ON c.oid = a.attrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    LEFT JOIN pg_attrdef AS ad ON ad.adrelid = c.oid AND ad.adnum = a.attnum
    LEFT JOIN pg_collation AS coll ON coll.oid = a.attcollation
    WHERE a.attnum > 0 AND NOT a.attisdropped
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'

    UNION ALL
    SELECT 'constraints', format('%I.%I.%I', n.nspname, c.relname, con.conname),
           jsonb_build_object(
               'type', con.contype,
                'definition_redacted', regexp_replace(pg_get_constraintdef(con.oid, true),
                                      $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$,
                                      '''[literal omitted]''', 'g'),
                'string_literals_omitted', true,
               'validated', con.convalidated,
               'deferrable', con.condeferrable,
               'initially_deferred', con.condeferred
           )
    FROM pg_constraint AS con
    JOIN pg_class AS c ON c.oid = con.conrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'

    UNION ALL
    SELECT 'indexes', format('%I.%I.%I', schemaname, tablename, indexname),
           jsonb_build_object(
               'definition_redacted', regexp_replace(indexdef,
                                    $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$,
                                    '''[literal omitted]''', 'g'),
               'string_literals_omitted', true
           )
    FROM pg_indexes
    WHERE schemaname NOT LIKE 'pg\_%' ESCAPE '\'
      AND schemaname <> 'information_schema'

    UNION ALL
    SELECT 'sequences', format('%I.%I', n.nspname, c.relname),
           jsonb_build_object(
               'owner', pg_get_userbyid(c.relowner),
               'data_type', format_type(s.seqtypid, NULL),
               'start', s.seqstart,
               'increment', s.seqincrement,
               'minimum', s.seqmin,
               'maximum', s.seqmax,
               'cache', s.seqcache,
               'cycle', s.seqcycle
           )
    FROM pg_sequence AS s
    JOIN pg_class AS c ON c.oid = s.seqrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'

    UNION ALL
    SELECT 'policies', format('%I.%I.%I', schemaname, tablename, policyname),
           jsonb_build_object(
               'command', cmd,
               'permissive', permissive,
               'roles', roles,
                'using_redacted', CASE WHEN qual IS NULL THEN NULL ELSE regexp_replace(qual,
                    $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$, '[literal omitted]', 'g') END,
                'with_check_redacted', CASE WHEN with_check IS NULL THEN NULL ELSE regexp_replace(with_check,
                    $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$, '[literal omitted]', 'g') END,
                'string_literals_omitted', true
           )
    FROM pg_policies

    UNION ALL
    SELECT 'table_acls_direct', format('%I.%I', rc.nspname, rc.relname),
           jsonb_build_object(
               'relation_kind', rc.relkind,
               'acl_entries', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'grantor', pg_get_userbyid(x.grantor),
                       'grantee', CASE WHEN x.grantee = 0 THEN 'PUBLIC'
                                       ELSE pg_get_userbyid(x.grantee) END,
                       'privilege', x.privilege_type,
                       'grantable', x.is_grantable
                   ) ORDER BY x.grantee, x.privilege_type)
                   FROM aclexplode(COALESCE(rc.relacl, acldefault('r', rc.relowner))) AS x
               ), '[]'::jsonb),
               'effective_privileges', COALESCE((
                   SELECT jsonb_object_agg(t.role_name, p.privileges)
                   FROM target_roles AS t
                   CROSS JOIN LATERAL (
                       SELECT jsonb_object_agg(privilege_name,
                           has_table_privilege(t.role_name, rc.oid, privilege_name)) AS privileges
                       FROM (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'),
                                    ('TRUNCATE'), ('REFERENCES'), ('TRIGGER')) AS v(privilege_name)
                   ) AS p
                   WHERE t.oid IS NOT NULL
               ), '{}'::jsonb)
           )
    FROM relation_catalog AS rc
    WHERE rc.relkind <> 'S'

    UNION ALL
    SELECT 'sequence_acls_direct', format('%I.%I', rc.nspname, rc.relname),
           jsonb_build_object(
               'acl_entries', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'grantor', pg_get_userbyid(x.grantor),
                       'grantee', CASE WHEN x.grantee = 0 THEN 'PUBLIC'
                                       ELSE pg_get_userbyid(x.grantee) END,
                       'privilege', x.privilege_type,
                       'grantable', x.is_grantable
                   ) ORDER BY x.grantee, x.privilege_type)
                   FROM aclexplode(COALESCE(rc.relacl, acldefault('S', rc.relowner))) AS x
               ), '[]'::jsonb),
               'effective_privileges', COALESCE((
                   SELECT jsonb_object_agg(t.role_name, p.privileges)
                   FROM target_roles AS t
                   CROSS JOIN LATERAL (
                       SELECT jsonb_object_agg(privilege_name,
                           has_sequence_privilege(t.role_name, rc.oid, privilege_name)) AS privileges
                       FROM (VALUES ('USAGE'), ('SELECT'), ('UPDATE')) AS v(privilege_name)
                   ) AS p
                   WHERE t.oid IS NOT NULL
               ), '{}'::jsonb)
           )
    FROM relation_catalog AS rc
    WHERE rc.relkind = 'S'

    UNION ALL
    SELECT 'column_acls_direct_and_effective',
           format('%I.%I.%I', n.nspname, c.relname, a.attname),
           jsonb_build_object(
               'direct_acl_entries', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'grantor', pg_get_userbyid(x.grantor),
                       'grantee', CASE WHEN x.grantee = 0 THEN 'PUBLIC'
                                       ELSE pg_get_userbyid(x.grantee) END,
                       'privilege', x.privilege_type,
                       'grantable', x.is_grantable
                   ) ORDER BY x.grantee, x.privilege_type)
                   FROM aclexplode(a.attacl) AS x
               ), '[]'::jsonb),
               'effective_privileges', COALESCE((
                   SELECT jsonb_object_agg(t.role_name, p.privileges)
                   FROM target_roles AS t
                   CROSS JOIN LATERAL (
                       SELECT jsonb_object_agg(privilege_name,
                           has_column_privilege(t.role_name, c.oid, a.attnum, privilege_name)) AS privileges
                       FROM (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('REFERENCES')) AS v(privilege_name)
                   ) AS p
                   WHERE t.oid IS NOT NULL
               ), '{}'::jsonb)
           )
    FROM pg_attribute AS a
    JOIN pg_class AS c ON c.oid = a.attrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE a.attnum > 0 AND NOT a.attisdropped
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'

    UNION ALL
    SELECT 'role_attributes', t.role_name,
           jsonb_build_object(
               'exists', t.oid IS NOT NULL,
               'superuser', t.rolsuper,
               'role_inherit', t.rolinherit,
               'bypass_rls', t.rolbypassrls,
               'can_login', t.rolcanlogin,
               'replication', t.rolreplication
           )
    FROM target_roles AS t

    UNION ALL
    SELECT 'role_membership_edges',
           format('%s -> %s', member_role.rolname, granted_role.rolname),
           jsonb_build_object(
               'grantor', pg_get_userbyid(m.grantor),
               'admin_option', m.admin_option,
               'inherit_option', to_jsonb(m)->>'inherit_option',
               'set_option', to_jsonb(m)->>'set_option'
           )
    FROM pg_auth_members AS m
    JOIN pg_roles AS member_role ON member_role.oid = m.member
    JOIN pg_roles AS granted_role ON granted_role.oid = m.roleid
    WHERE member_role.rolname IN ('anon', 'authenticated', 'service_role')
       OR granted_role.rolname IN ('anon', 'authenticated', 'service_role')

    UNION ALL
    SELECT 'transitive_role_paths',
           target.rolname,
           jsonb_build_object(
               'reachable_role', inherited.rolname,
               'depth', p.depth,
               'path', to_jsonb(p.name_path),
               'membership_path_exists', pg_has_role(target.rolname, inherited.rolname, 'MEMBER'),
               'privileges_inherited_without_set_role', pg_has_role(target.rolname, inherited.rolname, 'USAGE'),
               'path_membership_inherit_options', (
                   SELECT jsonb_agg(to_jsonb(m)->>'inherit_option' ORDER BY edge.ord)
                   FROM unnest(p.oid_path[1:cardinality(p.oid_path)-1]) WITH ORDINALITY AS edge(member_oid, ord)
                   JOIN unnest(p.oid_path[2:cardinality(p.oid_path)]) WITH ORDINALITY AS next_edge(role_oid, ord)
                     ON next_edge.ord = edge.ord
                   JOIN pg_auth_members AS m
                     ON m.member = edge.member_oid AND m.roleid = next_edge.role_oid
               ),
               'path_membership_set_options', (
                   SELECT jsonb_agg(to_jsonb(m)->>'set_option' ORDER BY edge.ord)
                   FROM unnest(p.oid_path[1:cardinality(p.oid_path)-1]) WITH ORDINALITY AS edge(member_oid, ord)
                   JOIN unnest(p.oid_path[2:cardinality(p.oid_path)]) WITH ORDINALITY AS next_edge(role_oid, ord)
                     ON next_edge.ord = edge.ord
                   JOIN pg_auth_members AS m
                     ON m.member = edge.member_oid AND m.roleid = next_edge.role_oid
               )
           )
    FROM role_paths AS p
    JOIN pg_roles AS target ON target.oid = p.target_oid
    JOIN pg_roles AS inherited ON inherited.oid = p.granted_oid
    WHERE p.depth > 0

    UNION ALL
    SELECT 'functions', format('%I.%I(%s)', n.nspname, p.proname,
                               pg_get_function_identity_arguments(p.oid)),
           jsonb_build_object(
               'owner', pg_get_userbyid(p.proowner),
               'language', l.lanname,
               'security_definer', p.prosecdef,
               'volatility', p.provolatile,
               'strict', p.proisstrict,
               'search_path', (
                   SELECT setting
                   FROM unnest(COALESCE(p.proconfig, ARRAY[]::text[])) AS config(setting)
                   WHERE setting LIKE 'search_path=%'
                   LIMIT 1
               ),
               'acl_entries', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'grantee', CASE WHEN x.grantee = 0 THEN 'PUBLIC'
                                       ELSE pg_get_userbyid(x.grantee) END,
                       'privilege', x.privilege_type,
                       'grantable', x.is_grantable
                   ) ORDER BY x.grantee, x.privilege_type)
                   FROM aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) AS x
               ), '[]'::jsonb),
               'effective_execute', COALESCE((
                   SELECT jsonb_object_agg(t.role_name,
                       has_function_privilege(t.role_name, p.oid, 'EXECUTE'))
                   FROM targets AS t JOIN pg_roles AS r ON r.rolname = t.role_name
               ), '{}'::jsonb)
           )
    FROM pg_proc AS p
    JOIN pg_namespace AS n ON n.oid = p.pronamespace
    JOIN pg_language AS l ON l.oid = p.prolang
    WHERE n.nspname IN ('public', 'auth', 'storage', 'realtime', 'supabase_migrations')

    UNION ALL
    SELECT 'triggers', format('%I.%I.%I', n.nspname, c.relname, t.tgname),
           jsonb_build_object(
               'enabled_state', t.tgenabled,
               'internal', t.tgisinternal,
               'trigger_type_bits', t.tgtype,
               'constraint_trigger', t.tgconstraint <> 0,
               'deferrable', t.tgdeferrable,
               'initially_deferred', t.tginitdeferred,
               'trigger_arguments', 'omitted to avoid exposing arbitrary configured text',
               'function', format('%I.%I(%s)', fn_ns.nspname, fn.proname,
                                  pg_get_function_identity_arguments(fn.oid)),
               'function_security_definer', fn.prosecdef,
               'function_search_path', (
                   SELECT setting
                   FROM unnest(COALESCE(fn.proconfig, ARRAY[]::text[])) AS config(setting)
                   WHERE setting LIKE 'search_path=%'
                   LIMIT 1
               )
           )
    FROM pg_trigger AS t
    JOIN pg_class AS c ON c.oid = t.tgrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_proc AS fn ON fn.oid = t.tgfoid
    JOIN pg_namespace AS fn_ns ON fn_ns.oid = fn.pronamespace
    WHERE NOT t.tgisinternal
      AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'

    UNION ALL
    SELECT 'event_triggers', et.evtname,
           jsonb_build_object(
               'event', et.evtevent,
               'enabled_state', et.evtenabled,
               'tags', et.evttags,
               'function', format('%I.%I(%s)', fn_ns.nspname, fn.proname,
                                  pg_get_function_identity_arguments(fn.oid)),
               'function_owner', pg_get_userbyid(fn.proowner),
               'function_security_definer', fn.prosecdef,
               'function_search_path', (
                   SELECT setting
                   FROM unnest(COALESCE(fn.proconfig, ARRAY[]::text[])) AS config(setting)
                   WHERE setting LIKE 'search_path=%'
                   LIMIT 1
               )
           )
    FROM pg_event_trigger AS et
    JOIN pg_proc AS fn ON fn.oid = et.evtfoid
    JOIN pg_namespace AS fn_ns ON fn_ns.oid = fn.pronamespace

    UNION ALL
    SELECT 'default_privileges',
           format('owner=%s schema=%s object_type=%s',
                  pg_get_userbyid(d.defaclrole),
                  CASE WHEN d.defaclnamespace = 0 THEN '<global>'
                       ELSE n.nspname END,
                  d.defaclobjtype),
           jsonb_build_object(
               'global_or_schema_specific', CASE WHEN d.defaclnamespace = 0 THEN 'global' ELSE 'schema-specific' END,
               'acl_entries', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'grantor', pg_get_userbyid(x.grantor),
                       'grantee', CASE WHEN x.grantee = 0 THEN 'PUBLIC'
                                       ELSE pg_get_userbyid(x.grantee) END,
                       'privilege', x.privilege_type,
                       'grantable', x.is_grantable
                   ) ORDER BY x.grantee, x.privilege_type)
                   FROM aclexplode(d.defaclacl) AS x
               ), '[]'::jsonb)
           )
    FROM pg_default_acl AS d
    LEFT JOIN pg_namespace AS n ON n.oid = d.defaclnamespace

    UNION ALL
    SELECT 'view_dependencies',
           format('%I.%I depends on %I.%I', view_ns.nspname, view_rel.relname,
                  base_ns.nspname, base_rel.relname),
           jsonb_build_object(
               'view_kind', CASE view_rel.relkind WHEN 'v' THEN 'view' ELSE 'materialized_view' END,
               'referenced_kind', base_rel.relkind,
               'referenced_schema', base_ns.nspname,
               'referenced_relation', base_rel.relname
           )
    FROM pg_rewrite AS rw
    JOIN pg_class AS view_rel ON view_rel.oid = rw.ev_class
    JOIN pg_namespace AS view_ns ON view_ns.oid = view_rel.relnamespace
    JOIN pg_depend AS dep ON dep.classid = 'pg_rewrite'::regclass
                         AND dep.objid = rw.oid
                         AND dep.refclassid = 'pg_class'::regclass
    JOIN pg_class AS base_rel ON base_rel.oid = dep.refobjid
    JOIN pg_namespace AS base_ns ON base_ns.oid = base_rel.relnamespace
    WHERE view_rel.relkind IN ('v', 'm')
      AND view_ns.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND view_ns.nspname <> 'information_schema'
      AND view_rel.oid <> base_rel.oid

    UNION ALL
    SELECT 'foreign_table_servers', format('%I.%I', n.nspname, c.relname),
           jsonb_build_object(
               'server', fs.srvname,
               'foreign_data_wrapper', fdw.fdwname,
               'owner', pg_get_userbyid(fs.srvowner),
               'server_options', 'intentionally omitted; may contain credentials or private endpoints'
           )
    FROM pg_foreign_table AS ft
    JOIN pg_class AS c ON c.oid = ft.ftrelid
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_foreign_server AS fs ON fs.oid = ft.ftserver
    JOIN pg_foreign_data_wrapper AS fdw ON fdw.oid = fs.srvfdw

    UNION ALL
    SELECT 'storage_bucket_metadata', 'storage.buckets',
           CASE WHEN to_regclass('storage.buckets') IS NULL THEN
               jsonb_build_object('present', false)
           ELSE
               jsonb_build_object(
                   'present', true,
                   'selected_metadata_columns', (
                       SELECT jsonb_agg(a.attname ORDER BY CASE a.attname
                           WHEN 'id' THEN 1 WHEN 'name' THEN 2 WHEN 'public' THEN 3
                           WHEN 'file_size_limit' THEN 4 WHEN 'allowed_mime_types' THEN 5
                       END)
                       FROM pg_attribute AS a
                       WHERE a.attrelid = to_regclass('storage.buckets')
                         AND a.attnum > 0 AND NOT a.attisdropped
                         AND a.attname IN ('id', 'name', 'public', 'file_size_limit', 'allowed_mime_types')
                   ),
                   'rows_xml', query_to_xml(
                       format(
                           'SELECT jsonb_build_object(%s) FROM storage.buckets AS b ORDER BY b.id LIMIT 500',
                           (SELECT string_agg(format('%L, b.%I', a.attname, a.attname), ', '
                                               ORDER BY CASE a.attname
                                                   WHEN 'id' THEN 1 WHEN 'name' THEN 2 WHEN 'public' THEN 3
                                                   WHEN 'file_size_limit' THEN 4 WHEN 'allowed_mime_types' THEN 5
                                               END)
                            FROM pg_attribute AS a
                            WHERE a.attrelid = to_regclass('storage.buckets')
                              AND a.attnum > 0 AND NOT a.attisdropped
                              AND a.attname IN ('id', 'name', 'public', 'file_size_limit', 'allowed_mime_types'))
                       ),
                       true, false, ''
                   )
               )
           END

    UNION ALL
    SELECT 'storage_policies', format('%I.%I.%I', schemaname, tablename, policyname),
           jsonb_build_object(
               'command', cmd,
               'roles', roles,
               'using_redacted', CASE WHEN qual IS NULL THEN NULL ELSE regexp_replace(qual,
                   $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$, '[literal omitted]', 'g') END,
               'with_check_redacted', CASE WHEN with_check IS NULL THEN NULL ELSE regexp_replace(with_check,
                   $rx$(?s)([Ee]?'([^'\\]|''|\\.)*'|\$[A-Za-z_0-9]*\$.*\$[A-Za-z_0-9]*\$)$rx$, '[literal omitted]', 'g') END,
               'string_literals_omitted', true
           )
    FROM pg_policies
    WHERE schemaname = 'storage'

    UNION ALL
    SELECT 'recognized_migration_history', format('%I.%I', n.nspname, c.relname),
           jsonb_build_object(
               'ledger_kind', allowlist.ledger_kind,
               'owner', pg_get_userbyid(c.relowner),
               'columns', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'name', a.attname,
                       'type', format_type(a.atttypid, a.atttypmod),
                       'nullable', NOT a.attnotnull
                   ) ORDER BY a.attnum)
                   FROM pg_attribute AS a
                   WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
               ), '[]'::jsonb),
               'history_columns', history_columns.available_columns,
               'version_rows_xml', CASE WHEN history_columns.select_list IS NULL THEN NULL ELSE
                   query_to_xml(
                       format(
                           'SELECT %s FROM %I.%I ORDER BY %I LIMIT 250',
                           history_columns.select_list, n.nspname, c.relname,
                           history_columns.order_column
                       ), true, false, ''
                   ) END,
               'row_limit', 250,
               'warning', 'Supabase system migration records do not prove that ScrapeScout project migrations were applied'
           )
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN recognized_migration_ledgers AS allowlist
      ON allowlist.schema_name = n.nspname AND allowlist.table_name = c.relname
    CROSS JOIN LATERAL (
        SELECT
            jsonb_agg(jsonb_build_object(
                'name', a.attname,
                'type', format_type(a.atttypid, a.atttypmod)
            ) ORDER BY CASE a.attname WHEN 'version' THEN 1 WHEN 'id' THEN 2
                                      WHEN 'inserted_at' THEN 3 WHEN 'created_at' THEN 4 END
            ) AS available_columns,
            string_agg(format('%I::text AS %I', a.attname, a.attname), ', '
                       ORDER BY CASE a.attname WHEN 'version' THEN 1 WHEN 'id' THEN 2
                                               WHEN 'inserted_at' THEN 3 WHEN 'created_at' THEN 4 END
            ) AS select_list,
            (array_agg(a.attname::text
                       ORDER BY CASE a.attname WHEN 'version' THEN 1 WHEN 'id' THEN 2
                                               WHEN 'inserted_at' THEN 3 WHEN 'created_at' THEN 4 END
            ))[1] AS order_column
        FROM pg_attribute AS a
        WHERE a.attrelid = c.oid
          AND a.attnum > 0 AND NOT a.attisdropped
          AND a.attname IN ('version', 'id', 'inserted_at', 'created_at')
    ) AS history_columns
    WHERE c.relkind IN ('r', 'p')

    UNION ALL
    -- Broad name matching is used only to report object metadata. No rows are
    -- queried for objects outside the exact ledger allowlist above.
    SELECT 'possible_migration_object_metadata', format('%I.%I', n.nspname, c.relname),
           jsonb_build_object(
               'kind', c.relkind,
               'owner', pg_get_userbyid(c.relowner),
               'columns', COALESCE((
                   SELECT jsonb_agg(jsonb_build_object(
                       'name', a.attname,
                       'type', format_type(a.atttypid, a.atttypmod),
                       'nullable', NOT a.attnotnull
                   ) ORDER BY a.attnum)
                   FROM pg_attribute AS a
                   WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
               ), '[]'::jsonb),
               'row_contents_queried', false
           )
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm')
      AND c.relname ILIKE '%migrat%'
      AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
      AND n.nspname <> 'information_schema'
      AND NOT EXISTS (
          SELECT 1 FROM recognized_migration_ledgers AS allowlist
          WHERE allowlist.schema_name = n.nspname AND allowlist.table_name = c.relname
      )

    UNION ALL
    SELECT 'recognized_migration_history', '<no allowlisted migration ledger found>',
           jsonb_build_object(
               'present', false,
               'note', 'None of the exact allowlisted ledger tables exists; other migration-like objects are reported as metadata only.'
           )
    WHERE NOT EXISTS (
        SELECT 1
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        JOIN recognized_migration_ledgers AS allowlist
          ON allowlist.schema_name = n.nspname AND allowlist.table_name = c.relname
        WHERE c.relkind IN ('r', 'p')
    )
)
-- One exportable row per catalog object. Filter by `section` in the editor
-- after first viewing the full result; avoid combining the rows into one JSON blob.
SELECT section, object_name, details
FROM report
ORDER BY section, object_name;

ROLLBACK;
