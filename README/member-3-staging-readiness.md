# Member 3 Staging Readiness Package

## Status and safety boundary

This is a **read-only verification and staging checklist**, not a migration or
execution instruction. The queries below have not been run against Supabase. No
staging schema, table owner, function owner, grant, RLS policy, Storage bucket,
or data state is verified by this document.

The local environment check also found no PostgreSQL server or CLI; no local
database was created. See the [local PostgreSQL setup/readiness note](./local-postgresql-staging.md).
A local PostgreSQL install would not substitute for Supabase Auth, PostgREST,
Storage, or hosted staging evidence.

Do not run DDL, DML, `SET ROLE`, function calls, Storage operations, or test writes as part of the preflight. Use an approved database-owner session and save reviewed catalog results without exporting user records, tokens, document contents, or service credentials.

`/knowledge` and `/platforms` remain in `UNAVAILABLE_FEATURE_PATHS` and are not registered in `backend/main.py`. Local implementation and mocked tests do not authorize staging or production exposure.

Member 4 route families (`/assignments`, `/contacts`, `/communications`,
`/automation`, `/templates`, `/follow-ups`, `/escalations`, `/deals`, and
`/proposals`) are also fail-closed and unregistered. `06_business_operations.sql`
is a deferred draft: it must not be applied until organization/actor/team
relationships, exact least-privilege grants, RLS strategy, transaction
boundaries, audit preservation, and Phase 1 canonical-opportunity compatibility
are redesigned and approved. Business-operation router service dependencies
now return `503` unless a tenant-authorized persistent implementation is
configured; in-memory repositories and mock providers remain explicit test
adapters only. No such production implementation is currently configured.
Recent schema-neutral Member 4 work adds validated Team Manager context,
test-only tenant repository behavior, approved-Knowledge-Base adaptation, and
channel-separated in-memory conversations/idempotency. These local contracts
do not establish database tenant isolation, persistent idempotency, provider
thread uniqueness, global cross-opportunity consent, or complete service-level
authorization; all Member 4 routes remain unavailable.

## 1. Owner-controlled read-only catalog preflight

Run each query only after confirming the target project and role with the database owner. The first query inventories names and column definitions; it does not read user rows.

### 1.1 Required relations and columns

```sql
SELECT
    table_schema,
    table_name,
    column_name,
    data_type,
    udt_name,
    is_nullable,
    column_default
FROM information_schema.columns
WHERE (table_schema = 'public' AND table_name IN (
          'users',
          'organizations',
          'organization_memberships',
          'teams',
          'team_memberships',
          'knowledge_documents',
          'knowledge_document_versions',
          'knowledge_review_events',
          'organization_platform_events',
          'manual_opportunity_intakes',
          'organization_opportunity_associations',
          'manual_opportunity_audit_events'
      ))
   OR (table_schema = 'auth' AND table_name = 'users')
ORDER BY table_schema, table_name, ordinal_position;
```

Confirm, do not assume:

- The membership resolver's selected columns exist: `public.users(id,email,full_name,created_at)`, `organizations(id,status)`, `organization_memberships(id,organization_id,user_id,role,status)`, `team_memberships(team_id,organization_id,user_id,status,role)`, and `teams(id,organization_id,status)`.
- Membership status/role constraints match the proposal: membership `active|inactive|suspended`; organization `active|inactive`; team and team-membership `active|inactive`; role values match the application contract.
- `organization_memberships` has a valid unique/primary key on exactly `(organization_id,user_id)`. This is a prerequisite for the KB actor composite foreign keys and platform-event composite actor FK.
- The KB and platform table definitions match their proposals. A similarly named relation is not proof of a matching schema.

### 1.2 Constraints, indexes, policies, and RLS

