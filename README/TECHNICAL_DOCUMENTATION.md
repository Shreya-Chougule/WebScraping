# ScrapeScout Technical Documentation

## Evidence and safety labels

**Implemented locally** means source code exists and local tests exercise it. **Synthetic/demo** means process-local records and deterministic/mock providers. **Proposed** means design or SQL text only. **Production** means deployed and verified against an approved production environment; no such claim is made here. The retained security/migration proposals are review-only. Their presence does not prove execution, schema compatibility, or approval.

## Architecture and stack

- React frontend under `frontend/`; FastAPI backend under `backend/`.
- Supabase Auth is the intended identity/credential authority; PostgreSQL/Supabase is the proposed durable store.
- Backend modules include legacy project/source/scraping APIs, auth/membership, platform discovery, Knowledge Base, teams/chat and six business-operation services.
- Main app middleware and route gates deliberately keep tenant-dependent feature families unavailable until persistence and authorization are ready. `backend/demo_app.py` is separate from `backend.main`.
- The shared frontend API client is `frontend/src/services/apiClient.js`; backend URL uses `REACT_APP_API_BASE_URL`. Do not put service-role credentials or server secrets in browser variables.

## Authentication and authorization

Production target: Supabase access-token verification using ES256/JWKS, issuer/audience/signature/expiry/not-before/subject checks, followed by exact Auth subject and active organization membership resolution. `backend/supabase_jwt.py` is the validator; `backend/auth.py` owns API authentication wiring. Custom HS256 tokens/guest behavior are not acceptable production fallback. Development/test legacy auth requires explicit non-production configuration. Missing/invalid production config, profile or membership must fail closed.

Canonical roles are Admin, Team Manager, Employee and Viewer. Roles/capabilities must be derived from verified membership and server-side capability data; never trust request body, URL or cached browser values for organization, actor or role. Admin and Employee have organization-wide opportunity visibility. Team Manager management is limited to verified managed teams. Viewer is read-only except approved read receipts. Pricing approval requires an explicit capability and separation-of-duties checks. Service-role database calls bypass RLS, so every backend read/write still requires tenant filters and service authorization.

The current local frontend stores the API session token according to the integrated auth flow. The separate demo uses public synthetic identities and a demo-only token accepted only by its isolated app. Demo logout clears local state; it is not Supabase revocation. Never reuse demo identity handling in production.

## Data model and migration state

The private catalog CSV supplied on 2026-12-07 was parsed and checked across all 1,570 rows (PostgreSQL 17.11). It contains metadata and allowlisted system-ledger version fields, not application records. The snapshot confirms exactly six `public` relations, all ordinary tables: `duplicate_records`, `keywords`, `projects`, `scraping_runs`, `sources`, and `users`. `projects` alone had RLS disabled; the other five had it enabled. No `public` policies, sequences, views, materialized views, or foreign tables were reported. Refresh all findings immediately before owner-approved execution.

The snapshot reports effective `anon`, `authenticated`, and `service_role` privileges for seven table rights—`SELECT`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `REFERENCES`, and `TRIGGER`—on each of the six tables. The CSV did not include a `MAINTAIN` result; the migration checks that PostgreSQL 17 privilege is absent in the post-state. `service_role` bypasses RLS. No independent column ACLs were reported on these tables. Public-schema default ACLs were present for owners `postgres` and `supabase_admin`; other schemas also had defaults and are outside the public-table migration scope. No public sequence exists. The only public function in this export was `public.rls_auto_enable()`, bound to the `ensure_rls` event trigger. The API-exposed schema setting was unavailable in the SQL session, so PostgREST exposure remains unverified.

The catalog reports `public.users.id` as a UUID with a generated default, primary key and no `auth.users` foreign key; `email` is unique/non-null; `hashed_password` is non-null; `full_name` and `created_at` exist. No Auth/profile rows were read, so counts and identity matches remain unknown. Role/check literals were redacted in the export and need owner-side verification before normalization. `projects.original_url` is unique and two equivalent `source_id` foreign keys exist; do not drop either without dependency review. Only Supabase Auth, Realtime, and Storage migration ledgers appeared; none establishes ScrapeScout migration history. No Storage bucket rows were returned.

The owner-review security migration is [20261207_01_public_api_security_hardening.sql](../migrations/20261207_01_public_api_security_hardening.sql). It is scoped to the six tables, the one public event-trigger helper, and public-schema defaults. It was exercised against a separately initialized synthetic PostgreSQL 17.12 cluster and has not been run against Supabase. The global future-function default change is separated into [20261207_02_global_function_default_public_execute.sql](../migrations/20261207_02_global_function_default_public_execute.sql); it affects future function creation across schemas and requires a separate explicit database-owner decision. Existing Auth/Storage/Realtime/extension objects are not changed. The API route gates remain closed.

Candidate [20261207_03_identity_organizations_teams.sql](../migrations/20261207_03_identity_organizations_teams.sql) adds Auth-linked identity compatibility, organizations, memberships, teams, invitation/audit tables and tightly granted transactional RPCs. It does not create an organization, bootstrap/promote an Admin, send an invitation, or reconcile existing profile identities. The Auth FK is `NOT VALID`; existing rows remain for a separate owner-led reconciliation. Candidate [20261207_05_company_knowledge_base.sql](../migrations/20261207_05_company_knowledge_base.sql) applies the repository's existing Knowledge Base schema and atomic review RPC proposal. Both were run only against synthetic PostgreSQL 17.12; neither has been run against Supabase. No Storage bucket was reported, so Storage remains unavailable.

Organization-opportunity persistence, Member 4 business records, notifications, assistant conversations and scheduling remain absent from the live-schema snapshot and are not yet new executable migrations. The platform decision brief's status and implementation gate conflict, while the Member 4 register keeps tenant keys, privacy, eligibility, pricing and atomic-write decisions pending. Do not resolve these by guessing. Keep existing rows, do not infer migration application from filenames or system-ledger presence, and do not backfill identity/organization/role values without explicit owner decisions and a private row-level reconciliation plan.

### Dependency-ordered database integration

The exact execution sequence after a fresh catalog and tested backup is:

