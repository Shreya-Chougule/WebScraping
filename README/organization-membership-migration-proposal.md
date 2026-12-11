# Organization, membership, invitation, and audit migration plan — review only

**Status: design proposal only. No schema migration was applied.** The supplied 2026-12-07 private catalog CSV was parsed locally and verified as metadata; refresh the actual target catalog in staging immediately before authoring/executing migration DDL. Do not infer applied history from files in `migrations/` or Supabase system ledgers.

## 1. Known facts and unknowns

### Supplied catalog metadata facts

- The CSV contains 1,570 catalog rows from PostgreSQL 17.11; it does not query Auth or public profile records. User counts, email matches, and owner identity mapping remain unknown.
- `public.users.id` is UUID with a generated default and primary key, with no reported FK to `auth.users.id`. `email` is unique and non-null. `hashed_password` is `TEXT NOT NULL` with no default. `full_name` and `created_at` columns exist.
- Role/check literal values were redacted in the CSV; the live constraint values must be verified privately by the database owner before role normalization.
- The public schema contains exactly six application tables: `duplicate_records`, `keywords`, `projects`, `scraping_runs`, `sources`, and `users`; no organization, membership, team, invitation, or audit tables were reported.
- No trigger on `auth.users` was reported. Only Supabase-managed Auth, Realtime, and Storage migration ledgers appeared; none establishes ScrapeScout migration history.

These are metadata snapshot facts, not proof of current state. Tracked migration 01 defines a different `public.users` shape, lower-case roles, an Auth FK with `ON DELETE CASCADE`, and a profile trigger. It remains unapplied/unverified and must not be run as a substitute.

### Unknowns requiring a fresh catalog baseline

- Current catalog drift since the supplied CSV, private Auth/profile row counts and exact identity matches, role-check literal values, and owner approval for any profile/Auth reconciliation.
- Whether any external service reads `hashed_password` or requires it to remain non-null.
- Whether `public.notifications`, `public.notification_reads` (tracked in `migrations/02_notifications.sql`), or `public.scraping_schedules` (tracked in `migrations/05_scraping_schedules.sql`) have been created since the CSV; none appeared in this snapshot.
- Whether any external service reads `hashed_password` or expects the legacy profile role column.
- Whether partial organization/team objects or functions were created after the CSV snapshot.
- Whether Supabase Auth public signups are disabled in project Auth settings (so uninvited callers cannot register `auth.users` rows directly via `SUPABASE_ANON_KEY`).
- Which migration execution process the owner will adopt; no reliable project migration ledger is known.

## 2. Target identity and profile relationship

Supabase Auth remains the sole credential authority. `organization_memberships.user_id` references `auth.users(id)` directly. A profile is non-credential data and its `id` must equal the same Auth UUID.

Proposed `public.users` transition:

1. Preflight the exact table definition and confirm there are no profile rows or orphaned Auth/profile IDs. Compare emails privately; never print them in the migration log.
2. Keep `hashed_password` and existing values during the transition, but after external dependency review, relax `NOT NULL` so a Supabase-owned profile can be inserted without a fabricated or plaintext hash. Do not drop the column in this batch. If an external consumer requires non-null hashes, stop and migrate that consumer before profile bootstrap.
3. Remove the random UUID default only after confirming all profile creation paths provide an existing Auth UUID.
4. Add `public.users.id -> auth.users.id` with `ON DELETE RESTRICT`, initially `NOT VALID` if needed for staging rollout, then validate after an orphan check. Account removal should be an explicit deactivation/recovery process, not cascade through profiles and history.
5. Preserve the unique email constraint. Abort on an email collision instead of merging identities by email.
6. Verify/add `full_name TEXT` and `created_at TIMESTAMPTZ NOT NULL DEFAULT TIMEZONE('utc', NOW())` on `public.users` if absent in the live baseline; `backend/organization_membership.py` selects `id,email,full_name,created_at` and fails closed with HTTP 503 if any column is missing.
7. Normalize only the case of known legacy role values after a reviewed baseline: `Admin` to `admin`, `Viewer` to `viewer`. Replace the role check with the fixed values `admin`, `employee`, `team_manager`, `viewer`. Do not infer or create organization memberships from a legacy role. Existing Viewer users remain Viewer. Existing Admin labels require individual review before any membership is granted.
8. Treat membership as the canonical authorization source. The profile `role` column is compatibility data during transition and must not grant access in production.
9. Do not install `migrations/01_auth_and_users.sql`'s `handle_new_user()` signup trigger; profile rows should be created only during controlled owner bootstrap or verified invitation acceptance so uninvited Auth signups cannot create orphan profiles.

