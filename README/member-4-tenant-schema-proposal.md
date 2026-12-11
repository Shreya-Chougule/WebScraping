# Member 4 Business Operations — Tenant Schema Proposal

**Status: review-only design. Not executable, not approved, and not production-ready.**
No SQL was run, no database was contacted, and no existing migration was changed.
This proposal is intended for review by the Project Owner, Members 1, 3, and 4,
and the database owner. It does not authorize route registration, repository
implementation, automation, external messaging, or migration execution.
Use the [Phase 2 owner decision register](./member-4-phase2-owner-decision-register.md)
for the numbered questions, alternatives, approval responsibilities, and
implementation gates. Neither document records an owner approval.

## Application-domain direction adopted for this batch

The Project Owner's implementation instruction accepts these domain rules for
local code and tests only: discovery/qualification remains on the
organization-owned opportunity association; commercial deal stages are
separate; proposal acceptance does not automatically close a deal as Won; and
only an explicit authorized close may set Won/Lost. Follow-up approval records
the actor from verified `CurrentUser` context, not a request field.

These rules do not approve table names, parent keys, transition graphs,
privacy/retention policy, grants, RLS, RPCs, migration execution, or staging
use. All database decisions and the approval record remain pending.

## 1. Scope and evidence labels

This design covers organization-scoped assignments, contacts and communication,
templates, reminders and escalations, deals, proposals, pricing, negotiations,
and their audit/history records. It proposes new Member 4 tables only. It must
reuse the Phase 1 identity/team model and Member 3's canonical opportunity and
Knowledge Base models; it must not create parallel organizations, memberships,
teams, employees, projects, or a duplicate generic audit system.

The following labels are used throughout:

- **Verified local code:** observed in this worktree; not evidence of live
  database state.
- **Existing proposal:** specified by another local design/migration proposal;
  it may be unapproved and unapplied.
- **Proposed here:** a new Member 4 schema requirement that needs owner review.
- **Unresolved:** a decision or catalog fact required before executable DDL.

## 2. Phase 1 and Member 3 structures to reuse

| Structure | Verified local contract | Database status / integration requirement |
|---|---|---|
| Auth identity and profile | `auth.CurrentUser.id` is the authenticated subject. In Supabase mode, `get_current_user` calls `resolve_membership_context`; the resolver loads the profile from `public.users` and does not trust role or organization JWT metadata. `CurrentUser.team_ids` carries validated Team Manager scope; `CurrentUser.member_team_ids` separately carries validated active team memberships for Employees. | Profile columns, FK actions, roles, and the live membership schema are not verified here. The local resolver follows the proposed `team_memberships` contract, not a verified catalog. Legacy auth mode only has local `admin`/`viewer` roles and is not sufficient for Member 4 tenant access. |
| Organizations and memberships | `organization_membership.py` requires exactly one active membership for the user, normalizes roles to `admin`, `employee`, `team_manager`, or `viewer`, and checks `organizations.status = 'active'`. | `README/organization-membership-migration-proposal.md` proposes `organizations`, `organization_memberships`, a unique `(organization_id, user_id)` key, active/inactive/suspended membership states, and a single active organization per user. These are proposals, not verified deployed objects. |
| Teams and team membership | The resolver selects active same-organization team-membership rows for Team Managers and Employees and verifies each referenced team is active in that organization. Manager rows populate `CurrentUser.team_ids`; member rows populate `CurrentUser.member_team_ids`. A manager row is rejected for an Employee. | The membership proposal describes composite organization/team and organization/user relationships. The local employee-team projection depends on those proposed columns/values; it does not verify deployed schema or establish a canonical employee availability/eligibility structure. |
| Canonical opportunities | `projects` is the shared discovery record. Member 3's proposal and repository use `organization_opportunity_associations` to hold organization-specific qualification/workflow and `manual_opportunity_intakes` for private review. Member 4's `QualifiedOpportunityInfo` now names `opportunity_association_id` separately from optional `source_project_id` and accepts only explicit `qualifying_status='approved'` for assignment. | The association migration is proposal-only and the association still needs owner/catalog verification. The proposal does not currently declare `UNIQUE (organization_id, id)`, which Member 4 composite FKs need. Several legacy Member 4 records and service/repository methods still call the association key `project_id`; see the owner decision register. This is not a production mapping or deployed constraint. Never add tenant state to shared `projects`. |
| Knowledge Base | Member 3's proposal defines organization-scoped `knowledge_documents`, `knowledge_document_versions`, and append-only `knowledge_review_events`, with composite organization/document/version constraints. Business Operations may record references only to the exact approved version used. | KB schema is proposal-only and `/knowledge` remains blocked. It must not be used as an assumed deployed FK target. Resolve how `ApprovedKnowledgeEntry.id` maps to a persisted KB version before adding the optional communication-reference table below. |
| Audit conventions | Local proposals include append-only `membership_audit`, `knowledge_review_events`, and `manual_opportunity_audit_events`. | No shared cross-domain `audit_events` table is verified. This design uses typed Member 4 history/event tables with tenant and actor FKs rather than adding a second generic audit framework. A future shared audit service/table requires a separate owner-approved reconciliation. |

### Trust-boundary rules

1. In Supabase mode, handlers must use `CurrentUser.id`, `.organization_id`,
   `.membership_id`, `.role`, and validated team scope. Reject missing or
   malformed tenant context. Do not take organization or actor identity from
   request bodies, URL parameters, or custom JWT metadata.
2. Before every operation, require an active organization and active
   membership. A composite FK proves that the referenced membership belongs to
   that organization; it does **not** prove that the membership is active or has
   the required role.
3. Check role, employee eligibility, ownership, collaborator status, and team
   access in a trusted service operation. Team-scoped access must include the
   organization and the correct role-specific scope: `CurrentUser.team_ids`
   for managed teams, or `CurrentUser.member_team_ids` for Employee team
   membership. A route-level membership dependency and test-adapter checks do
   not substitute for production service/repository authorization.
4. The present `service_role` client bypasses RLS. RLS is defense against direct
   Data API access, not tenant isolation for service-role queries. Every future
   repository operation must include an organization predicate and validate
   child references within that organization.
5. A database function receiving `p_actor_user_id` cannot independently prove
   which end user made an HTTP request when invoked using a shared service-role
   credential. FastAPI must pass only the actor derived from verified
   `CurrentUser`; do not treat a caller-supplied UUID as authorization.

## 3. Shared relational conventions

These are **proposed requirements**, subject to Phase 0 catalog confirmation:

- New tenant-owned rows use UUID primary keys and a non-null
  `organization_id REFERENCES public.organizations(id) ON DELETE RESTRICT`.
  Confirm the UUID generator, schema, naming collisions, and owner before DDL.
- Every table referenced by a tenant-scoped child exposes
  `UNIQUE (organization_id, id)`. Child FKs use
  `(organization_id, child_id)` so a valid UUID from another organization
  cannot satisfy the relationship.
- User/actor/owner references use the proposed unique
  `public.organization_memberships(organization_id, user_id)` key and
  `ON DELETE RESTRICT`. Do not FK operational actors to the legacy
  `public.users.role` field. Deactivation is not deletion.
