# ScrapeScout Frontend–Backend Integration Reference

Status is derived from the current `integration/security-reconciliation`
worktree. Route descriptions below are contracts observed in code, not approval
to activate a blocked route or to assume a proposed database schema exists.

Latest hosted update (2026-12-11): migration 16 and the reviewed platform
outcome-ledger proposal have now been applied in the approved order. Hash checks,
read-only compatibility checks, and hosted security postconditions passed.
Synthetic hosted API tests passed for team create/assign and ledger idempotency,
role enforcement, and tenant isolation. Team/event audit rows remain retained;
the two synthetic organizations are inactive and their four Auth identities
are banned. The loopback process on port 8015 has these two route gates enabled
for the integrated application; no `.env` change was made. The owner process on
port 8000 remains untouched. Truelancer discovery, scheduler execution, and
external dispatch remain gated. A fresh authenticated browser session is still
required for the remaining Playwright pass.

Current review note (2026-12-11): older availability notes below are a
historical snapshot where they conflict with the current execution checkpoint
at the end of this file. Team writes and the platform event ledger now have
local implementations and disposable-database rehearsal evidence, but neither
candidate schema change has been applied to hosted Supabase.

## Availability labels

| Label | Meaning |
|---|---|
| **A — Main API** | Registered in `backend/main.py`. Where noted, available only in the explicit local legacy mode. |
| **B — Isolated local** | Implemented and exercised in standalone synthetic tests, but not registered in the main application. |
| **C — Blocked** | Implemented or partially implemented, but production access is blocked by middleware, missing persistence, or an explicit activation gate. |
| **D — Not implemented** | No matching backend route or service contract was found. |

In Supabase membership mode, `ProductionAuthMiddleware` returns 503 for the
legacy global data families. The Member 3 and Member 4 route prefixes are also
blocked even if someone registers their routers. Passing isolated tests does
not change these availability states.

## Authentication and shared response behavior

| Feature | Route/method | Request and response | Auth and role | Availability |
|---|---|---|---|---|
| Login | `POST /auth/login` | `UserLogin {email,password}` → `TokenResponse {access_token,token_type,user}` | Public credential exchange; production returns Supabase Auth access token and requires confirmed identity plus active organization membership. | **A** |
| Registration | `POST /auth/register` | `UserRegister {email,password,full_name?}` → `TokenResponse` in legacy mode | Public route. Supabase mode returns 503 pending invitation onboarding. | **A** local; **C** production |
| Current user | `GET /auth/me` | No body → `UserResponse` including verified membership and team scope | Bearer token; active membership in Supabase mode. | **A** |
| Logout | `POST /auth/logout` | No body → message | Bearer token; Supabase mode requests Supabase sign-out. A backend token may remain valid until expiry if revocation fails. | **A** |
| User profiles | `GET /users` | No body → list of `UserResponse` | Admin only; organization-scoped profile listing when membership is present. | **A** |
| Team membership | `GET /teams/my-membership` | No body → `TeamMembershipResponse` | Authenticated active member; Viewer denied. Team IDs are taken from verified membership context. | **A** |
| Team access check | `GET /teams/access-check/{team_id}` | Path team ID → `{access,team_id,scope}` | Authenticated member; `can_access_team` enforces organization/managed/member team scope. | **A** |

The frontend sends the bearer token returned by login in the `Authorization`
header. It stores the token and cached profile in `localStorage`; it has no
refresh-token flow. A 401 clears the local session and requires reauthentication.
Logout clears local state even if server revocation fails, and displays that
limitation. Common API errors use FastAPI `detail`; validation is generally 422,
authorization 401/403, missing or concealed records 404, conflicts 409, and
unavailable dependencies 503.

## Current main-application routes

All paths in this table are registered in `backend/main.py`. The production
membership middleware intentionally blocks the indicated global data families
until organization-scoped persistence and authorization are implemented.

| Feature | Actual routes and methods | Request / response contract | Auth / role | Availability |
|---|---|---|---|---|
| Health | `GET /` | No request body; fixed service status object. | Public. | **A** |
| Database connectivity | `GET /test-db` | No body; safe connectivity result only. | Admin dependency. | **A**, read-only diagnostic |
| Projects/opportunities | `GET /projects`, `GET /projects/search`, `GET /projects/{project_id}`; legacy export and writes remain registered | Tenant association records; search filters and pagination. `GET /projects/search` accepts `qualifying_status=pending|approved|rejected` and `sort_by=created_at|qualification_score`; the response includes eligibility status, qualification reason and configuration version when stored. | Verified bearer membership; Admin/Viewer organization read, employee/manager assignment scope. | **A** for the three tenant-scoped reads (hosted verified); legacy export and writes remain **C** |
| Sources | `GET /sources`, `POST /sources`, `PATCH /sources/{source_id}` | `SourceCreate`/`SourceUpdate`; list supports `is_active`; JSON source records. | Bearer auth; mutations Admin only. | **C** in Supabase mode |
| Keywords | `GET /keywords`, `POST /keywords`, `PATCH /keywords/{keyword_id}`, `DELETE /keywords/{keyword_id}` | Keyword schemas; keyword list or changed record/status. | Bearer auth; mutations Admin only. | **C** in Supabase mode |
| Analytics/dashboard | `GET /analytics/dashboard`, `GET /analytics/daily-opportunities` | Aggregates derive from the active organization's opportunity associations; daily date uses Asia/Kolkata. | Verified bearer membership and organization scope. | **A** (hosted verified); no global scraping or scheduler metrics |
| Scraping runs | `GET /scraping-runs`, `POST /scraping-runs`, `PATCH /scraping-runs/{run_id}` | List filters/pagination, `ScrapingRunCreate`, run update; JSON records. | Bearer auth; writes Admin only. | **C** in Supabase mode |
| Manual scraping | `POST /scrape/truelancer/manual` | Empty/optional request object; run summary. | Admin only. | **C** in Supabase mode; do not use for real scraping until source approval |
| Schedules | `GET /schedules/status`, `GET /schedules`, `POST /schedules`, `PATCH /schedules/{schedule_id}`, `POST /schedules/{schedule_id}/pause`, `POST /schedules/{schedule_id}/resume`, `DELETE /schedules/{schedule_id}` | `ScheduleCreate`/`ScheduleUpdate`; list/status JSON. | Bearer auth; schedule mutations Admin only. | **C** in Supabase mode; scheduler activation separately gated |
| Notifications (legacy) | `GET /notifications`, `PATCH /notifications/{notification_id}/read`, `POST /notifications/read-all`, `POST /notifications` | List query `unread_only`, `limit`; manual creation uses `NotificationCreate`; per-user read receipts. | Bearer auth; create Admin only. | **C** in Supabase mode: legacy table/fallback is not an organization-owned notification store |

The main application starts APScheduler only from configured environment, and
refuses scheduler activation in Supabase mode. Keep `SCHEDULER_ENABLED=false`
until source, schedule, tenant, and staging approvals are complete.

## Member 3 routes — selectively available in main

