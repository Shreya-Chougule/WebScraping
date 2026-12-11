# Member 4 Phase 2 — Owner Decision Register

**Status: historical decision record with a December 8, 2026 owner-approved
local implementation addendum.** The owner approved the business and
architecture decisions in the addendum below for local code and candidate
migration implementation. That approval does not authorize live database
execution, identity backfill, staging access, route activation, external
messaging, live Storage provisioning, or scheduled automation.

## Executive summary

Current code establishes an authenticated `CurrentUser` membership context and
local Business Operations service contracts, but not a deployed tenant schema
or production persistence. Member 4 still has in-memory repositories. The
legacy unscoped Supabase assignment adapter now fails closed at construction;
it is not a production adapter. Its router is unregistered, service
dependencies fail closed, and route prefixes are blocked.

Additional schema-neutral work adds fail-closed Team Manager context, a
test-only tenant repository contract/adapter, an organization-bound adapter
for approved Knowledge Base versions, and channel-separated in-memory
conversations/idempotency. The test adapter now requires an explicit child
parent field and checks it against a same-tenant visible parent. These changes
have focused unit coverage only; they do not provide persistent isolation,
provider-thread identity, global consent, or complete tenant authorization
across Member 4 services.

For this implementation batch, the Project Owner has accepted application-domain
direction for trusted follow-up approval actors, proposal acceptance versus
deal closure, and the separation of organization-opportunity qualification
from commercial deal lifecycle. This is not formal approval of a database
schema, transition graph, privacy policy, grants/RLS/RPCs, migration, or
staging use. The approval register below remains unsigned and pending.

The blocking decisions are architectural, not just naming questions: the
organization-opportunity parent key, membership/team composite keys, employee
eligibility source, canonical pipeline ownership, atomic-write boundary, actual
database role/ACLs, and business privacy/approval policies are not established
by the local proposals. Resolve these and verify the live catalog before
writing schema-bound repositories or executable DDL. Keep
[`migrations/06_business_operations.sql`](../migrations/06_business_operations.sql)'s
deliberate abort intact.

## Task 4B/4C local integration status (not a production approval)

The current local implementation adds shared authorization primitives in
`backend/src/business_ops/authorization.py`, a request-scoped service factory in
`runtime.py`, a tenant-filtered injected-client read adapter in
`tenant_supabase_repository.py`, and injected team/opportunity/platform
provider adapters in `providers.py`. The in-memory tenant test adapter rejects
Viewer writes and requires validated organization team scope for team-bearing
records. Tenantless notification callbacks now fail closed; the new recipient
resolver requires active same-organization memberships and explicit queue or
pricing-review capabilities.

Task 4C connects the existing `AssignmentService`, `CommunicationService`,
`TemplateService`, and `FollowUpService` operations to an immutable trusted
context, organization-bound test repositories, actor derivation, and scoped
providers. The local in-memory path is accepted only in the explicit test
environment. `DealService` and `ProposalService` are not integrated by Task 4C.
No reviewed persistent business-operations write adapter exists. The
business-operations router remains unregistered, its service dependencies
remain 503 fail-closed, and route-family middleware remains in place.

| Operation family | Intended authority | Current local enforcement | Activation state |
|---|---|---|---|
| Organization opportunity discovery/read | Admin, Employee, Team Manager, Viewer; active verified organization | Trusted context and org-bound provider contract; not wired into legacy M4 service reads | Blocked |
| Assignment create/reassign/queue recovery | Admin; Team Manager only within validated managed teams | Context-bound service derives actor and validates scoped candidate/owner; team managers cannot act on unowned rows without a verified opportunity-team relation | Blocked pending persistent atomic writer |
| Assigned work and collaboration | Admin within org; Employee/Team Manager only for owned, collaborated, or validated-team records | Actual service operations now check context, role and owner/team scope using organization-bound test repositories | Blocked pending persistent tenant writer and staging tests |
| Contacts, outreach, conversations, follow-ups | Trusted same-org context plus assigned/contact ownership and approved channel capability | Actual service operations now check context, opportunity assignment, contact/conversation parent, trusted actor, and approved KB/platform providers; dispatch remains dry-run/manual | Blocked pending persistence, privacy and provider approvals |
| Deals and proposals | Authorized same-org assigned/managed work; commercial decisions require specific permission | Role helper rejects Viewer; explicit pricing reviewer capability is required in recipient resolution, but full service wiring is incomplete | Blocked |
| Team and employee resolution | Active same-org memberships, role-specific managed/member teams, explicit eligibility/capacity data | Injected provider contract validates org/status/role and fails without eligibility/workload source | Blocked pending authoritative provider and policy |
| Business event notifications | Active same-org event-authorized recipient; explicit queue/pricing reviewer capability | Resolver and tenant dispatcher contract implemented; legacy tenantless helper calls suppress dispatch | Blocked pending tenant-owned storage/dispatcher |
| Audit/version/state transitions | Trusted actor, same-org parent, append-only history and atomic transaction | Assignment/follow-up/template history actors are trusted locally; process-local state does not provide durable append-only/atomic guarantees | Blocked pending approved schema and transaction contract |

The Supabase adapter only implements organization-filtered reads and validates
returned tenant/team scope; construction requires an explicit column
projection containing the record ID, `organization_id`, and `team_id`, plus an
injected trusted row-authorization policy, so scope checks cannot be bypassed
by over-fetching, missing fields, or an organization-only query. It is not
activated by the application and does not implement writes. Atomic assignment transitions, idempotency, capacity
enforcement, follow-up execution, proposal versioning, pricing approval, and
history append must use approved database transactions/RPCs or equivalent
transactional persistence; process-local locks are insufficient. No owner or
database decision in this register is changed by these local contracts.

## Evidence labels

- **VERIFIED** — directly supported by current local code or a local proposal;
  not proof of deployed database state.
- **RECOMMENDED** — proposed answer, awaiting approval.
- **OWNER DECISION** — requires explicit Project Owner approval.
- **DATABASE OWNER DECISION** — requires explicit database-owner approval.
- **BLOCKED** — the listed work cannot safely proceed without resolution.
- **IMPLEMENTABLE** — the listed narrow work can proceed without guessing a
  database schema or enabling a route.

Member 1/3/4 and the privacy owner are named as consultees where useful; formal
approval is assigned to the Project Owner, database owner, or both.

## Decision register

