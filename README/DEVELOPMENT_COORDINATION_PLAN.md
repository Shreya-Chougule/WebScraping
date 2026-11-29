# ScrapeScout — Development Coordination & Dependency Plan

**Project:** ScrapeScout — Trident Techserv Business Development Platform  
**Repository:** https://github.com/Shreya-Chougule/WebScraping  
**Primary project plan:** `README/plan.md`  
**Team size:** 4 members  
**Development period:** November 29 – December 12, 2026  
**Target submission date:** December 12, 2026  
**Primary coding agent:** Antigravity  
**Secondary coding assistance:** Codex, when required  
**Backend:** Python, FastAPI  
**Frontend:** React  
**Database:** Supabase/PostgreSQL  
**Version control:** Git and GitHub  

---

## 1. Purpose of this document

This document establishes the working arrangement for all four ScrapeScout team members.

Its purpose is to:

- Divide the expanded project into four clearly separated ownership areas.
- Minimize file conflicts and overlapping implementation.
- Establish task dependencies and implementation order.
- Allow independent development wherever possible.
- Define how members should communicate when they need information or assistance.
- Establish a shared GitHub workflow.
- Define deliverables, milestones, testing responsibilities and deadlines.
- Ensure every member's ChatGPT can guide them consistently using the same project context.

This document must be read together with `README/plan.md`.

`README/plan.md` describes the product requirements and technical direction. This document describes team coordination and execution.

If a technical requirement is unclear, the team must refer to the main project plan and repository before making assumptions.

## 2. Project deadline and working strategy

The final target date is **December 12, 2026**.

Because the available development time is limited, the team will use parallel development with controlled dependencies.

The following principles are mandatory:

1. Start independent workstreams as early as possible.
2. Do not wait for an entire module if an agreed interface or mock implementation is sufficient to begin.
3. Finalize shared database structures and API contracts before dependent integrations.
4. Do not modify another member's owned implementation files.
5. Do not perform broad rewrites of the existing application.
6. Prioritize a complete, working end-to-end workflow over unnecessary additional features.
7. Every member must report blockers as soon as they arise.
8. Integration and testing must begin before all individual modules are completely finished.

The deadline is a target, not a reason to skip security, authorization, compliance or data-integrity requirements.

## 3. Final team responsibility allocation

### Member 1 — Project owner and integration coordinator

**Primary responsibility: Backend foundation, database coordination, team management and final integration.**

Responsibilities:

- Inspect the existing backend and database architecture.
- Maintain shared backend configuration and common interfaces.
- Coordinate database schema and migration design.
- Implement or coordinate user, employee and team management.
- Implement role and permission foundations.
- Establish common schemas and API contracts.
- Own shared backend registration and integration files.
- Review other members' completed modules.
- Integrate independent modules into the main application.
- Coordinate testing, bug fixing and final release preparation.

Member 1 is the owner of shared backend integration points.

Other members must request changes to shared files rather than editing them independently.

### Member 2 — Tanuja Joshi

**Primary responsibility: Complete React frontend development.**

Responsibilities:

- Inspect and understand the existing React application.
- Organize the frontend architecture.
- Develop reusable components, layouts and navigation.
- Develop the discovery and qualified-lead screens.
- Develop team-management screens.
- Develop communications and notification screens.
- Develop the deal pipeline and proposal screens.
- Develop analytics and company knowledge screens.
- Connect the frontend to the agreed backend APIs.
- Maintain frontend tests and production build.

Member 2 owns the frontend implementation.

Other members should not independently modify frontend implementation files. Backend members must provide API contracts and sample responses for frontend integration.

### Member 3 — Tanvi Navale

**Primary responsibility: Opportunity discovery, company knowledge and qualification.**

Responsibilities:

- Preserve and improve the existing Truelancer integration.
- Develop the permitted freelance-platform integration framework.
- Implement extraction and normalization improvements.
- Maintain deduplication and validation.
- Implement the company knowledge base and document processing.
- Implement mandatory eligibility checks.
- Implement configurable opportunity scoring.
- Implement scoring explanations and score bands.
- Develop platform capability and performance evaluation.
- Provide standardized qualified-opportunity data to other modules.