```sql
SELECT
    namespace.nspname AS schema_name,
    relation.relname AS table_name,
    constraint_row.conname,
    constraint_row.contype,
    pg_catalog.pg_get_constraintdef(constraint_row.oid, true) AS definition,
    constraint_row.convalidated
FROM pg_catalog.pg_constraint AS constraint_row
JOIN pg_catalog.pg_class AS relation
  ON relation.oid = constraint_row.conrelid
JOIN pg_catalog.pg_namespace AS namespace
  ON namespace.oid = relation.relnamespace
WHERE namespace.nspname = 'public'
  AND relation.relname IN (
      'organizations', 'organization_memberships', 'teams',
      'team_memberships', 'knowledge_documents',
      'knowledge_document_versions', 'knowledge_review_events',
      'organization_platform_events'
  )
ORDER BY relation.relname, constraint_row.conname;
```

```sql
SELECT
    namespace.nspname AS schema_name,
    relation.relname AS table_name,
    relation.relrowsecurity AS rls_enabled,
    relation.relforcerowsecurity AS rls_forced,
    pg_catalog.pg_get_userbyid(relation.relowner) AS relation_owner
FROM pg_catalog.pg_class AS relation
JOIN pg_catalog.pg_namespace AS namespace
  ON namespace.oid = relation.relnamespace
WHERE namespace.nspname = 'public'
  AND relation.relname IN (
      'organizations', 'organization_memberships', 'teams',
      'team_memberships', 'knowledge_documents',
      'knowledge_document_versions', 'knowledge_review_events',
      'organization_platform_events'
  )
ORDER BY relation.relname;
```

```sql
SELECT
    schemaname,
    tablename,
    policyname,
    permissive,
    roles,
    cmd,
    qual,
    with_check
FROM pg_catalog.pg_policies
WHERE (schemaname = 'public' AND tablename IN (
          'organizations', 'organization_memberships', 'teams',
          'team_memberships', 'knowledge_documents',
          'knowledge_document_versions', 'knowledge_review_events',
          'organization_platform_events'
      ))
   OR (schemaname = 'storage' AND tablename = 'objects')
ORDER BY schemaname, tablename, policyname;
```

```sql
SELECT schemaname, tablename, indexname, indexdef
FROM pg_catalog.pg_indexes
WHERE schemaname = 'public'
  AND tablename IN (
      'organization_memberships', 'knowledge_documents',
      'knowledge_document_versions', 'knowledge_review_events',
      'organization_platform_events'
  )
ORDER BY tablename, indexname;
```

### 1.3 Effective privileges and security-definer review

Run the table privilege matrix only after confirming the three Supabase roles exist:

```sql
SELECT
    role_row.rolname,
    table_row.table_name,
    privilege_row.privilege_type,
    CASE
        WHEN relation_row.relation_id IS NOT NULL THEN has_table_privilege(
            role_row.oid,
            relation_row.relation_id,
            privilege_row.privilege_type
        )
        ELSE NULL
    END AS effective_privilege
FROM pg_catalog.pg_roles AS role_row
CROSS JOIN (VALUES
    ('public', 'knowledge_documents'),
    ('public', 'knowledge_document_versions'),
    ('public', 'knowledge_review_events'),
    ('public', 'organization_platform_events')
) AS table_row(schema_name, table_name)
CROSS JOIN LATERAL (
    SELECT pg_catalog.to_regclass(
        format('%I.%I', table_row.schema_name, table_row.table_name)
    ) AS relation_id
) AS relation_row
CROSS JOIN (VALUES
    ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'),
    ('TRUNCATE'), ('REFERENCES'), ('TRIGGER')
) AS privilege_row(privilege_type)
WHERE role_row.rolname IN ('anon', 'authenticated', 'service_role')
ORDER BY role_row.rolname, table_row.table_name, privilege_row.privilege_type;
```

Column grants need a separate check; table-level privileges alone do not describe the KB processing/update boundary:

```sql
SELECT
    role_row.rolname,
    column_row.table_name,
    column_row.column_name,
    privilege_row.privilege_type,
    CASE
        WHEN pg_catalog.to_regclass(
            format('public.%I', column_row.table_name)
        ) IS NOT NULL
        AND EXISTS (
            SELECT 1
            FROM pg_catalog.pg_attribute AS attribute_row
            WHERE attribute_row.attrelid = pg_catalog.to_regclass(
                format('public.%I', column_row.table_name)
            )
              AND attribute_row.attname = column_row.column_name
              AND NOT attribute_row.attisdropped
        ) THEN has_column_privilege(
            role_row.oid,
            pg_catalog.to_regclass(
                format('public.%I', column_row.table_name)
            ),
            column_row.column_name,
            privilege_row.privilege_type
        )
        ELSE NULL
    END AS effective_privilege
FROM pg_catalog.pg_roles AS role_row
CROSS JOIN (VALUES
    ('knowledge_documents', 'status'),
    ('knowledge_documents', 'updated_at'),
    ('knowledge_documents', 'title'),
    ('knowledge_document_versions', 'processing_status'),
    ('knowledge_document_versions', 'extracted_data'),
    ('knowledge_document_versions', 'processing_error'),
    ('knowledge_document_versions', 'approval_status'),
    ('knowledge_document_versions', 'approved_by'),
    ('knowledge_document_versions', 'approved_at'),
    ('knowledge_document_versions', 'review_notes'),
    ('knowledge_review_events', 'action'),
    ('knowledge_review_events', 'notes')
) AS column_row(table_name, column_name)
CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('REFERENCES')) AS privilege_row(privilege_type)
WHERE role_row.rolname IN ('anon', 'authenticated', 'service_role')
ORDER BY role_row.rolname, column_row.table_name, column_row.column_name,
         privilege_row.privilege_type;
```

```sql
SELECT
    namespace.nspname AS schema_name,
    procedure.proname,
    pg_catalog.pg_get_function_identity_arguments(procedure.oid) AS arguments,
    pg_catalog.pg_get_userbyid(procedure.proowner) AS function_owner,
    procedure.prosecdef AS security_definer,
    procedure.proconfig AS function_settings,
    role_row.rolname,
    has_function_privilege(role_row.oid, procedure.oid, 'EXECUTE') AS can_execute
FROM pg_catalog.pg_proc AS procedure
JOIN pg_catalog.pg_namespace AS namespace
  ON namespace.oid = procedure.pronamespace
CROSS JOIN pg_catalog.pg_roles AS role_row
WHERE namespace.nspname = 'public'
  AND procedure.proname IN (
      'prevent_knowledge_review_event_mutation',
      'review_knowledge_document_version',
      'delete_knowledge_document_if_unversioned',
      'get_organization_platform_metrics'
  )
  AND role_row.rolname IN ('anon', 'authenticated', 'service_role')
ORDER BY procedure.proname, arguments, role_row.rolname;
```

The query above checks the named Supabase roles. `PUBLIC` is not a row in `pg_roles`; inspect it in the function ACL separately:

```sql
SELECT
    procedure.proname,
    pg_catalog.pg_get_function_identity_arguments(procedure.oid) AS arguments,
    CASE
        WHEN function_acl.grantee = 0 THEN 'PUBLIC'
        ELSE COALESCE(grantee.rolname, function_acl.grantee::text)
    END AS grantee,
    function_acl.privilege_type,
    function_acl.is_grantable
FROM pg_catalog.pg_proc AS procedure
JOIN pg_catalog.pg_namespace AS namespace
  ON namespace.oid = procedure.pronamespace
CROSS JOIN LATERAL pg_catalog.aclexplode(
    COALESCE(
        procedure.proacl,
        pg_catalog.acldefault('f', procedure.proowner)
    )
) AS function_acl
LEFT JOIN pg_catalog.pg_roles AS grantee
  ON grantee.oid = function_acl.grantee
WHERE namespace.nspname = 'public'
  AND procedure.proname IN (
      'prevent_knowledge_review_event_mutation',
      'review_knowledge_document_version',
      'delete_knowledge_document_if_unversioned',
      'get_organization_platform_metrics'
  )
ORDER BY procedure.proname, arguments, grantee;
```

Record each `SECURITY DEFINER` owner and its effective table privileges. The exact least-privileged owner for the KB functions remains unresolved until a database owner verifies the role and changes ownership through the approved migration process.

### 1.4 Storage bucket and policies