- Team references use a unique organization/team key and, where a user must
  belong to that team, a composite membership relationship. This requires
  `UNIQUE (organization_id, team_id, user_id)` on `team_memberships` (or an
  equivalent verified key); the current membership proposal's
  `UNIQUE (team_id, user_id)` alone is not the declared composite target.
  `team_id` is nullable only for explicitly organization-wide work.
- Business rows and history use `ON DELETE RESTRICT`; close, retire, redact, or
  deactivate through reviewed workflows instead of cascading away commercial
  records or audit history.
- Mutable records have `created_at` and `updated_at TIMESTAMPTZ NOT NULL`;
  immutable event/history records have `created_at` or `occurred_at NOT NULL`
  and no update/delete operation. Choose timestamp defaults only after owner
  confirms the PostgreSQL conventions.
- For any event that may be generated without an interactive user, store an
  explicit `actor_type` and non-sensitive `actor_label`; require a same-org
  `actor_user_id` for user-originated actions and prohibit a fabricated user ID
  for system/provider events. The exact allowed actor types are table-specific.
- The table specifications below name minimum columns and nullability.
  Additional operational columns require an owner-reviewed model/code mapping;
  they are not inferred from mocks or the unsafe draft migration.

## 4. Proposed Member 4 tables

All tables in this section are **new proposals**, not verified database
objects. Unless stated otherwise, each has `id UUID PRIMARY KEY`,
`organization_id UUID NOT NULL` with the organization FK above, and
`UNIQUE (organization_id, id)`. Standard timestamps and restrictive FKs apply.
Indexes are in addition to PK/unique indexes. No proposed table uses a
cross-organization FK or `ON DELETE CASCADE`.

### 4.1 Assignment, team eligibility, and audit history

| Proposed table | Required and nullable fields | Relationships, uniqueness, indexes, and history |
|---|---|---|
| `organization_employee_assignment_settings` | Required: `user_id`, `availability` (`available`, `busy`, `unavailable`, `on_leave`), `is_eligible`, `max_workload` (non-negative), timestamps. Nullable: `updated_by_user_id`. | `(organization_id, user_id)` references organization membership; updater uses same-org membership. Unique `(organization_id, user_id)`. Index `(organization_id, availability, is_eligible)`. This is assignment-specific configuration, **not** a duplicate employee or membership table. Active employee role/status must be verified by trusted service logic; an FK cannot enforce role. Current workload is derived from current assignments, not stored as a counter. |
| `employee_assignment_setting_events` | Required: `user_id`, event type, occurred time, actor type. Nullable: actor membership/label and before/after availability or eligibility values. | Same-org membership FKs; actor-type/user/label check. Index `(organization_id, user_id, occurred_at DESC)`. Append-only audit for availability/eligibility changes; do not retain a second mutable “employee” profile. |
| `opportunity_assignments` | Required: `opportunity_id`, `assignment_mode`, `status`, `is_current`, `assigned_at`; nullable: `team_id`, `assigned_to_user_id` (NULL only for shared queue), `assigned_by_user_id` (NULL only for system-originated operation, with explicit event actor), `reason`, `ended_at`, `idempotency_key`. | `opportunity_id` references the same-org opportunity association; assigned/assigning users reference same-org memberships; optional `team_id` references same-org team. When both `team_id` and `assigned_to_user_id` are set, a composite FK to `team_memberships(organization_id, team_id, user_id)` proves that the assignee belongs to that team. Check status/owner consistency and valid mode. Partial unique `(organization_id, opportunity_id) WHERE is_current`; partial unique idempotency `(organization_id, idempotency_key)` when non-null. Index current owner and queued order by `(organization_id, assigned_to_user_id, assigned_at)` and `(organization_id, assigned_at) WHERE status='queued'`. All owner changes append `assignment_history` in the same transaction. |
| `opportunity_collaborators` | Required: `opportunity_id`, `user_id`, `added_at`; nullable: `team_id`, `added_by_user_id`, `removed_at`, `removed_by_user_id`. | Same-org opportunity, membership, and optional team FKs; if `team_id` is set, composite FK to `team_memberships(organization_id, team_id, user_id)`. Unique active collaborator `(organization_id, opportunity_id, user_id)` with an explicit replacement/reattachment policy; indexes by opportunity and user. A collaborator can access only the linked opportunity and approved actions; collaborator membership and team status are revalidated on use. Removal is soft/history-preserving, not delete. |
| `assignment_round_robin_state` | Required: `scope_type` (`organization` or `team`), `updated_at`; nullable: `team_id`, `last_assigned_user_id`. | Same-org team and membership FKs. For team scope, require a composite relationship to team membership for `(organization_id, team_id, last_assigned_user_id)`; the exact key/nullable-key design must be verified before DDL. Check `team_id IS NULL` only for organization scope and non-null for team scope. Partial unique index on `organization_id WHERE team_id IS NULL`; unique `(organization_id, team_id) WHERE team_id IS NOT NULL`. A transaction locks this row while assigning and writing history. |
| `assignment_history` | Required: `assignment_id`, `opportunity_id`, `action`, `actor_type`, `created_at`; nullable: `from_user_id`, `to_user_id`, `actor_user_id`, `actor_label`, `details`, `idempotency_key`. | Same-org FKs to assignment, opportunity association, and membership for each non-null user. Check actor type/user/label consistency. Restrict deletes. Unique `(organization_id, idempotency_key)` when non-null; index `(organization_id, opportunity_id, created_at DESC)` and `(organization_id, assignment_id, created_at DESC)`. Append-only; includes manual/round-robin assignment, queue, reassignment, and collaborator add/remove events. |

### 4.2 Contacts, outreach configuration, templates, and communication

