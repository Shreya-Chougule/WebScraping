# ScrapeScout Project Roadmap

## Current Tasks 3–6 execution update (2026-12-11)

The owner approved the reviewed SQL files in order. Migration 16
`20261211_16_team_management_write_rpcs.sql` and
`backend/src/platforms/proposals/01_organization_platform_events.sql` have
committed to the confirmed Supabase project. Their approved SHA-256 values
matched before execution. Hosted postconditions passed for team audit RLS and
grants, service-role-only team RPCs, the organization event ledger, restricted
ledger RPCs, and all five lifecycle triggers. The DDL did not update existing
application rows.

Hosted synthetic API tests passed for team creation and idempotency, employee
assignment, Admin/Viewer authorization, cross-organization denial, platform
run-event idempotency/conflict behavior, and organization isolation. Two
synthetic organizations were deactivated, four synthetic Auth identities were
banned, and immutable audit/event rows were retained. The loopback API on port
8015 runs with team-write and platform-ledger flags enabled only in that
process; the root `.env` is unchanged and the owner process on port 8000 was not
altered. Automated Truelancer discovery, scheduler execution and external
dispatch remain disabled. The browser session expired before the final
authenticated Playwright pass, so Tasks 3–6 are not certified complete yet.

## Product direction and history

ScrapeScout began as an EDI Web & App Project Discovery Tool: collect permitted freelance software opportunities, normalize and classify them, detect duplicates, store them, and present them in a dashboard. Truelancer was the first researched/implemented source. The project later expanded, at the project owner's direction, into a Trident Techserv business-development workspace covering discovery through assignment, outreach, follow-up, proposal, negotiation and deal tracking.

Company capabilities and metrics in source material are owner-supplied claims. They are not verified guarantees or certifications. No fixed rate, minimum budget, or standard price is approved. Company claims may be used only from reviewed and approved knowledge content. Undisclosed opportunity budgets must not be treated as zero or rejected solely for being undisclosed.

## Development milestones

The coordination document set a December 12, 2026 submission target; later owner instructions set a December 9, 2026 final project review. These dates are planning history, not deployment authorization.

1. **Original discovery foundation:** scraper/fetching and extraction experiments, common opportunity fields, normalization, classification, duplicate checks, FastAPI endpoints, exports and a React dashboard.
2. **Backend/security foundation:** Supabase Auth as canonical credentials, ES256/JWKS validation, active organization membership, role authorization and fail-closed route restrictions. Existing custom HS256 behavior remains a legacy compatibility path only where explicitly permitted; production must not use it as a fallback.
3. **Member 2 frontend:** selectively integrated dashboard and workspace UI, shared components/navigation and API client work. Task 8 adds supported demo lifecycle actions. Build/tests pass locally; full workflow forms, broader browser validation and production APIs remain incomplete.
4. **Member 3 discovery and knowledge:** platform capability framework, normalization and Truelancer work; Knowledge Base processing and service/router code. The bounded Truelancer Admin route is now owner-authorized and enabled in local/Blueprint configuration; deployment and live route persistence remain unverified.
5. **Member 4 business operations:** assignment, communication, template, follow-up, deal, proposal and negotiation services integrated with trusted synthetic context and tested scoped repositories. Production persistence/activation is not established.
6. **Integration and local demo:** isolated loopback-only demo with synthetic users and API workflow tests. The demo is not connected to production identity, data, Storage, providers or background jobs.

## Phase status

| Phase | Scope | Current status |
|---|---|---|
| 1 | Requirements, repository and architecture foundation | Local design and integration evidence exist; release review remains outstanding. |
| 2 | Supabase Auth, organizations, roles and teams | Local authentication/membership code and review-only migration design exist. No live migration is established as applied. Owner bootstrap and database schema reconciliation remain blocked on fresh catalog verification and approval. |
| 3 | Discovery, qualification and Company Knowledge Base | Discovery framework and Knowledge Base code exist locally. `/platforms` and `/knowledge` remain unavailable in the main app; qualification API is not implemented; durable tenant persistence is pending. |
| 4 | Assignment, communication, follow-up, deal and proposal workflows | Six services and synthetic API workflows exist. Full frontend lifecycle UX and production persistence/transactions are incomplete. |
| 5 | End-to-end application/staging validation | Local automated suites pass. Browser verification, staging database, external-provider approval and production release checks remain. |

## Current acceptance priorities

1. Complete the frontend lifecycle interactions that match existing isolated API contracts; do not invent missing contracts.
2. Review all uncommitted integration work and resolve every pre-merge concern without discarding teammate work.
3. Have the database owner run a fresh read-only catalog audit and review the proposals in the supporting technical documents.
4. Implement only against an approved isolated staging schema; verify migrations, grants/RLS, tenant isolation, transaction behavior, rollback and recovery.
5. Validate browser login/session behavior, role controls and unavailable states against the isolated demo, then against approved staging.
6. Keep production routes disabled until their data dependencies, authorization, grants/RLS, monitoring and recovery plans are independently verified.

## Future enhancements (not currently approved for activation)

Potential work includes more discovery adapters, durable team administration, analytics, and expanded assistant workflows. Skills-aware employee assignment remains an explicit gap: current round-robin uses eligibility, availability, and capacity, while the approved workforce schema has no skill field. It requires a reviewed tenant-scoped schema/API addition before the assignment service can use skills safely. Do not introduce a second AI classification layer or treat proposal acceptance as deal closure.

