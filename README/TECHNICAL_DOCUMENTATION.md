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

The isolated demo keeps synthetic data separate. In the main application, organization-scoped private intake review/linking and Admin-only qualification configuration/evaluation routes are implemented. The owner reports migrations 14 and 15 and their hosted postconditions complete; the local and Render launch configuration now enables the existing Admin write routes. No organization-specific Trident Techserv configuration was changed. The owner confirmed on 2026-12-18 that bounded public listing retrieval through ScraperAPI is authorized. Truelancer discovery still requires the approved provider, a server API key, the explicit server flag, an Admin identity, tenant-scoped persistence, and a configured page cap. That authorization does not approve publication, qualification, assignment, messaging, or unrestricted retrieval.

## Feature behavior

- **Discovery/platforms:** Truelancer requires SCRAPING_PROVIDER=scraperapi, SCRAPER_API_KEY, and the explicit TRUELANCER_AUTOMATED_DISCOVERY_ENABLED backend flag; direct HTTP defaults and fallbacks are rejected. ScraperAPI support ticket #52479528542 confirmed standard requests cost one credit, up to five concurrent requests are supported, JavaScript rendering and custom target headers are unnecessary, and support recommends a 60-second timeout. The owner confirmed on 2026-12-18 that bounded public listing retrieval through ScraperAPI is authorized. The authenticated Admin route is capped at TRUELANCER_DISCOVERY_MAX_PAGES (1-3; default 3), and persists every valid canonical listing to organization-private intake before technology, budget, or company-relevance filters. Unknown budgets do not match numeric ranges, and currencies are not converted. Invalid records/URLs are excluded, duplicate writes are idempotent, and provider/persistence failures are reported. Intake remains private, non-canonical, and non-assignable until Admin review; relevance, eligibility, and commercial qualification remain separate states. A prior owner-run request extracted 15 live listings in 35.78 seconds. This implementation pass used fixture/mocked provider responses only and made no live listing request or hosted write. The separate Himalayas contractor feed remains gated.
- **Source record fields:** title, description, budget/pricing type when available, posted/deadline dates, technologies, project type/category, source name and original URL. Client information is only collected when available and approved. Unknown budget is distinct from zero. `confidence_score` is classifier confidence, not commercial-fit score.
- **Supplied company profile:** source material describes Trident Techserv as a Pune software engineering company and lists SaaS/multitenant products, AI automation and vertical SaaS; it also describes Web3/blockchain services. This text is supplied project input, not independent verification. Claims such as project totals, countries served, speed, uptime, or compliance readiness must not be asserted as verified facts or guarantees; readiness is not certification. No standard price/minimum budget is established.
- **Qualification/scoring:** `backend/src/platforms/qualification.py` checks source URL, listing status/deadline, academic/hardware scope and configured target services before scoring. Service fit uses explicit deliverable/action evidence and is not set to 100 from keywords; classifier confidence is separate. Unknown verified company/client/market/commercial evidence remains null. Admin-only `POST /platforms/associations/{association_id}/qualification/evidence` accepts documented scores only for unknown criteria, derives reviewer identity from the verified request, and persists provenance in evaluation history through the existing atomic RPC. The owner reports migrations 14 and 15 installed and their hosted postconditions verified. `QUALIFICATION_ATOMIC_RPC_ENABLED` is enabled in the current local and Render launch configuration; organization-specific rules remain unchanged until an Admin saves them through the versioned UI.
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
| `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED` | Explicit authenticated Admin Truelancer route gate; defaults to false | Enabled in the private integration `.env` for the local integrated application; Render's deployed value was not inspected or changed | Backend only; owner authorized bounded public retrieval. Provider readiness, page cap, authentication, and tenant persistence remain required |
| `TRUELANCER_DISCOVERY_MAX_PAGES` | Server source limit, clamped to 1–3; default 3; invalid values fail closed to 1 | `3` in the private integration `.env` | Backend only; frontend page selector uses backend-reported limit |
| `HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED` | Explicit production gate for the one-shot authenticated Contractor-feed route | Missing in root `.env`; defaults to `false` | Keep disabled until hosted provider-to-persistence verification passes and the source is approved for the product's opportunity use case |
| `QUALIFICATION_ATOMIC_RPC_ENABLED` | Enables Admin config/evaluation/evidence writes after the reported hosted qualification migration postconditions | `true` in private local `.env` and Render launch blueprint; no configuration write was made | Backend only; the organization rubric remains unchanged |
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
| Truelancer / Himalayas | `backend/src/platforms/truelancer_adapter.py`, `backend/src/platforms/himalayas_adapter.py`, `backend/src/platforms/opportunity_repository.py`, `backend/src/platforms/router.py` | Truelancer: `SCRAPER_API_KEY`, `SCRAPING_PROVIDER=scraperapi`, `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED`, `TRUELANCER_DISCOVERY_MAX_PAGES`; Himalayas: separate gate | Owner-provided live evidence: one ScraperAPI request returned 271,714 bytes and the parser extracted 15 listings in 35.78 seconds without database writes or retries. The owner confirmed bounded public retrieval via ScraperAPI on 2026-12-18. An earlier direct HTTP request returned 429; that separate retrieval path did not indicate ScraperAPI failure. This pass did not repeat the live request or write live listings. Hosted synthetic route/persistence evidence remains separately labeled. Himalayas remains gated and is not counted as Truelancer discovery. |
| LLM / embeddings | Gemini adapter in `backend/src/chat/provider.py`; trusted local retrieval in `backend/src/chat/application_retriever.py` | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, configurable `LLM_MODEL`; `LLM_ALLOW_EXTERNAL_DATA=false` by default | Owner previously verified one synthetic Gemini generation. Current service requires per-message confirmation and DLP, sends only the current prompt, and excludes all history, Knowledge Base, personal, internal, pricing and deal data. Mocked tests validate this envelope; the current data-forwarding opt-in remains false. |
| Email and platform messaging | Mock/manual communication capabilities in Business Operations | No production email or messaging credential contract found | No real dispatch adapter or credential was found in the inspected modules. No messages were sent. |
| Scheduling | `backend/src/scheduler.py`, `backend/src/agent/automation.py` | `SCHEDULER_ENABLED`, `AGENT_AUTOMATION_WORKER_ENABLED`, `AGENT_ACTION_PERSISTENCE_ENABLED`, `AGENT_WORKFLOW_PERSISTENCE_ENABLED`; legacy scheduler additionally needs source ID/start URL | Current Render configuration keeps scheduler and agent worker off. Discovery schedule definitions are stored disabled. Migrations 17–25 are local candidates, not hosted activation evidence; Render free web services spin down after 15 minutes idle, while background workers and cron jobs are not available on free compute. Do not enable unattended work until hosted schema, worker recovery, organization policies, hosting plan, and runtime integration are verified; no paid plan was selected. |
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

