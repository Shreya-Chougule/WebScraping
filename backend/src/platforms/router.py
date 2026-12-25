"""
Self-contained FastAPI router for organization-scoped platform capabilities,
performance evaluation, and compliant manual fallback ingestion.

The platform router and the separately gated organization-project router are
registered in backend/main.py. Only operations admitted by route-security
middleware are reachable in the main application.
"""

import hashlib
import logging
import csv
import io
import os
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

try:
    from backend.auth import CurrentUser, require_authenticated
except ImportError:
    from auth import CurrentUser, require_authenticated

# Use package-relative imports for domain types. The application can load this
# router as either ``src.platforms.router`` or ``backend.src.platforms.router``;
# absolute imports through the other name create duplicate Python class
# identities and cause validated ExtractedProject records to fail persistence
# type checks even though their fields and authorization are correct.
from ..business_ops.context import TrustedBusinessContext
from ..business_ops.router import get_business_operations_runtime
from .opportunity_repository import (
    OpportunityConflictError,
    OpportunityRepositoryError,
    TrustedSupabaseOpportunityRepository,
)
from .models import (
    AutomatedDiscoveryRequest,
    CAPABILITY_NAMES,
    ManualIntakeLinkRequest,
    ManualIngestRequest,
    OpportunityQualificationRequest,
    QualificationEvidenceRequest,
    OutcomeEventRequest,
    QualificationConfigRequest,
)
from .qualification import (
    CRITERIA,
    QualificationConfigurationError,
    evaluate_opportunity,
    validate_qualification_config,
)
from .qualification_semantics import suggest_services_with_provider
from .relevance import evaluate_company_relevance
from .discovery_filters import listing_is_closed_or_expired, matches_discovery_filters
from .discovery_config import (
    AUTOMATED_DISCOVERY_LOCK,
    truelancer_discovery_readiness,
)
from ..truelancer_parser import canonicalize_url as canonicalize_truelancer_listing_url
from .registry import (
    PlatformRegistry,
    build_default_platform_registry,
)
from .repository import PlatformIdempotencyConflict, PlatformRepository, PlatformRepositoryError


_default_registry: PlatformRegistry = build_default_platform_registry()
_platform_client = None
_automated_discovery_lock = AUTOMATED_DISCOVERY_LOCK


class ManualQualificationApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    justification: str = Field(min_length=20, max_length=2000)
    confirmed: bool = Field(strict=True)
    idempotency_key: str = Field(min_length=8, max_length=128)


def configure_platform_client(client) -> None:
    """Provide the configured Supabase client without creating local fallbacks."""
    global _platform_client
    if client is None or not callable(getattr(client, "table", None)):
        raise ValueError("A valid Supabase client is required.")
    _platform_client = client


def _configured_platform_client():
    """Resolve the configured persistent client for production requests."""
    global _platform_client
    if _platform_client is None:
        try:
            from ..business_ops.supabase_factory import create_persistent_supabase_client
            _platform_client = create_persistent_supabase_client()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Platform persistence is unavailable.",
            ) from exc
    return _platform_client


def get_platform_registry() -> PlatformRegistry:
    """Dependency provider for immutable platform capabilities."""
    return _default_registry


def get_qualification_semantic_provider():
    """Optional Gemini helper is separately opt-in and never an authority."""
    if os.getenv("QUALIFICATION_GEMINI_SEMANTICS_ENABLED", "false").strip().lower() != "true":
        return None
    try:
        from ..chat.provider import get_provider
        provider = get_provider()
        return provider if bool(getattr(provider, "is_available", False)) else None
    except Exception:
        return None


def get_platform_repository() -> PlatformRepository:
    """Dependency provider for persistent platform records."""
    try:
        return PlatformRepository(_configured_platform_client())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Platform persistence is unavailable.",
        ) from exc


def get_platform_outcome_repository() -> PlatformRepository | None:
    """Resolve the optional event ledger only after its feature gate is enabled."""
    if os.getenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false").strip().lower() != "true":
        return None
    return get_platform_repository()


def _record_discovery_run_outcome(
    repository: PlatformRepository | None,
    *,
    current_user: CurrentUser,
    platform_key: str,
    run_id: str,
    succeeded: bool,
) -> str:
    if repository is None:
        return "disabled"
    event_type = "run_succeeded" if succeeded else "run_failed"
    try:
        repository.record_outcome(
            organization_id=current_user.organization_id,
            actor_id=current_user.id,
            platform_key=platform_key,
            event_type=event_type,
            count=1,
            idempotency_key=f"discovery-run:{run_id}:{event_type}",
        )
        return "recorded"
    except (PlatformRepositoryError, ValueError):
        # Discovery intake has its own atomic persistence contract. Keep that
        # result intact, but report the missing aggregate event to the caller.
        return "unavailable"


def _record_agent_discovery_event(
    repository: TrustedSupabaseOpportunityRepository,
    *,
    current_user: CurrentUser,
    run_id: str,
    succeeded: bool,
) -> str:
    """Record a discovery lifecycle event only when its outbox migration is enabled.

    The candidate/hosted outbox deployment has its own explicit gate. The event
    contains only the run reference; it never carries listing content.
    """
    if os.getenv("AGENT_AUTOMATION_EVENT_LEDGER_ENABLED", "false").strip().lower() != "true":
        return "disabled"
    try:
        repository.record_automation_discovery_outcome(run_id=run_id, succeeded=succeeded)
        return "recorded"
    except Exception:
        # Do not leak database/provider details to an API response.
        return "unavailable"


def get_platform_opportunity_repository(
    current_user: CurrentUser = Depends(require_authenticated),
) -> TrustedSupabaseOpportunityRepository:
    """Resolve manual intake persistence from the verified request identity."""
    try:
        context = TrustedBusinessContext.from_current_user(current_user)
        return TrustedSupabaseOpportunityRepository(_configured_platform_client(), context)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An active organization membership is required.",
        ) from exc


router = APIRouter(prefix="/platforms", tags=["platforms"])
tenant_projects_router = APIRouter(tags=["organization projects and analytics"])


def _require_platform_member(current_user: CurrentUser) -> str:
    """Use only the membership context produced by verified authentication."""
    try:
        uuid.UUID(current_user.id)
        uuid.UUID(current_user.organization_id or "")
        uuid.UUID(current_user.membership_id or "")
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform access is not authorized.",
        ) from exc

    if current_user.role not in {"admin", "employee", "team_manager", "viewer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform access is not authorized.",
        )
    return current_user.organization_id


def _require_platform_admin(current_user: CurrentUser) -> tuple[str, str]:
    organization_id = _require_platform_member(current_user)
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform access is not authorized.",
        )
    return organization_id, current_user.id


def _platform_discovery_availability(profile) -> dict[str, object]:
    """Expose non-secret server-side readiness for the discovery UI."""
    return truelancer_discovery_readiness(
        platform_key=profile.platform_key,
        policy_allows=profile.compliance.allows_automated_discovery,
    )


def _validate_idempotency_key(value: str | None) -> None:
    if value is not None and (
        not value.strip()
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid idempotency key.",
        )


