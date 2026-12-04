# ScrapeScout – Frontend and Backend Integration Documentation

**Project:** ScrapeScout – EDI Web & App Project Discovery Tool  
**Reviewed:** December 4, 2026
**Backend:** Python – FastAPI  
**Frontend:** React.js  
**Database:** Supabase (PostgreSQL)

---

## 1. Introduction

This document records the frontend API call sites and backend routes/schemas present in the repository. It is a code-level integration inventory, not evidence that a deployed API, database write, scheduler, or end-to-end workflow was run successfully.

The frontend uses implemented REST endpoints for project discovery and management, sources, keywords, analytics, scraping history, notifications, and schedules. Some adjacent features remain local/demo-only or depend on runtime configuration described below.

## 2. System Architecture

The integrated application follows a three-layer architecture:

1. **Frontend Layer:** React.js application responsible for the user interface and user interactions.
2. **Backend Layer:** FastAPI application responsible for API requests, filtering, processing, validation, and business logic.
3. **Database Layer:** Supabase PostgreSQL database responsible for persistent project and application data.

### Application Data Flow

```text
User
  |
  v
React Frontend
  |
  | HTTP Requests (REST API)
  v
FastAPI Backend
  |
  | Database Operations
  v
Supabase PostgreSQL
  |
  v
FastAPI JSON / CSV Response
  |
  v
React Frontend
  |
  v
Dashboard / Search / Daily Opportunities / Export
```

## 3. Technology Stack

| Component | Technology |
|---|---|
| Frontend | React.js |
| Frontend Styling | CSS |
| Backend | Python |
| API Framework | FastAPI |
| API Server | Uvicorn |
| Database | Supabase PostgreSQL |
| API Communication | HTTP / REST |
| Data Format | JSON |
| Export Format | CSV and XLSX |
| Cross-Origin Support | FastAPI CORSMiddleware |

## 4. Backend API Configuration

The backend application is located in:

`backend/main.py`

The FastAPI application is initialized using:

```python
app = FastAPI(title="Project Discovery Tool API")
```

### CORS Configuration

Cross-Origin Resource Sharing (CORS) is enabled to allow the React frontend and FastAPI backend to communicate when running on different local development ports.

Current configuration:

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

**Production consideration:** The wildcard origin should be replaced with explicitly permitted frontend origins before production deployment. Credentials should only be enabled when the authentication design requires them.

### Supabase Connection