| Order | Domain | Current migration artifact / prerequisite | Status |
|---|---|---|---|
| 0 | Fresh catalog, backup, migration ledger/change record | Re-run `supabase-read-only-catalog-inspection.sql`; decide authoritative migration tracking | Required before execution; the supplied CSV is only a snapshot |
| 1 | Public grants, RLS, public defaults | `migrations/20261207_01_public_api_security_hardening.sql` | Synthetic PostgreSQL 17.12 transaction passed; requires fresh catalog and database-owner approval |
| 2 | Global future-function PUBLIC EXECUTE default | `migrations/20261207_02_global_function_default_public_execute.sql` | Separately synthetic-tested; optional and owner decision required because all schemas are in scope |
| 3 | Auth profile, organizations, memberships, invitations, teams, audit | `migrations/20261207_03_identity_organizations_teams.sql` | Synthetic-tested; no data/bootstrap. Requires Auth/profile identity reconciliation, legacy consumer clearance for password/id defaults, role check review and signed owner bootstrap inputs |
| 4 | Canonical organization-opportunity ownership/manual intake | `backend/src/platforms/proposals/02_approved_opportunity_ownership.sql` and `01_organization_platform_events.sql` | Not promoted to executable candidate: the ownership brief says decisions approved but later says do not create tables until decisions are recorded. Reconcile that contradiction and validate transactional repository behavior first |
| 5 | Qualification state | Opportunity association proposal/model | Blocked on clarification of approved outcome/score fields; do not invent scoring or backfill |
| 6 | Assignments, collaborators, queue, audit/history | `migrations/06_business_operations.sql` is deliberately fail-fast; `member-4-tenant-schema-proposal.md` | Blocked on unsigned owner decisions, composite keys and atomic transaction/RPC contract |
| 7 | Knowledge Base documents, versions, review history | `migrations/20261207_05_company_knowledge_base.sql` | Candidate migration chain passed synthetic PG 17.12; requires fresh catalog, storage/privacy review and staging validation |
| 8 | Private Knowledge Base Storage | `storage_company_knowledge_policies.sql` | No bucket rows were returned; owner must approve bucket name, size/MIME rules and Storage policies |
| 9 | Contacts, templates, outreach and communication | Member 4 tenant schema proposal | Blocked on consent, PII retention, template versioning and channel authorization decisions |
| 10 | Follow-ups, reminders, escalations | Member 4 tenant schema proposal | Blocked on scheduling anchor, idempotency, atomic cancellation and recipient contracts |
| 11 | Deals, proposals, pricing approvals and negotiations | Member 4 tenant schema proposal / decision register | Blocked on lifecycle graph, explicit pricing capability, separation of duties and immutable-history decisions |
| 12 | Tenant notifications and read receipts | `migrations/02_notifications.sql` is legacy/global and not suitable as-is | Blocked on organization recipient scope, storage ownership and read/acknowledgement/resolution contracts |
| 13 | Durable assistant conversations/messages | No migration artifact exists | Blocked on persistence schema, approved retrieval/privacy policy and provider decision |
| 14 | Tenant-safe scheduling infrastructure | `migrations/05_scraping_schedules.sql` is legacy/global and not suitable as-is | Last; blocked on tenant ownership, worker/locking/idempotency contract. Scheduler remains disabled |

Do not run old numeric migrations `01`–`06` by filename order. They are not confirmed applied; `01`, `02`, `05`, and `06` contain legacy or blocked assumptions. New approved migrations should receive unique timestamped names after owner approval, with exact checksums recorded in an owner-approved ledger/change record. No production repository adapter should be enabled for an absent table; service-role RLS bypass requires organization filters and service authorization even after the schema exists.

## API availability and contracts

The main FastAPI application is the production boundary. Approved tenant-scoped routers use verified Supabase Auth context and persistent repositories; paths with unvalidated provider or external side effects remain blocked by `route_security.py` and middleware. Legacy global data routes remain unavailable.

The isolated demo mounts existing team, platform capability, Knowledge Base read, chat and Business Operations routers with synthetic providers and test repositories. Its local HTTP coverage exercises assignment, contacts, template, communication simulation, follow-up, deal, proposal, explicit pricing reviewer, negotiation, proposal acceptance, explicit deal closure, notification and audit paths. Demo-only `/demo/*` routes do not exist in the production app. Read `frontend-backend-integration-reference.md` for route-by-route availability labels.

The isolated demo keeps synthetic data separate. In the main application, organization-scoped private intake review/linking and Admin-only qualification configuration/evaluation routes are implemented. The owner reports migrations 14 and 15 and their hosted postconditions complete; qualification writes remain fail-closed unless a separately scoped process enables `QUALIFICATION_ATOMIC_RPC_ENABLED=true`. Truelancer capability metadata is not proof that live scraping is enabled. Production discovery remains gated because Truelancer target-platform permission is unconfirmed; ScraperAPI provider support is resolved.

## Feature behavior

- **Discovery/platforms:** Truelancer requires `SCRAPING_PROVIDER=scraperapi` and `SCRAPER_API_KEY`; direct HTTP defaults/fallbacks are rejected. The provider’s authentication and a bounded `example.com` fetch were verified previously and were not repeated. The direct Truelancer request returned HTTP 429 without `Retry-After`; ScraperAPI support ticket `#52479528542` resolved provider mechanics: standard requests cost one credit, up to five concurrent requests are supported, JavaScript rendering and custom target headers are unnecessary, and support recommends a 60-second timeout. This provider guidance does not grant Truelancer permission; the owner confirms target-platform authorization is not established. No live listing request was made in this batch and `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED` remains false. The Admin-only route is bounded to three pages and writes every normalized listing with an approved canonical Truelancer URL to organization-private intake, regardless of relevance, budget, technologies, Gemini, or qualification configuration. Invalid URLs and malformed records are excluded; in-batch duplicates are counted. The approved RPC makes persistence idempotent and preserves the 90-day intake retention and audit record. Intake remains private, non-canonical and non-assignable until Admin review. The independent relevance label is `relevant`, `irrelevant`, or `pending`; eligibility and commercial qualification remain `not_evaluated`. The stored intake view recomputes relevance from saved source fields without another provider request. The existing fixture contains 15 listings (10 marked relevant and 5 irrelevant by the legacy keyword classifier); fixture route/repository tests now verify that both groups can be persisted. This is fixture/mock evidence, not live marketplace discovery. The separate Himalayas contractor feed remains gated and is not a substitute for Truelancer.
- **Source record fields:** title, description, budget/pricing type when available, posted/deadline dates, technologies, project type/category, source name and original URL. Client information is only collected when available and approved. Unknown budget is distinct from zero. `confidence_score` is classifier confidence, not commercial-fit score.
- **Supplied company profile:** source material describes Trident Techserv as a Pune software engineering company and lists SaaS/multitenant products, AI automation and vertical SaaS; it also describes Web3/blockchain services. This text is supplied project input, not independent verification. Claims such as project totals, countries served, speed, uptime, or compliance readiness must not be asserted as verified facts or guarantees; readiness is not certification. No standard price/minimum budget is established.
- **Qualification/scoring:** `backend/src/platforms/qualification.py` checks source URL, listing status/deadline, academic/hardware scope and configured target services before scoring. Service fit uses explicit deliverable/action evidence and is not set to 100 from keywords; classifier confidence is separate. Unknown verified company/client/market/commercial evidence remains null. Admin-only `POST /platforms/associations/{association_id}/qualification/evidence` accepts documented scores only for unknown criteria, derives reviewer identity from the verified request, and persists provenance in evaluation history through the existing atomic RPC. The owner reports migrations 14 and 15 installed and their hosted postconditions verified. Qualification writes remain gated by `QUALIFICATION_ATOMIC_RPC_ENABLED` outside an isolated, explicitly authorized validation process.
- **Qualification defect resolution (2026-12-09):** eligibility matching now recognizes requested web/mobile/software/SaaS/AI/chatbot/automation/API/integration/UI/UX deliverables and grammatical variants while keeping ambiguous listings pending and explicitly academic or hardware-only work ineligible. Closed/expired projects remain ineligible; malformed deadlines remain pending and cannot score feasibility. The seven weighted criteria use verified source evidence or documented Admin completion; no positive client, market, budget, technology-capability or feasibility facts are inferred from a listing alone. Semantic Gemini output, when separately enabled, is accepted only as source-quoted Admin-review suggestions and never changes eligibility or score. Migration 15 replaces only `record_opportunity_evaluation`, binds replay to the saved config version, rejects legacy retries whose version is absent, and holds organization/membership authorization rows stable for the transaction. It has been exercised only on disposable local PostgreSQL, not hosted Supabase.