If the `hashed_password` dependency check or any schema assertion fails, leave the Auth identity untouched, do not create a profile, and recover by resolving the blocker outside the bootstrap transaction.

## 3. Proposed logical schema

All UUID defaults below are for application record IDs only; they must never generate an Auth user ID.

### `organizations`

- `id UUID PRIMARY KEY`.
- `slug TEXT NOT NULL UNIQUE`, normalized lower-case.
- `name TEXT NOT NULL`.
- `status` fixed to `active`/`inactive`.
- `created_at`, `updated_at TIMESTAMPTZ NOT NULL`.
- Initial organization is Trident Techserv. A candidate slug is `trident-techserv`; verify that exact slug in the preflight and abort on a conflicting existing row.

### `organization_memberships`

- `id UUID PRIMARY KEY`.
- `organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT`.
- `user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT`.
- Fixed role check: `admin`, `employee`, `team_manager`, `viewer`.
- Fixed membership state: `active`, `inactive`, `suspended`.
- `created_at`, `updated_at TIMESTAMPTZ NOT NULL`.
- `invited_by UUID REFERENCES auth.users(id) ON DELETE RESTRICT` (nullable only when `bootstrap_source = 'owner_bootstrap'` or equivalent explicit constraint; `NULL` is forbidden for normal invitations/memberships).
- Unique `(organization_id, user_id)`; index `(user_id, status)` and `(organization_id, status, role)`.
- The first implementation supports one active organization per Auth user because the current resolver requires exactly one active membership. Add a partial unique index on `user_id WHERE status='active'` to enforce that contract. Supporting multi-organization users requires a later, explicit organization selector that is checked against memberships; never trust the selector by itself.
- **Code alignment:** `backend/organization_membership.py` now separately verifies exactly one matching organization row with `status = 'active'`; missing status/schema fails closed. This matches the proposed status contract, but the proposal is not evidence that the column exists live. Confirm it in Phase 0 before Supabase-backed access is enabled.

### `teams` and `team_memberships`

- `teams`: `id UUID PRIMARY KEY`, `organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT`, `name TEXT NOT NULL`, `normalized_name TEXT NOT NULL` (or functional lower-trim index), `status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive'))`, `created_at`, `updated_at TIMESTAMPTZ NOT NULL`; unique `(organization_id, id)` and `(organization_id, normalized_name)`.
- `team_memberships`: `id UUID PRIMARY KEY`, `organization_id UUID NOT NULL`, `team_id UUID NOT NULL`, `user_id UUID NOT NULL`, `role TEXT NOT NULL CHECK (role IN ('member', 'manager'))`, `status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive'))`, `created_at`, `updated_at TIMESTAMPTZ NOT NULL`, `assigned_by UUID REFERENCES auth.users(id) ON DELETE RESTRICT`.
- Composite FK `(organization_id, team_id) -> teams(organization_id, id) ON DELETE RESTRICT` and `(organization_id, user_id) -> organization_memberships(organization_id, user_id) ON DELETE RESTRICT` prevent cross-organization team assignments.
- Unique `(team_id, user_id)`; indexes for active user/team lookup.
- A Team Manager must have an active organization membership with role `team_manager`, an active `team_memberships` row with role `manager`, and a matching team in the same organization with `teams.status = 'active'`. The resolver checks each relationship and fails closed on missing or unexpected status values. Route handlers must filter every managed team operation by the resolved `CurrentUser.team_ids`. Verify these proposed status columns and constraints against the live schema in Phase 0.
- **Local code contract:** `CurrentUser.team_ids` remains the validated Team Manager scope; active `role = 'member'` rows for an `employee` are separately exposed as `CurrentUser.member_team_ids`, after the same organization, user, membership-status, and active-team checks. A manager row cannot grant Team Manager scope to an Employee. These resolver queries depend on the proposed columns and role values; they do not prove that the schema is deployed or approved. Member 4 production services remain unavailable until their repository and ownership checks consume these scopes.
- Skills/capabilities and assignment/availability tables are deferred; do not add them as part of this security migration.

### Resource ownership boundaries

