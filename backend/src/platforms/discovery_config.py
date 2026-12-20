"""Single source of truth for bounded Truelancer discovery readiness."""

from __future__ import annotations

import os
import threading
from typing import Any


MAX_DISCOVERY_PAGES = 3
TRUELANCER_PROVIDER_NAMES = frozenset({"scraperapi", "scraper_api", "scraper-api"})

# Route and natural-language agent runs share this process lock so one user
# action cannot overlap another and duplicate a provider request burst.
AUTOMATED_DISCOVERY_LOCK = threading.Lock()


def configured_max_discovery_pages() -> int:
    """Read a server-side page cap; malformed values fail closed to one page."""
    raw = os.getenv("TRUELANCER_DISCOVERY_MAX_PAGES")
    if raw is None or not raw.strip():
        return MAX_DISCOVERY_PAGES
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 1
    return min(MAX_DISCOVERY_PAGES, max(1, value))


def truelancer_discovery_readiness(
    *, platform_key: str, policy_allows: bool = True,
) -> dict[str, Any]:
    """Return a sanitized, consistent capability view; never includes secrets."""
    base = {
        "automated_discovery_available": False,
        "automated_discovery_max_pages": 0,
        "automated_discovery_requires_admin": platform_key == "truelancer",
        "automated_discovery_persistence_configured": False,
    }
    if platform_key != "truelancer":
        return {**base, "automated_discovery_reason": "Automated discovery is not enabled for this platform."}
    if not policy_allows:
        return {**base, "automated_discovery_reason": "Automated discovery is not enabled in the platform policy."}
    provider = os.getenv("SCRAPING_PROVIDER", "").strip().lower()
    if provider not in TRUELANCER_PROVIDER_NAMES:
        return {**base, "automated_discovery_reason": "Configure the approved ScraperAPI provider on the backend."}
    if not os.getenv("SCRAPER_API_KEY", "").strip():
        return {**base, "automated_discovery_reason": "The approved discovery provider is not configured on the backend."}
    environment = os.getenv("ENVIRONMENT", "development").strip().lower()
    persistence_mode = os.getenv("PERSISTENCE_MODE", "").strip().lower()
    persistence_configured = bool(
        os.getenv("SUPABASE_URL", "").strip()
        and os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        and (environment not in {"development", "dev"} or persistence_mode == "supabase")
    )
    if not persistence_configured:
        return {**base, "automated_discovery_reason": "Organization-private Supabase persistence is not configured on the backend."}
    if os.getenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "false").strip().lower() != "true":
        return {**base, "automated_discovery_reason": "Truelancer discovery is turned off in server configuration."}
    return {
        **base,
        "automated_discovery_available": True,
        "automated_discovery_max_pages": configured_max_discovery_pages(),
        "automated_discovery_persistence_configured": True,
        "automated_discovery_reason": None,
    }