Repeatable local checks (run from the repository root; these use fixtures and mocks and do not call Truelancer, Gemini, ScraperAPI, or hosted write routes):

```powershell
& 'C:\Python313\python.exe' -m pytest tests/test_qualification_service.py tests/test_qualification_api.py tests/test_tenant_projects_api.py tests/test_trusted_opportunity_persistence.py tests/test_discovery_relevance.py tests/test_route_security.py tests/test_himalayas_discovery_route.py tests/test_truelancer_discovery_qualification_workflow.py tests/test_truelancer_parser.py tests/test_scraperapi_provider.py tests/test_normalization.py tests/test_pagination_and_logging.py -q
& 'C:\Python313\python.exe' -m pytest -q
& 'C:\Python313\python.exe' -m compileall -q backend
& 'C:\Python313\python.exe' -m pip check
Set-Location frontend
npm test -- --watchAll=false --runInBand --silent
npm run build
```
- **Knowledge Base:** PDF/DOCX processing is bounded; only active, completed, approved exact versions may ground output. Document content is untrusted. Upload/review/storage policies and tenant persistence remain gated.
- **Assignments/teams:** trusted context and synthetic scoped adapters; persistent membership, eligibility, availability, capacity and atomic round-robin need approved schema/transaction support.
- **Outreach/follow-ups:** synthetic communication only in demo; opt-out, pause, idempotency and reply cancellation rules apply. No scheduler/worker activation.
- **Deals/proposals:** explicit lifecycle transitions; human pricing approval; proposal acceptance does not mark a deal Won. Demo does not transmit proposals.
- **Chat:** authenticated persistent conversations use tenant-scoped backend retrieval for supported opportunity, assignment, deal, proposal, follow-up, communication, analytics, and approved Knowledge Base questions. Those results are returned locally and are never sent to Gemini. Viewer message creation is denied; role/team scope is enforced by trusted services. High-risk commercial questions are escalated before retrieval.
- **LLM provider:** the owner previously verified one actual Gemini `generateContent` call using synthetic non-confidential content (2.02 seconds; 4/4 assertions). Current integration requires an explicit per-message confirmation and server-side DLP. The Gemini request contains only the current confirmed prompt; conversation history, Knowledge Base excerpts, client/employee details, assignments, deals, proposals, pricing, negotiations, and internal records remain local. Authorized project, deal, follow-up, assignment, and approved Knowledge Base questions are answered by tenant-scoped backend retrieval and returned locally without Gemini. The environment opt-in remains false by default; no real company or client content is eligible for external processing. Automated tests use mocked Gemini responses; the earlier live smoke test was not repeated.
- **Notifications:** demo feed is process-local and recipient-scoped. Production notification persistence/recipient authority remains pending; no legacy tenantless broadcast.

The current business-operation `DealStage` values are implementation facts, not the finalized organization-wide pipeline. Older roadmap labels and the Member 4 enum conflict; the decision register records that owner decision as unresolved.

### Task 9 local API compatibility

The isolated demo now provides bearer-authenticated handlers for `/projects`,
`/projects/search`, `/projects/{id}`, `/analytics/dashboard`,
`/analytics/daily-opportunities`, `/sources`, `/keywords`, `/scraping-runs`,
`/schedules`, `/schedules/status`, and project exports. Responses are derived
from process-local organization-bound synthetic records. See the
[frontend-backend compatibility matrix](frontend-backend-integration-reference.md)
for methods, contracts, roles and main-app availability.

The dashboard discovery action calls only `POST /demo/discovery/run`. It sends
a local fixture through the existing platform normalization and keyword
classifier, then performs canonical URL deduplication. It does not call
Truelancer, ScraperAPI, Supabase, email, messaging, or scheduler services. New
items remain pending commercial qualification; classifier confidence is not
approval. The production contract is under `/platforms/qualification/*`; the demo exposes no
schedule writes, source/keyword management writes, or live scrape route.

The 404s observed in the standalone demo meant those routes were absent from
that app. Similar global legacy handlers in `backend/main.py` remain blocked by
`ProductionAuthMiddleware` in Supabase membership mode; demo handlers did not
register them in the production app. Tenant-owned persistence, reviewed RLS
and grants, and explicit route activation remain production prerequisites.

## Local setup and isolated demo

Install only from the repository's declared dependency files in an isolated environment. Do not copy production secrets to the frontend. For the verified local Python interpreter:

```powershell
& "C:\Python313\python.exe" -m pytest -q --tb=short
& "C:\Python313\python.exe" -m compileall -q backend tests
& "C:\Python313\python.exe" -m pip check
```

Start the demo in a backend PowerShell window from the repository root:

```powershell
& "C:\Python313\python.exe" -m backend.run_demo
```

It binds to `127.0.0.1:8010`, sets test-only settings inside its own process, requires bearer auth, denies guest auth, disables scheduling and uses synthetic records. In a second PowerShell window:

```powershell
Set-Location "C:\Users\Admin\Desktop\WebScraping-security-integration\frontend"
$env:REACT_APP_DEMO_MODE = "true"
$env:REACT_APP_API_BASE_URL = "http://127.0.0.1:8010"
$env:BROWSER = "none"
npm start
```

Select a synthetic identity in the demo sign-in UI: `admin`, `manager`, `employee`, `viewer`, `reviewer`, or `other-admin`. These are demo identities, not credentials. The `reviewer` has an explicit synthetic pricing-review capability. The demo flag is ignored in production builds and requires a loopback backend URL. Demo data resets when the process restarts.

## Testing evidence

Task 8 baseline: backend 957 passed with 12 warnings; frontend 92 passed in 10 suites; production build and local setup checks passed. Batch 2 final verification: backend 971 passed, 0 failed, 12 warnings; frontend 94 passed in 11 suites; focused ScraperAPI/chat/demo API tests: 80 passed, 2 warnings; production build, `compileall`, `pip check` and `git diff --check` passed. The synthetic demo was exercised through local HTTP requests for login, opportunity search, approved Knowledge Base retrieval, unsupported assignment retrieval and Viewer denial (403). Earlier browser checks verified responsive navigation and local demo workflows; screenshot artifacts were not saved because the available browser tool only allowed output in the read-only reference workspace. None of these checks establishes live database, RLS, Storage, provider, staging or production behavior.

