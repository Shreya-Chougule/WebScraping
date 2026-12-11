# ScrapeScout

ScrapeScout combines permitted freelance-opportunity discovery with an organization-scoped business-development workspace. The original project standardized and classified software opportunities for a searchable dashboard; the approved project direction now includes assignments, outreach, follow-ups, proposals, negotiations and deal tracking.

## Objectives and features

- Normalize and review opportunities from permitted sources.
- Support organization/team assignment and auditable business-development workflows.
- Ground company information in approved Knowledge Base versions.
- Keep pricing, communication and deal decisions under explicit human authority.
- Clearly distinguish local synthetic/demo behavior from durable or production behavior.

## Technology and architecture

React frontend, FastAPI/Python backend, and Supabase Auth/PostgreSQL persistence. Production authentication uses Supabase-issued access tokens and active organization membership. The backend remains the authorization boundary; service-role access requires explicit tenant scoping. Routes with unresolved provider authorization or external side effects stay gated.

## Local setup

Install dependencies in an isolated Python environment from `backend/requirements.txt`, then install frontend dependencies from the existing `frontend` lockfile using `npm ci`. Do not place server credentials in frontend variables. See [Technical Documentation](README/TECHNICAL_DOCUMENTATION.md) for exact test and startup commands.

### Isolated local demo

From a backend PowerShell window at the repository root:

```powershell
& "C:\Python313\python.exe" -m backend.run_demo
```

In a second PowerShell window:

```powershell
Set-Location "C:\Users\Admin\Desktop\WebScraping-security-integration\frontend"
$env:REACT_APP_DEMO_MODE = "true"
$env:REACT_APP_API_BASE_URL = "http://127.0.0.1:8010"
$env:BROWSER = "none"
npm start
```

The demo uses synthetic users and process-local data, binds the backend to loopback, and does not connect to Supabase, send messages, call external AI, scrape live sites, or start a scheduler. It is not production authentication or persistence.

## Current limitations

Tasks 1 and 2 are reported complete: the approved hosted migrations and tenant-scoped persistence are in place. Task 3's provider, parser, fetch-first discovery, and hosted synthetic persistence paths have been validated. The owner reports one successful ScraperAPI retrieval from Truelancer that returned 15 listings; this is a single observed request, not evidence of unrestricted access or durable availability. Earlier direct HTTP retrieval returned 429 and is not evidence that ScraperAPI failed. Production discovery remains gated pending target-specific provider/platform clarification (support ticket #52479528542). Qualification API writes remain disabled in production; migrations 14 and 15 and their hosted postconditions have been reported verified. Full Supabase platform recovery remains unverified.

### Tasks 4 and 5 integration checkpoint (December 10, 2026)

The authenticated frontend now uses tenant-scoped backend data for qualification, assignments, team membership/directory, notifications, projects/analytics/exports, assistant history, Knowledge Base, and the existing business-operation modules. Production UI paths do not fall back to demo records. Controls that would send a message, run a scheduler, initiate live discovery, or write qualification without the production feature gate remain disabled. Team membership/invitation/role/availability mutations are not available through the approved API contract; platform outcome metrics remain unavailable without the event ledger. These are integration limitations, not claims of hosted browser validation. See the [frontend/backend integration reference](README/frontend-backend-integration-reference.md) for route and capability details.

## Team

Four-member workstreams cover backend/security integration, React frontend, platform discovery and Knowledge Base, and business operations. See [Team Contributions](README/TEAM_CONTRIBUTIONS.md).

## Authoritative project documents

- [Project Roadmap](README/PROJECT_ROADMAP.md)
- [Technical Documentation](README/TECHNICAL_DOCUMENTATION.md)
- [Requirement Analysis](README/REQUIREMENT_ANALYSIS.md)
- [Team Contributions](README/TEAM_CONTRIBUTIONS.md)
