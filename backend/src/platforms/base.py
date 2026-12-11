"""
Base platform adapter and compliant manual fallback implementation.

Rules enforced here:
- Automated discovery only runs when both the platform's capability matrix
  and compliance policy allow it.
- Never bypasses login walls, CAPTCHAs, anti-bot controls, or rate limits.
- When automated discovery is unavailable or unpermitted, provides a
  standardized manual fallback workflow that cleans, normalizes, classifies
  (with the existing Python keyword classifier), validates, and deduplicates
  manually captured freelance opportunities.
"""

from abc import ABC, abstractmethod
from typing import Any, Iterable, Optional

from src.classifier import ProjectClassifier
from src.extraction_schema import ExtractedProject
from src.normalization import (
    canonicalize_generic_url,
    normalize_technologies,
    parse_budget,
)
from src.platforms.models import (
    CapabilitySupport,
    DiscoveryResult,
    ManualOpportunityInput,
    PlatformProfile,
)
from src.project_validator import validate_project
from src.scraper import clean_text, infer_project_type


class PlatformAccessNotPermittedError(Exception):
    """Raised when automated access is attempted on a restricted/manual platform."""


class BasePlatformAdapter(ABC):
    """Abstract interface for all ScrapeScout freelance platform adapters."""

    def __init__(
        self,
        profile: PlatformProfile,
        classifier: Optional[ProjectClassifier] = None,
    ):
        self.profile = profile
        self._classifier = classifier or ProjectClassifier()

    @property
    def platform_key(self) -> str:
        return self.profile.platform_key

    @property
    def display_name(self) -> str:
        return self.profile.display_name

    def supports_automated_discovery(self) -> bool:
        """Return True only if automated discovery is permitted and supported."""
        return (
            self.profile.compliance.allows_automated_discovery
            and self.profile.capabilities.discover_opportunities
            in (
                CapabilitySupport.OFFICIAL_API,
                CapabilitySupport.AUTHORIZED_PROVIDER,
            )
        )

    def supports_capability(
        self,
        capability_name: str,
        automated_only: bool = False,
    ) -> bool:
        support = self.profile.capabilities.get(capability_name)
        if automated_only:
            return support in (
                CapabilitySupport.OFFICIAL_API,
                CapabilitySupport.AUTHORIZED_PROVIDER,
            )
        return support != CapabilitySupport.UNSUPPORTED

    @abstractmethod
    def discover(
        self,
        *,
        start_url: Optional[str] = None,
        max_pages: int = 3,
        min_request_interval: Optional[float] = None,
        manual_records: Optional[Iterable[ManualOpportunityInput | dict[str, Any]]] = None,
        strict: bool = False,
        **kwargs: Any,
    ) -> DiscoveryResult:
        """Discover opportunities via permitted automation or manual fallback."""

    def ingest_manual(
        self,
        records: Iterable[ManualOpportunityInput | dict[str, Any]],
    ) -> DiscoveryResult:
        """
        Standardized manual fallback workflow for any registered platform.

        Cleans text, normalizes technologies & budget/currency (without
        rejecting undisclosed budgets), classifies using the existing Python
        keyword classifier, validates required fields, and removes duplicate
        URLs within the batch.
        """
        projects: list[ExtractedProject] = []
        seen_urls: set[str] = set()
        skipped_invalid = 0
        skipped_duplicate = 0
        warnings: list[str] = []

        for index, raw_item in enumerate(records):
            if isinstance(raw_item, ManualOpportunityInput):
                data = raw_item.model_dump()
            elif isinstance(raw_item, dict):
                data = dict(raw_item)
            else:
                skipped_invalid += 1
                warnings.append(f"Record #{index} skipped: unsupported record type.")
                continue

            title = clean_text(data.get("title"))
            description = clean_text(data.get("description"))
            raw_url = data.get("original_url")
            original_url = raw_url.strip() if isinstance(raw_url, str) and raw_url.strip() else None

            if not title or not original_url:
                skipped_invalid += 1
                warnings.append(
                    f"Record #{index} skipped: title and original_url are required."
                )
                continue

            canonical_url = canonicalize_generic_url(original_url)
            if canonical_url is None:
                skipped_invalid += 1
                warnings.append(
                    f"Record #{index} skipped: invalid HTTP/HTTPS original_url."
                )
                continue

            if canonical_url in seen_urls:
                skipped_duplicate += 1
                continue

            technologies = normalize_technologies(data.get("technologies") or [])

            parsed_budget = parse_budget(
                budget=data.get("budget"),
                currency=data.get("currency"),
                pricing_type=data.get("pricing_type"),
            )

            budget_str = parsed_budget.raw if not parsed_budget.is_undisclosed else None
            currency = parsed_budget.currency
            pricing_type = parsed_budget.pricing_type

            project_type = clean_text(data.get("project_type")) or infer_project_type(
                title=title,
                description=description,
                technologies=technologies,
            )

            category, confidence_score, is_relevant = self._classifier.classify(
                title=title,
                description=description,
                technologies=technologies,
            )

            posted_date = clean_text(data.get("posted_date"))
            deadline = clean_text(data.get("deadline"))

            project = ExtractedProject(
                title=title,
                description=description,
                budget=budget_str,
                currency=currency,
                posted_date=posted_date,
                deadline=deadline,
                technologies=technologies,
                project_type=project_type,
                source_name=self.display_name,
                original_url=original_url,
                pricing_type=pricing_type,
                client_name=clean_text(data.get("client_name")),
                location=clean_text(data.get("location")),
                contact_info=clean_text(data.get("contact_info")),
                category=category,
                confidence_score=confidence_score,
                is_relevant=is_relevant,
            )

            validation_errors = validate_project(project)
            if validation_errors:
                skipped_invalid += 1
                warnings.append(
                    f"Record #{index} ('{title}') failed validation: "
                    + "; ".join(validation_errors)
                )
                continue

            seen_urls.add(canonical_url)
            projects.append(project)

        return DiscoveryResult(
            platform_key=self.platform_key,
            source_name=self.display_name,
            mode="manual_fallback",
            projects=projects,
            used_manual_fallback=True,
            skipped_invalid=skipped_invalid,
            skipped_duplicate_in_batch=skipped_duplicate,
            warnings=warnings,
        )


class ManualFallbackAdapter(BasePlatformAdapter):
    """
    Compliant adapter for platforms where automated scraping is either not
    yet implemented or not permitted by platform terms/access controls.
    """

    def discover(
        self,
        *,
        start_url: Optional[str] = None,
        max_pages: int = 3,
        min_request_interval: Optional[float] = None,
        manual_records: Optional[Iterable[ManualOpportunityInput | dict[str, Any]]] = None,
        strict: bool = False,
        **kwargs: Any,
    ) -> DiscoveryResult:
        if manual_records is not None:
            return self.ingest_manual(manual_records)

        message = (
            f"Automated discovery is not permitted or not yet connected for "
            f"{self.display_name} ({self.profile.integration_status.value}). "
            f"Use the manual fallback ingestion workflow."
        )

        if strict:
            raise PlatformAccessNotPermittedError(message)

        return DiscoveryResult(
            platform_key=self.platform_key,
            source_name=self.display_name,
            mode="manual_fallback",
            projects=[],
            used_manual_fallback=True,
            warnings=[message],
        )