| Feature | Actual routes and methods | Request / response contract | Auth / role | Availability |
|---|---|---|---|---|
| Platform capability matrix | `GET /platforms/capabilities?capability=&automated_only=`; `GET /platforms/{platform_key}/capabilities` | Capability names/profiles JSON. | Active organization member; read only. | **A**: registered and hosted synthetic-auth verified; no provider calls |
| Platform outcomes | `GET /platforms/performance`; `POST /platforms/{platform_key}/outcomes` | Outcomes use `OutcomeEventRequest`, optional idempotency key; organization aggregate/profile. Automated discovery records run status only when its ledger gate is enabled. | Verified member read; Admin write. | **C**: fail-closed because the organization event-ledger schema has not been applied; proposal and local rehearsal exist |
| Manual opportunity intake | `POST /platforms/{platform_key}/manual-ingest` | Normalized intake result, duplicate counts, pending-review association. | Admin only; verified organization/actor. | **A**: hosted synthetic route verified; no external provider call |
| Automated Truelancer discovery | `POST /platforms/truelancer/discover` | `AutomatedDiscoveryRequest { query, max_pages: 1..3, technology?, minimum_budget?, maximum_budget?, budget_currency? }`; persists valid canonical listings to private intake before filter-based promotion. Returns extracted/invalid/duplicate/persistence counts, screening counts, eligibility and qualification outcomes, promotions, saved decisions, and warnings. ScraperAPI only, no direct fallback. | Admin; trusted organization from Supabase Auth. | Owner-authorized bounded retrieval. Fixture route and local PostgreSQL promotion/qualification chain are validated; no new live route call or hosted write was made in this pass. Automatic promotion additionally requires migration 27, an enabled tenant rubric, and all server gates. |
| Private intake review | `GET /platforms/intakes`; `GET /platforms/intakes/{intake_id}/canonical-matches` | Organization-scoped private intake. Truelancer records include current-rubric screening fields, criterion evidence, missing evidence, preliminary range/rank, and `qualification_persistence_status=screened_not_persisted`; the read does not write a qualification. `is_assignable=false` until a separate approved canonical association is persisted. Exact canonical matches expose only public project fields. | Admin sees organization records; employees/managers see only their own submissions; Viewer denied. Canonical search/link are Admin-only. | **A**: tenant scope and role checks; dynamic screening is read-only; auto-promotion is separately gated |
| Canonical linking | `POST /platforms/intakes/{intake_id}/link` | `ManualIntakeLinkRequest { canonical_project_id, idempotency_key }`; links only an existing canonical `projects` row and writes existing audit/history. | Admin only; trusted organization/actor. | **A** for existing migration contract; no canonical project is created or published from private intake |
| Qualification configuration | `GET /platforms/qualification/config`; `PUT /platforms/qualification/config` | Read current organization config; write has expected version, explicit rules, approved weights, enabled flag and idempotency key. | Admin only. | GET and local Admin editor **A**; migrations 14 and 15/postconditions are owner-reported complete. `QUALIFICATION_ATOMIC_RPC_ENABLED` is true in local and Render Blueprint configuration; deployed environment is unverified. No real organization rubric was changed. |
| Opportunity qualification | `POST /platforms/associations/{association_id}/qualification/evaluate`; `POST /platforms/associations/{association_id}/qualification/evidence`; `GET /platforms/associations/{association_id}/qualification/history?limit=50&offset=0` | Evaluation accepts `OpportunityQualificationRequest { idempotency_key }`. Evidence accepts `{ idempotency_key, criteria: { criterion: { score, rationale, source_type, source_reference } } }` and only fills unknown criteria. Reviewer identity is trusted server context and persisted in evidence provenance. History returns bounded before/after state, action, actor and timestamp; idempotency keys are omitted. Missing/disabled config remains pending without fabricated history; active writes use the atomic RPC. | Admin only for evaluation, evidence completion, configuration and private history; association lookup is tenant-scoped. | Owner reports hosted migrations 14 and 15 and their postconditions verified. Initial discovery qualification additionally requires migration 27, locally rehearsed only and pending owner review/approval. |
| Knowledge Base | `GET /knowledge/documents`; `POST /knowledge/documents`; `GET /knowledge/documents/{document_id}`; `GET /knowledge/documents/{document_id}/versions`; `GET /knowledge/documents/{document_id}/review-events`; approve/reject version POSTs; retire POST; `GET /knowledge/versions/{version_id}/download` | Upload is multipart (`title`, `file`, optional description/category); review uses notes; responses contain serialized documents/versions/events or file stream. | Active member reads/uploads per role rules; Admin review/retirement. Organization and actor come from verified membership. | **A**: registered and hosted synthetic DOCX lifecycle, Storage, approval and cross-tenant denial verified |

Automated discovery persists every normalized listing with a valid canonical
platform URL to private organization intake before applying company relevance.
Classifier confidence, company relevance, mandatory eligibility, and commercial
qualification are separate fields and states. A relevance change can be
recomputed from saved intake without requesting the provider again. Automatic
promotion/qualification for Truelancer now runs only after successful private
intake persistence and only for eligible listings matching requested filters
when all server gates and a valid enabled organization rubric are present.
Incomplete or ineligible records remain private and non-assignable. Read-only
screening results are explicitly marked as unpersisted.
In-batch duplicates and persistence errors are reported separately. The
approved RPC returns the idempotent row but does not expose a transaction-safe
inserted-versus-reused flag, so `records_newly_persisted` is `null` and the API
reports pre-run existing rows separately. The owner reports one bounded
ScraperAPI request successfully extracted 15 live Truelancer listings; an
earlier direct HTTP 429 was a separate retrieval path and does not indicate
ScraperAPI failure. Hosted synthetic discovery persisted 15 unique private
intakes and verified idempotent repeat, relevance counts, role checks, and
cross-tenant denial without provider calls. The owner confirmed bounded Truelancer retrieval through ScraperAPI on 2026-12-18; server provider and feature flags still control route availability. Qualification writes

remain gated unless an isolated, explicitly authorized validation process
enables them.

## Member 4 routes ? selectively activated after hosted validation

The combined `business_ops_router` is registered in the main application. The
middleware admits only individually hosted-validated paths. Other mutations and
routes with automatic or external side effects remain gated.

| Feature | Main-app routes now available | Verified authorization / limits |
|---|---|---|
| Assignments | `GET /assignments`; `POST /assignments/{id}/assign|reassign` | Trusted organization; role, owner and team checks; Viewer writes denied. Other assignment operations remain gated. |
| Contacts | `POST /contacts`; `PATCH /contacts/{id}` | Organization and assignment checks; Admin verification; explicit consent remains required. Contact list remains gated. |
| Communications | `GET /communications/conversations[/{id}]`; `POST /communications/outreach/{opportunity_id}` | Tenant, assignment, consent, channel and idempotency checks. Production runtime has no delivery adapter; synthetic/manual confirmation does not send externally. Message/reply routes remain gated. |
| Templates | `GET|POST /templates` | Tenant-scoped read; Admin mutation; approved exact Knowledge Base versions. Other template mutations remain gated. |
| Automation | `GET|PUT /automation/settings`; `PUT /automation/opportunities/{id}` | Admin settings and scoped opportunity override. No scheduler or worker is enabled. |
| Follow-ups | `GET|POST /follow-ups`; `POST /follow-ups/{id}/cancel`; reminder list/read | Requires confirmed outbound communication and same tenant/contact/assignment. Approval and execution routes remain gated. |
| Escalations | Create, acknowledge and resolve routes | Trusted actor, tenant and explicit recipient checks. List remains gated. |
| Deals | Create/detail, stage, hold, resume and explicit close routes | Trusted assignment/ownership checks; proposal acceptance does not close a deal. Other deal mutations remain gated. |
| Proposals and negotiation | Hosted-tested proposal reads/versions, pricing approval, acceptance, negotiations and counteroffer create/accept | Explicit pricing capability and separation of duties; no external sharing. Untested lifecycle mutations remain gated. |

The hosted synthetic API workflow passed 110 assertions, including role denials,
cross-organization isolation, communication and follow-up lifecycle, proposal
pricing/negotiation, explicit deal closure, and persistence through two actual
loopback backend processes. Platform outcomes remain gated because the applied
schema has no approved event ledger. External delivery and scheduled execution
remain disabled.
## Team and notification routes

`GET /teams/my-membership`, `GET /teams/access-check/{team_id}`, and the
organization-scoped Admin directory `GET /teams/manage` are implemented.
Audited team creation (`POST /teams/teams`) and member assignment/removal
(`PUT /teams/teams/{team_id}/members/{user_id}`) are implemented with Admin
authorization, trusted organization scope, server-derived team roles,
idempotency and audit RPCs. The UI and API keep team writes disabled while
`TEAM_MANAGEMENT_WRITES_ENABLED=false`; candidate migration
`migrations/20261211_16_team_management_write_rpcs.sql` passed disposable
PostgreSQL rehearsal but is not installed on hosted Supabase. Invitation,
availability and workforce functionality use their separate contracts and
activation gates.

