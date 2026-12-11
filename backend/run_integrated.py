"""Explicit launcher for the Supabase-backed ScrapeScout application.

The default listener is loopback-only. LAN binding requires an explicit opt-in,
a private interface address, TLS files and exact HTTPS frontend CORS origins.
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv


def _enabled(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def server_options(environ=None) -> dict:
    values = os.environ if environ is None else environ
    host = str(values.get("SCRAPESCOUT_BIND_HOST", "127.0.0.1")).strip()
    if not host:
        raise ValueError("SCRAPESCOUT_BIND_HOST must be configured.")
    try:
        port = int(values.get("SCRAPESCOUT_BIND_PORT", "8000"))
    except (TypeError, ValueError) as exc:
        raise ValueError("SCRAPESCOUT_BIND_PORT must be an integer.") from exc
    if not 1 <= port <= 65535:
        raise ValueError("SCRAPESCOUT_BIND_PORT must be between 1 and 65535.")

    if host.lower() == "localhost":
        address = ipaddress.ip_address("127.0.0.1")
    else:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("Use localhost or an explicit IP address; hostnames are not accepted.") from exc
    network_access = not address.is_loopback
    result = {"host": host, "port": port}

    raw_origins = str(values.get("FRONTEND_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"))
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    if not origins or "*" in origins:
        raise ValueError("FRONTEND_ORIGINS must contain exact origins; wildcard CORS is prohibited.")
    for origin in origins:
        parsed = urlsplit(origin)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("FRONTEND_ORIGINS must contain exact HTTP(S) origins without paths or credentials.")

    if network_access:
        if not _enabled(values.get("SCRAPESCOUT_ALLOW_LAN")):
            raise ValueError("LAN binding requires SCRAPESCOUT_ALLOW_LAN=true.")
        if not address.is_private or address.is_link_local or address.is_multicast or address.is_unspecified:
            raise ValueError("LAN binding requires a specific private interface IP address.")
        certificate = Path(str(values.get("SCRAPESCOUT_TLS_CERT_FILE", ""))).expanduser()
        private_key = Path(str(values.get("SCRAPESCOUT_TLS_KEY_FILE", ""))).expanduser()
        if not certificate.is_file() or not private_key.is_file():
            raise ValueError("LAN binding requires existing TLS certificate and private-key files.")
        if any(urlsplit(origin).scheme != "https" for origin in origins):
            raise ValueError("LAN access requires HTTPS for every frontend CORS origin.")
        if any(urlsplit(origin).hostname != host for origin in origins):
            raise ValueError("LAN frontend origins must use the configured private interface IP.")
        result.update(ssl_certfile=str(certificate), ssl_keyfile=str(private_key))

    return result


def main() -> None:
    load_dotenv()
    options = server_options()
    import uvicorn

    uvicorn.run("backend.main:app", **options)


if __name__ == "__main__":
    main()
