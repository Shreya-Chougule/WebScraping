# ScrapeScout Local PostgreSQL Staging — Readiness and Setup

**Status: candidate migration chain and local persistence probes validated; persistent hosted application staging is NOT READY.** On December 8, PostgreSQL 17.12 was run in a disposable cluster bound only to `127.0.0.1`. A fresh database received migrations `20261207_01`, `20261207_03`–`20261207_05`, and `20261208_06`–`20261208_12`; deferred optional migration `20261207_02` was omitted. The transaction workflow passed and rolls its records back. A separate two-session workflow passed assignment exclusivity and concurrent pricing-request idempotency checks and committed only synthetic rows to its disposable database. Direct SQL assertions covered communication, follow-ups, deals, proposals, pricing, notifications, assistant records, scheduling, permissions, ownership, versioning, audit and rollback. These results validate candidate PostgreSQL behavior against synthetic Supabase-shaped catalog objects only. They do not validate hosted Supabase Auth, PostgREST, Storage, or live grants/RLS. No live Supabase, Windows service, system PATH, or existing non-test database was changed. This document is not database-owner approval.

## Environment findings

Initial environment check, December 6, 2026:

- The current directory, Git root, branch, and expected baseline matched:
  `C:\Users\Admin\Desktop\WebScraping-security-integration`,
  `integration/security-reconciliation`, and
  `6324e30757a4b7ffbcad6ecb73e99df28b3ceac5`. Existing modified and untracked
  work was preserved.
- At that time, `psql`, `pg_isready`, `postgres`, `initdb`, and `pg_ctl` were not on PATH. Later verification located PostgreSQL 17.12 binaries outside PATH and used them only for a disposable synthetic cluster.
- Common PostgreSQL install directories, relevant Windows services, and
  PostgreSQL uninstall-registry entries were not found. This does not exclude
  an arbitrary custom installation directory outside the checked locations.
- Docker, Podman, WSL, Scoop, and `winget` were not available. Chocolatey
  2.5.1 is installed, but its local package list contains no PostgreSQL
  package.
- The current PowerShell process is **not elevated**. This does not prove
  whether the signed-in account can approve elevation.
- No Compose file, `.env` file/template, PostgreSQL driver, or direct
  PostgreSQL repository configuration was found. The backend currently creates
  its database client using the Supabase SDK over HTTP; a local PostgreSQL
  server alone is not a drop-in backend database.

## Current local validation and remaining setup

### December 8, 2026 candidate schema run

The candidate migrations were applied to a new disposable database on the
loopback-only PostgreSQL 17.12 cluster. The test database was seeded with
synthetic role names and only the catalog-shaped `public`/`auth` schema needed
by the existing proposals. The optional global default-function ACL migration
was not included. The workflow script uses synthetic identities, performs
cross-organization FK and notification checks, tests explicit capability
pricing review/self-approval denial, verifies transaction rollback and direct
API/service-role privilege boundaries, and rolls all workflow rows back.

Exact local invocation after creating/seeding an empty synthetic database:

```powershell
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '55487'
$env:PGUSER = 'postgres'
# Create a unique empty disposable database first, then seed only its synthetic
# Supabase-shaped catalog with tests/database/seed_synthetic_supabase_catalog.sql.
$migrations = @(
  'migrations/20261207_01_public_api_security_hardening.sql',
  'migrations/20261207_03_identity_organizations_teams.sql',
  'migrations/20261207_04_opportunity_qualification.sql',
  'migrations/20261207_05_company_knowledge_base.sql',
  'migrations/20261208_06_business_operations_persistence.sql',
  'migrations/20261208_07_notifications_assistant_scheduling.sql',
  'migrations/20261208_08_contacts_templates_persistence.sql',
  'migrations/20261208_09_deals_proposals_persistence.sql',
  'migrations/20261208_10_followups_persistence.sql',
  'migrations/20261208_11_communication_pricing_persistence.sql',
  'migrations/20261208_12_business_detail_lifecycle.sql'
)
foreach ($migration in $migrations) {
  & 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -X -q -v ON_ERROR_STOP=1 `
    -d <disposable_database_name> -f $migration
  if ($LASTEXITCODE -ne 0) { throw "Migration failed: $migration" }
}
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -X -q -v ON_ERROR_STOP=1 `
  -d <disposable_database_name> -f tests/database/candidate_persistence_workflow.sql
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -X -q -v ON_ERROR_STOP=1 `
  -v task1_port=55487 -v task1_database=<disposable_database_name> `
  -d <disposable_database_name> -f tests/database/concurrent_persistence_workflow.sql
```

The database name must be one created specifically for this test; confirm
`inet_server_addr()` is loopback and the database name is the intended
disposable target before executing the script. Do not point this command at
Supabase or any shared/local application database. Seed only the empty test
database before applying migrations:

```powershell
& 'C:\Program Files\PostgreSQL\17\bin\psql.exe' -X -q -v ON_ERROR_STOP=1 `
  -h 127.0.0.1 -p 55487 -U postgres -d <disposable_database_name> `
  -f tests/database/seed_synthetic_supabase_catalog.sql
```

These candidate files are
reviewable and were tested locally; hosted owner/catalog approval remains
required.

The following was verified against an isolated synthetic PostgreSQL 17.12
cluster seeded only with synthetic roles, tables, ACLs, defaults, Auth-shaped
tables, and a no-op event trigger matching the reviewed catalog shape:

- `migrations/20261207_01_public_api_security_hardening.sql` completed in a
  transaction and passed its postcondition assertions.
- `migrations/20261207_02_global_function_default_public_execute.sql` was
  deliberately omitted; it is an optional cross-schema change and was not
  executed in this validation.