| Proposed table | Required and nullable fields | Relationships, uniqueness, indexes, and history |
|---|---|---|
| `contacts` | Required: `opportunity_id`, `name`, `is_verified`, `opted_out`, timestamps. Nullable: `email`, `platform_handle`, `platform_key`, `source_name`, `opted_out_at`. | Same-org opportunity FK and `UNIQUE (organization_id, id, opportunity_id)` for consistent child references. Partial unique lower-case email and normalized `(platform_key, platform_handle)` per organization/opportunity; index `(organization_id, opportunity_id)`. Require `opted_out_at` when opted out. Contact verification/opt-out changes append `contact_events`. PII retention, lawful basis, redaction, and source provenance are owner decisions. |
| `organization_automation_settings` | Required: communication mode, `automatic_sending_enabled` default false, `global_paused` default true until explicit review, permitted channels, non-negative daily limit, timestamps. Nullable: `updated_by_user_id`. | One row per organization (`UNIQUE organization_id`); updater same-org membership FK. No cross-organization global settings. Index not required beyond unique organization key. Changes must be audited. Automation stays disabled regardless of schema presence. |
| `organization_automation_settings_history` | Required: `settings_id`, event type, actor type, occurred time. Nullable: actor membership/label, before/after settings snapshots. | Same-org FK to settings and actor-type/user/label consistency check. Index `(organization_id, settings_id, occurred_at)`. Append-only; redact secrets or personal data from snapshots. |
| `opportunity_automation_overrides` | Required: `opportunity_id`, pause state, timestamps. Nullable: mode/channel overrides, reason, `updated_by_user_id`. | Same-org opportunity and actor FKs. Unique `(organization_id, opportunity_id)`; index organization/opportunity. Per-opportunity pause can only tighten organization policy; it cannot enable a globally disabled channel or automation. Changes audited. |
| `opportunity_automation_override_history` | Required: `override_id`, event type, actor type, occurred time. Nullable: actor membership/label, before/after snapshots. | Same-org FK to override and actor-type/user/label consistency check. Index `(organization_id, override_id, occurred_at)`. Append-only; preserve pause changes. |
| `message_templates` | Required: name, normalized name, template type, current version number, `requires_approved_knowledge`, active flag, creator, timestamps. Nullable: channel and current subject/body snapshot if retained for read optimization. | Creator same-org membership FK. Check template type against `introduction`, `proposal_cover`, `follow_up`, `interested_response`; channel is null or `platform`, `email`, `manual`. Unique `(organization_id, normalized_name)`; index `(organization_id, is_active, template_type)`. Updates create immutable `message_template_versions`; no cross-org templates. |
| `message_template_versions` | Required: `template_id`, positive `version_number`, body, placeholders, creator, created time. Nullable: subject, change note. | Same-org FK to template and same-org membership creator. Unique `(organization_id, template_id, version_number)`. Immutable; version snapshots preserve what was approved/sent. |
| `conversations` | Required: `opportunity_id`, `contact_id`, channel, status, created/updated times. Nullable: `provider_account_id`, `provider_thread_id`, `owner_user_id`, last inbound/outbound timestamps. | Check channel against `platform`, `email`, `manual`; status against `open`, `awaiting_reply`, `replied`, `declined`, `opted_out`, `closed`. Composite same-org opportunity/contact FKs; enforce that contact belongs to the same opportunity. Owner same-org membership FK. Require channel/provider-aware uniqueness; because provider identifiers may be null, the exact partial-index or other null-safe strategy must be selected and validated rather than assuming an ordinary UNIQUE constraint prevents duplicates. Provider account/thread semantics remain unresolved. Indexes `(organization_id, status, updated_at DESC)` and owner. Replies, declines, opt-outs, and closure stop follow-ups through explicit transactional state changes. |
| `conversation_history` | Required: `conversation_id`, event type, actor type, occurred time. Nullable: actor membership/label and non-sensitive details. | Same-org conversation and actor-type/user/label consistency check. Index `(organization_id, conversation_id, occurred_at)`. Append-only reply, decline, opt-out, closure, owner, and channel state history. |
| `messages` | Required: `conversation_id`, `opportunity_id`, `contact_id`, direction, kind, channel, audience fixed to external client, body, delivery status, created time. Nullable: template/version pair, subject, sender membership, idempotency key, external message ID, manual-action reason, error detail, sent time. | Check direction (`inbound`, `outbound`), message kind against the model enum, channel (`platform`, `email`, `manual`), and delivery status against the model enum. Same-org FKs to conversation, opportunity, contact, sender, and optional template version; composite constraints require the conversation/contact/opportunity tuple to match. Template ID and version are both null or both present. Unique idempotency key within organization and channel/provider scope; index `(organization_id, conversation_id, created_at)`. Message content is append-only; delivery state changes are recorded as delivery events, with any denormalized current status updated atomically from the event stream. |
| `message_delivery_events` | Required: `message_id`, event type, actor type, non-negative attempt number, occurred time. Nullable: provider message ID, non-sensitive error code/detail, actor membership/label. | Same-org message and actor-type/user/label consistency check. Unique `(organization_id, message_id, attempt_number, event_type)`; index `(organization_id, message_id, occurred_at)`. Append-only retry/delivery audit. External dispatch is not enabled by this proposal. |
| `contact_events` | Required: `contact_id`, event type (`verified`, `opted_out`, `opt_in_recorded`, `redacted`), actor type, occurred time. Nullable: actor membership/label, reason/source metadata. | Same-org contact and actor-type/user/label consistency check; index `(organization_id, contact_id, occurred_at DESC)`. Append-only consent/verification history; never store raw credentials or unnecessary client details. |
| `message_knowledge_references` (conditional) | Required: `message_id`, `knowledge_document_id`, `knowledge_version_id`; created time. | Same-org message and composite KB version FK `(knowledge_version_id, knowledge_document_id, organization_id)` to the approved KB proposal. Unique `(organization_id, message_id, knowledge_version_id)`. Add only after Member 3 confirms the identifier mapping and KB schema; require active document, completed processing, and approved version in trusted service logic. |

### 4.3 Follow-ups, reminders, and escalations

| Proposed table | Required and nullable fields | Relationships, uniqueness, indexes, and history |
|---|---|---|
| `follow_up_configs` | Required: `opportunity_id`, enabled, mode default manual, non-negative interval list, non-negative retry limit, timestamps. Nullable: updater membership. | Check mode `manual` or `automatic`; same-org opportunity and updater FK. Unique `(organization_id, opportunity_id)`; index organization/enabled. No schedule executes merely because a config exists. |
| `follow_up_config_history` | Required: `config_id`, event type, actor type, occurred time. Nullable: actor membership/label, before/after snapshots. | Same-org config FK and actor-type/user/label consistency check. Index `(organization_id, config_id, occurred_at)`. Append-only; configuration changes do not activate a worker. |
| `follow_ups` | Required: `opportunity_id`, `contact_id`, stage, mode, status, due time, channel, retry counters, created/updated times. Nullable: conversation, template/version, subject/body/context, idempotency key, approval and execution actors/timestamps, sent/cancelled timestamps, error/external ID. | Check mode (`manual`, `automatic`), status (`pending`, `due`, `sent`, `skipped`, `cancelled`, `failed`), channel (`platform`, `email`, `manual`), positive stage, and retry bounds. Composite same-org FKs enforce contact/conversation belongs to the same opportunity; template version and membership FKs are same-org. Unique `(organization_id, idempotency_key)` when present; partial unique active `(organization_id, opportunity_id, contact_id, stage)` for pending/due; due-work index `(organization_id, status, due_at)`. Status/stop-condition changes append `follow_up_history`. |
| `follow_up_history` | Required: `follow_up_id`, action, actor type, created time. Nullable: actor membership, actor label, details. | Same-org FK to follow-up; optional actor membership FK and actor-type/user/label consistency check for user or system event. Index `(organization_id, follow_up_id, created_at)`. Append-only; preserve retries, acknowledgements, skips, cancellations, and failures. |
| `internal_reminders` | Required: recipient `user_id`, reminder type, title, message, dedupe key, created time, read state. Nullable: opportunity/contact/follow-up/escalation references. | Same-org membership FK for recipient; optional references must all belong to same org and consistent opportunity. Unique `(organization_id, user_id, dedupe_key)` to prevent duplicate reminders; index `(organization_id, user_id, is_read, created_at DESC)`. Per-recipient rows prevent organization-wide leakage. |
| `internal_reminder_events` | Required: `reminder_id`, event type, actor membership, occurred time. | Same-org reminder and actor FKs; index `(organization_id, reminder_id, occurred_at)`. Append-only acknowledgement/read-state history where audit is required. |
| `escalations` | Required: reason, severity, status, actor type, created/updated times. Nullable: creator membership/label, opportunity/contact/follow-up/responsible user, details, acknowledgement/resolution actors/times, resolution. | Check reason against the model enum, severity (`low`, `medium`, `high`, `critical`), and status (`active`, `acknowledged`, `resolved`). Every optional member and business reference must be same-org; follow-up/contact/opportunity consistency enforced with composite FKs/checks. Actor type must match user/label fields. Unique active issue key scoped to org (reason and normalized related IDs); index `(organization_id, status, severity, created_at)`. State changes append `escalation_history`; no JSON history blob as the sole audit record. |
| `escalation_history` | Required: `escalation_id`, action, actor type, occurred time. Nullable: actor membership, actor label, details. | Same-org escalation and optional actor FKs with actor-type/user/label consistency check; index `(organization_id, escalation_id, occurred_at)`. Append-only acknowledgement, resolution, and reassignment events. |

