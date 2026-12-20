import sys
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND_DIR))

import supabase_jwt
from supabase_jwt import JWKSKeyStore, SupabaseTokenError, validate_supabase_access_token
from supabase_jwt import validate_supabase_jwt_configuration


ISSUER = "https://unit.test/auth/v1"
AUDIENCE = "authenticated"


def make_key(kid="key-a"):
    private_key = ec.generate_private_key(ec.SECP256R1())
    jwk = jwt.algorithms.ECAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update({"kid": kid, "alg": "ES256", "use": "sig", "key_ops": ["verify"]})
    return private_key, jwk


def make_token(private_key, kid="key-a", **overrides):
    claims = {
        "sub": "test-user-id",
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": int(time.time()),
        "exp": 4_000_000_000,
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="ES256", headers={"kid": kid})


def store_for(jwk, counter=None):
    def fetch(_url):
        if counter is not None:
            counter.append(1)
        return {"keys": [jwk]}

    return JWKSKeyStore("https://unit.test/jwks", fetcher=fetch, cache_seconds=300)


def test_valid_es256_token():
    private_key, jwk = make_key()
    claims = validate_supabase_access_token(
        make_token(private_key), key_store=store_for(jwk), issuer=ISSUER, audience=AUDIENCE
    )
    assert claims["sub"] == "test-user-id"


