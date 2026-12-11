"""Stateless Supabase Auth HTTP helpers.

These helpers keep user sessions out of the shared service-role database
client. They return only the fields needed by the API and never log responses.
"""

from __future__ import annotations

import os
from typing import Any, Dict
from urllib.parse import urlparse

import httpx


class SupabaseAuthError(RuntimeError):
    """Raised when Supabase Auth cannot complete a safe operation."""


def _auth_request(method: str, path: str, *, json: dict, access_token: str = "") -> Any:
    project_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    parsed = urlparse(project_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise SupabaseAuthError("Supabase Auth URL is not configured safely.")

    # Auth endpoints use the public API key. Never send the service-role key
    # to the Auth endpoint; it is reserved for the server-side DB client.
    api_key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    if not api_key:
        raise SupabaseAuthError("Supabase Auth API key is not configured.")

    headers = {"apikey": api_key, "Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    try:
        response = httpx.request(
            method,
            f"{project_url}/auth/v1/{path.lstrip('/')}",
            headers=headers,
            json=json,
            timeout=httpx.Timeout(10.0, connect=5.0),
        )
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return None
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        # Exception text can include request details. Do not propagate it.
        raise SupabaseAuthError("Supabase Auth request failed.") from exc


def sign_in_with_password(email: str, password: str) -> Dict[str, Any]:
    document = _auth_request(
        "POST",
        "token?grant_type=password",
        json={"email": email, "password": password},
    )
    if not isinstance(document, dict):
        raise SupabaseAuthError("Supabase Auth returned an invalid sign-in response.")
    user = document.get("user")
    access_token = document.get("access_token")
    if not isinstance(user, dict) or not isinstance(access_token, str) or not access_token:
        raise SupabaseAuthError("Supabase Auth returned an incomplete sign-in response.")
    return {"user": user, "access_token": access_token}


def sign_up(email: str, password: str, full_name: str) -> Dict[str, Any]:
    document = _auth_request(
        "POST",
        "signup",
        json={"email": email, "password": password, "data": {"full_name": full_name}},
    )
    if not isinstance(document, dict) or not isinstance(document.get("user"), dict):
        raise SupabaseAuthError("Supabase Auth returned an invalid sign-up response.")
    return document["user"]


def sign_out(access_token: str) -> None:
    if not access_token:
        raise SupabaseAuthError("An access token is required for Supabase sign-out.")
    _auth_request("POST", "logout", json={}, access_token=access_token)