The backend loads its database credentials through environment variables:

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`

The service-role key must remain on the backend and must never be exposed in frontend code.

## 5. Frontend API Configuration

The API client is located in:

`frontend/src/services/apiClient.js`

The API base URL is configured as:

```javascript
export const API_BASE_URL = (
  process.env.REACT_APP_API_BASE_URL || 'http://127.0.0.1:8000'
).replace(/\/$/, '');
```

This allows the frontend to communicate with the locally running FastAPI backend.

For another environment, the frontend API URL can be configured using:

`REACT_APP_API_BASE_URL`

Example:

```env
REACT_APP_API_BASE_URL=http://127.0.0.1:8000
```

The frontend uses HTTP requests to retrieve data and submit operations to the backend.

## 6. Integrated API Endpoints

The following list reflects frontend call sites and routes currently defined in `backend/main.py`. Route presence in code does not verify a live backend or database connection.

| API Endpoint | Method | Frontend Functionality |
|---|---|---|
| `/auth/login` | POST | Authenticates and receives a backend JWT |
| `/auth/register` | POST | Registers a viewer account; also used by the admin team form |
| `/auth/me` | GET | Validates/loads the current user profile |
| `/auth/logout` | POST | Sends a logout request before clearing the local frontend session |
| `/users` | GET | Loads the admin-only user directory |
| `/projects` | GET, POST | Loads the complete project list; creates an opportunity |
| `/projects/search` | GET | Searches and filters projects with `limit`/`offset` pagination |
| `/projects/{project_id}` | GET, PATCH, DELETE | Reads/updates details; deletes for admins |
| `/projects/export` | GET | Downloads filtered CSV or XLSX data (`format=csv`, `excel`, or `xlsx`) |
| `/sources` | GET, POST | Lists and creates sources; GET accepts `is_active` |
| `/sources/{source_id}` | PATCH | Updates a source or active state |
| `/keywords` | GET, POST | Lists and creates classification keywords |
| `/keywords/{keyword_id}` | PATCH, DELETE | Updates or deletes a keyword |
| `/analytics/dashboard` | GET | Retrieves dashboard statistics and upcoming schedule summaries |
| `/analytics/daily-opportunities` | GET | Retrieves date-specific opportunity data (`date` query parameter) |
| `/scraping-runs` | GET | Retrieves run history; frontend requests `limit=50` and `offset` |
| `/scrape/truelancer/manual` | POST | Starts the manual Truelancer scraping pipeline |
| `/schedules` | GET, POST | Lists and saves recurring schedules |
| `/schedules/{schedule_id}` | PATCH, DELETE | Updates or deletes a saved schedule |
| `/schedules/{schedule_id}/pause` | POST | Pauses a saved schedule |
| `/schedules/{schedule_id}/resume` | POST | Resumes a saved schedule |
| `/schedules/status` | GET | Reports scheduler configuration and worker state |
| `/notifications` | GET, POST | Lists notifications; admin publishes a notification |
| `/notifications/{notification_id}/read` | PATCH | Marks one notification as read |
| `/notifications/read-all` | POST | Marks all visible notifications as read |

FastAPI also defines `POST /scraping-runs` and `PATCH /scraping-runs/{run_id}`, but the frontend does not call those routes directly. The manual scraping endpoint records runs as part of its backend workflow.

The notifications GET route accepts `unread_only` and `limit` (1–100), but has no `offset` or cursor parameter. The frontend notifications page requests up to 100 records and filters only the returned set. The notification implementation can fall back to process-local memory when database operations fail; a successful HTTP response alone therefore does not prove durable database persistence.

The proposed routes described in `README/Proposed-Backend-API-Contracts.md` are proposals and are not part of the implemented endpoint list.

## 7. Integrated Frontend Modules

### 7.1 Dashboard Analytics

The dashboard retrieves its statistics from:

`GET /analytics/dashboard`

The response provides:

- Total projects.
- Projects added today.
- Inserted and duplicate counts for today.
- Project counts by type.
- Project counts by source.
- Scraping run statistics.
- Scheduler enablement configuration and upcoming schedule summaries.

The frontend uses these values to populate dashboard cards and summaries. The separate `GET /schedules/status` response (`scheduler_enabled`, `running`, and `default_timezone`) is the runtime status source; saved schedules or dashboard summaries alone do not prove that the scheduler process is running.

Dashboard responses are checked for a non-negative `total_projects` count and valid types for optional analytics fields. Malformed responses surface as errors rather than being presented as empty statistics.

### 7.2 Project Listing

The frontend loads filtered/paginated project results through `GET /projects/search` and also loads the complete list through `GET /projects` for dashboard distributions and filter metadata. The complete-list route has no frontend pagination.

The project listing supports loading additional search results through the backend `limit`/`offset` parameters. Project detail reads and edits use `GET` and `PATCH /projects/{project_id}`; deletion uses the admin-only `DELETE` route. Project creation uses `POST /projects`.

### 7.3 Search and Filtering

The search module communicates with:

`GET /projects/search`

Supported backend query parameters include:

- `search`
- `project_type`
- `technology`
- `location`
- `source_id`
- `category`
- `posted_from`
- `posted_to`
- `limit`
- `offset`

The frontend sends the search and filter values currently supported by its user interface, including keyword search, project type, and category.

The backend performs the filtering and returns the matching project records.

### 7.4 Daily Project Opportunities

The daily opportunities section communicates with:

`GET /analytics/daily-opportunities`

It supports date-based retrieval of project opportunities.

The frontend provides a date selector and displays the corresponding response, including:

- Selected date.
- Total number of opportunities.
- Project details.
- Historical-date information.

The backend uses the `Asia/Kolkata` timezone to calculate the daily date boundaries.

The frontend validates the response's `total_projects` and `projects` fields. On refresh failure it retains the last successful response and reports that it may be stale.

### 7.5 Add and Manage Opportunities

The frontend creates project records using:

`POST /projects`

Project detail updates use `PATCH /projects/{project_id}` with the `ProjectUpdate` fields in `backend/schemas.py`. The backend validates submitted information and handles insertion, update, and duplicate conflicts.

### 7.6 Delete Opportunity

The frontend sends a DELETE request to:

`DELETE /projects/{project_id}`

The backend processes the deletion request and returns the corresponding API response.

### 7.7 CSV and XLSX Export

The export functionality communicates with:

`GET /projects/export`

The frontend sends the active search and filter parameters to the backend.

The frontend requests `format=csv` or `format=excel`; the backend returns CSV or XLSX content. The frontend receives the response as a Blob and initiates a browser download.

This makes export consistent with the backend search and filtering logic.

### 7.8 Scraping Activity and Manual Fetch

The dashboard displays summary statistics from `/analytics/dashboard`. The Scraping Activity page loads run rows from `GET /scraping-runs` using `limit` and `offset`. The frontend starts a Truelancer run with `POST /scrape/truelancer/manual`; the backend performs the pipeline and records its run. The frontend does not directly create or patch `/scraping-runs`.

The displayed information includes:

- Total scraping runs.
- Successful runs.
- Failed runs.
- Currently running jobs.

### 7.9 Sources and Classification Keywords

Automation Settings loads sources from `GET /sources` and keywords from `GET /keywords`. It creates sources/keywords with `POST`, updates source fields and active state plus keyword fields with `PATCH`, and deletes keywords with `DELETE /keywords/{keyword_id}`. These routes and `Source*`/`Keyword*` schemas are implemented in the backend. The dashboard separately requests active sources with `GET /sources?is_active=true`.

### 7.10 Recurring Schedules

The Scheduler UI calls `GET /schedules`, `POST /schedules`, `PATCH /schedules/{schedule_id}`, `DELETE /schedules/{schedule_id}`, and the pause/resume actions. It also reads `GET /schedules/status`. Schedule storage depends on the configured database table/migration. A schedule being saved or enabled is not proof of an executing worker; use the status response's `running` field for runtime state.

### 7.11 Notifications

The header and Notifications Center use `GET /notifications`; the center requests up to 100 records and supports local search over that returned page. Read receipts use `PATCH /notifications/{notification_id}/read` and `POST /notifications/read-all`. Admin publication uses `POST /notifications`. The API does not provide offset-based pagination, and backend notification helpers may use in-memory fallback storage when database operations fail, so durable persistence has not been verified by the frontend.

### 7.12 Team Management and Account Settings

The admin Team page reads the directory from `GET /users` and creates viewer accounts through `POST /auth/register`. Role-edit and activate/deactivate controls are intentionally unavailable: the backend has no corresponding mutation route. `GET /auth/me` returns the current user's profile, but there is no profile-update endpoint. General Settings displays that profile and stores the theme preference in browser `localStorage`; it does not save profile edits to the server.

### 7.13 Qualified Leads and Assignments

Both modules use backend project records; the admin roster can read `/users`. Commercial-fit scoring, qualification status overrides, reviewer notes, employee availability, and project assignment choices are client-side demo/session state. There are no implemented `/qualifications`, `/employees`, or `/assignments` backend routes. The UI labels these values as mock/demo and does not present them as server-persisted.

### 7.14 AI Assistant and Floating Chatbot

Both chatbot interfaces use the local mock response in `frontend/src/mocks/chatbotMock.js`. They do not call a chatbot endpoint, an AI provider, or project-search APIs. The interface labels responses as local demo content; the chatbot API contract remains pending.

## 8. Running the Integrated Application

Both the frontend and backend must be running simultaneously during local development.

### Step 1: Activate the Python Virtual Environment

From the project root directory, open PowerShell and run:

```powershell
.\.venv\Scripts\Activate.ps1
```

### Step 2: Start the Backend

Run:

```powershell
uvicorn backend.main:app --reload
```

Backend URL:

`http://127.0.0.1:8000`

