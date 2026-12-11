from types import SimpleNamespace

import pytest

from backend import supabase_auth_http as supabase_auth


def test_password_login_uses_stateless_auth_request_and_returns_only_identity_and_access_token(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.example.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-test-key")
    captured = {}

    def request(method, url, **kwargs):
        captured.update(method=method, url=url, kwargs=kwargs)
        return SimpleNamespace(
            status_code=200,
            content=b"response",
            json=lambda: {
                "user": {"id": "auth-id", "email_confirmed_at": "confirmed"},
                "access_token": "access-token",
                "refresh_token": "must-not-be-returned",
            },
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr(supabase_auth.httpx, "request", request)
    result = supabase_auth.sign_in_with_password("user@example.test", "password")

    assert captured["method"] == "POST"
    assert captured["url"].endswith("/auth/v1/token?grant_type=password")
    assert captured["kwargs"]["headers"]["apikey"] == "public-test-key"
    assert result == {
        "user": {"id": "auth-id", "email_confirmed_at": "confirmed"},
        "access_token": "access-token",
    }
    assert "refresh_token" not in result


def test_sign_out_passes_bearer_token_without_logging_or_returning_it(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.example.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    captured = {}

    def request(method, url, **kwargs):
        captured.update(method=method, url=url, kwargs=kwargs)
        return SimpleNamespace(status_code=204, content=b"", raise_for_status=lambda: None)

    monkeypatch.setattr(supabase_auth.httpx, "request", request)

    assert supabase_auth.sign_out("test-access-token") is None
    assert captured["url"].endswith("/auth/v1/logout")
    assert captured["kwargs"]["headers"]["Authorization"] == "Bearer test-access-token"


def test_auth_http_errors_are_redacted(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.example.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")

    def request(*_args, **_kwargs):
        raise supabase_auth.httpx.ConnectError("private-token-value")

    monkeypatch.setattr(supabase_auth.httpx, "request", request)

    with pytest.raises(supabase_auth.SupabaseAuthError) as error:
        supabase_auth.sign_in_with_password("user@example.test", "password")

    assert "private-token-value" not in str(error.value)