The legacy `/notifications` endpoints are registered but blocked in Supabase
membership mode because the legacy notification table has no verified tenant
ownership. Locally, `NotificationRecipientResolver` resolves active same-org
recipients by explicit event capability; `InMemoryTenantNotificationStore` is
a synthetic test adapter for recipient, unread-count and read-receipt contracts
only. It is not a production repository or route. Chat escalation can enqueue
only to active same-org Admin recipients with the explicit
`escalation_recipient` capability; otherwise it reports pending/unavailable.
Reminder acknowledgement, notification read and escalation resolution remain
distinct actions.

## Chat routes

| Route | Contract | Auth and scope | Availability |
|---|---|---|---|
| `POST /chat` | `ChatRequest {message,conversation_id?}` → `ChatResponse`, including exact approved Knowledge Base source version references, optional human-readable `application_sources`, and escalation notification status. | Active membership; Viewer cannot send; organization/user are derived from trusted context. | Durable chat API and tenant-bound source hydration have prior synthetic hosted verification. The owner previously verified a live Gemini generation with harmless synthetic content; this Task 5.7-5.15 pass did not repeat external calls. Current provider readiness is reported by `/chat/status` and depends on server-side configuration and consent/DLP checks. |
| `GET /chat/conversations` | `limit`/`offset` → `ConversationListResponse`. | Own conversations only. | Same durable API availability |
| `GET /chat/conversations/{conversation_id}` | → conversation plus ordered messages. | Same organization; owner only except Admin oversight. | Same durable API availability |

The local provider is deterministic and uses approved snippets; its instruction
stripping is heuristic and is not a complete prompt-injection defense for a
future model provider. No external AI provider is configured. Escalation does
not send an external message or approve a commercial decision.

## Frontend integrated in this worktree

Member 2's selectively reviewed frontend contribution from `origin/member2-frontend`
commit `f5ef0c4cc7968341206daf197f6a5a292044907d` is integrated locally. The
branch was inspected without fetching or merging. `App.js` and `App.test.js` were
reconciled with the existing production workspace gate, Admin-only manual
scraping control, Viewer read-only label, and unavailable production workspace.
The existing React 19 / Create React App setup and npm lockfile remain unchanged.

The shared `frontend/src/services/apiClient.js` provides a configurable
`REACT_APP_API_BASE_URL`, development-only localhost default, bearer-token
handling, JSON and FormData support, normalized errors, cancellation-friendly
fetch options, and a 401 callback. It rejects absolute request URLs so the
stored bearer token cannot be sent to caller-controlled origins. It omits
browser credentials. The app stores its backend access token and cached user in
`localStorage`, has no refresh-token flow, clears the local session on 401, and
clears local state on logout even when server signout fails. Cached role data is
only used for navigation and presentation; the API remains authoritative.

Integrated UI includes Dashboard distributions, Assistant, Qualified Leads,
Assignments, Notifications, Team, and Automation Settings pages/components,
plus feedback, modal, keyboard-scroll, mock, and API-client tests. Availability
is deliberately limited:

| UI area | Current behavior | Main-app availability |
|---|---|---|
| Login / current user / logout | Calls `/auth/login`, `/auth/me`, `/auth/logout`; registration hidden in production. | **A**, subject to backend Supabase Auth and active membership configuration |
| Dashboard, Projects, Sources, Scheduler, Scraping Activity, Exports | Existing global endpoints are used only in local workspace mode. | **C** in production; workspace gate displays an unavailable state |
| Qualified Leads | Tenant-scoped page reads persisted decisions and history; Admin criteria editor uses the versioned qualification API and does not invent scores. | Focused API and UI tests; local/Blueprint route flag is enabled, while deployed runtime, real organization config, and end-to-end hosted writes are not verified in this checkpoint. |
| Assignments | UI uses explicit synthetic assignment/availability examples; it is not wired to production assignment persistence. | **B/C** only; business-operations routes are isolated and blocked in main |
| Team | Admin presentation gate; calls `GET /users`, while create/register, role editing and invitation actions are not production onboarding contracts. | **C** in production workspace; only membership read endpoints in the main app are available |
| Automation | Reads legacy sources/keywords/scheduler routes and offers local manual-scrape controls to Admin. | **C** in Supabase mode; no live scraping or scheduler activation |
| Notifications | Legacy notification UI includes broadcast and read controls. | **C** in membership mode; tenant-owned notification API/storage is not available |
| Assistant/chat | Local demo UI calls the isolated `/chat` API; opportunity search uses synthetic records and approved KB retrieval uses exact synthetic versions. Non-demo UI reports unavailable rather than returning browser-only canned success. Backend Chat routes are separately registered but gated without durable dependencies. | **B/C**, no external AI provider |
| Knowledge Base, communication, follow-ups, deals, proposals | No complete production-connected UI flow; any isolated backend tests do not imply production API availability. | **B/C/D** according to route table above |

Production builds hide registration, all data workspace screens, manual scraping,
and the standalone assistant widget. After authentication, production displays
“Workspace data is not enabled” until tenant-owned persistence and route
activation are separately approved. UI role checks are usability controls only;
backend authorization remains authoritative. No demo data is selected after a
failed production API call.

Local commands (from `frontend`): `npm test -- --watchAll=false` and
`npm run build`. For local UI use `npm start` with a non-production build and
only synthetic/local backend configuration. Production requires
`REACT_APP_API_BASE_URL` and a matching HTTPS CORS origin in backend deployment;
no URL or credential is hardcoded. There is no lint or type-check script in
`package.json`.

### Isolated local demonstration (Task 7)

`backend.run_demo` launches a separate loopback-only FastAPI application on
`127.0.0.1:8010`. It uses synthetic identities, organization-bound in-memory
repositories, the existing six-service Business Operations runtime, the local
deterministic chat provider, and synthetic read-only Knowledge Base records. It
is not registered by `backend.main` or Render. See [local-demo.md](local-demo.md)
for exact startup commands and synthetic identities.

The frontend demo UI requires `REACT_APP_DEMO_MODE=true` in a non-production
build and an explicit `REACT_APP_API_BASE_URL=http://127.0.0.1:8010`. Production
builds ignore the demo flag. Failed API calls do not fall back to synthetic
data.

| Feature | Main application | Isolated demo |
|---|---|---|
| Team membership and access | Read-only verified membership/access routes | Same routers against synthetic membership |
| Platform capabilities | Platform route family remains unavailable | Capability reads only; no live scraping or provider call |
| Qualification | Admin API contracts are implemented in the main application, but the demo has no qualification route | Unavailable in the isolated demo; no fabricated qualification score; production qualification writes remain gated outside isolated validation. |
| Knowledge Base | Blocked pending durable storage/review | Synthetic document and version reads; upload/review writes unavailable |
| Member 4 operations | Router remains unavailable in the main app | Existing router backed by scoped process-local adapters |
| Chat | Authenticated persistent conversations; Gemini opt-in remains fail-closed; private data queries use local authorized retrieval | Gemini can receive only a current per-message-confirmed prompt after DLP; internal records and Knowledge Base excerpts stay local; Admin/Employee and verified role-scoped retrieval supported |
| Notifications | No production tenant-owned store | Process-local, recipient-scoped `/demo/notifications` only |
| Team writes, durable follow-up jobs, platform intake | Not implemented/approved | Unavailable |

The local synthetic HTTP workflow exercises assignment, contact verification,
template preview, manually confirmed mock outreach, follow-up cancellation on
reply, deal progression, proposal versioning, explicit pricing review,
negotiation, proposal acceptance, and explicit deal closure. A `manual_sent`
state is only a synthetic manual confirmation and does not mean a message was
delivered externally. Proposal acceptance leaves a deal open until an explicit
authorized close operation.

