"""Loopback-only launcher for the synthetic ScrapeScout demo.

Run: ``python -m backend.run_demo``. This entrypoint does not import or start
the production application and cannot bind to a non-loopback interface.
"""

import os
import sys
from pathlib import Path

# Explicitly select the test-only in-memory service binding before importing
# the isolated app. These settings are process-local and never written to env
# files or deployment configuration.
os.environ["APP_ENV"] = "test"
os.environ["ENVIRONMENT"] = "test"
os.environ["AUTH_MODE"] = "legacy"
os.environ["AUTH_REQUIRED"] = "true"
os.environ["ALLOW_GUEST_AUTH"] = "false"
os.environ["SCHEDULER_ENABLED"] = "false"

_project_root = Path(__file__).resolve().parents[1]
_backend_root = _project_root / "backend"
if str(_backend_root) not in sys.path:
    sys.path.insert(0, str(_backend_root))

import uvicorn

from backend.demo_app import create_demo_app


app = create_demo_app()


def main() -> None:
    uvicorn.run(app, host="127.0.0.1", port=8010, reload=False, access_log=False)


if __name__ == "__main__":
    main()