```sql
SELECT id, name, public, file_size_limit, allowed_mime_types
FROM storage.buckets
WHERE id = 'company-knowledge' OR name = 'company-knowledge';
```

Use the `pg_policies` query above for every `storage.objects` policy. Review all policies, not only names containing `company-knowledge`, for wildcard bucket access and client-role grants. Do not change or delete an existing bucket or policy during the read-only preflight.

### 1.5 Migration/object collision and ownership inventory

Before any migration is authored or run, the database owner must identify existing relations, function signatures, owners, triggers, migration ledger, and default ACLs. The proposals intentionally abort on object-name collisions; `CREATE IF NOT EXISTS` is not a substitute for confirming a matching schema.

```sql
SELECT
    namespace.nspname AS schema_name,
    relation.relname AS relation_name,
    relation.relkind,
    pg_catalog.pg_get_userbyid(relation.relowner) AS owner
FROM pg_catalog.pg_class AS relation
JOIN pg_catalog.pg_namespace AS namespace
  ON namespace.oid = relation.relnamespace
WHERE namespace.nspname IN ('public', 'storage')
  AND relation.relname IN (
      'knowledge_documents', 'knowledge_document_versions',
      'knowledge_review_events', 'organization_platform_events'
  )
ORDER BY namespace.nspname, relation.relname;
```

Do not output table rows, document contents, Auth user details, JWTs, Storage object names, or credentials as evidence. A row count or object catalog is sufficient for this gate.

## 2. Staging test sequence after owner approval

Only after a reviewed migration is applied to staging by the database owner:

1. Re-run the catalog, RLS, policy, column grant, function owner, and function execute checks above.
2. Verify active organization/membership resolution; verify inactive organization, inactive/suspended membership, inactive team, missing status fields, and unexpected values fail closed.
3. Use separate Org A and Org B test identities to verify document listing, detail, history, review events, approval, rejection, retirement, upload, download, and cleanup never cross tenant boundaries.
4. Verify a Viewer cannot upload, approve, reject, retire, read audit history, or download unapproved/failed/retired content. Verify non-admin downloads require completed + approved versions.
5. In a transaction-backed test environment, race approval and rejection on one version; exactly one decision and one audit event may commit. Inject review-event insertion failure and verify the version decision rolls back.
6. Attempt ordinary `service_role` updates to `approval_status`, `approved_by`, `approved_at`, and `review_notes`; they must fail. Verify only the approved processing-result columns are directly writable.
7. Verify an inactive/non-member actor cannot invoke the cleanup RPC and cannot delete another creator's document. Verify cleanup preserves a versioned document and removes only the actor's own unversioned document.
8. Verify Storage bucket privacy, file-size/MIME configuration, exact four-segment path behavior, existing bucket preservation, no update policy, and denied direct `anon`/`authenticated` access. Do not use real customer files.
9. Verify idempotent platform outcomes require a unique key, private intake visibility and 90-day cleanup are org-scoped, canonical linking is idempotent, and cross-organization reads/writes remain isolated. Test the approved model in [platform-opportunity-ownership-decision-brief.md](./platform-opportunity-ownership-decision-brief.md) only after owner-approved staging migration.
10. Verify route middleware still returns `503` for `/knowledge` and `/platforms`; do not remove blocks as part of these tests.

## 3. Route activation gate

No route activation is authorized by this package. Before separate approval:

- Confirm schema and ownership from the owner-run preflight; resolve every mismatch rather than inferring it from repository files.
- Confirm SQL syntax and privileges on the target PostgreSQL/Supabase version using the approved staging migration process; local static tests do not validate PostgreSQL.
- Confirm the exact least-privileged `SECURITY DEFINER` owner role and function ACLs.
- Complete the platform ownership, retention, visibility, and deletion decisions.
- Review the API role matrix, upload resource limits, error handling, Storage boundary, and cross-organization tests.
- Obtain explicit database-owner and project-owner approval to register a router and later remove its path from `UNAVAILABLE_FEATURE_PATHS`.
- Roll out one route family at a time with a route-block rollback procedure.
