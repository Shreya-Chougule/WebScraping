# ScrapeScout — Coordinated Supabase Security, Organization & Knowledge Base Migration Plan

**Status:** Design and coordination plan only — **NOT EXECUTED** and **NOT PRODUCTION-READY**.

**Implementation update (December 8, 2026):** The Project Owner has approved
the local business/architecture decisions in the Member 4 owner-decision
register addendum. Candidate files `20261207_04` and `20261208_06` through
`20261208_10` now cover opportunity/qualification, business records,
notifications/assistant/schedule configuration, contact/template mutations,
deal/proposal lifecycle RPCs, and follow-up/reminder/escalation persistence.
The complete ordered candidate sequence was applied on December 8 to a new
disposable local PostgreSQL 17.12 database; the existing synthetic workflow
also passed. The workflow does not directly exercise migration 08–10 RPCs, and
the newly added persistence adapters are partial slices rather than full
service wiring. This does not change the execution status above: no live
Supabase SQL has run, no hosted catalog has been refreshed for execution, and
production routes remain gated.

**Scope:** Reconciles the related security and migration proposals into one dependency-ordered execution plan:
- [Supabase Grants & RLS Hardening Proposal](supabase-security-hardening-proposal.md)
- [Organization & Membership Migration Proposal](organization-membership-migration-proposal.md)
- [Knowledge Base Schema Proposal](../backend/src/knowledge/proposals/06_company_knowledge_base.sql) and [Knowledge Base Storage Proposal](../backend/src/knowledge/proposals/storage_company_knowledge_policies.sql)
- [Organization-Scoped Platform Events Proposal](../backend/src/platforms/proposals/01_organization_platform_events.sql)
- [Member 4 Business Operations Tenant Schema Proposal](member-4-tenant-schema-proposal.md)
- [Local PostgreSQL Staging Readiness and Setup](local-postgresql-staging.md)

> **Important:** No SQL has been executed against any live or staging Supabase database by this review. The owner supplied a complete 1,570-row metadata-only PostgreSQL 17.11 catalog CSV, independently parsed on 2026-12-07. Those are snapshot facts, not current guarantees. Refresh the catalog and rehearse the reviewed security migration in an isolated environment before any owner-approved execution; do not query application rows as part of the catalog refresh.

---

## 1. Executive Summary and Current Readiness Verdict

### Readiness Verdict: **NOT SAFE FOR PRODUCTION YET (Design Reconciled; Implementation, Staging Validation & Owner Approvals Pending)**

| Readiness Dimension | Current Status |
|---|---|
| Documentation / architecture reconciliation | **Documentation/design complete** (with explicit **OPEN DECISION** items marked in §15) |
| Backend fail-closed auth, JWKS, membership resolver, route blocking, & isolated KB services | **Locally implemented and tested** (unit/integration tests use mocks/in-memory stores; no live DB) |
| Local PostgreSQL test instance | **Available**; the security proposal was tested in an isolated synthetic PostgreSQL 17.12 cluster; no existing database was altered |
| Live/staging PostgreSQL catalog baseline & backup verification | **Catalog snapshot supplied; fresh pre-execution audit and backup/restore verification still require database-owner approval** |
| DDL/DML migrations (Phases 1–3) & Storage provisioning | **Requires database-owner approval** & **staging execution and validation** |
| Invitation, team-management, and org-scoped opportunity APIs (Phase 4) | **Not implemented / blocked** |
| Knowledge Base HTTP router (Phase 4) | **Implemented locally with mocked tests; unregistered and blocked** |
| Platform API authorization and persistent-event preparation | **Implemented locally with mocked tests; `/platforms` remains unregistered and blocked** |
| Member 4 tenant schema | **Review-only proposal prepared; narrow application-domain corrections and schema-neutral context/repository contracts implemented locally; canonical opportunity, role/team, audit, and database-owner decisions remain open; no executable migration approved** |

### Key Cross-Proposal Findings Resolved in This Plan
1. **Authentication & bootstrap deadlock risk:** In `AUTH_MODE=supabase`, `backend/auth.py` and `backend/organization_membership.py` fail closed unless the confirmed `auth.users` identity has **both** a `public.users` row (with `id`, `email`, `full_name`, `created_at`) and **exactly one** `active` `organization_memberships` row, while `POST /auth/register` returns `503`. The first owner cannot self-register through the API and must be bootstrapped through a controlled database-owner procedure after its schema and identity checks are approved.
2. **`public.users` schema mismatch:** The supplied catalog metadata reports UUID `id` with a generated default, unique/non-null `email`, non-null `hashed_password`, and `full_name`/`created_at`; it reports no Auth-user FK. The role CHECK literals are redacted in the export, and user/Auth rows were not queried. `backend/organization_membership.py` selects `id,email,full_name,created_at`; the legacy registration path inserts a lowercase role and no password hash. Reconcile the constraint and profile transition only after a refreshed catalog and external-consumer review.
3. **Audit-actor contradiction fixed:** `membership_audit` previously required `actor_user_id REFERENCES auth.users(id)` while requiring owner bootstrap not to attribute the event to the target owner. The reconciled schema adds `actor_type IN ('user', 'system_operator')` and `actor_label` so system-operator bootstrap events record the approved operator/ticket without fabricating an Auth FK.
4. **Knowledge Base & Storage defects fixed:**
   - Replaced `ON DELETE CASCADE` on `knowledge_document_versions` and `knowledge_review_events` with `ON DELETE RESTRICT` so audit history cannot be cascade-deleted (`delete_knowledge_document_if_unversioned` remains functional because it deletes only when zero versions exist).
   - Replaced table-wide `UPDATE` with exact column grants: document retirement may update only `status, updated_at`; processing may update only `processing_status, extracted_data, processing_error`; document and version inserts are column-scoped and rely on DB defaults for active/pending workflow states; `knowledge_review_events` has no direct insert/update/delete grant and an append-only trigger blocks every role.
   - Approval/rejection remains atomic with review-event insertion in `review_knowledge_document_version`. The RPC re-validates non-null parameters and requires `p_actor_id` to have `organization_memberships.status='active'` and `role='admin'` in `p_organization_id`. Unversioned cleanup now requires an active member who created the target document. Both SECURITY DEFINER functions have fixed empty `search_path`, schema-qualified data references, restricted execute grants, and an unresolved exact least-privileged owner that must be established by the database owner.
   - Added organization-membership composite FKs for document creators, version uploaders/approvers, and review actors, in addition to the `public.organizations(id)` and `auth.users(id)` FKs. These enforce organization relationship but do not replace active-status/role authorization checks.
   - The KB SQL proposal now checks identity dependencies and object-name collisions before creating objects; it no longer silently reuses same-named tables/functions with `IF NOT EXISTS`/`CREATE OR REPLACE`. The proposal still requires owner-run PostgreSQL syntax/privilege validation.
   - Replaced `storage.buckets` `ON CONFLICT (id) DO UPDATE` with `ON CONFLICT (id) DO NOTHING` plus an explicit configuration assertion block so an existing bucket is never silently mutated. Storage policy names are collision-checked; the proposal no longer drops or replaces same-named policies without review. Select/insert/delete policies use consistent segment trimming, filename, traversal, backslash, control-character, and PDF/DOCX checks.
   - Clarified that `service_role` bypasses Storage RLS, making FastAPI `CurrentUser.organization_id` + `KnowledgeStorageService` the authoritative tenant boundary. Storage upload/download/delete now require organization context and reject missing, malformed, or mismatched paths; handlers must derive it from verified `CurrentUser`, never request fields.
   - Added configurable PDF/DOCX page, extracted-text, ZIP expansion/entry-count, and parser-timeout limits in `backend/src/knowledge/document_processor.py`. The new Knowledge Base router uses verified `CurrentUser` identity only, caps document listing, reads uploads in bounded chunks, closes multipart files on every endpoint outcome, hides Storage paths, restricts review/audit/retirement to Admins, and permits non-admin downloads only for completed approved versions of active documents. `python-multipart` is declared for the route. None of this unblocks `/knowledge`; deployment schema verification and staging validation remain required.
5. **Platform API and persistence preparation:**
   - The approved canonical opportunity model uses shared `projects` records plus
     organization-specific `organization_opportunity_associations`.
   - Private manual intake is stored through the proposed
     `manual_opportunity_intakes` table and explicit Admin linking/publishing
     workflow. Raw contact and client fields are excluded from intake payloads.
   - Unlinked intake expires at 90 days; cleanup deletes payload content and
     preserves only minimal `manual_opportunity_audit_events` metadata.
   - Every platform router handler now requires `require_authenticated` plus the `CurrentUser` membership context produced by the active organization resolver. Reads require a valid organization membership; organization-wide outcome recording and manual intake require `admin`. Team Manager writes remain denied because the platform records have no team scope.
   - Platform outcomes and manual-intake snapshots use a proposed `organization_platform_events` table, with organization and composite organization/member foreign keys, append-only grants, mandatory unique idempotency keys, collision-aborting preflight, and an organization-filtered metrics RPC. The service derives `organization_id` and `actor_id` only from `CurrentUser`; it never reads tenant or actor IDs from request payloads. A partial batch write failure returns `503`, and retry uses idempotency keys.
   - Manual platform-event payloads are now removed. The approved canonical opportunity model uses private `manual_opportunity_intakes`, shared `projects`, organization-specific associations, a 90-day unlinked retention period, and Admin-only audit history. The implementation is local and proposal-only; migration execution and staging validation remain pending. Record details are in [platform-opportunity-ownership-decision-brief.md](./platform-opportunity-ownership-decision-brief.md).
   - `/platforms` remains unregistered and blocked in all modes. Capability/performance routes, authorization gates, persistence, the migration proposal, and mocked tests do not by themselves authorize exposure or staging use.
   - Provider status remains honest: Truelancer has the only implemented automated discovery adapter; Upwork, Freelancer.com, PeoplePerHour, Guru, and Malt remain manual-only. No outreach automation is represented as implemented.
