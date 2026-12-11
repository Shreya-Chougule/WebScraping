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
4. **Member 3 discovery and knowledge:** platform capability framework, normalization and Truelancer work; Knowledge Base processing and service/router code. Main production route families remain gated pending persistence/security review.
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

Potential work includes more discovery adapters, approved qualification/scoring, durable tenant-owned notifications, persistent team administration, background job execution, analytics, and expanded assistant workflows. Skills-based matching remains deferred. Do not introduce a second AI classification layer or treat proposal acceptance as deal closure.

See [TEAM_CONTRIBUTIONS.md](TEAM_CONTRIBUTIONS.md), [TECHNICAL_DOCUMENTATION.md](TECHNICAL_DOCUMENTATION.md), and [REQUIREMENT_ANALYSIS.md](REQUIREMENT_ANALYSIS.md). Detailed database, privacy, ownership and approval records remain in the retained supporting proposals listed by the technical document.

## Current integration checkpoint (2026-12-10)

This checkpoint supersedes the earlier phase-status table above where it conflicts with later implementation evidence. Tasks 1–3 are recorded complete by the project owner. Tasks 4–5 have tenant-scoped frontend integrations for the registered APIs and are in focused regression; they are not certified release-complete by this checkpoint. Team administration writes have no approved persistent API, platform outcomes lack an event-ledger schema, production qualification writes remain gated, and Truelancer discovery remains disabled because target-platform permission has not been confirmed. No live provider, hosted database, deployment, or scheduler actions are part of this local integration batch. The next project task is comprehensive end-to-end validation after the owner reviews this implementation checkpoint; do not infer production readiness from component tests or a successful frontend build.



## Task 3–6 local integration update (2026-12-11)

This update supersedes the 2026-12-10 team read-only note only for the Team module: authenticated Admin APIs and UI now expose membership listing, manual invitations, non-Admin role/status changes, Employee availability/capacity, and invitation acceptance through existing audited database RPCs. Focused local tests passed (84 backend, 4 Team-page). No hosted writes/migrations or email delivery occurred.

Tasks 3–6 are not release-complete from this checkpoint. The assistant source/retrieval improvements have local regression evidence, but authenticated browser validation requires restarting the owner-run loopback API, which was still running an older process. A session-level Gemini consent preference awaits the owner's choice; per-message consent remains in force. Truelancer live automation remains disabled because target-platform permission is unconfirmed. Team creation/team-to-member assignment lacks an approved database RPC. Hosted validation of the new team API was not performed. Scheduler, external dispatch, real organization qualification writes and production discovery remain disabled. Complete the final regression and browser validation after the API restarts; retain these boundaries unless their owners approve changes.
## Final local regression and assistant consent update (2026-12-11)

The owner approved a persistent, withdrawable external-generation preference. The full-page and floating assistants now share a preference keyed to the authenticated organization and user; it is stored locally in browser storage, synchronized across both surfaces, and sent as a consent boolean on each request. The backend remains authoritative: only an eligible current prompt may be sent, sensitive prompts are blocked, and internal records, Knowledge Base content, and conversation history are not forwarded. The user can withdraw consent by unchecking the control. This does not enable Gemini by itself; provider availability and server configuration still apply.

Final local regression: 1,229 backend tests passed with 12 dependency/deprecation warnings; 114 frontend tests passed across 16 suites; production frontend build, Python compilation, `pip check`, and `git diff --check` passed. Tests run with provider credentials replaced by empty test-only values, so they made no provider or hosted requests. The loopback API on port 8015 was stopped during the owner's requested restart and was not yet listening at the last check; authenticated browser/API verification of the latest code remains pending. No live provider request or hosted write was made in this batch.

Tasks 3–6 are not certified complete. Automated Truelancer retrieval remains gated pending target-platform permission, and scheduler/dispatch remain disabled. Team creation and team-to-member assignment remain unavailable because the approved schema has no write RPC. The code updates do not change hosted schema or configuration. Task 7 remains excluded.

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
discovery remains gated because provider technical support does not establish
target-platform permission. Scheduler execution and external client dispatch
remain disabled. Latest complete local regression: 1,250 backend tests and 128
frontend tests across 17 suites passed; production build, Python compilation,
`pip check`, and `git diff --check` passed. These results do not substitute for
the expired-session authenticated browser pass or hosted activation checks.

### Final local regression checkpoint (2026-12-11)

After the consent retry was corrected to avoid a duplicate saved/user-visible turn, the complete local suite passed: 1,231 backend tests and 114 frontend tests across 16 suites. The production frontend build, Python compilation, `pip check`, and `git diff --check` passed. Protected API endpoints returned 401 without authentication, OpenAPI showed the chat routes registered, and the loopback sign-in shell had no browser-console errors. Authenticated full-page/floating assistant and hosted persistence checks still require the owner to sign in through the local UI. No Gemini or ScraperAPI request, hosted write, or migration was made in this verification pass. Tasks 3–6 remain incomplete while authenticated browser validation and target-platform permission are outstanding; Truelancer discovery and scheduler remain disabled.

## Authenticated assistant verification and final regression (2026-12-11)

This entry supersedes earlier statements that the authenticated browser session was unavailable. On the owner-provided loopback frontend at `127.0.0.1:3012`, the authenticated full-page assistant and floating assistant both loaded persisted history from the running API, displayed the hydrated `Test doc ? version 1` source, and hid legacy technical notices, raw document excerpts, and UUIDs. One synthetic local-only follow-up was added to an existing hosted conversation under the previously approved test authorization; the browser consent control remained off, so no Gemini call occurred.

The browser is wired to the owner-run API at `127.0.0.1:8000`, which is an older process: it still returns the legacy excerpt template for new local answers. The current frontend now replaces that known legacy template with a concise source-aware prompt. The current source implementation returns `The document says:` and the targeted retrieval tests pass; the updated backend has not been verified through this browser process. Console network errors include gated `/schedules` and `/scraping-runs` responses (503), a development HMR WebSocket refusal, and a blocked cross-origin attempt from the frontend to port 8015. Do not treat these as successful route activation.

Latest final regression: 1,232 backend tests passed with 12 dependency/deprecation warnings; 116 frontend tests passed across 16 suites; production build, Python compilation, `pip check`, and `git diff --check` passed. No Gemini/ScraperAPI calls, migrations, scheduler activation, or production discovery occurred in this pass. Tasks 3?6 remain incomplete: Truelancer automation lacks target-platform permission, the current app backend must be restarted to validate the updated backend through the UI, Gemini remains opt-in (the browser preference is currently off), and previously gated routes remain unavailable.