See [TEAM_CONTRIBUTIONS.md](TEAM_CONTRIBUTIONS.md), [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md), and [REQUIREMENT_ANALYSIS.md](REQUIREMENT_ANALYSIS.md). Detailed database, privacy, ownership and approval records remain in the retained supporting proposals listed by the technical document.

## Current integration checkpoint (2026-12-10)

This historical checkpoint is superseded by the Batch I activation update below. The owner confirmed on 2026-12-18 that bounded public Truelancer listing retrieval through ScraperAPI is permitted. Current local and Render Blueprint configuration enable the one-shot Admin route, subject to provider, persistence, RPC, and authenticated-Admin readiness; the deployed Render environment and live application route remain unverified. Qualification route writes are enabled in local/Blueprint configuration, but this does not activate a real organization's rubric. Durable scheduled execution remains disabled because candidate migrations 17–25 are not hosted-applied and a persistent worker runtime has not been verified. Do not infer production readiness from component tests or a successful frontend build.



## Task 3–6 local integration update (2026-12-11)

This update supersedes the 2026-12-10 team read-only note only for the Team module: authenticated Admin APIs and UI now expose membership listing, manual invitations, non-Admin role/status changes, Employee availability/capacity, and invitation acceptance through existing audited database RPCs. Focused local tests passed (84 backend, 4 Team-page). No hosted writes/migrations or email delivery occurred.

Historical checkpoint (superseded by the 2026-12-18 Batch I update below): at that time the browser process and route activation were not verified. Current local/Blueprint flags enable the bounded Admin discovery and qualification routes; no hosted deployment configuration or real organization rubric was changed. Truelancer retrieval is owner-authorized. Team writes remain limited by approved RPC availability. Durable scheduled execution and external dispatch remain disabled pending their separate persistence/worker and delivery prerequisites.
## Final local regression and assistant consent update (2026-12-11)

The owner approved a persistent, withdrawable external-generation preference. The full-page and floating assistants now share a preference keyed to the authenticated organization and user; it is stored locally in browser storage, synchronized across both surfaces, and sent as a consent boolean on each request. The backend remains authoritative: only an eligible current prompt may be sent, sensitive prompts are blocked, and internal records, Knowledge Base content, and conversation history are not forwarded. The user can withdraw consent by unchecking the control. This does not enable Gemini by itself; provider availability and server configuration still apply.

Final local regression: 1,229 backend tests passed with 12 dependency/deprecation warnings; 114 frontend tests passed across 16 suites; production frontend build, Python compilation, `pip check`, and `git diff --check` passed. Tests run with provider credentials replaced by empty test-only values, so they made no provider or hosted requests. The loopback API on port 8015 was stopped during the owner's requested restart and was not yet listening at the last check; authenticated browser/API verification of the latest code remains pending. No live provider request or hosted write was made in this batch.

Tasks 3?6 are not certified release-complete. The owner confirmed bounded Truelancer retrieval through ScraperAPI on 2026-12-18; local/Blueprint one-shot discovery and qualification route flags are enabled. Deployed configuration and a new live route test are unverified. Durable scheduling and external dispatch remain disabled, and no real organization qualification rubric was changed. Team-write availability depends on the approved hosted RPCs. Task 7 remains excluded.

### Live local runtime checkpoint (2026-12-11)

After the owner's stop/restart, the updated FastAPI application was started on loopback port 8015 and the current React development server on loopback port 3012. Read-only OpenAPI inspection confirmed the current team invitation/workforce, invitation acceptance, and chat routes are registered. Unauthenticated POST `/chat` and GET `/teams/memberships` correctly returned HTTP 401. The unauthenticated sign-in shell had no horizontal overflow at 390 x 844; it displayed only the invitation-only sign-in action. Playwright currently has no authenticated account session, so full-page/floating assistant retrieval, Gemini generation, and hosted conversation persistence still await the owner signing in through the local UI. The two local loopback processes are temporary and do not enable the scheduler or Truelancer discovery.

The temporary API process was launched with `LLM_ALLOW_EXTERNAL_DATA=true`, `LLM_MAX_RETRIES=0`, and a two-request-per-minute bound; the root `.env` still has `LLM_ALLOW_EXTERNAL_DATA=false`. This permits only the previously approved, consented `user_prompt` class and still applies backend DLP. No external request has been made yet. The temporary process must be stopped after the authenticated browser verification; the production default remains opt-out.

### Current Tasks 3–6 execution checkpoint (2026-12-11)

This checkpoint supersedes earlier runtime and team-availability notes where
they conflict. The frontend dev process on loopback port 3012 sends API requests
to port 8015. Read-only OpenAPI checks show the current port-8015 service has
the team directory and create routes; the older port-8000 service does not. The
authenticated browser session expired during this verification, so remaining
authenticated Playwright flows need a fresh UI sign-in.

Team creation and assignment are implemented locally with Admin authorization,
server-derived membership roles, idempotent RPCs, and audit history. Candidate
migration `20261211_16_team_management_write_rpcs.sql` passed disposable
PostgreSQL rehearsal but is not applied to hosted Supabase, so those writes
remain disabled. The organization-scoped platform outcome ledger proposal also
passed local PostgreSQL rehearsal; discovery run success/failure events are
wired behind `PLATFORM_OUTCOME_LEDGER_ENABLED`, which remains off until the
schema is approved and applied. No hosted migration or write occurred in this
checkpoint.

