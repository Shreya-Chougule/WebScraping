# ScrapeScout — Project Plan & Team Handover

**Purpose:** This document explains the project's background, current known implementation status, approved requirements, technical direction, constraints, and proposed implementation roadmap. It is the shared reference for all four team members.

**Repository:** https://github.com/Shreya-Chougule/WebScraping  
**Branch:** `main`  
**Last known clean baseline:** `1995f87` — `Fix frontend tests and async update handling`  
**Technology stack:** React, FastAPI, Python, Supabase/PostgreSQL

> **Important:** This document describes the intended project and the last recorded implementation status. Always inspect the actual repository before making technical decisions. A planned feature must not be treated as an implemented feature.

---

## 1. How to use this document

All team members should follow these guidelines:

1. Read the relevant sections before starting an assigned task.
2. Inspect the actual repository, existing implementation, database schema, and tests before proposing changes.
3. Treat the repository as the source of truth for implementation status.
4. Work only within the task or responsibility agreed upon by the team.
5. Preserve existing working functionality. Avoid unnecessary rewrites.
6. Coordinate changes to shared files, database tables, API contracts, and frontend components to prevent conflicts.
7. Review existing migrations before proposing new database changes.
8. Never execute database migrations against the live Supabase project without explicit authorization and review.
9. Never expose, commit, or share credentials, tokens, API keys, or other secrets.
10. Test changes and report results honestly.
11. Update project documentation when implementation decisions or actual project status change.
12. Do not commit or push changes unless the team has agreed that the work is ready.

The roadmap describes the overall direction. It does not authorize implementation of every feature at once.

---

## 2. Project overview

ScrapeScout originally began as an **EDI Web & App Project Discovery Tool**.

Its initial purpose was to discover freelance software-development opportunities from permitted platforms, extract and standardize project information, classify opportunities using Python keyword-based logic, detect duplicates, store the results, and display them in a searchable dashboard.

The project has now expanded into a **business-development and deal-management platform for Trident Techserv**.

The expanded platform should support the business-development process from opportunity discovery to qualification, team assignment, client communication, proposal management, negotiation, and final deal outcomes.

### Main objective

Build a platform that helps Trident Techserv:

- Discover relevant freelance software-development opportunities.
- Identify projects that match the company's services and capabilities.
- Evaluate opportunities based on business and commercial potential.
- Assign qualified opportunities to team members.
- Manage communication and follow-ups.
- Prepare proposals within approved company boundaries.
- Track negotiations and deal progress.
- Measure platform, team, and business-development performance.

The original scraping and discovery foundation must be retained and extended, not discarded and replaced with an unrelated application.

### Intended clients

The platform should consider opportunities from both:

- Startups and product founders.
- Established businesses and organizations.

Neither category should receive automatic preference. Individual opportunities should be ranked according to their own suitability and commercial potential.

The system should support opportunities from companies based in India, the UK, the US, and other relevant markets.

---

## 3. Company profile and service alignment

**Company:** Trident Techserv  
**Website:** https://tridenttechserv.com/  
**Location:** Pune, India

The company information supplied for this project describes Trident Techserv as a software engineering company focused on SaaS platforms, AI automation, and digital products. Its stated delivery approach involves an embedded engineering team supporting architecture, design, development, testing, and release.

### 3.1 Main capabilities supplied

**A. Custom SaaS Development**

- Multitenant SaaS applications.
- Microservices architecture.
- CI/CD.
- Node.js, Go, and Kubernetes.

**B. AI-Powered Automation**

- Agentic workflows.
- LLM automation pipelines.
- Private vector retrieval.
- Guardrails and workflow automation.
- PyTorch, LangChain, and VectorDB technologies.

**C. Vertical SaaS Solutions**

- Industry-specific software.
- Fintech solutions.
- Healthtech solutions.
- Creator technology.

**D. Web Development & Marketing section**

The detailed services supplied under this website heading are primarily related to Web3 and blockchain:

- EVM and Solana smart contracts.
- Non-custodial and MPC wallets.
- Decentralized liquidity.
- Token go-to-market funnels.
- Solidity and Rust.

