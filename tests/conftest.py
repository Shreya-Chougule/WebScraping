"""Explicit test-only configuration and Supabase client isolation.

The production application requires real Supabase configuration during import.
Tests set inert sentinels before importing application modules and replace the
client factory with a fail-fast fake. This module is loaded by pytest only.
"""

import os
from unittest.mock import patch


_TEST_SUPABASE_URL = "https://supabase.test.invalid"
_TEST_SUPABASE_KEY = "pytest-placeholder-not-a-credential"

# Set these unconditionally so a developer's shell or .env cannot cause tests
# to initialize a client using real project settings. main.load_dotenv() uses
# override=False, so it will preserve these test-only values.
os.environ["SUPABASE_URL"] = _TEST_SUPABASE_URL
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = _TEST_SUPABASE_KEY
os.environ["ENVIRONMENT"] = "test"
os.environ["APP_ENV"] = "test"
os.environ["AUTH_MODE"] = "legacy"
os.environ["AUTH_REQUIRED"] = "false"
os.environ["ALLOW_GUEST_AUTH"] = "true"
os.environ["SCRAPESCOUT_TEST_LEGACY_PROJECT_ENDPOINTS"] = "1"
os.environ["JWT_SECRET_KEY"] = "pytest-only-signing-key-not-a-credential"
# Isolate production feature gates from a developer's opt-in `.env`; tests that
# exercise an enabled capability must opt in explicitly with monkeypatch.
for _feature_gate in (
    "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED",
    "HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED",
    "QUALIFICATION_ATOMIC_RPC_ENABLED",
    "SCHEDULER_ENABLED",
    "AGENT_ACTION_PERSISTENCE_ENABLED",
    "AGENT_WORKFLOW_PERSISTENCE_ENABLED",
    "AGENT_AUTOMATION_WORKER_ENABLED",
    "AGENT_AUTOMATION_EVENT_LEDGER_ENABLED",
    "AGENT_AUTOMATION_GLOBAL_CONTROL_ENABLED",
    "PLATFORM_OUTCOME_LEDGER_ENABLED",
    "WORKFORCE_SKILLS_ENABLED",
    "TEAM_MANAGEMENT_WRITES_ENABLED",
    "TEAM_MANAGER_INVITATION_WORKFLOW_ENABLED",
    "MULTI_ADMIN_MANAGEMENT_ENABLED",
    "INVITATION_EMAIL_DELIVERY_ENABLED",
    "INTERNAL_NOTIFICATION_EMAIL_ENABLED",
    "EXTERNAL_EMAIL_DISPATCH_ENABLED",
):
    os.environ[_feature_gate] = "false"
# Never let the local developer .env turn a test into a real backend or
# provider request. `load_dotenv(override=False)` must preserve these empty
# test values when application modules are imported during collection.
for _secret_name in (
    "SCRAPESCOUT_API_EMAIL",
    "SCRAPESCOUT_API_PASSWORD",
    "GEMINI_API_KEY",
    "SCRAPER_API_KEY",
    "SUPABASE_ANON_KEY",
    "RESEND_API_KEY",
):
    os.environ[_secret_name] = ""
os.environ["OUTBOUND_EMAIL_PROVIDER"] = ""
os.environ["RESEND_FROM_EMAIL"] = ""


class _TestSupabaseClient:
    """Fail-fast stand-in that makes accidental database use visible."""

    def table(self, *_args, **_kwargs):
        raise AssertionError(
            "A test attempted Supabase access without installing a fake table."
        )


def _create_test_supabase_client(url: str, key: str) -> _TestSupabaseClient:
    if url != _TEST_SUPABASE_URL or key != _TEST_SUPABASE_KEY:
        raise RuntimeError(
            "Tests may only initialize the explicitly configured fake Supabase client."
        )
    return _TestSupabaseClient()


# Patch before test modules import backend.main. Do not add a production
# fallback: this patch exists only in pytest's conftest loading process.
from backend import supabase_client  # noqa: E402

_client_factory_patch = patch.object(
    supabase_client,
    "create_client",
    side_effect=_create_test_supabase_client,
)
_client_factory_patch.start()
