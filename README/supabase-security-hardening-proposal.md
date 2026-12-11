# Supabase grants and RLS hardening proposal — review only

**Status: owner-review proposal. No SQL has been executed against Supabase.** The supplied private catalog CSV (1,570 metadata rows, PostgreSQL 17.11) was parsed on 2026-12-07. It is a snapshot, not a live check at execution time. Refresh the catalog and rehearse the approved change in staging before any staging/production execution.

## 1. Scope and security boundaries

The supplied CSV confirms six public ordinary tables: `duplicate_records`, `keywords`, `projects`, `scraping_runs`, `sources`, and `users`. It reports RLS disabled on `projects`, enabled without policies on the other five, and broad effective table privileges for `anon`, `authenticated`, and `service_role`: `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER`. The CSV does not report a `MAINTAIN` result; the prepared migration separately verifies that PostgreSQL 17 privilege is absent after hardening. Public-schema default ACLs were reported for `postgres` and `supabase_admin`. The export reports no public column grants, sequences, views, materialized views, or foreign tables. These are **snapshot facts**, not assumptions safe for execution; refresh every item in the preflight below.

The React frontend uses FastAPI as its data path. Direct Supabase Data API access is not approved. The backend currently uses a server-side `service_role` client. That role bypasses RLS, so RLS policies do not provide tenant isolation for those backend queries. FastAPI must continue deriving organization scope from verified membership and adding organization predicates to every tenant-owned operation. Database grants/RLS and FastAPI authorization are separate controls; both must be reviewed.

The executable owner-review artifact for this snapshot is [migrations/20261207_01_public_api_security_hardening.sql](../migrations/20261207_01_public_api_security_hardening.sql). It uses an exact public relation preflight, table-specific `service_role` grants, column-ACL reset, effective privilege assertions, RLS enablement, and public-schema default ACL reset. Its global `PUBLIC EXECUTE` default revocation for `postgres` and `supabase_admin` affects functions those owners create in every schema; do not execute without explicit database-owner approval of that cross-schema effect. The file is not applied and does not establish project migration history.

This proposal only addresses existing public-table access and future default privileges. It does not create organization tables, enable tenant routes, change existing Storage objects, or establish a project migration ledger. Organization-membership and Knowledge Base proposals remain separate and require their own reconciliation.

## 2. Evidence-based service-role permission target

The table below is a **code-derived starting point**, not permission to apply grants without the dependency preflight. Current backend code visibly queries `projects`, `sources`, `keywords`, `scraping_runs`, and `users`. It inserts and updates/deletes records as shown. It does not directly query a table named `duplicate_records`. Before revoking a permission, inspect triggers, views, RPCs, and any external worker that may use it.

| Public table | Minimum direct `service_role` table privileges indicated by current backend code | Notes |
|---|---|---|
| `duplicate_records` | None pending dependency confirmation | No direct table query was found in the inspected backend. A trigger or external integration may still depend on access; preflight and resolve that before revoking. |
| `keywords` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` | Backend exposes reads and create/update/delete handlers; these handlers remain blocked in Supabase mode pending tenant policy. |
| `projects` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` | Backend exposes project CRUD and pipeline operations; routes remain blocked in Supabase mode pending organization opportunity associations. |
| `scraping_runs` | `SELECT`, `INSERT`, `UPDATE` | Current routes and pipeline create/update/list runs; no direct delete operation was found. Confirm triggers/workers before applying. |
| `sources` | `SELECT`, `INSERT`, `UPDATE` | Current handlers create/update/list sources; no source delete route was found. Source APIs remain blocked pending approved source governance. |
| `users` | `SELECT`, `INSERT` | Membership/profile resolution needs reads; development legacy registration inserts a profile. Production registration is disabled. Remove `INSERT` after that legacy profile path is retired or changed. No backend update/delete use was found. |

These grants do not authorize direct client access. Do not grant `TRUNCATE`, `REFERENCES`, or `TRIGGER` to `service_role` unless a verified database dependency requires one; document the exact dependency and least-privilege alternative. Do not grant `DELETE` or other table rights just because they were previously present.

**Sequence target:** no blanket `ALL` or `UPDATE`. Grant `USAGE` only on individually identified sequences that a `service_role` insert actually invokes. Grant `SELECT` only if a verified query calls `currval`/`lastval` or otherwise needs sequence reads. Do not grant `UPDATE` unless a documented, tested use requires it. UUID defaults may not need a sequence. Sequence ownership and `OWNED BY` dependencies must be inspected first.

**Functions:** no blanket function grants. Revoke direct-client `EXECUTE` only from reviewed application functions that are not approved for Data API use. Grant `EXECUTE` to `service_role` only for specific backend RPCs in use. Inventory `SECURITY DEFINER`, `search_path`, owners, and dependencies first. The supplied event trigger `ensure_rls` and `public.rls_auto_enable()` must not be changed as a side effect of this proposal.

## 3. Fresh read-only catalog preflight

Run these queries in the approved Supabase SQL Editor before preparing executable changes. Save the output in the change record without private user data. The current proposal must be revised if the table list, object owner, ACL, policy, default ACL, trigger, function, dependency, or project behavior differs from the reviewed baseline. Do not infer applied migrations from repository files or Supabase system migration tables.

### 3.1 Public relations, owners, RLS, and forced RLS

```sql
SELECT n.nspname AS schema_name,
       c.relname AS object_name,
       c.relkind AS relation_kind,
       pg_get_userbyid(c.relowner) AS owner,
       c.relrowsecurity AS rls_enabled,
       c.relforcerowsecurity AS force_rls
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
ORDER BY c.relkind, c.relname;
```