6. **Member 4 application-domain corrections (local only):**
   - Follow-up approval actor identity is taken from a typed context derived from verified `CurrentUser`; request-body actor overrides are rejected, and only Admin/Employee roles may approve. Proposal acceptance records its own event and does not close a linked deal; an explicit authorized close is required for Won/Lost.
   - `QualifiedOpportunityInfo` now distinguishes `opportunity_association_id` from optional shared `source_project_id`; assignment and follow-up eligibility require the approved canonical association state. A schema-neutral tenant context/repository protocol is present, but not connected to Member 4 services or a production adapter.
   - Legacy Member 4 records and methods still use `project_id` for opportunity relationships. The historical unscoped Supabase assignment adapter now fails closed at construction. A test-only organization-scoped contract adapter exists, but does not prove service integration or database isolation. These application changes do not resolve parent keys, RLS/grants, transaction/RPC design, privacy, or persistence approval. Member 4 remains blocked and unregistered.
   - Additional schema-neutral follow-up work adds fail-closed Team Manager scope, a separate `CurrentUser.member_team_ids` projection for validated Employee memberships, and membership dependencies on each independently mountable Member 4 router. The test-only tenant repository contract/adapter checks same-tenant parent references and role-specific team scope; the organization-bound approved-Knowledge-Base adapter and channel-aware conversation/message idempotency behavior remain local interfaces/adapters. Focused tests cover these local behaviors only. They do not prove persistent tenant isolation, provider-thread uniqueness, global cross-opportunity opt-out, complete Member 4 service authorization, or transactional atomicity; the owner decision register remains unsigned.

---

## 2. Verified Local Implementation Facts vs. Historical Owner-Supplied Database Findings

### A. Verified Local Implementation Facts (Observed in Repository)
- **Authentication & configuration (`backend/auth.py`, `backend/supabase_jwt.py`, `backend/supabase_auth_http.py`):**
  - `validate_auth_configuration()` requires explicit `ENVIRONMENT`/`APP_ENV`; `staging` and `production` force `AUTH_MODE=supabase`. `production` further requires `AUTH_REQUIRED=true`, `ALLOW_GUEST_AUTH != true`, `SUPABASE_ANON_KEY`, and HTTPS `FRONTEND_ORIGINS`.
  - `validate_supabase_access_token()` verifies ES256 tokens against JWKS (`iss`, `aud`, `exp`, `sub`, `verify_nbf=True`), rejecting HS256 and missing/invalid claims.
  - `POST /auth/login` in `supabase` mode calls Supabase Auth `/auth/v1/token?grant_type=password` using `SUPABASE_ANON_KEY` (never `SUPABASE_SERVICE_ROLE_KEY`), requires `email_confirmed_at` or `confirmed_at`, calls `resolve_membership_context()`, and returns the Supabase access token (never a refresh token).
  - `POST /auth/register` in `supabase` mode fails closed with HTTP `503`.
  - `POST /auth/logout` calls Supabase `/auth/v1/logout` and reports that the existing JWT remains valid until expiration.
- **Membership resolver (`backend/organization_membership.py`):**
  - `resolve_membership_context(client, user_id)` queries `users` (`id,email,full_name,created_at`), verifies profile `id` equals the verified Auth subject and requires non-empty `email` (checked in `auth.py`), queries `organization_memberships` (`id,organization_id,user_id,role,status` where `status='active'`), requires exactly one row with a non-empty membership ID, normalizes `role` to `admin | employee | team_manager | viewer`, and for `team_manager` selects and validates `team_id,organization_id,user_id,status,role` for every active manager row.
  - The resolver additionally verifies `organizations.status = 'active'` and each managed `teams.status = 'active'`, with exact row/user/org/status checks and generic fail-closed errors. Profile listing also requires an active organization.
  - **Deployment gate:** These checks implement the proposal's `organizations.status IN ('active','inactive')`, `organization_memberships.status IN ('active','inactive','suspended')`, and `teams`/`team_memberships.status IN ('active','inactive')` contract. The proposal is not proof of live schema; verify actual columns and constraints in Phase 0 before enabling Supabase-backed use. Missing status columns fail closed.
- **Route blocking & middleware (`backend/route_security.py`, `backend/main.py`, `render.yaml`):**
  - `UNAVAILABLE_FEATURE_PATHS = ("/platforms", "/knowledge")` are blocked with `503` in **all** environments/modes, and neither `/knowledge` nor `/platforms` routers are registered in `backend/main.py`.
  - In `AUTH_MODE=supabase`, `ProductionAuthMiddleware` blocks `/projects`, `/analytics`, `/sources`, `/keywords`, `/scraping-runs`, `/schedules`, `/notifications`, and `/scrape` with `503`.
  - `backend/main.py` lifespan fails startup (`RuntimeError`) if `SCHEDULER_ENABLED` is enabled in `supabase` mode (`render.yaml` sets `SCHEDULER_ENABLED="false"`).
  - `GET /users` (Admin only) calls `list_organization_profiles(supabase, current_user.organization_id)` when `organization_id` is present.
- **Knowledge Base implementation (`backend/src/knowledge/`):**
  - `models.py`, `repository.py`, `storage_service.py`, `document_processor.py`, `service.py`, and the unregistered `router.py` implement organization-scoped CRUD, immutable versioning, atomic RPC review/cleanup wrappers, `upsert="false"` Storage operations, and bounded, authenticated API routes. Review, audit-history, and retirement are Admin-only; non-admin file downloads require an approved completed version. Tests use in-memory mocks (`tests/test_knowledge_router.py`, `tests/test_knowledge_repository.py`, `tests/test_knowledge_service.py`, `tests/test_storage_service.py`, `tests/test_document_processor.py`).
  - `document_processor.py` enforces a `10 MB` default file limit, PDF/DOCX signature and extension matching, encrypted/malformed-file rejection, a 100-page PDF limit, 1 MiB extracted-text limits, a 10-second parser-worker timeout, and DOCX ZIP limits of 10,000 entries / 50 MiB uncompressed content. Limits are configurable; these local checks do not replace bounded HTTP upload streaming or staging validation.
- **Platform implementation (`backend/src/platforms/`):**
  - The capability registry contains six profiles. Truelancer is the only implemented automated discovery adapter; Upwork, Freelancer.com, PeoplePerHour, Guru, and Malt are manual-only. No platform outreach automation is implemented.
  - Router handlers require authenticated membership context; organization-wide writes are Admin-only. A persistent repository writes append-only outcome events and idempotent organization-scoped manual-intake snapshots. The registry no longer stores mutable in-process performance counters.
  - The service-role client must be explicitly configured; missing persistence returns `503` rather than falling back to process-local state. Tests use an injected fake only.
  - The migration proposals are not executed or PostgreSQL-validated. The approved ownership and retention model is implemented locally in mocked/repository tests, but staging schema, grants, RLS, and route activation remain owner-gated. `/platforms` remains blocked.
- **Tracked SQL migrations (`migrations/` vs. live database):**
  - `migrations/01_auth_and_users.sql` (`users` + `handle_new_user` trigger), `02_notifications.sql` (`notifications`, `notification_reads`), `03_indexes_and_performance.sql`, `04_source_cleanup_and_backfill.sql` (the earlier project-plan snapshot warned about broad deactivation), and `05_scraping_schedules.sql` (`scraping_schedules`) exist in Git, **but tracked files are not proof of live database state**.
  - `migrations/01_auth_and_users.sql` is now explicitly marked a legacy, unapplied draft under the current organization-membership design. Its `handle_new_user` trigger is `SECURITY DEFINER` with a fixed empty search path, but no verified function owner or effective ACL is established. The organization bootstrap proposal explicitly does not install it; do not treat its presence in Git as approval or staging evidence.

### B. Latest Supplied Catalog Snapshot (Metadata Only; Refresh Before Execution)
The project owner supplied `supabase-catalog-private.csv`; all 1,570 rows were parsed locally. It reports PostgreSQL 17.11 and contains metadata, not application records or Auth/profile row counts. Do not publish or commit the private CSV.
- Exactly six public ordinary application tables were present: `duplicate_records`, `keywords`, `projects`, `scraping_runs`, `sources`, and `users`; no additional public view, materialized view, foreign table, or sequence was reported.
- RLS was disabled on `projects`, enabled on the other five, and no public policy rows appeared.
- Effective `anon`, `authenticated`, and `service_role` privileges included the seven reported table rights: `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER` on all six. The CSV did not report a `MAINTAIN` privilege result; the migration separately checks that PostgreSQL 17 privilege is absent after hardening. `service_role` bypasses RLS. No direct column-level ACLs were reported on these six tables.
- Public default ACLs existed for `postgres` and `supabase_admin`; defaults in managed schemas are outside the public hardening script. No public sequences were present.
- One public function, `public.rls_auto_enable()`, was bound to the `ensure_rls` event trigger. No app-table triggers were reported. No direct backend use of `duplicate_records` was found; external consumers must be ruled out before revoking service-role rights.
- `public.users` has UUID `id` with a generated default, no reported Auth FK, unique/non-null email, non-null `hashed_password`, and `full_name`/`created_at` columns. The export queried no Auth or profile records; role-check literals were redacted and remain unverified. `projects.original_url` is unique and two equivalent `source_id` foreign keys exist.
- Only Supabase Auth, Realtime, and Storage migration ledgers appeared; no project ledger was identified. No Storage bucket rows were returned. PostgREST exposed schemas were unavailable in the SQL session.
- This is a supplied metadata snapshot, not a live connection made by this implementation. Refresh it and obtain a restorable backup before any execution.

