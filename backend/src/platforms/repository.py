"""Organization-scoped persistence for platform events and manual intake."""

import hashlib
import uuid
from typing import Any, Iterable

from src.extraction_schema import ExtractedProject
from src.normalization import canonicalize_generic_url
from src.platforms.models import PlatformPerformanceMetrics


PLATFORM_EVENTS_TABLE = "organization_platform_events"
PLATFORM_RECORD_RPC = "record_organization_platform_event"
PLATFORM_METRICS_RPC = "get_organization_platform_metrics"
PLATFORM_KEYS = frozenset(
    {
        "upwork",
        "freelancer_com",
        "peopleperhour",
        "guru",
        "malt",
        "truelancer",
        "himalayas",
    }
)

EVENT_FIELD_MAP = {
    "opportunity_discovered": "opportunities_discovered",
    "manual_opportunity_ingested": "opportunities_discovered",
    "qualified_opportunity": "qualified_opportunities",
    "client_reply": "client_replies",
    "proposal_submitted": "proposals_submitted",
    "successful_negotiation": "successful_negotiations",
    "won_deal": "won_deals",
    "run_succeeded": "successful_runs",
    "run_failed": "failed_runs",
}

_DUPLICATE_MARKERS = (
    "23505",
    "duplicate key",
    "unique constraint",
)

_METRIC_FIELDS = (
    "opportunities_discovered",
    "qualified_opportunities",
    "client_replies",
    "proposals_submitted",
    "successful_negotiations",
    "won_deals",
    "successful_runs",
    "failed_runs",
)


class PlatformRepositoryError(RuntimeError):
    """Raised when platform persistence is unavailable or returns invalid data."""


class PlatformIdempotencyConflict(PlatformRepositoryError):
    """An idempotency key was reused for a different event payload."""


def _require_uuid(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Valid {field_name} is required.")
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"Valid {field_name} is required.") from exc


def _validate_idempotency_key(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 128
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("A valid idempotency key is required.")
    return value.strip()


def _is_duplicate_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _DUPLICATE_MARKERS)