Task 3 closure verification (2026-12-09): backend 1,076 passed with 12 existing deprecation warnings; frontend 94 passed across 11 suites; production build, Python compilation, dependency consistency and `git diff --check` passed. Hosted synthetic chat history verified persisted application and approved Knowledge Base source hydration, owner scope, Viewer denial, cross-organization rejection and invalid-token rejection. A bounded live Himalayas API request persisted 17 relevant Contractor listings as pending-review rows in an isolated synthetic tenant; 3 were irrelevant, none invalid, and no batch duplicates were reported. Hosted readback confirmed audit rows and no client contact fields. Synthetic test tenants were deactivated; 19 pending-review intake/audit records across the Task 3 synthetic tenants remain for immutable audit history, and no test tenant or membership remains active. The route remains disabled by default because Contractor job listings have not been approved as the product's freelance-lead source. An earlier direct Truelancer request returned HTTP 429; a later owner-run request through ScraperAPI extracted 15 listings, so the direct response was not evidence that ScraperAPI failed. These scoped checks do not establish full Supabase platform recovery or production readiness.

## Deployment and unresolved decisions

Before staging: refresh catalog/owner/ACL/default-ACL/RLS/policy/trigger/function/Storage facts; take verified backup; establish migration ledger/reconciliation without guessing; approve and apply only in isolated staging; test owner bootstrap, invites, cross-tenant isolation, effective grants, RLS, Storage, transactions, rollback and recovery. Database-owner, privacy, company-claims, opportunity ownership/retention, employee eligibility/capacity, team relationship, pricing-review, notification recipient and provider decisions remain recorded in supporting proposals/registers. Production requires explicit route gates, secrets management, CORS review, monitoring, rollback and separate deployment approval.

## Frontend/API and demo interaction status

The React app uses a shared bearer-aware API client. Local demo opt-in requires non-production mode, an explicit flag, and a loopback API URL; failed production calls never switch to synthetic data. The demo UI supports read/detail and selected mutations for contacts, communication preparation, follow-ups, deals, proposals and approved knowledge retrieval. Every API call remains subject to backend auth/authorization; hidden/disabled controls are not a security boundary. Full workflow breadth, browser validation and production endpoint readiness are not established by component tests.

### Frontend navigation and visual system

The integrated frontend groups its primary navigation into Dashboard, Projects,
AI Assistant, Exports, Notifications and Settings. Project lifecycle views
(discovery, qualified leads, assignments, outreach, follow-ups, deals,
proposals, scraping activity and sources) are grouped under Projects. Account,
Knowledge Base, team, source, scheduler and automation views are grouped under
Settings. Company profile and Integrations remain visibly unavailable until
verified APIs exist. The sidebar supports collapse and a responsive mobile
drawer. Its dark default uses graphite surfaces and restrained orange accents;
the coordinated light theme and visible focus styles remain available. Existing
auth, API, role and demo gates are retained.

The redesign was checked in the local synthetic application at desktop and
mobile viewport sizes. The local synthetic discovery action created one item
and a repeated action deduplicated it; Viewer controls remained read-only. The
assistant returned deterministic local content and marked itself as not
connected to live AI. No screenshots were saved because the available browser
tool restricts screenshot output to the read-only reference workspace. These
checks do not establish production API availability or deployment readiness.

## Provider readiness and configuration inventory

Configuration was checked in the current process by variable name and
presence/format only. No values were displayed. The relevant provider and
deployment variables were missing or blank in that process; this is not a
credential-validity test. There was no root `.env` file. No external
connectivity check was made.

| Variable | Contract | Current process status | Consumer / boundary |
|---|---|---|---|
| `SUPABASE_URL` | Required for Supabase Auth/database configuration; HTTPS format required | Missing/blank | Backend only |
| `SUPABASE_SERVICE_ROLE_KEY` | Required only for server database client | Missing/blank | Backend secret; never frontend |
| `SUPABASE_ANON_KEY` | Required for Supabase Auth HTTP requests | Missing/blank | Backend Auth client |
| `SUPABASE_JWKS_URL` | Optional; derived from `SUPABASE_URL` when omitted | Missing/blank | Backend validator |
| `SUPABASE_JWT_ISSUER` | Optional; derived when omitted | Missing/blank | Backend validator |
| `SUPABASE_JWT_AUDIENCE` | Optional; code default is `authenticated` | Missing/blank; default applies | Backend validator |
| `SUPABASE_JWT_SECRET` | Legacy non-production compatibility only; not the production ES256 path | Missing/blank | Backend legacy auth |
| `SUPABASE_JWKS_CACHE_SECONDS`, `SUPABASE_JWKS_FAILURE_BACKOFF_SECONDS` | Optional positive integer tuning; safe code defaults apply | Missing/blank | Backend validator |
| `SCRAPER_API_KEY` | Required by the ScraperAPI adapter | Present in the private integration `.env`; value is never logged or documented | Backend scraping only |
| `SCRAPING_PROVIDER` | `scraperapi` selects the configured provider; the scheduler remains disabled | `scraperapi` | Backend only; use only in a bounded authorized run |
| `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED` | Explicit one-shot authenticated Truelancer route gate; defaults to false | False in the integration configuration | Backend only; owner-reported ScraperAPI retrieval passed once, but target-platform permission is unconfirmed and production discovery remains disabled |
| `HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED` | Explicit production gate for the one-shot authenticated Contractor-feed route | Missing in root `.env`; defaults to `false` | Keep disabled until hosted provider-to-persistence verification passes and the source is approved for the product's opportunity use case |
| `QUALIFICATION_ATOMIC_RPC_ENABLED` | Enables Admin config/evaluation/evidence writes only after migration 15 is reviewed, hosted postconditions are verified, and runtime activation is approved | Missing/false | Backend only; default fail-closed |
| `QUALIFICATION_GEMINI_SEMANTICS_ENABLED` | Opts in to non-authoritative Gemini service suggestions using public listing text; suggestions must include exact source quotes and never set eligibility or scores | Missing/false | Backend only; do not use confidential/private listing context |
| `LLM_PROVIDER`, `GEMINI_API_KEY`, `LLM_MODEL` | Optional assistant generation; only `gemini` is currently supported | Configured privately; actual synthetic generation and authenticated route verification passed | Backend only; never send real company/client data without separate data-processing approval |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_CONTEXT_CHARS`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_MAX_REQUESTS_PER_MINUTE` | Bounded Gemini timeout/output/retry and per-user process-local rate limit | Defaults: 20s, 1 retry, 24,000 context characters, 1,024 output tokens, 10 requests/minute/user | Backend only; Google quota/rate limits remain authoritative and can be lower |
| `LLM_ALLOW_EXTERNAL_DATA` | Explicit per-process opt-in for current user prompts only after per-message consent and server-side DLP; internal context is not forwarded | False in the integration configuration | Backend only; activation also requires applicable organizational approval; no key or token is exposed to the frontend |
| `SCHEDULER_ENABLED` | Optional; default is disabled | Missing/blank | Backend scheduler |
| `SCHEDULER_SOURCE_ID`, `SCHEDULER_START_URL` | Required only if scheduler activation is explicitly enabled | Missing/blank | Backend scheduler; remain disabled |
| `SCRAPESCOUT_API_BASE_URL` | Optional backend target for scraper client; no secret | Missing/blank | Backend-to-backend HTTP |
| `REACT_APP_API_BASE_URL` | Optional general frontend API URL; explicit loopback URL required for local demo | Missing/blank in inspected shell | Browser-visible URL only |
| `REACT_APP_DEMO_MODE` | Explicit local-demo opt-in; ignored in production builds | Missing/blank in inspected shell | Non-secret frontend flag |
| `OPENAI_API_KEY`, `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY` | No corresponding adapter is configured; Gemini uses `GEMINI_API_KEY` | Missing | No active integration |