> **Current status:** The historical recommendations below remain useful for
> rationale, but any statement that opportunity ownership, qualification,
> tenant isolation, assignment policy, communications boundaries, follow-up
> stops, deal/proposal authority, notifications, assistant persistence, or
> schedule configuration is awaiting a *local architecture* decision is
> superseded by the owner approval recorded at the end of this document.
> Database-owner catalog validation, live migration approval, privacy/provider
> approvals, and production activation remain separate and pending.

### Identity, organization, and teams

#### D01 — Tenant and membership candidate keys

- **Question / facts:** Which composite candidate keys are guaranteed for
  cross-tenant references? **VERIFIED:** the membership proposal specifies
  `UNIQUE (organization_id, user_id)`; the local auth resolver requires exactly
  one active membership and an active organization. The membership proposal
  also makes `invited_by` required for normal invitations and permits a null
  inviter only for explicit owner bootstrap. These are proposal/code contracts,
  not verified live constraints. The Member 4 proposal relies on composite
  actor and parent FKs.
- **RECOMMENDED:** after catalog verification, require
  `organization_memberships(organization_id,user_id)` and
  `(organization_id,id)`; `teams(organization_id,id)`; and
  `team_memberships(organization_id,team_id,user_id)` (plus
  `(organization_id,id)` if referenced as a row). Preserve the resolver's
  one-active-organization-per-user contract until an explicit organization
  selector is designed. Enforce the bootstrap-only null `invited_by` rule with
  an explicit bootstrap source/constraint; normal inviter identity must be an
  active same-org Admin at invitation time.
- **Alternatives / consequences:** single-column IDs plus application checks
  are simpler but do not prevent cross-tenant FK combinations. Adding keys is
  additive but may expose duplicate or inconsistent live rows that must be
  reconciled, not silently deleted.
- **Approval / dependency / proceed:** **DATABASE OWNER DECISION** for catalog
  and constraints; **OWNER DECISION** for the single-active-membership product
  rule. **BLOCKED:** tenant FKs and persistence until keys are verified and
  approved. Depends on D02, D04, D05, D22-D25.

#### D02 — Team-membership relationship and Team Manager scope

- **Question / facts:** What proves that a user belongs to a team in this
  organization, and what can a Team Manager do? **VERIFIED:** the membership
  proposal describes `(organization_id,team_id)` and
  `(organization_id,user_id)` relationships and current `UNIQUE
  (team_id,user_id)`. The resolver loads active manager rows into
  `CurrentUser.team_ids` and active employee-member rows separately into
  `CurrentUser.member_team_ids`, validating same-organization active teams.
  This follows the proposed schema and remains unverified against a live
  catalog. The in-memory tenant contract test adapter restricts team-scoped
  operations using the appropriate role-specific scope; it is not connected to
  production services or a database. No team-management API is established.
- **RECOMMENDED:** approve a composite team-member key
  `(organization_id,team_id,user_id)` and same-organization FKs. Initially
  allow Team Managers to read only validated `CurrentUser.team_ids`; reserve
  cross-team and organization-wide access for Admin. Keep team mutations
  Admin-only until separately specified and tested.
- **Alternatives / consequences:** allowing Team Manager mutations now requires
  action-specific policies and last-admin/team-owner controls; broad org scope
  defeats team isolation.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**; consult Member 1. **BLOCKED:**
  production team-scoped queries and writes. The test-only adapter and
  regression checks are implementable without persistence, but do not prove
  service integration or database isolation.

#### D03 — Employee eligibility, availability, and workload

- **Question / facts:** Which active members qualify for assignment, and how
  are capacity and workload calculated? **VERIFIED:** plan lists Available,
  Busy, Unavailable, On leave; model has `is_eligible`, `max_workload` (mock
  default 5), and computed `current_workload`; assignment service's automatic
  path accepts only Available, eligible members under capacity. No canonical
  employee/availability table or approved capacity rule exists.
- **RECOMMENDED:** require active same-org `employee` membership, active
  same-org team membership for team-scoped assignment, explicit assignment
  eligibility/availability, and workload derived from current owned
  assignments. Treat the mock default 5 as non-authoritative; choose any limit
  per organization/team through explicit settings. Do not count collaborators
  as responsible-owner workload unless approved.
- **Alternatives / consequences:** role-only eligibility is simpler but lacks
  availability/capacity; a separate employee profile duplicates membership.
  Storing a counter risks drift under concurrent assignment.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION** for persisted settings and
  business rule; Project Owner decides workload semantics. **BLOCKED:**
  production assignment selection. Pure validation tests can proceed after the
  rule is selected.

#### D04 — Trusted actor, organization, and role source

- **Question / facts:** How are actor and tenant identities supplied to every
  operation? **VERIFIED:** Supabase auth validates the token and resolves
  `CurrentUser` from the active membership; organization/role JWT metadata is
  not trusted. `CurrentUser` carries ID, org, membership, role, and validated
  managed team IDs. The current batch removes caller-supplied actor fields
  from follow-up approval/cancellation and escalation action requests, and
  uses a typed `TrustedBusinessContext` for follow-up approval, proposal
  acceptance, and deal closure. Other Member 4 operations and legacy in-memory
  records are not yet uniformly tenant-scoped.
- **RECOMMENDED:** API handlers derive actor and org exclusively from
  `CurrentUser`; never accept caller-selected organization, actor, or role.
  Pass a typed trusted context inward and revalidate active membership/status
  and action permission. Remove or ignore request-body actor fields at the
  boundary. A service-role RPC may recheck that the actor is active and
  authorized in the named organization, but cannot independently prove that
  its actor parameter is the HTTP caller.
- **Alternatives / consequences:** trusting payload IDs permits impersonation;
  relying on service-role RLS is ineffective because it bypasses RLS.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION** for the trust boundary.
  **IMPLEMENTABLE:** the narrow API/service boundary and regression tests are
  in place without database queries. Persistence remains blocked by D22-D24;
  formal approval remains pending.

### Opportunity relationships and assignment

#### D05 — Canonical organization-opportunity parent and qualification

- **Question / facts:** Which opportunity key do Member 4 records reference,
  and which status makes it assignable? **VERIFIED:** shared `projects` is the
  global discovery record. Member 3's proposal defines one
  `organization_opportunity_associations` row per org/canonical project and
  `qualifying_status` in `pending/approved/rejected`; it lacks
  `UNIQUE (organization_id,id)`. Member 4's normalized provider contract now
  uses `opportunity_association_id`, keeps `source_project_id` separate, and
  requires `qualifying_status='approved'` before assignment and follow-up
  execution. Legacy Member 4
  records and methods still use `project_id` for this relationship:
  `models.py`, `assignment_service.py`, `communication_service.py`,
  `follow_up_service.py`, `deal_service.py`, `template_service.py`,
  `proposal_service.py`, `repository.py`, and `router.py`. Their current
  in-memory/test values must be treated as association IDs, not global project
  IDs. The legacy Member 4 Supabase assignment adapter is disabled because its
  queries were unscoped; no production-safe adapter exists.