def _platform_data_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Platform data is unavailable.",
    )


def _initial_qualification_gate() -> tuple[bool, str | None]:
    """Fail closed unless all reviewed persistence/promotion gates are on."""
    required = (
        "AUTOMATIC_INITIAL_QUALIFICATION_ENABLED",
        "INTAKE_PROMOTION_ENABLED",
        "QUALIFICATION_ATOMIC_RPC_ENABLED",
    )
    missing = [name for name in required if os.getenv(name, "false").strip().lower() != "true"]
    if missing:
        return False, "Automatic promotion and qualification are disabled by server configuration."
    return True, None


def _read_active_qualification_config(repository):
    """Read the authenticated tenant's rubric; never supply production defaults."""
    try:
        config = repository.get_qualification_config()
    except Exception:
        return None, "The organization qualification configuration could not be read."
    try:
        return validate_qualification_config(config), None
    except QualificationConfigurationError as exc:
        return config, str(exc)


def _automatic_qualification_idempotency_key(organization_id: str, association_id: str, version: int) -> str:
    material = "\n".join(("automatic-initial-qualification-v1", organization_id, association_id, str(version)))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _attach_preliminary_ranks(rows: list[dict]) -> None:
    """Rank incomplete eligible evaluations by evidence-backed score floor."""
    candidates = []
    for row in rows:
        evaluation = row.get("qualification_evaluation")
        screening = evaluation.get("evidence_context", {}).get("preliminary_screening") if isinstance(evaluation, dict) else None
        if (row.get("eligibility_status") == "eligible"
                and row.get("qualification_status") == "pending"
                and isinstance(screening, dict)
                and isinstance(screening.get("minimum_possible_score"), (int, float))):
            candidates.append((
                row,
                float(screening["minimum_possible_score"]),
                float(screening.get("known_weight_percent") or 0),
                float(screening.get("maximum_possible_score") or 0),
            ))
    candidates.sort(key=lambda value: (value[1], value[2], value[3], str(value[0].get("manual_intake_id", ""))), reverse=True)
    for rank, (row, _floor, _known_weight, _ceiling) in enumerate(candidates, start=1):
        row["preliminary_rank"] = rank
        row["preliminary_rank_basis"] = "known-evidence score floor; not a final qualification score"


def _require_platform_outcome_ledger() -> None:
    if os.getenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Platform outcome reporting is unavailable until its reviewed database migration is installed.",
        )


def _tenant_opportunities(current_user, repository, runtime=None, *, qualifying_status=None):
    """Return canonical records only through this organization's associations.

    Admin and Viewer have organization-wide read scope. Employees and Team
    Managers see only association IDs already visible through the verified
    assignment service, which applies owner/collaborator or managed-team rules.
    """
    associations = repository.list_associations(qualifying_status=qualifying_status)
    if current_user.role in {"employee", "team_manager"}:
        if runtime is None:
            raise HTTPException(status_code=503, detail="Assignment scope is unavailable.")
        try:
            visible = runtime.service("assignment").list_assignments(limit=1000)
        except Exception as exc:
            raise HTTPException(status_code=403, detail="Verified assignment scope is required.") from exc
        visible_ids = {str(item.project_id) for item in visible.assignments}
        associations = [item for item in associations if str(item.get("id")) in visible_ids]
    project_ids = [str(item["canonical_project_id"]) for item in associations]
    canonical_rows = repository.get_canonical_projects(project_ids)
    by_id = {str(item.get("id")): item for item in canonical_rows}
    result = []
    for association in associations:
        canonical = by_id.get(str(association.get("canonical_project_id")))
        if canonical is None:
            continue
        result.append({
            "id": str(association["id"]),
            "canonical_project_id": str(association["canonical_project_id"]),
            "organization_id": str(association["organization_id"]),
            "title": canonical.get("title"),
            "original_url": canonical.get("original_url"),
            "description": canonical.get("description"),
            "budget": canonical.get("budget"),
            "currency": canonical.get("currency"),
            "posted_date": canonical.get("posted_date"),
            "deadline": canonical.get("deadline"),
            "required_technologies": canonical.get("required_technologies") or [],
            "project_type": canonical.get("project_type"),
            "location": canonical.get("location"),
            "category": canonical.get("category"),
            "source_id": None,
            "client_name": None,
            "contact_info": None,
            "confidence_score": None,
            "qualifying_status": association.get("qualifying_status"),
            "eligibility_status": association.get("eligibility_status"),
            "qualification_score": association.get("qualification_score"),
            "qualification_reason": association.get("qualification_reason"),
            "qualification_config_version": association.get("qualification_config_version"),
            "qualification_method": association.get("qualification_method", "automated"),
            "manual_approval_reason": association.get("manual_approval_reason"),
            "manual_approved_by": association.get("manual_approved_by"),
            "manual_approved_at": association.get("manual_approved_at"),
            "workflow_status": association.get("workflow_status", "open"),
            "created_at": association.get("created_at"),
            "updated_at": association.get("updated_at"),
            "is_duplicate": False,
        })
    return result


def _filter_opportunities(rows, *, search=None, project_type=None, category=None,
                          technology=None, location=None, posted_from=None, posted_to=None):
    def parsed(value):
        if value is None:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
        except (ValueError, AttributeError):
            return None
    from_date, to_date = parsed(posted_from), parsed(posted_to)
    filtered = []
    for row in rows:
        if search and search.casefold() not in (str(row.get("title", "")) + " " + str(row.get("description", ""))).casefold():
            continue
        if project_type and str(row.get("project_type") or "").casefold() != project_type.casefold():
            continue
        if category and str(row.get("category") or "").casefold() != category.casefold():
            continue
        if location and location.casefold() not in str(row.get("location") or "").casefold():
            continue
        if technology and technology.casefold() not in " ".join(row.get("required_technologies") or []).casefold():
            continue
        posted = parsed(row.get("posted_date"))
        if from_date and (posted is None or posted < from_date):
            continue
        if to_date and (posted is None or posted > to_date):
            continue
        filtered.append(row)
    return filtered


@tenant_projects_router.get("/projects")
def list_tenant_projects(
    current_user: CurrentUser = Depends(require_authenticated),
    repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    runtime=Depends(get_business_operations_runtime),
):
    """List only projects associated with the verified organization."""
    _require_platform_member(current_user)
    try:
        return _tenant_opportunities(current_user, repository, runtime)
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc


@tenant_projects_router.get("/projects/search")
def search_tenant_projects(
    search: str | None = None,
    project_type: str | None = None,
    category: str | None = None,
    technology: str | None = None,
    location: str | None = None,
    source_id: str | None = None,
    posted_from: date | None = None,
    posted_to: date | None = None,
    qualifying_status: Literal["pending", "approved", "rejected"] | None = None,
    sort_by: Literal["created_at", "qualification_score"] = "created_at",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    runtime=Depends(get_business_operations_runtime),
):
    """Search the tenant's linked opportunity workspace with stable paging."""
    _require_platform_member(current_user)
    if posted_from and posted_to and posted_from > posted_to:
        raise HTTPException(status_code=422, detail="posted_from cannot be later than posted_to.")
    if source_id:
        raise HTTPException(status_code=503, detail="Source filtering is unavailable because source ownership is not defined.")
    try:
        rows = _filter_opportunities(
            _tenant_opportunities(
                current_user, repository, runtime, qualifying_status=qualifying_status
            ), search=search,
            project_type=project_type, category=category, technology=technology,
            location=location, posted_from=posted_from, posted_to=posted_to,
        )
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc
    if sort_by == "qualification_score":
        rows.sort(
            key=lambda item: (
                item.get("qualification_score") is not None,
                float(item["qualification_score"]) if isinstance(item.get("qualification_score"), (int, float)) else -1,
                item.get("created_at") or "",
                item["id"],
            ),
            reverse=True,
        )
    else:
        rows.sort(key=lambda item: (item.get("created_at") or "", item["id"]), reverse=True)
    return rows[offset:offset + limit]


@tenant_projects_router.get("/projects/export")
def export_tenant_projects(
    search: str | None = None,
    project_type: str | None = None,
    technology: str | None = None,
    location: str | None = None,
    category: str | None = None,
    posted_from: str | None = None,
    posted_to: str | None = None,
    source_id: str | None = None,
    format: Literal["csv", "excel", "xlsx"] = "csv",
    current_user: CurrentUser = Depends(require_authenticated),
    repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    runtime=Depends(get_business_operations_runtime),
):
    """Export only organization-associated, role-visible opportunities."""
    _require_platform_member(current_user)
    if source_id:
        raise HTTPException(status_code=422, detail="Source filtering is unavailable for organization exports because source ownership is not exposed.")
    try:
        rows = _filter_opportunities(
            _tenant_opportunities(current_user, repository, runtime),
            search=search, project_type=project_type, technology=technology,
            location=location, category=category,
            posted_from=posted_from.isoformat() if posted_from else None,
            posted_to=posted_to.isoformat() if posted_to else None,
        )
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc

    # Do not include client/contact information or source IDs: the current
    # organization association contract does not expose those fields safely.
    columns = ["id", "title", "description", "project_type", "required_technologies",
               "category", "budget", "currency", "posted_date", "deadline",
               "original_url", "eligibility_status", "qualifying_status",
               "qualification_score", "qualification_config_version", "created_at"]
    safe_rows = [{column: row.get(column) for column in columns} for row in rows]
    if format in {"excel", "xlsx"}:
        try:
            try:
                from backend.export_utils import generate_projects_xlsx
            except ImportError:
                from export_utils import generate_projects_xlsx
            content = generate_projects_xlsx(columns, safe_rows, sheet_name="Organization Projects")
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Secure Excel export is unavailable.") from exc
        return StreamingResponse(iter([content]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition": 'attachment; filename="scrapescout_organization_projects.xlsx"'})
    try:
        try:
            from backend.security import sanitize_csv_cell
        except ImportError:
            from security import sanitize_csv_cell
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in safe_rows:
            writer.writerow({key: sanitize_csv_cell(value) for key, value in row.items()})
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Secure CSV export is unavailable.") from exc
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="scrapescout_organization_projects.csv"'})


@tenant_projects_router.get("/projects/{association_id}")
def get_tenant_project(
    association_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    runtime=Depends(get_business_operations_runtime),
):
    """Resolve a project only by its organization-association identifier."""
    _require_platform_member(current_user)
    try:
        row = next((item for item in _tenant_opportunities(current_user, repository, runtime)
                    if item["id"] == association_id), None)
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc
    if row is None:
        raise HTTPException(status_code=404, detail="Organization opportunity was not found.")
    return row


@tenant_projects_router.get("/analytics/dashboard")
def tenant_dashboard_analytics(
    current_user: CurrentUser = Depends(require_authenticated),
    repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    runtime=Depends(get_business_operations_runtime),
):
    """Calculate only metrics backed by this organization's linked records."""
    _require_platform_member(current_user)
    try:
        rows = _tenant_opportunities(current_user, repository, runtime)
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc
    ist = ZoneInfo("Asia/Kolkata")
    today = datetime.now(ist).date()
    today_count = sum(1 for row in rows if row.get("created_at") and
                      datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00")).astimezone(ist).date() == today)
    types = {"Web": 0, "Mobile": 0, "Both": 0, "Unspecified": 0}
    for row in rows:
        key = row.get("project_type") if row.get("project_type") in types else "Unspecified"
        types[key] += 1
    return {"total_projects": len(rows), "projects_by_type": types,
            "organization_opportunities_linked_today": today_count}


@tenant_projects_router.get("/analytics/daily-opportunities")
def tenant_daily_opportunities(
    selected_date: date = Query(alias="date"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: CurrentUser = Depends(require_authenticated),
    repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    runtime=Depends(get_business_operations_runtime),
):
    """Filter organization association creation dates using Asia/Kolkata days."""
    _require_platform_member(current_user)
    try:
        rows = _tenant_opportunities(current_user, repository, runtime)
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc
    ist = ZoneInfo("Asia/Kolkata")
    start = datetime.combine(selected_date, time.min, tzinfo=ist)
    end = start + timedelta(days=1)
    daily = []
    for row in rows:
        created = row.get("created_at")
        if created:
            value = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
            if start <= value.astimezone(ist) < end:
                daily.append(row)
    daily.sort(key=lambda item: (item.get("created_at") or "", item["id"]), reverse=True)
    return {"date": selected_date.isoformat(), "timezone": "Asia/Kolkata",
            "is_historical": selected_date < datetime.now(ist).date(),
            "total_projects": len(daily), "projects": daily[offset:offset + limit]}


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
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """Return the capability matrix to an active organization member."""
    _require_platform_member(current_user)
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

    platforms = []
    for profile in profiles:
        row = profile.to_dict()
        row.update(_platform_discovery_availability(profile))
        platforms.append(row)
    return {
        "capabilities_evaluated": list(CAPABILITY_NAMES),
        "total_platforms": len(profiles),
        "platforms": platforms,
        "outcome_reporting_available": (
            os.getenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false").strip().lower() == "true"
        ),
    }


@router.get("/{platform_key}/capabilities")
def get_platform_capability_profile(
    platform_key: str,
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
):
    """Return a platform profile to an active organization member."""
    _require_platform_member(current_user)
    adapter = registry.get(platform_key)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Platform is not available.",
        )
    profile = adapter.profile
    result = profile.to_dict()
    result.update(_platform_discovery_availability(profile))
    return result


@router.get("/performance")
def get_platform_performance_ranking(
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
    repository: PlatformRepository = Depends(get_platform_repository),
):
    """Return rankings calculated only from the caller's organization events."""
    _require_platform_outcome_ledger()
    organization_id = _require_platform_member(current_user)
    try:
        metrics = repository.get_metrics(organization_id)
    except PlatformRepositoryError as exc:
        raise _platform_data_unavailable() from exc
    return {
        "ranking_basis": "dynamic_business_outcomes",
        "platforms": registry.get_dynamic_ranking(metrics),
    }


@router.post("/{platform_key}/outcomes")
def record_platform_outcome(
    platform_key: str,
    payload: OutcomeEventRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
    repository: PlatformRepository = Depends(get_platform_repository),
):
    """Record an organization-level platform event as an authorized Admin."""
    _require_platform_outcome_ledger()
    organization_id, actor_id = _require_platform_admin(current_user)
    adapter = registry.get(platform_key)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Platform is not available.",
        )
    _validate_idempotency_key(payload.idempotency_key)

    try:
        repository.record_outcome(
            organization_id=organization_id,
            actor_id=actor_id,
            platform_key=adapter.platform_key,
            event_type=payload.event_type,
            count=payload.count,
            idempotency_key=payload.idempotency_key,
        )
        metrics = repository.get_metrics(organization_id)
    except PlatformIdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail="The event idempotency key conflicts with an earlier request.") from exc
    except PlatformRepositoryError as exc:
        raise _platform_data_unavailable() from exc

    platform_metrics = next(
        (item for item in metrics if item.platform_key == adapter.platform_key),
        None,
    )
    if platform_metrics is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Platform data is unavailable.",
        )
    return platform_metrics.to_dict()


