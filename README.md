# ScrapeScout

### AI-Powered Opportunity Discovery & Business Development Platform

ScrapeScout is an AI-assisted business development platform that integrates
freelance opportunity discovery, intelligent qualification, workforce management,
project assignments, communication, follow-ups, proposals, negotiations, and
deal management within a unified organization-scoped workspace.

The platform enables authorized users to interact with business data through
natural-language commands, execute supported multi-step workflows, and automate
routine business operations while maintaining security, accountability,
and human oversight.

## Key Features

| Module | Functionality |
| --- | --- |
| Opportunity Discovery | Bounded Truelancer listing retrieval through ScraperAPI |
| Project Management | Normalization, classification, duplicate detection, searching and filtering |
| Private Discovery Intake | Private listings, review, canonical matching and authorized promotion |
| Intelligent Qualification | Company-specific eligibility criteria, scoring and prioritization |
| Workforce Management | Team membership, employee skills, availability, capacity and workload |
| Intelligent Assignment | Employee recommendations, skill matching and assignment history |
| Outreach & Communication | Contact management, communication templates, outreach drafts and gated email delivery |
| Follow-ups & Escalations | Internal reminders, follow-up scheduling and escalation tracking |
| Deal Pipeline | Deal lifecycle, status tracking, ownership and business outcomes |
| Proposals & Negotiation | Proposal preparation, pricing review, approvals and negotiation history |
| Company Knowledge Base | Approved company documents and source-grounded information retrieval |
| AI Assistant | Natural-language queries, typed action planning and multi-step workflows |
| Automation & Scheduling | Scheduled workflows, execution history, budgets and administrative controls |
| Analytics & Dashboard | Opportunity statistics and business activity summaries |
| Notifications | Organization-scoped and recipient-specific notifications |
| Exports | Authenticated project CSV and Excel exports |

## AI Assistant

ScrapeScout integrates Gemini with a controlled backend action registry,
allowing authorized users to interact with supported business modules through
natural-language instructions.

Example commands:

- Show me the highest-budget pending opportunities.
- Summarize our business pipeline.
- Recommend available employees for an approved project.
- Show overdue follow-ups and active deals.
- Prepare a private outreach draft.
- Show the current automation configuration.
- Fetch and qualify new Truelancer projects.

Assistant actions are validated against authenticated organization membership,
role permissions, business rules and applicable approval policies.

For detailed action coverage across 16 modules, see the
[AI Assistant Module Coverage](README/AI_ASSISTANT_MODULE_COVERAGE.md).

## Autonomous Business Workflow

The platform supports durable, multi-step business workflows.

```mermaid
flowchart TD
    A[User instruction] --> B[AI assistant and action planning]
    B --> C[Authorization and policy validation]
    C --> D[Opportunity discovery]
    D --> E[Normalization and duplicate handling]
    E --> F[Intelligent qualification]
    F --> G[Opportunity prioritization]
    G --> H{Approved opportunity available?}
    H -->|Yes| I[Employee recommendation and assignment]
    H -->|No| J[Skip ineligible operations]
    I --> K[Private outreach preparation]
    K --> L[Eligible follow-ups and business operations]
    L --> M[Persisted execution results]
    J --> M
    M --> N[Assistant response and workflow history]
```

Workflow steps are executed only when their authorized prerequisites are met.

Pending opportunities, unavailable employees, missing contact information,
and insufficient approvals do not result in unauthorized assignments,
external messages or commercial commitments.

## Technology Stack

| Component | Technology |
| --- | --- |
| Frontend | React, JavaScript, CSS |
| Backend | Python, FastAPI, Pydantic |
| Database | PostgreSQL |
| Database Platform | Supabase |
| Authentication | Supabase Auth and JWT |
| AI Integration | Google Gemini |
| Web Discovery | ScraperAPI |
| Email Infrastructure | Resend |
| Backend Hosting | Render |
| Frontend Hosting | Vercel |
| Version Control | Git and GitHub |
| Testing | Pytest, Jest and React Testing Library |

## System Architecture

```mermaid
flowchart TD
    U[Authenticated User] --> F[React Frontend]
    F --> A[FastAPI Backend]
    A --> S[Authentication and Authorization]
    S --> W[AI Assistant and Workflow Engine]
    W --> B[Business Services]
    A --> B
    B --> DB[(Supabase PostgreSQL)]
    W -. Eligible prompts with consent .-> G[Gemini]
    B --> P[ScraperAPI / Truelancer]
    B -. Approved delivery .-> R[Resend]
```

The FastAPI backend remains the authorization boundary.
The AI model cannot override organization permissions, approval requirements,
provider restrictions or commercial safeguards.

## Security and Data Privacy

- Supabase-based authentication and active organization membership.
- Role-based access for administrators, team managers and authorized members.
- Tenant-scoped database operations.
- Validated and registered AI action execution.
- Persistent workflow records and audit history.
- Approval requirements for sensitive business operations.
- Provider request budgets and emergency automation controls.
- Server-side storage of credentials.
- Local retrieval of private company records and Knowledge Base information.
- Consent-controlled external AI processing.