- **RECOMMENDED (application direction accepted for this batch):** reference
  the organization-owned association ID, never
  `projects` directly, from assignments, contacts, and deals. Verify/add
  `UNIQUE (organization_id,id)` while retaining
  `UNIQUE (organization_id,canonical_project_id)`. Treat only an explicit
  `qualifying_status='approved'` association as assignable. Define whether workflow
  state belongs to Member 3 qualification or Member 4 workflow before adding
  fields; do not assume a persisted `eligibility_status` column exists.
- **Alternatives / consequences:** adding tenant fields to `projects` or using
  `project_id` directly couples global discovery to tenant business data and
  permits cross-org visibility. A second association table duplicates
  Member 3's model.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**, with Member 3 consulted.
  **BLOCKED:** every tenant-owned opportunity relationship and repository
  query. Depends on D01, D22-D25.

#### D06 — Assignment cardinality, queue, and round-robin scope

- **Question / facts:** Can an opportunity have multiple current owners or
  queue entries, and is rotation org- or team-scoped? **VERIFIED:** the plan
  calls for one responsible owner, optional collaborators, history, round
  robin, and a shared queue if no eligible employee is available. The service
  models one current assignment per `project_id`, a single in-process lock and
  one last-user cursor; the draft SQL has a global unique current row and
  cursor, but is unsafe and aborted.
- **RECOMMENDED:** one current assignment-or-queue row per
  `(organization_id,opportunity_association_id)`, unlimited immutable
  historical rows, and collaborators separate from the owner. Start with
  organization-wide rotation unless the owner explicitly selects team queues;
  persist a per-scope cursor and lock/update it atomically with assignment and
  history. Preserve queue order and require explicit promotion when capacity
  returns.
- **Alternatives / consequences:** multiple current owners conflict with the
  defined responsible owner; an in-memory cursor is not fair under multiple
  workers. Team-specific cursors add policy and concurrency complexity.
- **Approval / dependency / proceed:** **OWNER DECISION** for semantics,
  **DATABASE OWNER DECISION** for atomic uniqueness/locking. **BLOCKED:** persistent
  assignment and queue processing; pure fairness logic can be tested after
  D03/D06 are approved.

### Deal lifecycle

#### D07 — Opportunity workflow versus Deal lifecycle

- **Question / facts:** Does the canonical 15-state pipeline belong to the
  opportunity association, a deal, or both? **VERIFIED:** the superseded project-plan snapshot
  labels Discovered through Won/Lost as deal stages. Member 4 creates a Deal
  only for a qualified opportunity but initializes it at `NEW`; its enum
  contains `NEW`, `QUALIFIED`, `CONTACTED`, `INTERESTED`, `DISCOVERY`,
  `PROPOSAL_IN_PROGRESS`, `NEGOTIATION`, `WON`, `LOST`, `ON_HOLD`.
- **RECOMMENDED (application direction accepted for this batch):** avoid two competing stage fields. Put discovery and
  qualification on the organization-opportunity association; create a
  commercial Deal at the owner-approved qualification boundary and define a
  separate deal lifecycle only if needed. Reconcile the [Project Roadmap](PROJECT_ROADMAP.md) before
  migration; do not quietly reinterpret its canonical labels.