def test_jwt_configuration_accepts_https_project_settings(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://unit.test")
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    monkeypatch.delenv("SUPABASE_JWT_ISSUER", raising=False)
    monkeypatch.setenv("SUPABASE_JWT_AUDIENCE", "authenticated")

    validate_supabase_jwt_configuration()


def test_jwt_configuration_allows_loopback_http_only_in_development(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SUPABASE_URL", "http://127.0.0.1:54321")
    monkeypatch.delenv("SUPABASE_JWKS_URL", raising=False)
    monkeypatch.delenv("SUPABASE_JWT_ISSUER", raising=False)

    validate_supabase_jwt_configuration()


@pytest.mark.parametrize("variable,value", [
    ("SUPABASE_JWKS_URL", "http://example.test/jwks"),
    ("SUPABASE_JWT_ISSUER", "http://example.test/auth/v1"),
])
def test_jwt_configuration_rejects_non_loopback_http_even_in_development(monkeypatch, variable, value):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SUPABASE_URL", "https://unit.test")
    monkeypatch.setenv(variable, value)

    with pytest.raises(SupabaseTokenError):
        validate_supabase_jwt_configuration()


@pytest.mark.parametrize("variable,value", [
    ("SUPABASE_JWKS_URL", "http://unit.test/jwks"),
    ("SUPABASE_JWT_ISSUER", "http://unit.test/auth/v1"),
    ("SUPABASE_JWT_AUDIENCE", "   "),
])
def test_jwt_configuration_rejects_unsafe_or_empty_settings(monkeypatch, variable, value):
    monkeypatch.setenv("SUPABASE_URL", "https://unit.test")
    monkeypatch.setenv(variable, value)

    with pytest.raises(SupabaseTokenError):
        validate_supabase_jwt_configuration()


def test_invalid_signature():
    _, jwk = make_key()
    other, _ = make_key("other")
    with pytest.raises(SupabaseTokenError):
        validate_supabase_access_token(
            make_token(other), key_store=store_for(jwk), issuer=ISSUER, audience=AUDIENCE
        )


def test_unsupported_algorithm():
    _, jwk = make_key()
    token = jwt.encode(
        {"sub": "user", "iss": ISSUER, "aud": AUDIENCE, "exp": 4_000_000_000},
        "test-only-hmac-key-that-is-at-least-32-bytes",
        algorithm="HS256",
        headers={"kid": "key-a"},
    )
    with pytest.raises(SupabaseTokenError, match="algorithm"):
        validate_supabase_access_token(token, key_store=store_for(jwk))


def test_malformed_token():
    with pytest.raises(SupabaseTokenError, match="malformed"):
        validate_supabase_access_token("not-a-jwt", key_store=store_for(make_key()[1]))


@pytest.mark.parametrize("claim,value", [("iss", "https://wrong.test"), ("aud", "wrong")])
def test_wrong_issuer_or_audience(claim, value):
    private_key, jwk = make_key()
    with pytest.raises(SupabaseTokenError):
        validate_supabase_access_token(
            make_token(private_key, **{claim: value}), key_store=store_for(jwk),
            issuer=ISSUER, audience=AUDIENCE
        )


def test_expired_token():
    private_key, jwk = make_key()
    with pytest.raises(SupabaseTokenError):
        validate_supabase_access_token(
            make_token(private_key, exp=1), key_store=store_for(jwk), issuer=ISSUER,
            audience=AUDIENCE
        )


def test_invalid_not_before():
    private_key, jwk = make_key()
    with pytest.raises(SupabaseTokenError):
        validate_supabase_access_token(
            make_token(private_key, nbf=4_000_000_000), key_store=store_for(jwk),
            issuer=ISSUER, audience=AUDIENCE
        )


def test_missing_subject():
    private_key, jwk = make_key()
    with pytest.raises(SupabaseTokenError):
        validate_supabase_access_token(
            make_token(private_key, sub=""), key_store=store_for(jwk), issuer=ISSUER,
            audience=AUDIENCE
        )


def test_unknown_key_id_is_checked_against_initial_refresh_then_rejected():
    jwk = make_key()[1]
    calls = []
    store = store_for(jwk, calls)
    with pytest.raises(SupabaseTokenError, match="unknown"):
        store.get_key("unknown")
    assert len(calls) == 1  # no duplicate unknown-key refresh after initial load


def test_jwks_endpoint_failure_fails_closed():
    def fail(_url):
        raise OSError("offline")

    with pytest.raises(SupabaseTokenError, match="Unable to retrieve"):
        JWKSKeyStore("https://unit.test/jwks", fetcher=fail).get_key("key-a")


@pytest.mark.parametrize("document", [None, {}, {"keys": "bad"}, {"keys": [None]}])
def test_malformed_jwks_fails_closed(document):
    store = JWKSKeyStore("https://unit.test/jwks", fetcher=lambda _url: document)
    with pytest.raises(SupabaseTokenError):
        store.get_key("key-a")


def test_cached_key_reuse_avoids_fetch():
    jwk = make_key()[1]
    calls = []
    store = store_for(jwk, calls)
    store.get_key("key-a")
    store.get_key("key-a")
    assert len(calls) == 1


def test_rotation_refreshes_for_new_key_id():
    old_private, old_jwk = make_key("old")
    new_private, new_jwk = make_key("new")
    documents = [{"keys": [old_jwk]}, {"keys": [old_jwk, new_jwk]}]
    calls = []

    def fetch(_url):
        calls.append(1)
        return documents[min(len(calls) - 1, 1)]

    store = JWKSKeyStore("https://unit.test/jwks", fetcher=fetch, cache_seconds=300)
    store.get_key("old")
    claims = validate_supabase_access_token(
        make_token(new_private, kid="new"), key_store=store, issuer=ISSUER,
        audience=AUDIENCE
    )
    assert claims["sub"] == "test-user-id"
    assert len(calls) == 2


def test_expired_cache_refreshes_once_and_extends_expiry(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(supabase_jwt.time, "monotonic", lambda: now[0])
    jwk = make_key()[1]
    calls = []
    store = JWKSKeyStore(
        "https://unit.test/jwks", fetcher=lambda _url: calls.append(1) or {"keys": [jwk]},
        cache_seconds=5,
    )

    store.get_key("key-a")
    now[0] = 106.0
    store.get_key("key-a")

    assert len(calls) == 2
    assert store._expires_at == 111.0


def test_failed_expired_refresh_backs_off_and_recovers(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(supabase_jwt.time, "monotonic", lambda: now[0])
    jwk = make_key()[1]
    calls = []

    def fetch(_url):
        calls.append(now[0])
        if len(calls) == 2:
            raise OSError("temporary network issue")
        return {"keys": [jwk]}

    store = JWKSKeyStore(
        "https://unit.test/jwks", fetcher=fetch, cache_seconds=5,
        failure_backoff_seconds=10,
    )
    store.get_key("key-a")
    now[0] = 106.0
    with pytest.raises(SupabaseTokenError):
        store.get_key("key-a")
    assert len(calls) == 2

    now[0] = 107.0
    with pytest.raises(SupabaseTokenError, match="temporarily unavailable"):
        store.get_key("key-a")
    assert len(calls) == 2

    now[0] = 117.0
    assert store.get_key("key-a").key_id == "key-a"
    assert len(calls) == 3


def test_expired_key_is_never_returned_during_backoff(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(supabase_jwt.time, "monotonic", lambda: now[0])
    jwk = make_key()[1]
    calls = []

    def fetch(_url):
        calls.append(1)
        if len(calls) > 1:
            raise OSError("offline")
        return {"keys": [jwk]}

    store = JWKSKeyStore(
        "https://unit.test/jwks", fetcher=fetch, cache_seconds=1,
        failure_backoff_seconds=20,
    )
    cached_key = store.get_key("key-a")
    now[0] = 102.0
    with pytest.raises(SupabaseTokenError):
        store.get_key("key-a")
    now[0] = 103.0
    with pytest.raises(SupabaseTokenError, match="temporarily unavailable"):
        store.get_key("key-a")
    assert cached_key.key_id == "key-a"
    assert len(calls) == 2


def test_expired_refresh_does_not_fetch_twice_for_missing_kid(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(supabase_jwt.time, "monotonic", lambda: now[0])
    jwk = make_key()[1]
    calls = []
    store = JWKSKeyStore(
        "https://unit.test/jwks",
        fetcher=lambda _url: calls.append(1) or {"keys": [jwk]},
        cache_seconds=1,
    )
    store.get_key("key-a")
    now[0] = 102.0
    with pytest.raises(SupabaseTokenError, match="unknown"):
        store.get_key("not-present")
    assert len(calls) == 2


def test_unknown_kid_refresh_cooldown(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(supabase_jwt.time, "monotonic", lambda: now[0])
    jwk = make_key()[1]
    calls = []
    store = JWKSKeyStore(
        "https://unit.test/jwks",
        fetcher=lambda _url: calls.append(1) or {"keys": [jwk]},
        cache_seconds=300,
        refresh_cooldown_seconds=15,
    )
    with pytest.raises(SupabaseTokenError):
        store.get_key("unknown-1")
    assert len(calls) == 1
    with pytest.raises(SupabaseTokenError):
        store.get_key("unknown-2")
    assert len(calls) == 1
    now[0] = 116.0
    with pytest.raises(SupabaseTokenError):
        store.get_key("unknown-2")
    assert len(calls) == 2


def test_missing_kid_is_rejected_without_jwks_fetch():
    private_key, jwk = make_key()
    token = jwt.encode(
        {"sub": "test-user-id", "iss": ISSUER, "aud": AUDIENCE, "exp": 4_000_000_000},
        private_key,
        algorithm="ES256",
    )
    calls = []
    store = store_for(jwk, calls)
    with pytest.raises(SupabaseTokenError, match="key identifier"):
        validate_supabase_access_token(token, key_store=store, issuer=ISSUER, audience=AUDIENCE)
    assert calls == []


def test_cache_duration_is_capped_and_invalid_value_uses_default():
    jwk = make_key()[1]
    capped = JWKSKeyStore("https://unit.test/jwks", fetcher=lambda _url: {"keys": [jwk]},
                          cache_seconds=10**9)
    invalid = JWKSKeyStore("https://unit.test/jwks", fetcher=lambda _url: {"keys": [jwk]},
                           cache_seconds=0)
    assert capped.cache_seconds == supabase_jwt.MAX_CACHE_SECONDS
    assert invalid.cache_seconds == supabase_jwt.DEFAULT_CACHE_SECONDS