The owner-review script [20261207_01_public_api_security_hardening.sql](../migrations/20261207_01_public_api_security_hardening.sql) uses exact-object preflight assertions, a per-table service-role matrix, public-schema default-ACL resets, effective-privilege postconditions, and transactional rollback on assertion failure. It passed only an isolated synthetic PostgreSQL 17.12 check; this is not hosted Supabase validation. Global future-function PUBLIC EXECUTE defaults were moved to the separate [20261207_02_global_function_default_public_execute.sql](../migrations/20261207_02_global_function_default_public_execute.sql), which requires separate owner approval because its scope includes future functions in every schema.

### Hosted execution record — 2026-12-08 (supersedes the earlier pending-status statements above)

The owner approved the revised application-scoped recovery gate and forward-only recovery policy. The full Supabase platform restore remains unverified because the archive contains Supabase-managed extensions unavailable in the local PostgreSQL installation. The original verified archive is preserved; the application-scoped restore and eleven-migration restored-data rehearsal passed locally.

The following transactions were executed in order against the owner-confirmed `kpfdhmmocieeejruffuy` project and committed successfully: `20261207_01_public_api_security_hardening.sql`, then `20261207_03_identity_organizations_teams.sql` through `20261207_05_company_knowledge_base.sql`, then `20261208_06_business_operations_persistence.sql` through `20261208_12_business_detail_lifecycle.sql`. Migration 02 and the guarded legacy draft were excluded. The executed migration 01 source had SHA-256 `5D707AD515156812C43A63A50A6333BF821F3DC75AA7BE4A735FF7C936878E7D`.

Read-only hosted postconditions after the batch: all 56 new tenant/application tables plus the six legacy application tables (62 total) have RLS enabled and a policy; all 62 policies deny direct API access. Effective privilege checks found zero anon/authenticated table or column grants across those relations and zero anon/authenticated sequence grants. An audit of the application's security-definer RPCs found zero anon/authenticated EXECUTE privileges; three internal helper/trigger functions intentionally lack direct `service_role` EXECUTE. `service_role` has SELECT on the required application relations except the unused legacy `duplicate_records` table and append-only `manual_opportunity_audit_events`, which is written through guarded functions/triggers. There are zero `supabase_admin`-owned public objects. `postgres` has no public client-role default grants and there are no explicit global default ACL rows. **Residual risk:** the existing broad public-schema default grants owned by internal `supabase_admin` (including DELETE, EXECUTE, INSERT, MAINTAIN, REFERENCES, SELECT, TRIGGER, TRUNCATE, UPDATE and USAGE ACL entries) were intentionally left unchanged because the SQL Editor role is `postgres` and cannot safely alter that internal role. Future `supabase_admin`-owned public objects could inherit those grants. Check object ownership, effective grants, RLS and policies after every Supabase-managed or project schema change; stop and review before adding such an object. The deferred migration 02 also remains unapplied, so PostgreSQL's implicit PUBLIC EXECUTE default for future functions remains; every application RPC migration must continue to revoke PUBLIC execute explicitly.

Read-only API checks: Auth health and Auth JWKS returned HTTP 200; PostgREST and the private bucket metadata endpoint were reachable with the service-role key. The configured `SUPABASE_ANON_KEY` returned HTTP 401 `Invalid API key` from PostgREST and must be refreshed from the confirmed project's current public key before frontend/public-key validation. The existing `company-knowledge` bucket is private, limited to 10 MiB, and allows PDF/DOCX MIME types.

No Auth identity mapping, organization/Admin bootstrap, hosted synthetic business-record write, Storage object upload/deletion, or production route activation was performed. These remain separate owner-approved operations. Production routes stay gated pending those checks. Full Supabase platform recovery is not established by the application-scoped rehearsal.

---

## 3. Final Target Architecture and Trust Boundaries

```text
[React Frontend]
   │  (Supabase Auth JWT via FastAPI; NO direct PostgREST/Storage Data API access;
   │   NO SUPABASE_SERVICE_ROLE_KEY in frontend)
   ▼
[FastAPI Backend + ProductionAuthMiddleware]
   ├── 1. Verify ES256 JWT via Supabase JWKS (`supabase_jwt.py`)
   ├── 2. Resolve profile + exactly 1 active org membership + team scope (`organization_membership.py`)
   ├── 3. Enforce RBAC + route availability gates (`route_security.py`)
   ├── 4. Derive `organization_id`, `actor_id`, `role` strictly from `CurrentUser` (NEVER request body/params)
   └── 5. Query Postgres / Storage using server-only `service_role` client
          │
          ▼  (WARNING: `service_role` BYPASSES PostgreSQL RLS and Storage RLS)
[Supabase PostgreSQL & Storage (`company-knowledge` private bucket)]
   ├── `anon` & `authenticated`: ZERO Data API / table / sequence / RPC / Storage access (`USING (false)` + `REVOKE ALL`)
   ├── `service_role`: Minimum per-table DML + specific RPC `EXECUTE` only (NO `ALL`, `TRUNCATE`, `REFERENCES`, `TRIGGER`)
   └── Integrity enforced by FKs (`ON DELETE RESTRICT`), composite org keys, partial unique indexes, & atomic RPCs
```

### Mandatory Trust Boundaries
1. **Direct Supabase Data API denied:** Neither `anon` nor `authenticated` may read or write any `public.*` table, view, sequence, RPC, or `company-knowledge` Storage object directly.
2. **Server-side tenant enforcement:** Because FastAPI uses `service_role` (which has `BYPASSRLS`), **RLS alone does not isolate tenants for backend queries**. Every tenant-scoped FastAPI query, RPC, and Storage call must filter by `CurrentUser.organization_id` and validate role/team scope.
3. **Auth vs. Profile vs. Authorization separation:** Supabase Auth (`auth.users`) owns credentials only. `public.users` stores non-credential profile fields. `public.organization_memberships` (and `public.team_memberships`) is the sole canonical authorization source.
4. **Shared discovery corpus vs. tenant operational data:** `projects` remains shared discovery data; tenant qualification, scoring, assignment, and deals belong in separate organization-scoped association tables.
5. **Untrusted document data:** Knowledge Base uploads are strictly data (`is_system_instruction: False`), private in Storage, and invisible to outreach/proposals until `processing_status = 'completed'`, `approval_status = 'approved'`, and parent document `status = 'active'`.

---

## 4. Agreed Schema Objects and Relationships

### A. Identity & Organization Foundation (Phase 1)

| Object | Key Columns & Constraints | Foreign Keys & Delete Behavior | Key Indexes |
|---|---|---|---|
| `public.users` (reconciled) | `id UUID PK`, `email TEXT UNIQUE NOT NULL`, `full_name TEXT`, `created_at TIMESTAMPTZ NOT NULL`, `hashed_password TEXT` (nullable after consumer check; retained during transition), `role TEXT CHECK (role IN ('admin','employee','team_manager','viewer'))` (compat only) | `id -> auth.users(id) ON DELETE RESTRICT` | Existing email/PK indexes |
| `public.organizations` | `id UUID PK`, `slug TEXT NOT NULL UNIQUE` (lowercase), `name TEXT NOT NULL`, `status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive'))`, `created_at`, `updated_at` | None (root tenant entity) | Unique `slug` |
| `public.organization_memberships` | `id UUID PK`, `organization_id UUID NOT NULL`, `user_id UUID NOT NULL`, `role TEXT NOT NULL CHECK (role IN ('admin','employee','team_manager','viewer'))`, `status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive','suspended'))`, `invited_by UUID NULL` (only null for `owner_bootstrap`), `created_at`, `updated_at` | `organization_id -> organizations(id) ON DELETE RESTRICT`; `user_id -> auth.users(id) ON DELETE RESTRICT`; `invited_by -> auth.users(id) ON DELETE RESTRICT` | `UNIQUE (organization_id, user_id)`; `UNIQUE (organization_id, id)`; **partial unique `(user_id) WHERE status = 'active'`**; `(user_id, status)`; `(organization_id, status, role)` |
| `public.teams` | `id UUID PK`, `organization_id UUID NOT NULL`, `name TEXT NOT NULL`, `normalized_name TEXT NOT NULL`, `status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive'))`, `created_at`, `updated_at` | `organization_id -> organizations(id) ON DELETE RESTRICT` | `UNIQUE (organization_id, id)`; `UNIQUE (organization_id, normalized_name)` |
| `public.team_memberships` | `id UUID PK`, `organization_id UUID NOT NULL`, `team_id UUID NOT NULL`, `user_id UUID NOT NULL`, `role TEXT NOT NULL CHECK (role IN ('member','manager'))`, `status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive'))`, `assigned_by UUID REFERENCES auth.users(id) ON DELETE RESTRICT`, `created_at`, `updated_at` | Composite `(organization_id, team_id) -> teams(organization_id, id) ON DELETE RESTRICT`; composite `(organization_id, user_id) -> organization_memberships(organization_id, user_id) ON DELETE RESTRICT` | `UNIQUE (team_id, user_id)`; active `(user_id, organization_id, status)` |
| `public.organization_invitations` | `id UUID PK`, `organization_id UUID NOT NULL`, `email TEXT NOT NULL CHECK (email = lower(trim(email)) AND length(email) > 0)`, `role TEXT NOT NULL CHECK (role IN ('employee','team_manager','viewer'))`, `token_digest TEXT NOT NULL UNIQUE`, `status TEXT NOT NULL CHECK (status IN ('pending','accepted','revoked','expired'))`, `expires_at TIMESTAMPTZ NOT NULL`, `invited_by UUID NOT NULL`, `accepted_user_id UUID`, `accepted_at`, `revoked_by UUID`, `revoked_at`, `created_at`, `updated_at` | `organization_id -> organizations(id) ON DELETE RESTRICT`; `invited_by`, `accepted_user_id`, `revoked_by -> auth.users(id) ON DELETE RESTRICT` | **Partial unique `(organization_id, lower(email)) WHERE status = 'pending'`**; `token_digest`; `(status, expires_at)` |
| `public.membership_audit` (append-only) | `id UUID PK`, `organization_id UUID NOT NULL`, `target_membership_id UUID NOT NULL`, `actor_type TEXT NOT NULL CHECK (actor_type IN ('user','system_operator'))`, `actor_user_id UUID`, `actor_label TEXT`, `action TEXT NOT NULL`, `before_values JSONB`, `after_values JSONB`, `correlation_id TEXT`, `created_at TIMESTAMPTZ NOT NULL` + `CHECK` binding `actor_type` to `actor_user_id`/`actor_label` | `organization_id -> organizations(id) ON DELETE RESTRICT`; `target_membership_id -> organization_memberships(id) ON DELETE RESTRICT`; `actor_user_id -> auth.users(id) ON DELETE RESTRICT` | `(organization_id, created_at DESC)`; `(target_membership_id, created_at DESC)`; `(actor_user_id, created_at DESC)` |

