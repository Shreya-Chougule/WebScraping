# ScrapeScout Requirement Analysis

## Problem and stakeholders

The original problem is fragmented discovery of relevant software-development opportunities from permitted freelance sources. The expanded approved direction is to support Trident Techserv's business-development workflow while protecting company information and keeping commercial actions under human authority.

Stakeholders include the project owner/integration coordinator, business-development team (primary opportunity consumers), management (analytics), system administrators (source/schedule configuration and monitoring), developers and QA, database owner/operator, Admins, Team Managers, Employees, Viewers, and prospective clients whose opportunity/contact information may be processed. The company owner is responsible for approving company claims, privacy/retention choices, pricing authority, provider use and production activation. The source SRA also names academic and industry mentors; those roles are not implementation or database-approval authorities unless separately delegated.

## Objectives

- Discover and normalize opportunities from permitted sources, while respecting platform terms, access restrictions, rate limits and applicable law.
- Maintain organization-scoped access and auditable assignment and business-development workflows.
- Ground company-facing content only in approved, active knowledge versions.
- Prepare communication and proposals without unauthorized external delivery or commercial commitments.
- Provide truthful UI states for unavailable, synthetic, simulated, failed and completed operations.

## Roles and business rules

| Role | Approved intent |
|---|---|
| Admin | Organization-wide opportunity visibility and approved organization management. Never cross-organization. Sensitive pricing review requires an explicit capability, not role alone. |
| Team Manager | Team-scoped management of validated managed teams. Team membership alone does not grant management authority. |
| Employee | Organization-wide opportunity visibility; permitted personal ownership/collaboration and employee operations. No admin or manager escalation. |
| Viewer | Read-only under the approved contract, except explicitly permitted read-receipt operations. No privileged mutations. |

Other approved rules: membership is the canonical application authorization source; production onboarding is invitation/admin-controlled; no first-user-wins, email-domain or user-metadata Admin grant; no automatic Viewer promotion; canonical projects remain shared with organization-specific opportunity associations; team assignment is accountability, not an opportunity visibility boundary; initial assignment is organization-wide round-robin only when eligibility and capacity are authoritative; unavailable owners retain ownership until authorized reassignment; preserve audit history; platform admin and employee skills are deferred.

## Functional requirements

### Original discovery requirements (FR-1 through FR-12)

1. **FR-1 Source configuration:** Admin-managed sources, enablement, source-specific rules, rate limits and cadence. Production source activation requires source-by-source permission review.
2. **FR-2 Collection:** Scheduled collection where approved; prefer official APIs/RSS where available; only permitted public content, without bypassing login, CAPTCHA or access controls.
3. **FR-3 Relevance:** Configurable keyword/category rules and deterministic Python classification. An older requirement allowed optional AI for ambiguous posts; current approved scope prohibits adding a second AI classifier or external AI call without approval.
4. **FR-4 Extraction:** The original SRA marks title, description, posted date, source and original URL as required; project type, budget, technologies, deadline, client/company and public contact data may be optional depending on the source. Later approved requirements supersede the original “Not specified” string: missing data stays missing/null and is never fabricated; validation must not invent a missing posted date or contact value.
5. **FR-5 Cleaning:** Normalize text, dates, currency, location and category without changing source meaning.
6. **FR-6 Duplicate handling:** Detect URL/title/content duplicates while preserving traceability and provenance; do not silently discard history.
7. **FR-7 Persistence:** Retain approved source configuration, run status and canonical project data with tenant boundaries; persistence is not established by local tests.
8. **FR-8 Daily list/export:** Present date-bounded opportunities and exports from actual backend results; preserve history subject to approved retention.
9. **FR-9 Dashboard:** Project/run summaries, type/source/category/location and budget distributions only where reliable backend data exists; do not fabricate metrics.
10. **FR-10 Search/filter:** Supported filters include project type, technology, location, budget, date range, source and category; unavailable fields are not guessed.
11. **FR-11 Notifications:** Optional in-app/email/Slack notification was an original proposal. Later approved direction requires tenant-scoped authorized recipients; external notifications remain disabled pending approval.
12. **FR-12 Access:** Original Admin/Viewer roles were expanded to Admin, Team Manager, Employee and Viewer with the scope in this document.

### Later approved business-development requirements

1. **Authentication:** Supabase Auth owns credentials; the API validates its access token and resolves active membership. Missing/ambiguous/inactive membership fails closed.
2. **Discovery:** Keep classifier confidence separate from commercial-fit scoring, preserve unknown budget, deduplicate without losing provenance, and expose only approved opportunities to an organization.
3. **Teams/assignments:** Validate organization, employee, team and opportunity relationships; enforce one current responsible owner, authoritative capacity/availability and auditable reassignment; never infer team ownership from request IDs.
4. **Knowledge:** Process within size/resource limits; only authorized reviewers approve; assistant/templates use exact approved versions for the authenticated organization; source content is untrusted.
5. **Outreach:** Verify contacts/provenance, honor opt-out/channel capability/limits/pause, use idempotency and truthful delivery status. Original scope did not message clients; later scope adds preparation/manual workflows, but no real send is allowed in the isolated demo.
6. **Follow-up:** Require confirmed outbound where applicable; cancel only applicable contact/thread follow-ups on replies; respect opt-out, pause and terminal opportunity state; distinguish reminder acknowledgement, notification read and escalation resolution.
7. **Deals:** Validate lifecycle transitions, require explicit authorized Won/Lost closure and reason, retain history; proposal acceptance never closes a deal automatically.
8. **Proposals:** Use decimal pricing validation, explicit pricing-review capability, separation of duties, immutable approved/shared versions and append-only negotiation history; no external proposal send in demo.
9. **Notifications:** Resolve active same-organization recipients individually with event/team/capability checks; never tenantless broadcast.
10. **Frontend:** Show loading, empty, validation, 401, 403, conflict, unavailable and network states; cached UI role data is not an authorization boundary.