## Phase 4 frontend integration checklist

1. Keep the production unavailable-workspace gate until tenant-scoped APIs and
   route activation are approved. Do not populate it with demonstration data.
2. Use `/auth/login`, `/auth/me`, and `/auth/logout` with the backend bearer
   token. Do not invent a refresh or invitation API. On 401 require sign-in
   again; distinguish 403, 404, 409, 422 and 503 states.
3. Keep dashboard, project, source, keyword, scraping, scheduler, analytics,
   export, and legacy notification calls unavailable in production membership
   mode; the backend middleware blocks their global data contracts.
4. Keep platform outcome/manual-ingest and Business Operations routes blocked
   in the main application until hosted lifecycle and negative authorization
   tests pass. Platform capability reads, the authenticated Knowledge Base API,
   and durable chat persistence are registered. Opportunity persistence exists,
   but qualification/intake has no registered HTTP contract.
5. `GET /teams/my-membership` and `GET /teams/access-check/{team_id}` are the
   only verified team endpoints in the main app. Do not present team creation,
   invitations, membership mutation, availability, workload, or capacity as
   available APIs.
6. Do not imply assignments, commercial fit, outreach, pricing approval, or
   notification delivery are live. Chat persistence and private Knowledge Base
   storage are durable; AI generation and external delivery remain unavailable.
   Preserve exact unavailable/error states and labels.
7. Run `npm test -- --watchAll=false` and `npm run build` after frontend changes.
   Staging cross-tenant tests and database-owner approvals remain required
   before enabling production navigation.
## Backend-to-frontend handoff status

### Task 8 local lifecycle controls (2026-12-06)

The demo-only workspace now exposes detail and selected lifecycle controls through the existing shared API client. It calls only routes present in the local routers: contact create/update/verify/opt-out; conversation detail; template preview; synthetic outreach preparation; admin pause/resume; follow-up create/approve/cancel; reminder acknowledgement; escalation acknowledge/resolve; deal create/stage/history/activity/note/hold/resume/close/reopen; deal-scoped proposal listing/create, version retrieval/create, pricing and approval, negotiation and counteroffer, and proposal accept/reject; Knowledge Base detail/version/download. `PUT` is supported by the shared API client.

Knowledge Base upload/review remain unavailable in the demo because the injected store is read-only. Live/automatic delivery, scheduler execution, durable data writes, platform manual intake, and opportunity qualification are not enabled. Proposal/review decisions still rely on backend checks; frontend role/capability controls are only usability aids. The demo application does not register these demo routes in the production app.

Task 8 verification: backend 957 passed with 12 warnings; frontend 92 passed in 10 suites; production build passed. Backend demo HTTP/API workflows were previously exercised through loopback and are also covered by `tests/test_demo_app.py`. Browser verification was not performed and is distinct from Jest, TestClient, build, or raw HTTP smoke checks.

Phase 3 local router/runtime work is synthetic and isolated. Production
availability still requires the coordinated migration sequence, fresh catalog
preflight, approved RLS/grants, persistent organization-scoped repositories,
transactional write capabilities, notification storage, route-enable review,
and staging validation. See the coordinated migration and owner-decision
registers; none of their proposed schemas are represented as applied here.

### Task 9 demo API compatibility (2026-12-06)

The observed dashboard 404s came from calling the standalone demo server: that
server previously did not mount the legacy project/analytics/source/activity
read contracts. Corresponding handlers in `backend/main.py` exist, but
`ProductionAuthMiddleware` deliberately blocks global project, analytics,
source, keyword, run, schedule, notification, and scraping data in Supabase
membership mode. The routes below exist only in `backend.demo_app`; production
route availability is unchanged.

| Demo request | Contract and auth | Demo behavior | Main-app status |
|---|---|---|---|
| `GET /projects`, `GET /projects/search?...`, `GET /projects/{id}` | Bearer-authenticated; organization comes from demo identity; lists/search return arrays, missing/cross-org details are 404. | Process-local synthetic records; supports search/type/category/technology/location/source/date/pagination. | Registered handlers; **C** in membership mode. |
| `POST /projects`, `PATCH /projects/{id}` | Admin only; accepts intake/editable fields, never tenant or actor authority. | Synthetic intake uses existing normalization/classifier; new items remain `pending_review`. | Registered legacy handlers; **C** in membership mode. |
| `GET /analytics/dashboard`, `GET /analytics/daily-opportunities?date=YYYY-MM-DD` | Bearer-authenticated; computed from caller organization; daily calendar uses Asia/Kolkata. | Counts, type/source distribution, duplicate count, run summary and daily records use demo data. Scheduler fields are disabled/empty. | Registered handlers; **C** in membership mode. |
| `GET /sources`, `GET /keywords`, `GET /scraping-runs?...` | Bearer-authenticated; organization-filtered. | Static source/keyword fixtures and synthetic discovery history; read-only. | Registered legacy handlers; **C** in membership mode. |
| `GET /schedules`, `GET /schedules/status` | Bearer-authenticated. | Empty schedule list; scheduler status always reports disabled. Mutations are disabled in demo UI. | Registered legacy handlers; **C** in membership mode; activation separately gated. |
| `GET /projects/export?format=csv|excel` | Bearer-authenticated; exports caller-visible demo rows only. | In-memory CSV/XLSX; existing CSV formula-injection sanitizer is reused. | Registered legacy handler; **C** in membership mode. |
| `POST /demo/discovery/run` | Demo bearer token; Admin only. | Fixed fixture passes through existing manual-ingest normalization/classifier and canonical URL dedup; no network provider. | **D**; not mounted in main app. |
| `POST /scrape/truelancer/manual` | Admin in legacy API. | Deliberately absent from demo; UI calls `/demo/discovery/run`. | Registered but **C** in membership mode; never invoked by demo UI. |
| `/qualifications` | No approved router contract found. | Not implemented. Classifier confidence/relevance is separate from commercial approval. | **D**. |

The seeded `demo-opportunity-1` is explicitly approved for the synthetic
downstream workflow. Newly discovered fixtures remain pending review and
cannot be assigned through the approved-only opportunity provider. This keeps
classifier confidence distinct from business qualification. Other-org calls
see no rows and cannot resolve the first organization’s project IDs.
Source/keyword management writes, persistent qualification, live scraping,
durable run history, and schedule writes remain unavailable.

Task 9 tests exercise these route contracts, authorization, organization
isolation, synthetic dedup, pending qualification, exports, scheduler
inactivity, CORS, and production-app isolation. They do not establish
production persistence or database tenant isolation.

## Tasks 4 and 5 current integration map (2026-12-10)

This section supersedes earlier statements in this reference that the main app has no registered tenant routes or persistent production runtime. It records local integration state; route access still depends on backend authentication, active membership, role and feature-gate checks.