### B. Knowledge Base & Storage Objects (Phase 3)

| Object | Key Columns & Constraints | Foreign Keys & Delete Behavior | Minimum `service_role` Grants |
|---|---|---|---|
| `public.knowledge_documents` | `id UUID PK`, `organization_id UUID NOT NULL`, `title TEXT NOT NULL`, `created_by UUID NOT NULL`, `status TEXT CHECK ('active','retired')`, `description`, `category`, timestamps | `organization_id -> organizations(id) ON DELETE RESTRICT`; `created_by -> auth.users(id) ON DELETE RESTRICT`; `UNIQUE (id, organization_id)` | `SELECT, INSERT, UPDATE` (no `DELETE`) |
| `public.knowledge_document_versions` | `id UUID PK`, `document_id UUID NOT NULL`, `organization_id UUID NOT NULL`, `version_number INT >= 1`, `storage_path TEXT NOT NULL UNIQUE`, `original_filename`, `content_type` (PDF/DOCX), `file_size_bytes > 0`, `sha256` (64-hex), `uploaded_by UUID NOT NULL`, `processing_status`, `approval_status`, `extracted_data JSONB`, `processing_error`, `approved_by`, `approved_at`, `uploaded_at`, `review_notes`, 4-segment `storage_path` check, approval/rejection checks | Composite `(document_id, organization_id) -> knowledge_documents(id, organization_id) ON DELETE RESTRICT`; `uploaded_by`, `approved_by -> auth.users(id) ON DELETE RESTRICT`; `UNIQUE (document_id, version_number)`; `UNIQUE (id, document_id, organization_id)` | `SELECT, INSERT, UPDATE` (no `DELETE`) |
| `public.knowledge_review_events` (append-only) | `id UUID PK`, `document_id UUID NOT NULL`, `version_id UUID NOT NULL`, `organization_id UUID NOT NULL`, `actor_id UUID NOT NULL`, `action CHECK ('approved','rejected')`, `created_at`, `notes` (required on `rejected`) | Composite `(version_id, document_id, organization_id) -> knowledge_document_versions(id, document_id, organization_id) ON DELETE RESTRICT`; `actor_id -> auth.users(id) ON DELETE RESTRICT` | `SELECT` only (writes via `SECURITY DEFINER` RPC) |
| RPC `review_knowledge_document_version` | `SECURITY DEFINER`, `SET search_path = ''`, locks parent `FOR SHARE`, updates `approval_status='pending'` atomically, inserts audit row | References above 3 tables | `EXECUTE` for `service_role` only (`REVOKE ALL` from `PUBLIC, anon, authenticated`) |
| RPC `delete_knowledge_document_if_unversioned` | `SECURITY DEFINER`, `SET search_path = ''`, locks parent `FOR UPDATE`, deletes only `WHERE NOT EXISTS` version rows | Compatible with `ON DELETE RESTRICT` | `EXECUTE` for `service_role` only |
| Storage bucket `company-knowledge` | `public = FALSE`, `file_size_limit = 10485760`, `allowed_mime_types = ['application/pdf', '...wordprocessingml.document']`, path `<org>/<doc>/<ver>/<file>` | Managed via FastAPI `KnowledgeStorageService` (`upsert="false"`) | Private bucket; zero `anon`/`authenticated` policies; no `UPDATE` policy |

---

## 5. Migration Phases in Dependency Order

```text
Phase 0: Read-Only Preflight & Backup
   │  (Fresh catalog inventory, owners, ACLs, default ACLs, functions, triggers,
   │   Storage buckets/policies, backup & restore rehearsal)
   ▼
Standalone security hardening (owner-approved transaction; run before expanding schema)
   │  (20261207_01_public_api_security_hardening.sql; exact six-table preflight,
   │   direct API denial, least-privilege service grants, defaults)
   ▼
Phase 1: Identity & Organization Foundation
   │  (organizations, organization_memberships, teams, team_memberships,
   │   organization_invitations, membership_audit, public.users reconciliation,
   │   controlled first-owner bootstrap, legacy user review)
   ▼
Phase 3: Knowledge Base Schema & Storage
   │  (Depends on Phase 1 organizations/auth.users FKs & standalone hardened defaults;
   │   create KB tables with RESTRICT FKs, deny policies, narrow grants, RPCs,
   │   and non-mutating private bucket verification)
   ▼
Phase 4: Application APIs & Tenant Isolation (Code + New Tenant Tables)
   │  (Fix organization_membership.py org/team status checks, invitations APIs,
   │   organization_opportunities & tenant scoping for projects/analytics/sources/
   │   keywords/runs/schedules/notifications, KB routes + resource limits)
   ▼
Phase 5: Staging Validation
   │  (End-to-end staging tests: bootstrap, login, lifecycle, cross-org isolation,
   │   direct Data API denial, Storage, audit immutability, rollback drill)
   ▼
Phase 6: Production Approval & Controlled Rollout
      (Explicit database-owner + project-owner sign-off, verified backup, staged gates)
```

---

## 6. Phase-by-Phase Execution Plan

### Phase 0 — Read-Only Preflight
- **Objective:** Refresh the supplied metadata-only catalog immediately before execution, reconcile the exact target schema/security state, and verify a restorable backup. This snapshot now supports a narrowly scoped security script; broader schema migrations remain subject to their own schema and owner decisions.
- **Objects inspected:** All `public` relations (`r, p, v, m, f, S`), columns (`public.users` schema & constraints), `pg_policies`, direct and effective table/column/sequence/schema/function privileges (`PUBLIC`, `anon`, `authenticated`, `service_role`, inherited roles), `pg_default_acl` (global + per-schema for every owner), `pg_trigger`, `pg_event_trigger` (`ensure_rls` / `public.rls_auto_enable()`), `storage.buckets`, `storage.objects` policies, and Auth settings (public signup toggle).
- **Preflight checks:** Re-run the read-only catalog inspection script and Storage metadata/policy queries in the approved Supabase SQL Editor. Compare relation owners, ACLs, policies, function/event-trigger inventory and default ACLs with the supplied snapshot. The supplied report did not include Storage bucket rows, exposed-schema configuration, or application-row data. Do not query/export Auth/profile rows or PII as part of this catalog step. Any user bootstrap must be a separate, privately reviewed owner procedure with explicit privacy approval.
- **Required approvals:** Database owner authorization to run read-only preflight queries and capture backup/snapshot.
- **Execution steps (design):**
  1. Capture a provider-approved point-in-time/logical backup and test restore in staging.
  2. Run the catalog and Storage metadata queries; store only reviewed, non-sensitive metadata in the change record. Do not include the private CSV in Git or a public ticket.
  3. Inspect `public.users` definition and constraint metadata, and review `hashed_password` consumers and `duplicate_records` triggers/RPCs/external consumers without retrieving row values.
  4. **Stop condition:** Any unexpected table, view/materialized view/foreign table exposing `projects`, unexplained column ACL, global default ACL surprise, or extra `auth.users`/`public.users` row halts progression until resolved.
- **Verification / acceptance criteria:** Complete signed baseline inventory; verified restorable backup; all Phase 1–3 assumptions reconciled against actual catalog output.
- **Rollback / recovery:** Read-only phase; no database state modified.
- **Dependencies / blockers:** Access to staging & production Supabase SQL Editor by database owner; external dependency audit for `hashed_password` and `duplicate_records`.

### Standalone Security Hardening — Before Schema Expansion
- **Objective:** Close direct Supabase Data API exposure on the six catalog-confirmed public application tables, enable RLS on `projects`, reset direct-client ACLs and tighten the reviewed public/default ACL scope.
- **Owner-review artifacts:** [`20261207_01_public_api_security_hardening.sql`](../migrations/20261207_01_public_api_security_hardening.sql), [`20261207_02_global_function_default_public_execute.sql`](../migrations/20261207_02_global_function_default_public_execute.sql), and [`20261207_03_identity_organizations_teams.sql`](../migrations/20261207_03_identity_organizations_teams.sql). They are separate from historical migrations `01`–`06`, are not registered with a migration runner, and have not been applied. Each uses fail-fast catalog assertions.
- **Scope:** Migration 01 covers six public tables, relevant column ACLs, `public.rls_auto_enable()` execution grants, and public-schema defaults for `postgres` and `supabase_admin`. Migration 02 optionally changes global future-function defaults and requires a distinct owner decision. Migration 03 adds Auth profile compatibility, organization/membership/team/invitation/audit schema and scoped RPCs, but performs no identity backfill or bootstrap. None changes Supabase-managed schemas, Storage configuration, existing application data, or migration history.
- **Preflight/approval:** Refresh the complete catalog; verify every public object and owner, view/foreign-table exposure, role membership/effective permissions, column and function grants, defaults, event-trigger dependencies, and `duplicate_records` consumers. Obtain owner approval for exact minimum grants and the cross-schema global function-default effect. Verify backup/restore and external worker dependencies.
- **Execution:** Run only as the database owner in an approved maintenance window and as one transaction. The script installs restrictive deny policies for `anon`/`authenticated`, revokes broad rights from all four principals, removes any catalog-discovered direct column ACLs for those principals, grants the source-reviewed per-table service-role minimum, and asserts effective ACLs before commit. Do not append the former §3.4/§3.5 hand-generated statements; the script performs catalog-derived column cleanup and confirms no public sequences in its preflight.
- **Verification:** Inspect all relation types and effective permissions after execution, confirm no direct API access path (including views, functions, inherited roles, PUBLIC, or exposed schema settings) remains, and run authorized negative PostgREST tests in staging. This migration’s local synthetic PostgreSQL 17.12 test is not hosted Supabase validation.
- **Recovery:** The script transaction rolls back on failed assertions. Do not restore broad historical grants. For a verified backend need, use a separately reviewed, least-privilege forward grant; take a fresh catalog snapshot and rerun the effective permission assertions.
- **Production status:** Not applied; the live catalog must be refreshed and approvals recorded. Even after application, FastAPI application-level tenant authorization remains required because `service_role` bypasses RLS.