The Admin manual Truelancer intake path remains supported. Automated Truelancer
discovery is owner-authorized through ScraperAPI for bounded public listings. The local Admin route is configured on; hosted activation is unverified. Scheduler execution and external client dispatch remain disabled. Latest complete local regression: 1,250 backend tests and 128
frontend tests across 17 suites passed; production build, Python compilation,
`pip check`, and `git diff --check` passed. These results do not substitute for
the expired-session authenticated browser pass or hosted activation checks.

### Final local regression checkpoint (2026-12-11)

Historical test checkpoint (superseded): the statement that target-platform permission was outstanding was corrected by the owner's 2026-12-18 confirmation. The current local/Blueprint one-shot route is enabled subject to runtime readiness. No live route request or hosted configuration change was made in this pass; unattended scheduling remains disabled.

## Authenticated assistant verification and final regression (2026-12-11)

This entry supersedes earlier statements that the authenticated browser session was unavailable. On the owner-provided loopback frontend at `127.0.0.1:3012`, the authenticated full-page assistant and floating assistant both loaded persisted history from the running API, displayed the hydrated `Test doc ? version 1` source, and hid legacy technical notices, raw document excerpts, and UUIDs. One synthetic local-only follow-up was added to an existing hosted conversation under the previously approved test authorization; the browser consent control remained off, so no Gemini call occurred.

The browser is wired to the owner-run API at `127.0.0.1:8000`, which is an older process: it still returns the legacy excerpt template for new local answers. The current frontend now replaces that known legacy template with a concise source-aware prompt. The current source implementation returns `The document says:` and the targeted retrieval tests pass; the updated backend has not been verified through this browser process. Console network errors include gated `/schedules` and `/scraping-runs` responses (503), a development HMR WebSocket refusal, and a blocked cross-origin attempt from the frontend to port 8015. Do not treat these as successful route activation.

Latest final regression: 1,232 backend tests passed with 12 dependency/deprecation warnings; 116 frontend tests passed across 16 suites; production build, Python compilation, `pip check`, and `git diff --check` passed. No Gemini/ScraperAPI calls, migrations, scheduler activation, or production discovery occurred in this pass. Tasks 3?6 remain incomplete: Truelancer public retrieval is owner-authorized, while its backend runtime gate remains independently controlled, the current app backend must be restarted to validate the updated backend through the UI, Gemini remains opt-in (the browser preference is currently off), and previously gated routes remain unavailable.

## AI agent foundation Batch A local checkpoint (2026-12-16)

The local-only Batch A foundation adds a closed typed action registry, deterministic intent routing, a mockable but unwired structured-planning boundary, trusted-context policy evaluation, and a read-only execution boundary integrated with persistent chat. Only scoped opportunity search and activity summary may execute when a scoped retriever is present; mutation, marketplace discovery, scheduler, pricing, deal closure, and multi-step execution remain unavailable or gated. Focused agent/chat/provider-contract tests passed (117 across four files); the full backend regression passed (1,287 tests, 12 warnings). Python compilation, `pip check`, and `git diff --check` passed. The test harness isolated provider and Supabase credentials, so no hosted database or provider calls occurred. No environment, scheduler, or external communication operation occurred. See [AI_AGENT_ARCHITECTURE.md](AI_AGENT_ARCHITECTURE.md) for the catalog, security model, examples, and Batch B dependencies. This checkpoint does not revise the completion status of Tasks 3–6 or imply production readiness.

## AI agent Batch B local checkpoint (2026-12-16)

Batch B adds organization-scoped versioned action and automation policies, durable approval/execution/audit records, bounded recovery controls, and shared full-page/floating assistant review UI. The persisted runtime is opt-in through `AGENT_ACTION_PERSISTENCE_ENABLED` (default false). Only the two verified read-only Batch A handlers can execute. Approval queues work for the original requester to resume, so an approver's broader role cannot widen data retrieval. Mutations, external dispatch, marketplace discovery, and scheduler execution remain unavailable.

Candidate migrations `20261216_17_agent_action_policies.sql` and `20261216_18_agent_execution_ledger.sql` are local-only proposals and were not applied to hosted Supabase. Their SHA-256 hashes are `639F94EA64CA73622A5CBE206443AA88EA1630575BEADCD362C5CC54D1789A47` and `8346552EEFA7630D41F9751C67E61860D04EE47EF08875517559645CFDF25FF2`, respectively. Final local regression: 1,294 backend tests passed with 12 dependency/deprecation warnings; 134 frontend tests passed across 18 suites; production build, Python compilation, `pip check`, and `git diff --check` passed. The disposable PostgreSQL 17 migration/workflow/concurrency/restart rehearsal passed. No hosted verification is implied. Playwright was not installed, so the assistant panel behavior was checked with React component tests. Batch C requires review of this report and separate approval for hosted migration execution and any future handlers.

## AI agent Batch C1-C3 local checkpoint (2026-12-16)

The existing registry is connected to tenant-scoped opportunity, qualification, intake, and platform capability services. Ranking reads saved qualification evidence and supports typed status, technology, service, priority, attention, and currency-qualified budget filters; amounts without a currency prompt for clarification, and non-Admin results are restricted to assigned opportunities. Qualification evaluation remains Admin-only and requires the approved atomic persistence RPC, a valid enabled versioned organization configuration, durable approval, and idempotency. The owner has authorized bounded public Truelancer retrieval through ScraperAPI; agent-triggered discovery still requires the backend server gate and an enabled organization action policy. Private intake remains scoped and review-only. Platform comparisons require an enabled organization outcome ledger. Both assistant surfaces render typed action results through their shared panel.