### 4.4 Deal pipeline and history

| Proposed table | Required and nullable fields | Relationships, uniqueness, indexes, and history |
|---|---|---|
| `deals` | Required: `opportunity_id`, `contact_id`, title, canonical stage, status, creator, timestamps. Nullable: conversation, owner membership, description, expected close, next action/due time, internal notes, idempotency key, previous stage, closed time. | Check status against the reviewed `open`, `on_hold`, `won`, `lost` domain and enforce consistency with stage/closed time. Same-org opportunity/contact/conversation/member FKs; enforce contact and conversation match the opportunity. Unique `(organization_id, idempotency_key)` when present; indexes `(organization_id, stage, updated_at DESC)`, owner, and opportunity. Do not infer `won` from interest, replies, or proposal status. |
| `deal_stage_history` | Required: `deal_id`, target stage, actor membership, occurred time. Nullable: previous stage, reason. | Same-org deal and actor membership FKs; index `(organization_id, deal_id, occurred_at)`. Append-only; each user stage change and hold/resume/close transition is committed with the deal update. |
| `deal_ownership_history` | Required: `deal_id`, new owner membership, actor membership, occurred time. Nullable: previous owner, reason. | Same-org deal and membership FKs; index `(organization_id, deal_id, occurred_at)`. Append-only, including initial assignment. |
| `deal_activities` | Required: `deal_id`, activity type, description, actor type, created time. Nullable: actor membership, actor label, idempotency key, non-sensitive metadata. | Same-org deal/actor FKs with actor-type/user/label consistency check. Unique `(organization_id, idempotency_key)` when present; index `(organization_id, deal_id, created_at)`. Append-only. |
| `deal_notes` | Required: `deal_id`, author membership, note, created time. | Same-org deal and author FKs; index `(organization_id, deal_id, created_at)`. Append-only; retention/redaction is an owner decision. |

**Stage contract decision:** the superseded project-plan snapshot defines `Discovered`, `Qualified`,
`Ready for outreach`, `Contacted`, `Responded`, `Discussion`, `Proposal sent`,
`Negotiation`, `Won`, and `Lost`, plus `On hold`, `Unresponsive`, `Rejected`,
`Expired`, and `Disqualified`. Member 4's current `DealStage` enum instead has
`NEW`, `INTERESTED`, `DISCOVERY`, and `PROPOSAL_IN_PROGRESS` and omits several
canonical stages. This proposal reserves a checked stage domain matching
the prior project-plan snapshot (normalized lowercase identifiers) but **does not authorize a
mapping**. Member 4, Member 3, and the Project Owner must approve a transition
table and code/data mapping before DDL. Keep terminal `Won`/`Lost` explicit;
interest, reply, or proposal never implies Won.

### 4.5 Proposals, pricing, and negotiation history

| Proposed table | Required and nullable fields | Relationships, uniqueness, indexes, and history |
|---|---|---|
| `proposals` | Required: `deal_id`, `opportunity_id`, `contact_id`, title, three-letter uppercase currency, pricing type (`fixed`, `hourly`, `milestone`, `custom`), positive current version, status, pricing status, creator, timestamps. Nullable: description, scope, deliverables, assumptions, exclusions, timeline, payment terms, expiry/status timestamps, approver, idempotency key. | Check proposal status against the model enum and pricing status against `NOT_SUBMITTED`, `PENDING_APPROVAL`, `APPROVED`, `REJECTED`, `CHANGES_REQUESTED`; same-org FKs to deal/contact/opportunity and membership; enforce proposal deal, contact, and opportunity tuple match. Unique `(organization_id, idempotency_key)` when present; index `(organization_id, deal_id, status, updated_at)`. No fixed price, automatic approval, or automatic acceptance defaults. |
| `proposal_versions` | Required: `proposal_id`, positive version, immutable snapshot, creator, created time. Nullable: previous version and revision reason. | Same-org proposal and creator FKs. Unique `(organization_id, proposal_id, version)`; immutable. Snapshot contains scope, timeline, terms, and currency as reviewed; avoid copying unnecessary contact PII. |
| `proposal_pricing_line_items` | Required: proposal/version, item name, positive quantity, unit, non-negative unit price, bounded discount/tax rates, currency, computed monetary amounts. Nullable: description. | Composite FK to same-org proposal version; index `(organization_id, proposal_id, version)`. Use fixed-precision numeric; compute totals in a trusted transaction and validate currency/rounding policy. Values are configuration/negotiation data, not recommended price rules. |
| `pricing_approvals` | Required: proposal/version, status, requester membership, requested time. Nullable: approver membership, comments, decision time, idempotency key. | Check status against the pricing approval enum. Same-org proposal-version and membership FKs. Unique idempotency within organization; index `(organization_id, status, requested_at)`. Approval decisions append `proposal_audit_events`; requester and approver must be distinct if owner policy requires. |
| `negotiations` | Required: proposal/version, positive round number, status, creator, timestamps. Nullable: client feedback, requested scope/price/timeline/payment changes, internal notes, counteroffer details, idempotency key. | Check status against `OPEN`, `CLIENT_FEEDBACK_RECEIVED`, `COUNTEROFFER_SUBMITTED`, `UNDER_INTERNAL_REVIEW`, `AGREED`, `REJECTED`, `CLOSED`. Same-org proposal/version and member FKs. Unique `(organization_id, proposal_id, round_number)` and idempotency key; index `(organization_id, proposal_id, created_at)`. High-risk terms require employee review; no automatic agreement. |
| `negotiation_events` | Required: `negotiation_id`, event type, actor type, occurred time. Nullable: actor membership/label and non-sensitive comments. | Same-org negotiation FK and actor-type/user/label consistency check; index `(organization_id, negotiation_id, occurred_at)`. Append-only feedback, internal review, status, and agreement/rejection decisions. |
| `counteroffers` | Required: negotiation, proposal/version, original amount, currency, submitting party, status, created/updated times. Nullable: submitting user membership for client-originated offers, counter amount, scope/timeline/payment changes, reason, reviewer, decision time/comments, predecessor, idempotency key. | Check status against `PENDING_REVIEW`, `ACCEPTED`, `REJECTED`, `REVISED`, `WITHDRAWN`; same-org negotiation/proposal-version and optional membership FKs; self-FK predecessor `(organization_id, predecessor_id)` to preserve revision chain. Unique idempotency key; index `(organization_id, negotiation_id, created_at)`. Each revision is a new row; decisions append `counteroffer_events`. |
| `counteroffer_events` | Required: counteroffer, event type, actor type, occurred time. Nullable: actor membership/label, comments. | Same-org counteroffer and actor-type/user/label consistency check; index `(organization_id, counteroffer_id, occurred_at)`. Append-only review/accept/reject/revise/withdraw events. A client submission is not an internal acceptance. |
| `proposal_audit_events` | Required: proposal, event type, occurred time, event actor type. Nullable: actor membership for system events, actor label, description, non-sensitive metadata, idempotency key. | Same-org proposal and optional membership FKs with actor-type/user/label consistency check; unique idempotency key where present; index `(organization_id, proposal_id, occurred_at)`. Append-only status, approval, sharing, withdrawal, expiry, pricing, and negotiation audit. System events use explicit actor type and no fabricated user ID. |