| Provider / purpose | Repository implementation | Configuration contract | Current verification and limits |
|---|---|---|---|
| Supabase Auth | `backend/supabase_auth_http.py`, `backend/auth.py`, `backend/supabase_jwt.py` | `SUPABASE_URL`, `SUPABASE_ANON_KEY`; access-token validator uses the configured issuer, audience and JWKS | Hosted sign-in, JWT signature/subject validation, trusted Admin membership resolution, team membership route and invalid-token rejection passed. Synthetic Task 3 chat identities were separately used for hosted route testing. |
| Supabase database/Data API | `backend/main.py`, platform, business-operation and Knowledge Base repositories | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | Hosted service-role PostgREST connectivity and persistent repository workflows were verified in Task 2. The service key is server-only; because it bypasses RLS, application repositories still enforce tenant filters and trusted authorization. |
| Supabase Storage | `backend/src/knowledge/storage_service.py`, `backend/src/knowledge/repository.py` | Supabase URL and server-side service credential; private `company-knowledge` bucket | Private bucket configuration and authorized synthetic upload/download, metadata/version and access checks passed in Task 2. The Task 3 approved synthetic KB version grounded an actual assistant response; its exact object was removed during authorized cleanup. |
| ScraperAPI | `backend/src/scraperapi_provider.py` | `SCRAPER_API_KEY`; `SCRAPING_PROVIDER=scraperapi` | Actual provider authentication/fetch passed against the reserved `example.com` fixture (577-byte response); the owner-reported account check showed 962 credits before the latest successful fixture test, with pay-as-you-go/auto-upgrade disabled. No additional ScraperAPI request was made in this batch. This validates provider connectivity, not Truelancer access or scraping. |
| Truelancer / Himalayas | `backend/src/platforms/truelancer_adapter.py`, `backend/src/platforms/himalayas_adapter.py`, `backend/src/platforms/opportunity_repository.py`, `backend/src/platforms/router.py` | Truelancer: `SCRAPER_API_KEY`, `SCRAPING_PROVIDER=scraperapi`, `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED`; Himalayas: separate gate | The owner reports one ScraperAPI request to the public freelance listings page succeeded (35.78 seconds; 271,714-byte HTML; `__NEXT_DATA__` present; 15 projects extracted), with no database write, Gemini request, or retry. This is owner-provided terminal evidence; it was not repeated. An earlier direct HTTP request returned 429 without `Retry-After`; that direct response is not evidence that ScraperAPI failed. No retry, bypass, or additional live request was made. Hosted synthetic route/persistence validation is recorded below. ScraperAPI support ticket #52479528542 has been answered with provider guidance; target-platform permission remains unconfirmed, so production discovery remains gated. Himalayas remains separately gated and is not counted as freelance marketplace discovery. |
| LLM / embeddings | Gemini adapter in `backend/src/chat/provider.py`; trusted local retrieval in `backend/src/chat/application_retriever.py` | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, configurable `LLM_MODEL`; `LLM_ALLOW_EXTERNAL_DATA=false` by default | Owner previously verified one synthetic Gemini generation. Current service requires per-message confirmation and DLP, sends only the current prompt, and excludes all history, Knowledge Base, personal, internal, pricing and deal data. Mocked tests validate this envelope; the current data-forwarding opt-in remains false. |
| Email and platform messaging | Mock/manual communication capabilities in Business Operations | No production email or messaging credential contract found | No real dispatch adapter or credential was found in the inspected modules. No messages were sent. |
| Scheduling | `backend/src/scheduler.py` | `SCHEDULER_ENABLED`; conditional `SCHEDULER_SOURCE_ID`, `SCHEDULER_START_URL` | Scheduler code exists and is guarded; `SCHEDULER_ENABLED` was missing in the inspected process, so code default is disabled. No scheduler was started. Keep disabled pending staging and source approval. |
| Frontend/backend | `frontend/src/services/apiClient.js`, `backend/main.py`, `backend/demo_app.py` | Browser `REACT_APP_API_BASE_URL`, local-demo `REACT_APP_DEMO_MODE`; backend CORS allowlist | Process variables were missing when inspected. Local demo requires explicit opt-in and loopback URL. Production builds ignore demo mode. No live deployment was checked. |

Local unit tests and fake-client integration tests prove code contracts only.
The synthetic Gemini and hosted chat checks above prove the specific provider
and synthetic test path, not permission to transmit real company/client data.
The owner's bounded ScraperAPI result establishes one successful Truelancer
retrieval and parser extraction, not unrestricted permission, continuing
availability, production-route retrieval, or production readiness. The hosted
synthetic test below verifies route-to-Supabase persistence without making a
provider request. Hosted results do not establish full-platform recovery.

## Authorized assistant retrieval

The hosted synthetic test used the `TrustedBusinessContext` supplied by the
verified Supabase JWT and active membership; it did not accept organization,
user, role or tool arguments from chat text. A prior Gemini response used a
synthetic organization opportunity and an approved synthetic KB version under
an earlier policy; that historical test is not authorization for the current
external data path, which sends only the user's confirmed prompt. Admin and
Employee organization-wide opportunity reads are allowed by the approved access
contract. Team Manager search remains unavailable until opportunity records
can be tied to verified managed-team ownership; Viewer chat
is denied by the router.
The retriever returns only title, category, required technologies and
qualification status, rejects records whose organization differs from the
context, and omits client information, URLs, budgets and free-text descriptions.
`POST /chat` responses add an `application_sources` list containing human-readable
references without raw record IDs. Approved exact-version Knowledge Base
retrieval and its `knowledge_sources` remain separate.

The explicit demo provider remains deterministic and labels its results as
synthetic. The current authenticated Gemini path is separate: private questions
are answered by scoped local retrieval, while external generation receives only
the current prompt after per-message consent and DLP approval. The earlier
hosted synthetic test that supplied application and Knowledge Base context was
performed under the previous policy; it is not authorization for current
external processing. `LLM_ALLOW_EXTERNAL_DATA` remains false by default.
Marketplace text is untrusted, and the assistant cannot change application
state or make commercial commitments.

The full-page assistant and floating chat widget no longer generate browser-only
canned replies when the backend is unavailable. Outside the explicitly
configured local demo they report service unavailability. This avoids
misrepresenting a fallback as retrieved or model-generated data.