## Local Installation

### 1. Clone the repository

```powershell
git clone https://github.com/Shreya-Chougule/WebScraping.git
cd WebScraping
```

### 2. Configure the backend environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
```

Use [.env.example](.env.example) as the configuration reference.

An authenticated runtime requires an authorized Supabase project and the
approved database migrations. Configure external providers only when their
respective features are required.

Never commit API keys, database credentials or private configuration files.

### 3. Start the backend

```powershell
$env:PYTHONPATH = "backend"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

### 4. Start the frontend

Open a separate terminal from the repository root:

```powershell
cd frontend
npm ci
$env:REACT_APP_DEMO_MODE = "false"
$env:REACT_APP_API_BASE_URL = "http://127.0.0.1:8000"
npm start
```

Configure the backend to permit the exact local frontend origin.

### Isolated Demo Mode

For a synthetic demonstration without accessing live company data:

```powershell
python -m backend.run_demo
```

In another terminal:

```powershell
cd frontend
$env:REACT_APP_DEMO_MODE = "true"
$env:REACT_APP_API_BASE_URL = "http://127.0.0.1:8010"
npm start
```

The isolated demo uses synthetic, process-local data. It does not connect to
Supabase, scrape live websites, call external AI, send emails or start a
scheduler.

## Deployment Architecture

ScrapeScout is configured for the following deployment architecture:

- React frontend hosted on Vercel.
- FastAPI backend hosted on Render.
- Supabase authentication and PostgreSQL persistence.
- Server-side Gemini, ScraperAPI and Resend integrations.

Deployment references:

- [Render Backend Configuration](render.yaml)
- [Vercel Frontend Deployment Guide](frontend/DEPLOYMENT.md)
- [Environment Configuration Template](.env.example)

The latest integrated application has been merged into the main branch.
Hosted deployment and acceptance testing are pending.

## Testing and Verification

### December 20, 2026 — Integration Checkpoint

| Verification | Status |
| --- | --- |
| Backend regression tests | Passed |
| Frontend regression tests | Passed |
| Frontend production build | Passed |
| Approved database migrations through 36 | Applied and verified |
| AI-triggered discovery workflow | Verified |
| Persistent workflow execution | Verified |
| Scheduled workflow execution | Verified |
| Standalone Resend email test | Verified |
| GitHub integration | Merged into main |
| Hosted application acceptance | Pending |

The module-coverage checkpoint recorded:

- 1,593 passing backend tests.
- 199 passing frontend tests across 20 suites.
- Successful frontend production build.

The final regression rerun following subsequent integration fixes also passed.

A live AI-triggered workflow examined and extracted 15 Truelancer listings,
saved or reused 15 records, and persisted one qualification result.

Assignment and outreach operations were skipped when the required approved
opportunities or eligible records were unavailable.

### Run Tests

Backend:

```powershell
$env:PYTHONPATH = "backend"
$env:SCHEDULER_ENABLED = "false"
$env:AGENT_AUTOMATION_WORKER_ENABLED = "false"
$env:TRUELANCER_AUTOMATED_DISCOVERY_ENABLED = "false"
$env:EXTERNAL_EMAIL_DISPATCH_ENABLED = "false"
python -m pytest -q --tb=short
```

Frontend:

```powershell
cd frontend
$env:CI = "true"
npm test -- --watchAll=false --runInBand
npm run build
```

Use an isolated test environment and keep live external operations disabled.

## Current Limitations and Future Scope

- Full hosted acceptance testing remains pending.
- Some complex assistant requests may require clarification or separate steps.
- Detailed workflow chat reporting requires further end-to-end verification.
- Automatic assignments require approved opportunities and eligible employees.
- Real application-triggered email delivery requires provider and policy verification.
- Additional marketplace integrations require verified source authorization.
- Reliable unattended scheduling requires an always-running backend.
- Some administrative operations remain available through the authenticated UI
  rather than natural-language assistant actions.

## Project Documentation

- [Practical User Guide](README/USER_GUIDE.md)
- [Project Roadmap](README/PROJECT_ROADMAP.md)
- [Technical Documentation](README/TECHNICAL_DOCUMENTATION.md)
- [Requirement Analysis](README/REQUIREMENT_ANALYSIS.md)
- [AI Agent Architecture](README/AI_AGENT_ARCHITECTURE.md)
- [AI Assistant Module Coverage](README/AI_ASSISTANT_MODULE_COVERAGE.md)
- [Frontend-Backend Integration](README/frontend-backend-integration-reference.md)
- [Team Contributions](README/TEAM_CONTRIBUTIONS.md)

## Development Team

ScrapeScout was developed collaboratively through four major workstreams:

- Backend architecture, security and system integration.
- Frontend development and user experience.
- Opportunity discovery, qualification and Knowledge Base.
- Business operations and workflow management.

See [Team Contributions](README/TEAM_CONTRIBUTIONS.md) for detailed attribution.