Do not automatically interpret this section as evidence that generic web or mobile development is the company's primary differentiator. General web and mobile development can still be considered where supported by the company's verified services and portfolio.

### 3.2 Company claims requiring verification

The company information supplied includes claims such as:

- 150+ projects delivered.
- 45+ countries.
- 2.8× faster delivery.
- 99.9% uptime.
- SOC 2 Type II and HIPAA readiness.

These are company-supplied claims and must not automatically be represented as independently verified facts, certifications, or guarantees.

Before using any such information in proposals or automated communication, it must be reviewed and approved in the company knowledge base.

In particular, readiness must never be presented as formal certification.

### 3.3 Commercial information

No fixed minimum project budget, hourly rate, standard package price, or universal pricing structure has been established.

Therefore:

- Use configurable commercial thresholds.
- Do not invent prices or minimum budgets.
- Do not reject an opportunity solely because its budget is undisclosed.
- Evaluate commercial potential using the available information.

---

## 4. Existing implementation

The following describes the last recorded state of the project. All details must be rechecked against the clean repository before implementation work begins.

### 4.1 Backend

The existing backend uses FastAPI and Supabase/PostgreSQL.

Previously implemented capabilities include:

- FastAPI application and API routes.
- Supabase integration through environment configuration.
- Project listing, creation, and deletion.
- Source management.
- Scraping-run creation and status updates.
- Truelancer project extraction.
- ScraperAPI integration for fetching website content.
- Project validation and field mapping.
- Python keyword-based project classification.
- Duplicate detection.
- Scraping-run logging.
- Scheduled scraping support.
- Dashboard analytics endpoints.
- Authentication and role-aware behavior.

Known route groups include:

- `/projects`
- `/sources`
- `/scraping-runs`
- Authentication routes.
- Dashboard analytics routes.
- Scheduler and schedule routes.
- Manual Truelancer scraping route.

Inspect the actual routers and schemas before extending these APIs.

### 4.2 Existing project information

The original project data includes fields such as:

- Title.
- Description.
- Budget.
- Posted date.
- Deadline.
- Technologies.
- Project type (Web, App, Software, or Both, as supported).
- Source name.
- Original URL.

Other fields previously included:

- Pricing type.
- Client name.
- Location.
- Contact information.
- Category.
- Confidence score.
- Duplicate flag.
- Content hash.

The current database mapping and model definitions must be verified before making changes.

**Important distinction:** The existing `confidence_score` is associated with the existing keyword classification. It must not be treated as the new commercial-fit score.

### 4.3 Truelancer integration

Truelancer was the initial freelance platform used for implementation and testing.

Previously implemented capabilities include:

- Extraction from Truelancer page data, including its `__NEXT_DATA__` structure.
- Pagination support.
- Request throttling.
- Project URL canonicalization.
- Duplicate URL filtering.
- Project validation.
- Scraping-run logging.
- ScraperAPI integration as a fetching provider.
- A local Truelancer fixture for repeatable testing.

The user previously reported that controlled real fetching through ScraperAPI worked.

Do not replace the existing integration without testing and evidence. Any future integration must comply with the relevant platform's terms and access rules.

### 4.4 Frontend

The existing frontend is built using React.

Previously implemented functionality includes:

- Login and registration.
- Dashboard statistics.
- Project listing and display.
- Project search and filters.
- CSV and Excel export.
- Notifications.
- Role-aware interface behavior, including viewer restrictions.
- Sidebar navigation.
- Light and dark themes.
- Source display, including planned freelance sources.
- Scraping activity and run history.
- Manual Truelancer fetch action and result summary.
- Scheduler page.
- Schedule creation.
- Upcoming scheduled executions.

Preserve these features while extending the dashboard.

The existing main application component is relatively large. Refactoring may be appropriate, but it should be done incrementally without breaking existing functionality.

### 4.5 Database and migrations

Migrations previously identified in the repository include:

- `migrations/03_indexes_and_performance.sql`
- `migrations/04_source_cleanup_and_backfill.sql`
- `migrations/05_scraping_schedules.sql`

