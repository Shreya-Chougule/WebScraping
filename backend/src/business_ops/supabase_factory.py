"""Fail-closed factory for the server-side Supabase service client.

The returned client uses only server configuration. It is never exported to
the frontend and construction never falls back to a fake or in-memory store.
Tests should inject a fake client into repository constructors instead.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse
from typing import Any

from backend.auth import get_auth_mode, get_environment
from backend.supabase_client import create_client


class SupabasePersistenceConfigurationError(RuntimeError):
    """Required server-side Supabase persistence configuration is invalid."""


def create_persistent_supabase_client() -> Any:
    """Create the configured Supabase client or fail without fallback.

    Development must explicitly opt into persistence with
    ``PERSISTENCE_MODE=supabase``. Staging/production must already pass the
    project's strict Supabase-auth configuration checks. No credentials are
    included in exceptions or logs.
    """
    try:
        environment = get_environment()
        auth_mode = get_auth_mode()
    except RuntimeError as exc:
        raise SupabasePersistenceConfigurationError(
            "Application authentication configuration is invalid."
        ) from exc

    persistence_mode = os.getenv("PERSISTENCE_MODE", "").strip().lower()
    if environment == "development" and persistence_mode != "supabase":
        raise SupabasePersistenceConfigurationError(
            "Development Supabase persistence requires explicit PERSISTENCE_MODE=supabase."
        )
    if environment in {"production", "staging"} and auth_mode != "supabase":
        raise SupabasePersistenceConfigurationError(
            "Hosted environments require Supabase authentication for persistence."
        )

    project_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    parsed = urlparse(project_url)
    allowed_scheme = parsed.scheme == "https" or (
        environment in {"development", "test"}
        and parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if (
        not project_url
        or not service_key
        or not allowed_scheme
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise SupabasePersistenceConfigurationError(
            "Valid Supabase URL and server service-role configuration are required."
        )

    try:
        return create_client(project_url, service_key)
    except Exception as exc:
        # Do not re-emit SDK exceptions that may include request configuration.
        raise SupabasePersistenceConfigurationError(
            "Supabase persistence client could not be initialized."
        ) from exc
