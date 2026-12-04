"""
Domain models for ScrapeScout multi-platform capability evaluation,
manual fallback ingestion, and business-outcome performance tracking.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from src.extraction_schema import ExtractedProject


class CapabilitySupport(str, Enum):
    """How a specific platform capability may be executed."""

    OFFICIAL_API = "official_api"
    AUTHORIZED_PROVIDER = "authorized_provider"
    MANUAL_ONLY = "manual_only"
    UNSUPPORTED = "unsupported"


class IntegrationStatus(str, Enum):
    """Current implementation status of a platform integration."""

    CONNECTED = "connected"
    MANUAL_FALLBACK = "manual_fallback"
    PLANNED = "planned"
    DISABLED = "disabled"


CAPABILITY_NAMES = (
    "discover_opportunities",
    "retrieve_client_info",
    "send_messages",
    "read_replies",
    "submit_proposals",
    "send_follow_ups",
)


@dataclass(frozen=True)
class PlatformCapabilities:
    """
    Independent evaluation of the 6 capabilities defined in README/plan.md §6.1.
    """

    discover_opportunities: CapabilitySupport = CapabilitySupport.MANUAL_ONLY
    retrieve_client_info: CapabilitySupport = CapabilitySupport.MANUAL_ONLY
    send_messages: CapabilitySupport = CapabilitySupport.MANUAL_ONLY
    read_replies: CapabilitySupport = CapabilitySupport.MANUAL_ONLY
    submit_proposals: CapabilitySupport = CapabilitySupport.MANUAL_ONLY
    send_follow_ups: CapabilitySupport = CapabilitySupport.MANUAL_ONLY

    def get(self, capability_name: str) -> CapabilitySupport:
        if capability_name not in CAPABILITY_NAMES:
            raise ValueError(
                f"Unknown capability '{capability_name}'. "
                f"Expected one of: {', '.join(CAPABILITY_NAMES)}."
            )
        return getattr(self, capability_name)

    def is_automated(self, capability_name: str) -> bool:
        support = self.get(capability_name)
        return support in (
            CapabilitySupport.OFFICIAL_API,
            CapabilitySupport.AUTHORIZED_PROVIDER,
        )

    def requires_manual_fallback(self, capability_name: str) -> bool:
        return self.get(capability_name) == CapabilitySupport.MANUAL_ONLY

    def automated_capabilities(self) -> list[str]:
        return [name for name in CAPABILITY_NAMES if self.is_automated(name)]

    def manual_fallback_capabilities(self) -> list[str]:
        return [
            name for name in CAPABILITY_NAMES if self.requires_manual_fallback(name)
        ]

    def to_dict(self) -> dict[str, str]:
        return {name: self.get(name).value for name in CAPABILITY_NAMES}


@dataclass(frozen=True)
class PlatformCompliancePolicy:
    """Mandatory compliance boundaries for a freelance platform."""

    allows_automated_discovery: bool = False
    respects_robots_txt: bool = True
    requires_official_api_for_outreach: bool = True
    prohibits_auth_bypass: bool = True
    prohibits_captcha_bypass: bool = True
    rate_limit_seconds: float = 1.0
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allows_automated_discovery": self.allows_automated_discovery,
            "respects_robots_txt": self.respects_robots_txt,
            "requires_official_api_for_outreach": self.requires_official_api_for_outreach,
            "prohibits_auth_bypass": self.prohibits_auth_bypass,
            "prohibits_captcha_bypass": self.prohibits_captcha_bypass,
            "rate_limit_seconds": self.rate_limit_seconds,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class PlatformProfile:
    """Metadata, capabilities, and compliance policy for one freelance platform."""

    platform_key: str
    display_name: str
    base_url: str
    integration_status: IntegrationStatus
    capabilities: PlatformCapabilities
    compliance: PlatformCompliancePolicy
    allowed_hosts: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform_key": self.platform_key,
            "display_name": self.display_name,
            "base_url": self.base_url,
            "integration_status": self.integration_status.value,
            "capabilities": self.capabilities.to_dict(),
            "automated_capabilities": self.capabilities.automated_capabilities(),
            "manual_fallback_capabilities": (
                self.capabilities.manual_fallback_capabilities()
            ),
            "compliance": self.compliance.to_dict(),
            "allowed_hosts": list(self.allowed_hosts),
        }


@dataclass
class PlatformPerformanceMetrics:
    """
    Business-outcome metrics for dynamic platform evaluation (plan.md §6.1).

    Pages fetched alone are intentionally excluded from business value scoring.
    """

    platform_key: str
    opportunities_discovered: int = 0
    qualified_opportunities: int = 0
    client_replies: int = 0
    proposals_submitted: int = 0
    successful_negotiations: int = 0
    won_deals: int = 0
    successful_runs: int = 0
    failed_runs: int = 0

    @property
    def qualification_rate(self) -> float:
        if self.opportunities_discovered <= 0:
            return 0.0
        return round(
            self.qualified_opportunities / self.opportunities_discovered,
            4,
        )

    @property
    def business_value_score(self) -> float:
        """
        Dynamic business-outcome score weighted toward real BD conversion
        rather than raw fetch volume.
        """
        return round(
            self.qualified_opportunities * 1.0
            + self.client_replies * 3.0
            + self.proposals_submitted * 5.0
            + self.successful_negotiations * 10.0
            + self.won_deals * 25.0,
            2,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform_key": self.platform_key,
            "opportunities_discovered": self.opportunities_discovered,
            "qualified_opportunities": self.qualified_opportunities,
            "client_replies": self.client_replies,
            "proposals_submitted": self.proposals_submitted,
            "successful_negotiations": self.successful_negotiations,
            "won_deals": self.won_deals,
            "successful_runs": self.successful_runs,
            "failed_runs": self.failed_runs,
            "qualification_rate": self.qualification_rate,
            "business_value_score": self.business_value_score,
        }


@dataclass
class DiscoveryResult:
    """Standardized return object for automated or manual platform discovery."""

    platform_key: str
    source_name: str
    mode: Literal["automated", "manual_fallback"]
    projects: list[ExtractedProject] = field(default_factory=list)
    used_manual_fallback: bool = False
    skipped_invalid: int = 0
    skipped_duplicate_in_batch: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform_key": self.platform_key,
            "source_name": self.source_name,
            "mode": self.mode,
            "used_manual_fallback": self.used_manual_fallback,
            "records_found": len(self.projects),
            "skipped_invalid": self.skipped_invalid,
            "skipped_duplicate_in_batch": self.skipped_duplicate_in_batch,
            "warnings": list(self.warnings),
            "projects": [project.to_dict() for project in self.projects],
        }


class ManualOpportunityInput(BaseModel):
    """Schema for compliant manual fallback opportunity ingestion."""

    title: str = Field(min_length=1)
    original_url: str = Field(min_length=1)
    description: Optional[str] = None
    budget: Optional[str] = None
    currency: Optional[str] = None
    pricing_type: Optional[str] = None
    posted_date: Optional[str] = None
    deadline: Optional[str] = None
    technologies: list[str] = Field(default_factory=list)
    project_type: Optional[str] = None
    client_name: Optional[str] = None
    location: Optional[str] = None
    contact_info: Optional[str] = None


class ManualIngestRequest(BaseModel):
    """Batch request for manual fallback ingestion on a platform."""

    opportunities: list[ManualOpportunityInput] = Field(min_length=1)


class OutcomeEventRequest(BaseModel):
    """Record a platform business-outcome event for dynamic evaluation."""

    event_type: Literal[
        "opportunity_discovered",
        "qualified_opportunity",
        "client_reply",
        "proposal_submitted",
        "successful_negotiation",
        "won_deal",
        "run_succeeded",
        "run_failed",
    ]
    count: int = Field(default=1, ge=1, le=10000)