**Expected before change:** compare against the six supplied tables; any additional/missing object, view, materialized view, foreign table, sequence, unexpected owner, or changed RLS flag is a stop-and-review condition. Do not proceed based only on a six-table assertion.

### 3.2 Relation ACL entries, including `PUBLIC`

```sql
SELECT n.nspname AS schema_name,
       c.relname AS object_name,
       CASE c.relkind
           WHEN 'r' THEN 'table'
           WHEN 'p' THEN 'partitioned table'
           WHEN 'v' THEN 'view'
           WHEN 'm' THEN 'materialized view'
           WHEN 'f' THEN 'foreign table'
           WHEN 'S' THEN 'sequence'
       END AS object_type,
       pg_get_userbyid(c.relowner) AS owner,
       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       a.privilege_type,
       a.is_grantable
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
CROSS JOIN LATERAL aclexplode(
    COALESCE(c.relacl, acldefault(CASE WHEN c.relkind = 'S' THEN 'S' ELSE 'r' END, c.relowner))
) AS a
LEFT JOIN pg_roles AS grantee ON grantee.oid = a.grantee
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
ORDER BY object_type, object_name, grantee, a.privilege_type;
```

This query uses the table ACL default (`'r'`) for all relation kinds except sequences (`'S'`), so it includes ordinary and partitioned tables, views, materialized views, and foreign tables. It lists direct ACL entries, including `PUBLIC`, grant options, and every named grantee.

**Expected before change:** inspect all public relations, not just the six reported tables. Any unexpected relation, grantee, grant option, or ACL not accounted for must be reviewed. Compare effective privileges as well as direct ACL entries; inherited role membership can confer rights. Existing-object ACL/RLS changes in the base-table transaction are limited to the six verified base tables and individually listed dependent sequences. Default ACLs and reviewed function ACLs are separate owner-specific changes. Views, materialized views, and foreign tables are not silently included: any object that exposes the projects corpus is a stop condition and requires its own explicit review and remediation before hardening can be called successful.

### 3.3 Effective table privileges for named and inherited roles

```sql
WITH target_relations AS (
    SELECT n.nspname AS schema_name, c.relname AS relation_name
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
), target_roles(role_name) AS (
    SELECT rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
), privileges(privilege_name) AS (
    VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'),
           ('TRUNCATE'), ('REFERENCES'), ('TRIGGER')
)
SELECT t.schema_name, t.relation_name, r.role_name, p.privilege_name,
       has_table_privilege(r.role_name,
           format('%I.%I', t.schema_name, t.relation_name),
           p.privilege_name) AS effective_privilege
FROM target_relations AS t
CROSS JOIN target_roles AS r
CROSS JOIN privileges AS p
ORDER BY t.schema_name, t.relation_name, r.role_name, p.privilege_name;
```

`has_table_privilege` reports effective relation rights, including rights inherited through memberships and grants to `PUBLIC`. Run it for all additional application roles identified by the role/ACL inventory, not only the three API roles shown. Query 3.2 separately identifies whether the grant came directly from a role, an inherited role, or `PUBLIC`.