@router.post("/{platform_key}/manual-ingest")
def manual_ingest_platform_opportunities(
    platform_key: str,
    payload: ManualIngestRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(
        get_platform_opportunity_repository
    ),
    ledger_repository: PlatformRepository = Depends(get_platform_repository),
):
    """Persist manual intake snapshots under the active Admin's organization."""
    organization_id, actor_id = _require_platform_admin(current_user)
    adapter = registry.get(platform_key)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Platform is not available.",
        )

    result = adapter.ingest_manual(payload.opportunities)
    # The platform outcome ledger is an optional, separately reviewed schema
    # proposal. Manual intake itself is supported by the approved
    # organization-owned intake RPC and must not depend on that ledger.
    # Records remain pending review and are not silently linked or qualified.
    intake_ids: list[str] = []
    ledger_enabled = os.getenv("PLATFORM_OUTCOME_LEDGER_ENABLED", "false").strip().lower() == "true"
    try:
        for project in result.projects:
            canonical = project.original_url or ""
            key = hashlib.sha256(
                f"{organization_id}:{adapter.platform_key}:{canonical}".encode("utf-8")
            ).hexdigest()
            intake = opportunity_repository.submit_manual_intake(
                project, idempotency_key=f"platform-manual:{key}"
            )
            intake_id = str(intake["id"])
            intake_ids.append(intake_id)
            if ledger_enabled:
                # Record the count only after private intake confirms its
                # organization-owned record. The intake ID is stable across
                # retries, so a partial failure can be resumed without
                # double-counting the platform outcome.
                ledger_repository.record_manual_intake(
                    organization_id=organization_id,
                    actor_id=str(intake.get("submitted_by") or actor_id),
                    platform_key=adapter.platform_key,
                    intake_id=intake_id,
                )
    except PlatformRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Private intake was saved, but platform outcome reporting did not finish. Retry the same request safely.",
        ) from exc
    except (OpportunityRepositoryError, PermissionError, ValueError) as exc:
        raise _platform_data_unavailable() from exc
    response = result.to_dict()
    response["manual_intake_ids"] = intake_ids
    response["review_status"] = "pending_review"
    return response


@router.get("/intakes")
def list_private_opportunity_intakes(
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """List pending private intake in the caller's trusted organization scope."""
    _require_platform_member(current_user)
    if current_user.role == "viewer":
        raise HTTPException(status_code=403, detail="Platform access is not authorized.")
    try:
        items = opportunity_repository.list_manual_intakes()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except OpportunityRepositoryError as exc:
        raise _platform_data_unavailable() from exc
    qualification_config, configuration_issue = _read_active_qualification_config(opportunity_repository)
    hydrated_items = []
    for row in items:
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        relevance = evaluate_company_relevance(payload)
        if canonicalize_truelancer_listing_url(str(payload.get("original_url") or "")):
            evaluation = evaluate_opportunity(payload, qualification_config)
            eligibility_status = evaluation["eligibility"]["status"]
            qualification_status = evaluation["qualification"]["status"]
            qualification_score = evaluation["qualification"]["score"]
            qualification_priority = evaluation["qualification"]["priority"]
        else:
            evaluation = None
            eligibility_status = "not_evaluated"
            qualification_status = "not_evaluated"
            qualification_score = None
            qualification_priority = None
        hydrated_items.append({
            **row,
            "company_relevance": relevance,
            "eligibility_status": eligibility_status,
            "qualification_status": qualification_status,
            "qualification_score": qualification_score,
            "qualification_priority": qualification_priority,
            "qualification_evaluation": evaluation,
            # This endpoint dynamically screens pending private intake against
            # the current rubric. It does not write a qualification decision.
            "qualification_persistence_status": (
                "screened_not_persisted" if evaluation is not None else "not_evaluated"
            ),
            "qualification_configuration_issue": configuration_issue,
            "promotion_available": (
                current_user.role == "admin"
                and os.getenv(
                    "INTAKE_PROMOTION_ENABLED", "false"
                ).strip().lower() == "true"
                and payload.get("source_key") == "truelancer"
                and payload.get("discovery_mode") == "automated"
                and payload.get("discovery_provider") == "scraperapi"
            ),
            "is_private_intake": True,
            "is_assignable": False,
        })
    _attach_preliminary_ranks(hydrated_items)
    return {"items": hydrated_items, "review_status": "pending_review"}


class IntakePromotionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=128)


@router.post("/intakes/{intake_id}/promote")
def promote_discovered_intake(
    intake_id: str,
    payload: IntakePromotionRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(
        get_platform_opportunity_repository
    ),
):
    _require_platform_admin(current_user)

    if os.getenv("INTAKE_PROMOTION_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(
            status_code=503,
            detail="Intake promotion is not enabled."
        )

    _validate_idempotency_key(payload.idempotency_key)

    try:
        result = opportunity_repository.promote_automated_truelancer_intake(
            intake_id=intake_id,
            idempotency_key=payload.idempotency_key,
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail="Platform access is not authorized."
        ) from exc
    except OpportunityConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="Conflicting promotion request."
        ) from exc
    except (ValueError, OpportunityRepositoryError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Promotion could not be confirmed."
        ) from exc

    return {
        "association": result,
        "review_status": "linked_to_canonical_project",
    }


