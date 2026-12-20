"""
Truelancer platform adapter wrapping the existing, verified Truelancer
scraper and pipeline without altering or duplicating its logic.
"""

from typing import Any, Iterable, Optional
import os

from src.classifier import ProjectClassifier
from src.pipeline import run_truelancer_pipeline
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
from src.scraper import scrape_truelancer_pages
from src.scraperapi_provider import ScraperAPIConfigError


DEFAULT_TRUELANCER_START_URL = "https://www.truelancer.com/freelance-jobs"


def build_truelancer_profile() -> PlatformProfile:
    """Return the capability & compliance profile for Truelancer."""
    return PlatformProfile(
        platform_key="truelancer",
        display_name="Truelancer",
        base_url="https://www.truelancer.com",
        integration_status=IntegrationStatus.CONNECTED,
        capabilities=PlatformCapabilities(
            discover_opportunities=CapabilitySupport.AUTHORIZED_PROVIDER,
            retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
            send_messages=CapabilitySupport.MANUAL_ONLY,
            read_replies=CapabilitySupport.MANUAL_ONLY,
            submit_proposals=CapabilitySupport.MANUAL_ONLY,
            send_follow_ups=CapabilitySupport.MANUAL_ONLY,
        ),
        compliance=PlatformCompliancePolicy(
            # The project owner has explicitly authorized bounded public
            # listing retrieval through the existing ScraperAPI integration.
            # Runtime configuration still gates activation, and any access
            # denial/checkpoint stops the run without direct-fetch fallback.
            allows_automated_discovery=True,
            respects_robots_txt=True,
            requires_official_api_for_outreach=True,
            prohibits_auth_bypass=True,
            prohibits_captcha_bypass=True,
            rate_limit_seconds=1.0,
            notes=(
                "Owner-authorized public listing retrieval uses ScraperAPI only. "
                "The server feature flag and provider configuration remain "
                "required. Stop on rate limits, access denials, redirects, or "
                "checkpoints; direct HTTP fallback is disabled. Client "
                "messaging and proposal submission remain manual workflows."
            ),
        ),
        allowed_hosts=(
            "truelancer.com",
            "www.truelancer.com",
            "api.truelancer.com",
        ),
    )


class TruelancerAdapter(BasePlatformAdapter):
    """Adapter bridging the multi-platform interface to the existing Truelancer scraper."""

    def __init__(
        self,
        profile: Optional[PlatformProfile] = None,
        classifier: Optional[ProjectClassifier] = None,
    ):
        super().__init__(
            profile=profile or build_truelancer_profile(),
            classifier=classifier,
        )

    def discover(
        self,
        *,
        start_url: Optional[str] = None,
        max_pages: int = 3,
        min_request_interval: Optional[float] = None,
        manual_records: Optional[Iterable[ManualOpportunityInput | dict[str, Any]]] = None,
        strict: bool = False,
        fetcher=None,
        sleep_fn=None,
        provider: Optional[str] = None,
        scraperapi_key: Optional[str] = None,
        render_js: bool = False,
        country_code: Optional[str] = None,
        **kwargs: Any,
    ) -> DiscoveryResult:
        """
        Execute automated Truelancer discovery via scrape_truelancer_pages(),
        or fall back to manual ingestion when manual_records are provided.
        """
        if manual_records is not None:
            return self.ingest_manual(manual_records)

        # An injected fetcher is a test/local fixture seam. The production
        # adapter requires ScraperAPI and never retries through direct HTTP.
        if fetcher is None:
            if os.getenv("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "false").strip().lower() != "true":
                raise ScraperAPIConfigError("Truelancer automated discovery is disabled by server configuration.")
            selected_provider = (provider or os.getenv("SCRAPING_PROVIDER", "")).strip().lower()
            if selected_provider not in {"scraperapi", "scraper_api", "scraper-api"}:
                raise ScraperAPIConfigError("Truelancer discovery requires SCRAPING_PROVIDER=scraperapi.")
            if not scraperapi_key and not os.getenv("SCRAPER_API_KEY"):
                raise ScraperAPIConfigError("The configured Truelancer discovery provider is unavailable.")
            if not self.profile.compliance.allows_automated_discovery:
                raise ScraperAPIConfigError(
                    "Truelancer automated discovery is not enabled in the platform policy."
                )
            provider = "scraperapi"

        resolved_url = (start_url or DEFAULT_TRUELANCER_START_URL).strip()
        resolved_interval = (
            min_request_interval
            if min_request_interval is not None
            else self.profile.compliance.rate_limit_seconds
        )

        parser_metrics: dict[str, int] = {}
        projects = scrape_truelancer_pages(
            start_url=resolved_url,
            max_pages=max_pages,
            min_request_interval=resolved_interval,
            fetcher=fetcher,
            sleep_fn=sleep_fn,
            provider=provider,
            scraperapi_key=scraperapi_key,
            render_js=render_js,
            country_code=country_code,
            metrics=parser_metrics,
        )

        return DiscoveryResult(
            platform_key=self.platform_key,
            source_name=self.display_name,
            mode="automated",
            projects=projects,
            used_manual_fallback=False,
            skipped_invalid=parser_metrics.get("skipped_invalid_record", 0),
            skipped_duplicate_in_batch=parser_metrics.get("skipped_duplicate_in_batch", 0),
            records_examined=parser_metrics.get("records_examined", 0),
            skipped_invalid_record=parser_metrics.get("skipped_invalid_record", 0),
            skipped_missing_url=parser_metrics.get("skipped_missing_url", 0),
            skipped_invalid_url=parser_metrics.get("skipped_invalid_url", 0),
        )

    def run_pipeline(
        self,
        *,
        source_id: str,
        start_url: Optional[str] = None,
        max_pages: int = 3,
        min_request_interval: Optional[float] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Delegate directly to the existing run_truelancer_pipeline()."""
        resolved_url = (start_url or DEFAULT_TRUELANCER_START_URL).strip()
        resolved_interval = (
            min_request_interval
            if min_request_interval is not None
            else self.profile.compliance.rate_limit_seconds
        )
        return run_truelancer_pipeline(
            source_id=source_id,
            start_url=resolved_url,
            max_pages=max_pages,
            min_request_interval=resolved_interval,
            **kwargs,
        )