Focused C1-C3 tests: 108 passed. The disposable PostgreSQL 17 rehearsal passed the approved local chain and migrations 17/18, plus approval, role/tenant, rollback, concurrency, idempotency, claim, and restart assertions. Hosted database state was not accessed. See `AI_AGENT_ARCHITECTURE.md` for action availability and boundaries. This checkpoint does not start Batch D or activate production qualification, marketplace discovery, scheduling, or external communication.

## AI agent Batch D local checkpoint (2026-12-16)

This entry supersedes the earlier note that Batch D had not started. Batch D connects the trusted agent runtime to existing scoped assignment, communication, follow-up, reminder, and escalation services. The registry contains 55 action identifiers and 39 scoped handler binding points; an action is executable only when its persistent service graph, organization policy, approval record, and feature gates all pass. Added bounded batch round-robin assignment, follow-up editing with optimistic version checks, internal reminder resolution, and explicitly authorized escalation routing to Admin, Team Manager, or Employee recipients. External dispatch and unattended scheduling remain disabled; bounded Truelancer retrieval is owner-authorized and requires backend provider/server gates.

Local-only candidate migrations 19–21 cover reminder resolution, follow-up task editing, and Team Manager escalation authorization. Their SHA-256 values are `0CA0F914559607C21D27946FF11B8434A49AF82F297B86CB6B308BFA7572F6CE`, `2FC94A0CD6237C24EC8A607625A3BB237B31F73A6D731C426E590C98A77BB751`, and `4E3DBDCC8BF969ECE78027A12A0720C04F243E27E2697058CEFB6D110215A157`. The disposable PostgreSQL 17 chain/workflow/concurrency/restart rehearsal passed and reported `HOSTED_DATABASE_ACCESSED=False`; none of these candidates was applied to hosted Supabase.

Final local verification: backend 1,369 passed (12 warnings); frontend 136 passed across 18 suites; production build, Python compilation, dependency consistency and whitespace checks passed. Playwright is not installed in the frontend workspace, so component tests were used for the assistant action panel. Hosted action persistence remains opt-in and candidate-schema dependent; no production dispatch, discovery, scheduler, hosted writes, or Git operations occurred. Batch E remains pending owner review of Batch D.

Re-verified on 2026-12-17: the complete backend suite passed 1,370 tests; the frontend suite passed 136 tests in 18 suites; production build, Python compilation, `pip check`, and `git diff --check` passed. The backend run includes the worker-only due follow-up regression, which confirms single processing without external dispatch. Playwright remains unavailable because it is not installed. No hosted services, provider calls, external communication, scheduler, or Git mutations were used.

### Batch E proposal, negotiation, deal lifecycle, and analytics update (2026-12-17)

This later local checkpoint supersedes the preceding “Batch E remains pending” status. It connects existing proposal/pricing/negotiation/deal services to the agent registry, adds user-supplied proposal objectives and milestones using existing JSONB version storage, records counteroffers for internal review, and exposes audited proposal decisions plus explicit close/reopen deal requests through durable approval. It adds bounded analytics filters and evidence-derived internal recommendations. No hosted data, hosted migration, provider, scheduler, external communication, or Git state was changed. Candidate migration 22 is local-only and has not been applied to hosted Supabase.

Verification on 2026-12-17: full backend 1,402 passed (12 warnings); frontend 137 passed in 18 suites; production build, `compileall`, `pip check`, and `git diff --check` passed. The disposable PostgreSQL 17 rehearsal through migration 22 passed, including atomicity, idempotency, authorization, concurrency, and restart persistence; it reported `HOSTED_DATABASE_ACCESSED=False`. Registry catalog contains 73 action IDs. Playwright is not installed, so browser automation was not available. Persistent agent execution remains disabled by default and depends on the locally rehearsed candidate schema and organization-level policy. External discovery, client dispatch, and scheduler execution stay disabled.

### Batch F — workflow planning and orchestration (2026-12-17)

Batch F extends the existing agent action system with local natural-language workflow templates, validated dependencies/conditions/output bindings, a durable workflow coordinator, per-step ledger links, history and recovery controls, and a shared assistant progress panel. Six template families cover discovery/qualification/prioritization, qualification/assignment/draft preparation, reply/follow-up, proposal/pricing review, deal review, and daily/weekly reporting. Unavailable, unauthorized, incomplete, or operationally gated actions prevent workflow start. Previews show scoped affected-record summaries and expected consequences. Explicit conversational continuation references resume one requester-owned saved workflow; ambiguous references perform no execution. The default runner is explicit and synchronous, not an unattended scheduler. Independent ready read-only steps may execute with a maximum concurrency of two; dependencies and mutations remain serialized.

Candidate migration `20261217_23_agent_workflow_orchestration.sql` is local-only and adds private workflow/step/event persistence with RLS, service-only reads, service-only RPC execution, state/version/lease checks, bounded payloads, action-ledger linkage, approval pauses, cooperative cancellation, retry, exact request idempotency, and tenant/active-membership validation. It has not been applied to hosted Supabase. The feature remains opt-in via `AGENT_ACTION_PERSISTENCE_ENABLED` and `AGENT_WORKFLOW_PERSISTENCE_ENABLED`; no production activation has occurred.