## Retained supporting technical records

- [Supabase hardening proposal](supabase-security-hardening-proposal.md) — catalog preflight, least privilege, inherited/column ACLs and rollback; review only.
- [Coordinated migration plan](coordinated-supabase-migration-plan.md) — dependency-ordered migration/release design; not execution evidence.
- [Organization/membership proposal](organization-membership-migration-proposal.md) — owner bootstrap, membership, invitation and audit design.
- [Member 4 schema proposal](member-4-tenant-schema-proposal.md) and [decision register](member-4-phase2-owner-decision-register.md) — business records and unresolved approvals.
- [Platform ownership decision brief](platform-opportunity-ownership-decision-brief.md) — privacy, retention and canonical opportunity decisions.
- [Member 3 staging readiness](member-3-staging-readiness.md) and [local PostgreSQL staging plan](local-postgresql-staging.md) — owner-controlled preflight/staging gates.

## Candidate persistence implementation — December 8, 2026

The Project Owner approved the business and architecture decisions for local
implementation. The candidate sequence, in dependency order, is:

1. `migrations/20261207_01_public_api_security_hardening.sql` — existing
   application-table least-privilege hardening candidate.
2. `migrations/20261207_03_identity_organizations_teams.sql` — organizations,
   active memberships, invitations, teams and audit.
3. `migrations/20261207_04_opportunity_qualification.sql` — canonical project
   associations, private manual intake, eligibility and qualification history.
4. `migrations/20261207_05_company_knowledge_base.sql` — existing document and
   immutable-version schema candidate.
5. `migrations/20261208_06_business_operations_persistence.sql` — assignment,
   contact, template, communication, follow-up, reminder, escalation, deal,
   proposal, pricing and negotiation entity candidates plus restricted
   transaction RPCs.
6. `migrations/20261208_07_notifications_assistant_scheduling.sql` — durable
   recipient notifications/read state, assistant conversations/messages, and
   organization schedule configuration. It does not start a scheduler.
7. `migrations/20261208_08_contacts_templates_persistence.sql` — scoped contact
   and immutable template-version write RPCs plus lookup constraints.
8. `migrations/20261208_09_deals_proposals_persistence.sql` — scoped deal and
   proposal lifecycle, activity, negotiation, and counteroffer RPCs.
9. `migrations/20261208_10_followups_persistence.sql` — follow-up, reminder,
   escalation transitions and append-only history. Existing creator identity
   is left unknown rather than inferred from assignment ownership.

Optional `20261207_02_global_function_default_public_execute.sql` remains
deferred. The obsolete `migrations/06_business_operations.sql` fail-fast guard
remains unchanged. On December 8 the complete candidate sequence 01, 03, 04,
05, 06, 07, 08, 09, and 10 applied to a newly created disposable local
PostgreSQL 17.12 database seeded with synthetic Supabase-shaped roles and
metadata. `tests/database/candidate_persistence_workflow.sql` passed manual
intake, qualification, assignment/collaboration, notification recipient/read
isolation, assistant ownership, proposal versioning, pricing self-approval,
explicit deal closure, schedule configuration, tenant foreign keys, ACL and
rollback assertions, then ended with `ROLLBACK`. That workflow predates direct
RPC assertions for migration groups 08–10; those RPCs have unit/fake-client
coverage only. The chain result validates PostgreSQL parsing and schema
application on this synthetic shape, not hosted Supabase behavior.

Context-bound, dependency-injected persistence adapters are present for
opportunity intake/association, assignments, notifications, chat, schedule
configuration, a contacts/templates repository subset, and follow-up/reminder/
escalation RPC operations. The scoped adapter factory binds these slices to one
verified organization context and opens no connections. Knowledge Base retains
its existing Supabase repository and approved-version service checks. This is
not a six-service persistent Business Operations runtime: persistent message
history/delivery integration, full FollowUpService protocol/list decoding,
deal/proposal service repository adapters, complete pricing-line operations,
and runtime-to-service persistence wiring remain unfinished. Migrations 09
provides database RPCs without a Python repository adapter. Do not claim these
features are fully durably integrated. Main production feature routes remain
gated.

Transactions are implemented for assignment ownership and history,
qualification/intake records, proposal versioning, pricing decisions, explicit
deal closure, notification creation/read receipt, assistant message/source
creation, and schedule configuration/audit. Team Manager assignment writes
remain denied by the current RPC until opportunity-to-team ownership is
persisted. Assignment currently requires active Admin at the database boundary;
service authorization must additionally check verified context. Pricing
review requires an explicit `pricing_approval_review` capability and prohibits
self-approval. Proposal acceptance remains separate from deal closure.

Before hosted use, the database owner must refresh the catalog, verify
PostgREST-exposed schemas, apply only owner-approved SQL after backup and
restore rehearsal, check Supabase Auth/Storage compatibility, and run hosted
RLS/grant/RPC and two-tenant integration tests. The project owner must provide
verified identity/bootstrap inputs without guessing Auth mappings. Storage
provisioning/retention, provider approvals, scheduler execution, production
route activation, and deployment remain pending. No local synthetic test
establishes live readiness.



## Task 2 hosted integration checkpoint (2026-12-08)

The eleven reviewed migrations (01 and 03?12) are already applied to the confirmed Supabase project; this batch did not rerun them. The application-scoped backup/restore rehearsal and local migration rehearsal passed. Full Supabase platform recovery remains unverified because the standard local PostgreSQL distribution cannot restore Supabase-managed extensions/services. The approved forward-only recovery policy remains in effect.

The local `DATABASE_URL` was corrected by percent-encoding only the password component and verified against the confirmed project using TLS; secret values are not recorded here. The refreshed public API key is accepted by Supabase Auth/JWKS. Client table reads are denied under the reviewed least-privilege grants, as intended; the server service-role client can reach PostgREST. RLS is enabled on application relations, direct anon/authenticated table access is revoked, and security-definer RPCs are restricted to `service_role`. The private `company-knowledge` bucket is configured for PDF/DOCX, 10 MiB maximum, with no direct client object policies.

A transaction-based hosted SQL workflow validated the candidate RPC lifecycle and rolled back its database writes. Separate hosted runtime calls persisted assistant, notification, schedule and Knowledge Base test rows across separate client processes. An authorized synthetic PDF upload/download/hash check passed and the exact test object was deleted. One later synthetic runtime test stopped before the remaining communication/business operations; its organization is inactive and isolated. Its Knowledge Base metadata and append-only review/history records are retained, while its exact Storage object has been removed. Additional synthetic Auth identities and isolated inactive test organizations remain because their audit/foreign-key relationships make destructive cleanup inappropriate.

A separate uniquely tagged synthetic Auth account completed a hosted password login, Supabase JWT signature/subject validation, `/auth/me` trusted membership/role resolution, and invalid-token rejection. Its test organization and membership were deactivated after the check; the synthetic identity and append-only bootstrap audit remain isolated. The project owner then supplied and confirmed a valid, email-confirmed Supabase Auth identity. `Trident Techserv` (`trident-techserv`) was transferred transactionally to that exact identity as the sole active Admin; the prior synthetic Admin membership was deactivated and both bootstrap history rows were preserved. PostgREST readback confirmed the organization, profile, Admin membership and old membership status. A password-authenticated login/session for the owner identity has not yet been exercised because no owner credential/session was provided. No password or token is stored in this document.