**Expected after approved hardening:** `anon` and `authenticated` have no effective read/write/maintenance access to any relation exposing the shared project corpus; for the six base tables they are `false` for all eight PostgreSQL 17 table privileges (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER`, `MAINTAIN`). For `service_role`, only the per-table privileges in §2 are `true` on the six base tables; `TRUNCATE`, `REFERENCES`, `TRIGGER`, and `MAINTAIN` are false absent a specific reviewed exception. Any view/materialized/foreign relation that can expose projects must either have no client access or be separately approved and demonstrably safe. Object owners retain owner powers. Do not count owner/admin role access as evidence that direct API roles are blocked.

Use this dependency walk to identify public views and materialized views that directly or transitively depend on `public.projects`:

```sql
WITH RECURSIVE view_dependencies AS (
    SELECT rw.ev_class AS exposing_relation,
           dep.refobjid AS referenced_relation
    FROM pg_rewrite AS rw
    JOIN pg_depend AS dep
      ON dep.classid = 'pg_rewrite'::regclass
     AND dep.objid = rw.oid
     AND dep.refclassid = 'pg_class'::regclass
    JOIN pg_class AS view_rel ON view_rel.oid = rw.ev_class
    WHERE view_rel.relkind IN ('v', 'm')
), exposed(relid) AS (
    SELECT c.oid
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relname = 'projects'
    UNION
    SELECT vd.exposing_relation
    FROM view_dependencies AS vd
    JOIN exposed AS e ON e.relid = vd.referenced_relation
)
SELECT n.nspname AS schema_name, c.relname AS relation_name,
       c.relkind, pg_get_userbyid(c.relowner) AS owner,
       c.reloptions, pg_get_viewdef(c.oid, true) AS view_definition,
       has_table_privilege('anon', c.oid, 'SELECT') AS anon_select,
       has_table_privilege('authenticated', c.oid, 'SELECT') AS authenticated_select
FROM exposed AS e
JOIN pg_class AS c ON c.oid = e.relid
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind IN ('v', 'm')
ORDER BY n.nspname, c.relname;

-- Inventory all public foreign tables and their foreign servers without
-- returning server/user-mapping options that may contain sensitive values.
SELECT n.nspname AS schema_name, c.relname AS foreign_table,
       pg_get_userbyid(c.relowner) AS owner,
       server.srvname AS foreign_server,
       has_table_privilege('anon', c.oid, 'SELECT') AS anon_select,
       has_table_privilege('authenticated', c.oid, 'SELECT') AS authenticated_select
FROM pg_foreign_table AS ft
JOIN pg_class AS c ON c.oid = ft.ftrelid
JOIN pg_namespace AS n ON n.oid = c.relnamespace
JOIN pg_foreign_server AS server ON server.oid = ft.ftserver
WHERE n.nspname = 'public'
ORDER BY c.relname;
```

Any relation returned that can expose the project corpus must be reviewed with its effective grants, owner, view security options, and Data API exposure. A foreign table has no local catalog dependency on the remote data it exposes: its remote source and mappings must be reviewed privately without copying credentials. This batch does not modify these objects. If any such object is client-readable, stop and prepare an explicit object-specific change before declaring the exposure closed.

### 3.4 RLS policies and column-level privileges

```sql
SELECT schemaname, tablename, policyname, permissive, roles, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public'
ORDER BY tablename, policyname;

SELECT table_schema, table_name, column_name, grantee, privilege_type, is_grantable
FROM information_schema.column_privileges
WHERE table_schema = 'public'
ORDER BY table_name, column_name, grantee, privilege_type;

-- Complete catalog view of explicit column ACLs, including PUBLIC.
SELECT n.nspname AS schema_name,
       c.relname AS relation_name,
       a.attname AS column_name,
       pg_get_userbyid(c.relowner) AS relation_owner,
       CASE WHEN acl.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       acl.privilege_type,
       acl.is_grantable
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
JOIN pg_attribute AS a ON a.attrelid = c.oid
CROSS JOIN LATERAL aclexplode(COALESCE(a.attacl, '{}'::aclitem[])) AS acl

LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
  AND a.attnum > 0
  AND NOT a.attisdropped
ORDER BY c.relname, a.attnum, grantee, acl.privilege_type;

-- Attribute explicit column ACLs to any source role whose privileges are
-- available to anon/authenticated/service_role through membership.
WITH targets AS (
    SELECT oid, rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
), accessible_roles AS (
    SELECT t.oid AS target_oid, t.rolname AS target_role,
           r.oid AS source_oid, r.rolname AS source_role
    FROM targets AS t
    CROSS JOIN pg_roles AS r
    WHERE r.oid = t.oid OR pg_has_role(t.oid, r.oid, 'USAGE')
), column_acl AS (
    SELECT c.oid AS relation_oid, n.nspname, c.relname, a.attnum,
           a.attname, acl.grantee, acl.privilege_type, acl.is_grantable
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_attribute AS a ON a.attrelid = c.oid
    CROSS JOIN LATERAL aclexplode(COALESCE(a.attacl, '{}'::aclitem[])) AS acl
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND a.attnum > 0 AND NOT a.attisdropped
)
SELECT ar.target_role,
       CASE WHEN ca.grantee = 0 THEN 'PUBLIC' ELSE source.rolname END AS granted_to,
       ca.nspname AS schema_name, ca.relname AS relation_name,
       ca.attname AS column_name, ca.privilege_type, ca.is_grantable
FROM column_acl AS ca
CROSS JOIN accessible_roles AS ar
LEFT JOIN pg_roles AS source ON source.oid = ca.grantee
WHERE ca.grantee = 0 OR ca.grantee = ar.source_oid
ORDER BY ar.target_role, schema_name, relation_name, column_name, granted_to, ca.privilege_type;

-- Effective column privileges include table-level rights, PUBLIC grants,
-- and privileges inherited through role membership.
WITH target_roles(role_name) AS (
    VALUES ('anon'), ('authenticated'), ('service_role')
), public_columns AS (
    SELECT n.nspname AS schema_name, c.relname AS relation_name, a.attname AS column_name
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    JOIN pg_attribute AS a ON a.attrelid = c.oid
    WHERE n.nspname = 'public'
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND a.attnum > 0 AND NOT a.attisdropped
), privileges(privilege_name) AS (
    VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('REFERENCES')
)
SELECT c.schema_name, c.relation_name, c.column_name,
       r.role_name, p.privilege_name,
       has_column_privilege(r.role_name,
           format('%I.%I', c.schema_name, c.relation_name),
           c.column_name, p.privilege_name) AS effective_privilege
FROM public_columns AS c
CROSS JOIN target_roles AS r
CROSS JOIN privileges AS p
ORDER BY c.schema_name, c.relation_name, c.column_name, r.role_name, p.privilege_name;
```

**Important:** `REVOKE ALL PRIVILEGES ON TABLE` does not remove independent column-level grants. Any column ACL must be handled separately using the exact relation, column, privilege, and grantee returned by the fresh catalog query. Do not guess column names, assume the six supplied tables have no column grants, or issue a blanket column statement.

For each confirmed column ACL that provides an unintended privilege to `PUBLIC`, `anon`, `authenticated`, `service_role`, or a role inherited by one of those roles, prepare an explicit statement in this form, replacing every placeholder with catalog-verified and correctly identifier-quoted names:

```sql
REVOKE SELECT ("<VERIFIED_COLUMN>")
ON TABLE public."<VERIFIED_RELATION>"
FROM <VERIFIED_GRANTEE> RESTRICT;
```

Use the exact privilege returned (`SELECT`, `INSERT`, `UPDATE`, or `REFERENCES`) and repeat for each affected column/grantee. `PUBLIC` is written as the SQL keyword `PUBLIC`; role names are identifiers. Use `RESTRICT` so dependent grants cause a stop for owner review instead of silently cascading. If a grant is inherited, revoke the exact column privilege from the granting role or have the owner review the specific membership path; do not remove memberships indiscriminately. Apply these statements in the approved transaction alongside table ACL work only after reviewing the effect on callers.

**Expected before change:** the owner-supplied query reported no explicit column ACLs, but this must be refreshed. Any current column grant is a stop-and-review condition. **Expected after:** query 3.4 returns no explicit column ACL entries for the six base tables or project-exposing relations for `PUBLIC`, `anon`, `authenticated`, `service_role`, or any role inherited by those target roles. The effective column matrix must show no `anon`/`authenticated` access to project data; `service_role` effective column access may remain where implied by the approved table-level grant matrix, but it must not have an extra column ACL.

### 3.5 Sequence owners, ownership dependencies, and effective privileges

```sql
SELECT sn.nspname AS sequence_schema,
       s.relname AS sequence_name,
       pg_get_userbyid(s.relowner) AS sequence_owner,
       tn.nspname AS table_schema,
       t.relname AS owning_table,
       a.attname AS owning_column,
       d.deptype AS ownership_dependency,
       CASE WHEN x.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       x.privilege_type,
       x.is_grantable
FROM pg_class AS s
JOIN pg_namespace AS sn ON sn.oid = s.relnamespace
LEFT JOIN pg_depend AS d
  ON d.classid = 'pg_class'::regclass AND d.objid = s.oid
 AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
LEFT JOIN pg_class AS t ON t.oid = d.refobjid
LEFT JOIN pg_namespace AS tn ON tn.oid = t.relnamespace
LEFT JOIN pg_attribute AS a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
CROSS JOIN LATERAL aclexplode(
    COALESCE(s.relacl, acldefault('S', s.relowner))
) AS x
LEFT JOIN pg_roles AS grantee ON grantee.oid = x.grantee
WHERE sn.nspname = 'public' AND s.relkind = 'S'
ORDER BY s.relname, grantee, x.privilege_type;
```

Use this effective-privilege matrix for the named roles; cross-check any additional role memberships shown in §3.6:

```sql
WITH public_sequences AS (
    SELECT format('%I.%I', n.nspname, c.relname) AS sequence_name
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'S'
), target_roles(role_name) AS (
    SELECT rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
), privileges(privilege_name) AS (
    VALUES ('USAGE'), ('SELECT'), ('UPDATE')
)
SELECT s.sequence_name, r.role_name, p.privilege_name,
       has_sequence_privilege(r.role_name, s.sequence_name, p.privilege_name) AS effective_privilege
FROM public_sequences AS s
CROSS JOIN target_roles AS r
CROSS JOIN privileges AS p
ORDER BY s.sequence_name, r.role_name, p.privilege_name;
```

Also inspect every ACL grantee/inherited role from §3.5–§3.6. **Expected after:** client roles and `PUBLIC` have no sequence rights; `service_role` has only individually justified `USAGE` (and, if evidenced, `SELECT`) rights. No blanket sequence grant is approved.

### 3.6 Schema privileges and role membership

```sql
SELECT expected.role_name,
       (actual.oid IS NOT NULL) AS role_exists
FROM (VALUES ('anon'), ('authenticated'), ('service_role')) AS expected(role_name)
LEFT JOIN pg_roles AS actual ON actual.rolname = expected.role_name
ORDER BY expected.role_name;

SELECT r.rolname,
       has_schema_privilege(r.rolname, 'public', 'USAGE') AS usage,
       has_schema_privilege(r.rolname, 'public', 'CREATE') AS create
FROM pg_roles AS r
ORDER BY r.rolname;

SELECT member.rolname AS member_role, granted.rolname AS granted_role
FROM pg_auth_members AS m
JOIN pg_roles AS member ON member.oid = m.member
JOIN pg_roles AS granted ON granted.oid = m.roleid
ORDER BY member_role, granted_role;

SELECT n.nspname AS schema_name,
       pg_get_userbyid(n.nspowner) AS schema_owner,
       CASE WHEN acl.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       acl.privilege_type, acl.is_grantable
FROM pg_namespace AS n
CROSS JOIN LATERAL aclexplode(
    COALESCE(n.nspacl, acldefault('n', n.nspowner))
) AS acl
LEFT JOIN pg_roles AS grantee ON grantee.oid = acl.grantee
WHERE n.nspname = 'public'
ORDER BY grantee, acl.privilege_type;

WITH targets AS (
    SELECT oid, rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
), accessible_roles AS (
    SELECT t.oid AS target_oid, t.rolname AS target_role,
           r.oid AS source_oid
    FROM targets AS t
    CROSS JOIN pg_roles AS r
    WHERE r.oid = t.oid OR pg_has_role(t.oid, r.oid, 'USAGE')
), schema_acl AS (
    SELECT n.oid AS schema_oid, n.nspname, acl.grantee,
           acl.privilege_type, acl.is_grantable
    FROM pg_namespace AS n
    CROSS JOIN LATERAL aclexplode(
        COALESCE(n.nspacl, acldefault('n', n.nspowner))
    ) AS acl
    WHERE n.nspname = 'public'
)
SELECT ar.target_role,
       CASE WHEN sa.grantee = 0 THEN 'PUBLIC' ELSE source.rolname END AS granted_to,
       sa.nspname AS schema_name, sa.privilege_type, sa.is_grantable
FROM schema_acl AS sa
CROSS JOIN accessible_roles AS ar
LEFT JOIN pg_roles AS source ON source.oid = sa.grantee
WHERE CASE WHEN sa.grantee = 0 THEN true
           ELSE sa.grantee = ar.source_oid END
ORDER BY ar.target_role, schema_name, granted_to, sa.privilege_type;

-- Transitive memberships whose privileges are immediately usable by each
-- target role. Unlike the query above, this shows inherited paths at any depth.
WITH targets AS (
    SELECT oid, rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
)
SELECT t.rolname AS target_role,
       inherited.rolname AS inherited_role,
        pg_has_role(t.oid, inherited.oid, 'USAGE') AS privileges_inherited

FROM targets AS t
CROSS JOIN pg_roles AS inherited
WHERE inherited.oid <> t.oid
  AND pg_has_role(t.oid, inherited.oid, 'USAGE')
ORDER BY target_role, inherited_role;

-- Identify relation ACL entries that apply directly or through an inherited
-- role, plus PUBLIC entries. This attributes effective grants to their source.
WITH targets AS (
    SELECT oid, rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
), relation_acl AS (
    SELECT c.oid AS relation_oid, n.nspname, c.relname, c.relkind, c.relowner,
           acl.grantee, acl.privilege_type, acl.is_grantable
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL aclexplode(
        COALESCE(c.relacl, acldefault(CASE WHEN c.relkind = 'S' THEN 'S' ELSE 'r' END, c.relowner))
    ) AS acl
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
)
SELECT t.rolname AS target_role,
       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE grant_role.rolname END AS grant_to,
       a.nspname AS schema_name, a.relname AS object_name, a.relkind,
       a.privilege_type, a.is_grantable
FROM relation_acl AS a
CROSS JOIN targets AS t
LEFT JOIN pg_roles AS grant_role ON grant_role.oid = a.grantee
WHERE CASE WHEN a.grantee = 0 THEN true
           ELSE pg_has_role(t.oid, a.grantee, 'USAGE') END
ORDER BY target_role, schema_name, object_name, grant_to, a.privilege_type;
```

The role-membership query above reports paths that can convey privileges immediately. For each applicable inherited grant, identify the membership path and the exact object/privilege from the ACL inventory. Also use the effective `has_table_privilege`, `has_sequence_privilege`, `has_column_privilege`, `has_schema_privilege`, and (for functions) `has_function_privilege` checks; these include `PUBLIC` and inherited rights for the named target role. Do not stop at direct grants.

**Expected:** all three API roles exist; if any is absent, stop rather than silently omitting it from later matrices. There is no `CREATE` for `anon`, `authenticated`, or `service_role`; retain only schema `USAGE` needed for the approved API access path. Review role memberships because effective privileges may be inherited. This proposal does not change schema grants or role membership. Never revoke a membership blindly: owner review must decide whether to revoke the exact object grant from its source role or adjust only the specific inheritance edge, with no unrelated role changes. Hardening is incomplete while any unintended effective privilege remains through a membership or `PUBLIC` grant.

### 3.7 Default ACLs for every owner and schema

```sql
SELECT pg_get_userbyid(d.defaclrole) AS object_owner,
       CASE WHEN d.defaclnamespace = 0 THEN '(global)' ELSE n.nspname END AS schema_scope,
       d.defaclobjtype AS object_type,
       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       a.privilege_type,
       a.is_grantable
FROM pg_default_acl AS d
LEFT JOIN pg_namespace AS n ON n.oid = d.defaclnamespace
CROSS JOIN LATERAL aclexplode(d.defaclacl) AS a
LEFT JOIN pg_roles AS grantee ON grantee.oid = a.grantee
ORDER BY object_owner, schema_scope, object_type, grantee, a.privilege_type;
```

**Expected before change:** enumerate all owners, global ACLs, and schema-specific ACLs for tables (`r`), sequences (`S`), and functions (`f`) in every schema. The supplied baseline mentioned `postgres` and `supabase_admin`, but does not establish they are the only owners or that the ACLs are limited to `public`.

PostgreSQL schema-specific default-privilege revokes do not cancel grants inherited from a global default ACL. If a global ACL grants access, the owner must approve a global correction and review its effect on other schemas, or arrange a separately reviewed ownership/default-privilege design. Do not claim `public` is hardened while a global grant still applies.

### 3.8 Functions, triggers, event triggers, and dependencies

```sql
SELECT n.nspname AS schema_name,
       p.proname AS function_name,
       pg_get_function_identity_arguments(p.oid) AS identity_arguments,
       pg_get_userbyid(p.proowner) AS owner,
       p.prosecdef AS security_definer,
       p.proconfig AS function_settings,
       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE grantee.rolname END AS grantee,
       a.privilege_type,
       a.is_grantable
FROM pg_proc AS p
JOIN pg_namespace AS n ON n.oid = p.pronamespace
CROSS JOIN LATERAL aclexplode(
    COALESCE(p.proacl, acldefault('f', p.proowner))
) AS a
LEFT JOIN pg_roles AS grantee ON grantee.oid = a.grantee
WHERE n.nspname = 'public'
ORDER BY p.proname, identity_arguments, grantee;

-- Effective execution rights for the API roles, including PUBLIC and inherited
-- memberships. Review every callable function that can expose project data.
WITH target_roles(role_name) AS (
    VALUES ('anon'), ('authenticated'), ('service_role')
)
SELECT n.nspname AS schema_name, p.proname AS function_name,
       pg_get_function_identity_arguments(p.oid) AS identity_arguments,
       r.role_name,
       has_function_privilege(r.role_name, p.oid, 'EXECUTE') AS effective_execute
FROM pg_proc AS p
JOIN pg_namespace AS n ON n.oid = p.pronamespace
CROSS JOIN target_roles AS r
WHERE n.nspname = 'public'
ORDER BY p.proname, identity_arguments, r.role_name;

-- Attribute function ACLs to PUBLIC or a role inherited by an API role.
WITH targets AS (
    SELECT oid, rolname FROM pg_roles
    WHERE rolname IN ('anon', 'authenticated', 'service_role')
), accessible_roles AS (
    SELECT t.oid AS target_oid, t.rolname AS target_role,
           r.oid AS source_oid
    FROM targets AS t
    CROSS JOIN pg_roles AS r
    WHERE r.oid = t.oid OR pg_has_role(t.oid, r.oid, 'USAGE')
), function_acl AS (
    SELECT p.oid, n.nspname, p.proname,
           pg_get_function_identity_arguments(p.oid) AS identity_arguments,
           acl.grantee, acl.privilege_type, acl.is_grantable
    FROM pg_proc AS p
    JOIN pg_namespace AS n ON n.oid = p.pronamespace
    CROSS JOIN LATERAL aclexplode(
        COALESCE(p.proacl, acldefault('f', p.proowner))
    ) AS acl
    WHERE n.nspname = 'public'
)
SELECT ar.target_role,
       CASE WHEN fa.grantee = 0 THEN 'PUBLIC' ELSE source.rolname END AS granted_to,
       fa.nspname AS schema_name, fa.proname AS function_name,
       fa.identity_arguments, fa.privilege_type, fa.is_grantable
FROM function_acl AS fa
CROSS JOIN accessible_roles AS ar
LEFT JOIN pg_roles AS source ON source.oid = fa.grantee
WHERE CASE WHEN fa.grantee = 0 THEN true
           ELSE fa.grantee = ar.source_oid END
ORDER BY ar.target_role, schema_name, function_name, identity_arguments, granted_to;

SELECT t.tgname, n.nspname AS table_schema, c.relname AS table_name,
       p.proname AS function_name, pg_get_userbyid(p.proowner) AS function_owner,
       t.tgenabled
FROM pg_trigger AS t
JOIN pg_class AS c ON c.oid = t.tgrelid
JOIN pg_namespace AS n ON n.oid = c.relnamespace
JOIN pg_proc AS p ON p.oid = t.tgfoid
WHERE NOT t.tgisinternal
  AND (n.nspname = 'public' OR n.nspname = 'auth')
ORDER BY n.nspname, c.relname, t.tgname;

SELECT e.evtname, e.evtevent, e.evtenabled, e.evttags,
       n.nspname AS function_schema, p.proname AS function_name,
       pg_get_function_identity_arguments(p.oid) AS identity_arguments,
       pg_get_userbyid(p.proowner) AS function_owner,
       p.prosecdef AS security_definer,
       p.proconfig AS function_settings,
       pg_get_functiondef(p.oid) AS function_definition
FROM pg_event_trigger AS e
JOIN pg_proc AS p ON p.oid = e.evtfoid
JOIN pg_namespace AS n ON n.oid = p.pronamespace
ORDER BY e.evtname;
```

The event-trigger query joins `pg_event_trigger.evtfoid` to `pg_proc.oid`; PostgreSQL does not define an `evtfname` column. Inspect the returned event-trigger function definition privately. Do not copy secrets or sensitive literals from a function body into this proposal. Catalog dependency rows do not reliably reveal dynamic SQL or external consumers; also inspect application code, triggers, RPC callers, scheduled jobs, and deployment workers. Verify `ensure_rls`/`public.rls_auto_enable()` behavior and enabled status. The supplied fact that the event trigger enables RLS on new public tables does not imply policies or grants are safe.

**Expected:** inventory every existing public function and trigger, especially `SECURITY DEFINER`, `search_path`, table writes, and Data API exposure. Any dependency using rights proposed for revocation must be identified and redesigned or granted only the exact required privilege before the hardening transaction.

## 4. Proposed hardening sequence

For the supplied catalog snapshot, use the executable owner-review script
`migrations/20261207_01_public_api_security_hardening.sql` as the implementation
candidate after a fresh catalog comparison. The SQL template below remains a
review aid, not a second script to execute. The migration creates restrictive
false policies for `anon` and `authenticated` after verifying no policies exist;
unlike a permissive false policy, the restrictive policy continues denying if a
later permissive policy is added. It also removes direct API-role grants before
enabling RLS. Neither RLS nor ACLs provide FastAPI tenant isolation.

This is an implementation outline, **not ready-to-run SQL**. It intentionally does not name object owners or assume that current owners, ACLs, dependencies, or public tables match the historical baseline.

After the fresh preflight confirms the exact six table names, current policy inventory is empty (or a separately reviewed policy plan replaces this one), and all dependencies are resolved, the table-level transaction must use the following explicit privilege reset. This template is not authorized for execution; it does not include sequences, defaults, functions, or any newly discovered object.

```sql
BEGIN;

-- Remove old direct-client and service-role table rights first. This removes
-- existing TRUNCATE, REFERENCES, and TRIGGER grants from service_role too.
REVOKE ALL PRIVILEGES ON TABLE
    public.duplicate_records,
    public.keywords,
    public.projects,
    public.scraping_runs,
    public.sources,
    public.users
FROM PUBLIC, anon, authenticated, service_role;

-- Grant only operations evidenced by current backend source. Revisit after
-- the dependency preflight; do not add grants merely because they existed.
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.keywords TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.projects TO service_role;
GRANT SELECT, INSERT, UPDATE ON TABLE public.scraping_runs TO service_role;
GRANT SELECT, INSERT, UPDATE ON TABLE public.sources TO service_role;
GRANT SELECT, INSERT ON TABLE public.users TO service_role;
-- No grant for duplicate_records until a trigger/RPC/external dependency is
-- demonstrated and its minimum required privilege is approved.

ALTER TABLE public.duplicate_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.keywords ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scraping_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;

-- Create these only after preflight confirms there is no conflicting policy.
CREATE POLICY scrapescout_deny_direct_api ON public.duplicate_records
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.keywords
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.projects
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.scraping_runs
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.sources
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);
CREATE POLICY scrapescout_deny_direct_api ON public.users
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

