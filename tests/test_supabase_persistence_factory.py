import pytest

from backend.src.business_ops import supabase_factory


def _env(monkeypatch, **values):
    defaults = {
        "ENVIRONMENT": "test",
        "APP_ENV": "test",
        "AUTH_MODE": "supabase",
        "AUTH_REQUIRED": "true",
        "ALLOW_GUEST_AUTH": "false",
        "SUPABASE_URL": "https://project.example.test",
        "SUPABASE_SERVICE_ROLE_KEY": "synthetic-test-key",
        "SUPABASE_ANON_KEY": "synthetic-anon-key",
        "FRONTEND_ORIGINS": "https://frontend.example.test",
        "PERSISTENCE_MODE": "supabase",
    }
    defaults.update(values)
    for name, value in defaults.items():
        monkeypatch.setenv(name, value)


def test_factory_uses_existing_http_client_factory_without_exposing_config(monkeypatch):
    _env(monkeypatch)
    observed = []
    fake = object()
    monkeypatch.setattr(supabase_factory, "create_client", lambda url, key: observed.append((url, key)) or fake)
    assert supabase_factory.create_persistent_supabase_client() is fake
    assert observed == [("https://project.example.test", "synthetic-test-key")]


@pytest.mark.parametrize(
    "values",
    [
        {"SUPABASE_URL": ""},
        {"SUPABASE_SERVICE_ROLE_KEY": ""},
        {"ENVIRONMENT": "production", "APP_ENV": "development"},
        {"ENVIRONMENT": "development", "APP_ENV": "development", "PERSISTENCE_MODE": ""},
        {"ENVIRONMENT": "production", "APP_ENV": "production", "AUTH_MODE": "legacy"},
        {"SUPABASE_URL": "http://remote.example.test"},
        {"SUPABASE_URL": "https://user:pass@project.example.test"},
    ],
)
def test_factory_fails_closed_without_creating_client(monkeypatch, values):
    _env(monkeypatch, **values)
    calls = []
    monkeypatch.setattr(supabase_factory, "create_client", lambda *_: calls.append(True))
    with pytest.raises(supabase_factory.SupabasePersistenceConfigurationError):
        supabase_factory.create_persistent_supabase_client()
    assert calls == []


def test_factory_does_not_echo_sdk_errors_or_credentials(monkeypatch):
    _env(monkeypatch)
    def fail(*_):
        raise RuntimeError("synthetic-test-key request details")
    monkeypatch.setattr(supabase_factory, "create_client", fail)
    with pytest.raises(supabase_factory.SupabasePersistenceConfigurationError) as error:
        supabase_factory.create_persistent_supabase_client()
    assert "synthetic-test-key" not in str(error.value)
