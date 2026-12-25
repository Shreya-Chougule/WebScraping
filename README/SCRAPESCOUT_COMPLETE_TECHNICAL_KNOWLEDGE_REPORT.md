# ScrapeScout â€” Complete Technical Knowledge Transfer Report

**Audit snapshot:** 24 December 2026
**Repository:** Shreya-Chougule/WebScraping
**Audited checkout:** C:\Users\Admin\Desktop\WebScraping-security-integration
**Branch / HEAD:** integration/security-reconciliation / 89aa6606342cacb5fce664f28e7bf0b53970896d
**Scope:** read-only source, documentation, migrations, tests and deployment-configuration review, plus unauthenticated read-only HTTP checks of public deployment roots and backend OpenAPI. This report is the only project file created by this audit. No credentials were read, no hosted database was queried, no migration was run, and no application code was changed.

## Evidence labels

- **Local implementation:** present in this checkout.
- **Locally tested:** named automated tests or build ran locally; this does not establish hosted behavior.
- **Owner-reported hosted result:** previously reported by the owner; not independently checked against Supabase here.
- **Observed deployment:** verified here with an unauthenticated read-only HTTP request.
- **Gated:** code exists, but a route allowlist, feature setting, schema, authorization or provider dependency blocks operation.
- **Proposed/unverified:** SQL or design exists in the repository, but application to hosted Supabase is not established.

Source and tests are primary evidence for current local behavior. Several older roadmap and technical-documentation sections are historical and conflict with newer source/configuration. A migration filename is never treated as proof that it ran.

## 1. Project introduction

### Name, background and problem

ScrapeScout is an opportunity-discovery and business-development application sponsored by Trident Techserv, described in the project brief as a Pune software engineering company. It began as a tool to retrieve, normalize, classify and display public freelance software-project listings. Its intended scope expanded into organization-scoped opportunity review, qualification, employee assignment, communications, follow-ups, deals, proposals and negotiation.

The underlying problem is that project discovery and business development are distributed across marketplace pages, spreadsheets and separate communication/CRM tools. ScrapeScout aims to reduce repeated data entry and preserve links between listing, evaluation, owner and later business activity. The repository contains no measured time-savings or revenue study, competitive benchmark, or independent validation of company performance claims; benefits are goals, not measured results.

### Objectives, scope and users

The project objectives are to:

1. Retrieve permitted public listings through bounded provider calls.
2. Normalize, validate and deduplicate them while retaining source attribution.
3. Persist valid discoveries privately to an organization before company-specific filtering.
4. Evaluate eligibility and commercial evidence without inventing missing facts.
5. Make authorized ownership and business-development work auditable.
6. Ground the assistant in authorized application records and approved Knowledge Base versions.
7. Keep human review for external messages, pricing, scope, deadlines and contractual decisions.

The main UI has Dashboard, Projects, AI Assistant, Exports, Notifications and Settings. Submodules are nested in Projects and Settings. Intended roles are Admin, Team Manager, Employee and Viewer. Organization, actor and role are derived from verified authentication and active membership, not trusted from request parameters.

### Use cases and alternatives

Users can review source capability, initiate bounded discovery, review private intake, evaluate opportunities, assign an eligible employee, draft communication, record a reply, manage a follow-up, and track a deal/proposal. Some routes and all unattended worker operations remain gated.

No evidence-backed competitive-analysis document was found. Relevant conceptual alternatives are manual spreadsheets, separate marketplace searches and generic CRM tools. These can support portions of the workflow but require manual transfer. This is a functional comparison, not a market study. ScrapeScoutâ€™s main architectural distinction is private-intake-first discovery: a valid listing is not lost merely because current company services do not match, and relevance, eligibility and commercial qualification are separate decisions.

### Team

README/TEAM_CONTRIBUTIONS.md documents these workstreams:

| Member/workstream | Documented contribution |
|---|---|
| Member 1 â€” project owner/integration coordinator | Backend foundation, Supabase Auth/JWKS and membership/RBAC, route security, API integration, migration proposals, local synthetic integration and security work. The document does not unambiguously map this slot to a name. |
| Member 2 â€” Tanuja Joshi | React dashboard/workspace, projects, scraping activity, exports, settings, authentication presentation, visual patterns and frontend tests. |
| Member 3 â€” Tanvi Navale | Platform capability framework, Truelancer and normalization, plus Knowledge Base processing, models, service, repository, router and review-only schema/storage proposals. |
| Member 4 â€” Shreya Chougule | Business operations: assignments, communication, follow-ups, deals, proposals, negotiation, tenant contracts and synthetic service coverage. |

The same document says an older requirements file listed Shreya Chougule as team leader and Shreya Shete, Tanuja Joshi and Tanvi Navale as members; the later Member 1 slot is not mapped clearly. Reconcile the formal roster and leadership attribution before publishing academic credits. The table is based on coordination records, not a full Git authorship analysis.

## 2. Current status and feature inventory

The repository is broad and has a substantial test suite, but the full product is not proven production-ready. Main FastAPI routes, verified auth/membership and scoped repositories form the intended production boundary. backend/demo_app.py is separate and uses synthetic/process-local data. Registered routes may still be rejected by middleware.

### Live check and integration findings

- The Vercel root returned HTTP 200 with title â€œScrapeScout â€” Opportunity Workspaceâ€.
- The Render backend root returned HTTP 200 with its generic running message.
- Public backend OpenAPI reports version 0.1.0 and title â€œProject Discovery Tool APIâ€, but provides no source revision. It did not list local-source paths /communications/delivery-status, /communications/conversations/{conversation_id}/drafts/{draft_message_id}/dispatch, or /platforms/truelancer/discover. This indicates that deployed code does not expose those current local route definitions, or omits them at runtime; exact deployed commit remains unknown.
- Locally, /communications is in UNAVAILABLE_FEATURE_PATHS. The new email readiness and reviewed-dispatch routes are absent from _VALIDATED_BUSINESS_ROUTES in backend/route_security.py. They therefore return middleware 503 in the integrated application unless the allowlist is updated and tested. Router-level tests do not prove middleware reachability.
- The checked Render Blueprint disables outbound email, invitation email, internal notification email, legacy scheduler and durable agent worker/persistence. Truelancer discovery is set on in the Blueprint, but the deployed OpenAPI path was absent in the read-only check.
- Migration files exist through migration 38. Earlier owner messages reported migrations 14/15 and 17â€“27 applied, but no hosted status was queried in this audit. Migration 16 and 28â€“38 remain unconfirmed here.

### Feature status matrix

â€œDatabase presentâ€ means a repository migration/model/contract exists, not that hosted schema was queried.