Local focused verification passed: 107 agent/workflow/domain-action tests before the final continuation additions; the final focused workflow suite passed 12 tests. The complete disposable PostgreSQL 17 migration-chain rehearsal through candidate migration 23 passed, including workflow transaction rollback, exact/idempotent create, concurrent same-key creation, changed-payload conflict, cross-organization denial, single-lease concurrency, approval/cancel/retry transitions, linked action completion, and persistence after database restart; `HOSTED_DATABASE_ACCESSED=False`. Candidate migration SHA-256: `38191C71F2D7173119F46BE89508F20A3D05D85574C8B42F3B49CC8752C1622C`. Final regression: 1,414 backend tests passed (12 warnings); 140 frontend tests passed across 18 suites; optimized production build (139.26 kB gzipped main JavaScript, 10.32 kB CSS), Python compilation, `pip check`, and `git diff --check` passed. Playwright is not installed, so the shared full-page/floating assistant panel is covered by React component tests, not browser automation. No hosted writes, external provider requests, scheduler activation, client dispatch, Git mutations, or Batch G work occurred.

### Batch G — durable automation foundation (2026-12-17)

Batch G adds local candidate automation persistence and a gated worker over the existing action and workflow systems. The configuration, durable run ledger, event outbox, leases, audit history, bounded retry and authorization revocation checks passed the disposable PostgreSQL 17 full-chain rehearsal through migration 24. Candidate migration `20261217_24_agent_automation_engine.sql` SHA-256 is `13829EC749BCD48B4A061612F7C36750F999696ED646C5AA38136AF90F07C9C2`; it is not hosted-applied. All automation worker and persistence flags default off. Only the workflow-completed application event producer is wired; other business event producers, fine-grained configuration controls, natural-language assistant configuration and hosted activation remain outstanding. No hosted write, scheduler activation, external provider call, or Git mutation occurred.

### Batch G completion update ? 2026-12-17 (local only)

This update supersedes the earlier Batch G summary. Candidate migration `20261217_25_agent_automation_domain_outbox.sql` adds atomic triggers for intake creation/linking, qualification, assignment, inbound replies, follow-up changes, proposal review, and deal updates. Discovery completion/failure events are published by the authenticated discovery path only when `AGENT_AUTOMATION_EVENT_LEDGER_ENABLED=true`; the default is false. Event payloads contain references and lifecycle metadata, not project/message content. Workflow-originated mutations are excluded from the outbox to avoid recursive jobs.

The Automation Settings page now displays live organization configuration sources and provides bounded Admin controls for timezone, quiet hours, run budgets/concurrency, disabled schedule definitions, and manual follow-up policy. The assistant planner recognizes schedule, pause/resume, and follow-up configuration language, asks for missing details, and saves schedules disabled. Enabling background work, running marketplace discovery automatically, external client communication, and scheduler activation remain separately gated. Follow-up policy action execution requires trusted Admin scope, durable approval and idempotency.

Migration 25 and all related DB changes are rehearsal-only; no hosted database was accessed or changed. Full local regression/rehearsal outcomes are recorded in the completion report for this batch.

Final local Batch G verification supersedes earlier counts: 1,453 backend tests passed (12 dependency/deprecation warnings), 149 frontend tests passed across 19 suites, production build passed (146.21 kB gzipped JavaScript; 10.47 kB CSS), Python compilation, `pip check`, and whitespace validation passed. Candidate migration 25 passed a disposable PostgreSQL 17 full-chain rehearsal; SHA-256 `2BD1DACDB8843529502BBF89242408EFAF41EFD73F0368A2227F6CDCB5AB071B`. Hosted activation remains pending owner review/approval. No integrated browser runtime was available for the Batch G panel in this verification.

### Batch H verification checkpoint (2026-12-17)

H3 source/migration review is complete locally. Migrations 17-25 are dependency ordered and locally rehearsed, with hashes and a read-only hosted preflight/postcondition query plan in `README/AI_AGENT_ARCHITECTURE.md`. No hosted access or migration was performed. The optional global function default privilege candidate remains separate and unapplied. H1/H2 are pending: this machine is Windows 10 Pro build 18362, below Docker Desktop's current Windows 10 22H2/build 19045 requirement, with 7.8 GB RAM and about 1 GB available. Hardware virtualization is enabled, but WSL/Docker/Supabase CLI are absent and the current shell is not elevated. Owner authorized local prerequisites, but OS update, administrator action, restart, and Docker terms acceptance require manual intervention. The existing PostgreSQL Windows service was left untouched. Do not count component tests or SQL-only event materialization as an authenticated full application worker/browser run.

## Batch I activation status (2026-12-18)

Owner confirmation permits bounded public Truelancer listing retrieval through ScraperAPI. Local `.env` and the Render Blueprint enable the one-shot Admin discovery route (maximum three pages) and atomic qualification API routes. The platform UI and agent share backend readiness; there is no separate frontend discovery feature flag. Readiness requires the approved ScraperAPI provider/key, Supabase URL and service-role configuration, private-intake RPCs, and an authenticated active Admin. A fresh local readiness check reported available at three pages without printing credentials; this is not a live request or production deployment test.

Immediate discovery supports technology and budget/currency filters and persists valid results to private intake before display filtering. The existing owner-provided live ScraperAPI extraction (15 listings) and prior synthetic hosted persistence test are separate evidence. No new provider request or hosted write occurred for this checkpoint. No direct HTTP fallback is enabled.

Persistent scheduled discovery, AI-triggered durable workflows, and unattended execution remain disabled: candidate migrations 17-25 are not hosted-applied, persistence/worker flags remain off, and a persistent worker-capable runtime is not verified. The legacy global scheduler remains off. External communication remains draft-only pending a delivery adapter/account and separate owner approval. Deployed Render variables, CORS/Auth redirects, organization policies, and real qualification configuration remain unverified or unchanged.