That earlier checkpoint is superseded by the Task 2 completion evidence recorded by the owner: the authenticated Supabase runtime, tenant-scoped repositories, Knowledge Base storage, and eligible database-backed route families were subsequently validated. Live outreach, paid provider execution, automatic scheduler execution, and platform outcomes without an approved event ledger remain disabled.

## Tasks 4 and 5 frontend/backend integration checkpoint (2026-12-10)

The signed-in application uses the configured API client and backend bearer-token authorization. Production views for qualification, assignments, team membership, notifications, Knowledge Base, assistant/chat, business operations, analytics, projects and scoped export read the corresponding registered APIs; production mode does not substitute demo records after request failures. Demo components remain selected only by the explicit loopback-only demo flag. Current frontend component tests exercise the persistent qualification and assignment paths, deal-scoped proposal creation, reassignment, manual follow-up creation and safe unavailable states.

Existing tenant-scoped route contracts include `/auth/me`, `/teams/my-membership`, `/teams/access-check/{team_id}`, `/projects`, `/projects/search`, `/projects/export`, `/analytics/dashboard`, `/analytics/daily-opportunities`, `/notifications`, `/assignments`, `/deals`, `/deals/{deal_id}/proposals`, `/knowledge`, and the assistant conversation endpoints. Exact request and activation boundaries are maintained in `frontend-backend-integration-reference.md`; route security middleware remains authoritative.

The following remain intentionally unavailable: team invitations, membership/role/availability/capacity mutation (no approved hosted write contract); platform outcomes and conversion/performance metrics (event ledger absent); production qualification writes (feature gate remains off); automated Truelancer discovery (target-platform permission unconfirmed); external communication delivery; and automatic scheduling. UI state or saved configuration does not activate background execution. Direct website fallback, demo data in production, and legacy global exports are not permitted. Hosted end-to-end/browser validation belongs to the next integration test task; local component tests, mocked API responses, or a build do not establish hosted authorization or production readiness.

The unauthenticated production screen is sign-in only. Public registration controls are not rendered; account provisioning uses the approved invitation workflow outside this UI. The assistant page merges history returned after mount with any conversation started while history is loading, so a delayed read cannot discard the user's new conversation.

Use the established local commands below from the integration root; do not copy server secrets into frontend configuration:

```powershell
Set-Location "C:\Users\Admin\Desktop\WebScraping-security-integration"
& "C:\Python313\python.exe" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

In another PowerShell terminal:

```powershell
Set-Location "C:\Users\Admin\Desktop\WebScraping-security-integration\frontend"
$env:REACT_APP_API_BASE_URL = "http://127.0.0.1:8000"
$env:BROWSER = "none"
npm start
```

For the isolated synthetic demo, use the separate `backend.run_demo` command and loopback port `8010` documented in the repository README. Keep demo mode enabled only with that loopback API. Do not reuse demo credentials or synthetic data in the authenticated hosted runtime.

## Task 3 discovery and qualification separation (2026-12-10)

The discovery path is fetch-first and filter-later. `TruelancerAdapter` and the existing parser/provider remain the extraction path; parser keyword relevance is informational only. The production provider selector requires explicit `SCRAPING_PROVIDER=scraperapi` and a configured key, with no implicit direct-fetch fallback. The application route `POST /platforms/truelancer/discover` persists canonical-URL-valid normalized records through the organization-scoped private-intake RPC before company relevance is evaluated. It does not create or publish shared canonical projects, and private intake remains nonassignable until the existing authorized review/link and qualification workflows complete. `GET /platforms/intakes` computes current relevance from stored content so filter/configuration changes do not require another provider request. Eligibility and commercial qualification remain independent and are reported as not evaluated until those workflows run.

The offline fixture-to-route integration test uses 15 saved listings and mocked provider/repository contracts. Separately, `scripts/verify_truelancer_synthetic_hosted_route.py` exercised the authenticated discovery and intake routes against actual hosted Supabase using generated synthetic listing content and actual Auth, RPC, PostgREST, and readback; no ScraperAPI or Gemini request was made. It examined 18 inputs: 15 valid unique listings persisted, one in-batch duplicate was identified, and two invalid/malformed inputs were rejected. The first run created 15 private intake rows; a repeat returned the same 15 IDs, reported 15 existing rows, and created no duplicate submission audit events. Relevance was independently counted as 5 relevant, 5 irrelevant, and 5 pending. A read-only database readback confirmed 15 unique pending rows. This is synthetic hosted persistence evidence, not persistence of the owner's live listings. The existence-check projection defect found during the run was fixed and covered by a focused test. Fixture commercial evidence is insufficient for final scores; incomplete opportunities remain pending review.

Actual hosted qualification validation used isolated synthetic organizations and verified configuration persistence/version history, pending, approved (score 80), and rejected (score 42.5) outcomes; Admin evidence completion; same-request idempotency; version-conflict rejection; role, tenant, and invalid-token denial; audit/history reads; and a fresh-process history/configuration readback. Test organizations were deactivated and test Auth identities banned. Append-only synthetic audit/history remains isolated. The real Trident Techserv qualification-write flag remains off.

The owner separately reports one successful bounded live request through the existing ScraperAPI client to `https://www.truelancer.com/freelance-jobs`: HTTP/provider fetch passed, response length was 271,714 bytes, `__NEXT_DATA__` was present, and 15 projects were extracted. No database write, Gemini call, or automatic retry occurred. This result was not repeated in this batch. An earlier direct HTTP request returned 429; it used a different retrieval path and does not demonstrate ScraperAPI failure. The result proves only that single retrieval, not unrestricted platform authorization, durable access, or production-route retrieval. The hosted synthetic test validated the application route and actual Supabase persistence with injected synthetic listing content, without provider calls. ScraperAPI support ticket #52479528542 has been answered with provider guidance; target-platform permission remains unconfirmed, so production discovery/UI and scheduler remain disabled. Do not use the old global `send_projects_to_api` path, which filtered by keyword relevance and wrote to the legacy global projects endpoint. The approved Gemini provider is not a dependency for extraction or persistence; semantic/relevance analysis falls back to deterministic pending/relevance evaluation when unavailable.


Final Tasks 4–5 local verification (2026-12-10): backend C:\Python313\python.exe -m pytest -q passed 1,188 tests with 12 dependency/deprecation warnings. Frontend
pm test -- --watchAll=false --runInBand --silent passed 95 tests in 12 suites.
pm run build, backend compileall, pip check, and git diff --check passed. Playwright smoke-tested the built invitation-only sign-in shell at 390×844 and 1280×900: no horizontal overflow, registration controls absent, and zero console errors after the favicon fix. This was a static UI smoke, not an authenticated browser/API or hosted test. Production write gates and the remaining capability boundaries above remain unchanged.