### 4.6 Tenant and referential integrity checklist

- Every business table above stores `organization_id`, directly or through an
  organization-scoped parent; direct storage is preferred for simple predicates,
  composite FKs, and audit scoping.
- Add `UNIQUE (organization_id, id)` to every referenced parent, and composite
  FKs for opportunity, contact, conversation, assignment, deal, proposal,
  template-version, and membership relationships.
- Use check constraints for enums, allowed-null combinations, status/timestamp
  consistency, positive versions, non-negative counts/amounts, and idempotency
  key length. Do not encode role checks as if an FK enforces them.
- Partial unique indexes cover one current assignment per organization
  opportunity, one active follow-up per stage/contact/opportunity, active
  escalation dedupe, and pending idempotency keys.
- No bulk backfill is proposed. Member 4's current repositories are
  in-memory/mock-backed and there is no verified production Member 4 dataset.
  If preflight discovers persistent rows, stop and prepare a separately approved
  data reconciliation plan; never infer or silently backfill tenant ownership.

#### Exact parent keys required by composite foreign keys

These are not all present in the current proposals. Do not write executable DDL
until the database owner and relevant module owner confirm each exact candidate
key and its column order:

| Parent relationship | Required referenced unique key | Evidence/status |
|---|---|---|
| Organization membership | `organization_memberships(organization_id, user_id)` | Declared by the membership proposal; live key unverified. |
| Team membership / assignee or collaborator in a team | `team_memberships(organization_id, team_id, user_id)` | Additive key required; current proposal documents `UNIQUE (team_id, user_id)`, not this composite target. |
| Organization opportunity | `organization_opportunity_associations(organization_id, id)` | Additive key required; current Member 3 proposal has an `id` PK and `(organization_id, canonical_project_id)` uniqueness, but not this exact key. |
| Contact belonging to an opportunity | `contacts(organization_id, id, opportunity_id)` | Proposed in §4.2. |
| Conversation belonging to an opportunity/contact pair | `conversations(organization_id, id, opportunity_id, contact_id)` | Must be added in addition to the owner-approved channel/provider-aware conversation uniqueness strategy; do not assume nullable provider identifiers are unique under a plain UNIQUE constraint. |
| Assignment belonging to an opportunity | `opportunity_assignments(organization_id, id, opportunity_id)` | Must be added so assignment-history references cannot combine a valid assignment and a different same-org opportunity. |
| Follow-up belonging to an opportunity | `follow_ups(organization_id, id, opportunity_id)` | Must be added for escalation/reminder references that carry both IDs. |
| Deal opportunity/contact pair | `deals(organization_id, id, opportunity_id, contact_id)` | Must be added before proposals can enforce that their deal, opportunity, and contact match. |
| Template version | `message_template_versions(organization_id, template_id, version_number)` | Declared in §4.2. |
| Proposal version | `proposal_versions(organization_id, proposal_id, version)` | Declared in §4.5; pricing, approvals, negotiation, and counteroffers must reference this tuple. |
| Knowledge version (conditional) | `knowledge_document_versions(id, document_id, organization_id)` | Declared in Member 3's KB proposal; live schema and id mapping unverified. |

Other FKs to a single tenant parent use its `UNIQUE (organization_id, id)`
key. Add the composite parent key before its child FK, not as an assumed effect
of a primary key on `id`.

#### Lifecycle and interval semantics requiring sign-off

- The verified Member 4 follow-up code stores `interval_hours` and computes an
  omitted initial `due_at` as creation time plus the requested interval (default
  72 hours). The proposal therefore uses **hours**, stored timestamps in UTC,
  and explicit `due_at` as the scheduled instant. For a sequence, the proposed
  reference point is the confirmed preceding outbound `sent_at` (not task
  creation or a failed attempt); absence of a confirmed send means no automatic
  next stage is due. Business-hour calendars, weekends, time zone, and
  escalation thresholds remain owner decisions. No worker is enabled.
- Contact opt-out, reply, decline, opportunity/deal closure, global pause, and
  per-opportunity pause are hard stop conditions. Record the stop and cancel
  outstanding follow-ups atomically with the corresponding state change.
- Stage mapping and state transitions are not established by matching enum
  labels alone. The following table records candidates, not an approved
  conversion:

| Existing Member 4 value | Prior roadmap candidate | Decision |
|---|---|---|
| `NEW` | `Discovered` | Candidate only; Member 4 currently creates deals at `NEW`, while canonical opportunity discovery precedes deal creation. Decide whether this is an opportunity stage or a deal stage. |
| `QUALIFIED` | `Qualified` | Candidate; verify qualification means the same persisted Member 3 state and does not create a second qualification workflow. |
| `CONTACTED` | `Contacted` | Label candidate; define whether this requires a confirmed outbound record. |
| `INTERESTED` | `Responded` | Do not map without owner approval; interest is not the same as any response and is never `Won`. |
| `DISCOVERY` | `Discussion` | Candidate only; approve transition semantics and history mapping. |
| `PROPOSAL_IN_PROGRESS` | `Proposal sent` | Not equivalent without an immutable proposal actually shared/sent; a draft is not a sent proposal. |
| `NEGOTIATION` | `Negotiation` | Candidate; requires approved proposal/negotiation state and human review. |
| `ON_HOLD` | `On hold` | Candidate; approve resume-to-previous-stage rules. |
| `WON`, `LOST` | `Won`, `Lost` | Require an explicit authorized terminal decision and an auditable reason; replies, interest, proposals, and counteroffers cannot set `Won`. |
| Missing from current enum | `Ready for outreach`, `Unresponsive`, `Rejected`, `Expired`, `Disqualified` | Require owner-approved transitions and definitions; do not collapse into `Lost` or infer by elapsed time. |