For the single consolidated owner-action list and exact launch configuration, see [Batch I activation and owner handover](TECHNICAL_DOCUMENTATION.md#batch-i-activation-and-owner-handover-2026-12-18). No deployment, hosted migration, live request, or external communication was performed in this local implementation pass.

### Task 4 automatic qualification checkpoint (2026-12-19)

This is the current local implementation status for automatic initial qualification. Discovery persists valid Truelancer listings to private organization intake first, screens them against the current tenant rubric, and promotes only eligible records matching requested filters when every required server gate is enabled. Complete verified evidence yields a persisted score/priority through the initial-only RPC; incomplete evidence remains pending with a separate preliminary range/rank. Manual results and qualification history are preserved. Migration 27 is locally rehearsed through the complete disposable PostgreSQL 17 chain but remains unapplied to hosted Supabase. Hosted backup restorability and the current hosted rubric/version were not independently verified in this pass. New promotion/initial-qualification flags remain false in example/Blueprint configuration. No hosted migration, data write, or live listing request occurred.

### Task 5/6 shared query-routing correction (2026-12-19)

The chat lifecycle now plans factual attribute requests before sensitive-action escalation. Saved budget, technology, qualification, and deadline facts remain read-only; explicit commercial commitments or changes still require escalation. Simple authorized opportunity lists preserve the registered read-action plan, complex queries retain structured local retrieval, and deal-pipeline records are separated from business-pipeline analytics. Final local regression after these shared changes: 1,495 backend tests passed (12 existing dependency/deprecation warnings); 157 frontend tests passed across 19 suites; production build, Python compilation, `pip check`, and `git diff --check` passed. No authenticated browser acceptance against a freshly restarted owner runtime was performed in this correction pass.

### Assistant request reliability correction (2026-12-19)

The intermittent local-answer failure came from a recursive persistence wrapper in `ChatService`: it called itself instead of the response persistence method, eventually raising `RecursionError`; the API converted this to a generic service error. The wrapper now persists once. Structured retry keys reuse the same conversation and message IDs, changed-payload reuse returns HTTP 409, and a retry after a timeout reuses the saved user turn. The UI retains the failed prompt, reuses its request key, and avoids a duplicate optimistic user message. Timeout errors return an actionable, sanitized response, while server logs retain only exception type metadata.

The query-routing correction also narrows short field follow-ups to an immediately preceding sourced record, preserves organization-wide ranking, prevents a zero-result application count from falling through to stale Knowledge Base sources, and supports local-time discovery summaries using the organization timezone. Approved-unassigned queries return an exact empty result without calling assignment lookup; unknown employee workload remains unknown instead of becoming zero. `summarise`/`summarize` and `todays`/`today's` discovery wording are recognized. Candidate migration 28 and production worker/scheduler activation remain gated.

Pending frontend backlog: comparison answers that contain raw Markdown tables should render as accessible tables in both assistant surfaces, with a readable narrow-screen layout. This was recorded but not implemented in this correction.

The current local backend process predates these source edits, and the available Playwright context is signed out. Component/API tests cover the shared full-page and floating assistant behavior, but authenticated browser acceptance against the updated runtime remains pending a backend restart and owner sign-in. No hosted data, external provider or messaging service was accessed.

### Tasks 5–7 coordinated implementation checkpoint (2026-12-19)

This checkpoint records local implementation only; it does not expand the approved roadmap. Task 5 now has an optional Gemini function-calling planner adapter over the existing provider and registry, with proposals validated locally; local scoped retrieval remains authoritative for private facts. Task 6 continues to use durable workflow, action, policy and approval services, with no unverified actions made executable. Task 7 has bounded provider-request reservations and one-time schedule consumption in candidate migrations 29–30, plus local worker/recovery and schedule code paths. Regression coverage and the full disposable PostgreSQL 17 rehearsal through migration 30 pass.

Acceptance remains incomplete: authenticated browser acceptance against the new code, Python worker execution against a Supabase-compatible runtime, hosted migration review/application of 28–30, hosted worker recovery/authorization verification, and any required company approval for private-data external processing remain outstanding. All unattended-worker, scheduler, event-ledger, provider-budget-ledger and durable execution flags remain false in the launch template. Render's free compute does not provide free background workers/cron services; persistent unattended processing therefore requires verification of an already-authorized worker host or separate cost approval. No paid plan or hosted activation was used here. Continue only after these prerequisites are reviewed; do not mark Tasks 5–7 production-ready based on unit tests or SQL-only rehearsal.


### Task 5–7 final local verification checkpoint (2026-12-19)

A backend regression found that an unavailable application-data retriever returned before approved Knowledge Base retrieval. The service now attempts authorized local Knowledge Base retrieval first and reports the application-service failure only when no approved source answers the request. This preserves fail-closed behavior for application data and does not send Knowledge Base content to Gemini. A separate frontend automation-panel test had a missing test closure that nested the provider-budget test; its structure is corrected.

Final local checks after these corrections: `C:\Python313\python.exe -m pytest -q` — 1,517 passed, 12 existing deprecation warnings; frontend — 159 passed in 19 suites; production frontend build — successful; Python compilation — passed; `pip check` — no broken requirements; `git diff --check` — exit 0 (Git emitted existing LF-to-CRLF working-copy warnings). The assistant-focused subset passed 112 tests. The disposable PostgreSQL 17 rehearsal through migrations 17–30 passed, including concurrency, transaction rollback, authorization/idempotency and restart checks; it did not access hosted Supabase.

Authenticated browser readiness was inspected without submitting messages or changing hosted records. The signed-in frontend at `127.0.0.1:3012` received HTTP 200 from local API reads, and `/chat/status` reported generation available with consent required. However, the backend process on port 8000 started at 19:22, before `backend/src/chat/service.py` was last edited at 20:57. It therefore does not prove the latest source is running. Restart that backend before authenticated assistant acceptance. The observed automation status was worker disabled, action/workflow persistence disabled, no organization jobs; this is only the pre-restart process state.

Tasks 5–7 remain locally implemented but not accepted as production-ready. No live Gemini or ScraperAPI calls, hosted database access, external dispatch, scheduler activation, hosted migration, Git mutation, or deployment occurred in this checkpoint. Candidate migrations 28–30 remain unapplied and require owner review/approval; the actual Python worker has not been exercised against a Supabase-compatible runtime. See the local rehearsal instructions above and obtain an always-running worker-host/cost decision before unattended operation.


#### Local browser CORS follow-up (2026-12-19)

After the owner restarted Uvicorn, process 24168 was confirmed newer than `backend/src/chat/service.py`. The browser then exposed the actual remaining runtime issue: `FRONTEND_ORIGINS` allowed ports 3000 only, while the running UI is `http://127.0.0.1:3012`; browser preflights failed with no `Access-Control-Allow-Origin` response and the UI returned to sign-in. Added only the exact loopback origin `http://127.0.0.1:3012` to the local `.env` allowlist. A fresh `TestClient` preflight against the imported application returned HTTP 200 and the exact allowed origin. The already-running process must reload this setting. An attempt to restart that process from this environment was rejected by command safety policy (`blocked by policy`); owner must restart in its owning terminal and sign in again if needed. No wildcard CORS was introduced. Authenticated assistant browser acceptance remains pending.

#### Gemini planner correction and Task 5-7 status (2026-12-19)

The actual Gemini planner request was rejected because the provider payload paired `allowedFunctionNames` with `AUTO` function-calling mode. The adapter now omits that incompatible field, keeps the declared callable set bounded to the single ScrapeScout proposal function, and validates proposal limits locally. One live zero-retry synthetic request then proposed the registered `opportunities.search` action; it did not execute the action or expose business records. Focused provider/agent/chat regression passed 161 tests (two dependency/deprecation warnings). This provider-level pass does not verify the running UI: the backend process must load the corrected source before authenticated browser acceptance.

Tasks 6 and 7 are **not complete**. Their code and local SQL rehearsal exist, but candidate migrations 28-30 are not hosted-applied; persistent execution/event/worker flags and scheduling remain disabled; and a real Python worker has not been integrated against an isolated Supabase-compatible runtime. Before unattended use, complete authenticated browser acceptance, local integrated-worker execution and restart/concurrency/recovery checks, hosted migration review and approval, security postconditions, organization policy setup, and confirmation of an always-on worker host and its cost. No production readiness is claimed.

Final local regression after the provider and prompt-routing fixes: backend 1,525 passed (12 existing deprecation warnings), frontend 159 passed across 19 suites, production build succeeded, Python compilation and `pip check` passed, and `git diff --check` passed. The live Gemini adapter-level function-selection request succeeded with one synthetic prompt and no retries. The authenticated UI test then exposed negative-context misrouting to an opportunity lookup; local parsing and the agent execution boundary now prevent it, but the browser session expired before retesting. The currently running backend predates those final changes, so authenticated full-page/floating acceptance still needs a restart, sign-in, and retest.

After the owner restarted the backend and signed in, the final negative-context case and one ordinary synthetic prompt were verified through the live authenticated application. Full-page and floating `/chat` requests each returned HTTP 200, `generation_status=generated`, and `agent_plan.planner=gemini`; neither response had sources or an execution receipt. The negative-context prompt no longer returned a business record. Both generated responses persisted after refresh and were shared between the full-page and floating interfaces. This closes the outstanding Gemini app-generation check for these harmless prompts only. Task 6/7 remain incomplete: action execution/history panels report unavailable, hosted migrations 28-30 remain pending owner review/approval, and the worker/scheduler are not activated or integrated against a compatible persistent runtime.

### Final AI Assistant module coverage checkpoint (2026-12-20)

The module-to-action matrix in `README/AI_ASSISTANT_MODULE_COVERAGE.md` now covers all 16 requested modules, with action IDs, natural-language examples, authorization/approval and feature gates, local integration test references, and truthful dependency limits. The current registry contains 84 typed actions. The two formerly unbound automation actions now bind to the existing versioned state handler and durable enqueue RPC; a queued status is never treated as completed worker execution. The assistant still does not manage team invitations/roles/skills, platform outcome analytics remains optional-ledger dependent, and provider request budget is not ScraperAPI account credit balance.

The assistant viewport was fixed and checked in the authenticated browser at 1280x900, 390x844 and full screen. Page dimensions stayed within the viewport; message history remained the independent scroll container and the composer stayed visible. The owner restarted the backend after current edits and authenticated read-only page initialization returned HTTP 200. No business mutation or new external provider request was made in browser acceptance.

Final local checks: backend `pytest -q` 1,593 passed (12 existing warnings); frontend 199 passed in 20 suites; production build, Python compilation, dependency check, OpenAPI uniqueness check and bundle secret scan passed. Candidate migration 36 for server-persisted conversation rename/delete was rehearsed through the disposable PostgreSQL 17 chain but remains hosted-unapplied. Hosted migration activation, external email delivery, provider-specific live workflow execution and worker availability remain distinct owner/runtime prerequisites; this is not a production-readiness claim.
# Integration stabilization update — 2026-12-20

Local implementation now includes feature-gated multi-Admin invitation/promotion support, organization-serialized last-Admin protection, a shared policy-gated Resend service, invitation delivery status/manual fallback, recipient-controlled internal notification email, and persistent notification status presentation. The forward-only candidate is `migrations/20261220_37_multi_admin_email_delivery.sql`; it is not hosted-applied. The candidate also adds qualification-review and workflow-summary notification event types with recipient rules. Existing communication, proposal, follow-up, assignment and deal services continue to use their existing authorization and external-send gates.

Before production activation, the owner/database administrator must review migration 37 and its locally rehearsed hash, take and verify an application-scoped backup/restore point, run the read-only preflight and `tests/database/multi_admin_email_delivery_postconditions.sql`, then explicitly authorize hosted execution. Separately verify the Resend sender domain, suppression/recipient-consent policy, exact HTTPS frontend callback, and backend-only provider variables. Keep `MULTI_ADMIN_MANAGEMENT_ENABLED`, `INVITATION_EMAIL_DELIVERY_ENABLED`, `INTERNAL_NOTIFICATION_EMAIL_ENABLED`, and `EXTERNAL_EMAIL_DISPATCH_ENABLED` false until their dependency and policy checks are approved. No real email or hosted database write was made in this batch.

The Assistant's existing assignment, communication draft/dispatch, follow-up, proposal, negotiation and reporting actions remain registered and use the existing service contracts. Natural-language invitation creation is not enabled through the Assistant: its manual fallback is a single-use bearer link, and returning that capability through the durable action ledger would retain it in action history. Admins can create/retry invitations through the authenticated Team UI, which returns the link only in the initiating response. Invitation delivery-status visibility and a safe assistant handoff remain an integration limitation for a follow-up review; no privilege escalation or token history was added.

## Communication draft and reviewed-dispatch update (2026-12-24)

Implemented locally: authenticated capability status at `GET /communications/delivery-status`; explicit draft-only initial outreach; selected email template preview and subject editing in the Communications page; Admin-confirmed dispatch of a saved, verified, non-opted-out email draft when provider and server gates are active; stable draft-scoped idempotency; provider-acceptance versus delivery wording; and confirmed outbound state that permits manual follow-up creation. The Assistant now persists an email-channel draft without sending. Drafts remain available when live delivery is unavailable.

Focused verification: 116 backend tests across communication, agent outreach, Resend configuration, invitations, notifications, and scoped repository adapters passed; 14 `BusinessModulePage` frontend tests passed. The new dispatch integration used a synthetic adapter only. No actual email was sent. The earlier 3-test failure in `test_teams_router.py` was traced to incomplete test environment isolation: `.env` feature gates could be loaded on import. The test harness now forces team/workforce/email gates off and clears Resend test credentials; the focused suite then passed. Final consolidated regression is still required before handoff.

No hosted database changes were made. Candidate migration `20261220_37_multi_admin_email_delivery.sql` is unchanged and remains hosted-unapplied. Invitation/admin workflows requiring its schema remain gated. The Render Blueprint now documents the deployed frontend callback and retains every email gate off; this source edit was not deployed. Before real delivery, separately review/apply migration 37 if approved, verify the Resend sender domain and suppression policy, configure backend-only provider settings, review organization policy and recipient authorization, and approve a safe test recipient. Free-tier provider acceptance and inbox delivery must be distinguished. Persistent hosted business workflow integration, unattended scheduling, and end-to-end browser testing against authorized hosted records remain outside this local test evidence.

### 2026-12-25 functional integration checkpoint

Implemented local corrections for the qualification and communication blockers identified in the review. The production middleware now admits only the authenticated delivery-readiness route and the Admin-only saved-draft dispatch route; unreviewed communication paths remain unavailable. Qualified Leads has a responsive criteria panel and an Admin-only, sequential evaluation action for loaded pending records that uses the existing persistent evaluator and reports only confirmed saved outcomes. Project-level AI handoffs on qualification, assignment, knowledge, communications, follow-ups, deals, and proposals prefill the existing assistant for user review; navigation does not execute the prompt. Local frontend startup now defaults to loopback port 3012 and the API defaults to loopback backend port 8000, with explicit app-scoped overrides.

The source-level route and UI tests pass, but the backend currently listening on port 8000 was observed returning 503 for the two repaired routes, consistent with a process started before the middleware change. Restart the local backend before browser acceptance. No external delivery, live provider request, hosted write, migration, worker activation, or deployment was performed. The remaining modules in this roadmap still require their own authenticated, persistent end-to-end acceptance; these corrections do not establish complete production readiness.

### Notification email preference route correction (2026-12-25)

Authenticated `GET /notifications/email-preference` and `PUT /notifications/email-preference` are now exact entries in the middleware's validated route set. They remain bound to the active request context: the request body accepts only the enabled boolean, and the persistent adapter sends the trusted organization ID and current recipient user ID to the existing preference RPCs. A stored `false` is a valid opt-out, not a persistence error. Notification errors no longer claim that a migration is missing. No migration, Supabase permission, environment setting, sender identity, or hosted record was changed. The Resend testing sender remains `onboarding@resend.dev`; provider requests in this correction are mocked.