The following remain intentionally unavailable: unsupported team mutations without an approved hosted write contract; platform outcomes and conversion/performance metrics while the event ledger is absent; qualification writes while their dedicated feature gate is off; external communication delivery without a delivery provider; and unattended scheduling while worker schema/runtime gates are off. Bounded Truelancer retrieval through ScraperAPI is owner-authorized and independently controlled by backend provider configuration and the explicit server flag. UI state or saved configuration does not activate background execution. Direct website fallback, demo data in production, and legacy global exports are not permitted. Local component tests, mocked API responses, and a build do not establish hosted activation or production readiness.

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

Actual hosted qualification validation used isolated synthetic organizations and verified configuration persistence/version history, pending, approved (score 80), and rejected (score 42.5) outcomes; Admin evidence completion; same-request idempotency; version-conflict rejection; role, tenant, and invalid-token denial; audit/history reads; and a fresh-process history/configuration readback. Test organizations were deactivated and test Auth identities banned. Append-only synthetic audit/history remains isolated. The qualification-write gate is enabled in local and launch-template configuration following the reported hosted migration 14/15 postconditions. No real Trident Techserv qualification configuration was changed; organization-level activation remains an Admin decision.

The owner separately reports one successful bounded live request through the existing ScraperAPI client to `https://www.truelancer.com/freelance-jobs`: HTTP/provider fetch passed, response length was 271,714 bytes, `__NEXT_DATA__` was present, and 15 projects were extracted. No database write, Gemini call, or automatic retry occurred. This result was not repeated in this batch. An earlier direct HTTP request returned 429; it used a different retrieval path and does not demonstrate ScraperAPI failure. The owner separately confirmed bounded public listing retrieval permission on 2026-12-18; the successful request itself demonstrates one retrieval only, not durable access or production-route persistence. The hosted synthetic test validated the application route and actual Supabase persistence with injected synthetic listing content, without provider calls. ScraperAPI support ticket #52479528542 has been answered with provider-side technical guidance; marketplace permission is the owner's separate 2026-12-18 confirmation. The local Admin route is enabled when provider, persistence and server readiness pass; deployed status is unverified. Scheduled execution remains disabled. Do not use the old global `send_projects_to_api` path, which filtered by keyword relevance and wrote to the legacy global projects endpoint. The approved Gemini provider is not a dependency for extraction or persistence; semantic/relevance analysis falls back to deterministic pending/relevance evaluation when unavailable.


Final Tasks 4–5 local verification (2026-12-10): backend C:\Python313\python.exe -m pytest -q passed 1,188 tests with 12 dependency/deprecation warnings. Frontend
pm test -- --watchAll=false --runInBand --silent passed 95 tests in 12 suites.
pm run build, backend compileall, pip check, and git diff --check passed. Playwright smoke-tested the built invitation-only sign-in shell at 390×844 and 1280×900: no horizontal overflow, registration controls absent, and zero console errors after the favicon fix. This was a static UI smoke, not an authenticated browser/API or hosted test. Production write gates and the remaining capability boundaries above remain unchanged.


## Gemini data-boundary implementation update (2026-12-10)

The authenticated assistant now handles supported organization data and approved Knowledge Base queries through tenant-scoped backend services and returns those results locally. Gemini generation requires server opt-in, explicit per-message confirmation, and a server-side deny filter; it receives only the current prompt. Previous turns, Knowledge Base excerpts, client/employee information, assignments, deals, proposals, pricing, negotiations, and other internal records are not passed to the provider. The provider adapter additionally limits external listing projections to classified public metadata, strips title/identity fields, redacts common identifiers/secrets, and drops unclassified or injection-like fields. The application currently passes no retrieved records into Gemini. Per-user generation is bounded to the configured per-minute limit per backend process; Google quota/rate limits also apply.

The full-page and floating assistants use the same consent and response component. A consent-required response explains that no prompt was sent and offers a per-message resubmission after confirmation. Local data queries work without Gemini activation and are labeled as local. `LLM_ALLOW_EXTERNAL_DATA` remains false in the integration configuration. The owner-provided synthetic live Gemini generation (2.02 seconds) remains prior evidence; no external Gemini or ScraperAPI request and no hosted write occurred in this implementation batch. Verification: backend regression 1,210 passed; frontend 103 passed in 13 suites; production build succeeded; Python compilation and dependency checks passed; focused chat/provider/ScraperAPI/platform tests 111 passed.


## Task 4/5 team workflow update (2026-12-11)

The team page and API now support organization-scoped membership listing, Admin-created manual invitations, invitation revocation, non-Admin role/status changes, and active Employee availability/workload/capacity. These operations reuse the audited RPCs already in the approved schema; no migration or hosted write was performed in this implementation pass. Invitation tokens are generated once, SHA-256 digests are stored, and acceptance uses a validated Supabase JWT subject plus the RPC's confirmed-email match. The UI shares a one-time fragment link manually and sends no email. The authenticated login flow can accept a matching invitation; team creation and team-to-member assignment remain gated because the schema has no approved write RPC for them. Account creation and email confirmation remain within Supabase Auth and are not implemented as an application email flow.

Focused local verification after this change: 84 backend tests passed (route security, invitation login/acceptance, membership scoping and workforce RPC contracts) and 4 frontend Team-page tests passed. These are local/mocked tests. The existing loopback API was not restarted during this pass; its hosted/authenticated browser and RPC behavior is therefore not verified against the updated code. Other Task 3–6 hosted results remain as previously documented. Truelancer retrieval is owner-authorized; the local integrated route is controlled by its server flag, provider configuration, Admin authentication, and persistence readiness; external AI data policy and scheduler restrictions are unchanged.
## Current integration checkpoint (2026-12-11)

The owner approved persistent session-level Gemini consent with these limits: one opt-in is stored locally under the authenticated organization/user scope and remains until the user withdraws it; each request still carries a consent flag that the server validates. Only the current eligible user prompt may be forwarded. Sensitive content is blocked, and internal records, private Knowledge Base content, and prior conversation history remain local. Consent does not override the server's provider setting or DLP policy. The same control and response component is used by the full-page and floating assistants.

The latest final local regression passed 1,229 backend tests and 114 frontend tests in 16 suites. Frontend production build, Python compilation, dependency consistency, and whitespace checks passed. There were 12 dependency/deprecation warnings. The test harness now blanks developer API/provider credentials before dotenv loading; the full tests made no provider or hosted requests. No secret values were changed.