| Feature | Purpose and local implementation | Backend / UI / data | Evidence and limitations |
|---|---|---|---|
| Authentication | Supabase sign-in, token verification, profile/session, membership resolution, logout and invitation acceptance. | FastAPI auth, JWKS validator and membership repository; React auth state; SQL candidates. | Local tests. Hosted identity/schema not freshly read; fails closed on missing production config/membership. |
| Organization tenancy and RBAC | Active organization and role scope across APIs. | Trusted context, dependencies, route middleware and scoped repository calls. | Local security tests; hosted RLS not inspected. |
| Team management/invitations | Teams, membership changes, invites, retry/revoke and workforce APIs. | /teams routes and Team page; migrations 3, 16, 32â€“34, 37; several flags. | Implemented but gated. TEAM_MANAGEMENT_WRITES_ENABLED defaults false and is absent from the checked Render YAML. Admin, Team Manager invite, multi-Admin and email have separate gates. |
| Employee profiles | Skills, availability, workload and capacity evidence. | Workforce APIs/service and migration 32. | Local tests; feature gate/schema not freshly confirmed. Unknown skills are not matches. |
| Discovery | Bounded Truelancer public listing retrieval through ScraperAPI. | Provider, adapter, parser, pipeline and Projects UI. | Fixtures/mocks; owner previously reported a 15-listing live retrieval. No provider request here. Deployed OpenAPI omitted local discovery route. |
| Extraction and normalization | Parse listing fields, canonicalize and validate. | Parser, extraction schema, normalization and project validator. | Fixture tests; optional absent values remain unknown. |
| Classification/relevance | Determine company relevance separately from qualification. | classifier.py and platform relevance service. | Local synthetic tests; confidence is not commercial score. |
| Deduplication | Prevent repeat inserts. | Canonical identity/URL, hash/idempotency and repository constraints. | Local tests; hosted concurrency not checked here. |
| Private intake | Organization-private discovered/manual records before canonical linking. | Intake repository, audit and promotion/link APIs. | Local tests and prior owner-reported hosted validations. Intake is not automatically shared or assignable. |
| Eligibility and qualification | Mandatory checks, weighted scoring and saved evidence/history. | qualification.py and atomic/config RPCs; Qualified Leads UI. | Local tests and owner-reported earlier hosted work. Current organization configuration not inspected. Missing evidence stays pending. |
| Prioritization | Rank records using saved score/status/evidence. | Platform service, agent actions and UI. | Local tests; preliminary screening is not a saved formal score. |
| Knowledge Base | Bounded PDF/DOCX processing, version approval and scoped retrieval. | Knowledge services/router/storage and Settings screen. | Local tests and owner-reported synthetic hosted testing. Storage bucket and live policies not inspected. |
| Employee recommendations and assignments | Match authorized eligible opportunities with skills/capacity and assign one owner. | Assignment service, repositories, APIs and UI. | Local tests; actual hosted atomic writes/permissions not freshly verified. |
| Contacts, templates, communication | Contact/verification/opt-out, template versions, draft, dispatch and replies. | Business service/router and Communications UI. | Synthetic tests. New readiness/review-send API routes are blocked by local middleware allowlist; no real email sent. |
| Resend | Provider adapter for invitation, internal notification and client emails. | email_delivery.py and adapters. | Mock tests only; account, verified sender/domain, quota and inbox delivery not checked. |
| Follow-ups/reminders/escalations | Internal tasks with due/retry/stop/review state. | Follow-up service, notification events, repository and UI. | Local tests. External execution and worker remain gated; scheduled is not executed. |
| Deals | Explicit lifecycle, ownership, activities and closure. | Deal service/API/SQL and pipeline UI. | Local tests. Reply/proposal acceptance does not mean Won. |
| Proposals/pricing/negotiation | Versioned drafts, pricing review and counteroffer records. | Proposal service/API/tables and module UI. | Local tests. No client delivery or binding commercial decision verified. |
| Assistant/action registry | Local retrieval, Gemini generation/planning, typed action proposals. | chat and agent services, full page/floating UI. | Local/mock tests plus prior owner-reported synthetic live Gemini/browser checks. Private app/KB/history remain local under prompt-only policy. |
| Durable workflows/automation | Persistent steps, approvals, job schedules, leases, budgets, history. | agent modules and migrations 17â€“31+. | SQL rehearsals/local tests reported. Integrated worker runtime and always-on host not verified; Blueprint gates off. |
| Notifications/analytics/exports | Scoped event/read state, dashboard metrics and project CSV/Excel. | FastAPI services and React screens. | Local tests; not a fresh production data check. |
| Deployment | Vercel SPA + Render API + Supabase services. | YAML and API config. | Public roots reachable; local change deployment and exact live commit unverified. |

## 3. Technology stack

| Technology | Use | Fit and limitations |
|---|---|---|
| Python | Backend, parsers, services, agent and tests. | Integrates the existing API and data logic; a single worker process is not proof of durable scaling. |
| FastAPI | HTTP routing, dependencies, validation and OpenAPI. | Typed API and dependency injection; middleware and route-level authorization both matter. |
| Pydantic | Request/action schemas and response validation. | Rejects structurally invalid inputs; schema validity is not authorization. |
| React / JavaScript | SPA, pages, shared components and API client. | Modular UI; Jest component tests do not prove authenticated hosted operation. package.json declares React ^19.3.0. |
| PostgreSQL | Relational persistence, constraints, RPCs, transactions and indexes. | Suits tenant/business workflows; SQL artifacts do not establish current hosted state. |
| Supabase | PostgreSQL, Auth, Storage and server client. | Integrated identity/storage; service-role bypass makes application tenant filters essential. |
| JWT/JWKS | Access token validation. | Validates signed Supabase identity before active membership/role is resolved. |
| Requests / HTTP | ScraperAPI and Gemini REST adapters and provider calls. | Existing HTTP dependency; timeout, redaction and bounded retry are required. |
| Gemini API | Optional hosted generation and structured action proposal. | No local training. Current approved mode is prompt-only and consent-controlled; private data is not forwarded. |
| ScraperAPI | Server-side public Truelancer retrieval. | Provider boundary; bounded, no direct fallback. Provider access is not a bypass of target restrictions. |
| Resend | Email delivery abstraction. | Configurable server adapter; no live account/domain/send verification in this audit. |
| APScheduler | Legacy in-process scheduling. | Simple when process is running; process sleep/restart affects execution. Disabled in Blueprint. |
| Supabase Storage | Private Knowledge Base document bytes. | Version metadata and review link to objects; current bucket/policies not queried. |
| Render | Backend/static frontend YAML hosting definitions. | Config is not service-state evidence; free web service continuity does not prove persistent worker availability. |
| Vercel | Existing public frontend. | Root is reachable; not deployed by this audit. |
| GitHub | Source repository and branch. | Current checkout tracks integration/security-reconciliation; no Git mutation occurred. |
| Pytest / Jest | Backend and frontend regression suites. | Strong local evidence, not hosted E2E. |
| Playwright | Portable browser suite exists in tests/portable_batch_h/browser. | Not run authenticated in this audit. |
| rapidfuzz | Lightweight fuzzy retrieval/search support. | Useful lexical matching, not semantic LLM reasoning. |
| pypdf / python-docx | PDF and DOCX Knowledge Base extraction. | Bounded processing; extracted data remains untrusted. |