- `projects` remains the shared canonical discovery record. A separate organization-opportunity association should hold each organization's qualification, commercial-fit score, eligibility, ownership, collaborators, and assignment history. Do not add `organization_id` to the shared project row or restrict an employee's organization-wide project browsing to a team.
- `duplicate_records` remains global deduplication data only if a fresh catalog and source-key review confirm duplicates are global. Keep organization notes, qualification, assignment, and deal data out of it. If duplicate semantics are source- or organization-specific, stop before changing its uniqueness rules.
- `sources` and `keywords` are shared ingestion/classifier configuration in the current code, not employee-owned records. Keep them centrally controlled and source activation disabled pending approval; do not fabricate organization ownership. Their API routes stay blocked in Supabase mode until an approved operator permission and source policy exist.
- `scraping_runs` and schedules describe execution. Keep their routes and scheduler disabled until every run and schedule has a reviewed organization/source relationship and the execution worker enforces it. Never infer tenant ownership from a request-supplied source ID.
- Notifications must be recipient-scoped by Auth user ID and organization ID. Any organization broadcast (`user_id IS NULL`) needs an explicit `organization_id` derived from the actor's active membership and an Admin-only API so broadcasts never leak across organizations. Global cross-organization broadcasts require separate approval, which is deferred. The supplied live table inventory did not include `notifications` or `notification_reads` (defined in `migrations/02_notifications.sql` and queried by `backend/notifications.py`); their live existence and schema must be verified in Phase 0.
- `scraping_schedules` (defined in `migrations/05_scraping_schedules.sql` and queried by `backend/main.py`) was also absent from the supplied live table inventory; verify in Phase 0 and keep `/schedules` blocked in Supabase mode until source/organization ownership is approved.
- Analytics must aggregate organization-opportunity associations and verified organization membership, not the shared global project corpus. Current analytics routes remain blocked.

### `organization_invitations`

- `id UUID PRIMARY KEY`; `organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT`; normalized `email TEXT NOT NULL CHECK (email = lower(trim(email)) AND length(email) > 0)`; fixed invited role `CHECK (role IN ('employee', 'team_manager', 'viewer'))` (never `'admin'`); status `CHECK (status IN ('pending', 'accepted', 'revoked', 'expired'))`; `expires_at TIMESTAMPTZ NOT NULL`; `invited_by UUID NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT` (with `(organization_id, invited_by)` membership validation in the inviting transaction or composite FK `(organization_id, invited_by_membership_id) -> organization_memberships(organization_id, id)`); `accepted_user_id UUID REFERENCES auth.users(id) ON DELETE RESTRICT`; `accepted_at TIMESTAMPTZ`; `revoked_by UUID REFERENCES auth.users(id) ON DELETE RESTRICT`; `revoked_at TIMESTAMPTZ`; `created_at`, `updated_at TIMESTAMPTZ NOT NULL`.
- Store only a cryptographic token digest (`token_digest TEXT NOT NULL UNIQUE`), never the raw invite token. Add a unique partial index for one pending invitation per `(organization_id, lower(email)) WHERE status = 'pending'`; index token digest and expiry.
- Only an active Admin may invite Employee, Team Manager, or Viewer in their own organization. An Admin cannot self-promote or create a second Admin through this endpoint; Admin bootstrap/transfer is an explicit owner-controlled operation.

### `membership_audit`

- `id UUID PRIMARY KEY`, `organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT`, `target_membership_id UUID NOT NULL REFERENCES organization_memberships(id) ON DELETE RESTRICT`, `actor_type TEXT NOT NULL CHECK (actor_type IN ('user', 'system_operator'))`, `actor_user_id UUID REFERENCES auth.users(id) ON DELETE RESTRICT`, `actor_label TEXT` (for non-sensitive operator/change-ticket identifier when `actor_type = 'system_operator'`), action identifier, `before_values JSONB`, `after_values JSONB`, request/correlation ID, and `created_at TIMESTAMPTZ NOT NULL`.
- Enforce `CHECK ((actor_type = 'user' AND actor_user_id IS NOT NULL) OR (actor_type = 'system_operator' AND actor_user_id IS NULL AND actor_label IS NOT NULL AND length(trim(actor_label)) > 0))` so system-operator bootstrap events do not require a fake Auth user FK or falsely attribute bootstrap to the target owner UUID.
- Index `(organization_id, created_at DESC)`, `(target_membership_id, created_at DESC)`, and `(actor_user_id, created_at DESC)`.
- No update/delete API. Enforce append-only behavior with grants/RLS (`SELECT` only for `service_role` if written via `SECURITY DEFINER` RPC, or `SELECT, INSERT` without `UPDATE`/`DELETE`/`TRUNCATE`) and a narrowly owned immutability trigger/function after reviewing function security. Deactivation and role changes append an audit row in the same transaction as the change.
- Do not cascade-delete audit history when a team, membership, or user is deactivated.

