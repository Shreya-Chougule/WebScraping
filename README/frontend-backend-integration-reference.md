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
| Automated Truelancer discovery | `POST /platforms/truelancer/discover` | `AutomatedDiscoveryRequest { query, max_pages: 1..3 }`; returns examined/extracted/invalid/in-batch duplicate/persistence-success counts, separate company-relevance counts, pending intake IDs, and an unknown new-vs-reused count because the approved RPC does not return an insert flag. Uses ScraperAPI only. | Admin; trusted organization from Supabase Auth. | **C**: authenticated hosted synthetic route, tenant isolation, idempotency, and Supabase persistence passed; the owner reports one direct ScraperAPI live retrieval/parser pass. Production route/UI and server feature gates remain disabled because target-platform permission has not been confirmed; ScraperAPI provider support clarification has been resolved |
| Private intake review | `GET /platforms/intakes`; `GET /platforms/intakes/{intake_id}/canonical-matches` | Pending private intake list. Each row includes dynamic company relevance plus `eligibility_status=not_evaluated`, `qualification_status=not_evaluated`, and `is_assignable=false`; exact-canonical-URL matches expose only public project fields. | Admin sees organization records; employees/managers see only their own submissions; Viewer denied. Canonical search/link are Admin-only. | **A**: organization-scoped repository/RPC and role checks; no canonical record is created by discovery |
| Canonical linking | `POST /platforms/intakes/{intake_id}/link` | `ManualIntakeLinkRequest { canonical_project_id, idempotency_key }`; links only an existing canonical `projects` row and writes existing audit/history. | Admin only; trusted organization/actor. | **A** for existing migration contract; no canonical project is created or published from private intake |
| Qualification configuration | `GET /platforms/qualification/config`; `PUT /platforms/qualification/config` | Read current organization config; write has expected version, explicit rules, approved weights, enabled flag and idempotency key. | Admin only. | GET **A**; owner reports hosted migrations 14 and 15 and their postconditions complete. Keep production writes gated; only explicitly authorized isolated synthetic validation may set the process-local write flag. |
| Opportunity qualification | `POST /platforms/associations/{association_id}/qualification/evaluate`; `POST /platforms/associations/{association_id}/qualification/evidence`; `GET /platforms/associations/{association_id}/qualification/history?limit=50&offset=0` | Evaluation accepts `OpportunityQualificationRequest { idempotency_key }`. Evidence accepts `{ idempotency_key, criteria: { criterion: { score, rationale, source_type, source_reference } }` and only fills unknown criteria. Reviewer identity is trusted server context and persisted in evidence provenance. History returns bounded before/after state, action, actor and timestamp; idempotency keys are omitted. Missing/disabled config remains pending without fabricated history; active writes use the atomic RPC. | Admin only for evaluation, evidence completion, configuration and private history; association lookup is tenant-scoped. | Owner reports hosted migrations 14 and 15 and their postconditions verified. Keep production write flag off outside isolated synthetic validation. |
| Knowledge Base | `GET /knowledge/documents`; `POST /knowledge/documents`; `GET /knowledge/documents/{document_id}`; `GET /knowledge/documents/{document_id}/versions`; `GET /knowledge/documents/{document_id}/review-events`; approve/reject version POSTs; retire POST; `GET /knowledge/versions/{version_id}/download` | Upload is multipart (`title`, `file`, optional description/category); review uses notes; responses contain serialized documents/versions/events or file stream. | Active member reads/uploads per role rules; Admin review/retirement. Organization and actor come from verified membership. | **A**: registered and hosted synthetic DOCX lifecycle, Storage, approval and cross-tenant denial verified |

Automated discovery persists every normalized listing with a valid canonical
platform URL to private organization intake before applying company relevance.
Classifier confidence, company relevance, mandatory eligibility, and commercial
qualification are separate fields and states. A relevance change can be
recomputed from saved intake without requesting the provider again. Discovery
does not link or publish canonical projects and cannot make an intake assignable.
In-batch duplicates and persistence errors are reported separately. The
approved RPC returns the idempotent row but does not expose a transaction-safe
inserted-versus-reused flag, so `records_newly_persisted` is `null` and the API
reports pre-run existing rows separately. The owner reports one bounded
ScraperAPI request successfully extracted 15 live Truelancer listings; an
earlier direct HTTP 429 was a separate retrieval path and does not indicate
ScraperAPI failure. Hosted synthetic discovery persisted 15 unique private
intakes and verified idempotent repeat, relevance counts, role checks, and
cross-tenant denial without provider calls. Production discovery remains gated
disabled because target-platform permission has not been confirmed. Qualification writes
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
| `POST /chat` | `ChatRequest {message,conversation_id?}` → `ChatResponse`, including exact approved Knowledge Base source version references, optional human-readable `application_sources`, and escalation notification status. | Active membership; Viewer cannot send; organization/user are derived from trusted context. | **A for durable chat API**: Supabase-backed conversations, JWT/membership, cross-tenant denial and fresh-app persistence verified with synthetic users. AI generation remains unavailable; no external provider is configured. |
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
| Qualified Leads | Existing page still uses local mock commercial-fit scoring and edits; it is not yet wired to the new qualification endpoints. The API keeps classifier confidence separate and returns pending when configured evidence is missing. | **C/D** for production UI integration; hosted migrations 14/15 are owner-reported applied, but production qualification writes remain gated pending explicit runtime activation. |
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
| Projects, private intake, exports | Projects and intake views use scoped project/intake APIs; export uses the scoped export endpoint and current filters | Existing backend route/tenant tests and frontend project/export tests | Automated Truelancer trigger stays disabled; unreviewed intake is not a canonical or assignable project |
| Qualification and leads | Persistent view reads approved/pending/rejected associations, config and history; Admin evidence workflow uses existing evaluation endpoints | Local route/repository tests; focused UI tests verify real API states and disabled evaluation without enabled configuration | Production qualification writes remain behind the approved gate |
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

Latest complete local regression: 1,231 backend tests; 114 frontend tests in 16 suites; frontend production build, Python compilation, `pip check`, and `git diff --check` passed. The assistant consent-retry fix avoids duplicating the original saved prompt. The application remains loopback-only. An unauthenticated session receives 401 on protected API endpoints; authenticated full-page/floating assistant and hosted persistence checks await owner sign-in. No live provider request or hosted write was performed in this pass. Truelancer automated retrieval remains disabled pending confirmation of target-platform permission.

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
Automated Truelancer discovery remains gated pending target-platform permission;
the supported Admin manual-intake workflow remains available. Scheduler and
external client dispatch remain disabled. No hosted changes or live provider
requests were performed in this checkpoint.