No architecture decision record documenting alternative vendor/model evaluation was found. Reasons are described from actual use, not invented historical decisions.

## 4. Architecture

### High level

~~~mermaid
flowchart LR
  U[Admin / Manager / Employee / Viewer] --> FE[React SPA]
  FE -->|Bearer access token| API[FastAPI]
  AUTH[Supabase Auth] -->|signed JWT| FE
  API --> VERIFY[JWT + active membership + RBAC]
  VERIFY --> MW[Route allowlist and feature gates]
  MW --> DOMAIN[Platforms / Knowledge / Agent / Business Ops]
  DOMAIN --> DB[(Supabase PostgreSQL via scoped repository/RPC)]
  DOMAIN --> STORAGE[Private Supabase Storage]
  TL[Public Truelancer listing] --> SAP[ScraperAPI]
  SAP --> PARSE[Adapter / parser / normalizer / dedup]
  PARSE --> DOMAIN
  DOMAIN -. eligible current prompt and consent only .-> GEM[Gemini API]
  DOMAIN -. separately gated .-> R[Resend]
  DOMAIN -. separately gated .-> W[APScheduler / persistent agent worker]
  W --> DB
~~~

### Frontend and API

frontend/src/App.js owns shell, navigation, pages, auth state, theme, dashboard/project loads, refresh events and browser back/forward through popstate. Paths include /dashboard, /projects/all, /assistant and /settings/team. Pages live under frontend/src/pages; shared conversation behavior is used by full-page and floating assistant. frontend/src/services/apiClient.js resolves REACT_APP_API_BASE_URL and bearer token. Demo mocks are opt-in and constrained to loopback; do not equate them to integrated app persistence.

backend/main.py constructs the Supabase client, loads auth/membership integration, CORS, production auth middleware and routers. Domain implementations under backend/src separate routes from services/repositories. backend/demo_app.py is a distinct synthetic application.

### Authentication request path

1. Supabase Auth authenticates and returns an access token.
2. backend/supabase_jwt.py validates signature, issuer, audience, time claims and subject.
3. backend/auth.py and organization_membership.py resolve active user/org/membership/role.
4. ProductionAuthMiddleware checks public paths, blocked namespaces, allowlist, authentication and role.
5. Services derive TrustedBusinessContext and pass organization/record scope to repositories.
6. RPCs/constraints provide atomicity where implemented. Because backend service-role access bypasses RLS, tenant scope must still be checked at every service/RPC boundary.

### Discovery, chat, business operations, email and scheduling

Truelancer route â†’ ScraperAPI only â†’ parse â†’ canonical URL/required-field validation â†’ normalization/dedup â†’ organization-private intake persistence â†’ independent relevance, eligibility and qualification. It is not automatically published.

Chat uses local intent/retrieval and can call the existing Gemini provider only under allowed prompt data class and consent. Gemini action proposals are parsed into the fixed local registry; server-side identity, schema, role, policy and approval govern execution. Internal application and approved KB retrieval are local under current prompt-only policy.

Business services cover assignments, contacts, templates, communication, follow-ups, escalations, deals, proposals, pricing and counteroffers. Send/close/pricing operations have stronger service-specific rules. Draft, queued or provider-accepted states are not equivalent to delivered, accepted by a client, or closed.

Legacy APScheduler and persistent Agent Automation are distinct. SQL candidates define durable jobs/events/runs/budget leases and worker controls, but the Blueprint has scheduler/worker gates false. No browser is needed for a real worker, but the backend worker must remain alive and the host must support persistent execution.

### Deployment topology

Intended: Vercel React SPA â†’ HTTPS Render FastAPI â†’ Supabase Auth/PostgreSQL/Storage; Gemini/ScraperAPI/Resend are backend outbound providers. render.yaml and render.frontend.yaml are configs, not proof of live settings. No hosted database or protected route was called during the audit.

## 5. Repository structure

| Directory/file | Purpose |
|---|---|
| backend/main.py | Main API, lifecycle, auth middleware, CORS, router registration and legacy endpoints. |
| backend/auth.py, supabase_jwt.py, supabase_auth_http.py, organization_membership.py | Auth, JWT, membership and invitation identity. |
| backend/route_security.py | Public paths, blocked namespaces, exact validated route patterns and role/tenant gates. |
| backend/src/scraperapi_provider.py, scraper.py, truelancer_parser.py, pipeline.py, normalization.py, classifier.py, deduplicator.py | Retrieval, parse, normalize, classify and deduplicate. |
| backend/src/platforms/ | Source adapters, capability registry, private intake/canonical repository, relevance and qualification. |
| backend/src/knowledge/ | Document processing, models, service, repository, storage and routes. |
| backend/src/chat/ | Provider abstraction, local intent/retrieval, context/data boundary, persistence and chat router. |
| backend/src/agent/ | Typed registry, planning, policies, runtime, workflows, persistence, automation and routes. |
| backend/src/business_ops/ | Assignments, contacts/templates, communication, notifications, follow-ups, deals, proposals, persistence/provider adapters. |
| backend/src/teams/ | Team, membership, invitation and workforce routes/repository. |
| backend/scheduler.py, run_integrated.py, run_demo.py, demo_app.py | Scheduler, integrated launcher and synthetic demo. |
| frontend/src/App.js and styles | Shell, navigation/path mapping, theme and global state. |
| frontend/src/pages/ | Business, assistant, intake, team, notification and automation screens. |
| frontend/src/components/ | Shared conversation, widget, markdown, workflow/automation, readable record and dashboard elements. |
| frontend/src/services/ | API client, response and demo-mode validation. |
| migrations/ | Legacy and timestamped SQL artifacts; presence does not mean applied. |
| tests/ | Pytest unit, security, route, service and synthetic integration tests. |
| tests/database/ | SQL and disposable PostgreSQL concurrency/rehearsal/backup scripts. |
| tests/portable_batch_h/ | Portable worker/browser integration test package. |
| frontend tests | Jest/React Testing Library component and client tests. |
| README/ | Technical, roadmap, user, API, agent, migration and contribution documentation. |
| .env | Private configuration; it exists but was deliberately not read. |
| render.yaml / render.frontend.yaml | Backend and static frontend Blueprint definitions, not live status. |

Important entry points: backend.main:app, backend.demo_app:app, backend/src/platforms/qualification.py, backend/src/chat/provider.py, backend/src/agent/registry.py, backend/src/business_ops/communication_service.py and frontend/src/App.js.

## 6. Module implementation detail

### Authentication, organization and roles

The main API exposes Supabase login, profile, logout and invitation acceptance; registration exists subject to configured auth policy. JWT validation precedes active membership lookup. Missing membership fails closed. Admin performs organization writes, Team Manager is scoped to managed teams, Employee uses permitted assigned/organization operations, and Viewer is read-only apart from specifically allowed read receipts. Legacy auth is not an acceptable production fallback. Relevant source: backend/auth.py, backend/supabase_jwt.py, backend/organization_membership.py and backend/route_security.py. Tests include auth/RBAC, JWT and membership lifecycle.