| Module | Authenticated UI and API integration | Persistence/authorization evidence | Remaining boundary |
|---|---|---|---|
| Projects, private intake, exports | Projects and intake views use scoped project/intake APIs; export uses the scoped export endpoint and current filters | Existing backend route/tenant tests and frontend project/export tests | Owner-authorized bounded Truelancer trigger is enabled in local/Blueprint configuration subject to provider, Supabase, RPC, Admin, and deployed-environment readiness; unreviewed intake is not canonical or assignable |
| Qualification and leads | Persistent view reads approved/pending/rejected associations, config and history; Admin evidence workflow uses versioned evaluation endpoints | Local route/repository tests and focused UI tests verify actual API-state rendering | Local/Blueprint qualification route flag is enabled; real organization rubric and deployed runtime remain unverified |
| Assignments | Reads current assignments and approved opportunities; Admin/Manager auto-assignment uses the assignment service; Admin reassignment is separately authorized | Local authorization, persistence and assignment tests; UI verifies queued/no-worker result and Viewer read-only view | No assignment if policy/capacity leaves no eligible owner; no fake availability |
| Team | Reads trusted membership/access scope and Admin organization directory | Existing membership/route tests; production component uses read-only API responses | Invitation, role, team and availability mutations need a safe approved API contract |
| Communications and follow-ups | Contacts, templates, conversation history, preparation, internal reminders, follow-ups and escalations use scoped business endpoints | Business repository/route tests and focused component request-contract tests | No external dispatch or automatic follow-up execution |
| Deals and proposals | Deal lifecycle/history/ownership and path-scoped proposal, pricing and negotiation routes are wired | Persistent workflow/RPC tests and component tests for path IDs, role/capability gates and audited reassignment | Proposal acceptance never closes the deal; no external proposal delivery |
| Knowledge Base and assistant | Private document/version/review endpoints and authenticated assistant/history endpoints | Prior owner-reported hosted storage/chat validation; current UI continues to use the configured API | Only approved processed KB versions; no unrestricted LLM data access |
| Notifications | Recipient-scoped list, read and mark-all-read APIs feed the center and unread count | Existing notification persistence/recipient tests and UI component tests | Email delivery stays disabled; platform outcomes without an event ledger remain unavailable |
| Analytics and automation | Tenant dashboard and daily metrics are parsed from validated API responses; settings accurately show capability/gate status | Existing route and response-validation tests | No invented revenue/conversion/platform metrics; no scheduler activation or production qualification/discovery writes |

The production proposal form selects a tenant-scoped deal and submits creation to `/deals/{deal_id}/proposals`; it does not rely on a body-only deal association. Follow-up creation selects an approved opportunity and its tenant contact and records an internal manual follow-up only. UI capability checks are usability controls; the backend remains responsible for every authorization decision.

The focused Tasks 4–5 UI regression now verifies persistent qualification states, disabled evaluation when no enabled organization config is returned, Admin round-robin request/queue handling, Viewer read-only assignment state, deal-scoped proposal creation, Admin ownership reassignment, and manual follow-up request shape. The complete final test/build results are reported in the execution summary; Jest does not substitute for hosted browser validation.


The production login view is invitation-only and has no public registration form. The team view reads trusted membership and the Admin directory but exposes no role or membership writes without a supported tenant-scoped backend contract. The assistant page merges a late history response with conversations created during loading so a slow list request cannot discard an active local conversation.


Final Tasks 4–5 local verification (2026-12-10): backend C:\Python313\python.exe -m pytest -q passed 1,188 tests with 12 dependency/deprecation warnings. Frontend
pm test -- --watchAll=false --runInBand --silent passed 95 tests in 12 suites.
pm run build, backend compileall, pip check, and git diff --check passed. Playwright smoke-tested the built invitation-only sign-in shell at 390×844 and 1280×900: no horizontal overflow, registration controls absent, and zero console errors after the favicon fix. This was a static UI smoke, not an authenticated browser/API or hosted test. Production write gates and the remaining capability boundaries above remain unchanged.


## Team administration API update (2026-12-11)

The earlier read-only Team row above is historical. The current local integration now exposes the reviewed organization RPCs through these authenticated Admin-only endpoints:

| Method and path | Behavior | Security boundary |
|---|---|---|
| `GET /teams/memberships` | Lists membership IDs, role/status and minimal matching profile fields for the verified organization. | Active organization and Admin authorization; service-role reads include an explicit organization filter. |
| `GET /teams/invitations` | Lists invitation email, role, state and expiry; never selects the stored token digest. | Verified organization and Admin authorization. |
| `POST /teams/invitations` | Creates a seven-day invitation through `create_organization_invitation`; returns one high-entropy raw token once for private manual sharing. No email is sent. | Stores only SHA-256 digest through the existing audited RPC; allowed roles are Employee, Team Manager and Viewer. |
| `DELETE /teams/invitations/{id}` | Revokes a pending invitation through the existing audited RPC. | Organization and Admin are bound by the trusted context and RPC. |
| `PATCH /teams/memberships/{id}` | Changes a non-Admin membership role/status through the existing audited RPC. | Cannot promote/demote Admin; supported roles/statuses match the existing migration. |
| `GET /teams/workforce` | Reads active Employee availability, workload and capacity. | Verified organization and Admin authorization; service-role read is tenant-filtered. |
| `PUT /teams/workforce/{user_id}` | Sets Employee availability/capacity through the existing RPC, which rejects capacity below current workload. | Active Admin and active Employee validation plus existing transactional constraints. |
| `POST /auth/accept-invitation` or invitation token on `POST /auth/login` | Consumes a single-use invitation for a confirmed Auth user. | Signed Supabase JWT subject is authoritative; the audited RPC confirms exact Auth email match and token digest. It is separate from global membership middleware only because invitees have no membership yet. |

The one-time invite link is provided in the browser fragment, removed from the address bar on load, and accepted only by the authenticated matching account. Account creation/confirmation remains a Supabase Auth operation; the application does not send confirmation email. Team creation and assignment APIs now use candidate audited RPCs from migration 16; both remain gated because the migration has not been applied to hosted Supabase. No hosted mutation or migration was performed during the local implementation pass.
## Latest regression and consent behavior (2026-12-11)

The full-page and floating assistant now use the owner-approved persistent, user/organization-scoped consent preference. It can be withdrawn from either surface. Requests continue to include server-checked consent, and only the current eligible prompt can be sent; internal records, private documents, and conversation history stay local. This local browser preference does not alter backend provider configuration.

Final local tests: 1,229 backend passed (12 dependency/deprecation warnings); 114 frontend passed in 16 suites. The production build, Python compile, `pip check`, and `git diff --check` passed. No external provider or hosted database call was part of these suites. The API restart was in progress and port 8015 was not listening at the final read-only check, so authenticated end-to-end verification remains outstanding.

### Live local runtime checkpoint (2026-12-11)

After the owner's stop/restart, the updated FastAPI application was started on loopback port 8015 and the current React development server on loopback port 3012. Read-only OpenAPI inspection confirmed the current team invitation/workforce, invitation acceptance, and chat routes are registered. Unauthenticated POST `/chat` and GET `/teams/memberships` correctly returned HTTP 401. The unauthenticated sign-in shell had no horizontal overflow at 390 x 844; it displayed only the invitation-only sign-in action. Playwright currently has no authenticated account session, so full-page/floating assistant retrieval, Gemini generation, and hosted conversation persistence still await the owner signing in through the local UI. The two local loopback processes are temporary and do not enable the scheduler or Truelancer discovery.

The temporary API process was launched with `LLM_ALLOW_EXTERNAL_DATA=true`, `LLM_MAX_RETRIES=0`, and a two-request-per-minute bound; the root `.env` still has `LLM_ALLOW_EXTERNAL_DATA=false`. This permits only the previously approved, consented `user_prompt` class and still applies backend DLP. No external request has been made yet. The temporary process must be stopped after the authenticated browser verification; the production default remains opt-out.

### Verification update (2026-12-11)

Latest complete local regression: 1,231 backend tests; 114 frontend tests in 16 suites; frontend production build, Python compilation, `pip check`, and `git diff --check` passed. The assistant consent-retry fix avoids duplicating the original saved prompt. The application remains loopback-only. An unauthenticated session receives 401 on protected API endpoints; authenticated full-page/floating assistant and hosted persistence checks await owner sign-in. No live provider request or hosted write was performed in this pass. Historical status (2026-12-11): the owner had not yet confirmed target-platform permission. The owner confirmed bounded public retrieval through ScraperAPI on 2026-12-18; local one-shot discovery is configured on subject to provider and persistence readiness.

## Authenticated assistant verification and final regression (2026-12-11)

The authenticated browser on `127.0.0.1:3012` verified full-page and floating assistant history hydration with readable `Test doc ? version 1` sources. The UI display layer hides the known legacy technical and full-excerpt answer templates without changing saved messages. No raw UUIDs appeared. One synthetic local-only follow-up was appended to an existing hosted conversation under the prior test authorization; Gemini consent stayed off.