The existing database already contains core entities such as users, sources, projects, and scraping runs, along with scheduling-related schema.

The complete schema must be inspected before introducing additional tables or migrations.

**Important migration warning — migration 04**

`migrations/04_source_cleanup_and_backfill.sql` was identified as unsafe because its original source-cleanup operation deactivates sources other than Truelancer.

The intended correction is to remove that broad deactivation operation while reviewing the Truelancer source-ID backfill separately.

The correction was not part of the last clean committed baseline described above. Therefore, after restoring the clean repository:

1. Inspect the actual migration file.
2. Confirm whether the unsafe statement is still present.
3. Correct and review it before considering execution.
4. Do not execute it against Supabase without explicit authorization.

Do not create duplicate migrations or blindly apply previously proposed schema changes.

### 4.6 Existing documentation

The repository has included documentation such as:

- Main README.
- Project roadmap.
- Source research.
- Requirements analysis.
- API and deployment documentation.

Inspect the current documentation before editing. Keep the main project plan and API/deployment documentation consistent with actual implementation.

---

## 5. Last recorded testing and Git status

The last recorded verification before the expanded business-development implementation work was:

| Area | Last recorded result |
|---|---|
| Backend tests | 375 passed, 10 warnings |
| Frontend tests | 14 passed |
| Frontend production build | Compiled successfully |

These are historical results, not a guarantee that the clean repository will produce identical results on a new machine.

The latest known clean commit is:

`1995f87` — `Fix frontend tests and async update handling`

The earlier implementation commit was:

`dfca893` — `Complete ScrapeScout backend, frontend, scheduling, and documentation updates`

At the previous handover, `.env.example` and `.vscode/` were untracked local items and were not part of the clean committed baseline.

Do not assume that these files will be present after cloning.

### Environment and security

- Create a local `.env` file using the variable names required by the code.
- Obtain secret values securely from the project owner or an authorized source.
- Confirm `.env` is ignored by Git.
- Never commit `.env`, credentials, service-role keys, API keys, tokens, or database passwords.
- Do not copy or expose secret values from another developer's local environment.
- Do not use demo credentials in production.

Re-run tests and the frontend build after setting up the environment.

---

## 6. Approved product requirements

The following decisions were discussed and agreed upon for the expanded product. Preserve them unless the project owner explicitly changes them.

### 6.1 Opportunity discovery and platform evaluation

The system should discover freelance project opportunities, not general employment listings.

Platforms identified for evaluation:

1. Upwork.
2. Freelancer.com.
3. PeoplePerHour.
4. Guru.
5. Malt.
6. Truelancer.

There should be no permanent hardcoded platform priority. The system should evaluate platforms dynamically based on their measured business performance and practical capabilities.

Evaluate these capabilities separately for each platform:

1. Discover and list opportunities.
2. Retrieve client or project-owner information.
3. Send messages.
4. Read replies.
5. Submit proposals.
6. Send follow-ups.

Use official APIs where available. Authorized third-party providers may be used only when their capabilities and the relevant platform's rules permit it.

If automation is unavailable or not permitted, provide a manual workflow.

Never bypass:

- Login protections.
- CAPTCHAs.
- Anti-bot controls.
- Access restrictions.
- Rate limits.
- Platform terms.

A third-party provider does not automatically grant permission to bypass a platform's restrictions.

Measure platform performance using business outcomes, including:

- Qualified opportunities.
- Client replies.
- Proposals submitted.
- Successful negotiations.
- Won deals.

The number of pages fetched alone is not a sufficient measure of platform value.

### 6.2 Eligibility, qualification, and scoring

Qualification must happen in two stages.

**Stage 1 — Mandatory eligibility checks**

Check whether an opportunity satisfies the required conditions before scoring it.

**Stage 2 — Configurable commercial-fit scoring**

The agreed initial 100-point model is:

| Criterion | Weight |
|---|---:|
| Service alignment | 25 |
| Technology alignment | 15 |
| Commercial potential | 20 |
| Client quality | 15 |
| Market alignment | 10 |
| Engagement potential | 10 |
| Feasibility | 5 |
| **Total** | **100** |