The agreed initial scoring model is:

| Scoring category | Weight |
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

- 80–100: High
- 65–79: Medium
- 50–64: Low
- Below 50: Poor fit

Mandatory eligibility checks must occur before scoring.

The existing keyword-classification confidence score must remain separate from commercial-fit scoring.

Do not reject an opportunity only because its budget is undisclosed.

### Member 4 — Shreya Chougule

**Primary responsibility: Business operations, communication, deal management and automation.**

Responsibilities:

- Implement opportunity assignment workflows.
- Implement outreach and communication management.
- Support automatic and manual communication modes.
- Implement configurable message templates.
- Implement follow-up automation and stop conditions.
- Implement internal notifications and reminders.
- Implement acknowledgement and escalation workflows.
- Implement deal pipeline management.
- Implement proposal and pricing controls.
- Implement negotiation workflows.
- Maintain communication, assignment and deal activity history.

The system must distinguish internal staff reminders from external client messages.

Automated external communication must follow approved company knowledge, authorized platform capabilities and configured limits.

---

## 4. File ownership and change-control rules

The objective is to prevent two members from independently changing the same implementation files.

The repository must be inspected before final file ownership is declared. The following ownership boundaries are architectural responsibilities, not permission to create arbitrary folders or move existing code without review.

| Area | Owner |
|---|---|
| Shared backend configuration | Member 1 |
| Common schemas and API registration | Member 1 |
| Database migrations and shared schema coordination | Member 1 |
| Authentication and team foundation | Member 1 |
| React frontend | Member 2 |
| Discovery and extraction modules | Member 3 |
| Knowledge and qualification modules | Member 3 |
| Outreach and communication modules | Member 4 |
| Follow-up and notification backend modules | Member 4 |
| Deal and proposal modules | Member 4 |
| Final integration | Member 1 |

### Strict file ownership rules

1. Each implementation file must have one primary owner.
2. No other member may independently edit that file.
3. Shared files must have a designated owner.
4. A member needing a change in another member's area must send a change request.
5. The owner decides how the requested change is incorporated.
6. Do not rename, move, or restructure another member's files without coordination.
7. Do not make unrelated changes while implementing an assigned feature.
8. Do not create duplicate implementations of the same service or endpoint.

### Important shared files

Files such as `backend/main.py`, `backend/schemas.py`, shared database configuration, and common authentication code may affect several modules.

Their ownership must be assigned explicitly during the initial repository audit.

Members 2, 3 and 4 should develop their own modules and communicate their required registrations or schema additions to Member 1.

Member 1 must not rewrite their feature modules while integrating them.

---

## 5. Dependency and parallel-development plan

Not every feature must wait for another feature to be completed.

The team must distinguish between:

- **Development dependency:** A feature cannot be correctly implemented until another component exists.
- **Integration dependency:** A feature can be built independently but cannot connect to real data until another component is ready.
- **No dependency:** Work can proceed independently.

### Dependency matrix

| Task | Owner | Dependency | Can development start early? |
|---|---|---|---|
| Database and common backend foundation | Member 1 | None | Yes |
| Authentication and team foundation | Member 1 | Existing repository audit | Yes |
| Frontend architecture | Member 2 | Existing frontend audit | Yes |
| Frontend screens using mock data | Member 2 | Agreed data contracts | Yes |
| Scraping and extraction | Member 3 | Existing repository | Yes |
| Knowledge base | Member 3 | Agreed database interfaces | Yes |
| Eligibility and scoring | Member 3 | Company profile and scoring requirements | Yes |
| Platform evaluation | Member 3 | Platform capability definitions | Yes |
| Assignment engine | Member 4 | Team and availability structures from Member 1 | Yes, using mock team data |
| Outreach | Member 4 | Opportunity and contact data contracts | Yes, using mock leads |
| Follow-ups | Member 4 | Communication history and status contracts | Yes, using mock messages |
| Notifications | Member 4 | Event and recipient contracts | Yes, using mock events |
| Deal pipeline | Member 4 | Opportunity and deal data contracts | Yes, using mock opportunities |
| Proposal and pricing controls | Member 4 | Company capabilities and approved pricing boundaries | Partially |
| Frontend/backend integration | Members 1 and 2, with feature owners | Actual APIs and schemas | After interfaces are ready |
| Complete workflow testing | All members | Integrated modules | After integration begins |

