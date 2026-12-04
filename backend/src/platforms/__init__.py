"""
Multi-platform discovery architecture for ScrapeScout.

Provides a compliant adapter framework, 6-dimension platform capability
matrix, manual fallback ingestion, and dynamic business-outcome evaluation.
"""

from src.platforms.base import (
    BasePlatformAdapter,
    ManualFallbackAdapter,
    PlatformAccessNotPermittedError,
)
from src.platforms.models import (
    CAPABILITY_NAMES,
    CapabilitySupport,
    DiscoveryResult,
    IntegrationStatus,
    ManualOpportunityInput,
    PlatformCapabilities,
    PlatformCompliancePolicy,
    PlatformPerformanceMetrics,
    PlatformProfile,
)
from src.platforms.registry import (
    PlatformPerformanceTracker,
    PlatformRegistry,
    build_default_platform_registry,
)
from src.platforms.truelancer_adapter import TruelancerAdapter

__all__ = [
    "CAPABILITY_NAMES",
    "BasePlatformAdapter",
    "CapabilitySupport",
    "DiscoveryResult",
    "IntegrationStatus",
    "ManualFallbackAdapter",
    "ManualOpportunityInput",
    "PlatformAccessNotPermittedError",
    "PlatformCapabilities",
    "PlatformCompliancePolicy",
    "PlatformPerformanceMetrics",
    "PlatformPerformanceTracker",
    "PlatformProfile",
    "PlatformRegistry",
    "TruelancerAdapter",
    "build_default_platform_registry",
]