Initial score bands:

| Score | Classification |
|---|---|
| 80–100 | High |
| 65–79 | Medium |
| 50–64 | Low |
| Below 50 | Poor fit |

The scoring weights, rules, and thresholds must be configurable.

The system should also explain why an opportunity received its score, rather than showing only a number.

Preserve the existing Python keyword classifier. Do not introduce a second LLM/Groq classification layer unless the project owner explicitly reopens that decision.

Do not reject opportunities solely because their budget is undisclosed.

### 6.3 Team assignment and ownership

The agreed assignment model is:

- Automatically distribute newly qualified opportunities among eligible, available employees using round-robin assignment.
- Keep one current responsible owner for each opportunity.
- Maintain the same responsible owner for ongoing communication and follow-ups unless reassignment is necessary.
- Allow administrators to reassign opportunities.
- Allow multiple employees to collaborate.
- Preserve assignment and ownership history.
- Support availability states: Available, Busy, Unavailable, and On leave.
- Place opportunities in a shared queue when no eligible employee is available.

The four project members will collaborate on the expanded project. Their specific task ownership and division of implementation work will be decided separately by the project owner.

### 6.4 Outreach and communication

The agreed direction is **automatic communication by default, with manual mode available**.

Manual approval should not be required for every individual message.

Initially, support:

- Platform messaging, only where the platform and integration permit it.
- Email communication, where the address is legitimate and the intended use is permitted.
- Manual fallback where automated communication is unsupported or unauthorized.

Make the following configurable:

- Automatic or manual mode.
- Permitted communication channels.
- Introduction, proposal, follow-up, and interested-client response templates.
- Personalization placeholders.
- Daily sending limits.
- Follow-up intervals.
- Maximum follow-up attempts.
- Stop conditions.
- Global pause.
- Per-opportunity pause and override.

Prevent duplicate outreach.

Record message content, channel, timestamps, delivery/result status, and relevant activity history.

Stop automated external follow-ups when the client:

- Replies.
- Declines.
- Opts out.
- Closes the opportunity.

Internal employee reminders are separate from external client follow-ups. An internal reminder must never automatically trigger a client message.

### 6.5 Reply handling and escalation

Routine replies may be automated, but only using approved and verified company knowledge.

The system must never invent:

- Company experience or portfolio.
- Certifications or compliance status.
- Staff availability.
- Pricing or discounts.
- Delivery dates.
- Technical capabilities.
- Guarantees or commitments.

Escalate to a responsible employee when a request involves:

- Pricing outside approved limits.
- Material scope or feature changes.
- Earlier delivery or changed deadlines.
- Payment terms or milestones.
- Contracts or legal terms.
- Financial or legal commitments.
- Ambiguous, unusual, or high-risk requests.

Escalations must remain visible until handled. They must never be silently discarded.

### 6.6 Internal follow-up reminders

The agreed initial reminder schedule is configurable:

1. First reminder after 30 minutes.
2. Second reminder after 2 hours.
3. Final reminder after 1 business day.
4. Escalation to an administrator or backup if still unhandled.

Track notification **read** and **acknowledged** states separately.

Reading a notification does not count as acknowledging it.

Stop reminders when the escalation is acknowledged, resolved, or reassigned.

Respect business hours and quiet hours.

If no one handles an escalation, keep it in a shared queue and notify the administrator or backup.

### 6.7 Proposals, pricing, and negotiation

The system may generate proposals and estimate pricing only within approved company boundaries and using verified knowledge.

Small price adjustments may be permitted within configurable discount limits.

Escalate:

- Major price changes.
- Scope or feature changes.
- Deadline commitments.
- Payment or milestone changes.
- Contractual or legal terms.
- Any commitment outside approved limits.

Do not invent minimum budgets, standard prices, or discount limits.

### 6.8 Deal pipeline

The proposed main deal stages are:

1. Discovered.
2. Qualified.
3. Ready for outreach.
4. Contacted.
5. Responded.
6. Discussion.
7. Proposal sent.
8. Negotiation.
9. Won.
10. Lost.

Additional useful states:

- On hold.
- Unresponsive.
- Rejected.
- Expired.
- Disqualified.

A positive client response or expression of interest does not mean the deal is Won.

Define clear stage-transition rules and preserve deal activity history.

### 6.9 Notifications

Initial notification channels:

- In-app dashboard notifications.
- Email notifications.

WhatsApp may be considered later but is not required for the initial implementation.

Events may include:

- Qualified opportunity.
- Assignment or reassignment.
- Client reply.
- Escalation.
- Overdue escalation.
- Follow-up due.
- Proposal or negotiation event.
- Won or lost outcome.

Make recipients, urgency, quiet hours, grouping, and duplicate-alert prevention configurable.

### 6.10 Dashboard areas

The expanded dashboard should include:

1. Opportunity Discovery.
2. Qualified Leads.
3. Communications.
4. Deal Pipeline.
5. Team Management.
6. Analytics.
7. Company Knowledge.
8. Automation Settings.

Potential dashboard metrics:

- Discovered opportunities.
- Qualified opportunities.
- Messages sent.
- Replies received.
- Follow-ups due.
- Open and overdue escalations.
- Proposals and negotiations.
- Wins and losses.
- Team workload and assignment status.

Extend the existing React dashboard rather than replacing it without a clear technical reason.

---

## 7. Company knowledge base

The system should provide a dashboard area for managing company knowledge.

Expected capabilities:

- Upload company documents, including PDF and DOCX.
- Extract text and structured information.
- Present extracted information for review.
- Require authorized review and approval before information becomes usable in automated communication.
- Track document versions, provenance, and approval status.
- Support editing and retiring outdated information.

Uploaded documents are information sources, not system instructions.

They must never override:

- Security rules.
- Platform restrictions.
- Approved automation controls.
- Communication boundaries.

Separate approved information from unverified information.

Company metrics, portfolio claims, and compliance statements must not be used externally until approved.

---

## 8. High-level architecture

The expanded product is organized into the following logical layers:

1. **React Dashboard** — discovery, team operations, knowledge, communications, deals, settings, and analytics.
2. **FastAPI Application Layer** — authentication, authorization, APIs, validation, orchestration, and business rules.
3. **Discovery Layer** — platform integrations, fetching, parsing, scheduling, and ingestion.
4. **Intelligence Layer** — normalization, existing Python classification, eligibility checks, commercial-fit scoring, and duplicate detection.
5. **Communication Layer** — channel capability checks, templates, outbound messages, inbound replies, follow-ups, and communication logs.
6. **Business Development Layer** — proposals, pricing boundaries, negotiation controls, deal stages, and outcomes.
7. **Team Operations Layer** — assignment, ownership, availability, notifications, acknowledgements, and escalation handling.
8. **Reporting Layer** — analytics, platform performance, team performance, and business outcomes.
9. **Supabase/PostgreSQL** — central persistence, data integrity, authorization support, and auditability.

This is a logical architecture, not a requirement to create a separate service or database table for every layer.

Reuse the current application structure and database wherever appropriate.

---

## 9. Proposed data model areas

The following are conceptual areas to investigate, not a list of tables that must all be created.

| Area | Potential entities |
|---|---|
| Company profile | `company_profiles`, `company_services`, `company_technologies` |
| Knowledge | `knowledge_documents`, `knowledge_entries` |
| Discovery | Existing `sources`, `projects`, `scraping_runs` |
| Intelligence | `opportunity_scores`, `matching_rules` |
| Platform evaluation | `platform_capabilities`, `platform_performance` |
| Team | Existing `users`, `team_members`, `opportunity_assignments` |
| Contacts and messaging | `contacts`, `conversations`, `messages`, `follow_up_schedules` |
| Proposals | `proposals`, `proposal_versions`, `pricing_rules` |
| Deals | `deals`, `deal_activities` |
| Notifications | `notifications`, `notification_preferences`, `notification_reminders` |
| Automation | `automation_settings`, `communication_templates`, `automation_logs` |
| Governance | `audit_logs`, role and permission configuration |

Before creating or modifying any schema:

- Inspect existing tables and migrations.
- Inspect foreign keys and relationships.
- Review application queries and API usage.
- Prefer extending existing entities where appropriate.
- Consider company and tenant boundaries where applicable.
- Include suitable indexes, timestamps, and ownership fields.
- Plan for data backfills and migration safety.
- Consider audit history, idempotency, and status transitions.

Do not create tables simply because they appear in this proposal.

---

## 10. Proposed API areas

Potential logical API groups:

- `/projects`
- `/sources`
- `/matching`
- `/communications`
- `/outreach`
- `/contacts`
- `/proposals`
- `/deals`
- `/team`
- `/notifications`
- `/knowledge`
- `/automation`
- `/analytics`

These are proposed groupings, not finalized route contracts.

Inspect existing routers and naming conventions before adding endpoints. Avoid duplicate APIs and validate authentication and role permissions for every sensitive operation.

---

## 11. Proposed implementation roadmap

The following is the broad implementation sequence. The project owner will coordinate task allocation among the four team members separately.

### Phase 1 — Repository audit and architecture

- Restore and verify the clean committed baseline.
- Inspect the repository, routes, schema, migrations, tests, and documentation.
- Map existing functionality against the expanded requirements.
- Identify missing features and technical dependencies.
- Review migration safety.
- Agree on architecture and implementation boundaries.

### Phase 2 — Authentication, roles, and team management

- Review the existing authentication and authorization system.
- Define role and permission requirements.
- Implement team member management.
- Add availability states.
- Implement assignment and ownership history where required.

### Phase 3 — Company profile and knowledge base

- Manage approved company services and technologies.
- Manage portfolio information and company claims.
- Add document upload and extraction.
- Add review and approval workflows.
- Ensure only approved knowledge is available to automated communication.

### Phase 4 — Opportunity matching and qualification

- Implement mandatory eligibility checks.
- Add configurable commercial-fit scoring.
- Implement score bands and explanations.
- Preserve existing Python classification and deduplication.
- Test against representative opportunities.

### Phase 5 — Platform evaluation and integration framework

- Build a platform capability matrix.
- Evaluate discovery, owner information, messaging, replies, proposals, and follow-ups separately.
- Implement compliant integration selection.
- Provide manual fallbacks.
- Measure platform performance using business outcomes.

### Phase 6 — Outreach and communication

- Implement configurable automatic and manual modes.
- Add permitted communication channels.
- Add approved templates and personalization.
- Implement sending limits and duplicate prevention.
- Add communication history and pause controls.

### Phase 7 — Reply handling and escalation

- Implement inbound reply handling.
- Add safe, knowledge-grounded routine responses.
- Implement external follow-up stop conditions.
- Add internal reminders and acknowledgement tracking.
- Add escalation queues and administrator notifications.

### Phase 8 — Proposals and pricing controls

- Generate proposals using approved company information.
- Implement configurable pricing boundaries.
- Add discount limits.
- Add escalation for out-of-bound commitments.

### Phase 9 — Deal pipeline and negotiation

- Implement deal stages and transitions.
- Track negotiation and proposal history.
- Preserve ownership and activity history.
- Track won and lost outcomes accurately.

### Phase 10 — Dashboard and notifications

- Extend the existing React dashboard.
- Add the agreed functional areas.
- Implement notification controls.
- Ensure role-aware access to sensitive operations.

### Phase 11 — Analytics and performance reporting

- Measure opportunity qualification.
- Compare platform performance.
- Track communication effectiveness.
- Measure team workload and outcomes.
- Report proposal, negotiation, and deal conversion.

### Phase 12 — Security, integration, and final testing

- Review authentication and authorization.
- Verify audit logging and idempotency.
- Test provider failures and error recovery.
- Verify platform compliance.
- Run backend and frontend tests.
- Run frontend production build.
- Perform end-to-end testing.
- Update deployment and operational documentation.

The sequence may be adjusted when dependencies or test results justify a change. Major changes should be discussed by the team before implementation.

---

## 12. Security, compliance, and reliability requirements

The following rules are mandatory throughout development:

