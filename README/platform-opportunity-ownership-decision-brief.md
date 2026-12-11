# Platform Opportunity Ownership and Retention Decisions

## Status
**All six product decisions were approved by the Project Owner for local
implementation and candidate migration preparation.**
This brief now records the approved model and its implementation status. It does
not authorize migration execution or route registration.

Approved implementation:

- Shared canonical `projects` rows plus `organization_opportunity_associations`.
- Private manual intake; explicit Admin linking/publishing only.
- 90-day unlinked-intake expiry.
- Public field allowlist excluding client/contact fields.
- Hard deletion at expiry with minimal non-sensitive audit metadata.
- Active Members see approved association opportunities; submitters/Admins see
  raw intake; Admin-only audit history.

The platform event repository remains append-only and organization-scoped, but
manual platform events now contain no opportunity payload. Private manual intake
is implemented as a separate repository and SQL proposal using the approved
90-day field/retention model. Both `/platforms` and `/knowledge` remain blocked
until migration-owner staging verification and route activation approval.

## December 8, 2026 implementation reconciliation

`migrations/20261207_04_opportunity_qualification.sql` now represents the
approved canonical-project plus private organization-association and
manual-intake model. It retains pending review for intake, separates mandatory
eligibility from commercial qualification, and restricts linking and
qualification configuration to an active organization Admin. The injected
`TrustedSupabaseOpportunityRepository` derives actor and organization from the
verified context and uses the migration RPCs for writes. This candidate was
validated in a disposable local PostgreSQL 17.12 database. It has not been
applied to Supabase; the platform HTTP route remains blocked.

The additive decision is complete for local design. Live schema compatibility,
fresh catalog review, migration-owner approval, staging isolation tests, and
separate route activation approval remain pending.

## Decision 1 - Canonical opportunity ownership

### Alternative A: Shared canonical projects with organization associations

- Keep platform-originated discovery data in a shared canonical `projects` record.
- Store each organization's qualification, commercial fit, eligibility, assignment, deal stage, and notes in a separate organization-scoped association.
- Preserve organization-specific manual intake separately; link it to a canonical project only after an explicit duplicate/reconciliation decision.
- **Consequences:** Avoids duplicate public discovery records and isolates each organization's business actions. Requires an approved association schema, conflict rules, and access controls.
- **Recommendation:** Prefer this model because `projects` is already treated as shared canonical discovery data in the organization migration proposal. Never copy private manual-intake fields into a shared project.

### Alternative B: Organization-owned opportunity copies

- Store each discovery/manual-intake record as a separate organization-owned opportunity, even when equivalent records exist elsewhere.
- **Consequences:** Strong separation and simpler tenant reads, but duplicates discovery metadata and complicates provider refreshes, deduplication, and global reporting.
- **Recommendation:** Use only if the product owner decides the opportunity itself, not just its workflow, is organization-owned.

### Alternative C: Keep only append-only intake events

- Retain the current event-snapshot concept without a canonical opportunity or mutable association.
- **Consequences:** Supports audit and aggregate metrics but cannot safely represent evolving qualification, assignment, ownership, or per-opportunity outcomes. JSON payload retention is difficult to reconcile with deletion requests.
- **Recommendation:** Suitable only as a temporary, non-production integration state. Do not treat snapshots as the finished business model.

**Decision required:** Select A, B, or C, or describe a variant. The recommendation is A.

## Decision 2 - Manual intake and duplicate linking

### Alternative A: Private intake first, explicit link later

- Keep submitted fields private to the submitting organization.
- Create/link a shared canonical project only after validation and duplicate review.
- An identical URL submitted by another organization remains a separate private intake until that organization independently links to canonical public discovery data.
- **Consequences:** Prevents cross-organization disclosure and accidental overwriting of shared discovery content; adds a reconciliation step.
- **Recommendation:** Prefer this model.

### Alternative B: Directly create or update a shared project

- Convert a manual submission immediately into a shared canonical project.
- **Consequences:** May disclose descriptions, client details, contact information, or other user-submitted data to every organization; creates overwrite and attribution risks.
- **Recommendation:** Do not use without explicit content review and a documented public-data boundary.

### Alternative C: Keep manual entries permanently separate

- Never connect manual entries to shared canonical discovery.
- **Consequences:** Maximizes isolation but preserves duplicates and prevents shared deduplication or provider refresh association.
- **Recommendation:** Acceptable if the product intentionally treats manual opportunities as private leads.

**Decision required:** Choose the duplicate-linking behavior. The recommendation is A.

## Decision 3 - Persisted fields and retention/deletion

### Alternative A: Minimize fields and separate retention classes