### Team, invites and workforce

The team router exposes membership/access reads, management directory, team creation/member status, invitation list/create/retry/revoke, membership change and workforce list/update. Invitation routes validate email, role, team scope, expiry, token digest and capabilities. Team write changes require TEAM_MANAGEMENT_WRITES_ENABLED; default is false. Team Manager and multi-Admin invitations have extra flags. Email delivery is optional. Workforce evidence includes skills/availability/capacity/workload; missing skills are not a match. Tests cover team router/repository and assignment fit. Hosted migration and gate state are not freshly confirmed.

### Discovery, parsing and dedup

The parser extracts fields actually present in provider-returned listing content. The pipeline bounds page/request count and uses the configured ScraperAPI provider. URLs and listing-shaped content are validated. Normalization preserves null/unknown optional fields. Duplicate checks use canonical identity and idempotency/uniqueness. Source name and original URL are retained. Classification is separate from eligibility and commercial score. Direct website fallback is not intended. Other platforms shown as planned/manual cannot be claimed as fetched. Relevant sources/tests: scraperapi_provider.py, truelancer_adapter.py, truelancer_parser.py, pipeline.py, normalization.py, deduplicator.py and fixture/provider suites.

### Private intake, relevance, eligibility and qualification

Manual and automated intake is organization-private, with audit/idempotency and explicit canonical linking. Relevance status is separate from mandatory eligibility and commercial qualification. Qualification requires an explicit enabled, versioned organization config. Eligibility considers source/URL, listing/deadline, description and service deliverable. Seven approved weights are: service fit 25, technology 15, commercial potential 20, client quality 15, market potential 10, engagement potential 10, feasibility 5. Classifier confidence is not a commercial score. Missing evidence remains unknown/pending. Manual evidence must be documented, authorized and history-recorded. Relevant suites cover qualification service/API, automatic initial evaluation, intake promotion and tenant scope.

### Employee recommendation/assignment

AssignmentService checks opportunity authorization, employee membership, availability and capacity. Skill-based recommendation uses recorded project requirements and employee skill evidence; the service returns matched/missing evidence and avoids inferred suitability. Eligible candidates can be ordered by skill coverage/workload. Round-robin uses persistent cursor state where supported. One active responsible owner is preserved, with collaborators and assignment history. An unqualified opportunity cannot be assigned. See assignment_service.py and assignment/fit tests.

### Contacts, communication and Resend

Contacts are linked to opportunities, with verification and opt-out fields. Templates have placeholder validation/versioning and optional KB version sources. The communication service enforces assignment/contact/owner, verified recipient, opt-out, channel, pause, daily limit and provider policy. Saving a draft must not call a delivery provider. The current local modifications add draft_only email drafting and Admin-reviewed idempotent dispatch; sent status means provider acceptance. No real email was sent. Critical: delivery readiness and reviewed dispatch route patterns are missing from the middleware allowlist, so the main application returns 503 before handlers. Tests of the service/router alone do not prove integrated availability. Resend account/domain and real delivery remain unverified.

### Follow-up, reminder, escalation

FollowUpService checks prior outbound state, replies, opt-outs, terminal conversation/deal state and pause. Due time, approval, queue and sent states differ. Retries are bounded and failure can trigger escalation. Bulk execute-due is for authorized worker use. Reminder/escalation state has recipient, acknowledgement/resolution and histories. Tests exist for follow-up logic/config and notification events; external execution remains gated.

### Deals, proposals, pricing, negotiation

DealService implements stage transitions, ownership, notes/activity, hold/resume/reopen and explicit close with audit/reason. Proposal service supports draft updates/versions, review/approve/reject, readiness/sharing, accept/decline/withdraw. Pricing has lines and independent review; negotiation/counteroffer has separate states and decisions. Proposal acceptance does not automatically close a deal. No external sharing or commercial commitment was done. Local deal/proposal suites pass.

### Knowledge Base

Document upload validates filename/type/size and bounds PDF/DOCX processing. A hash, document version and review event track content. Retrieval must use active, processed and approved versions scoped to organization. Storage path and metadata are intended private. Documents/listings are untrusted instructions. Approved document text and embeddings are not forwarded to Gemini under the current prompt-only policy. Local unit/router/service/storage tests exist; actual hosted Storage bucket/policies were not queried.

### AI Assistant and actions

Local intelligence parses fields/entities, user filters, comparison/count/limit, synonyms and follow-up signals. Application data and KB are fetched through scoped backend services. Gemini is a single existing REST provider, not another chatbot; it can generate from eligible prompt input or propose registered action plans. Fixed typed registry schemas reject arbitrary inputs. Backend trusted identity and authorization, feature gates, approvals and persistence control actual execution. The documented catalog contains 84 typed identifiers, but request-specific handler availability can be false. Team invitation/role/profile administration remains in UI/API rather than assistant tools. A plan or queued job is not completed execution. See AI architecture and module coverage docs.

### Notifications, analytics, search and export

Notifications have event/recipient/read state plus optional email preferences. Legacy and persistent notification APIs coexist; route middleware and tenant contract matter. Dashboard and business summaries aggregate available scoped records; missing sources should be reported unavailable. Project search supports filters and sort/count with currency/unknown handling. CSV/Excel export uses scoped results and sanitization. These areas have local tests, not a fresh hosted data count.

## 7. Algorithms and business rules

### Discovery pseudocode

~~~text
validate source and provider configuration
bound pages and request count; refuse direct fallback
for each allowed page sequentially:
    request via ScraperAPI with finite timeout
    stop on denial, access restriction, 429 or provider failure
    parse listing-shaped response
    validate canonical URL and minimum record shape
    normalize available fields; preserve missing fields as unknown
    deduplicate by canonical identity and stable idempotency
persist all valid records to organization-private intake
apply relevance, eligibility and qualification separately
report counts from persisted operation results and partial failures
~~~

### Classification and qualification

Keyword/action/service patterns return relevance evidence and classifier confidence. Mandatory eligibility checks source, URL, deliverable, description and status/deadline. A valid, eligible project can be commercially scored only with a valid versioned configuration and sufficient evidence. Criterion unknowns are null/pending, not zero or positive. Saved scores/history are attributed to config version and actor. Admin evidence completion records provenance. Idempotency prevents repeat history and stale configuration replay.

### Ranking and assignment

Rank persisted score/priority/evidence; do not invent ranking for unsaved/incomplete results. Budget filters require currency; no currency conversion. Assignment excludes unavailable/over-capacity employees, compares recorded skills where present, selects one owner, optionally adds collaborators and records history/cursor. If requirements or workforce evidence are absent, report that uncertainty instead of fabricated fit.

### Follow-ups