COMMIT;
```

This grant matrix is inferred from current checked-in backend calls: `projects` and `keywords` have CRUD; `scraping_runs` and `sources` have select/insert/update; `users` has select/insert; no direct `duplicate_records` query was found. A trigger may run with invoker or definer rights, and external jobs may add dependencies, so stop if fresh dependency inspection contradicts it. `users` `INSERT` is currently needed only by the non-production legacy registration/profile path; remove it after that path is retired. If an existing deny policy is already present and matches exactly, do not rerun these `CREATE POLICY` statements; treat an exact match as already satisfied and review any mismatch. No public migration ledger was identified, so execution tracking must be an owner-approved change record.

The table-level revokes above do **not** remove column-level grants. Append only the individual `REVOKE <privilege> (<verified_column>) ... FROM <verified_grantee> RESTRICT` statements generated from §3.4, including grants made to inherited roles. Do not execute the table transaction while any unexplained direct or inherited column ACL remains. The object, column, source role, grant option, and any dependent grant must be reviewed by the owner before adding a statement.

For sequences, use explicit statements only for verified sequence names after the sequence dependency query. The shape is:

```sql
REVOKE ALL PRIVILEGES ON SEQUENCE public.<VERIFIED_SEQUENCE_NAME>
    FROM PUBLIC, anon, authenticated, service_role;