### Important example: Member 3 and Member 4

Member 4 does not need to wait until Member 3 finishes the complete scoring engine before developing the deal pipeline.

Member 3 must first provide an agreed opportunity data structure.

For example, the initial shared contract should identify:

- Opportunity ID
- Title
- Description
- Source/platform
- Original URL
- Client/contact information, when legitimately available
- Eligibility status
- Commercial-fit score
- Score category
- Score explanation
- Technologies
- Budget information, when available
- Discovery and qualification timestamps

Member 4 can build assignment, outreach and deal functionality using sample records that follow this structure.

Once Member 3 provides the actual qualified-opportunity API and data, Member 4 connects the real integration.

The same principle applies to frontend development: Member 2 can develop screens using agreed sample responses before every backend endpoint is ready.

### Required dependency handoff

When one member finishes a dependency, they must provide:

1. The completed module or interface.
2. The relevant API endpoint or function signature.
3. Request and response examples.
4. Required database fields.
5. Error and status behavior.
6. Any known limitations.
7. Tests demonstrating the expected behavior.

A verbal statement that a feature is finished is not a sufficient integration handoff.

---

## 6. Proposed compressed timeline

The schedule below is designed around the December 12 deadline.

### November 29 — Team setup and agreement

All members:

- Read `README/plan.md`.
- Read this coordination document.
- Confirm their assigned responsibility.
- Inspect the clean GitHub baseline.
- Learn the agreed GitHub Desktop workflow.
- Create their own working branches.
- Confirm local development setup.

Member 1:

- Audit shared backend files and existing database structures.
- Identify shared files and their owners.
- Prepare the initial interface and integration register.

**Milestone:** All four members can work independently.

### November 30 – December 2 — Foundation and early development

Member 1:
- Establish common backend interfaces.
- Review authentication, team and availability structures.
- Coordinate the initial database design.

Member 2:
- Organize frontend architecture.
- Prepare navigation, layouts and reusable components.
- Build major screens using mock data.

Member 3:
- Audit existing scraping and classification functionality.
- Start knowledge, eligibility and scoring implementation.
- Define qualified-opportunity data contracts.

Member 4:
- Define assignment, communication and deal data requirements.
- Build independent business-operation modules using agreed mock data.
- Define notification events and follow-up rules.

**Milestone:** Shared interfaces are documented and every member has started implementation.

### December 3 – December 5 — Main feature development

Member 1:
- Complete shared backend foundations.
- Support module registration and database coordination.

Member 2:
- Develop the main frontend functional areas.
- Connect available stable endpoints.

Member 3:
- Complete the first working qualification and scoring flow.
- Provide actual qualified-opportunity responses.
- Deliver knowledge and platform evaluation interfaces as available.

Member 4:
- Complete the first working assignment, outreach, follow-up and deal workflows.
- Connect the opportunity data supplied by Member 3.
- Connect team structures supplied by Member 1.

**Milestone:** All major backend modules have an independently testable implementation.

### December 6 – December 8 — Integration period

Member 1:
- Integrate reviewed modules.
- Resolve shared API and schema incompatibilities.
- Maintain the integration branch and stable main branch.

Member 2:
- Connect the frontend to integrated APIs.
- Fix API response and UI integration problems.

Member 3:
- Fix discovery, qualification and data-contract issues.
- Verify real and test-fixture behavior.

Member 4:
- Connect business operations to real qualified leads.
- Verify assignment, communication, notifications and pipeline transitions.