## 4. Explicit owner and existing-user reconciliation

The owner must supply the already-confirmed Auth UUID through a private, reviewed operator process (`OWNER_AUTH_USER_UUID` placeholder only in review artifacts). No email-domain match, metadata, first-user rule, signup order, or email confirmation may grant Admin.

Bootstrap sequence, only after approval:

1. Verify the owner Auth UUID exists and is confirmed; verify no profile or membership conflicts. Do not create a second Auth account or change its password.
2. Create or match the Trident organization by the verified stable slug. If the slug exists with different identity/name or ambiguous duplicates exist, abort.
3. Link the profile ID to that exact Auth UUID and use the confirmed Auth email. Add no password hash. Store the legacy profile role `admin` only after the role constraint is normalized.
4. Insert exactly one active `admin` membership for that organization and owner UUID. If one already exists, accept only an exact idempotent match; if it conflicts, abort without updates.
5. Insert the owner-bootstrap audit event with `actor_type = 'system_operator'`, `actor_user_id = NULL`, and `actor_label` explicitly recorded as the approved operator / change-ticket reference. Do not infer the actor from the target user.
6. Verify login, `/auth/me`, organization membership, and Admin authorization in staging before enabling production routes.

Existing Auth users are reconciled individually. A matching email is not sufficient identity proof. Existing Viewer accounts stay Viewer. Any existing Admin profile requires a separate owner decision and explicit membership insertion; no automatic promotion is permitted.

## 5. Invitation and management API contracts — proposed only

These contracts are not registered because the required tables and live column definitions do not exist. Do not implement against assumed tables.

- `POST /organizations/current/invitations` — Admin only. Request: `{email, role, expires_in_hours}`; organization is derived from `CurrentUser.organization_id`. Response: `{invitation_id, email, role, status, expires_at}`. Send the one-time link through a configured email provider; do not return the raw token to a general API caller. Block until mail delivery and token storage are reviewed.
- `POST /auth/invitations/accept` — public. Request: `{invitation_token}`. Verify digest, expiry, pending status, and Auth-confirmed email equality. Complete Supabase Auth identity creation through the approved invite flow; create profile, membership, and audit entry only after verification. If Auth identity creation succeeds but DB commit fails, mark/retry the same invitation safely; never issue a successful API session without active membership.
- `GET /organizations/current/members` — Admin only; list active and inactive membership summaries for the current organization using safe profile columns.
- `PATCH /organizations/current/members/{membership_id}` — Admin only; request `{role?, status?}`. Resolve target by both membership ID and current organization inside a PostgreSQL transaction/RPC locking active admin rows (`FOR UPDATE`). Reject self-promotion, cross-org targets, unsupported transitions, and deactivation/demotion of the last active Admin. Deactivate/update stale `team_memberships` if a member is deactivated or changed away from `team_manager`. Write before/after audit in the same transaction.
- `GET /teams` — Admin sees organization teams; Team Manager sees only teams in `CurrentUser.team_ids`; Employee/Viewer access is read-only and limited to approved visibility.
- `POST /teams`, `PATCH /teams/{team_id}`, `POST /teams/{team_id}/members`, `DELETE /teams/{team_id}/members/{user_id}` — Admin only for initial release. A future Team Manager scoped mutation API needs owner approval and must filter by `CurrentUser.team_ids` plus organization on every query.

Until these contracts are implemented against reviewed schema, all user/team mutation endpoints remain absent. The current production API only supports Admin-scoped user listing; it does not support invitation, role change, team CRUD, or team assignment.

## 6. RLS and grants

Use the separate [Supabase grants/RLS hardening proposal](supabase-security-hardening-proposal.md) and [Coordinated Supabase migration plan](coordinated-supabase-migration-plan.md). The application intentionally does not grant direct Supabase Data API access to `anon` or `authenticated`. Newly created organization tables should start with RLS enabled, explicit deny policies (`FOR ALL TO anon, authenticated USING (false) WITH CHECK (false)`), `REVOKE ALL` from `PUBLIC, anon, authenticated, service_role`, and explicit minimum `service_role` table/RPC privileges only (no `GRANT ALL`, `TRUNCATE`, `REFERENCES`, or `TRIGGER`). `service_role` remains server-only and bypasses RLS, so every backend query still needs an organization predicate derived from the verified membership.

