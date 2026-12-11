# Team Contributions

This document records planned ownership and observed work in the integration checkout. A branch contribution is not, by itself, proof that a feature is production-ready.

## Members and responsibilities

| Member | Responsibility | Observed contribution | Remaining responsibility |
|---|---|---|---|
| Member 1 — Project owner/integration coordinator | Backend foundation, identity, organization and team coordination, shared contracts, security review, integration and release preparation | Supabase Auth/JWKS foundation; membership and RBAC work; route-security gates; cross-member API integration; migration and database-hardening proposals; local synthetic app and final integration tests | Obtain fresh database-owner catalog review and approvals; complete approved persistent migrations/adapters; staging and production review; decide remaining team, privacy, provider and commercial questions |
| Member 2 — Tanuja Joshi | React frontend, reusable components, navigation, feature screens, API wiring and frontend tests | Selectively integrated frontend contribution including dashboard/workspace UI, projects, scraping activity, exports, settings, authentication presentation and shared visual patterns; frontend tests/build | Complete remaining lifecycle screens and browser validation; align screens with only verified APIs; retain unavailable states until backend activation is approved |
| Member 3 — Tanvi Navale | Discovery, platform framework, source research, opportunity normalization and Company Knowledge Base | Multi-platform capability framework and normalization work; Truelancer improvements; Knowledge Base document processing, models, services, repository/router and review-only schema/Storage proposals | Qualification API contract/service remains absent; platform persistence and manual intake depend on approved ownership/retention decisions; Knowledge Base persistence, Storage and review workflow need database and staging approval |
| Member 4 — Shreya Chougule | Business operations: assignments, communication, follow-ups, deals, proposals and negotiation | Six service modules, trusted-context/authorization contracts, tenant test adapters, provider/notification contracts, scoped runtime and synthetic workflow coverage | Durable tenant repositories, atomic transactions, approved eligibility/pricing/recipient policies and staging validation remain outstanding |

### Attribution note

The older requirements DOCX lists Shreya Chougule as team leader and Shreya Shete, Tanuja Joshi and Tanvi Navale as team members. The later coordination plan assigns Member 1 to project ownership/integration, Member 2 to Tanuja, Member 3 to Tanvi, and Member 4 to Shreya Chougule. The source records do not make the identity mapping of all four role slots fully consistent (including whether the leader also owns Member 4's module). This document therefore attributes delivered artifacts to the workstream/PR evidence above and does not invent a one-to-one member-number/name mapping beyond the explicit coordination assignments. The roster should be reconciled by the team before final external credit is published.

## Shared work and integration

Shared contributions include contract review, cross-module tests, route and authorization review, test configuration, security proposals, frontend/backend compatibility work and this integration branch. The project owner owns shared integration points; changes from feature branches were reviewed and integrated selectively rather than treating mergeability as proof of compatibility.

An older `Source Research.md` task sheet names an assignee “Shree” for the initial scraper task, while the later coordination plan assigns current work to the four members above. The old note does not establish which current roster member that name refers to, so this document does not use it to reassign credit. Truelancer and extraction contributions are described by the later observed module/PR work instead.

Testing responsibility is shared: each module owner supplies focused tests; the integration owner runs cross-module and full-suite checks. Current Task 8 local evidence is 957 backend tests and 92 frontend tests passing, plus a successful production frontend build, Python compilation, and dependency check. These are repository-local results, not staging or production validation.

## Pending handoffs

- Database owner: refresh live catalog facts, review migration drafts, approve a staging baseline and authorize any staging/live change separately.
- Product/company owner: resolve the open opportunity ownership/retention, employee eligibility/capacity, team scope, privacy, pricing-review authority and notification-recipient decisions in the decision registers.
- Member 2/frontend owner: complete remaining lifecycle interaction screens and browser verification against the isolated demo and, later, an approved staging API.
- Members 3 and 4: preserve their service contracts while implementing durable adapters only after schemas, transactions, authorization and provider approvals are settled.

## Current integration update (2026-12-10)

Later owner-approved work supersedes the older pending statements above about all persistent adapters and hosted integration being absent. The current worktree contains Supabase-backed repository/runtime integration, tenant-scoped route activation, private Knowledge Base handling, assistant persistence, and frontend screens wired to the registered APIs. Tasks 4 and 5 continue to be verified locally; this update does not attribute a contributor or claim full browser/hosted validation. Remaining capability gaps are team membership/invitation/availability writes, production qualification activation, gated live discovery, unsupported platform outcome metrics, external message dispatch, and scheduler execution. These remain gated or unavailable pending their documented contract, provider, and release conditions.