**Milestone:** Main end-to-end workflow operates locally.

### December 9 – December 10 — Complete workflow testing and fixes

All members:
- Test assigned modules.
- Fix critical defects.
- Verify authorization and role restrictions.
- Verify duplicate prevention and error handling.
- Verify the complete opportunity lifecycle.

Member 1 coordinates the test results and outstanding defect list.

**Milestone:** Critical functionality is stable.

### December 11 — Release preparation

- Final backend and frontend test runs.
- Production build.
- Security and configuration review.
- Documentation and roadmap updates.
- Deployment preparation.
- Resolve remaining release-blocking issues.

**Milestone:** Release candidate ready.

### December 12 — Final submission target

- Final demonstration.
- Confirm submission requirements.
- Verify the deployed application if deployment is included in the submission.
- Submit the project and supporting documentation.

Any remaining non-critical issues must be documented honestly.

---

## 7. Cross-member communication and help-request protocol

No member should remain blocked because they do not know something another member has already decided or implemented.

Each member's ChatGPT must actively help coordinate questions between members.

### Mandatory behavior for every member's ChatGPT

When a member encounters a dependency, unclear requirement, missing API detail or technical decision:

1. Check `README/plan.md`.
2. Check this coordination document.
3. Check the latest interface and decision records.
4. Inspect the member's actual code and available test results.
5. Determine whether another member owns the missing information.
6. If necessary, prepare a clear message for the relevant member.
7. Do not invent the missing answer.
8. Do not silently make an incompatible assumption.

### Example: Member 4 needs scoring details from Member 3

Member 4 is implementing the deal pipeline and needs to understand how qualification results are represented.

Member 4's ChatGPT should prepare a message similar to:

**Message to Member 3 (Tanvi):**

"Hi Tanvi, I'm integrating the qualified opportunities into the deal pipeline. Could you please confirm the finalized qualification response structure?

I need:
1. The opportunity ID field.
2. The eligibility status and possible values.
3. The commercial-fit score field.
4. The score category values.
5. How score explanations are represented.
6. Whether unqualified opportunities are returned or excluded.
7. The API endpoint and a sample JSON response.

Please share the actual implemented contract if it is ready. If it is still under development, please share the proposed contract and clearly identify what may change.

I need this information to avoid making incompatible assumptions in the deal pipeline."

When Member 3 receives this message, her ChatGPT should help inspect the actual implementation and prepare an accurate answer.

### Example: Member 2 needs an API response from Member 1

Member 2's ChatGPT should prepare a precise request for the backend owner, including the screen, required fields, endpoint, authentication requirements and expected response.

### Communication rule

Members must not ask another member to make broad changes without specifying:

- What is needed.
- Why it is needed.
- Which module requires it.
- Which interface or file is involved.
- When the information is required.

The receiving member must provide an answer based on actual code or an explicitly marked proposed contract.

### Blocker escalation

If a member is blocked:

- First, ask the responsible member for the missing information.
- If the issue affects multiple modules, inform Member 1.
- If the decision changes product requirements, ask the project owner.
- Do not independently change shared architecture to work around an unresolved dependency.

Target response time for urgent development questions: within the same working day.

---

## 8. Shared decision and interface records

The team must maintain three small shared records.

### A. Interface register

Suggested file:

`README/INTERFACE_REGISTER.md`

Record:

- Module name.
- Owner.
- API endpoints.
- Request and response structures.
- Database dependencies.
- Current implementation status.
- Known integration limitations.

### B. Decision log

Suggested file:

`README/TEAM_DECISION_LOG.md`

Record:

- Decision or question.
- Members involved.
- Final agreed answer.
- Date.
- Modules affected.
- Whether the decision is final or provisional.

### C. Task and blocker tracker

Suggested file:

`README/TEAM_TASK_TRACKER.md`

Each task should include:

- Task ID.
- Owner.
- Description.
- Dependencies.
- Status: Not started, In progress, Blocked, Ready for review, Integrated, Complete.
- Expected deliverable.
- Actual completion date.
- Blocker or reviewer notes.

These records must reflect actual progress, not intended progress.

Member 1 coordinates them. Each feature owner is responsible for keeping their own entries updated.

---

## 9. GitHub collaboration and branch workflow

All members must work from the same GitHub repository, but each person must use a separate branch.

The recommended approach is GitHub Desktop, so members do not need to learn complex Git commands immediately.

### Required workflow

1. Clone the repository using GitHub Desktop.
2. Start from the latest stable `main` branch.
3. Create an individual feature branch.
4. Open that branch's local project in VS Code.
5. Work only within the assigned ownership area.
6. Commit completed work with clear messages.
7. Push the individual branch to GitHub.
8. Create a Pull Request into `main`.
9. Member 1 reviews and coordinates integration.
10. Run tests after integration.

### Suggested branch names

- `member1-backend-foundation`
- `member2-frontend`
- `member3-discovery-qualification`
- `member4-business-operations`

Branch names may be adjusted if necessary, but each member must have a distinct branch.

### Strict Git rules

- Never directly push unfinished work to `main`.
- Never force-push shared branches.
- Never overwrite another member's work.
- Do not merge without review.
- Pull the latest approved changes before starting new integration work.
- Resolve conflicts carefully; do not choose one side automatically.
- Keep `.env` and all secrets out of Git.
- Do not include generated files, local databases, virtual environments or unnecessary editor configuration in commits.

### Important

Downloading the repository as a ZIP is not a proper collaborative Git workflow. Each member must use a Git clone through GitHub Desktop or Git.

---

## 10. Antigravity and ChatGPT working instructions

Antigravity is the primary implementation agent.

Each member's ChatGPT acts as their technical guide, project-context holder and prompt-preparation assistant.

Every member must provide their ChatGPT with:

1. `README/plan.md`.
2. `README/DEVELOPMENT_COORDINATION_PLAN.md`.
3. Their individual assignment message.
4. Relevant interface-register and decision-log updates.
5. Actual code or repository access needed for their task.

Each ChatGPT must:

- Understand the complete ScrapeScout project.
- Understand the assigned member's ownership boundaries.
- Use the repository as the source of truth.
- Prepare precise Antigravity prompts.
- Ask Antigravity to inspect before changing code.
- Keep changes within the assigned scope.
- Require tests for changed behavior.
- Review the proposed changes and test results.
- Identify dependencies and prepare messages to other members when necessary.
- Avoid inventing API contracts or company information.
- Report blockers and incomplete work clearly.

### Antigravity implementation discipline

Before implementation, Antigravity should:

1. Inspect the relevant existing code.
2. Summarize what already exists.
3. Identify the files it intends to modify.
4. Identify dependencies and possible conflicts.
5. Explain the proposed implementation.
6. Wait for clarification if a required decision is missing.

After implementation, it should report:

- Changed and created files.
- Features completed.
- Tests run and results.
- Build results, where applicable.
- Known failures and warnings.
- Required integration work.
- Any manual configuration required.

Do not treat a successful code generation response as proof that the feature works.

Codex may be used when a second review, debugging assistance or independent code assessment is useful. Its use must not change ownership boundaries.

---

## 11. Testing and acceptance criteria

A module is not complete simply because its files exist.

Every module must satisfy the following:

### Backend modules

- Correct input validation.
- Correct output structure.
- Correct database interaction.
- Authentication and authorization where required.
- Appropriate error handling.
- Tests for expected and failure cases.
- No exposed secrets.
- No unintended external actions.

### Frontend modules

- Functional screens and controls.
- Loading, empty and error states.
- Correct API integration.
- Role-aware access and actions.
- No broken existing functionality.
- Frontend tests.
- Successful production build.

### Discovery and qualification

- Existing Truelancer functionality preserved.
- Extraction and normalization verified.
- Duplicate handling verified.
- Eligibility checks applied before scoring.
- Score calculations and explanations verified.
- Unknown budgets handled correctly.
- Platform access restrictions respected.