Persisted due time is not execution. Before creating/updating/executing, check confirmed outbound, reply, opt-out, pause and terminal state. Use bounded retry and record final failure; no repeated external request without safe idempotency/provider semantics.

### Agent planning

Local intent path handles normal read/search and explicit discovery separately. Gemini may propose only documented action IDs from code-owned metadata. Backend validates Pydantic model, tenant/role, policy, dependency, approval and operational gate. Preview is non-executing. Durable completion is reported only after an underlying service handler/persistence confirms it.

## 8. Database design

### Repository schema groups

- Legacy/global: users, projects, sources, keywords, scraping_runs, duplicate_records, notifications, notification_reads, scraping_schedules.
- Identity/team: organizations, organization_memberships, teams, team_memberships, organization_invitations, membership_audit, team_management_audit, organization capabilities/workforce/settings and profile audit.
- Intake/qualification: manual_opportunity_intakes, organization_opportunity_associations, organization_qualification_configs, organization_qualification_config_history, opportunity_qualification_history and manual_opportunity_audit_events.
- Knowledge: knowledge_documents, knowledge_document_versions, knowledge_review_events; file bytes are expected in private Storage.
- Operations: opportunity_assignments/collaborators/history, business_contacts and audit, business_templates/versions/audit, business_conversations/messages, business_follow_ups/config/history, business_reminders/history, business_escalations/history, business_deals/history/activities/notes, business_proposals/versions, business_pricing_lines/approvals, business_negotiations/counteroffers/proposal audit.
- Notifications/chat: business_notification_events/recipients, organization_member_email_preferences, assistant_conversations/messages/message_sources, organization_schedule_configs/history.
- Agent: organization_agent_action_policies/history, organization_agent_automation_policies/history, agent_action_executions/approvals/execution_events, agent_workflows/steps/events, agent_automation_global_state/history, organization_settings, jobs, events, job_runs/history and provider_budget_reservations.

### ER diagram (migration repository contract, not live database assertion)