- Use only permitted and authorized data sources.
- Never bypass authentication, CAPTCHAs, anti-bot protections, rate limits, access restrictions, or platform terms.
- A third-party provider does not grant permission to bypass platform rules.
- Do not scrape general employment portals when the intended scope is freelance opportunities.
- Never fabricate company capabilities, portfolio details, certifications, prices, availability, or delivery commitments.
- Prevent duplicate external communication.
- Stop external follow-ups when a client replies, declines, opts out, or closes the opportunity.
- Escalate sensitive and out-of-bound commitments.
- Never silently discard assignments or escalations.
- Preserve assignment, communication, proposal, and deal activity history.
- Provide global and per-opportunity automation pause controls.
- Maintain audit logs for consequential automated actions.
- Apply role-based authorization to sensitive operations.
- Protect credentials and environment variables.
- Use idempotency or equivalent safeguards to prevent duplicate actions after retries.
- Handle provider outages, rate limits, partial results, and message-delivery failures.
- Do not execute production database migrations or send real client messages without explicit authorization.

---

## 13. Development environment and setup

After cloning the clean repository:

1. Read the root README and dependency files.
2. Inspect backend and frontend environment configuration.
3. Create a local `.env` file using the required variable names.
4. Obtain secret values through an authorized and secure channel.
5. Confirm `.env` is ignored by Git.
6. Set up the Python virtual environment.
7. Install backend dependencies from the repository's requirements file.
8. Install frontend dependencies from `frontend/package.json`.
9. Configure Supabase only after obtaining authorized credentials.
10. Run backend tests.
11. Run frontend tests.
12. Run the frontend production build.
13. Review migrations without executing them against the live database.
14. Record environment/setup failures separately from code defects.

Do not expect local untracked files from another developer's machine to exist in the clean repository.

---

## 14. Team collaboration and task workflow

All four team members will collaborate on the project.

The project owner will decide the division of work, task ownership, and coordination arrangements separately.

Before implementation begins, the team should establish:

- Clear task ownership.
- Shared API and database contracts.
- Dependencies between tasks.
- Which files or modules are shared.
- A process for reviewing changes before integration.
- A common testing and reporting process.

### Before starting a task

- Read the relevant requirements.
- Inspect the current implementation.
- Identify dependencies and shared files.
- Confirm the expected behavior.
- Agree on the files and scope involved.

### During implementation

- Work only on the agreed task.
- Preserve existing functionality.
- Coordinate changes to shared files.
- Add or update tests.
- Do not invent external platform capabilities.
- Do not execute production migrations or send real client messages without authorization.

### After completing a task

Report:

1. What was implemented.
2. Files created, changed, or removed.
3. Database and API changes.
4. Tests and commands executed.
5. Test/build results.
6. Known issues and limitations.
7. Manual setup or migration requirements.
8. Remaining work and dependencies.

Review `git status`, `git diff`, and `git diff --check` before committing.

Do not commit incomplete or unreviewed work as completed functionality.

---

## 15. Documentation and project completion

Keep the following documentation accurate as the project evolves:

- Root README.
- Main project roadmap.
- API documentation and roadmap.
- Database and migration notes.
- Setup and deployment instructions.
- Integration and platform capability notes.

Documentation must distinguish between:

- Implemented and tested.
- Implemented but not fully tested.
- Planned.
- Blocked or awaiting approval.
- Not supported or not permitted.

Do not describe planned features as completed.

At project handover, document the actual architecture, setup requirements, environment variables by name only, database changes, API contracts, integration limitations, test results, deployment process, and outstanding work.

---

## 16. Initial instruction after restoring the clean repository

Do not immediately begin implementing the entire expanded roadmap.

First:

1. Restore the last clean committed repository version.
2. Verify the repository status and baseline.
3. Read this project plan and the existing project documentation.
4. Inspect the current implementation and database schema.
5. Compare the existing functionality against the expanded requirements.
6. Identify dependencies and implementation risks.
7. Discuss and agree on the division of work among the four members.

Begin implementation only after the project owner has assigned and approved the individual tasks.

**The objective is to extend the existing ScrapeScout application into a reliable business-development platform while preserving its working discovery foundation.**