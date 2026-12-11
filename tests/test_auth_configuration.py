import pytest
from fastapi import HTTPException

from backend import auth


def clear_auth_environment(monkeypatch):
    for key in (
        "ENVIRONMENT", "APP_ENV", "AUTH_MODE", "AUTH_REQUIRED",
        "ALLOW_GUEST_AUTH", "SUPABASE_ANON_KEY", "FRONTEND_ORIGINS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_blank_environment_resolves_explicit_app_env_without_legacy_fallback(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "placeholder-public-key")
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://app.example.test")

    assert auth.get_environment() == "production"
    assert auth.supabase_tokens_enabled() is True
    auth.validate_auth_configuration()


def test_conflicting_environment_variables_fail_closed(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="conflict"):
        auth.get_environment()


@pytest.mark.parametrize("environment", [None, "", "invalid"])
def test_missing_blank_or_invalid_environment_fails_closed(monkeypatch, environment):
    clear_auth_environment(monkeypatch)
    if environment is not None:
        monkeypatch.setenv("ENVIRONMENT", environment)
    with pytest.raises(RuntimeError, match="valid ENVIRONMENT"):
        auth.get_environment()


def test_missing_auth_mode_fails_closed(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    with pytest.raises(RuntimeError, match="AUTH_MODE must be explicitly"):
        auth.validate_auth_configuration()


def test_invalid_guest_auth_setting_fails_configuration_validation(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_MODE", "legacy")
    monkeypatch.setenv("ALLOW_GUEST_AUTH", "sometimes")

    with pytest.raises(RuntimeError, match="ALLOW_GUEST_AUTH must be"):
        auth.validate_auth_configuration()


def test_production_rejects_legacy_mode_and_invalid_auth_required(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "legacy")
    with pytest.raises(RuntimeError, match="require AUTH_MODE=supabase"):
        auth.validate_auth_configuration()

    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("AUTH_REQUIRED", "maybe")
    with pytest.raises(RuntimeError, match="AUTH_REQUIRED must be"):
        auth.validate_auth_configuration()


def test_production_requires_auth_key_and_https_frontend_origins(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_MODE", "supabase")
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "placeholder-public-key")
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://app.example.test")

    auth.validate_auth_configuration()

    monkeypatch.setenv("ALLOW_GUEST_AUTH", "true")
    with pytest.raises(RuntimeError, match="Guest authentication"):
        auth.validate_auth_configuration()

    monkeypatch.delenv("ALLOW_GUEST_AUTH")
    monkeypatch.setenv("FRONTEND_ORIGINS", "http://app.example.test")
    with pytest.raises(RuntimeError, match="HTTPS FRONTEND_ORIGINS"):
        auth.validate_auth_configuration()

    monkeypatch.setenv("FRONTEND_ORIGINS", "https://app.example.test")
    monkeypatch.delenv("SUPABASE_ANON_KEY")
    with pytest.raises(RuntimeError, match="SUPABASE_ANON_KEY"):
        auth.validate_auth_configuration()


def test_legacy_auth_requires_explicit_development_mode_and_guest_opt_in(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_MODE", "legacy")

    auth.validate_auth_configuration()
    assert auth.local_auth_enabled() is True
    assert auth.guest_auth_enabled() is False

    monkeypatch.setenv("ALLOW_GUEST_AUTH", "true")
    assert auth.guest_auth_enabled() is True


def test_supabase_mode_does_not_issue_or_accept_custom_hs256(monkeypatch):
    clear_auth_environment(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("AUTH_MODE", "supabase")

    with pytest.raises(RuntimeError, match="Custom HS256 token issuance"):
        auth.create_access_token({"sub": "sample", "role": "admin"})
    with pytest.raises(HTTPException) as error:
        auth.decode_access_token("not-a-token")
    assert error.value.status_code == 401
