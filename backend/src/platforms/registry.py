"""
Platform registry and dynamic business-outcome performance tracker.

Implements the requirements in README/plan.md §6.1:
- Evaluates the 6 shortlisted freelance platforms:
  Upwork, Freelancer.com, PeoplePerHour, Guru, Malt, and Truelancer.
- No permanent hardcoded platform priority: rankings are computed dynamically
  from measured business outcomes (qualified opportunities, client replies,
  proposals submitted, negotiations, won deals) and practical capabilities.
"""

from typing import Optional

from src.platforms.base import BasePlatformAdapter, ManualFallbackAdapter
from src.platforms.models import (
    CapabilitySupport,
    IntegrationStatus,
    PlatformCapabilities,
    PlatformCompliancePolicy,
    PlatformPerformanceMetrics,
    PlatformProfile,
)
from src.platforms.truelancer_adapter import TruelancerAdapter


def _build_planned_manual_profiles() -> list[PlatformProfile]:
    """Build honest capability profiles for the 5 non-Truelancer platforms."""
    return [
        PlatformProfile(
            platform_key="upwork",
            display_name="Upwork",
            base_url="https://www.upwork.com",
            integration_status=IntegrationStatus.MANUAL_FALLBACK,
            capabilities=PlatformCapabilities(
                discover_opportunities=CapabilitySupport.MANUAL_ONLY,
                retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
                send_messages=CapabilitySupport.MANUAL_ONLY,
                read_replies=CapabilitySupport.MANUAL_ONLY,
                submit_proposals=CapabilitySupport.MANUAL_ONLY,
                send_follow_ups=CapabilitySupport.MANUAL_ONLY,
            ),
            compliance=PlatformCompliancePolicy(
                allows_automated_discovery=False,
                respects_robots_txt=True,
                requires_official_api_for_outreach=True,
                prohibits_auth_bypass=True,
                prohibits_captcha_bypass=True,
                rate_limit_seconds=2.0,
                notes=(
                    "Requires official Upwork GraphQL API OAuth credentials for "
                    "automated access; anti-bot and login protections must never "
                    "be bypassed. Manual fallback workflow active."
                ),
            ),
            allowed_hosts=("upwork.com", "www.upwork.com", "api.upwork.com"),
        ),
        PlatformProfile(
            platform_key="freelancer_com",
            display_name="Freelancer.com",
            base_url="https://www.freelancer.com",
            integration_status=IntegrationStatus.MANUAL_FALLBACK,
            capabilities=PlatformCapabilities(
                discover_opportunities=CapabilitySupport.MANUAL_ONLY,
                retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
                send_messages=CapabilitySupport.MANUAL_ONLY,
                read_replies=CapabilitySupport.MANUAL_ONLY,
                submit_proposals=CapabilitySupport.MANUAL_ONLY,
                send_follow_ups=CapabilitySupport.MANUAL_ONLY,
            ),
            compliance=PlatformCompliancePolicy(
                allows_automated_discovery=False,
                respects_robots_txt=True,
                requires_official_api_for_outreach=True,
                prohibits_auth_bypass=True,
                prohibits_captcha_bypass=True,
                rate_limit_seconds=1.5,
                notes=(
                    "Official Freelancer REST API integration planned pending API "
                    "credentials and review. Manual fallback workflow active."
                ),
            ),
            allowed_hosts=(
                "freelancer.com",
                "www.freelancer.com",
                "api.freelancer.com",
            ),
        ),
        PlatformProfile(
            platform_key="peopleperhour",
            display_name="PeoplePerHour",
            base_url="https://www.peopleperhour.com",
            integration_status=IntegrationStatus.MANUAL_FALLBACK,
            capabilities=PlatformCapabilities(
                discover_opportunities=CapabilitySupport.MANUAL_ONLY,
                retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
                send_messages=CapabilitySupport.MANUAL_ONLY,
                read_replies=CapabilitySupport.MANUAL_ONLY,
                submit_proposals=CapabilitySupport.MANUAL_ONLY,
                send_follow_ups=CapabilitySupport.MANUAL_ONLY,
            ),
            compliance=PlatformCompliancePolicy(
                allows_automated_discovery=False,
                respects_robots_txt=True,
                requires_official_api_for_outreach=True,
                prohibits_auth_bypass=True,
                prohibits_captcha_bypass=True,
                rate_limit_seconds=2.0,
                notes=(
                    "No verified official API or permitted automated parser yet. "
                    "Manual fallback workflow active."
                ),
            ),
            allowed_hosts=("peopleperhour.com", "www.peopleperhour.com"),
        ),
        PlatformProfile(
            platform_key="guru",
            display_name="Guru",
            base_url="https://www.guru.com",
            integration_status=IntegrationStatus.MANUAL_FALLBACK,
            capabilities=PlatformCapabilities(
                discover_opportunities=CapabilitySupport.MANUAL_ONLY,
                retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
                send_messages=CapabilitySupport.MANUAL_ONLY,
                read_replies=CapabilitySupport.MANUAL_ONLY,
                submit_proposals=CapabilitySupport.MANUAL_ONLY,
                send_follow_ups=CapabilitySupport.MANUAL_ONLY,
            ),
            compliance=PlatformCompliancePolicy(
                allows_automated_discovery=False,
                respects_robots_txt=True,
                requires_official_api_for_outreach=True,
                prohibits_auth_bypass=True,
                prohibits_captcha_bypass=True,
                rate_limit_seconds=2.0,
                notes=(
                    "No verified official API or permitted automated parser yet. "
                    "Manual fallback workflow active."
                ),
            ),
            allowed_hosts=("guru.com", "www.guru.com"),
        ),
        PlatformProfile(
            platform_key="malt",
            display_name="Malt",
            base_url="https://www.malt.com",
            integration_status=IntegrationStatus.MANUAL_FALLBACK,
            capabilities=PlatformCapabilities(
                discover_opportunities=CapabilitySupport.MANUAL_ONLY,
                retrieve_client_info=CapabilitySupport.MANUAL_ONLY,
                send_messages=CapabilitySupport.MANUAL_ONLY,
                read_replies=CapabilitySupport.MANUAL_ONLY,
                submit_proposals=CapabilitySupport.MANUAL_ONLY,
                send_follow_ups=CapabilitySupport.MANUAL_ONLY,
            ),
            compliance=PlatformCompliancePolicy(
                allows_automated_discovery=False,
                respects_robots_txt=True,
                requires_official_api_for_outreach=True,
                prohibits_auth_bypass=True,
                prohibits_captcha_bypass=True,
                rate_limit_seconds=2.0,
                notes=(
                    "European freelance marketplace; automated access requires "
                    "permitted integration review. Manual fallback workflow active."
                ),
            ),
            allowed_hosts=("malt.com", "www.malt.com", "malt.fr", "www.malt.fr"),
        ),
    ]