The owner-run loopback API restart is still pending: the last read-only check found no listener on port 8015. Therefore the latest full-page/floating assistant behavior, team APIs, and hosted persistence have not been reverified in a fresh runtime. Truelancer retrieval is owner-authorized; local route readiness requires the server flag, ScraperAPI, Supabase persistence configuration, and authenticated Admin context. The qualification write route is enabled by launch configuration, but the organization rubric remains unchanged. Scheduler execution and external dispatch remain disabled; unsupported team-write operations remain unavailable. Tasks 3–6 are not marked complete by this local test pass.

### Live local runtime checkpoint (2026-12-11)

After the owner's stop/restart, the updated FastAPI application was started on loopback port 8015 and the current React development server on loopback port 3012. Read-only OpenAPI inspection confirmed the current team invitation/workforce, invitation acceptance, and chat routes are registered. Unauthenticated POST `/chat` and GET `/teams/memberships` correctly returned HTTP 401. The unauthenticated sign-in shell had no horizontal overflow at 390 x 844; it displayed only the invitation-only sign-in action. Playwright currently has no authenticated account session, so full-page/floating assistant retrieval, Gemini generation, and hosted conversation persistence still await the owner signing in through the local UI. The two local loopback processes are temporary and do not enable the scheduler or Truelancer discovery.

The temporary API process was launched with `LLM_ALLOW_EXTERNAL_DATA=true`, `LLM_MAX_RETRIES=0`, and a two-request-per-minute bound; the root `.env` still has `LLM_ALLOW_EXTERNAL_DATA=false`. This permits only the previously approved, consented `user_prompt` class and still applies backend DLP. No external request has been made yet. The temporary process must be stopped after the authenticated browser verification; the production default remains opt-out.

### Final local regression checkpoint (2026-12-11)

The owner later confirmed bounded Truelancer retrieval through ScraperAPI on 2026-12-18; the local server gate and Render deployment state are documented in the current activation update. This historical test result does not establish a current live discovery run.

## Authenticated assistant verification and final regression (2026-12-11)

The owner-provided loopback frontend at `127.0.0.1:3012` was authenticated during this verification. The full-page and floating assistants both loaded persisted history and displayed the readable `Test doc ? version 1` source. A frontend display sanitizer now replaces two known legacy answer templates with a concise, source-aware prompt; it does not alter stored history. Raw source UUIDs and technical processing notices were absent from both visible interfaces. A synthetic local-only follow-up was added to an existing hosted conversation under the previously approved test authorization. Gemini consent remained unchecked, so the follow-up was not sent externally.

The browser still calls the owner-run API process on `127.0.0.1:8000`, which predates the latest backend retrieval changes and returns the old excerpt-prefixed response. The current backend code now uses a plain-language response prefix and focused evidence extraction; focused tests pass, but the UI has not been verified against a fresh backend process. The separate port 8015 cannot be used from this frontend because exact-origin CORS is not configured for 3012. Runtime logs also show 503 responses for gated schedule and scraping-run endpoints and a refused development HMR WebSocket. These remain limitations; no security gate was removed.

Final verification after the assistant change: 1,232 backend tests passed; 116 frontend tests passed across 16 suites; frontend production build succeeded; Python compilation, `pip check`, and `git diff --check` passed. Twelve backend dependency/deprecation warnings remain. No live Gemini or ScraperAPI request, migration, scheduler activation, or production discovery occurred. Owner-authorized Truelancer retrieval is enabled in the local launch configuration; runtime readiness still requires ScraperAPI, Supabase persistence configuration and Admin authorization.
## Batch I activation and owner handover (2026-12-18)

Owner confirmation on 2026-12-18 authorizes bounded retrieval of public Truelancer listings through the existing ScraperAPI integration. This supersedes earlier roadmap text that said target-platform permission was pending. The existing adapter, parser, three-page maximum, canonical URL validation, sequential request delay, duplicate handling, private-intake-first repository, and no-direct-HTTP-fallback boundary are retained. The application capability response now reports the server gate, page cap, Admin requirement, provider readiness, and whether Supabase persistence configuration is present. It never returns credentials. A capability response proves configuration shape, not a successful hosted write.

The private integration `.env` is configured with `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED=true`, a maximum of three pages, `SCRAPING_PROVIDER=scraperapi`, and `QUALIFICATION_ATOMIC_RPC_ENABLED=true`. The Render blueprint contains those same gates. The real `.env` values were not printed. The currently deployed Render environment was not inspected or changed; no deployment, live Truelancer fetch, or hosted write occurred in this batch. The UI uses the authenticated backend capability response rather than a separate frontend flag. A successful discovery response must confirm the required counts; partial persistence is reported as an alert and the dashboard is refreshed.

The current automatic assignment service round-robins among employees who pass organization eligibility, availability, and workload-capacity checks, while preserving one owner and optional collaborators. The approved workforce schema stores availability and capacity but has no employee-skill field; skill-aware selection and skill editing are therefore not implemented. Completing that requirement needs a reviewed tenant-scoped schema/RPC and corresponding Admin UI/API integration. Admins can edit organization qualification criteria through the versioned qualification page. No Trident Techserv configuration was changed.

| Gate | Current local/launch state | Dependency and reason |
|---|---|---|
| `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED` | `true` | One-shot Admin route; still requires `SCRAPING_PROVIDER=scraperapi`, `SCRAPER_API_KEY`, Supabase URL/service-role client configuration, a valid Admin membership, and the approved private intake RPC. Limit `TRUELANCER_DISCOVERY_MAX_PAGES` is clamped to 1–3. |
| `QUALIFICATION_ATOMIC_RPC_ENABLED` | `true` | Admin rubric/evaluation/evidence routes use the existing versioned/atomic qualification RPCs; hosted migrations 14/15 and postconditions were reported verified. This flag does not create or enable the Trident Techserv rubric. |
| `SCHEDULER_ENABLED` | `false` | This is the legacy source/global scheduler. Supabase mode explicitly rejects it until a tenant-safe source/schedule runtime is supplied. Do not use it for Truelancer scheduling. |
| `AGENT_ACTION_PERSISTENCE_ENABLED`, `AGENT_WORKFLOW_PERSISTENCE_ENABLED`, `AGENT_AUTOMATION_WORKER_ENABLED`, `AGENT_AUTOMATION_EVENT_LEDGER_ENABLED` | `false`/unset | Durable schedules require hosted migrations 17–25, authenticated policy and worker-recovery verification. These migrations remain local candidates. |
| `PLATFORM_OUTCOME_LEDGER_ENABLED` | `false`/unset | Requires the organization-scoped outcome-ledger schema and hosted postconditions. Discovery intake itself does not depend on this optional reporting ledger. |
| `HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED` | `false` | Separate source and product-appropriateness gate; it is not the Truelancer freelance integration. |
| External communication delivery | unavailable | No production delivery adapter/account is configured. Drafting is not delivery. Account connection and external test-send require separate owner approval. |
| Gemini external processing | opt-in / prompt-only | Existing consent and server data-class controls remain. Private application data, KB and chat history are never forwarded. |

