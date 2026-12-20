# Portable Batch G/H integrated verification

This package starts a disposable **real Supabase local native stack** (PostgreSQL, Auth, and PostgREST), applies the approved local migration chain, provisions synthetic Auth identities, runs existing SQL fixtures and the Python automation worker, restarts the database and backend, then runs authenticated Playwright browser checks. It does not use mocked persistence.

The runner never reads `.env`, never links or logs into a Supabase project, strips inherited Supabase/database/provider credentials from child processes, rejects non-loopback database/API targets, and uses only synthetic `.example.test` accounts. Truelancer discovery, Gemini, ScraperAPI, the production scheduler, and external messages stay disabled. The optional global function privilege migration is explicitly excluded.

## Supported runtime

Supabase's current experimental no-container native runtime supports Linux amd64/arm64 with glibc 2.35+ (Ubuntu 22.04+ is the documented baseline) and Apple Silicon macOS 14+. Windows and Intel macOS are not supported by native mode. This runner intentionally refuses Windows; it will not fall back to Docker or touch a host PostgreSQL service. Native runtime requirements and platform support are documented by [Supabase](https://supabase.com/docs/guides/local-development/docker-and-native-runtimes).

The native runtime is experimental and intended for one local project per environment; its processes share the host process table and file locks, so it has less isolation than containers. This harness uses one uniquely named temporary stack, a dedicated `SUPABASE_HOME`, loopback-only ports, and a disposable database. Use a compatible teammate computer or an explicitly authorized isolated environment with sufficient available RAM and disk for the selected Supabase services, frontend dependencies, Python dependencies, and Chromium. Supabase's current native-runtime guide does not specify a minimum memory figure. A first run downloads verified local service binaries, npm packages, and Chromium, so network access to npm, GitHub release assets, and Supabase's artifact host is needed. No account login is needed.

## Exact setup and execution

From the extracted bundle root on the compatible Linux/macOS machine:

```sh
python3 --version
node --version
npm --version
tar --version
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r backend/requirements.txt -r tests/portable_batch_h/requirements.txt
python tests/portable_batch_h/run_batch_h.py
```

Required versions: Python 3.11+, Node.js 20+, npm, `tar`, and the supported OS/libc/architecture above. On Linux, install Chromium's operating-system libraries if Playwright reports missing shared libraries. For Debian/Ubuntu, an administrator can run:

```sh
cd tests/portable_batch_h/browser
npm ci
sudo node node_modules/@playwright/test/cli.js install-deps chromium
cd ../../..
```

The runner installs the pinned browser package, Chromium, npm cache, TLS material, CLI home, local database and Auth test users inside unique temporary directories. They are removed after the run. Do not set project credentials or copy any `.env` file into the bundle.

The runner pins Supabase CLI 3.6.0 and Playwright Test 1.66.0 through package lockfiles. It generates an ephemeral ES256 signing key and synthetic passwords at runtime. It verifies actual Auth-issued ES256 tokens with the local JWKS and the application's existing strict JWT validation; it does not use fabricated tokens or disable authentication.

Expected final markers include:

```text
LOCAL_SUPABASE_RUNTIME=native;POSTGRES=17...;DB_PORT=<ephemeral loopback port>
LOCAL_MIGRATIONS_APPLIED=24;UNAPPROVED_GLOBAL_PRIVILEGE_MIGRATION=EXCLUDED
LOCAL_AUTH_ES256_JWKS=PASS
ACTUAL_WORKER_EVENT_SCHEDULE_CONCURRENCY=PASS
DATABASE_RESTART_PERSISTENCE=PASS
AUTHENTICATED_PLAYWRIGHT_TESTS=PASS:passed=1;failed=0
FINAL_LOCAL_INTEGRATION_RESULT=PASS;...
```

The exact browser assertion count appears in `artifacts/portable_batch_h/batch_h_portable_result.json`; sanitized run evidence is saved in the same directory. No account passwords, JWTs, Supabase keys, SQL values, or request bodies are written to the report. The disposable stack and run directory are stopped and removed at exit. If cleanup cannot stop the stack, the runner retains the exact temporary directory and prints a cleanup warning instead of deleting the CLI state needed to stop it.

## What the package verifies

- The 24 approved migrations apply in dependency order to a fresh disposable Supabase PostgreSQL 17 database. Source migration bytes are SHA-256 checked against the included manifest. Migration 02 is absent.
- Five previously approved SQL integration fixtures run against real local PostgreSQL/Auth schemas, including business persistence, authorization boundaries, workflow/action persistence, automation state, transactional event outbox, idempotency, rollback and concurrency-related invariants encoded in the SQL fixtures.
- Synthetic Auth identities are created through the real local Supabase Auth Admin API; database profiles and the isolated worker organization/team are provisioned only inside that newly created stack.
- The latest FastAPI source uses real local Supabase Auth, PostgREST and PostgreSQL. The actual Python worker races two instances over event and due-schedule work; run/workflow readback and persistence after a database restart are asserted.
- The actual React app starts with demo mode disabled. Authenticated Playwright checks cover role-aware navigation, every Project Workspace and Settings card, admin/viewer boundaries, assistant send/history/source hydration, cross-tenant conversation denial, desktop/mobile navigation, logout, and browser console/network failures.

The runner does not claim hosted verification. It tests the candidate local migration chain and current source in an isolated integrated runtime. The present Windows machine is intentionally not used for runtime execution because native Supabase is unsupported there and Docker installation/Windows upgrade were explicitly rejected.

## Cleanup and troubleshooting

The runner creates a unique `scrapescout-batch-h-run-*` directory under the system temporary directory and a separate temporary `SUPABASE_HOME`. On successful completion it stops only the stack created by this run and removes that directory. On interruption, use the printed stack ID/retained directory with that run's local CLI and `SUPABASE_HOME`; do not run a global `stack stop --all`.

If the runner returns `BLOCKED;STAGE=...`, share only that marker and sanitized diagnostic—not environment variables, test-user file contents, database URLs, or logs. No hosted Supabase URL or external provider can be used by this package.