### Phase 1 — Identity and Organization Foundation
- **Objective:** Establish `organizations`, `organization_memberships`, `teams`, `team_memberships`, `organization_invitations`, `membership_audit`, reconcile `public.users`, and bootstrap the first owner safely.
- **Affected objects:** `public.users`, `public.organizations`, `public.organization_memberships`, `public.teams`, `public.team_memberships`, `public.organization_invitations`, `public.membership_audit`, plus RLS deny policies and narrow `service_role` grants/RPCs on these tables.
- **Preflight checks:** Confirm no conflicting organization/team tables exist; check the `hashed_password` consumer dependency without reading or exporting its values; privately verify any exact bootstrap Auth identity and profile conflict under separate owner/privacy approval.
- **Required approvals:** Database owner and project owner sign-off on exact DDL, `public.users` transition, candidate organization slug (`trident-techserv`), and privately supplied `OWNER_AUTH_USER_UUID`.
- **Execution steps (design):**
  1. **Additive schema creation:** Create `organizations`, `organization_memberships`, `teams`, `team_memberships`, `organization_invitations`, and `membership_audit` with all `ON DELETE RESTRICT` FKs, check constraints, composite FKs, partial unique indexes (`user_id WHERE status='active'`, `(organization_id, lower(email)) WHERE status='pending'`), and audit immutability trigger.
  2. **Initial security posture on new tables:** Enable RLS; revoke `ALL` from `PUBLIC, anon, authenticated, service_role`; create `scrapescout_deny_direct_api` policies (`FOR ALL TO anon, authenticated USING (false) WITH CHECK (false)`); grant only minimum `service_role` privileges (and `SELECT` only on `membership_audit` if written via atomic RPCs).
  3. **Reconcile `public.users`:** Verify/add `full_name` and `created_at`; relax `hashed_password NOT NULL` (retain column until external consumer retirement); normalize legacy `role` `'Admin'->'admin'`, `'Viewer'->'viewer'` and update `CHECK` to `('admin','employee','team_manager','viewer')`; add `id -> auth.users(id) ON DELETE RESTRICT`; remove `DEFAULT gen_random_uuid()` once confirmed no insert relies on it; do **not** install `handle_new_user()` trigger.
  4. **Bootstrap first owner (separate approved data transaction):** Execute the controlled procedure in §7 using `OWNER_AUTH_USER_UUID` and `actor_type='system_operator'`.
  5. **Legacy user review:** Reconcile any other pre-existing users per §8.
- **Verification / acceptance criteria:** `organizations` has Trident Techserv (`active`); `public.users` has matching profile for `OWNER_AUTH_USER_UUID` with valid `email`; `organization_memberships` has exactly 1 `active` `admin` row for `OWNER_AUTH_USER_UUID`; `membership_audit` contains the `system_operator` bootstrap row; `/auth/login` and `/auth/me` succeed for the owner in staging while uninvited users fail closed (`403`/`503`).
- **Rollback / recovery:** If DDL transaction fails before commit, roll back cleanly. Once bootstrap/membership data exists, never drop populated audit/membership tables—deactivate erroneous memberships (`status='inactive'`) and append a correcting `membership_audit` row.
- **Dependencies / blockers:** Phase 0 complete; `hashed_password` consumer check; owner UUID & slug confirmation.

### Phase 3 — Knowledge Base Schema and Storage
- **Objective:** Deploy the organization-scoped Knowledge Base tables, append-only review audit table, atomic RPCs, and private `company-knowledge` Storage bucket without exposing `/knowledge` routes yet.
- **Affected objects:** `public.knowledge_documents`, `public.knowledge_document_versions`, `public.knowledge_review_events`, `public.review_knowledge_document_version(...)`, `public.delete_knowledge_document_if_unversioned(...)`, `storage.buckets` (`company-knowledge`), `storage.objects` policies.
- **Preflight checks:** Phase 1 `public.organizations` and `auth.users` FK targets exist; standalone public/default-ACL hardening is validated; read-only check of `storage.buckets` and all `pg_policies` on `storage.objects`.
- **Required approvals:** Database owner and coordinator approval for `06_company_knowledge_base.sql` and `storage_company_knowledge_policies.sql`.
- **Execution steps (design):**
  1. Execute reconciled `06_company_knowledge_base.sql`: creates the 3 tables with `ON DELETE RESTRICT` FKs to `organizations(id)` and `auth.users(id)`, composite organization-membership relationships for creators/uploaders/approvers/review actors, composite document/version relationships, a 4-segment `storage_path` check, RLS enabled, `scrapescout_deny_direct_api` policies, exact column grants, and `SECURITY DEFINER` RPCs (`SET search_path = ''`, `EXECUTE` for `service_role` only). Its preflight aborts on missing identity dependencies or same-name object collisions; exact function-owner privileges must be supplied by the database owner.
  2. Execute reconciled `storage_company_knowledge_policies.sql`: `INSERT ... ON CONFLICT (id) DO NOTHING` + strict `DO $$` verification of `public = FALSE`, `file_size_limit = 10485760`, `allowed_mime_types`; abort on same-name policy collisions rather than dropping/replacing them; create defense-in-depth `service_role` policies with **no** `UPDATE` policy and **zero** `anon`/`authenticated` policies.
  3. Confirm `/knowledge` remains in `UNAVAILABLE_FEATURE_PATHS` (`503`) and unregistered in `backend/main.py`.
- **Verification / acceptance criteria:** All 3 KB tables have RLS enabled, deny policies, `ON DELETE RESTRICT` FKs, and expected `service_role` grants; direct `anon`/`authenticated` PostgREST/Storage calls to KB tables and `company-knowledge` objects are denied; `review_knowledge_document_version` and `delete_knowledge_document_if_unversioned` pass staging SQL tests.
- **Rollback / recovery:** Drop tables/RPCs **only** if zero rows and zero Storage objects exist; once populated, never drop tables—disable routes/grants and apply forward fixes.
- **Dependencies / blockers:** Phase 1 (`organizations`) and the standalone hardening transaction (validated defaults/grants); Storage preflight `pg_policies` review.

### Phase 4 — Application APIs and Tenant Isolation
- **Objective:** Implement and test all application-layer tenant isolation, lifecycle APIs, and resource limits before unblocking routes.
- **Affected components:** `backend/organization_membership.py`, `backend/main.py`, `backend/route_security.py`, `backend/notifications.py`, `backend/src/knowledge/document_processor.py`, new routers/repositories/tests, and `frontend/` auth/session handling.
- **Preflight checks:** Phases 1–3 validated in staging; all **OPEN DECISION** items in §15 resolved for the target route family.
- **Required approvals:** Project owner + module owners (Member 1 for auth/team/integration, Member 2 for React UI, Member 3 for KB/platforms/qualification, Member 4 for operations/notifications).
- **Execution steps (design):**
  1. Harden `organization_membership.py` so inactive organizations and inactive teams cannot authenticate (`organizations.status = 'active'`, `teams.status = 'active'`).
  2. Implement invitation & membership lifecycle APIs (`POST /organizations/current/invitations`, `POST /auth/invitations/accept` with atomic DB RPC + email verification, `GET /organizations/current/members`, `PATCH /organizations/current/members/{membership_id}` with `FOR UPDATE` last-admin protection and team-membership cleanup, team CRUD).
  3. Implement `organization_opportunities` (tenant-scoped opportunity associations) and refactor `/projects`, `/analytics` to join/filter by `CurrentUser.organization_id`.
  4. Resolve governance and tenant scoping for `sources`, `keywords`, `scraping_runs`, `scraping_schedules`, and `notifications` (`organization_id` scoping; remove cross-org `user_id IS NULL` leakage).
  5. Knowledge Base HTTP routing, CurrentUser-derived organization/actor/role, bounded multipart reads, safe response serialization, role enforcement, and mocked route tests are implemented locally. Keep the router unregistered until Phase 3 schema/owner checks and staging tests pass; review the explicit role matrix in §11 before enabling it.
  6. Update React frontend for Supabase token lifecycle, expiry/re-login, organization context, team/invitation UI, and Knowledge Base UI.
  7. Remove route blocks from `route_security.py` **only per route group** after its gates (§12) pass.
- **Verification / acceptance criteria:** Full backend + frontend test suites and staging cross-org tests (§10, §11) pass for each unblocked route family.
- **Rollback / recovery:** Re-add route prefix to `UNAVAILABLE_FEATURE_PATHS` / `tenant_unavailable` in `route_security.py` and redeploy prior backend image (`SCHEDULER_ENABLED=false`) while keeping Phases 1–3 database hardening intact.
- **Dependencies / blockers:** Phases 1–3; resolution of **OPEN DECISION** items #4–#10.

