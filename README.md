# ScrapeScout

ScrapeScout combines permitted freelance-opportunity discovery with an organization-scoped business-development workspace. The original project standardized and classified software opportunities for a searchable dashboard; the approved project direction now includes assignments, outreach, follow-ups, proposals, negotiations and deal tracking.

## Objectives and features

- Normalize and review opportunities from permitted sources.
- Support organization/team assignment and auditable business-development workflows.
- Ground company information in approved Knowledge Base versions.
- Keep pricing, communication and deal decisions under explicit human authority.
- Clearly distinguish local synthetic/demo behavior from durable or production behavior.

## Technology and architecture

React frontend, FastAPI/Python backend, and Supabase Auth/PostgreSQL persistence. Production authentication uses Supabase-issued access tokens and active organization membership. The backend remains the authorization boundary; service-role access requires explicit tenant scoping. The owner has authorized bounded public Truelancer listing retrieval through ScraperAPI; the Admin route still requires its server gate and provider configuration. External message delivery and unattended scheduling remain independently gated.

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

Tasks 1 and 2 are reported complete: the approved hosted migrations and tenant-scoped persistence are in place. Task 3's provider, parser, fetch-first discovery, and hosted synthetic persistence paths have been validated. The owner reports one successful ScraperAPI retrieval from Truelancer that returned 15 listings; this is one observed request, not evidence of unrestricted access or durable availability. An earlier direct HTTP 429 was from a different retrieval path and did not indicate ScraperAPI failure. On 2026-12-18 the owner confirmed that bounded public listing retrieval through ScraperAPI is permitted. Local integrated configuration and the Render Blueprint enable the Admin discovery route, which still requires provider credentials, Supabase persistence, the approved RPCs, and an authenticated Admin. The deployed Render environment and live route were not verified in this pass. The qualification write route is enabled in local and Blueprint configuration following reported migration 14/15 postconditions, but the deployed gate and real organization's rubric were not changed or verified. Full Supabase platform recovery remains unverified.

### Historical Tasks 4 and 5 integration checkpoint (December 10, 2026; superseded below)

At that checkpoint, several controls and write APIs were unavailable. It is historical and is superseded by the Batch I status below and the current [frontend/backend integration reference](README/frontend-backend-integration-reference.md). Current local/Blueprint discovery and qualification route flags are enabled; hosted runtime readiness, persistent worker activation, and external message delivery remain separate prerequisites.

## Team

Four-member workstreams cover backend/security integration, React frontend, platform discovery and Knowledge Base, and business operations. See [Team Contributions](README/TEAM_CONTRIBUTIONS.md).

## Authoritative project documents

- [Practical User Guide](README/USER_GUIDE.md)
- [Project Roadmap](README/PROJECT_ROADMAP.md)
- [Technical Documentation](README/TECHNICAL_DOCUMENTATION.md)
- [AI Assistant module-to-action coverage](README/AI_ASSISTANT_MODULE_COVERAGE.md)
- [Requirement Analysis](README/REQUIREMENT_ANALYSIS.md)
- [Team Contributions](README/TEAM_CONTRIBUTIONS.md)