- **Alternatives / consequences:** keep one end-to-end stage on the
  association (least duplication, but requires correcting the “deal pipeline”
  contract); or create a Deal from discovery and make it own all stages (keeps
  plan wording but conflicts with Member 4's qualified-only create flow).
- **Approval / dependency / proceed:** **OWNER DECISION**, with Members 3/4.
  **BLOCKED:** deal schema/service stage fields and transitions. Other
  assignment work is independent.

#### D08 — Stage graph and terminal outcomes

- **Question / facts:** Which transitions are valid, and what do
  Won/Lost/Rejected/Disqualified/Expired/Unresponsive mean? **VERIFIED:**
  current DealService permits only the next item in a reduced sequence,
  `ON_HOLD`, close as Won/Lost, and explicit reopen. The canonical plan adds
  Ready for outreach, Responded, Proposal sent, Unresponsive, Rejected,
  Expired, and Disqualified. Current `INTERESTED` is not proof of a response
  or a win.
- **RECOMMENDED (application direction accepted for this batch):** do not
  automatically transition to Won on proposal acceptance; only an explicit
  authorized deal-close action may set Won/Lost. Separately approve a complete
  transition graph and reason requirements.
  Replies, interest, proposal creation/sharing, and counteroffers never set
  Won. Won/Lost require an explicit authorized decision; reopening is explicit,
  reasoned, and audited. Distinguish client rejection, business
  disqualification, expiry, and unresponsive status; do not infer them from
  elapsed time without a separately approved policy.
- **Alternatives / consequences:** a strict forward-only graph is auditable
  but may need explicit exception transitions; a free-form stage update weakens
  business controls.
- **Approval / dependency / proceed:** **OWNER DECISION**, with Member 4.
  **BLOCKED:** deal transitions. Domain types and tests can be prepared after
  D07/D08 approval. Proposal acceptance must not silently transition Won
  (see D20).

### Contacts and communication

#### D09 — Contact ownership, permitted data, and retention

- **Question / facts:** What contact data may be stored, who may see it, and
  when is it redacted? **VERIFIED:** contacts are linked to an opportunity;
  email/handle/source/name are optional or identifying data, and scraped
  contacts default to unverified. The local schema proposal identifies lawful
  basis, provenance, redaction, and retention as unresolved.
- **RECOMMENDED:** store only data needed for an approved business purpose;
  bind contact to the organization-opportunity; require source/provenance and
  verification before outreach; define access by assigned owner/collaborator
  and Admin; define retention/redaction before production collection. Preserve
  opt-out and minimal audit evidence after redacting unnecessary PII.
- **Alternatives / consequences:** indefinite retention is operationally easy
  but creates privacy and breach exposure; deleting rows can destroy opt-out
  and audit evidence. A retention window must be explicit, not guessed.
- **Approval / dependency / proceed:** **OWNER DECISION** and privacy/data
  owner (**DATABASE OWNER DECISION** for implementation). **BLOCKED:** production contact
  persistence/outreach; DTO/provider interfaces can be reviewed without storing
  data.

#### D10 — Conversation identity and channel uniqueness

- **Question / facts:** Is one conversation shared by all channels, or is a
  separate thread needed per channel/provider identity? **VERIFIED:** the
  in-memory service/repository now distinguishes conversations by
  `(project_id, contact_id, channel)` and returns no ambiguous result for an
  unqualified lookup when multiple channel conversations exist. The in-memory
  key has no organization or provider-thread/account identity, and there is no
  persistent communication repository. The schema proposal now recommends
  channel/provider-aware uniqueness, but its nullable provider-key strategy
  still requires database-owner review.
- **RECOMMENDED:** unique conversation per
  `(organization,opportunity,contact,channel,provider_account_or_thread_key)`;
  provider-specific key may be nullable for manual/email until selected. Enforce
  contact belongs to the same org/opportunity. Keep internal reminders outside
  external conversations. Preserve the local channel split, but do not claim
  provider-thread isolation or use it as a production uniqueness contract.
- **Alternatives / consequences:** one thread for all channels simplifies
  timeline but can merge unrelated provider threads and misapply stop/dedupe
  logic; per-channel rows need provider identity decisions.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**, Project Owner for UX/channel
  behavior and database owner for composite keys. **BLOCKED:** conversation
  persistence and cross-channel dedupe; manual-only interfaces can proceed.

#### D11 — Message and operation idempotency

- **Question / facts:** Which actions require keys, and what is their uniqueness
  scope? **VERIFIED:** many request keys are optional. The in-memory message
  lookup now scopes by legacy project/association ID, key, and channel, but
  has no organization/provider scope or durable uniqueness. A check-then-send
  does not prevent concurrent duplicate sends.
- **RECOMMENDED:** require a caller-supplied or server-generated stable key at
  every retryable create/dispatch boundary; scope it by organization, operation,
  and channel/provider; place a unique constraint and store request/result
  state. Return the original result on retry. Do not claim exactly-once external
  delivery; use an outbox/dispatch state machine and provider idempotency where
  supported.
- **Alternatives / consequences:** optional keys ease manual use but permit
  duplicates; global keys can collide across tenants or operations.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**. **BLOCKED:** durable
  communication/outreach and follow-up retries. Key format can be chosen
  independently for non-persistent unit tests.

#### D12 — Consent, opt-out, verification, and redaction

- **Question / facts:** Is opt-out contact-wide or channel-specific, and how is
  consent evidenced and reversed? **VERIFIED:** `is_verified` defaults false;
  updates can clear opt-out and its timestamp; opt-out changes every
  in-memory channel conversation for that contact within the same
  opportunity. Contact records remain opportunity-scoped, so this is not a
  global cross-opportunity opt-out. No consent evidence model or re-opt-in
  verification policy exists.
- **RECOMMENDED:** global do-not-contact is the default across channels; allow a
  channel-specific preference only if it never overrides global opt-out. Make
  opt-out immediate and monotonic until a verified re-consent event; preserve
  minimal evidence and timestamp/source. Redaction must not restore send
  eligibility.
- **Alternatives / consequences:** channel-specific-only consent is more
  granular but risks sending through another channel after a global request;
  deleting the opt-out signal can re-enable contact.
- **Approval / dependency / proceed:** **OWNER DECISION** and privacy owner.
  **BLOCKED:** any real outbound contact path. Service-level deny checks and
  unit tests are implementable after policy approval.

#### D13 — Automation default, provider, and limits

- **Question / facts:** What communication is automatic, through which
  provider, under whose approval, and with what limits? **VERIFIED:**
  the superseded project-plan snapshot says automatic-by-default; local model defaults to manual
  and sending disabled, and default adapters are mocks/dry-run. No live provider
  or approval to message exists.
- **RECOMMENDED:** for this integration, keep all external dispatch disabled
  and manual/dry-run until provider authorization, consent, idempotency, daily
  limits, pause controls, and staging evidence are approved. Resolve the
  documentation conflict before changing defaults. Automated discovery
  provider status does not authorize outreach providers.
- **Alternatives / consequences:** automatic-by-default aligns with the plan
  but creates irreversible client contact risk; manual-only is safer but adds
  staff workload. Provider-specific limits cannot be invented.
- **Approval / dependency / proceed:** **OWNER DECISION** (provider/legal
  authorization may be separate). **BLOCKED:** external send; dry-run rendering
  can proceed without activation.

#### D14 — Template versions and approved Knowledge Base binding

- **Question / facts:** Are templates mutable, and how is approved knowledge
  referenced? **VERIFIED:** template models keep version snapshots in local
  structures; updates are intended to create versions. Member 4's
  `ApprovedKnowledgeEntry.id` is not yet proven to equal a persisted
  Member 3 KB version ID. KB is proposal-only and blocked.
- **RECOMMENDED:** immutable template versions; messages reference the exact
  template version used. If a message uses knowledge, persist exact approved
  document/version IDs and require approved, active, processed content at
  render time. Do not persist a knowledge FK until Member 3 confirms the
  identifier mapping. Unapproved/manual templates must not be represented as
  verified company facts.
- **Alternatives / consequences:** mutable templates lose what was sent;
  storing only a title or “knowledge entry” string prevents provenance.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**, with Members 3/4. **BLOCKED:**
  durable template history and KB-grounded automation; versioning interfaces
  can be developed independently of the KB FK.

### Follow-ups, reminders, and assignment rules

#### D15 — Follow-up interval units and scheduling anchor

- **Question / facts:** What do intervals measure, when does the clock start,
  and how do business hours apply? **VERIFIED:** Member 4 uses integer
  `interval_hours`; omitted initial `due_at` is `created_at + interval_hours`
  (default 72), while config defaults to `[72,120,168]`. Explicit scheduling
  accepts `due_at`. The plan separately specifies internal reminders at 30
  minutes, 2 hours, and 1 business day; these are not client follow-up
  intervals.
- **RECOMMENDED:** keep client intervals in elapsed UTC hours; for a sequence,
  anchor each next interval to the preceding confirmed outbound `sent_at`.
  Failed attempts, task creation, and manual approval do not advance the
  sequence. Require explicit `due_at` for manual scheduling. Automatic stages
  require a confirmed prior send and approved template. Decide timezone,
  working calendar, and quiet hours before enabling a worker.
- **Alternatives / consequences:** calendar/business hours are more human but
  need holidays/timezone policy; creation-time anchors can send immediately
  after delayed approval or repeated retries.
- **Approval / dependency / proceed:** **OWNER DECISION**; **DATABASE OWNER
  DECISION** for
  persisted schedule fields. **BLOCKED:** automatic scheduling. Explicit manual
  `due_at` and pure UTC arithmetic are implementable after approval.

#### D16 — Reminder deduplication and escalation behavior

- **Question / facts:** What makes a reminder duplicate, and when is an
  escalation acknowledged/resolved/reassigned? **VERIFIED:** plan requires
  read and acknowledged to differ, reminder schedule of 30 minutes/2 hours/1
  business day, and escalation to Admin/backup. The in-memory adapter now
  stores per-responsible-user read receipts, and an unregistered route uses
  `TrustedBusinessContext` to permit only the responsible user to mark a
  reminder read. This is not durable and does not establish organization
  ownership. There is still no read actor/time, dedupe key, separate reminder
  acknowledgement state, or resolved state.
- **RECOMMENDED:** separate read and acknowledgement events; assign a stable
  idempotency key over org, recipient, reminder type, source entity, and
  schedule stage. Escalations remain visible until resolved or reassigned;
  define backup ownership and suppress duplicate active issues. Record retries
  and failures without duplicating notifications.
- **Alternatives / consequences:** read-as-acknowledged hides unresolved work;
  time-window-only dedupe can suppress a legitimate later event.
- **Approval / dependency / proceed:** **OWNER DECISION**; **DATABASE OWNER
  DECISION** for
  unique keys and history. **BLOCKED:** durable reminders/escalations and
  durable read/ack action endpoints until actor/tenant ownership and event
  history are specified. The local read endpoint remains unregistered and
  blocked. Pure reminder policy tests can proceed after rules are signed.

#### D17 — Follow-up stop conditions and atomic cancellation

- **Question / facts:** Which events stop pending client follow-ups? **VERIFIED:**
  `_stop_reason` checks global/opportunity pause, opportunity qualification,
  contact verification/opt-out, and replied/declined/opted-out/closed
  conversations across the available channels for that contact/opportunity.
  Execution cancels on a stop, but this is in-memory and not atomic with all
  source-state changes; cross-opportunity global opt-out is not implemented.
- **RECOMMENDED:** also stop on explicit opportunity/deal terminal or
  disqualification/expiry; record the reason and cancel pending/due work in the
  same transaction as reply, decline, opt-out, closure, or pause. Recheck
  immediately before claiming/dispatching. A pause must never loosen a global
  disable.
- **Alternatives / consequences:** asynchronous cleanup is simpler but leaves a
  send race after opt-out/closure.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**, Project Owner for semantics
  and database owner for atomicity. **BLOCKED:** scheduled/durable execution;
  domain tests are implementable when D08/D12/D15 are approved.

#### D18 — Reassignment, collaborators, and access

- **Question / facts:** Who may assign/reassign, add/remove collaborators, and
  access commercial records? **VERIFIED:** the plan provides one responsible
  owner plus collaborators and Admin reassignment. Local service allows
  collaborator operations based on mock eligibility; API/auth does not yet
  establish tenant ownership or team scope.
- **RECOMMENDED:** Admin may assign/reassign across the organization; an
  authorized Team Manager may manage only in validated teams if that write
  permission is approved; employees may request/release only their own
  assignment, not reassign another owner. Collaborators gain access only to
  the linked opportunity and approved actions, not pricing/legal records by
  default. Reassignment/removal is history-preserving.
- **Alternatives / consequences:** broad employee reassignment permits
  unauthorized ownership changes; collaborators inheriting all deal details
  overexpose sensitive commercial data.
- **Approval / dependency / proceed:** **OWNER DECISION**, with **DATABASE
  OWNER DECISION** for same-org/team references. **BLOCKED:** assignment
  authorization and
  sensitive record access. API policy tests can be prepared independently of
  SQL.

### Proposals, pricing, negotiation, and audit

#### D19 — Pricing authority and escalation thresholds

- **Question / facts:** Which role can set, submit, and approve prices, and what
  requires escalation? **VERIFIED:** the plan says use configurable approved
  limits and escalate major price, scope, deadline, payment, legal, or
  out-of-bound commitments; no fixed prices/limits are approved. Local service
  permits `admin` and `employee`, blocks self-approval, but has no approved
  authority matrix or thresholds.
- **RECOMMENDED:** require independent human approval for all pricing initially;
  creator/requester cannot approve their own. Keep scope, deadline, payment,
  legal, and other high-risk changes escalated. Add configurable limits only
  after written Project Owner approval; never infer a price from code defaults.
- **Alternatives / consequences:** configurable employee autonomy reduces
  delays but needs signed limits and audit; Admin-only approval is safer but
  can bottleneck. No choice permits automatic acceptance.
- **Approval / dependency / proceed:** **OWNER DECISION**. **BLOCKED:** production
  pricing and approval. Approval workflow interfaces can proceed without
  applying any price threshold.

#### D20 — Proposal immutability and acceptance versus Won

- **Question / facts:** Which proposal content is immutable, and does client
  acceptance close a deal as Won? **VERIFIED:** models include versions and
  approval/share/accept states. Earlier service behavior transitioned a linked
  deal to Won; this batch removes that side effect and tests that the deal
  remains unchanged until an explicit authorized close. Database immutability
  and cross-record transaction behavior remain unimplemented.
- **RECOMMENDED (application direction accepted for this batch):** every material edit creates an immutable version; pricing
  rows and approvals bind to that version; a shared proposal is a frozen
  snapshot. Record client acceptance as a proposal event only. A separate
  authorized human action verifies all commercial conditions and closes the
  deal Won with reason/history.
- **Alternatives / consequences:** automatic Won is simpler but can book an
  unverified or conditional acceptance; mutable shared proposals destroy
  evidence of terms presented.
- **Approval / dependency / proceed:** **OWNER DECISION**; **DATABASE OWNER
  DECISION** for
  version keys. **BLOCKED:** proposal persistence and final-state flow. Pure
  snapshot tests can proceed; automatic Won must remain disabled.

#### D21 — Negotiation and counteroffer history

- **Question / facts:** Are negotiation rounds and counteroffers mutable or
  immutable, and who can accept/reject them? **VERIFIED:** models represent
  proposal version, round, client requests, counteroffer amounts/scope/terms,
  predecessor, status, and decision maker. Service updates records and stores
  audit objects in memory; no persistent schema or decision authority exists.
- **RECOMMENDED:** append an immutable event/version for every offer, revision,
  response, and decision; link each to the exact proposal version and
  predecessor. Only an authorized human approves high-risk terms; accepted
  counteroffer does not itself set Deal Won. Enforce currency/amount precision
  and same-org links.
- **Alternatives / consequences:** overwriting the latest offer loses the
  negotiation record; treating counteroffer acceptance as contract completion
  may misstate legal/commercial status.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**.
  **BLOCKED:** durable negotiations/counteroffers; event-model unit tests can
  proceed after D19-D21 are signed.

#### D22 — Audit actor types and immutable history

- **Question / facts:** How are user, system, and provider actions attributed?
  **VERIFIED:** `membership_audit` proposes `user` and `system_operator`; many
  Member 4 history records have nullable `actor_user_id` but no actor type.
  Member 4 repository writes domain rows and history in separate calls.
- **RECOMMENDED:** define typed actors (`user`, `system`, `provider`,
  `system_operator`) with mutually exclusive identity fields. User actor is
  `CurrentUser.id` and same-org membership; system/provider events have no
  fabricated user UUID and carry a non-sensitive run/provider event reference.
  Histories are append-only, tenant-linked, and committed atomically with the
  state change. No update/delete API or broad table grant.
- **Alternatives / consequences:** nullable actor alone is ambiguous; fake
  system user IDs misattribute responsibility. Append-only history may need a
  correction event rather than mutation.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**. **BLOCKED:** all persistent
  writes until actor schema and append-only mechanism are approved. Typed
  domain audit interfaces are implementable independently.

### Database and migration contract

#### D23 — Atomic RPC responsibilities and trusted boundary

- **Question / facts:** Which operations require a database transaction, and
  what does each RPC enforce? **VERIFIED:** REST calls in the partial
  assignment repository are separate reads/writes; service code performs
  state, history, and workload changes in multiple operations. The partial
  adapter filters by `project_id`, not organization, and the remaining domain
  repository is in-memory. A shared service-role client bypasses RLS and does
  not identify the HTTP end user.
- **RECOMMENDED:** use narrow per-domain atomic commands (not a generic
  unrestricted SQL RPC) for: assignment + cursor + history; message/outbox
  idempotency + conversation state; inbound reply/opt-out + stop/cancel work;
  reminder claim/ack + event; deal stage/owner + history; proposal version/
  pricing approval and negotiation/counteroffer + audit. Validate non-null
  IDs, same-org parent/child consistency, active membership/role/team, valid
  state transition, and idempotency inside each transaction. Backend supplies
  only verified `CurrentUser` actor/context; it remains the HTTP identity
  enforcement boundary.
- **Alternatives / consequences:** direct multi-call PostgREST updates risk
  partial history and races; a single broad RPC increases privilege and review
  burden. External network delivery cannot share a PostgreSQL transaction;
  use an outbox and reconcile provider outcomes.
- **Approval / dependency / proceed:** **OWNER DECISION + DATABASE OWNER
  DECISION**. **BLOCKED:** persistent
  multi-row mutations until responsibilities and caller trust boundary are
  accepted. Service-only domain interfaces can be drafted.

#### D24 — Function ownership, grants, RLS, and service role

- **Question / facts:** Which DB role owns functions and what exact rights does
  the application receive? **VERIFIED:** no deployed catalog or verified
  least-privileged function owner is available. Existing proposals explicitly
  treat `service_role` as RLS-bypassing; Member 4's unsafe draft has
  `GRANT ALL` and cascades.
- **RECOMMENDED:** first inspect actual role owners, memberships, ACLs and
  default privileges. New tables get RLS and deny direct `anon`/`authenticated`
  access. Give the server role only reviewed SELECT columns and EXECUTE on
  specific atomic functions; no direct write grants if RPC is the chosen
  transaction boundary; no `ALL`, `TRUNCATE`, `REFERENCES`, or `TRIGGER`.
  Append-only tables get no UPDATE/DELETE. If `SECURITY DEFINER` is necessary,
  use a database-owner-verified non-login least-privilege owner, fixed empty
  `search_path`, schema-qualified references, strict validation, and EXECUTE
  only to the backend service role. RLS does not isolate a service-role client.
- **Alternatives / consequences:** direct service-role DML is simpler but
  bypasses RLS and can bypass approval/audit invariants; no invented role name
  or assumed ACL is acceptable.
- **Approval / dependency / proceed:** **DATABASE OWNER DECISION** for role,
  function owner, and exact grants; Project Owner approves application
  boundary. **BLOCKED:** DB-backed implementation until verified. Query-free
  interface design is **IMPLEMENTABLE**.

#### D25 — Migration order, transaction, and rollback

- **Question / facts:** What is the approved migration baseline, order, and
  recovery model? **VERIFIED:** Phase 1 membership and Member 3 association
  SQL are proposals, not verified deployed schema; migration numbering/ledger
  and live catalog are unknown. Member 4 migration 06 has an intentional
  exception before its unsafe DDL.
- **RECOMMENDED:** database-owner read-only catalog/ACL/owner baseline and
  backup first; verify/apply Phase 1 parent keys, then Member 3 opportunity
  association, then Member 4 tables/FKs/indexes, RLS/grants, and owner-reviewed
  RPCs in dependency order. Use one transaction per approved compatible
  migration with the actual runner's transaction semantics recorded; no
  `IF NOT EXISTS` as a compatibility check and no implicit backfill. On
  failure, roll back before commit; after operational/audit data exists, use a
  forward fix, revoke narrowly, and keep routes blocked rather than dropping
  history or cascading deletes.
- **Alternatives / consequences:** split non-dependent phases can reduce
  transaction size but complicate partial state; destructive rollback risks
  identity, commercial, and audit history.
- **Approval / dependency / proceed:** **DATABASE OWNER DECISION** for catalog,
  runner, sequence and rollback; **OWNER DECISION + DATABASE OWNER DECISION**
  for exact migration approval.
  **BLOCKED:** executable DDL and staging deployment. Review-only plans are
  implementable and are the only current scope.

## Decision dependencies and implementation gates

| Workstream | Decisions that block persistence | Safe work before approval |
|---|---|---|
| Shared tenant repository foundation | D01, D04, D05, D22-D25 | Define repository protocols around a trusted tenant context; no table names, queries, or fake persistence. |
| Assignments and queue | D01-D06, D18, D22-D25 | Pure eligibility/fairness tests after D03/D06; authorization deny tests using verified `CurrentUser`. |
| Contacts and communication | D01, D04, D05, D09-D14, D17, D22-D25 | Keep mocks/dry-run only; test approved-content rendering without dispatch or PII persistence. |
| Follow-ups and reminders | D01, D04-D05, D11-D17, D22-D25 | Pure UTC interval and stop-rule tests after owner choices; do not run a worker. |
| Deals | D01, D04-D08, D18, D22-D25 | Build transition tests only after the canonical state owner selects D07-D08. |
| Proposals/pricing/negotiation | D01, D04-D05, D18-D25 | Snapshot/decimal validation tests; no approval thresholds or automatic Won behavior. |
| Staging, migration, route activation | D01-D25 as applicable, fresh Phase 0 evidence | Prepare checklists only; retain route blocks and the migration abort. |

### Decisions that may be deferred

- A live outreach provider, provider-specific thread identifiers, and
  provider-specific limits may be deferred by keeping external dispatch
  disabled. D10-D13 must be resolved before storing/sending real communication.
- Business-hour calendars, timezone, holidays, and quiet-hour rules may be
  deferred only while schedules require explicit UTC `due_at` and no automatic
  worker runs. The elapsed-hour meaning and sequence anchor in D15 must still
  be approved before automatic follow-ups.
- Knowledge-reference FKs may be omitted from an initial manual-only release;
  they are required before any Knowledge-Base-grounded reply is persisted or
  automated (D14).
- Team Manager write endpoints, organization-specific workload limits, and
  automatic assignment can be deferred; use Admin-only/manual behavior or keep
  assignments blocked until the associated policy is approved.
- None of these deferrals authorizes collecting contact data, enabling
  automatic messaging, or claiming production persistence.

## Approval record — intentionally unsigned

No human or database-owner approval has been supplied in this task. All
decisions remain **PENDING**. Record a decision only after its approver reviews
the exact wording and dependencies; attach the change ticket or meeting record.
Do not treat this blank register as consent.

| Decision ID | Required approver(s) | Status | Approved wording / alternative | Approver name | Date | Change record |
|---|---|---|---|---|---|---|
| D01 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D02 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D03 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D04 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D05 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D06 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D07 | Project Owner | PENDING | — | — | — | — |
| D08 | Project Owner | PENDING | — | — | — | — |
| D09 | Project Owner (privacy/data review) + Database Owner | PENDING | — | — | — | — |
| D10 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D11 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D12 | Project Owner (privacy/data review) | PENDING | — | — | — | — |
| D13 | Project Owner | PENDING | — | — | — | — |
| D14 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D15 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D16 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D17 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D18 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D19 | Project Owner | PENDING | — | — | — | — |
| D20 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D21 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D22 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D23 | Project Owner + Database Owner | PENDING | — | — | — | — |
| D24 | Database Owner + Project Owner | PENDING | — | — | — | — |
| D25 | Project Owner + Database Owner | PENDING | — | — | — | — |

## Current implementation status

- **IMPLEMENTED LOCALLY (application only):** actor fields cannot be supplied
  in follow-up approval/cancel or escalation action request bodies;
  follow-up approval requires a trusted organization context and Admin or
  Employee role; proposal acceptance preserves the proposal event without
  closing a deal; explicit close authorization remains required. The typed
  tenant repository and opportunity-association contracts are schema-neutral
  interfaces, not persistence.
- **LEGACY BOUNDARY:** Member 4 records/services/repository/router listed under
  D05 still name the tenant association `project_id`. No production Supabase
  adapter consumes the typed tenant contracts. The legacy unscoped adapter now
  fails closed at construction. A test-only organization-scoped in-memory
  contract adapter does not prove service integration or database isolation.
- **IMPLEMENTED LOCALLY (synthetic only):** Assignment, Communication, Template,
  FollowUp, Deal, and Proposal services now have request-context-bound paths.
  The six-service runtime requires one shared organization-bound communication
  repository, the same assignment repository for Assignment/Communication/Deal,
  the exact Communication instance for FollowUp, the exact DealService for
  ProposalService, and an explicit pricing-capability resolver. Context-bound
  service methods replace supplied actor, role, and context arguments with the
  verified request context. Synthetic tests exercise assignment, dry-run
  outreach, reply cancellation, deal progression, proposal versioning, pricing
  approval, negotiation, acceptance, and explicit deal closure.
- **FAIL-CLOSED TEAM SCOPE:** The current AssignmentRecord has no verified
  opportunity-to-team relationship. Team Managers therefore cannot access
  DealService records based only on an employee being in a managed team. A
  tenant-owned assignment team key and verified relationship are required
  before Team Manager deal access or assignment is enabled.
- **REMAINING LOCAL WORK:** Durable cross-worker atomicity, complete persistence
  adapters, and production-grade audit history remain unavailable. The local
  runtime does not provide those guarantees. Internal reminders have only
  in-memory per-recipient read receipts.
- **BLOCKED:** production tenant persistence, schema-bound Supabase queries,
  write RPCs, migration execution, staging validation, route enablement,
  external messaging, and scheduled automation.
- **IMPLEMENTABLE:** tenant-scoped synthetic service tests and context-bound
  service contracts; read-only code review; schema-neutral repository
  interfaces; fail-closed authorization tests; migration and staging checklists.
- Existing focused Member 4 and full-suite results are recorded in the
  coordinated migration plan. They exercise local service/mocked behavior and
  do not prove tenant-isolated database persistence.

### Task 4C/4D persistence and activation prerequisites

The following are exact capabilities still needed before the local synthetic
service graph can be backed by production persistence. The names and fields
below refer to the reviewed schema proposal; none are verified live tables.

| Operation group | Required persisted entities and tenant integrity | Atomicity / policy requirement | Status |
|---|---|---|---|
| Assign, reassign, release, queue, recover, collaborate | `opportunity_assignments`, assignment history, queue records, collaborators; each row must bind `organization_id`, opportunity, responsible membership, actor membership, and verified team key where team scope applies. Parent composite keys must prevent mixing same-organization but unrelated opportunity/assignment IDs. | One transaction must enforce one responsible active owner, eligibility/capacity, round-robin cursor or equivalent concurrency control, queue transition, idempotency, and append-only history. Organization-scoped RLS/grants and service-side authorization are both required. | No production write adapter or transaction/RPC is implemented. Opportunity-to-team ownership and eligibility/capacity authority remain unapproved. |
| Communication, contacts, conversations, messages | `contacts`, `conversations`, `messages`, communication settings, opt-outs and idempotency records; same-organization opportunity, assignment, contact, conversation, actor and message relationships. Persist consent/provenance and delivery state without treating a dry run as delivery. | Contact opt-out, message idempotency and history must be transactionally consistent. Dispatch remains disabled until provider, privacy, retention, and tenant-owned persistence are approved. | Synthetic/mock providers only; no production dispatch or persistence. |
| Templates and Knowledge Base references | Tenant-owned template, immutable template-version and approval records; optional `message_knowledge_references` must point to the exact same-organization approved document version and document. | Template/version approval and reference creation must commit consistently; service must recheck active, completed, approved KB version at use time. RLS must cover every tenant-owned row. | In-memory contracts only; KB schema/mapping and persistent FK require Member 3/database-owner confirmation. |
| Follow-ups, reminders, escalations | `follow_ups`, `follow_up_history`, `follow_up_configs`, per-recipient `internal_reminders` and events, `escalations` and history; same-organization opportunity/contact/conversation/assignment/member references. | Stop conditions and cancellation must commit atomically; due-work claim needs a concurrency-safe lease/claim operation; idempotency and append-only history required. Reminder recipients must be individually authorized, never broadcast. | No durable worker, claim operation, notification store, or production dispatcher. Scheduler remains disabled. |
| Deals and activities | `deals`, `deal_stage_history`, `deal_ownership_history`, `deal_activities`, and `deal_notes`; composite same-org links to opportunity/contact/conversation/members, plus assignment relationship for responsibility. | Deal transition/closure, ownership history, activity and idempotency must be one transaction. Won/Lost requires explicit authorized action and reason; proposal acceptance is not a closure signal. | Context-bound synthetic service only; no persistent writer or transaction/RPC. Canonical stage mapping remains pending D07-D08. |
| Proposals, versions, pricing and negotiation | `proposals`, immutable `proposal_versions`, `proposal_pricing_line_items`, `pricing_approvals`, `negotiations`, `negotiation_events`, `counteroffers`, `counteroffer_events`, `proposal_audit_events`; same-org composite links to deal/opportunity/contact/version/member. | Version snapshot and pricing totals, approval decision, audit event and state transition must be transactionally consistent. Enforce reviewer capability and separation of duties in trusted service logic; persist immutable approved/shared snapshots. | Context-bound synthetic service only; pricing-review policy/capability assignment and persistent transaction/RPC remain unapproved/unimplemented. |
| Notifications for all six services | Tenant-owned notification/event rows with recipient membership, event subject, actor, organization, team scope if applicable, and dedupe key. | Resolve and authorize each recipient before inserting; insert recipient rows idempotently with the originating business transaction where required. No global broadcast permission. | Local resolver/event contracts exist; no production notification persistence/dispatch. |

Before enabling any of these operations, the database owner must approve the
exact catalog-validated schema, composite keys, RLS policies and least-privilege
grants, and the service owner must approve the transaction/RPC contract and
failure semantics. Stage migration and rollback rehearsals are required. The
project owner must resolve opportunity-to-team ownership, employee eligibility
and capacity, pricing-review capability assignment, canonical deal stages,
retention/privacy rules, and any provider approvals relevant to the operation.
These are production blockers only; they do not invalidate the local synthetic
service integration or its tests.

## Owner-approved local implementation addendum — December 8, 2026

The Project Owner approved the business decisions in the current implementation
request for **local implementation and candidate migration preparation**:

- Shared canonical discovery records with private organization-opportunity
  associations and authorized manual intake; mandatory eligibility checks and
  configurable commercial scoring remain distinct from classifier confidence.
- Active membership, organization boundaries, composite tenant relationships,
  verified actor context, role-specific team scope, and read-only Viewer access.
- Active employee, availability, capacity, round-robin, single owner,
  authorized reassignment/collaboration, immutable assignment history, and
  transactional ownership changes.
- Contact consent/opt-out, confirmed-outbound follow-ups and stop conditions,
  durable recipient-specific notifications, exact approved Knowledge Base
  versions, user/org-scoped assistant history, explicit pricing capability,
  separation of pricing approval from proposal acceptance, and explicit deal
  closure.
- Organization-scoped schedule configuration with execution disabled.
- Restricted transactional PostgreSQL RPCs for operations requiring atomicity.

Candidate migrations `20261207_04`, `20261208_06`, and `20261208_07` have been
added after the preserved `20261207_01`, `20261207_03`, and `20261207_05` files.
They passed a local PostgreSQL 17.12 synthetic chain/workflow check; this is not
hosted Supabase validation. Implemented injected adapters currently cover
opportunity intake/association reads and RPC writes, assignments, notification
read/dispatch, assistant persistence, and schedule configuration. Existing
Knowledge Base repository operations remain present. The Member 4 durable
communication, follow-up, deal, and proposal repositories and their complete
service/runtime wiring are still incomplete; they must not be represented as
implemented or activated.

### Final persistence implementation update — December 8, 2026

The owner-approved local implementation sequence now additionally includes
`20261208_08_contacts_templates_persistence.sql`,
`20261208_09_deals_proposals_persistence.sql`, and
`20261208_10_followups_persistence.sql`. All nine candidate migrations in the
documented order applied successfully to a newly created disposable local
PostgreSQL 17.12 database. The existing synthetic workflow passed; it does not
yet directly exercise every RPC in migrations 08–10. New injected adapters
cover contact/template operations and follow-up/reminder/escalation RPCs and
are exposed through the scoped persistence-adapter factory. These are
partial repository slices, not a completed six-service persistent runtime.
Message-history persistence wiring, follow-up service/list decoding, deal and
proposal repository adapters, and integration of these repositories into
production service construction remain incomplete. No production feature route
has been activated and no Supabase database was changed.

Migration 10 deliberately leaves `created_by` NULL on pre-existing follow-up
rows rather than attributing creation to the assigned employee. New RPC writes
set the creator from the trusted actor context. Optional migration 02 remains
deferred, and the legacy Member 4 migration guard remains intact.

Still pending outside the approved local implementation decisions: refreshed
live catalog and owner-approved execution, verified Auth identity mapping and
initial Admin/org bootstrap inputs, persistent opportunity-to-team ownership
for Team Manager write scope, authoritative eligibility data, live Storage
provisioning/retention operations, privacy/provider permissions, hosted RLS and
transaction validation, deployment readiness, and route activation. The
optional cross-schema `20261207_02` function-default ACL migration remains
deferred.