Local PowerShell launch (integrated API, loopback only):

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
$env:PYTHONPATH = 'backend'
& 'C:\Python313\python.exe' -m uvicorn backend.main:app --host 127.0.0.1 --port 8015
```

In a second PowerShell window, launch the integrated React frontend against that API (the configured local CORS origin is `http://localhost:3000`):

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration\frontend'
$env:REACT_APP_API_BASE_URL = 'http://127.0.0.1:8015'
Remove-Item Env:REACT_APP_DEMO_MODE -ErrorAction SilentlyContinue
$env:BROWSER = 'none'
npm start
```

This uses port 3000 so the browser origin matches the local CORS allowlist. The loopback-only synthetic demo remains a separate application mode and port.

The frontend uses the configured `REACT_APP_API_BASE_URL` for the integrated API. For a public HTTPS deployment, set `FRONTEND_ORIGINS` to the exact frontend origin, configure Supabase Auth allowed redirect URLs and invitation callback URLs to the HTTPS frontend, and keep all Supabase service-role/provider keys in backend-only environment variables. Required backend names include `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `AUTH_MODE`, `PERSISTENCE_MODE`, `FRONTEND_ORIGINS`, JWT/JWKS settings, `SCRAPING_PROVIDER`, `SCRAPER_API_KEY`, `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED`, and `TRUELANCER_DISCOVERY_MAX_PAGES`; Gemini variable names are documented above. Frontend builds may contain only the HTTPS API URL, never secrets.

The optional Resend adapter uses backend-only `OUTBOUND_EMAIL_PROVIDER`, `RESEND_API_KEY`, and `RESEND_FROM_EMAIL`. `EXTERNAL_EMAIL_DISPATCH_ENABLED` is an independent second gate and remains `false` in the sample and Render Blueprint. A Resend 2xx confirms provider acceptance, not inbox delivery. No application-triggered live email was sent in this implementation pass; do not enable delivery until sender-domain policy, recipient consent, provider credentials, suppression handling and owner approval are verified. Unsolicited messages to scraped contacts are not permitted.

### Multi-Admin and transactional email candidate (2026-12-20)

Migration candidate `20261220_37_multi_admin_email_delivery.sql` extends organization invitation roles to Admin, Employee and Viewer (Team Manager remains on its team-bound migration-34 RPC), adds invitation and recipient email status, stores per-member notification email opt-in, and replaces the membership-change RPC with organization-row serialization. The database rechecks that an active Admin remains after each role/status change; concurrent demotions and suspensions therefore cannot remove the last Admin. Promotion and invitation acceptance remain same-organization and audited. This candidate also permits `qualification_review` and `workflow_summary` notification categories; qualification review recipients must be active same-organization Admins and workflow summaries are restricted to the requestor. Direct preference-table access remains denied by RLS; service-role-only RPCs are the application boundary. Migration 37 has **not** been applied to hosted Supabase.

The shared Resend adapter remains the only email provider path. Retries are bounded to one or two attempts and reuse the same provider idempotency key; provider acceptance is not reported as inbox delivery. Invitation email includes the organization, role, seven-day expiry and the existing single-use app acceptance link. If mail is unavailable, the authenticated Admin receives a manual-copy link. Retrying rotates the stored token digest before sending, invalidating the previous link. Internal event emails require the recipient's own persisted opt-in, the internal notification gate, and the independent global outbound-dispatch gate. In-app notification persistence is not failed when supplementary email fails.

After migration review and separate database-owner authorization, the backend feature flags are:

| Variable | Use | Default / safe state |
|---|---|---|
| `MULTI_ADMIN_MANAGEMENT_ENABLED` | Admin invite, promotion and delivery-status schema/UI capability | `false` |
| `INVITATION_EMAIL_DELIVERY_ENABLED` | Invitation email dispatch | `false` |
| `INTERNAL_NOTIFICATION_EMAIL_ENABLED` | Opt-in internal event email | `false` |
| `EXTERNAL_EMAIL_DISPATCH_ENABLED` | Shared global external email dispatch gate | `false` |
| `OUTBOUND_EMAIL_PROVIDER` | Selects the existing adapter | `resend` only when approved/configured |
| `RESEND_API_KEY` | Resend credential, backend environment only | Secret; never place in frontend/build variables |
| `RESEND_FROM_EMAIL` | Sender on an authorized verified domain | Required only after sender-domain verification |
| `FRONTEND_PUBLIC_URL` | HTTPS base URL for secure invitation links (loopback HTTP is accepted only for local development) | Exact deployed frontend origin |
| `EMAIL_DELIVERY_TIMEOUT_SECONDS` | Provider timeout, bounded to 2–30 seconds | `12` |
| `EMAIL_DELIVERY_MAX_ATTEMPTS` | Bounded provider attempts, each using the same idempotency key | `2` (range 1–2) |

`TEAM_MANAGER_INVITATION_WORKFLOW_ENABLED` remains a separate gate for team-bound invitations. Do not enable it as a substitute for migration 34. Before any email feature activation, verify the sender domain in Resend, configure a sender address on that domain, verify suppression/opt-out procedures, set the exact HTTPS `FRONTEND_PUBLIC_URL`, and add the app callback to Supabase Auth's allowed redirect URLs. Invite acceptance still requires a confirmed Supabase Auth account whose email exactly matches the invitation. No service-role key or Resend key belongs in Render Static Site or browser variables.

Application endpoints added in this batch are `POST /teams/invitations/{id}/retry-email`, `GET /notifications/email-preference`, and `PUT /notifications/email-preference`. Existing `POST /teams/invitations`, `GET /teams/invitations`, and `PATCH /teams/memberships/{id}` now expose Admin options only when `MULTI_ADMIN_MANAGEMENT_ENABLED=true`. Invitation status `accepted` means Resend accepted the request; it does not certify recipient inbox delivery. When no mail provider is enabled, the invitation remains usable through the one-time manual link.

The migration was rehearsed only in a disposable local PostgreSQL 17 chain. The repeatable command is:

```powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
& '.\tests\database\run_task8_10_migration_rehearsal.ps1'
```

The local rehearsal covers Admin promotion and invitation acceptance, audit history, last-Admin denial and concurrent change serialization, scoped email delivery status, notification categories, preference/RLS boundaries and migration postconditions. `tests/database/multi_admin_email_delivery_postconditions.sql` is also the read-only hosted postcondition script; it must only be run after a separately approved migration execution.