The frontend is connected to an older owner-run backend process on port 8000. It still produces the legacy excerpt format for new responses, which the frontend now sanitizes. The latest backend retrieval implementation and its natural-language response are covered by focused local tests, but need a fresh runtime before authenticated UI verification. Port 8015 is not currently usable from the frontend because it does not allow origin 3012. The live browser also recorded 503s from still-gated scheduler/scraping endpoints and a refused HMR WebSocket.

Latest full regression: backend 1,232 passed (12 deprecation/dependency warnings); frontend 116 passed in 16 suites; production build, Python compilation, `pip check`, and `git diff --check` passed. No live provider call, migration, scheduler activation, or production discovery occurred.

## Current integration checkpoint (2026-12-11)

This checkpoint supersedes the earlier runtime notes above. The development
frontend on port 3012 currently targets the current API on loopback port 8015;
read-only OpenAPI inspection shows `/teams/manage` and `/teams/teams` on 8015,
but not on the older API process on port 8000. The authenticated browser session
expired during this verification, so a fresh sign-in is required for remaining
authenticated Playwright flows. Latest full regression: 1,250 backend tests
passed and 128 frontend tests passed across 17 suites; production build,
Python compilation, `pip check`, and whitespace checks passed.

Team creation/member assignment are implemented locally and feature-gated until
the rehearsed migration 16 is explicitly approved and applied. The separate
organization platform outcome-ledger proposal is also locally rehearsed; run
success/failure recording is wired behind its disabled feature flag. Platform
outcome reporting remains unavailable until that schema is approved and applied.
Automated Truelancer retrieval is owner-authorized through ScraperAPI and remains controlled by backend provider/key/feature configuration.
the supported Admin manual-intake workflow remains available. Scheduler and
external client dispatch remain disabled. No hosted changes or live provider
requests were performed in this checkpoint.

## AI agent Batch E integration checkpoint (2026-12-17)

The agent catalog now contains 73 registered action identifiers. Proposal, pricing, negotiation, deal lifecycle, and business-summary actions reuse the existing scoped business services and atomic repository/RPC paths. Proposal drafts carry user-supplied objectives and milestone data in existing proposal JSONB/version storage. Proposal approval/rejection and ready-state updates use the existing transition workflow. Counteroffer decisions retain separate pricing-review authorization. Deal Won/Lost closure and reopening are human-approved durable actions and use the existing deal service checks and audit trail; proposal acceptance does not close the deal.

The business-summary action supports date/period, team, employee, source platform, technology, and currency filters. Team membership is resolved under trusted organization scope. Values from different currencies are reported separately. Metrics without evidence remain explicitly unavailable, and recommendations derive only from persisted workflow facts. The platform-outcome ledger remains unavailable where its approved schema is not installed.

Local endpoints remain the existing `/agent/catalog`, `/agent/policies/actions`, `/agent/approvals`, `/agent/approvals/{id}/decision`, `/agent/executions`, and execution retry/resume/cancel endpoints; proposal and deal mutations remain in their existing business services, invoked only from the durable agent approval runner. No new Batch E HTTP mutation routes or database columns were added. Candidate migration `20261217_22_company_counteroffer_internal_review.sql` was rehearsed locally only (SHA-256 `8E856E0469A619E16198E5D11691476D8B4DE9A7AD88EAF0436CAA06D8B501FC`); hosted Supabase was not accessed. Execution remains off by default pending schema review and organization policy. No external proposal/message is sent, no automatic schedule runs, and no automated marketplace discovery is enabled.

Final Batch E local checks: backend 1,402 passed (12 dependency/deprecation warnings), frontend 137 passed in 18 suites, optimized build, Python compilation, dependency check, and whitespace check passed. Full local PostgreSQL 17 rehearsal through candidate migration 22 passed and reported `HOSTED_DATABASE_ACCESSED=False`. Playwright is not installed; component-level React tests cover the shared action panel. These checks do not establish hosted activation.

## AI agent Batch F workflow API (2026-12-17)

The shared assistant action panel now also supports explicit workflow planning and persisted execution history. Both full-page and floating assistant surfaces use the same component and authenticated backend client.

| Method and route | Purpose | Response / controls |
|---|---|---|
| `POST /agent/workflows/preview` | Validate a natural-language objective against the local template planner, action registry, input models, trusted authorization context, current organization policy, and feature gates. | Returns `plan` with validated ordered steps, dependencies, conditions, bounded output bindings, affected-record scope, expected consequences, approval/availability reasons, clarification, and `can_start`; never executes. |
| `POST /agent/workflows` | Persist and explicitly start a startable workflow. Requires an `idempotency_key` (8–200 chars) and instruction. | Returns saved workflow plus step states after synchronous bounded execution; success is reported only after the action execution ledger confirms completion. |
| `POST /agent/workflows/continue` | Resolve an explicit conversational continuation reference such as “continue the last workflow” to a unique queued, paused, or approval-cleared workflow owned by the current user. | Resumes the saved workflow using the original requester context; creates no new workflow. If none or multiple are eligible, returns a clarification and performs no execution. |
| `GET /agent/workflows?limit=20` | List organization-scoped workflow history. | Limit 1–50; requesters see their own step details; Admins may see organization workflow headers. |
| `GET /agent/workflows/{workflow_id}` | Retrieve authorized workflow detail, step state, safe result summaries, and events. | Requester or organization Admin, with active membership; other records return not found. |
| `POST /agent/workflows/{workflow_id}/resume` | Resume/reconcile eligible queued, paused, or approval-cleared runs. | Reuses original trusted requester context and stable per-step action keys; does not rerun completed steps. |
| `POST /agent/workflows/{workflow_id}/pause` | Request cooperative pause at a safe step boundary. | A currently running handler is not force-killed. |
| `POST /agent/workflows/{workflow_id}/cancel` | Cancel eligible pending work or request cancellation at the next safe boundary. | Completed operations are retained; cancellation is not compensation. |
| `POST /agent/workflows/{workflow_id}/retry` | Retry failed steps and dependency-skipped steps that are eligible. | Completed steps are preserved; failures are reconciled through the existing action ledger. |

Workflow routes require authentication and active organization membership. Persistent history/start controls are hidden unless `AGENT_ACTION_PERSISTENCE_ENABLED=true` and `AGENT_WORKFLOW_PERSISTENCE_ENABLED=true`; both are opt-in. The execution engine uses the existing registered action handlers and per-action policies; unavailable operations remain blocked. Maximums are 12 steps, five bounded items/iterations, 30 seconds, and two concurrent independent read-only handlers. Dependencies, output bindings, conditionals, and mutation-capable actions are serialized. There is no background worker, automatic scheduling, marketplace discovery, external dispatch, proposal sending, or Gemini-assisted workflow planning.

Candidate migration `20261217_23_agent_workflow_orchestration.sql` stores tenant-scoped workflows, steps, and events, with forced RLS, direct-client denial, service-role read-only grants, and service-only SECURITY DEFINER RPCs. It is rehearsed against the approved chain only on a disposable loopback PostgreSQL 17 database; it is not applied to hosted Supabase. Migration SHA-256: `38191C71F2D7173119F46BE89508F20A3D05D85574C8B42F3B49CC8752C1622C`. Preview assertions cover affected-record scope and expected consequences. The assistant recognizes explicit continuation phrases and resumes only one eligible workflow owned by the requester; ambiguous references execute nothing. The React panel tests verify preview, start, continuation without duplicate creation, truthful status, unavailable action explanation, role controls, and rendered results. Final local checks passed: 1,414 backend tests, 140 frontend tests across 18 suites, optimized production build, Python compilation, `pip check`, and `git diff --check`; the backend emitted 12 dependency/deprecation warnings. The main production JavaScript bundle is 139.26 kB gzipped. Playwright is not installed, so browser-level validation remains open. This candidate migration is not applied to hosted Supabase.

### Agent automation Batch G (local candidate only)