- `migrations/20261207_03_identity_organizations_teams.sql` created the
  identity/team schema and restricted transactional RPCs. Synthetic invitation,
  acceptance, membership change, revocation, audit, and ACL assertions passed.
- `migrations/20261207_05_company_knowledge_base.sql` created the reviewed
  repository schema. A synthetic completed-version approval and its audit event
  committed together; a cross-organization review attempt was rejected.
- The temporary server was stopped after these checks. This does not test hosted
  Supabase behavior, managed-role constraints, actual PostgREST exposure,
  Storage, or any production data/schema. No migration was run against Supabase.

A durable local application environment remains unavailable: the backend uses
the Supabase SDK over HTTP, and no safe local database-backed application
configuration or approved production schema exists. Do not use local synthetic
cluster credentials with the application.

## Installation guidance for a persistent local environment

The official PostgreSQL Windows download page directs users to EDB's
interactive Windows installer:

<https://www.postgresql.org/download/windows/>

No installer was downloaded or launched. Installing the server requires
administrator approval and may create or modify a Windows service. Do not
approve those machine changes implicitly. The minimal next action is for an
authorized Windows administrator to review that official page and explicitly
approve installation of a local-only PostgreSQL server. If the installer
proposes a service or any network listener beyond loopback, stop and obtain
approval for that specific change before accepting it.

If installation is approved, use a dedicated local port such as `55432`, bind
only to `127.0.0.1`/localhost, and use a local-only password that is not stored
in the repository. Do not install extra packages such as StackBuilder unless
separately required and approved. No production or Supabase credentials are
needed for an empty local database.

## Empty database creation and verification

After an approved installation, set the binary directory to the installed
version. Replace `<major>` with the actual installed version; do not add it to
the system PATH just for this workflow:

```powershell
$pgBin = 'C:\Program Files\PostgreSQL\<major>\bin'
& "$pgBin\pg_isready.exe" -h 127.0.0.1 -p 55432 -U postgres
```

Only if the local server reports ready, create the dedicated database. The
password is prompted interactively and must not be put in a command, script,
`.env` file, or Git:

```powershell
& "$pgBin\createdb.exe" -h 127.0.0.1 -p 55432 `
  -U postgres -W -T template0 scrapescout_local_integration
```

Verify that the target is local and has the expected name:

```powershell
& "$pgBin\psql.exe" -h 127.0.0.1 -p 55432 `
  -U postgres -d scrapescout_local_integration -W `
  -c "SELECT current_database(), inet_server_addr(), inet_server_port();"
```

Example connection variables for PostgreSQL CLI tools only:

```powershell
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '55432'
$env:PGDATABASE = 'scrapescout_local_integration'
$env:PGUSER = 'postgres'
```

Do not set `PGPASSWORD`; use the tools' interactive password prompt. These
variables do not configure the application: its current persistence client is
the Supabase HTTP client, not a PostgreSQL driver.

## Data, migrations, and tenant-isolation boundary

- The project owner authorized migration execution only in disposable, loopback-only PostgreSQL databases with synthetic data. The candidate chain in the December 8 validation section was tested under that authorization. This is not approval to run it on a shared local database or hosted Supabase.
- Candidate migrations `20261207_01`, `20261207_03` through `20261207_05`, and `20261208_06` through `20261208_12` were applied to a fresh synthetic database. The optional cross-schema migration `20261207_02_global_function_default_public_execute.sql` was not run.
- The legacy [Member 4 draft migration](../migrations/06_business_operations.sql) remains guarded by `member4_business_operations_migration_not_approved` and was not executed. Keep that guard intact.
- Synthetic `auth.users`, role names, ACLs, and a no-op event trigger exist only to exercise candidate SQL locally. Plain PostgreSQL does not provide Supabase Auth, PostgREST, or Storage. These fixtures do not validate hosted identity mapping, API exposure, RLS behavior under managed roles, or Storage policy behavior.
- Direct SQL migration tests establish local constraint, transaction, permission, idempotency, and concurrency behavior. Python repository tests use injected Supabase-compatible clients. Neither test type replaces hosted validation. See the [Member 4 decision register](./member-4-phase2-owner-decision-register.md) and [coordinated migration plan](./coordinated-supabase-migration-plan.md) for work that remains gated on Task 2.
## Teardown

The safest initial teardown is to drop only the specifically named empty test
database, leaving the PostgreSQL installation and cluster untouched. Run this
only after confirming the target name and that no wanted synthetic test data
remains; the tool prompts before dropping:

```powershell
& "$pgBin\dropdb.exe" -h 127.0.0.1 -p 55432 `
  -U postgres -W -i `
  scrapescout_local_integration
```

Do not use force-disconnect options, recursively delete a data directory, or
remove a Windows service as part of routine database teardown. Any such
machine-level cleanup needs separate explicit approval.

## Task 1 local verification and remaining hosted validation

**Local candidate database validation passed; hosted backend staging is not ready.**
The local SQL probes execute database functions directly, and Python repository
tests use injected Supabase-compatible fakes. No local PostgREST service is
installed, so repository HTTP-adapter behavior against PostgREST and complete
service workflows through that HTTP client remain for Task 2 hosted validation.
The local assignment race probe verified one current owner wins a two-session
race; concurrent pricing approval requests with the same idempotency key return
one durable record. These tests do not demonstrate hosted RLS, Auth identity
mapping, Storage policy behavior, or Supabase-managed role semantics.

The concurrent workflow leaves only synthetic rows in its specifically named
disposable database; discard that database after testing. Never point either
workflow at a shared local database or Supabase.
