# ScrapeScout isolated local demo

This demo is a separate local-only FastAPI application. It is not imported by
`backend.main`, Render, or the production frontend build. It binds only to
`127.0.0.1:8010`, uses process-local organization-bound repositories, and does
not connect to Supabase, send messages, call an AI provider, scrape a platform,
or start a scheduler.

## Start the backend

From the repository root in PowerShell:

```powershell
& "C:\Python313\python.exe" -m backend.run_demo
```

The launcher sets test-only service-binding environment values inside that
process, requires bearer authentication, disables guest authentication, and
binds to loopback. Do not add these settings to production or staging
configuration.

## Start the frontend

In a second PowerShell window:

```powershell
Set-Location frontend
$env:REACT_APP_DEMO_MODE = "true"
$env:REACT_APP_API_BASE_URL = "http://127.0.0.1:8010"
npm start
```

The local demo flag is ignored by production builds. The UI shows a synthetic
data banner, and it does not switch into demo mode when an ordinary API request
fails. To return to the normal local frontend, unset `REACT_APP_DEMO_MODE` and
restart the development server.

## Synthetic users

Choose one of these identities on the demo sign-in screen:

| User | Role/scope |
|---|---|
| `admin` | Organization Admin |
| `manager` | Team Manager for one synthetic team |
| `employee` | Employee member of one synthetic team |
| `viewer` | Read-only Viewer |
| `reviewer` | Admin with an explicit synthetic `review_pricing` capability |
| `other-admin` | Admin in a separate synthetic organization |

These are public demo identities, not credentials. The demo bearer format is
only accepted by the isolated app. It does not authenticate against the main
application. Sign-out clears the local browser session; there is no production
token or server-side session to revoke.

## Available and unavailable behavior

The isolated app mounts existing team, platform-capability, Knowledge Base,
chat and Business Operations routers using synthetic providers. Assignment,
contact, template, communication, follow-up, deal, proposal, pricing-review,
negotiation and chat requests use the existing service contracts. Mock
communication adapters never deliver messages externally. Chat uses the local
deterministic provider, organization-scoped synthetic opportunity records and
approved synthetic knowledge. Project queries return bounded record references;
Team Manager opportunity search is unavailable without verified team ownership;
assignment/deal/proposal retrieval is explicitly unavailable. It does not call
a live AI provider.

The Knowledge Base demo exposes synthetic read-only documents and versions;
upload, approval, rejection and retirement need durable storage and approved
review persistence. Manual platform ingestion and opportunity qualification
remain unavailable: the repository has no approved qualification service/API
contract, and platform persistence is not configured in the demo. Team
membership mutations, notification durability, background follow-up execution,
and all production Business Operations, `/platforms`, and `/knowledge` route
activation remain unavailable. The demo's `/demo/notifications` feed is
process-local and recipient-scoped; it is not the production notification API.

The full main app remains the production contract boundary. No demo route is
registered there. Local synthetic test results do not establish production or
staging readiness.
