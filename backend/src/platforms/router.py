"""
Self-contained FastAPI router for Multi-Platform Capabilities, Dynamic
Performance Evaluation, and Compliant Manual Fallback Ingestion.

Note for Member 1 (Coordinator):
This router is intentionally self-contained inside Member 3's scope and is
not wired into backend/main.py yet. To integrate, mount with:
    from src.platforms.router import router as platforms_router
    app.include_router(platforms_router)
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status

try:
    from backend.auth import CurrentUser, require_authenticated
except ImportError:
    from auth import CurrentUser, require_authenticated

from src.platforms.models import (
    CAPABILITY_NAMES,
    ManualIngestRequest,
    OutcomeEventRequest,
)
from src.platforms.registry import (
    PlatformRegistry,
    build_default_platform_registry,
)


_default_registry: PlatformRegistry = build_default_platform_registry()


def get_platform_registry() -> PlatformRegistry:
    """Dependency provider for the platform registry (overridable in tests)."""
    return _default_registry


router = APIRouter(prefix="/platforms", tags=["platforms"])


@router.get("/capabilities")
def list_platform_capabilities(
    capability: str | None = Query(
        default=None,
        description="Optional filter for a specific capability name.",
    ),
    automated_only: bool = Query(
        default=False,
        description="When true, return only platforms automating the capability.",
    ),
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """Return the 6-capability matrix and compliance profile for all platforms."""
    if capability is not None:
        if capability not in CAPABILITY_NAMES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Unknown capability '{capability}'. "
                    f"Supported values: {', '.join(CAPABILITY_NAMES)}."
                ),
            )
        profiles = registry.platforms_supporting(
            capability,
            automated_only=automated_only,
        )
    else:
        profiles = registry.list_profiles()

    return {
        "capabilities_evaluated": list(CAPABILITY_NAMES),
        "total_platforms": len(profiles),
        "platforms": [profile.to_dict() for profile in profiles],
    }


@router.get("/{platform_key}/capabilities")
def get_platform_capability_profile(
    platform_key: str,
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """Return the capability matrix and compliance policy for a single platform."""
    adapter = registry.get(platform_key)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Platform '{platform_key}' is not registered.",
        )
    return adapter.profile.to_dict()


@router.get("/performance")
def get_platform_performance_ranking(
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """Return dynamic platform rankings based on measured business outcomes."""
    return {
        "ranking_basis": "dynamic_business_outcomes",
        "platforms": registry.get_dynamic_ranking(),
    }


@router.post("/{platform_key}/outcomes")
def record_platform_outcome(
    platform_key: str,
    payload: OutcomeEventRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """Record a platform business-outcome event for dynamic evaluation."""
    adapter = registry.get(platform_key)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Platform '{platform_key}' is not registered.",
        )

    metrics = registry.performance.record_outcome(
        platform_key=adapter.platform_key,
        event_type=payload.event_type,
        count=payload.count,
    )
    return metrics.to_dict()


@router.post("/{platform_key}/manual-ingest")
def manual_ingest_platform_opportunities(
    platform_key: str,
    payload: ManualIngestRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """
    Ingest manually captured freelance opportunities through the platform's
    compliant manual fallback workflow (clean, normalize, classify, validate).
    """
    adapter = registry.get(platform_key)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Platform '{platform_key}' is not registered.",
        )

    result = adapter.ingest_manual(payload.opportunities)
    if result.projects:
        registry.performance.record_outcome(
            platform_key=adapter.platform_key,
            event_type="opportunity_discovered",
            count=len(result.projects),
        )
    return result.to_dict()