@router.post("/intakes/{intake_id}/link")
def link_private_intake_to_canonical_project(
    intake_id: str,
    payload: ManualIntakeLinkRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """Admin-review operation; it links an existing canonical project only."""
    _require_platform_admin(current_user)
    try:
        result = opportunity_repository.link_manual_intake(
            intake_id=intake_id,
            canonical_project_id=payload.canonical_project_id,
            idempotency_key=payload.idempotency_key,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except (ValueError, OpportunityRepositoryError) as exc:
        raise _platform_data_unavailable() from exc
    return {"association": result, "review_status": "linked_to_existing_canonical_project"}


@router.get("/intakes/{intake_id}/canonical-matches")
def find_private_intake_canonical_matches(
    intake_id: str,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """Find existing shared-corpus rows by exact canonical URL for Admin review."""
    _require_platform_admin(current_user)
    try:
        intake = next((row for row in opportunity_repository.list_manual_intakes()
                       if str(row.get("id")) == intake_id), None)
        if intake is None:
            raise HTTPException(status_code=404, detail="Pending organization intake was not found.")
        payload = intake.get("payload")
        url = payload.get("original_url") if isinstance(payload, dict) else None
        if not isinstance(url, str):
            raise HTTPException(status_code=422, detail="The intake does not contain a valid listing URL.")
        matches = opportunity_repository.find_canonical_matches(url)
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except (OpportunityRepositoryError, ValueError) as exc:
        raise _platform_data_unavailable() from exc
    return {"manual_intake_id": intake_id, "matches": matches, "match_strategy": "exact_canonical_url"}


@router.get("/qualification/config")
def get_qualification_configuration(
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """Return only the active organization's qualification configuration."""
    _require_platform_admin(current_user)
    try:
        return {
            "configuration": opportunity_repository.get_qualification_config(),
            "configuration_write_available": (
                os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() == "true"
            ),
            "manual_approval_available": (
                os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() == "true"
                and os.getenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "false").strip().lower() == "true"
            ),
        }
    except OpportunityRepositoryError as exc:
        raise _platform_data_unavailable() from exc


@router.put("/qualification/config")
def update_qualification_configuration(
    payload: QualificationConfigRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """Save a version-checked rubric using the atomic CAS database function."""
    _require_platform_admin(current_user)
    if os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Atomic qualification persistence is not enabled.")
    candidate = {
        "version": payload.expected_version + 1,
        "enabled": True,
        "mandatory_eligibility_rules": payload.mandatory_eligibility_rules,
        "commercial_scoring_weights": payload.commercial_scoring_weights,
    }
    try:
        validate_qualification_config(candidate)
        result = opportunity_repository.save_qualification_config(
            expected_version=payload.expected_version,
            eligibility_rules=payload.mandatory_eligibility_rules,
            scoring_weights=payload.commercial_scoring_weights,
            enabled=payload.enabled,
            idempotency_key=payload.idempotency_key,
        )
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except OpportunityConflictError as exc:
        raise HTTPException(status_code=409, detail="Qualification configuration changed or request was already used.") from exc
    except (QualificationConfigurationError, OpportunityRepositoryError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422 if isinstance(exc, QualificationConfigurationError) else 503,
                            detail="Qualification configuration could not be saved.") from exc
    return {"configuration": result}


@router.post("/associations/{association_id}/qualification/evaluate")
def evaluate_linked_opportunity(
    association_id: str,
    payload: OpportunityQualificationRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    semantic_provider=Depends(get_qualification_semantic_provider),
):
    """Evaluate an organization association; incomplete evidence remains pending."""
    _require_platform_admin(current_user)
    try:
        association = opportunity_repository.get_association(association_id)
        if association is None:
            raise HTTPException(status_code=404, detail="Organization opportunity was not found.")
        projects = opportunity_repository.get_canonical_projects([str(association["canonical_project_id"])])
        if not projects:
            raise HTTPException(status_code=404, detail="Canonical opportunity was not found.")
        project = projects[0]
        config = opportunity_repository.get_qualification_config()
        semantic_review = None
        if isinstance(config, dict) and config.get("enabled") is True and semantic_provider is not None:
            semantic_review = suggest_services_with_provider(
                project, semantic_provider,
                allowed_services=config.get("mandatory_eligibility_rules", {}).get("allowed_services", []),
            )
        decision = evaluate_opportunity(project, config, semantic_assessment=semantic_review)
        try:
            valid_config = validate_qualification_config(config)
        except QualificationConfigurationError:
            valid_config = None

        if valid_config is not None:
            if os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() != "true":
                raise HTTPException(status_code=503, detail="Atomic qualification persistence is not enabled.")
            row = opportunity_repository.record_qualification_evaluation(
                association_id=association_id,
                expected_config_version=int(valid_config["version"]),
                eligibility_status=decision["eligibility"]["status"],
                score=decision["qualification"]["score"],
                decision=decision,
                idempotency_key=payload.idempotency_key,
            )
        else:
            # No active rubric means no evaluation has occurred. Keep the
            # existing untouched association pending and return the explicit
            # configuration-unavailable reason without writing fake history.
            if association.get("eligibility_status") != "pending" or association.get("qualifying_status") != "pending":
                raise HTTPException(status_code=409, detail="A configured atomic reevaluation is required for this opportunity.")
            row = association
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except OpportunityConflictError as exc:
        raise HTTPException(status_code=409, detail="Qualification configuration changed; reload before retrying.") from exc
    except (OpportunityRepositoryError, ValueError, KeyError, TypeError) as exc:
        raise _platform_data_unavailable() from exc
    return {"association": row, "evaluation": decision, "qualification_persisted": valid_config is not None}


@router.post("/associations/{association_id}/qualification/manual-approve")
def manually_approve_linked_opportunity(
    association_id: str,
    payload: ManualQualificationApprovalRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """Persist an explicit Admin approval while leaving the score unknown."""
    organization_id, actor_id = _require_platform_admin(current_user)
    if os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Atomic qualification persistence is not enabled.")
    if os.getenv("MANUAL_QUALIFICATION_APPROVAL_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Manual qualification approval is not enabled for this runtime.")
    try:
        association_uuid = str(uuid.UUID(association_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=422, detail="A valid opportunity identifier is required.") from exc
    _validate_idempotency_key(payload.idempotency_key)
    if payload.confirmed is not True:
        raise HTTPException(status_code=422, detail="Confirm the manual approval before submitting it.")
    if len(payload.justification.strip()) < 20:
        raise HTTPException(status_code=422, detail="Enter a business justification of at least 20 characters.")

    try:
        association = opportunity_repository.get_association(association_uuid)
        if association is None:
            raise HTTPException(status_code=404, detail="Organization opportunity was not found.")
        # Let the RPC resolve an exact replay of a prior manual decision before
        # requiring the association to remain pending. This is essential when
        # the first response was lost after the atomic commit.
        is_manual_replay_candidate = (
            association.get("qualifying_status") == "approved"
            and association.get("qualification_method") == "manual"
        )
        if not is_manual_replay_candidate:
            if association.get("eligibility_status") != "eligible":
                raise HTTPException(status_code=409, detail="Only eligible opportunities can be manually approved.")
            if association.get("qualifying_status") != "pending":
                raise HTTPException(status_code=409, detail="Only pending opportunities can be manually approved.")
            if association.get("workflow_status", "open") != "open":
                raise HTTPException(status_code=409, detail="Only open opportunities can be manually approved.")
            projects = opportunity_repository.get_canonical_projects([str(association["canonical_project_id"])])
            if not projects:
                raise HTTPException(status_code=404, detail="Canonical opportunity was not found.")
            deadline_value = projects[0].get("deadline")
            if deadline_value:
                parsed_deadline = datetime.fromisoformat(str(deadline_value).replace("Z", "+00:00"))
                if parsed_deadline.tzinfo is None:
                    parsed_deadline = parsed_deadline.replace(tzinfo=timezone.utc)
                if parsed_deadline <= datetime.now(timezone.utc):
                    raise HTTPException(status_code=409, detail="Expired opportunities cannot be manually approved.")
        row = opportunity_repository.manually_approve_opportunity(
            association_id=association_uuid,
            justification=payload.justification.strip(),
            confirmed=payload.confirmed,
            idempotency_key=payload.idempotency_key,
        )
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="An active organization Admin membership is required.") from exc
    except OpportunityConflictError as exc:
        raise HTTPException(status_code=409, detail="The opportunity changed or this approval request conflicts with an earlier decision. Refresh and review its current status.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The manual approval details are invalid.") from exc
    except OpportunityRepositoryError as exc:
        raise _platform_data_unavailable() from exc

    return {
        "association": row,
        "qualification_persisted": True,
        "decision_source": "admin_manual_approval",
        "commercial_score_status": "not_scored",
        "reviewer_id": actor_id,
        "organization_id": organization_id,
    }


@router.post("/associations/{association_id}/qualification/evidence")
def complete_linked_opportunity_evidence(
    association_id: str,
    payload: QualificationEvidenceRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
    semantic_provider=Depends(get_qualification_semantic_provider),
):
    """Admin-only audited completion of currently unknown commercial evidence."""
    _require_platform_admin(current_user)
    _validate_idempotency_key(payload.idempotency_key)
    unsupported = set(payload.criteria) - set(CRITERIA)
    if unsupported:
        raise HTTPException(status_code=422, detail="Unsupported qualification criterion.")
    if os.getenv("QUALIFICATION_ATOMIC_RPC_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Atomic qualification persistence is not enabled.")
    try:
        association = opportunity_repository.get_association(association_id)
        if association is None:
            raise HTTPException(status_code=404, detail="Organization opportunity was not found.")
        projects = opportunity_repository.get_canonical_projects([str(association["canonical_project_id"])])
        if not projects:
            raise HTTPException(status_code=404, detail="Canonical opportunity was not found.")
        config = opportunity_repository.get_qualification_config()
        valid_config = validate_qualification_config(config)
        project = projects[0]
        semantic_review = None
        if semantic_provider is not None:
            semantic_review = suggest_services_with_provider(
                project, semantic_provider,
                allowed_services=valid_config["mandatory_eligibility_rules"]["allowed_services"],
            )
        baseline = evaluate_opportunity(project, valid_config, semantic_assessment=semantic_review)
        if baseline["eligibility"]["status"] != "eligible":
            raise HTTPException(status_code=409, detail="Eligibility must be resolved before commercial evidence review.")
        evidence = {name: item.model_dump() for name, item in payload.criteria.items()}
        decision = evaluate_opportunity(
            project, valid_config, evidence_completion=evidence,
            reviewer_id=current_user.id, semantic_assessment=semantic_review,
        )
        row = opportunity_repository.record_qualification_evaluation(
            association_id=association_id,
            expected_config_version=int(valid_config["version"]),
            eligibility_status=decision["eligibility"]["status"],
            score=decision["qualification"]["score"],
            decision=decision,
            idempotency_key=payload.idempotency_key,
        )
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except OpportunityConflictError as exc:
        raise HTTPException(status_code=409, detail="Qualification configuration changed or request was already used.") from exc
    except QualificationConfigurationError as exc:
        raise HTTPException(status_code=409, detail="An enabled qualification configuration is required.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OpportunityRepositoryError, KeyError, TypeError) as exc:
        raise _platform_data_unavailable() from exc
    return {
        "association": row,
        "evaluation": decision,
        "qualification_persisted": True,
        "reviewer_id": current_user.id,
    }


@router.get("/associations/{association_id}/qualification/history")
def list_linked_opportunity_qualification_history(
    association_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: CurrentUser = Depends(require_authenticated),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(get_platform_opportunity_repository),
):
    """Return Admin-only, organization-scoped qualification history."""
    _require_platform_admin(current_user)
    try:
        association_id = str(uuid.UUID(association_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=422, detail="A valid association identifier is required.") from exc
    try:
        association = opportunity_repository.get_association(association_id)
        if association is None:
            raise HTTPException(status_code=404, detail="Organization opportunity was not found.")
        history = opportunity_repository.list_qualification_history(
            association_id, limit=limit, offset=offset
        )
    except HTTPException:
        raise
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="Platform access is not authorized.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="A valid association identifier is required.") from exc
    except OpportunityRepositoryError as exc:
        raise _platform_data_unavailable() from exc
    return {
        "association_id": association_id,
        "items": history,
        "limit": limit,
        "offset": offset,
    }


@router.post("/{platform_key}/discover")
def discover_platform_opportunities(
    platform_key: str,
    payload: AutomatedDiscoveryRequest,
    current_user: CurrentUser = Depends(require_authenticated),
    registry: PlatformRegistry = Depends(get_platform_registry),
    opportunity_repository: TrustedSupabaseOpportunityRepository = Depends(
        get_platform_opportunity_repository
    ),
    ledger_repository: PlatformRepository | None = Depends(get_platform_outcome_repository),
):
    """Run bounded discovery, persist private intake, then process qualified items.

    Truelancer public discovery is owner-authorized and requires ScraperAPI,
    plus its explicit server feature gate. No direct HTTP fallback,
    or canonical publication is used. After each successful intake write, the
    active organization rubric screens the listing. Eligible records matching
    requested filters are promoted and receive an atomic initial evaluation;
    incomplete or ineligible records remain private. Assignment, outreach,
    and scheduled execution are not performed by this endpoint.
    """
    _require_platform_admin(current_user)
    if platform_key == "truelancer":
        readiness = truelancer_discovery_readiness(platform_key=platform_key)
        if not readiness["automated_discovery_available"]:
            raise HTTPException(status_code=503, detail=readiness["automated_discovery_reason"])
        max_pages = int(readiness["automated_discovery_max_pages"])
        if payload.max_pages > max_pages:
            raise HTTPException(
                status_code=422,
                detail=f"This server permits at most {max_pages} Truelancer page(s) per run.",
            )
    elif platform_key == "himalayas":
        if os.getenv("HIMALAYAS_AUTOMATED_DISCOVERY_ENABLED", "false").strip().lower() != "true":
            raise HTTPException(status_code=503, detail="Himalayas automated discovery remains disabled by configuration.")
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Automated discovery is unavailable for this platform.",
        )
    adapter = registry.get(platform_key)
    if (adapter is None
            or not adapter.profile.compliance.allows_automated_discovery
            or not adapter.profile.capabilities.is_automated("discover_opportunities")):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Automated discovery is unavailable for this platform.",
        )
    if not _automated_discovery_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An automated discovery run is already in progress.",
        )
    run_id = uuid.uuid4().hex
    try:
        try:
            if platform_key == "truelancer":
                result = adapter.discover(
                    query=payload.query, max_pages=payload.max_pages,
                    provider="scraperapi",
                )
            else:
                result = adapter.discover(query=payload.query, max_pages=payload.max_pages)
        except Exception as exc:
            logging.getLogger("scrapescout.discovery").warning(
                "Discovery failed platform=%s error_type=%s",
                platform_key, type(exc).__name__,
            )
            # Provider exceptions are deliberately sanitized and do not include
            # response bodies, listing text, or request configuration.
            ledger_status = _record_discovery_run_outcome(
                ledger_repository,
                current_user=current_user,
                platform_key=platform_key,
                run_id=run_id,
                succeeded=False,
            )
            automation_event_status = _record_agent_discovery_event(
                opportunity_repository, current_user=current_user,
                run_id=run_id, succeeded=False,
            )
            detail = "The approved discovery provider is unavailable."
            if ledger_status == "unavailable":
                detail = "The approved discovery provider is unavailable and its run status could not be recorded."
            if automation_event_status == "unavailable":
                detail = "The approved discovery provider is unavailable and its automation event could not be recorded."
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=detail,
            ) from exc

        # Discovery is fetch-first: the legacy classifier may be retained as
        # evidence, but it never gates private persistence. Relevance is
        # calculated independently and after the durable intake RPC succeeds.
        valid_projects = []
        for project in result.projects:
            canonical_url = (
                canonicalize_truelancer_listing_url(project.original_url)
                if platform_key == "truelancer"
                else project.original_url
            )
            if canonical_url:
                valid_projects.append(project)
        metrics_available = bool(result.records_examined)
        missing_url_count = result.skipped_missing_url if metrics_available else sum(
            not project.original_url for project in result.projects
        )
        invalid_url_count = result.skipped_invalid_url if metrics_available else sum(
            bool(project.original_url)
            and platform_key == "truelancer"
            and canonicalize_truelancer_listing_url(project.original_url) is None
            for project in result.projects
        )
        queued_ids: list[str] = []
        queued_records: list[dict[str, Any]] = []
        persisted_projects = []
        persistence_failures = 0
        existing_before_run = 0
        existing_checks_unavailable = 0
        relevance_counts = {"relevant": 0, "irrelevant": 0, "pending": 0}
        eligibility_counts = {"eligible": 0, "ineligible": 0, "pending": 0}
        qualification_counts = {"approved": 0, "rejected": 0, "pending": 0}
        qualification_persisted = 0
        qualification_preserved = 0
        qualification_persistence_failures = 0
        promoted_count = 0
        qualification_warnings: list[str] = []
        qualification_config = None
        valid_qualification_config = None
        automatic_gate_enabled = False
        automatic_gate_reason = None
        if platform_key == "truelancer":
            qualification_config, qualification_config_issue = _read_active_qualification_config(
                opportunity_repository
            )
            try:
                valid_qualification_config = validate_qualification_config(qualification_config)
            except QualificationConfigurationError:
                valid_qualification_config = None
            configured_gate, automatic_gate_reason = _initial_qualification_gate()
            automatic_gate_enabled = configured_gate and valid_qualification_config is not None
            if configured_gate and valid_qualification_config is None:
                automatic_gate_reason = qualification_config_issue or "An enabled organization qualification configuration is required."
            if qualification_config_issue and valid_qualification_config is None:
                qualification_warnings.append("The active organization rubric is unavailable or invalid; listings will remain pending review.")
            elif not configured_gate:
                qualification_warnings.append("Listings will be screened, but automatic promotion and persisted qualification are disabled by server configuration.")
        existence_check = getattr(opportunity_repository, "automated_intake_exists", None)
        for project in valid_projects:
            try:
                if callable(existence_check):
                    existed = existence_check(project, source_key=platform_key)
                    if existed is True:
                        existing_before_run += 1
                    elif existed is None:
                        existing_checks_unavailable += 1
                stored = opportunity_repository.submit_automated_intake(
                    project, source_key=platform_key
                )
                intake_id = str(stored["id"])
                queued_ids.append(intake_id)
                persisted_projects.append(project)
                relevance = evaluate_company_relevance(project)
                relevance_counts[relevance["status"]] += 1
                decision = evaluate_opportunity(project.to_dict(), qualification_config)
                eligibility_status = decision["eligibility"]["status"]
                qualification_status = decision["qualification"]["status"]
                eligibility_counts[eligibility_status] += 1
                qualification_counts[qualification_status] += 1
                filter_match = (
                    not listing_is_closed_or_expired(project)
                    and matches_discovery_filters(
                        project,
                        project_category=payload.project_category,
                        technology=payload.technology,
                        minimum_budget=payload.minimum_budget,
                        minimum_budget_inclusive=payload.minimum_budget_inclusive,
                        maximum_budget=payload.maximum_budget,
                        maximum_budget_inclusive=payload.maximum_budget_inclusive,
                        budget_currency=payload.budget_currency,
                    )
                )
                evaluation_persistence = "screened_not_persisted"
                linked_association_id = None
                if (platform_key == "truelancer" and automatic_gate_enabled
                        and eligibility_status == "eligible" and filter_match):
                    try:
                        promotion = opportunity_repository.promote_automated_truelancer_intake(
                            intake_id=intake_id,
                            idempotency_key=f"automatic-initial-promotion:{intake_id}",
                        )
                        linked_association_id = str(promotion.get("id") or "")
                        if (not linked_association_id
                                or promotion.get("organization_id") != current_user.organization_id):
                            raise OpportunityRepositoryError("Promotion returned an invalid tenant-scoped association.")
                        promoted_count += 1
                        result_row = opportunity_repository.record_initial_qualification_evaluation(
                            association_id=linked_association_id,
                            expected_config_version=int(valid_qualification_config["version"]),
                            eligibility_status=eligibility_status,
                            score=decision["qualification"]["score"],
                            decision=decision,
                            idempotency_key=_automatic_qualification_idempotency_key(
                                current_user.organization_id,
                                linked_association_id,
                                int(valid_qualification_config["version"]),
                            ),
                        )
                        if result_row.get("evaluation_applied") is True:
                            qualification_persisted += 1
                            evaluation_persistence = "saved"
                        else:
                            qualification_preserved += 1
                            evaluation_persistence = "existing_evaluation_preserved"
                    except OpportunityConflictError:
                        qualification_persistence_failures += 1
                        evaluation_persistence = "configuration_or_idempotency_conflict"
                        qualification_warnings.append("An eligible listing was linked, but its initial qualification write conflicted; retry after reviewing the current record.")
                    except (OpportunityRepositoryError, PermissionError, ValueError, KeyError, TypeError, AttributeError):
                        qualification_persistence_failures += 1
                        evaluation_persistence = "persistence_unavailable"
                        qualification_warnings.append("An eligible listing could not complete automatic linking or qualification; its private intake remains available for safe retry.")
                elif eligibility_status == "eligible" and not filter_match:
                    evaluation_persistence = "outside_requested_filters"

                queued_records.append({
                    "manual_intake_id": intake_id,
                    "title": project.title,
                    "source_name": result.source_name,
                    # Preserve the original platform URL for Admin review.
                    "application_link": project.original_url,
                    "classification_confidence": project.confidence_score,
                    "company_relevance": relevance["status"],
                    "eligibility_status": eligibility_status,
                    "qualification_status": qualification_status,
                    "qualification_score": decision["qualification"]["score"],
                    "qualification_priority": decision["qualification"]["priority"],
                    "qualification_evaluation": decision,
                    "qualification_persistence_status": evaluation_persistence,
                    "association_id": linked_association_id,
                    "preliminary_ranking": decision.get("evidence_context", {}).get("preliminary_screening"),
                    "preliminary_priority_bands": decision["qualification"].get("preliminary_priority_bands", []),
                    "missing_evidence": decision["qualification"].get("missing_evidence", []),
                    "matches_requested_filters": filter_match,
                    "is_assignable": bool(
                        evaluation_persistence == "saved"
                        and qualification_status == "approved"
                    ),
                })
            except (OpportunityRepositoryError, PermissionError, ValueError, KeyError):
                persistence_failures += 1

        _attach_preliminary_ranks(queued_records)

        if persistence_failures and not queued_ids:
            ledger_status = _record_discovery_run_outcome(
                ledger_repository,
                current_user=current_user,
                platform_key=platform_key,
                run_id=run_id,
                succeeded=False,
            )
            automation_event_status = _record_agent_discovery_event(
                opportunity_repository, current_user=current_user,
                run_id=run_id, succeeded=False,
            )
            detail = "Organization-scoped discovery persistence is unavailable."
            if ledger_status == "unavailable":
                detail = "Organization-scoped discovery persistence is unavailable and its run status could not be recorded."
            if automation_event_status == "unavailable":
                detail = "Organization-scoped discovery persistence is unavailable and its automation event could not be recorded."
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=detail,
            )

        skipped_invalid_record = result.skipped_invalid_record or result.skipped_invalid
        records_examined = result.records_examined or (
            len(valid_projects) + skipped_invalid_record
            + result.skipped_duplicate_in_batch + missing_url_count + invalid_url_count
        )
        warnings = list(result.warnings) + qualification_warnings
        if persistence_failures:
            warnings.append("One or more valid listings could not be persisted; retrying is idempotent.")
        if missing_url_count or invalid_url_count:
            warnings.append("Listings without a canonical platform project URL were excluded from private intake.")

        # The approved intake RPC returns the idempotent row but not whether
        # this call inserted it. Keep the pre-run count explicit and do not
        # claim a precise new-vs-reused split across concurrent API instances.
        if existence_check is None or existing_checks_unavailable:
            warnings.append("The persistence RPC does not distinguish inserted rows from idempotent retries; new-versus-existing counts are unavailable.")

        run_status = "partial_success" if persistence_failures or warnings else "success"
        ledger_status = _record_discovery_run_outcome(
            ledger_repository,
            current_user=current_user,
            platform_key=platform_key,
            run_id=run_id,
            succeeded=run_status == "success",
        )
        automation_event_status = _record_agent_discovery_event(
            opportunity_repository, current_user=current_user,
            run_id=run_id, succeeded=run_status == "success",
        )
        if ledger_status == "unavailable":
            warnings.append("Discovery results were persisted, but the platform run outcome could not be recorded.")
            run_status = "partial_success"
        if automation_event_status == "unavailable":
            warnings.append("Discovery results were persisted, but the automation event could not be recorded.")
            run_status = "partial_success"

        return {
            "platform_key": platform_key,
            "source_name": result.source_name,
            "run_mode": "automated",
            "records_examined": records_examined,
            "records_extracted": len(valid_projects),
            "records_normalized": len(valid_projects),
            "records_queued_for_review": len(queued_ids),
            "records_classifier_irrelevant": len([project for project in valid_projects if not project.is_relevant]),
            "records_classifier_relevant": len([project for project in valid_projects if project.is_relevant]),
            "records_keyword_classifier_irrelevant": len([project for project in valid_projects if not project.is_relevant]),
            "records_keyword_classifier_relevant": len([project for project in valid_projects if project.is_relevant]),
            "records_relevant": relevance_counts["relevant"],
            "records_irrelevant": relevance_counts["irrelevant"],
            "records_relevance_pending": relevance_counts["pending"],
            "records_expired_or_closed": sum(listing_is_closed_or_expired(project) for project in valid_projects),
            "records_existing_before_run": existing_before_run,
            "records_existing_count_available": existence_check is not None and existing_checks_unavailable == 0,
            "records_persistence_succeeded": len(queued_ids),
            "records_screened": sum(eligibility_counts.values()),
            "records_eligibility_eligible": eligibility_counts["eligible"],
            "records_eligibility_ineligible": eligibility_counts["ineligible"],
            "records_eligibility_pending": eligibility_counts["pending"],
            "records_qualification_approved": qualification_counts["approved"],
            "records_qualification_rejected": qualification_counts["rejected"],
            "records_qualification_pending": qualification_counts["pending"],
            "records_qualification_persisted": qualification_persisted,
            "records_qualification_existing_preserved": qualification_preserved,
            "records_qualification_persistence_failed": qualification_persistence_failures,
            "records_automatically_promoted": promoted_count,
            "automatic_qualification_available": automatic_gate_enabled,
            "automatic_qualification_unavailable_reason": automatic_gate_reason,
            "records_matching_filters": sum(
                not listing_is_closed_or_expired(project)
                and matches_discovery_filters(
                    project,
                    project_category=payload.project_category,
                    technology=payload.technology,
                    minimum_budget=payload.minimum_budget,
                    minimum_budget_inclusive=payload.minimum_budget_inclusive,
                    maximum_budget=payload.maximum_budget,
                    maximum_budget_inclusive=payload.maximum_budget_inclusive,
                    budget_currency=payload.budget_currency,
                ) for project in persisted_projects
            ),
            "filters_applied_after_persistence": True,
            "applied_filters": {
                "technology": payload.technology,
                "project_category": payload.project_category,
                "minimum_budget": payload.minimum_budget,
                "minimum_budget_inclusive": payload.minimum_budget_inclusive,
                "maximum_budget": payload.maximum_budget,
                "maximum_budget_inclusive": payload.maximum_budget_inclusive,
                "budget_currency": payload.budget_currency.upper() if payload.budget_currency else None,
            },
            "records_skipped_duplicate_existing": existing_before_run,
            "records_newly_persisted": None,
            "records_skipped_invalid": skipped_invalid_record + missing_url_count + invalid_url_count,
            "records_skipped_invalid_record": skipped_invalid_record,
            "records_skipped_missing_url": missing_url_count,
            "records_skipped_invalid_url": invalid_url_count,
            "records_skipped_duplicate_in_batch": result.skipped_duplicate_in_batch,
            "records_persistence_failed": persistence_failures,
            "run_status": run_status,
            "outcome_ledger_status": ledger_status,
            "automation_event_status": automation_event_status,
            "review_status": "pending_review",
            "qualification_status": (
                "persisted" if qualification_persisted or qualification_preserved
                else "screened_pending_persistence"
            ),
            "manual_intake_ids": queued_ids,
            "queued_opportunities": queued_records,
            "warnings": warnings,
        }
    finally:
        _automated_discovery_lock.release()