Member 4, Member 3, and the Project Owner must approve this mapping and a
transition graph before any database enum/check or implementation change.

## 5. Authorization, RLS, grants, and transactional writes

### Application authorization

- Require Supabase-authenticated `CurrentUser` with non-empty verified
  organization and membership IDs. Revalidate active organization/membership
  and role at operation time; fail closed on missing, ambiguous, inactive, or
  malformed context. Legacy/local auth is not accepted for tenant operations.
- Admin may access organization-wide operations. Employees may access their
  assigned opportunities and authorized collaboration. Team Managers are
  limited to validated active `CurrentUser.team_ids`; read/write scope must be
  intersected with same-org `team_memberships`. Viewers are read-only and only
  for explicitly approved records. Membership FKs do not implement these rules.
- Assignment target must be an active same-org `employee` membership and
  eligible/available. Validate team membership, team status, workload, and
  opportunity qualification in the same transaction as the assignment. A
  queued opportunity has no owner. Collaborators receive only their explicit
  opportunity permissions.
- Recheck `organization_opportunity_associations.qualifying_status` before
  creating assignments/deals. The present proposal uses `approved`; Member 3 and
  the owner must reconcile this with the qualification service's actual state.
- Outbound channels remain manual/dry-run only. Do not enable external sending,
  scheduler workers, or automatic follow-up. Contact opt-out, reply, decline,
  closed deal/opportunity, global pause, and per-opportunity pause are mandatory
  stop conditions in the future trusted service.
- Proposal, pricing, and negotiation data are organization-scoped. Price, scope,
  deadline, payment, legal, or other high-risk decisions require a human
  approver. No universal price limits, fixed prices, automatic acceptance, or
  automatic `Won` transition are proposed.

### Database protections

- Enable RLS on every new table and install explicit deny policies for
  `anon`/`authenticated`, consistent with the existing hardening proposal.
  Revoke `PUBLIC`, `anon`, and `authenticated` table/function access.
- The server-only service role bypasses RLS. Proposed initial table grants are
  explicit `SELECT` only on the exact tables/columns a reviewed repository
  needs, with no direct table `INSERT`, `UPDATE`, or `DELETE`. All writes must
  use narrowly scoped atomic functions until a repository review demonstrates
  that any direct write can preserve the same tenant, transition, idempotency,
  and audit invariants. Append-only history has no update/delete path. Never
  grant `TRUNCATE`, `REFERENCES`, `TRIGGER`, or `ALL`; grant sequence access
  only if the approved schema and implementation require it.
- Do not add a generic `business_operation_audit_events` table on top of the
  typed histories in this proposal. Domain history tables are the proposed
  audit records; if an existing shared audit table is found in Phase 0, stop and
  reconcile before creating a second audit system.
- Multi-row operations must be atomic: assignment + cursor + history;
  conversation/message + delivery/idempotency event; follow-up transition +
  history/reminder; deal transition + stage/ownership/activity history; proposal
  revision + immutable version/pricing/audit; approval/negotiation decision +
  event history.
- The current Supabase REST client does not establish an end-user database
  identity when using the service role. Narrow database RPCs may be needed for
  atomic mutations and to withhold direct table write privileges. Any future
  `SECURITY DEFINER` routine requires owner-verified, non-login least-privilege
  ownership; fixed empty `search_path`; schema-qualified references; strict
  non-null and organization/child consistency checks; active member/role/team
  validation; and `EXECUTE` only for the approved server role. The exact owner
  role and ACL are **unresolved** and must not be invented. Do not rely on an
  actor UUID parameter alone as proof of the HTTP caller.

## 6. Review-only migration and deployment plan

The existing [`migrations/06_business_operations.sql`](../migrations/06_business_operations.sql)
contains a deliberate safety exception before its draft DDL. **Leave that
abort intact.** This README is a design proposal, not a replacement executable
migration. The filename's migration number is provisional and must be
coordinated with Member 1; Member 3's Knowledge Base file uses a separate
proposal path and numbering must not be inferred.

### Preconditions and read-only preflight

Before any executable migration is drafted or approved, the database owner must:

1. Confirm project/environment, obtain a verified backup and current migration
   ledger, then inventory schema objects, columns/nullability/defaults,
   constraints, indexes, triggers, RLS, effective table/column/function grants,
   default ACLs, and owners. Do not export user/contact/client data.
2. Verify Phase 1 `organizations`, `organization_memberships`, `teams`,
   `team_memberships`, and `users` definitions, statuses, roles, composite
   unique keys, `invited_by`/bootstrap constraints, FK targets, and ownership.
   The auth resolver's exact-one-active-membership behavior must match the
   schema contract.
3. Verify `projects(id)` and all fields used by the canonical opportunity
   provider; verify whether the association proposal has been approved/applied
   and whether it has `UNIQUE (organization_id,id)` plus
   `UNIQUE (organization_id,canonical_project_id)`. Confirm qualification status
   values and workflow ownership with Member 3.
4. Verify the KB proposal and exact version composite key only if the optional
   knowledge-reference table is retained. Verify names/roles against actual
   catalog; do not infer database owner or function owner from proposal text.
5. Check every proposed table, index, function, policy, and constraint name for
   collisions. Confirm no existing Member 4 business data needs reconciliation.
   Abort on any incompatible partial object; do not rely on `IF NOT EXISTS`.
6. Resolve security decisions in §7 and obtain named owner approvals before
   authoring any executable SQL.

### Proposed creation order

1. After Phase 1 identity and Phase 2 grant/RLS hardening are verified, require
   the approved Member 3 canonical opportunity association as a dependency.
   Do not create another association or alter shared `projects` here.
2. Create assignment settings/events, assignments, collaborators,
   round-robin state, and assignment history.
3. Create organization automation settings/history, contacts and contact
   events, opportunity overrides/history, templates and immutable versions,
   conversations/history, messages, delivery events, and (conditionally) KB
   references.
4. Create follow-up configuration/history, tasks/history, recipient-scoped
   reminders/events, escalations, and escalation history.
5. Create deals and deal stage/ownership/activity/note history using the
   owner-approved canonical stage domain.
6. Create proposals, immutable versions, versioned pricing rows, approvals,
   negotiation rounds/events, counteroffers/events, and proposal audit.
7. Add composite FKs, checks, partial unique indexes, ordinary indexes, RLS,
   deny policies, and the exact reviewed privilege matrix. Add only reviewed
   atomic RPCs after database owner/role review.
8. No backfill is included. Validate all objects and direct API denials before
   considering application work; route registration is a separate approval.

### Transaction boundary

The eventual DDL and required seed/config data must be one explicitly reviewed
transaction where the approved PostgreSQL migration mechanism supports it.
Supabase SQL Editor or managed runners may own the transaction; do not nest
`BEGIN`/`COMMIT` or split dependent statements into independently committed
blocks. If the chosen runner cannot guarantee atomic execution, stop and use an
owner-approved transactional migration runner. No SQL execution is authorized
by this document.

### Migration draft status and approval checklist