- Store only fields required for the approved organization workflow.
- Exclude `client_name` and `contact_info` by default; retain free-form description and original URL only if needed for adjudication, with an explicit retention period.
- Keep immutable audit metadata separate from deletable or redactable intake content. Avoid placing personal or free-form content in an append-only event payload.
- **Consequences:** Lower privacy impact and supports deletion/retention requirements; requires a separate private intake record or a reviewed redaction strategy.
- **Recommendation:** Prefer this model. As a starting point, retain unlinked intake for 90 days, then delete or redact content while preserving a minimal non-sensitive audit record. Linked business records follow a separately approved business-record schedule.

### Alternative B: Persist the complete `ExtractedProject` JSON indefinitely

- Preserve all current fields in the append-only `payload JSONB`.
- **Consequences:** Maximizes audit/replay detail but can retain personal data, contact details, and free-form text indefinitely; no direct delete grant currently exists.
- **Recommendation:** Do not approve without privacy/legal review and a concrete exception/deletion process.

### Alternative C: Retain only a URL hash and aggregate event

- Do not persist the submitted document fields; store only event metadata and a one-way canonical URL hash.
- **Consequences:** Minimal retention but no usable opportunity detail or duplicate review after submission.
- **Recommendation:** Choose if the system only needs counts, not a workflow record.

**Decision required:** Approve the field allowlist, unlinked-intake retention period, linked-record retention policy, and whether deletion means hard deletion, redaction, or retention under a legal hold.

## Decision 4 - Organization visibility and audit access

### Alternative A: Organization members see approved/shared opportunities; Admin controls sensitive intake and audit

- Active members may read approved organization opportunities.
- Limit raw/unreviewed intake and contact fields to the submitter and Admins (or to Admins only if submitter attribution is not needed).
- Keep cross-organization access denied. Keep audit history append-only and Admin-only.
- **Consequences:** Supports collaboration while limiting sensitive lead details.
- **Recommendation:** Prefer this role split.

### Alternative B: Admin-only access to all opportunity data

- Only active Admins can read or mutate opportunity and intake records.
- **Consequences:** Smallest authorization surface, but prevents normal employee collaboration.
- **Recommendation:** Use for an initial restricted rollout if role-specific data controls are not ready.

### Alternative C: All active organization members see all intake and audit data

- Allow all roles to read raw intake and review/audit history.
- **Consequences:** Simplest UX but exposes contact and attribution information to viewers and employees who may not need it.
- **Recommendation:** Do not use for raw intake or audit events.

**Decision required:** Approve read visibility for unreviewed intake, approved opportunities, contact fields, and audit history. The recommendation is A.

## Decision 5 - Idempotency and cross-organization duplicates

- Current manual-intake idempotency is scoped by organization and platform, so a normalized URL submitted by two organizations is **not** treated as a tenant-visible duplicate.
- Keep that isolation unless the shared-canonical model is approved.
- If shared linking is approved, use a separately authorized canonical duplicate check that reveals only whether a public canonical record exists; do not reveal another organization's private intake or business state.
- Every outcome event must use a caller-generated, non-empty idempotency key. The database proposal now requires and uniquely constrains the key.

**Decision required:** Confirm that this per-organization duplicate boundary is acceptable while the canonical association model is designed.

## Implementation gate

Until the decisions above are recorded:

1. Keep `/platforms` unregistered and blocked.
2. Do not apply `01_organization_platform_events.sql`; its JSON payload, event retention, and manual-intake storage are explicitly provisional.
3. Do not add organization-opportunity tables, per-opportunity outcomes, shared-project linking, or deletion behavior.
4. Preserve current provider claims: Truelancer is the only implemented automated discovery adapter; Upwork, Freelancer.com, PeoplePerHour, Guru, and Malt remain manual-only.
5. After approval, revise the proposal and repository together, add tests for the approved ownership/visibility/retention rules, and validate the design in staging before route activation.

## Owner approval addendum — December 8, 2026

The Project Owner subsequently approved the shared canonical discovery corpus
with private organization-specific opportunity associations, authorized manual
intake, mandatory eligibility followed by configurable commercial scoring, and
pending-review status when scoring configuration is absent. This supersedes
the local-implementation decisions above that block these additive schema and
service contracts. The candidate implementation is in
`migrations/20261207_04_opportunity_qualification.sql` and
`backend/src/platforms/opportunity_repository.py`.

The approval is for local implementation and candidate migration preparation;
it is not approval to apply SQL to hosted Supabase, publish private intake,
activate `/platforms`, or authorize live provider discovery. The metadata-only
catalog must be refreshed before hosted execution. Identity bootstrap, team
ownership mapping, privacy/retention operations, provider access, hosted
authorization behavior, and staging acceptance remain separately gated.