GRANT USAGE ON SEQUENCE public.<VERIFIED_SEQUENCE_NAME> TO service_role;
```

Add `SELECT` only for a demonstrated `currval`/`lastval` dependency. Never use `ALL SEQUENCES` or grant sequence `UPDATE` without a documented dependency. Replace the placeholder only after owner/name/use is confirmed; a table insert relying on a sequence default must be tested as `service_role` in staging.

For defaults, there is no safe owner-agnostic statement. For **each confirmed owner**, review global and schema-specific ACLs first. If public-specific ACLs are the only source of the broad grants, prepare the corresponding owner-specific revokes for tables, sequences, and functions in `public`, with no automatic `service_role` default grants. If the broad entries are global, do not use only an `IN SCHEMA public` revoke: it cannot cancel global defaults. Obtain database-owner approval for the global impact, inventory other schemas, and explicitly restore any separately approved defaults there before applying. Then add per-object grants after each reviewed migration creates its objects.

1. Refresh all §3 results and record object owners, direct and effective grants, role memberships, default ACL scope, policies, dependent relations, column ACLs, sequence dependencies, RPCs, triggers, and application/external dependencies.
2. Resolve every unexpected result. Confirm the direct Supabase Data API is not an approved frontend path. Identify which application routes remain blocked; do not make routes available as part of this database change.
3. Use the transitive membership and ACL-attribution results to list every `PUBLIC` or inherited grant that gives `anon`, `authenticated`, or `service_role` an effective privilege. For each one, have the owner choose an exact object/privilege revocation or a narrowly scoped membership change. Do not blindly revoke memberships or alter unrelated roles. Stop until no unintended effective grant remains.
4. Review every view, materialized view, foreign table, and callable function. Revoke or otherwise block any unapproved direct-client path to the shared project corpus through a separately reviewed object-specific change. This proposal's base-table transaction does not modify those objects.
5. In staging, prepare owner-specific statements from the confirmed inventory. For each of the six existing base tables, revoke table privileges from `PUBLIC`, `anon`, `authenticated`, and `service_role`; then grant `service_role` only the per-table rights listed in §2 that remain necessary after dependency review. For `duplicate_records`, grant none unless a verified dependency requires a named privilege. Separately generate exact column-level revokes from §3.4; table-level revokes do not clear column ACLs.
6. For existing public sequences, revoke all privileges from `PUBLIC`, `anon`, `authenticated`, and `service_role`; re-grant only individually approved sequence privileges to `service_role` after confirming its exact insert/dependency requirement.
7. Enable RLS on the six verified tables. Do not enable `FORCE ROW LEVEL SECURITY` in this batch; it changes owner behavior and needs separate testing. Add a non-permissive `USING (false)` / `WITH CHECK (false)` policy for `anon` and `authenticated` only after confirming no existing approved policy is being replaced. The deny policy is defense in depth; table grants must also be removed.
8. For each verified owner, change default ACLs only after examining both global and per-schema defaults. Revoke client-role and `PUBLIC` table/sequence/function defaults. Default grants to `service_role` should be **none**; future tables, sequences, and functions receive explicit object-specific grants only after review. If a global default ACL must change, assess other schemas first and obtain owner approval.
9. Do not alter existing function ACLs in bulk. Review each exposed function and revoke direct-client `EXECUTE` only where approved. Explicitly grant service execution only to required, reviewed RPCs. Leave event-trigger/function definitions unchanged unless separately authorized.
10. Apply the approved staging transaction using the same SQL execution path intended for production. Verify effective privileges, policies, Data API denial, and FastAPI service access before considering production.

The transaction must be generated from the refreshed catalog, explicitly list each verified object, fail on unexpected objects, and be reviewed by the database owner. Do not use a blanket wildcard/dynamic grant script. Do not add unrelated schema changes or owner bootstrap here.

## 5. Verification queries and expected outcomes

Rerun queries §3.1–§3.8 after staging changes and compare with the reviewed matrix. At minimum:

- The verified public relation inventory is unchanged except for separately approved schema work; no unexpected objects were silently included.
- No view, materialized view, foreign table, or callable function exposes the shared project corpus to `anon` or `authenticated`; every such path has been inspected and tested in staging.
- `projects` and the other five verified tables have RLS enabled. RLS status alone is not treated as a grant or tenant boundary.
- The reviewed deny policy exists on every approved base table for `anon` and `authenticated`; no unreviewed policy or column grant exists.
- No explicit column ACL remains for `PUBLIC`, `anon`, `authenticated`, `service_role`, or any role inherited by those roles on the six base tables or any project-exposing relation. Effective column checks show client roles have no project-data access; service-role column checks reflect only the approved table-level grants.
- Effective privileges for `anon` and `authenticated` are false for `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER` on all six tables.
- Effective `service_role` privileges match the table-by-table matrix in §2; specifically `TRUNCATE`, `REFERENCES`, and `TRIGGER` are false absent a signed, dependency-specific exception.
- Effective sequence access is absent for client roles and limited to individual service-role sequences with a verified requirement. No sequence `UPDATE` or blanket grant remains.
- Default ACLs for every verified owner and scope grant no new table/sequence access to `PUBLIC`, `anon`, or `authenticated`, and no automatic service-role grants. Review global defaults separately; a schema-specific revoke cannot cancel a global grant.
- No unreviewed public RPC or `SECURITY DEFINER` function remains callable by direct client roles. Required backend RPCs have only explicitly approved execute grants.
- The inherited-grant attribution queries identify no remaining unintended ACL applicable to the three API roles through `PUBLIC` or a transitive membership. Effective `has_*_privilege` checks agree with the ACL inventory; any mismatch is a failed acceptance check.
- `ensure_rls` remains as reviewed, but no conclusion about policies or grants is drawn from that event trigger.

Catalog queries do not prove the API path is blocked end-to-end. In staging, use controlled `anon` and `authenticated` Data API requests to verify project reads and writes are denied, including attempted inserts, updates, and deletes. Test `TRUNCATE`/trigger/reference privileges only through supported database paths available to those roles; do not infer reachability from `has_table_privilege` alone. Separately test the FastAPI service-role path only for approved routes. Never use production data for these checks.

## 6. Relationship to other proposals

- The organization-membership proposal says all tenant queries must include organization predicates derived from verified membership because service-role operations bypass RLS. This remains mandatory even after direct client access is removed. This proposal does not enable tenantless project, analytics, source, keyword, run, schedule, notification, platform, or Knowledge Base routes.
- The Knowledge Base SQL proposal currently grants `ALL` to `service_role`; it must be reconciled later to explicit table/RPC rights. Its organization/actor foreign keys and deletion/audit behavior need separate review. Do not change it in this batch.
- The Storage proposal's service-role policies do not constrain service-role operations that bypass Storage RLS. Its bucket state and existing policies require their own preflight. Do not change Storage here.
- Existing `public.users.hashed_password` and role constraints, profile/Auth linkage, migration history, and owner bootstrap are outside this proposal. No migration is assumed applied.

## 7. Rollback, recovery, and approvals

- Before staging, capture a restorable backup and read-only snapshots of schema, ownership, ACLs, policies, sequences, default ACLs, and functions. Rehearse restore and forward recovery.
- If an approved transaction fails before commit, roll back the transaction and stop. Resolve the failed assertion; never skip it or continue with partial changes.
- After commit, do not restore broad `anon`/`authenticated` grants as a convenience rollback. Prefer a forward fix that restores only a reviewed service-role permission. Re-enabling direct client access requires a separate explicit product/security decision, a tenant-aware policy, and owner approval.
- Database-owner approval is required to change existing grants, RLS, policies, defaults, role memberships, or exposed function ACLs; to make global default-ACL changes affecting other schemas; and to restore from backup. Staging verification must precede any production approval.
- Avoid dropping tables, functions, policies, or data. This batch is intended to change security metadata only, but owner/grant changes may affect application operations. Keep all historical records intact.

## 8. Facts that must be refreshed before execution

1. Exact public table/relation list, columns, owners, RLS and `FORCE RLS` state.
2. Direct and effective table privileges for `PUBLIC`, all client/server roles, all ACL grantees, and inherited role memberships, including grant options.
3. Column-level ACLs, policies, views/materialized views, and PostgREST-exposed functions.
4. Every sequence’s owner, owning table/column, actual use, ACL, and effective role privileges.
5. Global and per-schema default ACLs for every object owner, across schemas that could be affected by a global change.
6. Existing triggers, event triggers, functions, function owners, `SECURITY DEFINER` status, `search_path`, execute ACLs, and dependencies; plus dynamic SQL and external job dependencies not represented in `pg_depend`.
7. Current `ensure_rls` event-trigger function behavior, without assuming it adds policies or revokes privileges.
8. Current Supabase Data API exposure and staging behavior for direct anon/authenticated requests.
9. Whether any service-role operation depends on `duplicate_records`, sequences, triggers, or functions absent from current backend source.
10. Current route blocks and service-role use in the deployed backend; no route is to be enabled by this database-only proposal.

Until those facts are refreshed and differences resolved, this proposal is **not executable**. Completing this document does not mean the database has been secured.