The table/constraint specifications above are a **non-executable migration
design**, not a complete SQL script. Do not copy them into
`migrations/06_business_operations.sql` or remove its deliberate safety abort.
The exact composite parent keys, stage domain, employee eligibility source,
actor/RPC identity boundary, and least-privileged function owner are not
approved. Writing runnable DDL before those decisions are settled would encode
guesses as schema facts. No data backfill is specified.

Before a separately numbered, executable SQL draft may be authored, record
explicit approvals for every item:

- [ ] Database owner confirms Phase 0 catalog, migration ledger, owners, ACLs,
  UUID generator, collision-free object names, and rollback/backup procedure.
- [ ] Member 1/database owner verifies membership, team, status, and exact
  composite candidate keys, including the owner-bootstrap/`invited_by` rule.
- [ ] Members 3 and 4 approve the opportunity association and KB version
  parent keys, qualification state, and optional knowledge-reference mapping.
- [ ] Project Owner and Members 1/3/4 approve the stage/transition mapping and
  actor/member/team authorization contract.
- [ ] Project Owner/privacy owner approves contact data purpose, consent,
  retention, redaction, and message/audit retention.
- [ ] Project Owner approves commercial approval boundaries and confirms that
  no reply, proposal, or counteroffer automatically sets `Won`.
- [ ] Database owner identifies and verifies the non-login function owner,
  required schema/table/sequence/RPC privileges, and transactional runner; no
  role name is assumed by this proposal.
- [ ] Project Owner and database owner approve the exact SQL draft, its
  transaction boundary, and staging test/rollback plan.

### Read-only staging validation examples (not executed)

After an owner-approved staging deployment, use catalog-only checks to verify:

```sql
-- Confirm tenant columns and RLS on each approved Member 4 table.
SELECT table_name, column_name, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN (
      'opportunity_assignments', 'contacts', 'conversations', 'messages',
      'follow_ups', 'deals', 'proposals'
  )
ORDER BY table_name, ordinal_position;

SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
      'opportunity_assignments', 'contacts', 'conversations', 'messages',
      'follow_ups', 'deals', 'proposals'
  );

-- Review effective grants; do not treat RLS as protection from service_role.
SELECT table_name, grantee, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'public'
  AND table_name LIKE 'opportunity_%'
ORDER BY table_name, grantee, privilege_type;
```

In addition, owner-approved staging tests must attempt cross-organization
composite-FK violations; inactive member, inactive team, wrong-role, and
cross-team assignments; duplicate current assignments/idempotency keys;
duplicate active follow-ups/reminders; invalid deal transitions; unauthorized
pricing/negotiation approval; and update/delete of immutable histories. Exercise
the API with two organizations and each role using non-production test users.
Verify direct `anon`/`authenticated` access is denied and inspect service-role
privileges individually. Do not return or log client PII in test output.

### Backfill, rollback, and recovery

- Proposed backfill: **none**. In-memory fixtures are not production data.
  If preflight finds business data, pause and create an owner-approved,
  organization-by-organization mapping with validation and idempotency before
  any migration.
- Before commit, a failed migration must roll back as a unit. Fix the failed
  precondition; do not continue past partial DDL or suppress errors.
- Empty additive tables may remain disabled while code is corrected. Drop them
  only after proving no rows, dependencies, grants, or audit history exist and
  receiving database-owner approval.
- Once operational or history data exists, do not drop tables, cascade-delete,
  or erase audit history. Disable route access, revoke the narrowly scoped
  application grants if required, and recover with a forward migration.
- Never restore broad `anon`/`authenticated` grants or use destructive cleanup
  as a migration rollback. Preserve original project, identity, assignment,
  communication, commercial, and audit records.

## 7. Unresolved owner decisions and readiness

The proposal is **ready for technical owner review only**, not for executable
SQL or production use. Resolve the linked decision register before designing
schema-bound persistence. Its recommendations are not approved decisions.
Resolve:

1. Fresh Phase 0 schema/owner/ACL baseline and the Phase 1 membership/bootstrap
   contract, including `invited_by` nullability only for explicit owner
   bootstrap.
2. Approval and exact keys/statuses for Member 3's
   `organization_opportunity_associations`; whether it can be extended with a
   same-org unique key without conflicting with current ownership decisions.
3. Employee assignment settings, active role validation, team membership for
   non-managers, team-scoped assignment policy, and which memberships count as
   eligible employees. No authoritative employee/availability table exists in
   verified local evidence.
4. Reconcile the prior roadmap pipeline stages with the current
   Member 4 enum and transition logic. Confirm terminal-stage, reopen, expiry,
   unresponsive, rejection, and disqualification rules.
5. Contact data lawful basis, verification provenance, retention/redaction,
   opt-out evidence, message-body retention, and audit retention.
6. Decide whether templates may be organization-authored, how approved KB
   versions are identified, and whether contact/client data may appear in
   template contexts.
7. Confirm provider, idempotency, retry, delivery-event, and notification
   boundaries. Automated external messaging and scheduled follow-up remain
   disabled; no provider is authorized by this schema.
8. Define human approval boundaries for pricing, discounts, scope, dates,
   payment terms, legal terms, counteroffers, and proposal acceptance. No fixed
   price or threshold is assumed.
9. Confirm database transaction mechanism, least-privileged function owner,
   service-role table/column/RPC grants, function ownership, and whether a
   server-only `SECURITY DEFINER` RPC pattern is acceptable.
10. Coordinate migration numbering and approval with Member 1/database owner;
    retain the deliberate abort in `migrations/06_business_operations.sql`
    until a separate reviewed implementation replaces it.

## 8. Phase 2 follow-on work

The existing Assignment, Communication, Template, and FollowUp service
classes now accept a request-scoped `TrustedBusinessContext`, require
organization-bound repositories and context-bound providers, and enforce
service-level role/ownership checks on the local synthetic path. The legacy
Supabase assignment adapter still fails closed because its historical queries
were unscoped. The organization-bound in-memory repositories are test-only and
do not prove database isolation or production persistence.

Remaining work is to resolve the owner decisions, verify the live catalog,
produce an approved executable migration proposal, validate it in staging,
implement reviewed persistent tenant repositories and atomic writes, integrate
DealService and ProposalService under the same context boundary, and add
two-tenant database integration tests. Then obtain separate approval for routes,
external communication, and scheduled work. This document and its proposals
do not complete those implementation or deployment steps.

## 9. Route, automation, and staging readiness matrix

This is a current local-code readiness assessment, not an activation request.
The combined router exists in `backend/src/business_ops/router.py`, but it is
not included by `backend/main.py`; `backend/route_security.py` also blocks the
Member 4 prefixes. Service dependencies continue to fail closed. The
individual subrouters require `get_trusted_business_context`, including when
mounted independently. Context-aware local service paths do not activate those
routes and use only test-only in-memory persistence.