FastAPI interactive API documentation:

`http://127.0.0.1:8000/docs`

### Step 3: Start the Frontend

Open a second terminal in the project root directory.

Run:

```powershell
npm --prefix .\frontend start
```

Frontend URL:

`http://localhost:3000`

### Step 4: Use the Application

Open the frontend in a browser.

The frontend sends requests to the backend, which retrieves or processes the required information and returns the API responses.

**Important:** Keep both terminal processes running while using the integrated application.

## 9. Error Handling

The frontend handles API request failures and displays error messages when requests cannot be completed.

Common integration issues include:

| Error | Possible Cause |
|---|---|
| NetworkError | Backend is not running or cannot be reached |
| CORS error | Frontend origin is not permitted by backend CORS settings |
| HTTP 404 | Requested API endpoint does not exist |
| HTTP 422 | Invalid request parameters or request data |
| HTTP 500 | Backend processing or database error |

If the backend cannot start, check its terminal output before troubleshooting the frontend.

## 10. Security Considerations

The following security improvements should be addressed before production deployment:

1. Restrict CORS to approved frontend origins.
2. Keep authentication enabled in production (`ENVIRONMENT=production` or `AUTH_REQUIRED=true`).
3. Review endpoint-level authorization; frontend admin-only controls are not a security boundary.
4. Complete role-based authorization for all privileged API operations.
5. Keep Supabase service-role credentials exclusively on the backend.
6. Validate and sanitize user-submitted data.
7. Review CSV export handling to prevent spreadsheet formula injection.
8. Configure HTTPS for production deployment.