### Business operations

- Correct lead ownership.
- Assignment history preserved.
- Duplicate outreach prevented.
- Follow-ups stop on reply, decline, opt-out or closure.
- Internal reminders are not confused with external messages.
- Escalations are not silently dropped.
- Deal transitions preserve history.
- Pricing and commitments respect approved boundaries.

### Integration

- Frontend can use the actual backend APIs.
- Qualified leads can move through assignment and deal workflows.
- Notifications are generated for the correct events.
- Permissions are enforced across modules.
- Failures do not create duplicate messages, assignments or deals.

---

## 12. Scope control and release priorities

Given the deadline, work must be prioritized.

### Priority 1 — Essential working application

- Preserve the original discovery application.
- Team and role foundation.
- Company knowledge and qualification.
- Commercial-fit scoring.
- Lead assignment.
- Deal pipeline.
- Communication history.
- Notifications and reminders.
- Functional frontend integration.
- Essential security and authorization.

### Priority 2 — Important operational capabilities

- Configurable outreach.
- Follow-up automation.
- Reply handling and escalation.
- Proposal and pricing controls.
- Platform capability evaluation.
- Analytics.

### Priority 3 — If time permits

- Additional platform integrations beyond the verified live integration.
- Advanced analytics.
- Optional communication channels.
- Further UI refinement.
- Non-essential automation enhancements.

A feature must not be falsely reported as complete if it is only a placeholder or mock implementation.

If a feature cannot be completed by the deadline, document the limitation and provide a safe, functional manual fallback where appropriate.

Do not bypass platform restrictions or remove essential safeguards to meet the deadline.

---

## 13. Deployment and submission preparation

Deployment must be treated as a separate release activity, not assumed to happen automatically after coding.

Before deployment:

- Review environment variables and production configuration.
- Verify secrets and credentials.
- Review CORS and authentication.
- Review all database migrations.
- Obtain explicit approval before executing any live Supabase migration.
- Verify production start commands.
- Confirm scheduler behavior and prevent duplicate scheduled jobs.
- Confirm that external outreach and live scraping are not unintentionally activated.
- Run production build and appropriate test suites.
- Verify application health after deployment.

The project owner must explicitly authorize production database changes and real external communication.

---

## 14. Daily progress reporting

Each member must provide a short daily update to the team.

Use this format:

**Member:**  
**Date:**  
**Completed today:**  
**Files created or modified:**  
**Tests run and results:**  
**Current blockers:**  
**Information needed from another member:**  
**Next planned task:**  
**Estimated completion:**  

A member must report a blocker immediately rather than waiting until the next progress update.

---

## 15. Definition of project completion

The project is ready for final submission only when:

1. The original application functionality is preserved.
2. The major expanded modules are implemented or have clearly documented safe fallbacks.
3. The frontend and backend are integrated.
4. The core discovery-to-deal workflow can be demonstrated.
5. Required authorization and safety controls work.
6. Critical tests pass.
7. Production build succeeds.
8. Deployment is verified if required by the submission.
9. Known limitations are documented.
10. README, API documentation and roadmap accurately reflect the final implementation.

The team must distinguish between:

- Implemented.
- Unit tested.
- Integrated.
- End-to-end tested.
- Deployment verified.

These are separate completion states.

---

## 16. Final team agreement

All four members agree to:

- Respect assigned file and module ownership.
- Avoid editing another member's implementation without permission.
- Communicate dependencies early.
- Ask other members for help when required.
- Use ChatGPT to prepare clear technical questions and implementation prompts.
- Use Antigravity primarily for coding assistance.
- Keep shared interface and decision records updated.
- Use separate Git branches and reviewed integration.
- Protect credentials and external platform access.
- Preserve existing working functionality.
- Prioritize a complete, reliable submission by December 12, 2026.

**The goal is not four separate pieces of code. The goal is one integrated, working ScrapeScout application.**