| Route family | Current auth in handler | Organization/team/ownership authorization | Persistence and staging | Activation blocker |
|---|---|---|---|---|
| `/assignments` | `require_authenticated`; reassignment uses `require_admin`; route remains blocked. | Context-bound service path checks organization repository, trusted actor, eligible same-org assignees, and employee/manager scope. Team Manager access to an unowned opportunity is denied because no verified opportunity-team relation exists. | Test-only in-memory repository; persistent atomic assignment writer disabled. | Approved opportunity-team relationship where needed, transactional writer, audit and two-org DB tests. |
| `/contacts` | `require_authenticated`; route remains blocked. | Context-bound service path checks approved same-org opportunity and current assignment ownership; contact verification is Admin-only. | In-memory only; privacy/retention not approved. | Persistent contact/consent model and staging isolation tests. |
| `/communications` | `require_authenticated`; global settings use Admin; route remains blocked. | Context-bound service path checks approved opportunity, assignment ownership, contact/conversation relationships, and trusted actor. | Dry-run adapters only; external sending disabled; no staging tests. | Tenant-bound persistence/idempotency, consent/retention, provider/legal approvals. |
| `/automation` | Global settings use Admin; per-opportunity update uses authentication. | Per-opportunity updates lack verified tenant/team authorization. | In-memory settings; scheduler disabled. | Tenant-scoped settings and separate automation approval. |
| `/templates` | `require_authenticated`; route remains blocked. | Context-bound service path scopes repository/provider and approved opportunity/contact relationships; template mutations are Admin-only and company claims are KB-grounded. | In-memory version history; no production KB persistence. | Persistent tenant repository and exact approved KB version references. |
| `/follow-ups` and `/reminders` | Membership-gated subrouters; route remains blocked; due worker remains disabled. | Context-bound service path checks assignment/contact/conversation scope, trusted actors, and personal reminder read receipts. Tenant dispatch requires the explicit resolver/dispatcher; no tenantless broadcast fallback. | In-memory per-user receipts only; scheduler disabled; no staging tests. | Durable audit/read state, transactional idempotency, worker approval and two-org tests. |
| `/escalations` | `require_authenticated`; route remains blocked. | Context-bound service path scopes related opportunity/contact/follow-up and denies caller-selected recipients. | In-memory; no durable audit or capability-backed recipient policy. | Scoped persistent escalation history and explicit reviewer policy. |
| `/deals` | Most handlers use `require_authenticated`; closure takes trusted context. | Closure checks role, but records are not checked against context organization or employee ownership/collaboration; most handlers pass role/actor separately. | In-memory; no staging persistence or audit. | Tenant/owner checks and owner-approved lifecycle mapping. |
| `/proposals`, `/negotiations`, `/counteroffers` | Most handlers use `require_authenticated`; acceptance takes trusted context. | Service role checks do not prove tenant or deal ownership. | In-memory; no tenant-persistent versions/pricing/audit. | Tenant-scoped parent validation, pricing authority, persistent history and staging tests. |

`InMemoryTenantScopedRepository` and
`InMemoryTenantScopedOpportunityProvider` remain test-only contract adapters.
The four services use organization-bound synthetic repositories in new local
context tests; neither set is a production adapter or proves database RLS.

**Staging validation:** not performed. No authorized staging endpoint,
database-owner approval, or staging credentials were established; no connection
was attempted. Require owner-approved staging deployment and the non-production
two-organization/role test matrix above before reconsidering any route.

**Deferred implementation:** repository and authorization work cannot safely be
claimed complete while the parent keys, atomic-write mechanism, and function
owner remain unapproved. Keep service providers returning `503`, preserve the
route block/unregistered state, and do not replace them with process-local
production persistence or mock-shaped Supabase adapters.

## 10. Database-owner handover checklist

This handover describes what must be verified and approved; it is not evidence
that any relation, key, policy, grant, or function exists in a database.

1. **Existing structures and facts:** local code/proposals name `users`,
   `organizations`, `organization_memberships`, `teams`, `team_memberships`,
   `projects`, `organization_opportunity_associations`,
   `knowledge_documents`, `knowledge_document_versions`, and
   `knowledge_review_events`. Their deployed definitions, owners, constraints,
   RLS, and grants are **unverified**. Use the read-only Phase 0 inventory in
   §6 and the [Member 3 staging readiness package](./member-3-staging-readiness.md).
2. **Required new relationships:** review the proposed Member 4 tables in §3:
   assignment/queue/history, contact/communication, follow-up/reminder/
   escalation, deal, proposal/pricing/negotiation, template, and typed history
   records. Do not copy private/global `projects` into tenant tables.
3. **Composite parent keys:** verify or approve candidate keys for
   `(organization_id, user_id)` and `(organization_id, id)` on memberships;
   `(organization_id, id)` on teams, associations, and every tenant-owned
   parent referenced by a child. Verify matching organization/team membership
   keys. These are requirements, not claims about the catalog. See D01-D05.
4. **RLS and grants:** require RLS and explicit deny policies for direct
   `anon`/`authenticated` access. Because the service role bypasses RLS, every
   repository operation must use trusted organization predicates. Grant only
   reviewed required reads and narrowly bounded writes; preserve append-only
   histories. Verify effective grants and default ACLs before and after the
   migration. Do not infer the role name or grants.
5. **Atomic RPC responsibilities:** decide whether narrowly scoped database
   functions are required for assignment + cursor + history; communication
   idempotency + history; follow-up/reminder/escalation transitions; deal
   transitions + history; and proposal/pricing/negotiation version + audit
   writes. Define parameters, actor authorization, parent/child consistency,
   idempotency, and transaction boundaries only after schema review. No RPC
   names or executable function definitions are approved here.
6. **Function owner and execution:** identify an existing verified
   non-login least-privileged owner, or obtain approval for one. Verify fixed
   `search_path`, schema-qualified references, non-null checks, active
   membership/role/team validation, and exact `EXECUTE` ACLs. The function
   owner and privileges remain unresolved; do not invent them.
7. **Migration dependency order:** verify Phase 1 identities/statuses and
   composite keys; verify Member 3 opportunity associations; then sequence
   Member 4 parent tables, children, constraints/indexes, RLS/grants, and any
   RPCs. Preserve `migrations/06_business_operations.sql`'s deliberate abort.
8. **Preflight and recovery:** require owner-confirmed project/role, read-only
   catalog and migration-ledger checks, collision checks, a verified backup,
   and a rehearsed restore. Rollback must account for irreversible history and
   accepted business actions; prefer forward repair and preserve audit records
   rather than deleting them.
9. **Staging tests:** after written approval and deployment to an isolated
   staging project, test two organizations, forged IDs, inactive/ambiguous
   memberships, Team Manager boundaries, employee owner/collaborator scope,
   composite-FK rejection, RLS/direct grants, RPC atomicity/idempotency,
   append-only history, Storage/provider isolation where applicable, and
   restore/recovery. Unit and fake-repository tests are not substitutes.
10. **Outstanding approvals:** all D01-D25 in the
    [owner decision register](./member-4-phase2-owner-decision-register.md)
    remain pending. Database-owner schema/ACL/RPC approval, Project Owner
    business-rule approval, privacy review, provider/legal authorization, and
    staging access/validation are separate gates; no approval is inferred.