### Phase 5 — Staging Validation
- **Objective:** Validate the entire database, Storage, API, and frontend stack end-to-end against a non-production staging Supabase project.
- **Affected components:** Staging Supabase DB/Auth/Storage, staging FastAPI service, staging React build.
- **Preflight checks:** Staging backup captured; test organizations (Org A, Org B) and test users across all 4 roles (`admin`, `employee`, `team_manager`, `viewer`) provisioned via approved bootstrap/invitation flows.
- **Required approvals:** Coordinator/owner sign-off to execute staging test plan (§9–§11, §13).
- **Execution steps (design):** Execute verification sequence in §13 (catalog re-audit, direct Data API/Storage denial tests, owner bootstrap & login, membership lifecycle, cross-org isolation tests, KB workflow & resource limits, rollback/restore drill, frontend integration).
- **Verification / acceptance criteria:** 100% pass across §9, §10, §11, and §13 with zero unexplained privileges or cross-org data leaks.
- **Rollback / recovery:** Restore staging snapshot and re-run failed phase.
- **Dependencies / blockers:** Phases 0–4 completed in staging.

### Phase 6 — Production Approval and Controlled Rollout
- **Objective:** Gate production deployment on explicit sign-offs, verified backups, and complete staging evidence.
- **Execution steps (design):** Complete every item in the §14 Production Go/No-Go Checklist. Do **not** execute automatically; apply Phase 0 -> 1 -> 2 -> 3 -> 4 in controlled change windows with post-step verification queries.

---

## 7. Safe First-Owner Bootstrap Procedure

Because `AUTH_MODE=supabase` rejects unconfirmed accounts, disables `/auth/register` (`503`), and requires both a `public.users` profile and an active `organization_memberships` row, the first owner is bootstrapped **out-of-band** by the database owner inside a single reviewed transaction:

1. **Private input validation (never log secrets or emails in output):**
   - Operator privately supplies `OWNER_AUTH_USER_UUID` (the existing confirmed `auth.users.id`) and confirmed organization slug (`trident-techserv`) and name (`Trident Techserv`).
   - Query `auth.users` for `id = OWNER_AUTH_USER_UUID`: assert row exists and `(email_confirmed_at IS NOT NULL OR confirmed_at IS NOT NULL)` and `email IS NOT NULL`. Abort if missing or unconfirmed.
2. **Conflict precheck:**
   - Assert `public.users` has no conflicting row for a different ID with that email or different email for that ID.
   - Assert `public.organizations` either does not have `slug = 'trident-techserv'` or matches exact expected organization identity; abort on mismatch.
   - Assert `public.organization_memberships` has no conflicting active membership for `OWNER_AUTH_USER_UUID`.
3. **Transactional insert:**
   - Insert `public.organizations` (`slug = 'trident-techserv'`, `name = 'Trident Techserv'`, `status = 'active'`).
   - Insert `public.users` (`id = OWNER_AUTH_USER_UUID`, `email = <auth.users.email>`, `full_name = <verified owner name>`, `role = 'admin'`, `hashed_password = NULL`).
   - Insert `public.organization_memberships` (`organization_id`, `user_id = OWNER_AUTH_USER_UUID`, `role = 'admin'`, `status = 'active'`, `invited_by = NULL` permitted only under bootstrap).
   - Insert `public.membership_audit` (`organization_id`, `target_membership_id`, `actor_type = 'system_operator'`, `actor_user_id = NULL`, `actor_label = '<approved-change-ticket-id>'`, `action = 'owner_bootstrap'`, `after_values = ...`).
4. **Post-bootstrap verification:**
   - Owner signs in via `POST /auth/login` in staging, verifies `GET /auth/me` returns `role = 'admin'` and `organization_id`, and verifies `GET /users` returns the owner profile.
   - Do **not** create temporary bypasses, do **not** enable `/auth/register`, and do **not** promote by email domain or signup order.

---

## 8. Legacy Data Backfill and Reconciliation Procedure

1. **Users (`public.users` & `auth.users`):**
   - The supplied catalog CSV is metadata-only and contains no Auth/profile row counts or identity mapping. Before any bootstrap, the database owner must privately verify the exact Auth identity and profile conflicts under separately approved access; never export or log row data.
   - Never merge identities automatically by email. Each identity requires explicit owner review before profile or membership reconciliation.
   - Verify actual role constraint literals and candidate values privately before normalization. Never derive `organization_memberships` from a legacy profile role or email domain; each membership and role requires explicit approval.
2. **Existing discovery & operational tables:**
   - `projects` remains a shared canonical discovery corpus. Do not add or backfill `organization_id` directly on project rows without an approved ownership design. Any future organization-opportunity association needs an explicit visibility/qualification policy.
   - `sources`, `keywords`, `scraping_runs`, `scraping_schedules`, and `duplicate_records`: do not fabricate organization IDs. Keep routes and scheduler disabled until the shared-versus-organization ownership decision and safe governance/backfill contract are approved.
   - `notifications` / `notification_reads`: the supplied public schema snapshot did not report these tables. If a fresh catalog finds them, keep routes blocked until tenant attribution and read/acknowledgement/resolution semantics are approved and legacy rows are safely reconciled.

---
## 9. RLS, Grants, Direct Data API, Service-Role, and Storage Verification

After Phases 1–3 in staging, execute and archive all checks below:

1. **Catalog re-audit:** Re-run queries §3.1–§3.8 of `README/supabase-security-hardening-proposal.md` across all `public` tables (including new Phase 1 and Phase 3 tables) and confirm:
   - `anon` and `authenticated` have `effective_privilege = false` for all 8 PostgreSQL 17 table privileges (`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, `TRIGGER`, `MAINTAIN`) on every table, `false` on all column/sequence checks, and no `EXECUTE` on internal/KB/membership RPCs.
   - `service_role` has **only** the approved table privileges (`TRUNCATE`, `REFERENCES`, `TRIGGER`, `MAINTAIN` are `false` everywhere; `knowledge_review_events` and `membership_audit` have no `UPDATE`/`DELETE`).
   - All `public` tables have `relrowsecurity = true` and `scrapescout_deny_direct_api` policies for `anon` and `authenticated`.
   - No view, materialized view, or foreign table exposes `projects` or tenant tables to `anon`/`authenticated`.
   - Every object owner's global and `public`-schema `pg_default_acl` grants nothing to `PUBLIC`, `anon`, `authenticated`, or automatically to `service_role`.
2. **Direct Supabase Data API negative tests (staging):**
   - With `SUPABASE_ANON_KEY` (unauthenticated `anon` role) and with a valid signed-in user JWT (`authenticated` role) directly against Supabase PostgREST (`/rest/v1/projects`, `/rest/v1/users`, `/rest/v1/organization_memberships`, `/rest/v1/knowledge_documents`, `/rest/v1/knowledge_document_versions`, `/rest/v1/knowledge_review_events`, and `/rest/v1/rpc/...`): confirm HTTP `401`/`403` permission denied on `SELECT`, `INSERT`, `UPDATE`, `DELETE`, and RPC execution.
3. **Storage verification (staging):**
   - Confirm `storage.buckets` for `'company-knowledge'` has `public = FALSE`, `file_size_limit = 10485760`, and exact PDF/DOCX `allowed_mime_types`.
   - Confirm zero `anon`/`authenticated` policies and zero `UPDATE` policies exist for `company-knowledge` in `pg_policies`, and zero unrelated bucket policies were altered.
   - Attempt direct Supabase Storage API download/upload/list/delete using `anon` key and `authenticated` user JWT: confirm all fail with permission denied (`403`/`404`).
   - Confirm `service_role` upload with `upsert="false"` fails with `409`/conflict if the same path is uploaded twice.

---

## 10. Cross-Organization Isolation Test Scenarios

Must pass in staging before unblocking any multi-tenant API (Phase 4/5):

1. **Org A vs. Org B read isolation:** User in Org A cannot list, fetch, search, export, or download Org B's opportunities, team members, teams, invitations, notifications, or KB documents/versions/review events (even when supplying Org B's valid UUIDs in path, query, or JSON body).
2. **Org A vs. Org B write/mutation isolation:** Org A Admin attempting `PATCH /organizations/current/members/{org_b_membership_id}`, team assignment using Org B `team_id` or `user_id`, retiring Org B's KB document, or approving/rejecting Org B's KB version fails with `403`/`404` and causes zero DB/Storage mutation.
3. **Spoofed client headers/payloads ignored:** Passing `organization_id = org_b`, `actor_id = other_user`, or `role = admin` in JWT `user_metadata` or request payload never overrides `CurrentUser` resolved from `organization_memberships`.
4. **Composite FK database defense-in-depth:** Direct SQL test in staging verifies PostgreSQL rejects inserting a `team_memberships` row linking Org A `team_id` with Org B `user_id`, a `knowledge_document_versions` row with mismatched `(document_id, organization_id)`, and a `knowledge_review_events` row with mismatched `(version_id, document_id, organization_id)`.
5. **Membership state enforcement:** Suspending or deactivating a user in `organization_memberships` (or marking their `organizations` / `teams` row `inactive`) immediately blocks subsequent API calls (`403`) on the very next request without waiting for JWT expiry.
6. **Single-active-membership enforcement:** Database rejects creating a second `active` `organization_memberships` row for the same `user_id`.

---

## 11. Knowledge Base Authorization, Audit-History, and File-Processing Tests

Must pass before `/knowledge` routes are registered or removed from `UNAVAILABLE_FEATURE_PATHS`:

1. **Role boundaries:**
   - `admin` can create documents, upload versions, download files, approve completed versions, reject pending versions (with required notes), retire documents, and view audit history.
   - `employee` and `team_manager` may upload unreviewed organization documents but are denied (`403`) on approval, rejection, retirement, and review-history access. `viewer` may read active document metadata/version status but is denied (`403`) on upload/review/retirement and review-history access. Non-Admin downloads require an active document and a completed, approved version; retired documents are hidden from non-Admins.
2. **Approval & exposure invariants:**
   - Newly uploaded versions always start `processing_status='pending'`, `approval_status='pending'`.
   - `pending`, `processing`, `failed`, `rejected`, and `retired`-document versions never appear in `list_approved_knowledge()` or `get_latest_approved_knowledge()`.
   - Versions containing prompt-injection strings (`"ignore previous instructions"`, `"auto-approve"`) remain marked `is_system_instruction: False` and `approval_status='pending'`.
3. **Audit-history immutability & concurrency:**
   - Concurrent `approve` / `reject` calls on the same pending version via `review_knowledge_document_version` result in exactly one success (`409` conflict for the loser) and one `knowledge_review_events` row.
   - Attempting `DELETE` on a versioned `knowledge_documents` row or `knowledge_document_versions` row with review events fails at the PostgreSQL FK layer (`ON DELETE RESTRICT`).
   - `service_role` attempting `UPDATE` or `DELETE` on `knowledge_review_events` fails with permission denied.
   - `delete_knowledge_document_if_unversioned` deletes an unversioned document atomically and returns `FALSE` if a concurrent version row exists.
4. **File-processing & Storage bounds:**
   - Reject non-PDF/DOCX extensions, magic-byte/extension mismatches, empty files, path traversal (`../`, `\`, null bytes), encrypted PDFs/DOCX, and ZIP bombs (`>10000` files or `>50 MB` uncompressed).
   - Locally, verify bounded multipart reads, a 10 MiB file limit, excessive PDF page counts, excessive extracted text sizes, ZIP expansion limits, and extraction timeouts are rejected cleanly without OOM or hanging workers. Verify actual gateway/proxy request-body limits and temp-disk behavior in staging.
   - Verify failed DB `create_version` triggers Storage object cleanup (`delete_document`) and initial-upload failures clean up the unversioned document row.

---

## 12. Application Route Enablement Gates

| Route Family | Current Status (`backend/route_security.py` / `main.py`) | Required Gates Before Unblocking |
|---|---|---|
| `/`, `/auth/login`, `/auth/me`, `/auth/logout`, `/users` (`GET`, Admin) | Active in local application; Supabase mode requires matching live schema | Fresh Phase 0 + standalone security hardening + Phase 1 (`public.users`, `organizations`, `organization_memberships`, approved owner bootstrap) |
| `/auth/register` | Returns `503` in `supabase` mode | Keep permanently disabled in production; replace onboarding with `POST /organizations/current/invitations` + `POST /auth/invitations/accept` |
| `/organizations/*`, `/teams/*` | Not yet implemented | Phase 1 schema + Phase 4 handlers + atomic last-admin protection + org/team `status='active'` check + §10 isolation tests |
| `/knowledge/*` | Router implemented and dependency configured locally; still unregistered + blocked (`503`) in all modes | Phase 3 DB/Storage owner verification and staging tests; confirm SECURITY DEFINER ownership/ACLs; review upload/list role matrix; cross-org route tests; route activation approval. File limit defaults/cap: 10 MiB. Other processor defaults: `KNOWLEDGE_MAX_PDF_PAGES=100`, extracted text `1048576` bytes, DOCX text `1048576` bytes, processing timeout `10` seconds, DOCX uncompressed content `52428800` bytes, and DOCX entries `10000`; §10 & §11 tests |
| `/projects/*`, `/analytics/*` | Blocked (`503`) in `supabase` mode | Phase 4 `organization_opportunities` schema & org-scoped queries + §10 isolation tests |
| `/notifications/*` | Blocked (`503`) in `supabase` mode | **OPEN DECISION #6** (`organization_id` column, Admin-only org broadcast, zero cross-org `user_id IS NULL` leaks) + §10 tests |
| `/sources/*`, `/keywords/*`, `/scraping-runs/*`, `/schedules/*`, `/scrape/*` | Blocked (`503`) in `supabase` mode; scheduler startup blocked | **OPEN DECISION #4** (central admin governance vs. org ownership) + tenant/operator authorization + scheduler worker scoping |
| `/platforms/*` | Router implemented locally but unregistered + blocked (`503`) in all modes; approved private-intake/canonical-association repository is local-only | Confirm proposal tables and membership schema; execute approved migration only in staging; validate Auth/RLS/grants and cross-org behavior; only then separately approve removal from `UNAVAILABLE_FEATURE_PATHS` |

---

## 13. Deployment and Staging Acceptance Sequence

Execute in this exact order on **staging** first:

1. **Snapshot & backup:** Capture staging DB backup + Storage inventory; rehearse restore.
2. **Phase 0 preflight:** Execute read-only catalog & Storage inventory queries; resolve any discrepancies.
3. **Standalone security hardening:** After fresh preflight and explicit approval, apply `20261207_01_public_api_security_hardening.sql` as one transaction; verify postconditions and direct API denial in staging.
4. **Phase 1 identity DDL + `public.users` + owner bootstrap:** Only after security hardening is validated, apply the separately reviewed organization/membership DDL and privately controlled owner bootstrap. Reconcile identity/profile conflicts individually; do not derive membership from legacy role or email.
5. **Phase 3 KB + Storage:** Apply reconciled `06_company_knowledge_base.sql` and `storage_company_knowledge_policies.sql`.
6. **Direct Data API & Storage denial tests (§9):** Confirm `anon` and `authenticated` cannot query any table, RPC, or `company-knowledge` Storage object directly.
7. **Auth & fail-closed checks:** Deploy backend (`AUTH_MODE=supabase`, `SCHEDULER_ENABLED=false`) with route blocks intact; verify owner login, `/auth/me`, `GET /users`, unconfirmed-user rejection, suspended-user rejection, and `503` on blocked routes.
8. **Phase 4 rollout (incremental per route family):** Deploy invitation/team/KB/opportunity/notification code as each **OPEN DECISION** is approved; execute §10 and §11 tests and frontend build + integration tests against staging.
9. **Rollback rehearsal:** Verify route-block re-enablement and DB restore drill on staging before seeking production approval.

---

## 14. Production Go/No-Go Checklist

Every item must be checked **YES** before touching production:

- [ ] **Phase 0 complete on production:** Fresh read-only catalog & Storage preflight captured, archived, and diffed against staging with zero unresolved anomalies.
- [ ] **Open decisions closed:** All blocking **OPEN DECISION** items (#1–#11 for affected phases) signed off by database owner and project owner.
- [ ] **Backup & restore verified:** Recent production backup taken and restore procedure rehearsed in staging.
- [ ] **Staging acceptance passed:** Phases 0–5 completed in staging with passing §9, §10, §11 tests, backend pytest suite, frontend tests, and frontend production build.
- [ ] **Owner bootstrap inputs verified privately:** `OWNER_AUTH_USER_UUID` (confirmed in production `auth.users`) and organization slug (`trident-techserv`) verified out-of-band without printing secrets/PII in logs.
- [ ] **Production environment hardened:** `ENVIRONMENT=production`, `AUTH_MODE=supabase`, `AUTH_REQUIRED=true`, `ALLOW_GUEST_AUTH=false`, `SCHEDULER_ENABLED=false`, HTTPS `FRONTEND_ORIGINS`, `SUPABASE_ANON_KEY`, and server-only `SUPABASE_SERVICE_ROLE_KEY` confirmed.
- [ ] **Supabase Auth settings checked:** Uninvited public Auth signups disabled (or invite-only verified); no `handle_new_user()` trigger installed.
- [ ] **Explicit approvals recorded:** Written approval from both **Database Owner** and **Project Owner** for the exact change ticket and SQL scripts. *(Do not proceed automatically.)*

---

## 15. Open Decisions, Risks, Required Approvals, and Remaining Tasks

### Open Decisions Requiring Evidence or Owner Approval

1. **OPEN DECISION — Fresh live catalog and migration ledger:** The supplied private CSV is a 2026-12-07 metadata snapshot: it reports six public tables, no public sequences/views/materialized views/foreign tables, no project migration ledger, and no Storage buckets in the returned rows; PostgREST exposed schemas were not reported. Refresh all catalog facts immediately before execution, determine the actual exposed schemas and Storage state through approved metadata checks, and establish a project migration-recording method. *(Owner: Database Owner; Gate: before any execution.)*
2. **OPEN DECISION — `public.users.hashed_password` retirement:** Verify no external service or script reads `hashed_password` or requires `NOT NULL` before relaxing `NOT NULL` in Phase 1. *(Owner: Database Owner & Project Owner; Gate: Phase 1.)*
3. **OPEN DECISION — Legacy user reconciliation:** Auth/profile row counts and identity matches are unknown from the supplied metadata-only CSV. For each proposed identity, privately verify Auth confirmation and profile conflict, then approve organization membership and role individually. *(Owner: Project Owner; Gate: Phase 1.)*
4. **OPEN DECISION — Tenant model for `sources`, `keywords`, `scraping_runs`, `scraping_schedules`, and `duplicate_records`:** Decide whether ingestion configuration/runs/schedules are platform-wide operator-governed or per-organization (`organization_id`), and confirm via DB trigger/code review whether `duplicate_records` is global or org-scoped. *(Owner: Project Owner & Database Owner; Gate: before route enablement or tenant-schema migration.)*
5. **OPEN DECISION — `organization_opportunities` schema:** Finalize the tenant-scoped opportunity association table linking `projects` to `organizations` for qualification, scoring, assignment, deals, and analytics. *(Owner: Member 1, Member 3, Member 4, Project Owner; Gate: Phase 4.)*
6. **OPEN DECISION — `notifications` organization scoping:** Decide schema changes (`organization_id` column, Admin-only org broadcasts, disallowing global `user_id IS NULL` broadcasts) before enabling `/notifications`. *(Owner: Member 1 & Member 4; Gate: Phase 4.)*
7. **OPEN DECISION — Invitation email delivery & partial-failure recovery:** Approve email provider and retry/reconciliation handling when Supabase Auth creates an invited user but DB transaction fails. *(Owner: Project Owner & Member 1; Gate: Phase 4.)*
8. **OPEN DECISION — Supabase Auth public signup restriction:** Confirm disabling open `/auth/v1/signup` in Supabase Auth settings so `SUPABASE_ANON_KEY` cannot be used to create orphan `auth.users` accounts. *(Owner: Project Owner / Supabase Admin; Gate: Phase 1/5.)*
9. **RESOLVED LOCAL CHECK — Organization/team active status:** The membership resolver now requires active organization and team status and active team membership using the proposal's declared status values. **BLOCKER — live schema:** verify deployed columns/constraints in Phase 0 before enabling Supabase-backed access. Whether `team_manager` receives scoped write endpoints remains an open Phase 4 decision. *(Owner: Database Owner for schema confirmation; Project Owner for Team Manager writes.)*
10. **RESOLVED DESIGN — KB actor authorization:** KB creator, uploader, approver, and review-event actor relationships now use composite membership FKs as well as Auth-user FKs; the review RPC still rechecks active Admin membership for `(p_actor_id, p_organization_id)`. Cleanup requires the active creator of the unversioned document. **BLOCKER — exact function owner:** no migration-owner role or ownership grant is invented; a verified least-privileged owner and effective privileges must be established by the database-owner preflight.
11. **OPEN DECISION — Migration tracking mechanism:** Agree on the authoritative migration ledger / change-record format since no project migration ledger currently exists in Supabase. *(Owner: Database Owner & Project Owner; Gate: Phase 0.)*
12. **PLATFORM BLOCKER — Platform event and opportunity ownership:** Review the design-only `backend/src/platforms/proposals/01_organization_platform_events.sql` against the verified Phase 0 catalog and membership DDL; confirm the membership composite unique key, event retention/privacy, service-role ACLs, and RPC behavior in staging. Resolve **OPEN DECISIONS #5 and #13** before adding per-opportunity outcomes or treating manual intake snapshots as canonical organization opportunities. `/platforms` stays blocked until all these checks pass. *(Owner: Database Owner, Member 1, Member 3, Project Owner; Gate: Phase 4.)*
13. **OPEN DECISION — Manual opportunity ownership, payload, retention, and visibility:** Approve the alternatives and recommendations in [platform-opportunity-ownership-decision-brief.md](./platform-opportunity-ownership-decision-brief.md), including public-canonical linking, duplicate behavior, persisted-field allowlist, unlinked/linked retention, deletion/redaction, and role visibility. The current append-only JSON snapshot may contain client/contact details and has no retention rule; do not deploy it or implement schema-dependent behavior until this decision is recorded. *(Owner: Project Owner, Member 3, Privacy/Database Owner; Gate: before platform event migration or Task 4 implementation.)*
14. **OPEN DECISION — Member 4 tenant schema and migration contract:** Review the [Member 4 tenant schema proposal](./member-4-tenant-schema-proposal.md) and its [Phase 2 owner decision register](./member-4-phase2-owner-decision-register.md) (25 unsigned decisions). They cover exact composite parent-key requirements, employee eligibility, canonical deal-stage ownership, follow-up interval semantics, contact/privacy policy, atomic-write/RPC design, and route readiness. These remain recommendations, not approvals or live schema facts. Locally implemented trusted-context services and synthetic tests do not provide durable production persistence; all Member 4 production route families remain blocked/unregistered. Durable audit, atomic transaction/RPC contracts and separate acknowledgement/resolution persistence remain unresolved. Do not write executable DDL until owners approve the specific decisions and the database owner verifies the actual catalog and least-privileged function owner. *(Owners: Project Owner, Database Owner, Members 1/3/4, Privacy Owner; Gate: before Member 4 persistence migration.)*

### Critical Risks
- **`service_role` RLS bypass:** Any handler that accepts `organization_id` or `actor_id` from caller input instead of `CurrentUser` will allow cross-tenant access regardless of DB or Storage RLS policies.
- **Premature route enablement:** Unblocking `/projects`, `/analytics`, `/sources`, `/keywords`, `/scraping-runs`, `/schedules`, `/notifications`, `/platforms`, or `/knowledge` before Phase 4 scoping and limits are implemented creates immediate cross-org data exposure or DoS risk.
- **Unbounded KB request ingestion:** The document processor and unregistered router now apply file, parser, archive, text, listing, and bounded-read limits. They remain locally tested only; confirm actual ingress/proxy request-body limits and stage multipart resource tests before `/knowledge` can be enabled.
- **Platform opportunity dependencies unresolved:** The approved canonical/private-intake model is implemented locally and tested with mocks. Proposal-only migration changes, staging schema/grants/RLS, canonical `projects` compatibility, and route activation remain database-owner dependencies.
- **Member 4 business operations:** Existing tests exercise synthetic/in-memory service behavior and do not prove tenant persistence or database isolation. The review-only [Member 4 tenant schema proposal](member-4-tenant-schema-proposal.md) and [owner decision register](member-4-phase2-owner-decision-register.md) record table contracts and unsigned decisions. The existing [06_business_operations.sql](../migrations/06_business_operations.sql) retains a deliberate safety abort and draft body; it must not be applied. The deal-stage conflict remains open as described in [Project Roadmap](PROJECT_ROADMAP.md) and the decision register. The current local integration status is in [Technical Documentation](TECHNICAL_DOCUMENTATION.md); this migration plan remains design-only.
- **Unreconciled `public.users` columns:** Enabling `AUTH_MODE=supabase` against a `public.users` table missing `full_name` or `created_at` will cause `503` on every login and API request.

### Remaining Work Summary (Separated by Readiness)
- **Documentation/design package prepared:** Reconciled membership/Knowledge Base/Storage proposals, the provisional platform ownership decision brief, the read-only staging-readiness package, and this coordinated plan. The security transaction has been tested only against a synthetic local PostgreSQL 17.12 cluster; the hosted Supabase schema, ACL result, and all tenant migrations remain unverified/unapplied.
- **Locally implemented and tested:** `auth.py`, `supabase_jwt.py`, `supabase_auth_http.py`, `organization_membership.py`, `route_security.py`, Knowledge Base service/repository/Storage/processor and an unregistered authenticated HTTP router with mocked tests. Platform router authorization and persistent event repository are also locally tested but intentionally unregistered; manual-payload decisions remain open.
- **Requires database-owner approval:** Fresh read-only catalog and Storage metadata checks, backup/restore verification, execution of the separate security-hardening transaction, Phase 1–3 schema migration review/execution, global default-function privilege change, `hashed_password` dependency clearance, private owner bootstrap, and production go/no-go sign-off.
- **Requires staging execution and validation:** Full Phases 0–5 execution in staging, direct Data API & Storage denial testing, cross-org isolation suite, and backup/restore drill.
- **Not safe for production yet:** Invitation/team APIs, `organization_opportunities` and per-opportunity tracking, scoped notifications/sources/schedules, frontend integration, KB/platform schema and owner verification, route-level staging tests, the platform-event ownership/retention decision, and all production migration rollout.

### Task 5 local integration checkpoint — 2026-12-06

This status supersedes the earlier Member 4 implementation summary above where
it said the service layer lacked consistent tenant/team/ownership integration.
It records local code and synthetic tests only; it does not change the migration
approval state or route activation gates.

- The six Member 4 services are connected through a request-scoped runtime that
  rejects mismatched actor/context/repository graphs. The Business Operations
  router resolves each service from that runtime; its default runtime
  dependency still returns 503. The router remains unregistered in
  `backend/main.py` and middleware-blocked.
- Team and Chat routers are registered in the main application. Chat remains
  503 in Supabase/staging/production mode until persistent tenant storage and
  approved retrieval are available. Platform and Knowledge Base routers remain
  unregistered and blocked.
- Chat high-risk escalation can use the existing recipient resolver with an
  explicit active same-organization Admin capability. Without an authorized
  recipient or injected dispatcher it reports pending/unavailable; no external
  message is sent. The synthetic notification directory/dispatcher is not a
  production store and does not replace the blocked legacy `/notifications`
  routes.
- An isolated test application exercises Team, Platform, Knowledge Base, Chat,
  and Business Operations routers with synthetic authenticated users and
  scoped dependencies. Those tests do not demonstrate live RLS, transaction,
  Storage, or Supabase behavior.
- [frontend-backend-integration-reference.md](./frontend-backend-integration-reference.md)
  records observed paths, role/scope expectations, availability state, current
  React screens, and the Phase 4 implementation order. The production UI still
  displays its explicit data-unavailable state.

Remaining production dependencies include a fresh owner-run catalog baseline;
approved and applied tenant, membership, opportunity, knowledge, Member 4, and
notification schema; organization-filtered persistent adapters; transactional
assignment, lifecycle, pricing, and audit writes; approved team ownership and
eligibility/capacity rules; pricing-review and escalation recipient
capabilities; privacy/provider decisions; direct Data API/RLS/Storage tests;
and staging rollback/acceptance evidence. Do not treat the local integration
checkpoint as evidence that any migration ran or any live database is secured.

The detailed owner-run verification steps are in [member-3-staging-readiness.md](./member-3-staging-readiness.md). No SQL has been run against live or staging Supabase as part of this batch.

### Current Member 3 batch status and remaining tasks

- **Completed locally:** membership schema-to-code review and resolver projection fix; platform-events proposal hardening; Knowledge Base SQL/storage boundary corrections; unregistered authenticated Knowledge Base router and mocked tests; opportunity ownership decision brief; read-only staging package.
- **Paused for owner decision:** opportunity ownership, manual-intake duplicate/linking behavior, sensitive-field allowlist, retention/deletion, and role visibility in decision brief #13. Do not start the schema-dependent opportunity implementation before approval.
- **Remaining tasks — 4:**
  1. Record the owner decisions from [platform-opportunity-ownership-decision-brief.md](./platform-opportunity-ownership-decision-brief.md).
  2. Implement the approved opportunity/intake persistence model and revise its SQL proposal and tests.
  3. Have the database owner execute the read-only staging preflight, resolve exact SQL/function owners and schema/grant mismatches, apply only approved migrations to staging, and run §10/§11 acceptance tests.
  4. Complete frontend/integration work and obtain a separate approval to register/unblock either route family; do not combine this with the current batch.