## Non-functional and safety requirements

The original non-functional requirements include source compliance/legal review; partial-failure resilience and bounded retry/backoff; a historical target under three seconds for standard filters (not measured or promised); modular sources; data-quality/confidence metadata; maintainability; and access/secret controls. Current additions are production fail-closed auth; tenant isolation; least privilege; auditability; safe file parsing and bounded CPU/memory; no secret exposure; no silent demo/mock fallback; reliable idempotency and database atomicity; accessibility/responsive layout; and tested recovery. No live database writes, external AI, communication, scraping or scheduler activation without explicit approval and staging verification.

## Use-case summary

- Admin reviews organization opportunities and assigns an eligible employee.
- Employee verifies a contact, prepares approved grounded outreach, records only truthful simulated/manual status, and manages a valid follow-up.
- Team Manager acts only within a verified managed team.
- Explicit pricing reviewer requests/reviews pricing under separation-of-duties rules.
- Viewer reads only permitted records and may use only approved read-receipt actions.
- Unauthorized, cross-organization, stale-membership or unavailable-dependency operations are denied rather than silently routed to global data.

## Constraints and acceptance criteria

- Current live schema facts are historical owner-supplied snapshots and require a fresh read-only catalog baseline.
- Tracked SQL is not proof of application; no public migration ledger was identified in the supplied evidence.
- `public.users.hashed_password` was reported NOT NULL with no default; application must not invent a hash or use it to authenticate Supabase identities.
- `ensure_rls` does not create policies or remove grants. Service-role access bypasses RLS and still needs application tenant checks.
- Production `/platforms`, `/knowledge`, and Business Operations route activation remains gated.
- Acceptance requires automated role/tenant tests, migration preflight, staging verification of effective privileges/RLS/storage/transactions, browser workflow verification, rollback evidence and owner approvals.

## Traceability

The older project plan lists `Discovered`, `Qualified`, `Ready for outreach`, `Contacted`, `Responded`, `Discussion`, `Proposal sent`, `Negotiation`, `Won`, `Lost`, `On hold`, `Unresponsive`, `Rejected`, `Expired`, and `Disqualified`. The current Member 4 `DealStage` enum uses `NEW`, `QUALIFIED`, `CONTACTED`, `INTERESTED`, `DISCOVERY`, `PROPOSAL_IN_PROGRESS`, `NEGOTIATION`, `WON`, `LOST`, and `ON_HOLD`. Those are not a settled one-to-one mapping. The owner decision register and tenant schema proposal retain the conflict for explicit resolution; do not infer that proposal sent, interest, or proposal acceptance equals a won deal.

| Requirement group | Primary implementation/evidence | Coverage |
|---|---|---|
| Supabase JWT and membership | `backend/auth.py`, `backend/supabase_jwt.py`, `backend/organization_membership.py`, auth/membership tests | Local mocked tests; live settings/schema not validated in this batch |
| Route/RBAC gates | `backend/route_security.py`, `backend/main.py`, `tests/test_route_security.py` | Local route tests; production database policies remain external |
| Discovery/normalization | `backend/src/platforms/`, platform tests | Local framework; production platform routes/persistence gated |
| Knowledge | `backend/src/knowledge/`, knowledge tests/proposals | Local processing and mocked tests; durable Storage/review pending |
| Business operations | `backend/src/business_ops/`, tenant/combined workflow tests | Synthetic context and repositories; durable atomic persistence pending |
| Frontend | `frontend/src/`, React tests/build | Local tests/build; browser and staging flow pending |
| Local demo | `backend/demo_app.py`, `backend/run_demo.py`, `tests/test_demo_app.py` | Loopback HTTP smoke and API tests; synthetic only |

## Updated integration status (2026-12-10)

The table above is historical and its statements that hosted schema, persistent storage, and registered route families are entirely pending are superseded by the later owner-reported Task 1–3 validation and the current integration reference. In the current local UI, authenticated mode uses tenant-scoped APIs for supported project, analytics, export, notification, qualification, assignment, team-read, Knowledge Base, assistant, and business-operation views. Role and tenant checks remain backend-enforced; component tests are not proof of hosted access control.

This historical checkpoint is superseded by the Batch I status in `PROJECT_ROADMAP.md`: bounded Truelancer retrieval permission is confirmed, and local/Blueprint one-shot discovery and qualification route flags are enabled. The deployed runtime remains unverified. Durable scheduled execution still requires hosted migrations 17-25 and a persistent worker; external communications require a delivery adapter/account and owner approval; platform outcome analytics still require the event ledger. Do not show demo placeholders in authenticated mode or infer successful persistence from a frontend response alone. Review `frontend-backend-integration-reference.md` for current contracts and tests.