class PlatformPerformanceTracker:
    """Tracks business outcomes per platform and ranks platforms dynamically."""

    EVENT_FIELD_MAP = {
        "opportunity_discovered": "opportunities_discovered",
        "qualified_opportunity": "qualified_opportunities",
        "client_reply": "client_replies",
        "proposal_submitted": "proposals_submitted",
        "successful_negotiation": "successful_negotiations",
        "won_deal": "won_deals",
        "run_succeeded": "successful_runs",
        "run_failed": "failed_runs",
    }

    def __init__(self):
        self._metrics: dict[str, PlatformPerformanceMetrics] = {}

    def ensure_platform(self, platform_key: str) -> PlatformPerformanceMetrics:
        key = platform_key.strip().lower()
        if key not in self._metrics:
            self._metrics[key] = PlatformPerformanceMetrics(platform_key=key)
        return self._metrics[key]

    def record_outcome(
        self,
        platform_key: str,
        event_type: str,
        count: int = 1,
    ) -> PlatformPerformanceMetrics:
        if event_type not in self.EVENT_FIELD_MAP:
            raise ValueError(
                f"Unsupported outcome event '{event_type}'. "
                f"Expected one of: {', '.join(self.EVENT_FIELD_MAP)}."
            )
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise ValueError("count must be a positive integer.")

        metrics = self.ensure_platform(platform_key)
        attr = self.EVENT_FIELD_MAP[event_type]
        setattr(metrics, attr, getattr(metrics, attr) + count)
        return metrics

    def get_metrics(self, platform_key: str) -> PlatformPerformanceMetrics:
        return self.ensure_platform(platform_key)

    def rank_platforms(
        self,
        platform_keys: Optional[list[str]] = None,
    ) -> list[PlatformPerformanceMetrics]:
        """
        Rank platforms dynamically by measured business outcomes (never by a
        permanent hardcoded platform priority).
        """
        keys = (
            [k.strip().lower() for k in platform_keys]
            if platform_keys is not None
            else list(self._metrics.keys())
        )
        items = [self.ensure_platform(key) for key in keys]
        items.sort(
            key=lambda m: (
                -m.business_value_score,
                -m.won_deals,
                -m.qualified_opportunities,
                m.platform_key,
            )
        )
        return items


