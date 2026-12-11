"""Regression coverage for test-only Supabase configuration isolation."""

import os
import subprocess
import sys
from pathlib import Path

import backend.main as main_module


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def test_test_configuration_imports_app_with_fake_supabase_client():
    assert os.environ["SUPABASE_URL"] == "https://supabase.test.invalid"
    assert os.environ["SUPABASE_SERVICE_ROLE_KEY"] == (
        "pytest-placeholder-not-a-credential"
    )
    assert main_module.supabase.__class__.__name__ == "_TestSupabaseClient"


def test_production_import_fails_when_supabase_configuration_is_missing():
    child_env = os.environ.copy()
    for name in (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_KEY",
        "SUPABASE_JWT_SECRET",
        "JWT_SECRET_KEY",
    ):
        child_env.pop(name, None)

    child_env["ENVIRONMENT"] = "production"
    child_env["APP_ENV"] = "production"
    child_env["PYTHONPATH"] = os.pathsep.join(
        (str(REPOSITORY_ROOT), str(REPOSITORY_ROOT / "backend"))
    )

    # Prevent a local .env file from supplying values in this isolated
    # production-configuration check. No application or network process starts.
    import_code = (
        "import dotenv; "
        "dotenv.load_dotenv = lambda *args, **kwargs: False; "
        "import backend.main"
    )
    result = subprocess.run(
        [sys.executable, "-c", import_code],
        cwd=REPOSITORY_ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "Supabase environment variables are missing." in result.stderr