class PlatformRepository:
    """Append-only platform persistence with explicit organization scoping."""

    def __init__(self, supabase_client: Any):
        if (
            supabase_client is None
            or not callable(getattr(supabase_client, "table", None))
            or not callable(getattr(supabase_client, "rpc", None))
        ):
            raise ValueError("A valid Supabase client is required.")
        self._client = supabase_client

    def record_outcome(
        self,
        *,
        organization_id: str,
        actor_id: str,
        platform_key: str,
        event_type: str,
        count: int,
        idempotency_key: str,
    ) -> None:
        org_id = _require_uuid(organization_id, "organization_id")
        user_id = _require_uuid(actor_id, "actor_id")
        key = _validate_idempotency_key(idempotency_key)
        if event_type not in EVENT_FIELD_MAP or event_type == "manual_opportunity_ingested":
            raise ValueError("Unsupported platform outcome event.")
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise ValueError("count must be a positive integer.")
        if not isinstance(platform_key, str) or platform_key not in PLATFORM_KEYS:
            raise ValueError("A valid platform_key is required.")

        self._insert_event(
            {
                "organization_id": org_id,
                "platform_key": platform_key,
                "event_type": event_type,
                "event_count": count,
                "actor_id": user_id,
                "idempotency_key": key,
                "payload": None,
            }
        )

    def record_manual_intake(
        self,
        *,
        organization_id: str,
        actor_id: str,
        platform_key: str,
        intake_id: str,
    ) -> bool:
        """Append an idempotent count after the private intake RPC succeeds."""
        org_id = _require_uuid(organization_id, "organization_id")
        user_id = _require_uuid(actor_id, "actor_id")
        private_intake_id = _require_uuid(intake_id, "intake_id")
        if not isinstance(platform_key, str) or platform_key not in PLATFORM_KEYS:
            raise ValueError("A valid platform_key is required.")
        return self._insert_event({
            "organization_id": org_id,
            "platform_key": platform_key,
            "event_type": "manual_opportunity_ingested",
            "event_count": 1,
            "actor_id": user_id,
            "idempotency_key": f"private-intake:{private_intake_id}",
            "payload": None,
        })

    def persist_manual_ingestions(
        self,
        *,
        organization_id: str,
        actor_id: str,
        platform_key: str,
        projects: Iterable[ExtractedProject],
    ) -> tuple[list[ExtractedProject], int]:
        org_id = _require_uuid(organization_id, "organization_id")
        user_id = _require_uuid(actor_id, "actor_id")
        if not isinstance(platform_key, str) or platform_key not in PLATFORM_KEYS:
            raise ValueError("A valid platform_key is required.")

        persisted: list[ExtractedProject] = []
        duplicate_count = 0
        for project in projects:
            if not isinstance(project, ExtractedProject) or not project.original_url:
                raise ValueError("A valid opportunity with an HTTP URL is required.")
            canonical_url = canonicalize_generic_url(project.original_url)
            if canonical_url is None:
                raise ValueError("A valid opportunity with an HTTP URL is required.")
            idempotency_key = hashlib.sha256(
                canonical_url.encode("utf-8")
            ).hexdigest()
            inserted = self._insert_event(
                {
                    "organization_id": org_id,
                    "platform_key": platform_key,
                    "event_type": "manual_opportunity_ingested",
                    "event_count": 1,
                    "actor_id": user_id,
                    "idempotency_key": idempotency_key,
                    "payload": None,
                }
            )
            if inserted:
                persisted.append(project)
            else:
                duplicate_count += 1
        return persisted, duplicate_count

    def get_metrics(self, organization_id: str) -> list[PlatformPerformanceMetrics]:
        org_id = _require_uuid(organization_id, "organization_id")
        try:
            response = self._client.rpc(
                PLATFORM_METRICS_RPC,
                {"p_organization_id": org_id},
            ).execute()
            error = getattr(response, "error", None)
            if error:
                raise RuntimeError(str(error))
            rows = response.data
        except Exception as exc:
            raise PlatformRepositoryError(
                "Platform persistence is unavailable."
            ) from exc

        if not isinstance(rows, list):
            raise PlatformRepositoryError("Platform metrics returned invalid data.")

        metrics: list[PlatformPerformanceMetrics] = []
        seen_platforms: set[str] = set()
        for row in rows:
            if (
                not isinstance(row, dict)
                or str(row.get("organization_id") or "") != org_id
                or not isinstance(row.get("platform_key"), str)
                or row.get("platform_key") not in PLATFORM_KEYS
                or row.get("platform_key") in seen_platforms
            ):
                raise PlatformRepositoryError("Platform metrics returned invalid data.")

            seen_platforms.add(row["platform_key"])
            values: dict[str, int] = {}
            for field in _METRIC_FIELDS:
                value = row.get(field)
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    raise PlatformRepositoryError("Platform metrics returned invalid data.")
                values[field] = value
            metrics.append(
                PlatformPerformanceMetrics(
                    platform_key=row["platform_key"],
                    **values,
                )
            )
        return metrics

    def _insert_event(self, payload: dict[str, Any]) -> bool:
        try:
            response = self._client.rpc(PLATFORM_RECORD_RPC, {
                "p_organization_id": payload["organization_id"],
                "p_actor_id": payload["actor_id"],
                "p_platform_key": payload["platform_key"],
                "p_event_type": payload["event_type"],
                "p_event_count": payload["event_count"],
                "p_idempotency_key": payload["idempotency_key"],
            }).execute()
            error = getattr(response, "error", None)
            if error:
                message = str(getattr(error, "message", "") or error).lower()
                if "platform_event_idempotency_conflict" in message:
                    raise PlatformIdempotencyConflict("The idempotency key is already used by a different event.")
                raise RuntimeError("Platform event persistence failed.")
            result = getattr(response, "data", None)
            if isinstance(result, list) and len(result) == 1:
                result = result[0]
            if isinstance(result, dict):
                result = result.get("inserted")
            if not isinstance(result, bool):
                raise PlatformRepositoryError("Platform event persistence returned invalid data.")
            return result
        except Exception as exc:
            if isinstance(exc, (PlatformRepositoryError, PlatformIdempotencyConflict)):
                raise
            message = str(getattr(exc, "message", "") or exc).lower()
            if "platform_event_idempotency_conflict" in message:
                raise PlatformIdempotencyConflict("The idempotency key is already used by a different event.") from None
            raise PlatformRepositoryError(
                "Platform persistence is unavailable."
            ) from exc