class PlatformRegistry:
    """Central registry of freelance platform adapters and performance tracking."""

    def __init__(
        self,
        performance_tracker: Optional[PlatformPerformanceTracker] = None,
    ):
        self._adapters: dict[str, BasePlatformAdapter] = {}
        self._alias_map: dict[str, str] = {}
        self.performance = performance_tracker or PlatformPerformanceTracker()

    @staticmethod
    def _normalize_key(value: str) -> str:
        return value.strip().lower().replace(" ", "_").replace(".", "_")

    def register(self, adapter: BasePlatformAdapter) -> None:
        key = adapter.platform_key.strip().lower()
        self._adapters[key] = adapter
        self._alias_map[key] = key
        self._alias_map[self._normalize_key(adapter.display_name)] = key
        self._alias_map[adapter.display_name.strip().lower()] = key
        self.performance.ensure_platform(key)

    def get(self, identifier: str) -> Optional[BasePlatformAdapter]:
        if not isinstance(identifier, str) or not identifier.strip():
            return None
        cleaned = identifier.strip().lower()
        key = self._alias_map.get(cleaned) or self._alias_map.get(
            self._normalize_key(cleaned)
        )
        if not key:
            return None
        return self._adapters.get(key)

    def list_adapters(self) -> list[BasePlatformAdapter]:
        return list(self._adapters.values())

    def list_profiles(self) -> list[PlatformProfile]:
        return [adapter.profile for adapter in self._adapters.values()]

    def platforms_supporting(
        self,
        capability_name: str,
        automated_only: bool = False,
    ) -> list[PlatformProfile]:
        return [
            adapter.profile
            for adapter in self._adapters.values()
            if adapter.supports_capability(
                capability_name,
                automated_only=automated_only,
            )
        ]

    def get_dynamic_ranking(self) -> list[dict]:
        """Return dynamic business-outcome rankings enriched with capability summaries."""
        ranked_metrics = self.performance.rank_platforms(list(self._adapters.keys()))
        results = []
        for rank_index, metrics in enumerate(ranked_metrics, start=1):
            adapter = self._adapters[metrics.platform_key]
            results.append(
                {
                    "rank": rank_index,
                    "display_name": adapter.display_name,
                    "integration_status": adapter.profile.integration_status.value,
                    "automated_capabilities": (
                        adapter.profile.capabilities.automated_capabilities()
                    ),
                    **metrics.to_dict(),
                }
            )
        return results


def build_default_platform_registry() -> PlatformRegistry:
    """Create a registry populated with Truelancer and the 5 planned platforms."""
    registry = PlatformRegistry()
    registry.register(TruelancerAdapter())
    for profile in _build_planned_manual_profiles():
        registry.register(ManualFallbackAdapter(profile=profile))
    return registry
