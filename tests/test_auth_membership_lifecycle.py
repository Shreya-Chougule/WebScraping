import sys
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import main
from schemas import InvitationAccept, UserLogin, UserRegister


def request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


def test_supabase_login_returns_supabase_token_and_database_membership(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)
    monkeypatch.setattr(main, "supabase_password_sign_in", lambda _email, _password: {
        "user": {
            "id": "auth-user-id",
            "email_confirmed_at": "2026-01-01T00:00:00Z",
            "user_metadata": {"role": "admin", "organization_id": "untrusted"},
        },
        "access_token": "supabase-access-token",
    })
    monkeypatch.setattr(
        main,
        "resolve_membership_context",
        lambda _client, _user_id: {
            "id": "auth-user-id",
            "email": "owner@example.test",
            "full_name": "Owner",
            "role": "employee",
            "organization_id": "org-from-database",
            "membership_id": "membership-id",
            "team_ids": (),
        },
    )

    result = main.login(UserLogin(email="owner@example.test", password="password"), request())

    assert result["access_token"] == "supabase-access-token"
    assert result["user"]["role"] == "employee"
    assert result["user"]["organization_id"] == "org-from-database"


def test_supabase_login_rejects_unconfirmed_email(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)
    monkeypatch.setattr(main, "supabase_password_sign_in", lambda _email, _password: {
        "user": {"id": "auth-user-id", "email_confirmed_at": None},
        "access_token": "unconfirmed-token",
    })
    membership_called = False

    def resolve(*_args):
        nonlocal membership_called
        membership_called = True
        raise AssertionError("Unconfirmed accounts must not resolve a membership.")

    monkeypatch.setattr(main, "resolve_membership_context", resolve)

    with pytest.raises(HTTPException) as error:
        main.login(UserLogin(email="owner@example.test", password="password"), request())

    assert error.value.status_code == 403
    assert membership_called is False


def test_supabase_login_does_not_succeed_when_membership_resolution_fails(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)
    monkeypatch.setattr(main, "supabase_password_sign_in", lambda _email, _password: {
        "user": {"id": "auth-user-id", "email_confirmed_at": "2026-01-01T00:00:00Z"},
        "access_token": "supabase-access-token",
    })

    def fail_membership(*_args):
        raise HTTPException(status_code=503, detail="membership unavailable")

    monkeypatch.setattr(main, "resolve_membership_context", fail_membership)

    with pytest.raises(HTTPException) as error:
        main.login(UserLogin(email="owner@example.test", password="password"), request())
    assert error.value.status_code == 503


def test_supabase_invitation_login_hashes_token_and_uses_verified_auth_subject(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)
    raw_token = "A" * 43
    monkeypatch.setattr(main, "supabase_password_sign_in", lambda _email, _password: {
        "user": {
            "id": "auth-user-id",
            "email_confirmed_at": "2026-01-01T00:00:00Z",
        },
        "access_token": "supabase-access-token",
    })
    rpc_calls = []

    class RpcCall:
        def execute(self):
            return SimpleNamespace(data="membership-id", error=None)

    class RpcClient:
        def table(self, _name):
            return object()

        def rpc(self, name, params):
            rpc_calls.append((name, params))
            return RpcCall()

    monkeypatch.setattr(main, "supabase", RpcClient())
    monkeypatch.setattr(main, "resolve_membership_context", lambda _client, user_id: {
        "id": user_id,
        "email": "invitee@example.test",
        "full_name": "Invitee",
        "role": "employee",
        "organization_id": "org-from-rpc",
        "membership_id": "membership-id",
        "team_ids": (),
    })
    login_request = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-request-id": "invite-flow-test"},
    )

    result = main.login(UserLogin(
        email="invitee@example.test", password="password", invitation_token=raw_token,
    ), login_request)

    assert result["user"]["organization_id"] == "org-from-rpc"
    assert len(rpc_calls) == 1
    assert rpc_calls[0][0] == "accept_organization_invitation"
    assert rpc_calls[0][1]["p_auth_user_id"] == "auth-user-id"
    assert rpc_calls[0][1]["p_token_digest"] == hashlib.sha256(raw_token.encode("ascii")).hexdigest()
    assert raw_token not in repr(rpc_calls)


def test_authenticated_invitation_acceptance_validates_jwt_and_returns_database_membership(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)
    monkeypatch.setattr(main, "validate_supabase_access_token", lambda token: {"sub": "verified-auth-id"} if token == "signed-token" else {})
    raw_token = "B" * 43
    rpc_calls = []

    class RpcCall:
        def execute(self):
            return SimpleNamespace(data="created-membership", error=None)

    class RpcClient:
        def table(self, _name):
            return object()

        def rpc(self, name, params):
            rpc_calls.append((name, params))
            return RpcCall()

    monkeypatch.setattr(main, "supabase", RpcClient())
    monkeypatch.setattr(main, "resolve_membership_context", lambda _client, user_id: {
        "id": user_id,
        "email": "invitee@example.test",
        "role": "employee",
        "organization_id": "org-a",
        "membership_id": "created-membership",
    })
    request_with_id = SimpleNamespace(headers={"x-request-id": "accept-test"})
    response = main.accept_organization_invitation(
        InvitationAccept(invitation_token=raw_token),
        request_with_id,
        "Bearer signed-token",
    )
    assert response["user"]["organization_id"] == "org-a"
    assert rpc_calls[0][0] == "accept_organization_invitation"
    assert rpc_calls[0][1]["p_auth_user_id"] == "verified-auth-id"
    assert rpc_calls[0][1]["p_token_digest"] == hashlib.sha256(raw_token.encode("ascii")).hexdigest()


def test_production_registration_stays_disabled_without_invitation_flow(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)

    with pytest.raises(HTTPException) as error:
        main.register(UserRegister(email="new@example.test", password="password"), request())

    assert error.value.status_code == 503


def test_logout_reports_supabase_revocation_failure(monkeypatch):
    from backend.supabase_auth_http import SupabaseAuthError

    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: True)

    def fail_sign_out(_access_token):
        raise SupabaseAuthError("mocked failure")

    monkeypatch.setattr(main, "supabase_session_sign_out", fail_sign_out)
    logout_request = SimpleNamespace(headers={"authorization": "Bearer test-access-token"})

    with pytest.raises(HTTPException) as error:
        main.logout(logout_request, main.CurrentUser(id="auth-user-id", email="owner@example.test"))

    assert error.value.status_code == 503


def test_profile_setup_failure_does_not_return_successful_registration(monkeypatch):
    monkeypatch.setattr(main, "supabase_tokens_enabled", lambda: False)
    monkeypatch.setattr(main, "get_local_user", lambda _email: None)
    monkeypatch.setattr(main, "supabase_auth_sign_up", lambda *_args: {"id": "auth-user-id"})

    class FailingProfileTable:
        def insert(self, _record):
            return self

        def execute(self):
            raise RuntimeError("mocked profile insert error")

    monkeypatch.setattr(main, "supabase", SimpleNamespace(table=lambda _name: FailingProfileTable()))
    monkeypatch.setattr(
        main,
        "add_local_user",
        lambda **_kwargs: pytest.fail("Do not create a second local identity after Auth signup."),
    )

    with pytest.raises(HTTPException) as error:
        main.register(UserRegister(email="new@example.test", password="password"), request())

    assert error.value.status_code == 503