The authenticated automation endpoints are `GET /agent/automation/status`, `GET /agent/automation/history`, `PUT /agent/automation/settings`, `POST|PUT /agent/automation/jobs`, `POST /agent/automation/jobs/{job_id}/{enable|pause|resume|disable}`, `POST /agent/automation/jobs/{job_id}/run`, `POST /agent/automation/runs/{run_id}/cancel`, and `PUT /agent/automation/global-state` (the last route requires a separate server-side user allowlist). Organization settings, jobs, event intake, leases, results, and audit history depend on candidate migration 24. The UI is mounted in Automation Settings and the shared assistant conversation component. New jobs are saved disabled; the UI does not claim queued work has run when the worker is off.

Candidate migration `20261217_24_agent_automation_engine.sql` passed the local PostgreSQL 17 full-chain rehearsal and restart/concurrency harness. SHA-256: `13829EC749BCD48B4A061612F7C36750F999696ED646C5AA38136AF90F07C9C2`. It has not been applied to hosted Supabase. The automation worker is opt-in and remains disabled by default. The Settings panel and shared assistant panel expose current gates, job state/history, Admin action-policy editing via the existing `/agent/catalog` and `/agent/policies/actions` APIs, disabled job configuration, manual queue requests, and eligible pause/resume/cancel controls. Event ingestion and outbox materialization are validated locally; only `workflow.completed` is currently emitted from an application workflow producer. Other business event producers, detailed source/team/channel/follow-up configuration, natural-language automation management, and Playwright browser verification remain unimplemented/unverified. Marketplace discovery, external client dispatch, and automated scheduler activity remain disabled. Final local regression: backend 1,422 passed; frontend 145 passed in 19 suites; build, Python compilation, `pip check`, and whitespace check passed. Build bundles: 143.9 kB gzipped JavaScript and 10.47 kB CSS.

### Task 5.7-5.15 assistant query contract update (2026-12-19)

`POST /chat` accepts the existing authenticated `{message, conversation_id?}` request and returns the same `ChatResponse` contract. The shared backend query plan represents requested fields and entity/field subquestions, entity types, local source targets, context-reference/clarification requirements, comparison/count/list mode, budget/currency bounds, technology/category/status/priority/date filters, sorting, and bounded result limits. Filtering and authorization precede sorting and limiting. A specific field request returns only the requested values, with a per-field missing-value statement; a missing entity is reported separately. Budget comparisons are not ranked across unlike or unknown currencies. `GET /chat/conversations/{conversation_id}` hydrates authorized, approved KB source titles/version numbers and application source titles from source IDs only after current scope is revalidated.

The current retrieval regression tests exercise `/chat` using FastAPI `TestClient`, synthetic trusted identities, and local synthetic repositories. They verify multi-field technology/status answers, misspelled short status follow-ups, source hydration, unrelated-record exclusion, role/tenant boundaries, budget/currency filters, unassigned filtering, and employee workload sorting. No hosted business/KB records or external provider were used in this Task 5.7-5.15 validation. The active local port-8000 backend started before the modified source timestamp, and the Playwright browser context was signed out; restart the backend and sign in before treating manual browser acceptance as complete. The full-page and floating assistants use the same `AssistantConversation` component and `/chat` route.

Final validation for this update: backend 1,493 passed (12 existing warnings), frontend 157 passed in 19 suites, optimized frontend build passed, and Python compilation, `pip check`, and whitespace checks passed. Frontend error-state tests emit console diagnostics for intentionally invalid mocked responses and existing React `act(...)` warnings; test exit status is successful.

### Batch G completion update ? 2026-12-17 (local only)

This update supersedes the earlier Batch G integration status. `20261217_25_agent_automation_domain_outbox.sql` (local candidate, not hosted-applied) wires eight business audit sources into the durable automation outbox. Intake, link, qualification, assignment, inbound reply, follow-up, proposal, and deal events are emitted transactionally; workflow-originated writes are recursion-suppressed. Discovery outcome events are called only behind `AGENT_AUTOMATION_EVENT_LEDGER_ENABLED=false` by default.

Automation Settings is connected to existing capability, qualification, workforce, template, action-catalog and policy APIs. Admin configuration includes quiet hours/timezone and bounded execution settings, safe disabled schedule definitions, and the existing manual follow-up policy service. Natural-language requests can configure/pause/resume supported saved policies, with missing details clarified; action writes still require the durable approved executor. Schedule definitions are saved disabled. Worker execution, production scheduler, marketplace automation, and external dispatch remain gated.

Final local Batch G verification: the full backend regression passed 1,453 tests (12 dependency/deprecation warnings), the frontend passed 149 tests in 19 suites, and the production build, Python compilation, dependency check, and whitespace check passed. Candidate migration 25 passed the disposable PostgreSQL 17 full-chain rehearsal; SHA-256 `2BD1DACDB8843529502BBF89242408EFAF41EFD73F0368A2227F6CDCB5AB071B`. The DB rehearsal verified transactional event capture, idempotent event-to-run materialization, authorization/tenant checks, rollback, retry, concurrency and restart persistence. No integrated backend/frontend runtime was available for Playwright verification, and no hosted database was accessed.

### Batch H runtime and activation status