Unattended schedules cannot be activated on the current Render Free setup: Free web services spin down after 15 minutes without inbound traffic, and Background Workers/Cron Jobs are unavailable on Free compute. An always-on worker-capable runtime is required; no paid plan has been selected. See [Render Free services](https://render.com/docs/free), [Background Workers](https://render.com/docs/background-workers), and [Cron Jobs](https://render.com/docs/cronjobs). Consolidated owner actions before activation: (1) review and approve hosted migrations 17-25 and run the documented pre/postcondition checks; (2) select an already-authorized worker-capable runtime or approve any cost; (3) configure deployed CORS, Supabase Auth redirects/invitation callbacks, and backend-only secrets; (4) configure and approve the real organization qualification and automation policies; (5) decide whether to add an employee-skill schema/API, since the current workforce schema has no skill field; and (6) separately authorize communication-account connection or an external test send. Do not deploy or change hosted flags as part of this local implementation.

Focused and final regression evidence for this update is recorded in the completion response. Fixture/mocked tests and the earlier owner-provided live ScraperAPI extraction are distinct; this update did not perform a new live retrieval or establish hosted route availability.

### Task 4 automatic initial qualification (2026-12-19)

The Truelancer discovery route now persists every valid normalized listing to the authenticated organization's private intake before applying request filters or qualification. It then evaluates each successfully persisted listing against the current organization rubric and verified evidence. Only listings that pass mandatory eligibility, match the requested filters, and have all three server gates enabled are promoted to the existing canonical association workflow and written through the initial-only qualification RPC. Ineligible, incomplete, filtered-out, and failed-write listings remain private and non-assignable. An incomplete evaluation may show an evidence-bounded score interval and a preliminary rank based on the known-evidence floor; this is not a qualification score or an approval. The existing initial-evaluation RPC preserves manual decisions, validates exact idempotent retries, and rejects reused keys with changed payloads or rubric versions.

`GET /platforms/intakes` computes a current-rubric screening view without writing a decision. Its `qualification_persistence_status=screened_not_persisted` marks any displayed pass/reject result as screening-only; those private records remain non-assignable. A persisted approved association is surfaced through the Qualified Leads/project APIs. The Admin page labels non-persisted scores as screening-only and distinguishes unknown evidence from a saved result.

Automatic initial promotion requires `TRUELANCER_AUTOMATED_DISCOVERY_ENABLED`, `INTAKE_PROMOTION_ENABLED`, `QUALIFICATION_ATOMIC_RPC_ENABLED`, and `AUTOMATIC_INITIAL_QUALIFICATION_ENABLED`, the ScraperAPI provider configuration, authenticated active Admin context, Supabase persistence/RPC availability, and an enabled valid organization rubric. `.env.example` and the Render Blueprint leave the new promotion/initial-qualification gates false. They were not changed in the private `.env`, hosted configuration, or Trident Techserv data during this pass. The owner reports organization rubric version 2 enabled; that hosted state was not reread here. The current candidate migration 27 remains unapplied to hosted Supabase.

Local validation used the complete disposable loopback PostgreSQL 17 chain through migration 27. `tests/database/qualification_initial_workflow.sql` and `run_qualification_initial_concurrency.py` exercised approved and pending evaluation, manual-result preservation, exact retry, changed actor/config/score conflicts, stale-version and invalid-payload rollback, role/tenant/inactive-Admin denial, restricted execution privileges, concurrency, audit-history uniqueness, and persistence after PostgreSQL restart. The current migration 27 SHA-256 is `954660E0D153DCBA8319340F73A5455BB0DB3A55FF861CC41BB3633E82324DFE`. This is local rehearsal evidence only; no hosted migration or write was performed.

Hosted activation checklist (owner execution after review):

1. Verify this exact file hash with `Get-FileHash .\migrations\20261219_27_automatic_initial_qualification.sql -Algorithm SHA256`; stop if it differs from the reviewed value above.
2. Create or identify a current Supabase backup and verify that its restore procedure and recovery point are usable before any schema change. Backup existence/restorability was not verified during this local-only pass.
3. Read the hosted migration ledger and confirm migration 26 is present at the approved checksum; run read-only schema/function preflight. Do not apply if the existing chain or expected function ownership differs.
4. Apply only migration 27, transactionally, through the approved database-owner procedure. Do not rerun or edit migrations 14–26.
5. Run `tests/database/qualification_initial_migration27_postconditions.sql` read-only. It checks function existence, `SECURITY DEFINER`, fixed `search_path`, service-role-only execution and dependency on the atomic evaluation RPC. Resolve every mismatch before activation.
6. Keep both new gates false until postconditions pass and the approved organization rubric is confirmed. Then an authorized operator may set `INTAKE_PROMOTION_ENABLED=true` and `AUTOMATIC_INITIAL_QUALIFICATION_ENABLED=true` alongside the existing discovery and atomic-RPC gates, restart the backend, and verify capability/readiness plus one bounded synthetic-organization run. Never enable this against the real organization as part of this local rehearsal.
7. For immediate rollback of behavior, disable the two new gates and stop discovery. Preserve database audit rows. Do not drop the function or reverse qualification history as an ad-hoc rollback; use the verified backup/recovery process if data recovery is required.

Manual Trident Techserv UI verification after owner activation: sign in as an active Admin; confirm the organization qualification configuration is enabled at the reviewed version; open Discovery and initiate one bounded run with a currency-qualified minimum budget and optional technology; verify the response's extracted/persisted/screened/promoted/write counts and warning state; open Private Discovery Intake and confirm incomplete or ineligible rows show missing evidence and screening-only text and remain non-assignable; open Qualified Leads and verify only actually saved approved results appear with their score and priority; repeat the same run to confirm idempotent intake and no duplicate qualification-history row. Also verify Viewer discovery denial and that unknown-budget records are not falsely counted as matching numeric filters. No new live Truelancer request or hosted validation was performed in this pass.

### Task 5.7-5.15 assistant query and retrieval update (2026-12-19)

The shared chat service now uses one typed query plan for requested fields/subquestions, named entities and types, local source targets, previous-reference and clarification needs, comparisons, filters, sort direction, and result limits. Application retrieval filters authorized organization records before sorting or limiting; counts use the full filtered set. Budget filtering preserves currency and unknown-value semantics. Assignment filters require verified assignment state and fail closed when it is unavailable; employee workload requests sort only the authorized roster data. Exact prior source IDs are revalidated by the retriever before follow-up answers use them. Knowledge Base answers use active approved versions and hydrate readable source titles/version references. When an entity is found but a field is absent, the answer says that field is not recorded; when no matching entity source is found, it says it cannot verify the requested information. Neither private lookup is sent to Gemini.

The query planner and answer formatter are deterministic; they are not a local language model. Gemini remains limited to the existing eligible prompt-generation path and is not used to plan private business queries. The full-page and floating interfaces share `AssistantConversation`, so both send through the same `/chat` contract. Automated API tests use synthetic trusted contexts and isolated repositories; they do not modify hosted project or Knowledge Base records and do not make provider calls.

Final Task 5 regression: backend 1,493 passed with 12 existing dependency/deprecation warnings; frontend 157 passed across 19 suites; production build succeeded; Python compilation, `pip check`, and `git diff --check` passed. Frontend negative-response tests print expected error diagnostics and existing React `act(...)` notices but exit successfully.

The local backend currently running on port 8000 predates these source edits, so it must be restarted before manual browser acceptance. A no-token request to `/chat` returned 401, confirming that the route remains behind authentication. Playwright reached the frontend on port 3012 but its browser context was signed out with an expired session; latest-code authenticated browser verification therefore remains pending. Restart with `Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'; & 'C:\Python313\python.exe' -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`, then sign in and follow the report's Task 5 manual questions.

### Task 5 query routing and commercial-read correction (2026-12-19)

The latest correction moves structured query planning ahead of escalation detection. Read-only retrieval of recorded commercial attributes is allowed through the authorized local retriever; language that requests a new commitment, quote, approval, negotiation, or term change still escalates. The regression covers a contextual request for budget, technologies, qualification status, and deadline together: it returns the saved values and explicitly says when a deadline is not recorded. A separate request to commit to a higher budget and new deadline still escalates.

The assistant preserves a registered read-only action plan for simple opportunity-list requests, while complex filters and comparisons use the structured retriever. Deal-pipeline retrieval and broader business-pipeline analytics are distinguished. Aggregate analytics are returned as a scoped summary rather than as an arbitrary project record. These paths remain local; no Gemini calls, hosted writes, or external effects are needed for the read-only retrieval tests. The final complete backend suite after the routing fixes passed 1,495 tests with 12 existing dependency/deprecation warnings. The frontend suite passed 157 tests across 19 suites, and the production build succeeded (152.07 kB gzipped main JavaScript; 10.47 kB CSS). Python compilation and `pip check` passed. `git diff --check` passed with only existing LF-to-CRLF informational warnings.

### Assistant request reliability correction (2026-12-19)

The local response persistence closure had been recursively calling itself rather than `ChatService._persist_local_response`. This produced `RecursionError` on locally answered application/Knowledge Base questions, including summaries over empty datasets; the API then returned a generic service failure. The helper now persists the assistant message exactly once. A backend timeout is distinguished as HTTP 504, chained timeout causes are recognized, and returned details are sanitized. Deterministic request IDs let an identical retry continue the original conversation without a second user turn; changing the payload while reusing the key returns HTTP 409. The shared assistant UI preserves the draft, retry key, and single optimistic message after a failed request.

The same correction narrows context reuse to sourced follow-ups, keeps short factual field follow-ups such as “Deadline?” tied to the previous authorized record, avoids narrowing organization-wide prioritization from an earlier record, and prevents empty application counts from reviving old Knowledge Base sources. Discovery summaries recognize `summarise`/`summarize` and date filtering uses the organization timezone. Employee workload keeps missing values unknown, and an empty approved-unassigned set does not require assignment service data.

The frontend comparison-table Markdown renderer is pending; current Markdown support does not yet convert pipe-delimited comparison text into an accessible table. The updated code is not loaded by the already-running port-8000 backend process; the available Playwright browser is signed out. Authenticated browser verification therefore requires a backend restart and owner sign-in. No hosted writes, Gemini/ScraperAPI requests, messages, migrations, or worker activation occurred during this correction.

### Coordinated Tasks 5–7 implementation update (2026-12-19)

The assistant now has an optional Gemini function-calling planner adapter on the existing provider, not a second chatbot. When the existing server-side prompt-processing gate and user consent allow a call, Gemini receives only the current prompt and bounded code-owned action descriptions. It may propose registered action IDs; the backend validates arguments, tenant/role context, policy, approval and operational gates before anything can execute. Private application data, Knowledge Base text, past conversation turns, tool results, credentials and actor/organization identifiers remain local. The business-data reasoning mode remains unavailable until company data-owner/privacy review explicitly approves its data classes and provider treatment. No Gemini request was made for this update. The Gemini REST `generateContent` tool declaration follows Google's documented function-calling format with the existing `gemini-3.5-flash-lite` model; see [official function-calling documentation](https://ai.google.dev/gemini-api/docs/function-calling) and [model list](https://ai.google.dev/gemini-api/docs/models).

Candidate migrations 29 and 30 are local only and follow 28. Migration 29 adds a service-role-only, RLS-protected provider-request ledger, with a maximum of three discovery pages, a bounded page-times-retry reservation, per-organization daily budgets, idempotency, and row-serialized concurrent reservations. Migration 30 corrects an existing automation run-limit defect: previously, an organization-wide daily run count was also compared to each individual job's limit. The corrected enqueue and claim RPCs compare organization counts to the organization budget and that job's count to its job budget. The same migration consumes a due one-time schedule and disables the job atomically with creating one durable run; the exact already-created run can still be claimed/retried, while later polls cannot create another run. Both migrations passed a full disposable PostgreSQL 17 chain rehearsal through migration 30, including concurrency, rollback, privilege/tenant checks, completion and restart persistence.

| Order | Local candidate migration | SHA-256 |
|---:|---|---|
| 28 | `20261219_28_agent_routine_automatic_execution.sql` | `22B4E6EEC3CC261A0A1B6F63859156D79E8BD02C20C49EA573CE3D4BFA5D2FAC` |
| 29 | `20261219_29_agent_automation_provider_budget.sql` | `E2558AA4E05E9CEAFED78CC78A77C29A476F7D95BEE72E0A1C3BEDBEC015C823` |
| 30 | `20261219_30_agent_one_time_schedule_consumption.sql` | `DF2D51718602ED72450F14362953957567265D9CA0753CA6BB52C5FEC70D7ECA` |

The reproducible rehearsal is `& '.\tests\database\run_agent_batch_b_rehearsal.ps1' -Port 18849` from the integration workspace, using PostgreSQL 17 and `C:\Python313\python.exe`. It uses a fresh loopback disposable database and synthetic data. The successful run reported `MIGRATION_17_REHEARSAL=PASS` through `MIGRATION_30_REHEARSAL=PASS`, plus provider-budget atomic race, one-time schedule consume-once, and database restart persistence. No hosted Supabase connection or mutation occurred. The owner previously reported hosted migrations 17–27 applied; this was not independently read. Migrations 28–30 still need separate review, hosted preflight and explicit owner approval.

All persistent worker gates remain false in the launch example and must remain false in production pending activation review: `AGENT_ACTION_PERSISTENCE_ENABLED`, `AGENT_WORKFLOW_PERSISTENCE_ENABLED`, `AGENT_AUTOMATION_WORKER_ENABLED`, `AGENT_AUTOMATION_EVENT_LEDGER_ENABLED`, `AGENT_PROVIDER_BUDGET_LEDGER_ENABLED`, and `SCHEDULER_ENABLED`. `GEMINI_ACTION_PLANNING_ENABLED` only enables a planner code path; it does not override `LLM_ALLOW_EXTERNAL_DATA` or user consent. Candidate migrations and unit tests do not constitute integrated Python worker, live-provider or authenticated-browser acceptance. No Supabase-compatible PostgREST runtime or signed-in Playwright session was used in this update.

Operational hosting prerequisite: a persistent unattended worker needs an always-running worker-capable service and durable database access; closing the browser is fine, stopping or sleeping the backend worker is not. Render's current documentation lists background workers and cron jobs as service types without free compute, while free web services can spin down when idle and Render does not recommend free instances for production. Therefore an always-on worker is not verified as zero-cost on the existing Render setup. No paid plan has been selected or enabled. Confirm current account plan, cost and restart/recovery behavior before activation: [Render Background Workers](https://render.com/docs/background-workers), [Render Free services](https://render.com/docs/free).

#### Gemini function-calling correction (2026-12-19)

An actual zero-retry synthetic planner request exposed a provider-contract defect: Gemini returned HTTP 400 `INVALID_ARGUMENT` because `allowedFunctionNames` was supplied together with `functionCallingConfig.mode=AUTO`. The adapter now sends `AUTO` without `allowedFunctionNames`; it declares only the ScrapeScout proposal function and enforces step/argument limits through strict local models and registered action input schemas. A single bounded live request after the fix returned a typed proposal for `opportunities.search`. The request contained only a non-sensitive current synthetic prompt and code-owned action metadata; it did not contain application/Knowledge Base results, previous turns, user or organization identifiers, or tool results. Focused regression passed 161 tests with two existing dependency/deprecation warnings. No tool handler was executed by that provider-level check, and the authenticated UI has not yet been retested against a backend process started after this correction.

This fix does not change the prompt-only privacy boundary or activate business-data processing. It also does not complete Tasks 6/7: candidate migrations 28-30 remain hosted-unapplied; worker, event-ledger, provider-budget and scheduler gates remain off; and there is no verified integrated worker runtime or always-on hosting decision. The previously recorded 1,517 backend / 159 frontend results predate this correction; see the latest final regression entry before relying on counts.


#### Authenticated assistant negative-context routing correction (2026-12-19)

An authenticated UI check showed that a general synthetic explanation request containing an explicit “do not use company or project data” constraint was treated as an opportunity query and returned an unrelated local record. Root cause: the query/entity parser treated a negated domain mention as a positive entity, and the model tool proposal lacked a final backend guard for that explicit data-use restriction. Local intent/entity parsing now removes explicit exclusion clauses before retrieval planning, and the agent runtime denies both local actions and model-proposed application lookups when the current message forbids application-data use. Gemini’s planning instructions now say that general explanations and domain words in negative constraints do not request records. Tests assert no entity/application intent, no local retriever call, and rejection of an unsafe model proposal.

Latest regression after this correction: `C:\Python313\python.exe -m pytest -q` — 1,525 passed, 12 existing warnings; focused provider/agent/local-intelligence/chat subset — 188 passed; frontend — 159 passed in 19 suites; production build — passed (152.95 kB gzipped main JS, 10.47 kB CSS); Python compilation, `pip check`, and `git diff --check` — passed. The backend process currently running on port 8000 started before the last parser/runtime edits. The authenticated browser session expired, so the corrected full-page/floating flow still needs a restart and sign-in. One test conversation was persisted with the earlier misrouted response; there is no supported conversation-delete route in the current chat API, so it was left intact rather than removed through direct database access. No business opportunity was modified; the retrieved record and conversation history were not forwarded to Gemini.

#### Authenticated Gemini generation and assistant sync (2026-12-19)

After the owner restarted Uvicorn with the final source, the authenticated full-page assistant and floating chatbot each completed one non-sensitive synthetic Gemini generation. Both `/chat` requests returned HTTP 200, `generation_status=generated`, `agent_plan.planner=gemini`, no source references, and no execution result. The generic prompt containing an explicit prohibition on using company/project data returned a general explanation without retrieving opportunity records. The messages persisted in the authenticated conversation and remained visible in both interfaces after a page refresh; the floating assistant hydrated the same conversation after its history/detail requests completed. The persistent consent checkbox was checked for the test account; only user prompts were eligible for external processing. No private record, Knowledge Base excerpt, prior chat history, user ID, or organization ID was forwarded to Gemini by the planner/generation adapters. No business data was written or edited. One earlier diagnostic conversation with an incorrect local lookup response remains in chat history; the API has no supported conversation-delete route, and it was not removed directly from the database.

### Assistant module coverage and conversation management (2026-12-20)

The current module-to-action inventory is maintained in [AI_ASSISTANT_MODULE_COVERAGE.md](AI_ASSISTANT_MODULE_COVERAGE.md). It maps all 16 requested application areas to service-backed action IDs, examples, authorization/approval boundaries, local test references, and unavailable dependencies. The registry has 84 typed IDs; availability is built per authenticated request and is not inferred from the catalog alone. Assistant `automation.enable` now calls the versioned organization/job state service only behind its Admin approval and scheduler gate. `automation.run` selects exactly one enabled job and uses the existing `enqueue_manual_agent_automation_job` RPC; the assistant reports only a confirmed queued run, never worker completion. Both also require the relevant worker/persistence gates. Team membership/role/invitation/skill-profile editing remains in the authenticated team UI/API; platform outcome comparisons depend on the optional outcome ledger; the assistant reports organization provider-budget configuration, not ScraperAPI account-credit balance.

Conversation title, rename and delete persistence has candidate migration [20261220_36_assistant_conversation_management.sql](../migrations/20261220_36_assistant_conversation_management.sql), SHA-256 `5E5BB217F845A8364DBD5C5E9610D1956156D6689DF9BE2A7220611DF36076D3`. Its first-message title, owner-only rename/delete, cross-member/tenant denial, independent action-history retention and grants were rehearsed through the complete disposable PostgreSQL chain in `tests/database/run_assistant_policy_rehearsal.ps1`. It has not been applied to hosted Supabase, so permanent hosted conversation deletion remains unavailable until a reviewed owner-approved migration activation.

The authenticated browser verified the latest hot-reloaded assistant layout at 1280×900, 390×844 and full-screen desktop: document dimensions stayed within the viewport, the conversation log scrolled independently, the composer stayed in view, and the floating launcher was absent on the full-page assistant. The owner then restarted the backend at 11:59 IST, after the current router and agent-registry edits; after a page reload the authenticated shell and initial organization-scoped reads returned HTTP 200. No action execution, business mutation, or new Gemini request was made in this browser pass. The running process now loads the local backend changes; hosted migration 36 is still not active.

Final local regression after the module-coverage and assistant-layout fixes: `C:\Python313\python.exe -m pytest -q` — 1,593 passed, 12 dependency/deprecation warnings; frontend — 199 passed in 20 suites; production build — passed without ESLint warnings; Python compilation and `pip check` — passed; OpenAPI — 164 paths, 200 HTTP operations, zero duplicate operation IDs. The frontend production bundle secret scan and `git diff --check` passed after the final documentation updates. The complete disposable PostgreSQL 17 rehearsal through migration 36 had passed earlier in this batch; no hosted migration was run.

This confirms Task 5's live generation path for these synthetic prompts, not broad conversational or business-data reasoning. Task 6 and Task 7 are still not complete: the assistant action/history panel reports unavailable, durable action/workflow gates and the scheduler remain disabled, candidate migrations 28-30 remain hosted-unapplied, and no integrated Python worker was verified against a Supabase-compatible persistent runtime. Hosted migration/policy approvals and an always-running worker host remain prerequisites.

### Reviewed email draft dispatch and follow-up state (2026-12-24)

The Communications workspace now reads `GET /communications/delivery-status` from the authenticated, organization-bound runtime. The response contains only safe provider/gate and organization capability booleans plus a user-facing status; it never includes credentials. `POST /communications/outreach/{opportunity_id}` accepts `draft_only=true`, stores an email-channel draft and returns without invoking a delivery adapter. The Assistant's outreach preparation uses the same draft-only path.

An explicit reviewed send uses `POST /communications/conversations/{conversation_id}/drafts/{message_id}/dispatch`. The route requires an Admin, an explicit confirmation, a saved unsent email draft, verified contact email, non-opted-out contact, enabled server/provider configuration, an allowed email channel, and no applicable pause. Existing organization automatic mode is not required for this single confirmed Admin operation. A stable per-draft provider idempotency key prevents retries from sending twice. The service stores a distinct outbound result linked to the source draft and moves the conversation into confirmed outbound state, making eligible follow-up creation possible. Provider `sent` means accepted, not inbox-delivered. The API does not send unless an actual configured adapter and server gate are both present. Automated tests use only a synthetic adapter; no real email was sent.

The Communications page now lets an authorized user select the opportunity contact and active introduction template, preview the selected version, review/edit subject and body, save a draft, and—when the readiness response permits—ask an Admin to confirm dispatch. A failed/unknown readiness check disables dispatch and preserves draft preparation. The request idempotency key is retained for retries of a draft save; dispatch is bound by the backend to the selected saved draft. The feature remains disabled in the sample and Render Blueprint until the independent email, database, privacy, sender-domain and provider checks are approved.

The backend test harness now isolates workforce, team invitation and all email delivery feature flags and blanks Resend settings before application import. This prevents a developer `.env` value from making tests depend on enabled local gates or making accidental real provider calls. Migration 37 remains only a candidate; this change adds no SQL, does not inspect or mutate hosted data, and does not change `.env`.

### Qualification and communication integration correction (2026-12-25)

The communications page's authenticated email-readiness and reviewed-draft-dispatch requests were registered in FastAPI but were intercepted by `ProductionAuthMiddleware` because their exact paths were absent from `_VALIDATED_BUSINESS_ROUTES`. The middleware now admits only `GET /communications/delivery-status` and `POST /communications/conversations/{conversation_id}/drafts/{draft_message_id}/dispatch`; the latter is Admin-only at middleware and route-dependency levels. The broader Communications namespace and unreviewed paths remain blocked. The running local backend on port 8000 returned 503 for both requests before restart, confirming it still has the previous middleware loaded; restart it before interactive verification.

The persistent Qualified Leads page now exposes a sequential, bounded “Evaluate pending” operation backed by the existing per-association qualification endpoint. It evaluates the loaded pending set, reports only response-confirmed persisted outcomes, and reuses each association's idempotency key when retrying an uncertain request in the current page session. It does not alter the qualification rubric or approve incomplete evidence. The rubric layout no longer uses the generic flex record-row class; criteria, weights, summaries, and actions use responsive layouts.

Contextual “Ask AI” actions in qualification and assignment records, and “Continue with AI” in supported business modules, open the existing full-page assistant with a reviewable prompt. They do not execute on navigation. Sending the prompt uses the normal authenticated assistant, action policy, approval, and persistence paths.

The integrated frontend launcher now defaults to loopback port 3012 while preserving an explicit `SCRAPESCOUT_FRONTEND_PORT` or `PORT` override. The API target remains the backend origin resolved from `SCRAPESCOUT_API_BASE_URL`, then the loopback default `http://127.0.0.1:8000`. No `.env`, credential, provider gate, hosted record, or migration was changed. Production email delivery and unattended workers remain disabled pending their independent owner/provider/schema activation requirements.

Focused verification for this correction: 44 backend route-security and communication tests passed; 37 frontend qualification, assignment, business-module, and API-configuration tests passed. The loaded local backend still returned 503 for the two repaired routes until restarted. No authenticated browser operation, external provider call, email dispatch, or hosted database write was performed.

### Email notification preference route correction (2026-12-25)

The email preference GET/PUT routes were present in the notification router but omitted from `ProductionAuthMiddleware`'s exact validated route registry. Since notifications outside that registry are rejected before endpoint dependencies run, a valid hosted preference RPC was unreachable and the frontend showed stale migration language. The two exact routes now pass the middleware after authentication; their route dependency resolves the active membership and the context-bound repository supplies only that user's organization/user IDs to `get_own_organization_email_preference` and `set_own_organization_email_preference`. All authenticated roles may manage their own notification preference; no body field can select another user or tenant. The Resend service still requires its feature-specific gate, `EXTERNAL_EMAIL_DISPATCH_ENABLED`, explicit Resend provider configuration, valid backend-only credentials, a valid sender, and public frontend URL. This correction does not enable delivery or perform a provider request. Migration 37 and Supabase permissions were not changed.
