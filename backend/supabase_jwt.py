"""Validation for Supabase Auth ES256 access tokens."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

import jwt
import requests


ALGORITHM = "ES256"
DEFAULT_AUDIENCE = "authenticated"
JWKS_TIMEOUT_SECONDS = 5.0
DEFAULT_CACHE_SECONDS = 300
MAX_CACHE_SECONDS = 3600
DEFAULT_FAILURE_BACKOFF_SECONDS = 10
MAX_FAILURE_BACKOFF_SECONDS = 300
UNKNOWN_KID_REFRESH_COOLDOWN_SECONDS = 15


class SupabaseTokenError(ValueError):
    """Raised when a Supabase token cannot be safely verified."""


def _positive_int_setting(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _bounded_seconds(value: Any, default: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if parsed <= 0:
        return default
    return min(parsed, maximum)


def _is_allowed_loopback_http_url(url: Any) -> bool:
    """Permit local Supabase HTTP endpoints only in explicit dev/test modes."""
    if os.getenv("ENVIRONMENT", "").strip().lower() not in {"development", "dev", "test"}:
        return False
    try:
        parsed = urlparse(str(url))
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
    except (TypeError, ValueError):
        return False


def get_jwks_url() -> str:
    explicit = os.getenv("SUPABASE_JWKS_URL")
    if explicit:
        parsed = urlparse(explicit)
        if (parsed.scheme != "https" and not _is_allowed_loopback_http_url(explicit)) or not parsed.netloc:
            raise SupabaseTokenError("Supabase JWKS URL must use HTTPS.")
        return explicit

    project_url = os.getenv("SUPABASE_URL")
    if not project_url:
        raise SupabaseTokenError("Supabase URL is not configured.")
    parsed = urlparse(project_url)
    if (parsed.scheme != "https" and not _is_allowed_loopback_http_url(project_url)) or not parsed.netloc:
        raise SupabaseTokenError("Supabase URL must use HTTPS.")
    return project_url.rstrip("/") + "/auth/v1/.well-known/jwks.json"


def get_issuer() -> str:
    explicit = os.getenv("SUPABASE_JWT_ISSUER")
    if explicit:
        return explicit.rstrip("/")
    project_url = os.getenv("SUPABASE_URL")
    if not project_url:
        raise SupabaseTokenError("Supabase URL is not configured.")
    return project_url.rstrip("/") + "/auth/v1"


def get_audience() -> str:
    return os.getenv("SUPABASE_JWT_AUDIENCE", DEFAULT_AUDIENCE).strip()


def validate_supabase_jwt_configuration() -> None:
    """Fail startup on unsafe or incomplete JWT validation configuration."""
    jwks = urlparse(get_jwks_url())
    issuer = urlparse(get_issuer())
    audience = get_audience()
    jwks_url = get_jwks_url()
    issuer_url = get_issuer()
    if (jwks.scheme != "https" and not _is_allowed_loopback_http_url(jwks_url)) or not jwks.netloc:
        raise SupabaseTokenError("Supabase JWKS URL must use HTTPS.")
    if ((issuer.scheme != "https" and not _is_allowed_loopback_http_url(issuer_url))
            or not issuer.netloc or issuer.query or issuer.fragment):
        raise SupabaseTokenError("Supabase JWT issuer must be a valid HTTPS URL.")
    if not audience:
        raise SupabaseTokenError("Supabase JWT audience is not configured.")


class JWKSKeyStore:
    """Small thread-safe JWKS cache with rate-limited unknown-kid refreshes."""

    def __init__(
        self,
        jwks_url: str,
        fetcher: Optional[Callable[[str], Any]] = None,
        cache_seconds: Optional[int] = None,
        refresh_cooldown_seconds: int = UNKNOWN_KID_REFRESH_COOLDOWN_SECONDS,
        failure_backoff_seconds: Optional[int] = None,
    ) -> None:
        self.jwks_url = jwks_url
        self.fetcher = fetcher or self._fetch
        configured_cache = (
            cache_seconds
            if cache_seconds is not None
            else _positive_int_setting("SUPABASE_JWKS_CACHE_SECONDS", DEFAULT_CACHE_SECONDS)
        )
        self.cache_seconds = _bounded_seconds(
            configured_cache, DEFAULT_CACHE_SECONDS, MAX_CACHE_SECONDS
        )
        configured_backoff = (
            failure_backoff_seconds
            if failure_backoff_seconds is not None
            else _positive_int_setting(
                "SUPABASE_JWKS_FAILURE_BACKOFF_SECONDS",
                DEFAULT_FAILURE_BACKOFF_SECONDS,
            )
        )
        self.failure_backoff_seconds = _bounded_seconds(
            configured_backoff, DEFAULT_FAILURE_BACKOFF_SECONDS,
            MAX_FAILURE_BACKOFF_SECONDS
        )
        self.refresh_cooldown_seconds = max(1, int(refresh_cooldown_seconds))
        self._keys: Dict[str, jwt.PyJWK] = {}
        self._expires_at = 0.0
        self._last_unknown_refresh = float("-inf")
        self._failure_until = 0.0
        self._lock = threading.RLock()

    @staticmethod
    def _fetch(url: str) -> Any:
        response = requests.get(url, timeout=JWKS_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _parse(document: Any) -> Dict[str, jwt.PyJWK]:
        if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
            raise SupabaseTokenError("Supabase JWKS response is malformed.")
        parsed: Dict[str, jwt.PyJWK] = {}
        for item in document["keys"]:
            if not isinstance(item, dict):
                raise SupabaseTokenError("Supabase JWKS contains a malformed key.")
            kid = item.get("kid")
            if not isinstance(kid, str) or not kid:
                continue
            # Ignore unrelated key types, but never accept a key that claims a
            # different algorithm or is not a P-256 verification key.
            if item.get("kty") != "EC" or item.get("crv") != "P-256":
                continue
            if item.get("alg") != ALGORITHM or item.get("use", "sig") != "sig":
                continue
            key_ops = item.get("key_ops", ["verify"])
            if not isinstance(key_ops, list) or "verify" not in key_ops:
                continue
            try:
                key = jwt.PyJWK.from_dict(item, algorithm=ALGORITHM)
            except (jwt.PyJWTError, TypeError, ValueError) as exc:
                raise SupabaseTokenError("Supabase JWKS contains an invalid signing key.") from exc
            parsed[kid] = key
        if not parsed:
            raise SupabaseTokenError("Supabase JWKS contains no usable ES256 keys.")
        return parsed

    def _refresh(self) -> None:
        now = time.monotonic()
        if now < self._failure_until:
            raise SupabaseTokenError("Supabase signing-key refresh is temporarily unavailable.")
        try:
            document = self.fetcher(self.jwks_url)
            parsed = self._parse(document)
        except Exception as exc:
            self._failure_until = time.monotonic() + self.failure_backoff_seconds
            if isinstance(exc, SupabaseTokenError):
                raise
            raise SupabaseTokenError("Unable to retrieve Supabase signing keys.") from exc
        self._keys = parsed
        self._expires_at = time.monotonic() + self.cache_seconds
        self._failure_until = 0.0

    def get_key(self, kid: str) -> jwt.PyJWK:
        if not isinstance(kid, str) or not kid:
            raise SupabaseTokenError("Token has no valid key identifier.")
        with self._lock:
            now = time.monotonic()
            refreshed = now >= self._expires_at
            if refreshed:
                self._refresh()
            key = self._keys.get(kid)
            if key is not None:
                return key

            # An expired-cache refresh already checked the latest JWKS. Do not
            # fetch it a second time in the same validation attempt.
            if refreshed:
                self._last_unknown_refresh = now
                raise SupabaseTokenError("Token signing key is unknown.")

            # Refresh once for a new key ID to support rotation. A short
            # cooldown bounds requests when clients repeatedly submit unknown IDs.
            if now - self._last_unknown_refresh >= self.refresh_cooldown_seconds:
                self._last_unknown_refresh = now
                self._refresh()
                key = self._keys.get(kid)
            if key is None:
                raise SupabaseTokenError("Token signing key is unknown.")
            return key


_default_store: Optional[JWKSKeyStore] = None
_default_store_url: Optional[str] = None
_default_store_lock = threading.Lock()


def _store_for_config() -> JWKSKeyStore:
    global _default_store, _default_store_url
    url = get_jwks_url()
    with _default_store_lock:
        if _default_store is None or _default_store_url != url:
            _default_store = JWKSKeyStore(url)
            _default_store_url = url
        return _default_store


def validate_supabase_access_token(
    token: str,
    *,
    key_store: Optional[JWKSKeyStore] = None,
    issuer: Optional[str] = None,
    audience: Optional[str] = None,
) -> dict:
    """Verify a Supabase Auth JWT; never log the token or claims."""
    if not isinstance(token, str) or not token or len(token) > 16_384:
        raise SupabaseTokenError("Token is malformed.")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise SupabaseTokenError("Token is malformed.") from exc
    if header.get("alg") != ALGORITHM:
        raise SupabaseTokenError("Token algorithm is not allowed.")
    kid = header.get("kid")
    store = key_store or _store_for_config()
    key = store.get_key(kid)
    expected_issuer = issuer or get_issuer()
    expected_audience = audience or get_audience()
    try:
        claims = jwt.decode(
            token,
            key.key,
            algorithms=[ALGORITHM],
            issuer=expected_issuer,
            audience=expected_audience,
            options={"require": ["exp", "sub", "iss", "aud"], "verify_nbf": True},
        )
    except jwt.PyJWTError as exc:
        raise SupabaseTokenError("Token validation failed.") from exc
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise SupabaseTokenError("Token subject is invalid.")
    return claims
