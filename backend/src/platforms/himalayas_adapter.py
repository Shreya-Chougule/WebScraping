"""Permitted, bounded client for the public Himalayas remote-jobs API.

The API is not a freelancer marketplace: this adapter deliberately requests
Contractor listings and leaves commercial qualification to the existing
organization qualification workflow. It never scrapes the website HTML.
"""

from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlsplit

import requests

from src.platforms.base import BasePlatformAdapter
from src.platforms.models import (
    CapabilitySupport,
    DiscoveryResult,
    IntegrationStatus,
    ManualOpportunityInput,
    PlatformCapabilities,
    PlatformCompliancePolicy,
    PlatformProfile,
)


HIMALAYAS_SEARCH_URL = "https://himalayas.app/jobs/api/search"
HIMALAYAS_HOSTS = frozenset({"himalayas.app", "www.himalayas.app"})
MAX_PAGES = 3
PAGE_SIZE = 20


class HimalayasAPIError(RuntimeError):
    """Sanitized API failure; never includes response bodies or credentials."""


def build_himalayas_profile() -> PlatformProfile:
    return PlatformProfile(
        platform_key="himalayas",
        display_name="Himalayas",
        base_url="https://himalayas.app",
        integration_status=IntegrationStatus.CONNECTED,
        capabilities=PlatformCapabilities(
            discover_opportunities=CapabilitySupport.OFFICIAL_API,
            retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
            send_messages=CapabilitySupport.MANUAL_ONLY,
            read_replies=CapabilitySupport.MANUAL_ONLY,
            submit_proposals=CapabilitySupport.MANUAL_ONLY,
            send_follow_ups=CapabilitySupport.MANUAL_ONLY,
        ),
        compliance=PlatformCompliancePolicy(
            allows_automated_discovery=True,
            respects_robots_txt=True,
            requires_official_api_for_outreach=True,
            prohibits_auth_bypass=True,
            prohibits_captcha_bypass=True,
            rate_limit_seconds=2.0,
            notes=(
                "Uses the published free jobs API, limited to Contractor listings. "
                "Keep Himalayas attribution and applicationLink, honor API limits, "
                "and remove expired jobs. This source is not a freelance-only marketplace."
            ),
        ),
        allowed_hosts=tuple(sorted(HIMALAYAS_HOSTS)),
    )


def _date_only(value: Any) -> Optional[str]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        timestamp = float(value)
        # API dates are Unix seconds. Decline malformed or implausible values.
        if 0 < timestamp < 4_102_444_800:
            try:
                return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()
            except (OverflowError, OSError, ValueError):
                return None
        return None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _approved_job_url(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme != "https"
            or parsed.hostname not in HIMALAYAS_HOSTS
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.fragment
        ):
            return None
        return value.strip()
    except ValueError:
        return None


class HimalayasAdapter(BasePlatformAdapter):
    """Server-side client for the documented, no-key Himalayas jobs API."""

    def __init__(
        self,
        *,
        http_get: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        super().__init__(profile=build_himalayas_profile())
        self._http_get = http_get or requests.get
        self._sleep = sleep_fn or time.sleep
        self._timeout_seconds = min(max(float(timeout_seconds), 1.0), 30.0)

    def discover(
        self,
        *,
        start_url: Optional[str] = None,
        max_pages: int = 1,
        min_request_interval: Optional[float] = None,
        manual_records: Optional[Iterable[ManualOpportunityInput | dict[str, Any]]] = None,
        strict: bool = False,
        query: str = "software developer",
        **kwargs: Any,
    ) -> DiscoveryResult:
        if manual_records is not None:
            return self.ingest_manual(manual_records)
        if not isinstance(query, str) or not query.strip() or len(query) > 120:
            raise ValueError("A bounded search query is required.")
        if not isinstance(max_pages, int) or isinstance(max_pages, bool) or not 1 <= max_pages <= MAX_PAGES:
            raise ValueError(f"max_pages must be between 1 and {MAX_PAGES}.")
        interval = 2.0 if min_request_interval is None else max(2.0, float(min_request_interval))

        raw_records: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            if page > 1:
                self._sleep(interval)
            try:
                response = self._http_get(
                    HIMALAYAS_SEARCH_URL,
                    params={
                        "q": query.strip(),
                        "employment_type": "Contractor",
                        "sort": "recent",
                        "page": page,
                    },
                    headers={"Accept": "application/json", "User-Agent": "ScrapeScout/Task3"},
                    timeout=self._timeout_seconds,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                raise HimalayasAPIError("Himalayas API request failed.") from exc

            status_code = getattr(response, "status_code", None)
            if status_code == 429:
                raise HimalayasAPIError("Himalayas API rate limit reached; wait before retrying.")
            if status_code in (301, 302, 303, 307, 308):
                raise HimalayasAPIError("Himalayas API returned a redirect; it was not followed.")
            if status_code != 200:
                raise HimalayasAPIError(f"Himalayas API returned HTTP {status_code}.")
            try:
                payload = response.json()
            except (ValueError, AttributeError) as exc:
                raise HimalayasAPIError("Himalayas API returned invalid JSON.") from exc
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise HimalayasAPIError("Himalayas API response shape is invalid.")
            raw_records.extend(item for item in payload["jobs"] if isinstance(item, dict))
            if not payload["jobs"]:
                break

        manual_records_out = []
        seen_guid: set[str] = set()
        rejected = 0
        today_utc = datetime.now(timezone.utc).date()
        for item in raw_records:
            # The API filter is not a security or contract guarantee: verify it.
            employment = item.get("employmentType")
            employment_values = employment if isinstance(employment, list) else [employment]
            if not any(isinstance(v, str) and v.casefold() == "contractor" for v in employment_values):
                rejected += 1
                continue
            guid = item.get("guid")
            if isinstance(guid, str) and guid in seen_guid:
                rejected += 1
                continue
            if isinstance(guid, str):
                seen_guid.add(guid)
            expires_on = _date_only(item.get("expiryDate"))
            if expires_on is not None and expires_on < today_utc.isoformat():
                rejected += 1
                continue
            job_url = _approved_job_url(item.get("applicationLink"))
            title = item.get("title")
            if not job_url or not isinstance(title, str) or not title.strip():
                rejected += 1
                continue
            categories = item.get("categories")
            category = ", ".join(v.strip() for v in categories if isinstance(v, str) and v.strip()) if isinstance(categories, list) else None
            manual_records_out.append({
                "title": title,
                "description": item.get("description") if isinstance(item.get("description"), str) else item.get("excerpt"),
                "original_url": job_url,
                "posted_date": _date_only(item.get("pubDate")),
                "deadline": expires_on,
                "location": ", ".join(v for v in item.get("locationRestrictions", []) if isinstance(v, str)) if isinstance(item.get("locationRestrictions"), list) else None,
                "category": category,
                # Himalayas provides compensation as employee salary fields;
                # do not mislabel it as a freelance project budget.
            })

        normalized = self.ingest_manual(manual_records_out)
        return DiscoveryResult(
            platform_key=self.platform_key,
            source_name=self.display_name,
            mode="automated",
            projects=normalized.projects,
            used_manual_fallback=False,
            skipped_invalid=normalized.skipped_invalid + rejected,
            skipped_duplicate_in_batch=normalized.skipped_duplicate_in_batch,
            warnings=normalized.warnings,
        )