The `ensure_rls` event trigger only enables RLS. It does not create policies or revoke grants. Default privileges must be tightened separately for every verified object owner. Do not assume default ACLs are identical across roles or schemas.

## 6A. Knowledge Base actor and Storage dependencies

- Owner bootstrap must create the organization, profile, and exactly one active owner membership in a database-owner-controlled transaction. Normal invitations set `invited_by` to the active inviter and `bootstrap_source` may allow a NULL inviter only for owner bootstrap.
- Organization and team status must be checked by the membership resolver before treating a membership as usable: `organizations.status='active'` and for team managers `teams.status='active'` plus active manager membership should be required. Until this check exists and is tested, organization-scoped APIs remain blocked.
- Resolver code now verifies the returned profile `id` equals the verified Auth subject and rejects an empty membership `id`. The Team Manager query must select every field it validates: `team_id,organization_id,user_id,status,role`; selecting only `team_id` is insufficient and fails against a real PostgREST column projection. The local fake now projects only selected columns to keep this contract covered.
- KB actor UUIDs referencing `auth.users(id)` do not establish organization membership. The review RPC must recheck an active Admin membership for `(p_actor_id, p_organization_id)` under the finalized `organization_memberships` schema. The exact SECURITY DEFINER owner role is unresolved and must be supplied by database-owner preflight evidence.
- KB Storage operations require a verified organization ID and reject missing, malformed, or cross-org paths. Future handlers derive organization and actor identity exclusively from `CurrentUser`; no request-body or query parameter may select organization scope.
- Storage `service_role` bypasses RLS. Route exposure remains blocked; the private bucket and policies must be staged and validated before any `/knowledge` handler is registered.

## 7. Safe migration order and failure behavior

1. Capture a fresh read-only catalog baseline for all relevant tables, functions, triggers, policies, grants, owners, and defaults. Record the result and project identity in the change ticket without printing private user data.
2. Rehearse the separate direct-access grant/RLS hardening transaction in staging. Validate service-role API access and direct Data API denial.
3. Create organization, membership, team, invitation, and audit structures additively with semantic assertions. Abort if an object already exists with an incompatible definition; `CREATE TABLE IF NOT EXISTS` alone is not compatibility validation.
4. Reconcile `public.users`: dependency review for `hashed_password`; expand/normalize role check; remove the UUID generator only after verifying Auth-ID creation; add the Auth FK with restrictive deletion; validate indexes and email uniqueness. Keep the hash column until external dependencies are cleared.
5. Bootstrap the organization/profile/owner membership/audit entry in a separate, explicitly approved data transaction using the verified Auth UUID. No generic `ON CONFLICT DO UPDATE` for identity, role, or owner records.
6. Deploy a compatible backend that fails closed for missing tables, then validate the owner and each role in staging. Enable only the routes whose SQL predicates and RLS/grants have passed cross-organization tests.

Each DDL/data stage must be transactional where supported, emit non-sensitive diagnostics, and abort on conflicts. Never delete Auth users, profiles, projects, sources, scrape history, or audit rows to make a migration pass.

## 8. Rollback and recovery

- Before applying, take and verify a backup and capture schema/ACL snapshots. Rehearse restore in staging.
- If a transaction fails before commit, roll it back and fix the precondition. Do not continue with partial constraints.
- Additive empty tables can be left unused during recovery. Do not drop them if they contain membership, invitation, or audit data.
- If bootstrap data is wrong, disable/deactivate the membership and append a correcting audit entry; do not delete the Auth identity or historical records.
- If code rollout fails, deploy the prior compatible code only while preserving schema and restrictive grants. Membership-dependent routes must remain blocked until a compatible backend is active.
- Do not roll back security by restoring broad `anon`/`authenticated` grants. Recover backend service access with narrow `service_role` grants and forward fixes.

## 9. Approval blockers

- Fresh live catalog baseline and exact constraint/owner/ACL details.
- Confirmation that `hashed_password` can become nullable and identify external consumers before eventual removal.
- Exact role normalization and compatibility window for old integrations.
- Verified organization slug and explicit owner Auth UUID supplied privately at execution time.
- Invitation email provider and recovery behavior for Auth-created/profile-failed states.
- Review/approval of both SQL proposals and a successful staging rehearsal.
- Organization scope implementation for sources, keywords, runs, schedules, notifications, and opportunity associations before enabling those API routes.

No migration or live database action is authorized by this proposal.