The frontend calls the FastAPI login and registration routes, stores the returned bearer token in `localStorage`, and calls `GET /auth/me` when a stored token is present. The API client sends the token in the `Authorization: Bearer` header and clears the frontend session on unauthorized responses. The backend middleware requires authentication in production or when `AUTH_REQUIRED=true`; in the default development configuration, that middleware does not require authentication. Some routes also have explicit authenticated/admin dependencies, so access enforcement varies by route and deployment configuration. The logout route is called by the frontend, which then clears its local session.

## 11. Current Integration Status

This status describes code and contracts present in the repository. No live API, database persistence, scheduler execution, or browser-to-backend workflow is certified by this document.

| Feature | Status |
|---|---|
| Dashboard and analytics | Frontend calls implemented analytics, project, source, and run routes; live data availability is environment-dependent |
| Projects and Project Details | List/search/create/detail/update/delete routes and schemas exist; export supports CSV and XLSX |
| Sources and Keywords | Backend CRUD routes exist and Automation Settings calls them |
| Scraping Activity and manual fetch | Run-history and manual Truelancer routes exist and are called |
| Notifications | Routes exist; pagination is limited to `limit` without offset, and backend code has an in-memory fallback |
| Recurring schedules | CRUD and pause/resume routes exist; runtime status has a separate `running` field and storage/runtime depend on deployment |
| Team Management | Admin directory read and viewer registration are supported; role/status mutation is not |
| General Settings | Theme preference is browser-local; profile is read-only from auth state |
| Qualified Leads | Projects are backend data; commercial scoring, status overrides, and notes are local demo state |
| Assignments | Projects and (for admins) roster users are backend data; assignments and availability are local demo state |
| AI Assistant and floating chatbot | Local mock replies only; no chatbot API or AI provider connection |

Verify each deployed API, database migration, authorization setting, scheduler state, and write/export flow in its target environment before treating it as operational.

## 12. Future Improvements

The following improvements are planned or remain relevant:

- Add URL-based frontend routes if direct links/bookmarkable pages are required.
- Complete endpoint-level role authorization.
- Implement backend commercial qualification and assignment/availability APIs.
- Add user role/profile update APIs if those actions are required.
- Add notification pagination if notification history must be paged beyond the first 100 records.
- Finalize a chatbot API contract before replacing the local mock.
- Verify scheduler execution in the deployed runtime; saved schedule configuration is not execution evidence.
- Improve scraping retry and recovery handling.
- Perform end-to-end testing of the scraping-to-database-to-dashboard workflow.
- Configure production deployment and monitoring.
- Apply production security configurations.

**Conclusion**

The repository contains frontend integrations for the implemented backend contracts, alongside clearly identified local/demo features. Code presence does not establish deployed availability or database persistence. Comprehensive frontend and integration testing is tracked separately.