The code review confirms the worker is guarded by `AGENT_AUTOMATION_WORKER_ENABLED`, `AGENT_ACTION_PERSISTENCE_ENABLED`, and `AGENT_WORKFLOW_PERSISTENCE_ENABLED`; event publication also uses `AGENT_AUTOMATION_EVENT_LEDGER_ENABLED`. Production must retain `SCHEDULER_ENABLED=false` until separately approved. The one-shot Truelancer Admin discovery route (`TRUELANCER_AUTOMATED_DISCOVERY_ENABLED`) is owner-authorized and enabled in local/launch configuration; scheduled discovery still depends on the worker gates below. External dispatch and Gemini-assisted planning remain off. Other reviewed gates include `QUALIFICATION_ATOMIC_RPC_ENABLED`, `PLATFORM_OUTCOME_LEDGER_ENABLED`, and `BUSINESS_FOLLOW_UP_EDIT_ENABLED`. Hosting must provide the existing server-only Supabase variables and secure Auth/CORS configuration; names only: `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `AUTH_MODE`, `PERSISTENCE_MODE`, `FRONTEND_ORIGINS`, and the configured JWT/JWKS settings. Never expose the service key to the frontend.

Hosted review is still required for migrations 17-25, exact checksums, role/RLS postconditions, owner-approved backup evidence, and organization policy. The ordered migration/hash list and read-only preflight/postcondition SQL are maintained in `README/AI_AGENT_ARCHITECTURE.md`. Before activation, use a staged sequence: verify migration ledger/checksums, apply only approved migrations in order, run postconditions, keep worker and operational flags disabled, validate authenticated reads and approvals, then enable narrowly scoped internal workflows for a synthetic organization. Recovery is forward-only; pause intake and stop workers before any corrective migration. Full Supabase platform recovery is not claimed.

H1/H2 local-runtime setup found Windows 10 Pro build 18362, below Docker Desktop's current Windows 10 build 19045 requirement; installed RAM is 7.8 GB (about 1 GB currently available), with 21 GB free and hardware virtualization enabled. WSL/Docker are absent and the current shell is not elevated. No installation was forced. An OS update, admin WSL2 enablement, restart, and manual license acceptance are pending owner action. See official setup references in `README/AI_AGENT_ARCHITECTURE.md`.

### Task 5–7 current contract status (2026-12-19)

The shared `/chat` route and conversation panel continue to serve both the full-page and floating assistant. Action proposals are an optional extension within the same agent runtime; Gemini receives only a consent-eligible current prompt and bounded registered action metadata. Its structured function call is planning input, never an authorization token or execution receipt. Local application query and approved-KB retrieval continue to run behind the authenticated backend and are not added to external provider payloads.

For current action IDs, role/approval expectations, representative natural-language instructions, module-level test evidence, and known gaps, see the [AI Assistant module coverage matrix](AI_ASSISTANT_MODULE_COVERAGE.md). It distinguishes a registered action from one bound to the request's verified scoped services and from a feature that is operationally enabled.

Automation contracts continue under `/agent/automation/*`: status/history retrieval, organization settings, job create/update, state changes, manual run, cancellation and global gate controls. Settings include `daily_execution_budget` and `provider_request_budget`. Schedule payloads support `frequency` values `once`, `daily`, `weekly`, or `monthly`; a one-time `run_at` must be timezone-aware, and recurring configurations continue to use the organization timezone and configured local run time. Newly scheduled work remains governed by Admin authorization, durable policy/version checks, global/org/job gates and database execution limits. The UI reports worker, persistence, budget and gate state from backend responses; it does not treat a configured schedule as executed work.

The worker's ScraperAPI budget reservation requires `AGENT_PROVIDER_BUDGET_LEDGER_ENABLED=true`, local migration 29, an enabled organization provider-request budget, an authorized due run, and a Truelancer schedule of at most three pages. A reservation covers `discovery_pages × (retry_limit + 1)` and consumes no provider request before the durable reservation succeeds. The one-time schedule RPC in migration 30 queues one run and disables the schedule atomically; worker claim is allowed only for that matching persisted run. These are local candidate schema contracts: migrations 28–30 have not been applied to hosted Supabase in this checkpoint. Worker and event-ledger flags remain disabled. No authenticated Playwright acceptance against a newly started integrated backend was performed in this checkpoint.


### Task 5–7 final local verification checkpoint (2026-12-19)

A backend regression found that an unavailable application-data retriever returned before approved Knowledge Base retrieval. The service now attempts authorized local Knowledge Base retrieval first and reports the application-service failure only when no approved source answers the request. This preserves fail-closed behavior for application data and does not send Knowledge Base content to Gemini. A separate frontend automation-panel test had a missing test closure that nested the provider-budget test; its structure is corrected.

Final local checks after these corrections: `C:\Python313\python.exe -m pytest -q` — 1,517 passed, 12 existing deprecation warnings; frontend — 159 passed in 19 suites; production frontend build — successful; Python compilation — passed; `pip check` — no broken requirements; `git diff --check` — exit 0 (Git emitted existing LF-to-CRLF working-copy warnings). The assistant-focused subset passed 112 tests. The disposable PostgreSQL 17 rehearsal through migrations 17–30 passed, including concurrency, transaction rollback, authorization/idempotency and restart checks; it did not access hosted Supabase.

Authenticated browser readiness was inspected without submitting messages or changing hosted records. The signed-in frontend at `127.0.0.1:3012` received HTTP 200 from local API reads, and `/chat/status` reported generation available with consent required. However, the backend process on port 8000 started at 19:22, before `backend/src/chat/service.py` was last edited at 20:57. It therefore does not prove the latest source is running. Restart that backend before authenticated assistant acceptance. The observed automation status was worker disabled, action/workflow persistence disabled, no organization jobs; this is only the pre-restart process state.

Tasks 5–7 remain locally implemented but not accepted as production-ready. No live Gemini or ScraperAPI calls, hosted database access, external dispatch, scheduler activation, hosted migration, Git mutation, or deployment occurred in this checkpoint. Candidate migrations 28–30 remain unapplied and require owner review/approval; the actual Python worker has not been exercised against a Supabase-compatible runtime. See the local rehearsal instructions above and obtain an always-running worker-host/cost decision before unattended operation.


#### Local browser CORS follow-up (2026-12-19)

After the owner restarted Uvicorn, process 24168 was confirmed newer than `backend/src/chat/service.py`. The browser then exposed the actual remaining runtime issue: `FRONTEND_ORIGINS` allowed ports 3000 only, while the running UI is `http://127.0.0.1:3012`; browser preflights failed with no `Access-Control-Allow-Origin` response and the UI returned to sign-in. Added only the exact loopback origin `http://127.0.0.1:3012` to the local `.env` allowlist. A fresh `TestClient` preflight against the imported application returned HTTP 200 and the exact allowed origin. The already-running process must reload this setting. An attempt to restart that process from this environment was rejected by command safety policy (`blocked by policy`); owner must restart in its owning terminal and sign in again if needed. No wildcard CORS was introduced. Authenticated assistant browser acceptance remains pending.

#### Gemini planner integration correction (2026-12-19)

The Gemini planner payload now uses `functionCallingConfig.mode=AUTO` without `allowedFunctionNames`, which Gemini rejected as incompatible with AUTO. Strict proposal validation remains local. A bounded synthetic live adapter request proposed the registered `opportunities.search` action; it did not execute it or include retrieved application data. The focused provider/agent/chat API tests passed 161 tests. The API contract and assistant surfaces are unchanged. The local backend must be restarted to load this provider fix before authenticated full-page/floating UI verification; durable execution and scheduling acceptance remains incomplete with worker gates off and migrations 28-30 pending hosted review/approval.

Final local regression after provider and local routing corrections: backend 1,525 passed (12 existing warnings); frontend 159 passed in 19 suites; production build, Python compilation, dependency check and whitespace check passed. An authenticated test exposed that explicit negative data-use context could be parsed as a project entity; query parsing and the runtime now preserve the exclusion and deny local/model-proposed lookups. The auth session expired before browser retest, and the running backend predates these final parser/runtime changes. Restart, sign in, and verify both full-page and floating assistants before treating the UI path as accepted.

Authenticated browser verification after restart: both assistant surfaces generated synthetic responses through the live Gemini-backed `/chat` integration (HTTP 200, `generation_status=generated`, planner `gemini`, no source or execution records). A prompt expressly excluding company/project data returned a general explanation rather than a business record. Conversation messages persisted and were visible in both surfaces after refresh. The UI still reports action review/execution history unavailable; that does not constitute Tasks 6/7 acceptance. Worker flags remain disabled and migrations 28-30 remain hosted-pending.

### 2026-12-25 local integration correction

`GET /communications/delivery-status` and `POST /communications/conversations/{conversation_id}/drafts/{draft_message_id}/dispatch` are now exact entries in the production middleware's validated route set. Readiness remains authenticated and tenant-scoped; dispatch is Admin-only in both middleware and route dependency. The route-security and communication suites passed 44 tests, including viewer denial, Admin reachability, and a negative check that an unreviewed Communications path remains blocked. The backend process already listening on port 8000 still returned 503 for both repaired paths and must be restarted before the changed middleware is active.

The persistent Qualified Leads screen now offers a bounded sequential evaluation of loaded pending opportunities through the existing API, reports saved outcomes, and uses per-association idempotency keys for safe in-session continuation. A generic flex-row style was removed from the criteria panel after identifying it as the cause of narrow, broken criteria layout. Contextual AI buttons in qualification, assignment, and supported business modules prefill the existing assistant; they do not execute unless the user sends the prompt. Frontend tests for those screens and startup API configuration passed 37 tests. These are local contract/component tests, not authenticated hosted business-operation proof.

Frontend `npm start` now defaults to loopback port 3012. `SCRAPESCOUT_FRONTEND_PORT` or a `PORT` environment value can override it. Unless explicitly overridden, API calls use `http://127.0.0.1:8000`. No hosted migration, provider call, email dispatch, deployment, or production gate change was made.

### Notification preference API

- `GET /notifications/email-preference` returns `{ "enabled": boolean }` for the authenticated user's own active organization membership.
- `PUT /notifications/email-preference` accepts `{ "enabled": boolean }` and persists only the current user's preference. Extra client-supplied user or organization identity is not part of the request contract.
- Both exact routes are in the production middleware allowlist; authentication and the trusted organization context remain required. A boolean `false` is a successfully loaded disabled preference.
- A persistence failure is reported as an inability to load/save the user's preference, not as proof that a migration is missing.

Internal notification email remains gated independently from invitation and client outreach delivery. Resend provider acceptance is not inbox-delivery confirmation.