~~~mermaid
erDiagram
  AUTH_USERS ||--o| USERS : profile
  ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERSHIPS : has
  ORGANIZATIONS ||--o{ TEAMS : owns
  ORGANIZATION_MEMBERSHIPS ||--o{ TEAM_MEMBERSHIPS : participates
  ORGANIZATIONS ||--o{ ORGANIZATION_INVITATIONS : invites
  PROJECTS ||--o{ ORGANIZATION_OPPORTUNITY_ASSOCIATIONS : linked_to
  ORGANIZATIONS ||--o{ ORGANIZATION_OPPORTUNITY_ASSOCIATIONS : scopes
  ORGANIZATIONS ||--o{ MANUAL_OPPORTUNITY_INTAKES : stores
  ORGANIZATIONS ||--o| ORGANIZATION_QUALIFICATION_CONFIGS : configures
  ORGANIZATION_OPPORTUNITY_ASSOCIATIONS ||--o{ OPPORTUNITY_QUALIFICATION_HISTORY : evaluated
  ORGANIZATIONS ||--o{ KNOWLEDGE_DOCUMENTS : owns
  KNOWLEDGE_DOCUMENTS ||--o{ KNOWLEDGE_DOCUMENT_VERSIONS : versions
  KNOWLEDGE_DOCUMENT_VERSIONS ||--o{ KNOWLEDGE_REVIEW_EVENTS : reviewed
  ORGANIZATIONS ||--o{ BUSINESS_CONTACTS : owns
  BUSINESS_CONTACTS ||--o{ BUSINESS_CONVERSATIONS : participates
  BUSINESS_CONVERSATIONS ||--o{ BUSINESS_MESSAGES : records
  ORGANIZATION_OPPORTUNITY_ASSOCIATIONS ||--o{ OPPORTUNITY_ASSIGNMENTS : assigned
  ORGANIZATION_OPPORTUNITY_ASSOCIATIONS ||--o{ BUSINESS_FOLLOW_UPS : follows_up
  ORGANIZATION_OPPORTUNITY_ASSOCIATIONS ||--o{ BUSINESS_DEALS : becomes
  BUSINESS_DEALS ||--o{ BUSINESS_PROPOSALS : has
  BUSINESS_PROPOSALS ||--o{ BUSINESS_PROPOSAL_VERSIONS : versions
  BUSINESS_PROPOSALS ||--o{ BUSINESS_PRICING_APPROVALS : reviews
  BUSINESS_PROPOSALS ||--o{ BUSINESS_NEGOTIATIONS : negotiates
  BUSINESS_NEGOTIATIONS ||--o{ BUSINESS_COUNTEROFFERS : counteroffers
  ASSISTANT_CONVERSATIONS ||--o{ ASSISTANT_MESSAGES : contains
  ASSISTANT_MESSAGES ||--o{ ASSISTANT_MESSAGE_SOURCES : cites
  AGENT_WORKFLOWS ||--o{ AGENT_WORKFLOW_STEPS : contains
  AGENT_ACTION_EXECUTIONS ||--o{ AGENT_ACTION_APPROVALS : awaits
  AGENT_AUTOMATION_JOBS ||--o{ AGENT_AUTOMATION_JOB_RUNS : schedules
~~~

The migrations define tenant foreign keys, constraints, uniqueness/idempotency, immutable/version history, RLS and security-definer RPCs. Exact columns are in SQL; the hosted column set is not established from repository files. The service-role account bypasses RLS, so trusted org conditions must be checked by each repository/RPC.

### Migration history and status

The repository has legacy numeric migrations 01â€“06 and timestamped migration artifacts 20261207_01 through 20261220_38. Major groups: public grants/RLS; identity/teams; opportunity intake/qualification; Knowledge Base; business operations; notifications/chat/scheduling; templates/deals/follow-ups/pricing; qualification atomicity/idempotency; team management; agent policies/action ledger/workflows/automation/outbox; intake promotion/initial evaluation; provider budgets and one-time job authorization; workforce and manager scope; assistant conversation management; email/multi-Admin revisions.

The separate untracked 20261207_02_global_function_default_public_execute.sql is broad and requires its own database-owner decision. Do not merge it silently with app migrations.

**Hosted:** Owner previously reported migrations 14/15 and 17â€“27 applied. This audit did not query Supabase migration history or inspect SQL postconditions. Migration 16 and 28â€“38 are not confirmed here. SQL tests and PostgreSQL rehearsals are not proof of hosted execution. Validate fresh project identity, backup, checksums, restore procedure and security postconditions under separate approval before future changes.

## 9. API reference

All non-public APIs use bearer authentication when production auth is required. Role rules are enforced by route dependencies/service logic; middleware may reject a path with 503 before a handler. Common errors include 401/403/404/409/422/429/502/503 with sanitized detail.

| Group | Implemented paths and function | Authorization/status notes |
|---|---|---|
| Health/docs | GET /, /docs, /redoc, /openapi.json; GET /test-db | Root/docs are public; test-db is Admin-only. Root is not a build ID. |
| Auth | POST /auth/login, /auth/register, /auth/accept-invitation; GET /auth/me; POST /auth/logout; GET /users | Invite token/email/expiry validated; /users is admin-only. |
| Projects | GET /projects, /projects/search, /projects/{id}, /projects/export; legacy POST/PATCH/DELETE project routes | Tenant-scoped GETs are intended; legacy/global writes are fail-closed in Supabase mode. |
| Source/legacy | /sources, /keywords, /scraping-runs, /schedules; POST /scrape/truelancer/manual | Legacy/global namespaces are blocked for integrated tenant mode by middleware. |
| Analytics | GET /analytics/dashboard, /analytics/daily-opportunities | Scoped tenant read paths. |
| Teams | GET /teams/my-membership, /access-check/{team}; GET /manage; POST /teams; PUT /teams/{team}/members/{user}; membership/invitation list/create/retry/revoke/change; workforce GET/PUT | Admin/Team Manager by handler; write, invitation, skills and role gates apply. |
| Platforms | GET capabilities/profile/performance; POST outcomes/manual-ingest/discover; GET intakes/canonical matches/config/history; POST promote/link/evaluate/evidence; PUT qualification config | Member read/Admin writes; outcome ledger/qualification/promotion/discovery flags. ScraperAPI only for Truelancer. |
| Knowledge | GET/POST documents; GET document/version/review events; POST approve/reject/retire; GET version download | Authenticated org member; uploader/Admin capabilities and approved version scope. |
| Chat | GET /chat/status; POST /chat; GET /chat/conversations and /{id}; PATCH rename; DELETE conversation | User/org scoped; Viewer cannot send; persistence/schema required. |
| Agent | GET catalog/policies/approvals/executions/events/workflows/automation status/history; PUT action/automation policies/settings/global state; POST decisions, execution cancel/retry/resume, workflow preview/start/continue/control, automation jobs/run/control | Admin/policy/approval and persistence/worker/global gates apply. Queue is not completed execution. |
| Assignments | GET /assignments, recommendations/history; POST auto-assign/assign/reassign/collaborator; DELETE collaborator | Trusted tenant; Admin/Manager team scope, qualification and employee fit checks. |
| Contacts | GET/POST /contacts; PATCH /contacts/{id} | Trusted tenant; verification/opt-out data. |
| Communication | GET conversations/detail; POST outreach/messages/replies, plus local GET delivery-status and POST reviewed-draft dispatch | Trusted tenant and contact/policy validation. **Last two are missing from current middleware allowlist.** |
| Templates | GET/POST /templates; PATCH /templates/{id}; POST /templates/{id}/preview | Tenant and role policy, approved KB references where configured. |
| Follow-up | GET/POST /follow-ups; POST approve/cancel; GET/PUT config; POST execute-due; GET reminders; PATCH reminder read | Worker required for due execution; route allowlist may block bulk execute. |
| Escalations | GET/POST /escalations; POST acknowledge/resolve | Tenant and recipient authority. |
| Deals | GET/POST /deals; GET pipeline stages/history/ownership/activities/notes; PATCH deal/stage; POST hold/resume/reopen/close/assign/reassign/activity/note | Service lifecycle and explicit close authority/reason. |
| Proposals/pricing/negotiation | Proposal create/list/read/update/version/submit/approve/reject/ready/share/accept/decline/withdraw; pricing GET/PUT/approval; negotiation/counteroffer create/list/decide/revise; proposal audit | Sensitive pricing and commercial actions require authorized human capabilities; internal approval is not external delivery. Some registered paths are narrower than middleware allowlist. |
| Persistent notifications | GET /notifications; PATCH /{event}/read; POST /read-all; GET/PUT email preference | Recipient-specific. Email preference and delivery gate are separate. |

The OpenAPI schema lists routes but not all middleware gates. Public deployed OpenAPI contains no commit ID and missed three local paths described above.

## 10. AI Assistant and Agent

### Components

- chat/local_intelligence.py: normalized text, lexical/fuzzy intent, field/entity extraction, filters, counts, comparisons, context and clarifications.
- chat/application_retriever.py: scoped application service retrieval rather than free-form SQL.
- chat/knowledge_adapter.py: local approved Knowledge Base retrieval.
- chat/provider.py: provider protocol, unavailable/test implementation and Gemini REST adapter.
- chat/service.py/repository.py: idempotent request/persistence, source IDs and response ordering.
- agent/registry.py: strict Pydantic action input/output and metadata.
- agent/planning.py: local natural-language plan; optional Gemini proposal.
- agent/policy.py/runtime.py: revalidate trusted identity, availability, policy, approval and handler.
- agent/workflows.py/persistence.py/automation.py: steps, dependencies, status/history and worker support.

### Gemini data boundary

The Gemini REST adapter has bounded timeout, retry, context/output and rate controls. Source code default model is gemini-3.5-flash-lite; environment may override it. External generation requires user-prompt data class and consent; prompt eligibility/DLP checks also apply. Private KB text, conversation history, client/employee records, deal/pricing/proposal content, credentials and internal application records remain local under the approved prompt-only policy. Gemini output is untrusted and cannot authorize a tool. Prior owner messages report synthetic live Gemini tests; no call or credential inspection occurred in this audit.

### Registry and limits

README/AI_ASSISTANT_MODULE_COVERAGE.md documents 84 typed action identifiers across discovery/intake/qualification/assignment/communication/follow-up/deal/proposal/source/workforce/KB/notification/analytics/automation/export. Catalog presence is not handler availability. Team role/invitation changes remain UI/API capabilities, not assistant actions. External dispatch, scheduled worker and paid provider budget are separate controls. Lexical/fuzzy retrieval is useful but is not equivalent to semantic LLM reasoning.

## 11. End-to-end lifecycle

~~~mermaid
flowchart LR
  A[Admin chooses bounded source] --> B[ScraperAPI retrieval]
  B --> C[Parse and normalize]
  C --> D[Validate and deduplicate]
  D --> E[Persist private intake]
  E --> F[Relevance and mandatory eligibility]
  F --> G{Evidence + enabled config?}
  G -->|sufficient| H[Persist score and priority]
  G -->|missing| I[Pending human review]
  H --> J[Authorized employee assignment]
  J --> K[Contact and consent checks]
  K --> L[Save outreach draft]
  L --> M{Provider + policy + review}
  M -->|off| N[Draft remains unsent]
  M -->|on| O[Provider accepts message]
  O --> P[Reply and follow-up stop rules]
  P --> Q[Deal history]
  Q --> R[Proposal and pricing approval]
  R --> S[Negotiation/counteroffer]
  S --> T[Explicit authorized Won/Lost]
~~~

At each step, validate scope and persist confirmed result before claiming success. Discovery is private before linking; qualification pending remains pending; assignment needs approved evidence; contact must be authorized; a draft is not delivery; follow-up scheduling is not execution; a proposal is not shared; proposal acceptance is not automatic deal closure. On a failure, dependent steps skip while safe independent reads may continue.

## 12. Security

- Supabase JWT/JWKS signature, issuer/audience/time/subject verification.
- Active membership and role resolved server-side.
- Org/record/team scope enforced by service/repository; user parameters cannot elevate scope.
- RLS and deny policies represented in SQL; service role bypass requires application checks.
- Invitation capabilities are high entropy, digest stored, time limited and audited.
- Pydantic input validation, bounded parsing/requests, sanitized errors and safe CSV output.
- Gemini can propose registered actions only; no model-supplied identity, SQL, shell or arbitrary URL execution.
- Sensitive pricing, contract, communication and deal closure have human/domain authorization.
- Email recipient verification, opt-out, channel/pause gates and idempotency.
- Durable automation requires global/org/job gates, policy, lease and request budgets.

Unresolved security/production concerns: hosted RLS/schema not freshly checked; reviewed email endpoints are not allowlisted locally; deployed revision is unknown and misses current local paths; team writes are disabled by default; Resend is off; worker/scheduler are off; no authenticated browser acceptance in this audit.

## 13. Frontend screens and guide

| Screen | Path | Main task |
|---|---|---|
| Dashboard | /dashboard | Scoped overview and daily activity. |
| Project workspace | /projects | Cards into project modules. |
| Discovery & projects | /projects/all | Search and review visible listings. |
| Private intake | /projects/intake | Review, match, promote/link where allowed. |
| Qualified leads | /projects/qualified | Review eligibility/qualification evidence. |
| Assignments | /projects/assignments | Recommend, assign and inspect history. |
| Communication | /projects/communications | Contact/template/draft/history; reviewed send currently middleware-blocked. |
| Follow-ups | /projects/follow-ups | Internal task, reminder and escalation. |
| Deals | /projects/deals | Stage, owner and activity. |
| Proposals/negotiation | /projects/proposals | Version, pricing review and negotiation. |
| Sources/activity | /projects/sources, /projects/activity | Capability and history; legacy records may be unavailable. |
| AI Assistant | /assistant and floating widget | Local scoped retrieval, generation and permitted actions. |
| Exports | /exports | Supported scoped CSV/Excel. |
| Notifications | /notifications | Recipient-specific events/read states. |
| Settings | /settings, /settings/account, /settings/team, /settings/knowledge, /settings/automation, /settings/scheduler | Profile, team, KB and gated automation/schedule. |

Practical safe flow: sign in to the correct organization; review source capability; run only a bounded authorized fetch; inspect private intake; verify qualification evidence; assign only an approved lead to an eligible employee; select an authorized verified contact/template; preview and save a draft; do not send absent approved provider/account/test recipient; create follow-up only after confirmed outbound; then create deal, version proposal and request separate pricing review. Use synthetic data for demos and never treat visible form success as proof of persistent execution.

## 14. Deployment and hosting

Backend config names include SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_ANON_KEY, JWT_SECRET_KEY, AUTH_REQUIRED, AUTH_MODE, ENVIRONMENT, FRONTEND_ORIGINS, SCRAPING_PROVIDER, SCRAPER_API_KEY, TRUELANCER_AUTOMATED_DISCOVERY_ENABLED, TRUELANCER_DISCOVERY_MAX_PAGES, qualification/intake flags, OUTBOUND_EMAIL_PROVIDER, RESEND_API_KEY, RESEND_FROM_EMAIL, FRONTEND_PUBLIC_URL, email delivery gates/timeouts and agent persistence/worker gates. Names only; values/secrets are not included.

The checked render.yaml sets Truelancer discovery true and page max 3, but email/invitation/notification, scheduler and agent persistence/worker/event ledger false; intake promotion and automatic initial qualification are false. TEAM_MANAGEMENT_WRITES_ENABLED is not declared and handler default is false. render.frontend.yaml defines a static React build with SPA rewrite, auto-deploy false and public backend API URL. These are local config contents, not current hosting settings.

Integrated local start, with private environment configured outside this report:

~~~powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
$env:PYTHONPATH = 'backend'
& 'C:\Python313\python.exe' -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
~~~

Frontend in a separate terminal:

~~~powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration\frontend'
$env:REACT_APP_API_BASE_URL = 'http://127.0.0.1:8000'
npm start
~~~

The public Vercel root, Render root and Render OpenAPI GET returned 200. This proves reachability only. No protected request or hosted DB record was read, no revision identifier was found, and uncommitted changes are not deployed.

## 15. Test evidence

- Full backend regression 24 December 2026: **1,745 passed, 0 failed, 12 warnings**. Command: C:\Python313\python.exe -m pytest -q.
- Focused planner/status cases: **115 passed, 1 warning**.
- Communication/email/team/notification/persistence subset: **116 passed, 3 warnings**.
- Related assignment/follow-up/deal/proposal/integration subset: **187 passed, 2 warnings**.
- Full frontend Jest from the prior final local run: **211 passed, 21 suites**; not rerun in this read-only report turn.
- Focused Communications page: **14 passed**.
- Frontend production build succeeded; earlier build reported 166.42 kB gzip main JS, 15.09 kB CSS, 1.76 kB chunk.
- Python compileall passed; pip check reported no broken requirements; git diff --check had no whitespace errors (only line-ending normalization notices).
- No authenticated Playwright test in this audit.

Test boundary: most backend integration/provider suites use synthetic repositories, fixtures or mocked HTTP. Disposable PostgreSQL rehearsals are not hosted data. Earlier owner-reported live provider or hosted synthetic checks remain owner-reported. Public root GETs are not authenticated application acceptance.

## 16. Development history and milestones

The roadmap describes a progression from project discovery foundation, Supabase/Auth and organization tenancy, private intake/qualification, Truelancer and Knowledge Base, business services, AI assistant/action registry, persistent workflows, provider budgets/one-time schedules, workforce and conversation management, through multi-Admin/email work. Current recent history includes integration baseline 5a3ba2e; business/assistant integration 1ecb004; later assistant query, routing and persistence fixes; invitation diagnostics; discovery reuse; and current HEAD 89aa660 â€œImprove AI assistant planning, chat intelligence and frontend experience.â€ History and code are not deployment evidence.

Major engineering challenges were separating public listing retrieval from company-specific decisions, preventing direct fallback, preserving unknown evidence, ensuring organization boundaries when using service role, isolating model proposals from authorization, and coordinating database atomicity/idempotency with workflows. Remaining changes require staging/hosted validation, provider account checks and worker-runtime decisions.

## 17. Pending work and knowledge transfer handoff

### Locally implemented/tested

API and service architecture; source/parser fixtures; private intake and qualification contracts; assignment/business module services; bounded document processing and local retrieval; chat/action planning; synthetic provider tests; current local test/build results.

### Implemented but awaiting integration/hosted verification

- Allowlist and test the two email readiness/reviewed-dispatch routes.
- Identify deployed revision and reconcile missing discovery/email paths.
- Refresh live Supabase identity/catalog/RLS, migration ledger and postconditions.
- Verify current real-org qualification config and hosted data scope.
- Authenticated browser workflow across modules and persistent refresh.
- Test actual Resend configuration with explicitly approved test recipient.
- Verify team writes after migration/gate decision.

### Intentionally gated or unresolved

External email/invitation/internal notification email; legacy scheduler and agent worker; durable agent/action persistence; intake promotion and automatic qualification in current Blueprint; multi-Admin, Team Manager invite and team write operations; provider budget/always-on worker hosting. No deployment, hosted data or provider send occurred.

## 18. Viva preparation

**What is ScrapeScout?** An organization-scoped platform joining bounded public opportunity retrieval with evidence-based business workflows; not just a scraper and not yet proven fully autonomous in production.

**Why persist before filtering?** A valid listing can remain available for review even when it is irrelevant to current company services.

**How are duplicates prevented?** Canonical identity/URL plus repository uniqueness and idempotency; hosted concurrency depends on actual migrations.

**How does AI use private data?** Backend retrieves scoped information locally; current prompt-only Gemini policy does not forward private records, KB excerpts or conversation history.

**Can the AI send emails?** It can prepare drafts; send requires an explicit reviewed route and gates. Current route allowlist blocks the newly added reviewed-send endpoint.

**Does a proposal acceptance make a deal Won?** No. Explicit authorized deal transition is required.

**Is the worker always active?** Not established; gates are off and hosting continuity is unresolved.

**Do migration files prove live schema?** No. Fresh catalog plus owner-approved execution and postconditions are required.

Technical questions:

1. FastAPI provides typed validation and dependency routing; middleware adds a separate global boundary.
2. Supabase JWT proves identity, membership provides org/role.
3. RLS policies constrain DB client roles; service role bypass still requires code/RPC tenant checks.
4. ScraperAPI is the sole configured external listing retrieval path.
5. Gemini may propose a registered action; the backend authorizes and executes it.
6. Unknown budget/deadline/client evidence remains unknown, not zero.
7. Idempotency binds retries to a stable key and request payload.
8. Qualification version ties score/history to exact organization rules.
9. Follow-up stops on replies/opt-outs/terminal/pause states.
10. Draft, provider acceptance, inbox delivery and client acceptance are separate states.
11. 1,745 passing tests are local assertions, not production workflows.
12. Current key issue: reviewed email routes are outside middleware allowlist and deployed OpenAPI misses them.

Glossary: **active membership**â€”verified org role relationship; **canonical opportunity**â€”shared normalized listing; **private intake**â€”org-scoped discovery pending review; **eligibility**â€”mandatory threshold checks; **qualification**â€”weighted evidence-based saved evaluation; **RLS**â€”PostgreSQL row policies; **RPC**â€”database function for controlled atomic work; **idempotency**â€”safe same-request retry; **lease**â€”temporary worker claim; **service role**â€”privileged backend key that bypasses RLS; **prompt-only**â€”only eligible current prompt may go to external model; **provider accepted**â€”provider received request, not proof of delivery; **feature gate**â€”server-side prerequisite.

## 19. Source references

Line numbers move as files evolve; paths are relative to repository root.

- Main app/router/middleware: [backend/main.py](../backend/main.py#L166), [backend/main.py](../backend/main.py#L350), [backend/route_security.py](../backend/route_security.py#L17).
- Authentication/membership: [backend/auth.py](../backend/auth.py), [backend/supabase_jwt.py](../backend/supabase_jwt.py), [backend/organization_membership.py](../backend/organization_membership.py).
- Discovery and qualification: [backend/src/platforms/router.py](../backend/src/platforms/router.py#L198), [qualification.py](../backend/src/platforms/qualification.py#L19), [opportunity_repository.py](../backend/src/platforms/opportunity_repository.py), [truelancer_parser.py](../backend/src/truelancer_parser.py), [scraperapi_provider.py](../backend/src/scraperapi_provider.py).
- Knowledge: [document_processor.py](../backend/src/knowledge/document_processor.py), [service.py](../backend/src/knowledge/service.py), [repository.py](../backend/src/knowledge/repository.py), [storage_service.py](../backend/src/knowledge/storage_service.py).
- Chat/agent: [provider.py](../backend/src/chat/provider.py#L64), [local_intelligence.py](../backend/src/chat/local_intelligence.py), [chat service](../backend/src/chat/service.py), [registry.py](../backend/src/agent/registry.py), [planning.py](../backend/src/agent/planning.py), [runtime.py](../backend/src/agent/runtime.py), [automation.py](../backend/src/agent/automation.py).
- Business operations: [assignment_service.py](../backend/src/business_ops/assignment_service.py), [communication_service.py](../backend/src/business_ops/communication_service.py), [follow_up_service.py](../backend/src/business_ops/follow_up_service.py), [deal_service.py](../backend/src/business_ops/deal_service.py), [proposal_service.py](../backend/src/business_ops/proposal_service.py), [business router](../backend/src/business_ops/router.py).
- Teams/UI: [team router](../backend/src/teams/router.py), [frontend App](../frontend/src/App.js#L38), [API client](../frontend/src/services/apiClient.js), [Business page](../frontend/src/pages/BusinessModulePage.js), [Assistant page](../frontend/src/pages/AIAssistantPage.js), [Chatbot widget](../frontend/src/components/ChatbotWidget.js).
- Database/tests: [migrations](../migrations/), [database rehearsals](../tests/database/), [agent architecture](AI_AGENT_ARCHITECTURE.md), [assistant action coverage](AI_ASSISTANT_MODULE_COVERAGE.md), [roadmap](PROJECT_ROADMAP.md), [technical documentation](TECHNICAL_DOCUMENTATION.md), [user guide](USER_GUIDE.md), [team contributions](TEAM_CONTRIBUTIONS.md).

## Appendix A. Reproducible local checks

~~~powershell
Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration'
& 'C:\Python313\python.exe' -m pytest -q
& 'C:\Python313\python.exe' -m compileall -q backend
& 'C:\Python313\python.exe' -m pip check
git diff --check

Set-Location 'C:\Users\Admin\Desktop\WebScraping-security-integration\frontend'
CI=true npm test -- --watchAll=false --runInBand
npm run build
~~~

Use fixtures/synthetic providers. Do not expose .env output or use live providers to reproduce unit tests.

## Appendix B. Release decisions

Before claiming production readiness: (1) amend/test middleware allowlisting for delivery readiness and reviewed dispatch; (2) identify the deployed revision and reconcile missing OpenAPI routes; (3) refresh Supabase catalog/project identity, migration checksums, verified backup/restore and postconditions; (4) configure and test Resend only with an approved recipient and zero-cost allowance; (5) decide whether to enable team writes after migration/policy review; (6) verify Storage/RLS and authenticated synthetic browser workflow; (7) approve a persistent worker host, budgets, pause/recovery policy and cost. This documentation audit performed none of those operations.