## Gemini data-boundary implementation update (2026-12-10)

The authenticated assistant now handles supported organization data and approved Knowledge Base queries through tenant-scoped backend services and returns those results locally. Gemini generation requires server opt-in, explicit per-message confirmation, and a server-side deny filter; it receives only the current prompt. Previous turns, Knowledge Base excerpts, client/employee information, assignments, deals, proposals, pricing, negotiations, and other internal records are not passed to the provider. The provider adapter additionally limits external listing projections to classified public metadata, strips title/identity fields, redacts common identifiers/secrets, and drops unclassified or injection-like fields. The application currently passes no retrieved records into Gemini. Per-user generation is bounded to the configured per-minute limit per backend process; Google quota/rate limits also apply.

The full-page and floating assistants use the same consent and response component. A consent-required response explains that no prompt was sent and offers a per-message resubmission after confirmation. Local data queries work without Gemini activation and are labeled as local. `LLM_ALLOW_EXTERNAL_DATA` remains false in the integration configuration. The owner-provided synthetic live Gemini generation (2.02 seconds) remains prior evidence; no external Gemini or ScraperAPI request and no hosted write occurred in this implementation batch. Verification: backend regression 1,210 passed; frontend 103 passed in 13 suites; production build succeeded; Python compilation and dependency checks passed; focused chat/provider/ScraperAPI/platform tests 111 passed.


## Task 4/5 team workflow update (2026-12-11)

The team page and API now support organization-scoped membership listing, Admin-created manual invitations, invitation revocation, non-Admin role/status changes, and active Employee availability/workload/capacity. These operations reuse the audited RPCs already in the approved schema; no migration or hosted write was performed in this implementation pass. Invitation tokens are generated once, SHA-256 digests are stored, and acceptance uses a validated Supabase JWT subject plus the RPC's confirmed-email match. The UI shares a one-time fragment link manually and sends no email. The authenticated login flow can accept a matching invitation; team creation and team-to-member assignment remain gated because the schema has no approved write RPC for them. Account creation and email confirmation remain within Supabase Auth and are not implemented as an application email flow.

Focused local verification after this change: 84 backend tests passed (route security, invitation login/acceptance, membership scoping and workforce RPC contracts) and 4 frontend Team-page tests passed. These are local/mocked tests. The existing loopback API was not restarted during this pass; its hosted/authenticated browser and RPC behavior is therefore not verified against the updated code. Other Task 3–6 hosted results remain as previously documented. Truelancer automation remains gated pending target-platform permission; external AI data policy and scheduler restrictions are unchanged.
## Current integration checkpoint (2026-12-11)

The owner approved persistent session-level Gemini consent with these limits: one opt-in is stored locally under the authenticated organization/user scope and remains until the user withdraws it; each request still carries a consent flag that the server validates. Only the current eligible user prompt may be forwarded. Sensitive content is blocked, and internal records, private Knowledge Base content, and prior conversation history remain local. Consent does not override the server's provider setting or DLP policy. The same control and response component is used by the full-page and floating assistants.

The latest final local regression passed 1,229 backend tests and 114 frontend tests in 16 suites. Frontend production build, Python compilation, dependency consistency, and whitespace checks passed. There were 12 dependency/deprecation warnings. The test harness now blanks developer API/provider credentials before dotenv loading; the full tests made no provider or hosted requests. No secret values were changed.

The owner-run loopback API restart is still pending: the last read-only check found no listener on port 8015. Therefore the latest full-page/floating assistant behavior, team APIs, and hosted persistence have not been reverified in a fresh runtime. Truelancer automation remains gated pending target-platform permission; scheduler execution, external dispatch, production qualification writes, and unsupported team creation/member assignment remain disabled. Tasks 3–6 are not marked complete by this local test pass.

### Live local runtime checkpoint (2026-12-11)

After the owner's stop/restart, the updated FastAPI application was started on loopback port 8015 and the current React development server on loopback port 3012. Read-only OpenAPI inspection confirmed the current team invitation/workforce, invitation acceptance, and chat routes are registered. Unauthenticated POST `/chat` and GET `/teams/memberships` correctly returned HTTP 401. The unauthenticated sign-in shell had no horizontal overflow at 390 x 844; it displayed only the invitation-only sign-in action. Playwright currently has no authenticated account session, so full-page/floating assistant retrieval, Gemini generation, and hosted conversation persistence still await the owner signing in through the local UI. The two local loopback processes are temporary and do not enable the scheduler or Truelancer discovery.

The temporary API process was launched with `LLM_ALLOW_EXTERNAL_DATA=true`, `LLM_MAX_RETRIES=0`, and a two-request-per-minute bound; the root `.env` still has `LLM_ALLOW_EXTERNAL_DATA=false`. This permits only the previously approved, consented `user_prompt` class and still applies backend DLP. No external request has been made yet. The temporary process must be stopped after the authenticated browser verification; the production default remains opt-out.

### Final local regression checkpoint (2026-12-11)

The consent-required resubmission now reuses its original persisted user turn and replaces the user-facing consent response after successful generation. This avoids duplicate turns while keeping server consent and DLP checks on every request. The complete local suite passed: 1,231 backend tests; 114 frontend tests in 16 suites; production build, Python compilation, `pip check`, and `git diff --check` also passed. No provider call or hosted write occurred in this pass. Protected endpoints returned 401 without a signed-in session. Authenticated browser checks are still pending owner sign-in; the root `.env` remains unchanged and its external-processing setting remains opt-out. Target-platform authorization for automated Truelancer retrieval is still unconfirmed, so live automated discovery stays disabled.

## Authenticated assistant verification and final regression (2026-12-11)

The owner-provided loopback frontend at `127.0.0.1:3012` was authenticated during this verification. The full-page and floating assistants both loaded persisted history and displayed the readable `Test doc ? version 1` source. A frontend display sanitizer now replaces two known legacy answer templates with a concise, source-aware prompt; it does not alter stored history. Raw source UUIDs and technical processing notices were absent from both visible interfaces. A synthetic local-only follow-up was added to an existing hosted conversation under the previously approved test authorization. Gemini consent remained unchecked, so the follow-up was not sent externally.

The browser still calls the owner-run API process on `127.0.0.1:8000`, which predates the latest backend retrieval changes and returns the old excerpt-prefixed response. The current backend code now uses a plain-language response prefix and focused evidence extraction; focused tests pass, but the UI has not been verified against a fresh backend process. The separate port 8015 cannot be used from this frontend because exact-origin CORS is not configured for 3012. Runtime logs also show 503 responses for gated schedule and scraping-run endpoints and a refused development HMR WebSocket. These remain limitations; no security gate was removed.

Final verification after the assistant change: 1,232 backend tests passed; 116 frontend tests passed across 16 suites; frontend production build succeeded; Python compilation, `pip check`, and `git diff --check` passed. Twelve backend dependency/deprecation warnings remain. No live Gemini or ScraperAPI request, migration, scheduler activation, or production discovery occurred. Truelancer automated retrieval remains gated pending target-platform permission.
