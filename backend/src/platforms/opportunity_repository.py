"""Organization-scoped repositories for canonical opportunities and private manual intake.

This module is intentionally not exposed by an HTTP router.  Production calls
must provide identities resolved by verified authentication membership context.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Any, Iterable
import uuid
import re
from urllib.parse import urlsplit

from ..extraction_schema import ExtractedProject
from ..normalization import canonicalize_generic_url
from ..truelancer_parser import canonicalize_url as canonicalize_truelancer_listing_url
from ..business_ops.context import TrustedBusinessContext


MANUAL_INTAKE_TABLE = "manual_opportunity_intakes"
ASSOCIATION_TABLE = "organization_opportunity_associations"
AUDIT_TABLE = "manual_opportunity_audit_events"
PROJECTS_TABLE = "projects"
UNLINKED_INTAKE_RETENTION_DAYS = 90


class OpportunityRepositoryError(RuntimeError):
    """Raised when opportunity persistence is unavailable or invalid."""


class OpportunityConflictError(OpportunityRepositoryError):
    """Raised when an idempotency or configuration-version conflict occurs."""


def _require_uuid(value: str, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Valid {field_name} is required.")
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError) as exc:
        raise ValueError(f"Valid {field_name} is required.") from exc


def _require_active_admin(role: str) -> None:
    if role != "admin":
        raise ValueError("Organization Admin authorization is required.")


def _require_verified_active_membership(
    *,
    membership_status: str,
    organization_status: str,
) -> None:
    if membership_status != "active":
        raise ValueError("A verified active organization membership is required.")
    if organization_status != "active":
        raise ValueError("A verified active organization is required.")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _sanitize_free_text(value: str | None) -> str | None:
    if not isinstance(value, str):
        return value
    sanitized = re.sub(
        r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
        "[email removed]",
        value,
        flags=re.IGNORECASE,
    )
    return re.sub(
        r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)",
        "[phone removed]",
        sanitized,
    )


def _sanitize_canonical_project(project: ExtractedProject) -> dict[str, Any]:
    """Build the public canonical field allowlist.

    Client and contact fields are deliberately excluded.
    """
    canonical_url = canonicalize_generic_url(project.original_url or "")
    if canonical_url is None:
        raise ValueError("A valid opportunity URL is required.")
    if not isinstance(project.title, str) or not project.title.strip():
        raise ValueError("A valid opportunity title is required.")

    return {
        "title": project.title.strip(),
        "original_url": canonical_url,
        "description": _sanitize_free_text(project.description),
        "budget": project.budget,
        "currency": project.currency,
        "posted_date": project.posted_date,
        "deadline": project.deadline,
        "required_technologies": list(project.technologies or []),
        "project_type": project.project_type,
        "location": project.location,
        "category": project.category,
        "confidence_score": project.confidence_score,
        "pricing_type": project.pricing_type,
        "availability": project.availability,
    }


def _sanitize_intake(project: ExtractedProject) -> dict[str, Any]:
    """Build the private unapproved manual-intake allowlist."""
    allowed = _sanitize_canonical_project(project)
    allowed.pop("confidence_score", None)
    return allowed


class OpportunityRepository:
    """Persistent, organization-scoped canonical opportunity and intake operations."""

    def __init__(self, supabase_client: Any):
        if (
            supabase_client is None
            or not callable(getattr(supabase_client, "table", None))
        ):
            raise ValueError("A valid Supabase client is required.")
        self._client = supabase_client

    def submit_manual_intake(
        self,
        *,
        organization_id: str,
        actor_id: str,
        role: str,
        project: ExtractedProject,
        membership_status: str,
        organization_status: str,
        submitted_at: datetime | None = None,
    ) -> dict[str, Any]:
        org_id = _require_uuid(organization_id, "organization_id")
        submitter_id = _require_uuid(actor_id, "actor_id")
        _require_verified_active_membership(
            membership_status=membership_status,
            organization_status=organization_status,
        )
        if role not in {"admin", "employee", "team_manager", "viewer"}:
            raise ValueError("A valid organization role is required.")
        if role not in {"admin", "employee", "team_manager"}:
            raise ValueError("Organization Viewer cannot submit manual intake.")

        submitted = submitted_at or _utc_now()
        if submitted.tzinfo is None:
            submitted = submitted.replace(tzinfo=timezone.utc)
        submitted = submitted.astimezone(timezone.utc)
        expires = submitted + timedelta(days=UNLINKED_INTAKE_RETENTION_DAYS)
        sanitized = _sanitize_intake(project)
        canonical_url = canonicalize_generic_url(project.original_url or "")
        row = {
            "organization_id": org_id,
            "submitted_by": submitter_id,
            "status": "pending_review",
            "submitted_at": submitted.isoformat(),
            "expires_at": expires.isoformat(),
            "canonical_url_hash": sha256(canonical_url.encode("utf-8")).hexdigest(),
            "payload": sanitized,
        }
        try:
            response = (
                self._client.table(MANUAL_INTAKE_TABLE)
                .insert(row)
                .execute()
            )
            if getattr(response, "error", None):
                raise RuntimeError(str(response.error))
            data = response.data
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Opportunity intake persistence is unavailable."
            ) from exc
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise OpportunityRepositoryError("Opportunity intake returned invalid data.")
        submitted_row = deepcopy(data[0])
        try:
            audit_response = (
                self._client.table(AUDIT_TABLE)
                .insert({
                    "organization_id": org_id,
                    "manual_intake_id": submitted_row["id"],
                    "actor_id": submitter_id,
                    "action": "submitted",
                    "canonical_project_id": None,
                    "deleted_at": None,
                })
                .execute()
            )
            if getattr(audit_response, "error", None):
                raise RuntimeError(str(audit_response.error))
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Opportunity intake audit persistence is unavailable."
            ) from exc
        return submitted_row

    def list_manual_intakes(
        self,
        *,
        organization_id: str,
        actor_id: str,
        role: str,
        membership_status: str,
        organization_status: str,
    ) -> list[dict[str, Any]]:
        org_id = _require_uuid(organization_id, "organization_id")
        user_id = _require_uuid(actor_id, "actor_id")
        _require_verified_active_membership(
            membership_status=membership_status,
            organization_status=organization_status,
        )
        if role not in {"admin", "employee", "team_manager", "viewer"}:
            raise ValueError("A valid organization role is required.")
        if role == "viewer":
            raise ValueError("Organization Viewer cannot view raw manual intake.")
        try:
            query = (
                self._client.table(MANUAL_INTAKE_TABLE)
                .select("*")
                .eq("organization_id", org_id)
                .eq("status", "pending_review")
            )
            if role != "admin":
                query = query.eq("submitted_by", user_id)
            response = query.execute()
            if getattr(response, "error", None):
                raise RuntimeError(str(response.error))
            rows = response.data
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Opportunity intake retrieval is unavailable."
            ) from exc
        if not isinstance(rows, list):
            raise OpportunityRepositoryError("Opportunity intake returned invalid data.")
        return [deepcopy(row) for row in rows if isinstance(row, dict)
                and row.get("organization_id") == org_id
                and (role == "admin" or row.get("submitted_by") == user_id)]

    def find_public_canonical_matches(
        self,
        *,
        organization_id: str,
        canonical_url: str,
        membership_status: str,
        organization_status: str,
    ) -> list[dict[str, Any]]:
        """Find public canonical matches without reading another tenant's private intake."""
        _require_uuid(organization_id, "organization_id")
        _require_verified_active_membership(
            membership_status=membership_status,
            organization_status=organization_status,
        )
        normalized = canonicalize_generic_url(canonical_url)
        if normalized is None:
            raise ValueError("A valid opportunity URL is required.")
        try:
            response = (
                self._client.table(PROJECTS_TABLE)
                .select("id,title,original_url,project_type,category")
                .eq("original_url", normalized)
                .execute()
            )
            if getattr(response, "error", None):
                raise RuntimeError(str(response.error))
            rows = response.data
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Canonical opportunity lookup is unavailable."
            ) from exc
        if not isinstance(rows, list):
            raise OpportunityRepositoryError("Canonical opportunity lookup returned invalid data.")
        return [deepcopy(row) for row in rows if isinstance(row, dict)]

    def link_manual_intake_to_canonical(
        self,
        *,
        organization_id: str,
        actor_id: str,
        role: str,
        intake_id: str,
        canonical_project_id: str,
        membership_status: str,
        organization_status: str,
    ) -> dict[str, Any]:
        _require_uuid(organization_id, "organization_id")
        _require_uuid(actor_id, "actor_id")
        _require_uuid(intake_id, "intake_id")
        _require_uuid(canonical_project_id, "canonical_project_id")
        _require_verified_active_membership(
            membership_status=membership_status,
            organization_status=organization_status,
        )
        _require_active_admin(role)
        key = (
            organization_id,
            canonical_project_id,
        )
        row = {
            "organization_id": organization_id,
            "canonical_project_id": canonical_project_id,
            "linked_by": actor_id,
            "qualifying_status": "approved",
            "idempotency_key": sha256(
                f"{key[0]}:{key[1]}".encode("utf-8")
            ).hexdigest(),
        }
        try:
            intake = (
                self._client.table(MANUAL_INTAKE_TABLE)
                .select("id,organization_id,status")
                .eq("id", intake_id)
                .eq("organization_id", organization_id)
                .limit(1)
                .execute()
            )
            if getattr(intake, "error", None):
                raise RuntimeError(str(intake.error))
            if (
                not isinstance(intake.data, list)
                or len(intake.data) != 1
                or not isinstance(intake.data[0], dict)
                or intake.data[0].get("organization_id") != organization_id
                or intake.data[0].get("status") not in {"pending_review", "linked"}
            ):
                raise ValueError("The organization-scoped manual intake was not found.")
            if (
                intake.data[0].get("status") == "linked"
                and intake.data[0].get("linked_canonical_project_id")
                != canonical_project_id
            ):
                raise ValueError("The manual intake is linked to a different opportunity.")

            canonical = (
                self._client.table(PROJECTS_TABLE)
                .select("id,organization_id,idempotency_key")
                .eq("id", canonical_project_id)
                .limit(1)
                .execute()
            )
            if getattr(canonical, "error", None):
                raise RuntimeError(str(canonical.error))
            if (
                not isinstance(canonical.data, list)
                or len(canonical.data) != 1
                or canonical.data[0].get("id") != canonical_project_id
            ):
                raise ValueError("The canonical opportunity was not found.")

            existing = (
                self._client.table(ASSOCIATION_TABLE)
                .select("*")
                .eq("organization_id", organization_id)
                .eq("canonical_project_id", canonical_project_id)
                .limit(1)
                .execute()
            )
            if getattr(existing, "error", None):
                raise RuntimeError(str(existing.error))
            if existing.data:
                association = existing.data[0]
            else:
                response = (
                    self._client.table(ASSOCIATION_TABLE)
                    .insert(row)
                    .execute()
                )
                if getattr(response, "error", None):
                    raise RuntimeError(str(response.error))
                if not isinstance(response.data, list) or not response.data:
                    raise RuntimeError("association insert returned no row")
                association = response.data[0]
                audit = {
                    "organization_id": organization_id,
                    "manual_intake_id": intake_id,
                    "actor_id": actor_id,
                    "action": "linked_to_canonical",
                    "canonical_project_id": canonical_project_id,
                }
                audit_response = (
                    self._client.table(AUDIT_TABLE)
                    .insert(audit)
                    .execute()
                )
                if getattr(audit_response, "error", None):
                    raise RuntimeError(str(audit_response.error))

                update_response = (
                    self._client.table(MANUAL_INTAKE_TABLE)
                    .update({
                        "status": "linked",
                        "linked_canonical_project_id": canonical_project_id,
                    })
                    .eq("id", intake_id)
                    .eq("organization_id", organization_id)
                    .execute()
                )
                if getattr(update_response, "error", None):
                    raise RuntimeError(str(update_response.error))
        except ValueError:
            raise
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Canonical opportunity linking is unavailable."
            ) from exc
        return deepcopy(association)

    def list_audit_events(
        self,
        *,
        organization_id: str,
        actor_id: str,
        role: str,
        membership_status: str,
        organization_status: str,
    ) -> list[dict[str, Any]]:
        org_id = _require_uuid(organization_id, "organization_id")
        _require_uuid(actor_id, "actor_id")
        _require_verified_active_membership(
            membership_status=membership_status,
            organization_status=organization_status,
        )
        _require_active_admin(role)
        try:
            response = (
                self._client.table(AUDIT_TABLE)
                .select("*")
                .eq("organization_id", org_id)
                .execute()
            )
            if getattr(response, "error", None):
                raise RuntimeError(str(response.error))
            rows = response.data
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Opportunity audit retrieval is unavailable."
            ) from exc
        if not isinstance(rows, list):
            raise OpportunityRepositoryError("Opportunity audit returned invalid data.")
        return [
            deepcopy(row)
            for row in rows
            if isinstance(row, dict) and row.get("organization_id") == org_id
        ]

    def cleanup_expired_intakes(
        self,
        *,
        organization_id: str,
        actor_id: str,
        role: str,
        membership_status: str,
        organization_status: str,
        now: datetime | None = None,
    ) -> int:
        org_id = _require_uuid(organization_id, "organization_id")
        _require_uuid(actor_id, "actor_id")
        _require_verified_active_membership(
            membership_status=membership_status,
            organization_status=organization_status,
        )
        _require_active_admin(role)
        cutoff = now or _utc_now()
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=timezone.utc)
        cutoff = cutoff.astimezone(timezone.utc)
        deleted = 0
        try:
            response = (
                self._client.table(MANUAL_INTAKE_TABLE)
                .select("id,organization_id,submitted_at,expires_at")
                .eq("organization_id", org_id)
                .eq("status", "pending_review")
                .execute()
            )
            if getattr(response, "error", None):
                raise RuntimeError(str(response.error))
            rows = response.data if isinstance(response.data, list) else []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                expires_at = row.get("expires_at")
                if not isinstance(expires_at, str):
                    continue
                try:
                    expires = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                except ValueError:
                    continue
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                if expires <= cutoff:
                    audit = {
                        "organization_id": org_id,
                        "manual_intake_id": row["id"],
                        "actor_id": actor_id,
                        "action": "deleted_after_retention",
                        "canonical_project_id": None,
                        "deleted_at": cutoff.isoformat(),
                    }
                    audit_response = (
                        self._client.table(AUDIT_TABLE).insert(audit).execute()
                    )
                    if getattr(audit_response, "error", None):
                        raise RuntimeError(str(audit_response.error))
                    delete_response = (
                        self._client.table(MANUAL_INTAKE_TABLE)
                        .delete()
                        .eq("id", row["id"])
                        .eq("organization_id", org_id)
                        .eq("status", "pending_review")
                        .execute()
                    )
                    if getattr(delete_response, "error", None):
                        raise RuntimeError(str(delete_response.error))
                    deleted += 1
        except Exception as exc:
            raise OpportunityRepositoryError(
                "Opportunity intake retention cleanup is unavailable."
            ) from exc
        return deleted


class TrustedSupabaseOpportunityRepository:
    """Organization-bound adapter using verified context and atomic RPC writes.

    This repository is not registered in the main HTTP application. Mutations
    use the candidate RPCs in migration 20261207_04; caller-provided identity,
    role, and tenant values are never accepted.
    """

    is_persistent = True

    def __init__(self, client: Any, context: TrustedBusinessContext):
        if (client is None or not callable(getattr(client, "table", None))
                or not callable(getattr(client, "rpc", None))):
            raise ValueError("An injected Supabase-compatible client is required.")
        if not isinstance(context, TrustedBusinessContext):
            raise ValueError("Verified organization membership context is required.")
        self._client = client
        self.context = context
        self.organization_id = context.organization_id
        self.bound_organization_id = context.organization_id

    def _rpc(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.rpc(name, params).execute()
            error = getattr(response, "error", None)
            if error is not None:
                code = error.get("code") if isinstance(error, dict) else getattr(error, "code", None)
                if str(code) in {"40001", "23505"} or (
                    name == "manually_approve_opportunity" and str(code) == "23514"
                ):
                    raise OpportunityConflictError("The qualification request conflicts with a newer version or prior request.")
                if name == "manually_approve_opportunity" and str(code) == "42501":
                    raise PermissionError("An active organization Admin membership is required.")
                raise RuntimeError("database RPC failed")
            data = getattr(response, "data", None)
            if isinstance(data, list):
                if len(data) != 1:
                    raise RuntimeError("database RPC returned an invalid row count")
                data = data[0]
            if not isinstance(data, dict):
                raise RuntimeError("database RPC returned an invalid result")
            if data.get("organization_id") != self.context.organization_id:
                raise RuntimeError("database RPC returned a row outside the bound organization")
            return deepcopy(data)
        except OpportunityConflictError:
            raise
        except Exception as exc:
            # supabase-py/PostgREST can raise APIError directly from execute()
            # instead of returning it in response.error. Preserve the database
            # conflict contract in both cases so callers return HTTP 409 rather
            # than disguising an idempotency/version conflict as 503.
            code = getattr(exc, "code", None)
            if str(code) in {"40001", "23505"} or (
                name == "manually_approve_opportunity" and str(code) == "23514"
            ):
                raise OpportunityConflictError(
                    "The qualification request conflicts with a newer version or prior request."
                ) from None
            if name == "manually_approve_opportunity" and str(code) == "42501":
                raise PermissionError("An active organization Admin membership is required.") from None
            raise OpportunityRepositoryError("Organization-scoped opportunity persistence is unavailable.") from exc

    def submit_manual_intake(self, project: ExtractedProject, *, idempotency_key: str) -> dict[str, Any]:
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot submit manual opportunity intake.")
        if not idempotency_key or not idempotency_key.strip():
            raise ValueError("An idempotency key is required.")
        payload = _sanitize_intake(project)
        canonical_url = canonicalize_generic_url(project.original_url or "")
        if canonical_url is None:
            raise ValueError("A valid opportunity URL is required.")
        return self._rpc("submit_manual_opportunity_intake", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_idempotency_key": idempotency_key.strip(),
            "p_canonical_url_hash": sha256(canonical_url.encode("utf-8")).hexdigest(),
            "p_payload": payload,
        })

    def submit_automated_intake(
        self, project: ExtractedProject, *, source_key: str
    ) -> dict[str, Any]:
        """Queue any safely normalized automated listing privately for review.

        The approved persistence contract provides only an organization-owned,
        pending-review intake RPC. It does not publish a canonical opportunity
        or mark it commercially qualified. Keep source provenance and classifier
        confidence in the JSON payload while preserving the existing allowlist.
        Company relevance and qualification are separate downstream review
        states and never determine whether a valid listing is stored.
        """
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required for automated discovery.")
        source_hosts = {
            "himalayas": {"himalayas.app", "www.himalayas.app"},
            "truelancer": {"truelancer.com", "www.truelancer.com"},
        }
        if source_key not in source_hosts:
            raise ValueError("Automated persistence is not enabled for this source.")
        if not isinstance(project, ExtractedProject):
            raise ValueError("A normalized extracted listing is required.")
        canonical_url = (
            canonicalize_truelancer_listing_url(project.original_url or "")
            if source_key == "truelancer"
            else canonicalize_generic_url(project.original_url or "")
        )
        if canonical_url is None:
            raise ValueError("A valid listing URL is required.")
        try:
            destination = urlsplit(project.original_url or "")
            if (
                destination.scheme != "https"
                or destination.hostname not in source_hosts[source_key]
                or destination.username is not None
                or destination.password is not None
                or destination.port not in (None, 443)
                or destination.fragment
            ):
                raise ValueError("A valid listing URL for the configured platform is required.")
        except ValueError as exc:
            raise ValueError("A valid listing URL for the configured platform is required.") from exc
        key_material = "\n".join((
            self.context.organization_id,
            source_key,
            canonical_url,
        ))
        idempotency_key = sha256(key_material.encode("utf-8")).hexdigest()
        payload = _sanitize_intake(project)
        payload.update({
            # Preserve the source URL for review; canonicalization is used only
            # for private tenant deduplication.
            "original_url": project.original_url.strip(),
            "source_key": source_key,
            "source_name": project.source_name,
            "discovery_mode": "automated",
            # Classifier confidence is intentionally not a commercial score.
            "classification_confidence": project.confidence_score,
            "legacy_classifier_relevant": project.is_relevant,
            "eligibility_status": "not_evaluated",
            "qualification_status": "not_evaluated",
            "is_assignable": False,
        })
        if source_key == "truelancer":
            payload["discovery_provider"] = "scraperapi"
        return self._rpc("submit_manual_opportunity_intake", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_idempotency_key": idempotency_key,
            "p_canonical_url_hash": sha256(canonical_url.encode("utf-8")).hexdigest(),
            "p_payload": payload,
        })

    def automated_intake_exists(
        self, project: ExtractedProject, *, source_key: str
    ) -> bool | None:
        """Best-effort pre-run duplicate count; the atomic RPC remains authoritative.

        ``None`` means the read was unavailable. It never weakens the RPC's
        tenant-scoped idempotency guarantee or blocks persistence.
        """
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required for automated discovery.")
        if source_key not in {"truelancer", "himalayas"}:
            raise ValueError("Automated persistence is not enabled for this source.")
        canonical_url = (
            canonicalize_truelancer_listing_url(project.original_url or "")
            if source_key == "truelancer"
            else canonicalize_generic_url(project.original_url or "")
        )
        if canonical_url is None:
            raise ValueError("A valid listing URL is required.")
        key_material = "\n".join((self.context.organization_id, source_key, canonical_url))
        idempotency_key = sha256(key_material.encode("utf-8")).hexdigest()
        try:
            response = (
                self._client.table(MANUAL_INTAKE_TABLE)
                .select("id,organization_id,idempotency_key")
                .eq("organization_id", self.context.organization_id)
                .eq("idempotency_key", idempotency_key)
                .limit(1)
                .execute()
            )
            if getattr(response, "error", None) is not None:
                return None
            rows = getattr(response, "data", None)
            if not isinstance(rows, list):
                return None
            return any(
                isinstance(row, dict)
                and row.get("id")
                and row.get("organization_id") == self.context.organization_id
                and row.get("idempotency_key") == idempotency_key
                for row in rows
            )
        except Exception:
            return None

    def record_automation_discovery_outcome(self, *, run_id: str, succeeded: bool) -> dict[str, Any]:
        """Append one tenant-bound discovery outcome to the durable agent event ledger.

        This is gated at the caller until the separately reviewed outbox
        migration is installed. It records only the run reference, never listing
        text or provider data.
        """
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required for discovery outcomes.")
        if not isinstance(run_id, str) or not run_id or len(run_id) > 200:
            raise ValueError("A bounded discovery run identifier is required.")
        return self._rpc("emit_agent_automation_event", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_event_type": "discovery.completed" if succeeded else "discovery.failed",
            "p_record_reference": run_id,
            "p_idempotency_key": f"discovery-run:{run_id}:{'succeeded' if succeeded else 'failed'}",
        })

    def list_manual_intakes(self, *, limit: int = 100) -> list[dict[str, Any]]:
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot view unreviewed manual intake.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Private intake limit must be between 1 and 100.")
        try:
            query = (self._client.table(MANUAL_INTAKE_TABLE).select("*")
                     .eq("organization_id", self.context.organization_id)
                     .eq("status", "pending_review"))
            if self.context.role != "admin":
                query = query.eq("submitted_by", self.context.user_id)
            response = query.limit(limit).execute()
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            if any(not isinstance(row, dict) for row in rows):
                raise RuntimeError("database returned malformed intake rows")
            result = [deepcopy(row) for row in rows]
            if any(row.get("organization_id") != self.context.organization_id
                   or (self.context.role != "admin" and row.get("submitted_by") != self.context.user_id)
                   for row in result):
                raise RuntimeError("database returned an unauthorized intake")
            return result
        except Exception as exc:
            raise OpportunityRepositoryError("Organization-scoped manual intake retrieval is unavailable.") from exc

    def get_manual_intake_sources(self, intake_ids: list[str]) -> list[dict[str, Any]]:
        """Read bounded, role-scoped intake citations for assistant history."""
        if self.context.role == "viewer":
            raise PermissionError("Viewers cannot access private intake sources.")
        if not isinstance(intake_ids, list) or not 1 <= len(intake_ids) <= 10 or any(
            not isinstance(value, str) or not value.strip() for value in intake_ids
        ):
            raise ValueError("A bounded intake source list is required.")
        try:
            query = (self._client.table(MANUAL_INTAKE_TABLE)
                     .select("id,organization_id,submitted_by,status,payload")
                     .eq("organization_id", self.context.organization_id)
                     .in_("id", list(dict.fromkeys(intake_ids))))
            if self.context.role != "admin":
                query = query.eq("submitted_by", self.context.user_id)
            response = query.execute()
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            if any(not isinstance(row, dict)
                   or row.get("organization_id") != self.context.organization_id
                   or (self.context.role != "admin" and row.get("submitted_by") != self.context.user_id)
                   for row in rows):
                raise RuntimeError("database returned an unauthorized intake source")
            return [deepcopy(row) for row in rows]
        except Exception as exc:
            raise OpportunityRepositoryError("Private intake source hydration is unavailable.") from exc

    def list_associations(self, *, qualifying_status: str | None = None) -> list[dict[str, Any]]:
        if qualifying_status not in {None, "pending", "approved", "rejected"}:
            raise ValueError("A supported qualification status is required.")
        try:
            query = self._client.table(ASSOCIATION_TABLE).select("*").eq(
                "organization_id", self.context.organization_id
            )
            if qualifying_status is not None:
                query = query.eq("qualifying_status", qualifying_status)
            response = query.execute()
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            if any(not isinstance(row, dict) for row in rows):
                raise RuntimeError("database returned malformed association rows")
            result = [deepcopy(row) for row in rows]
            if any(row.get("organization_id") != self.context.organization_id for row in result):
                raise RuntimeError("database returned a row outside the bound organization")
            return result
        except Exception as exc:
            raise OpportunityRepositoryError("Organization-scoped opportunity listing is unavailable.") from exc

    def get_canonical_projects(self, project_ids: list[str]) -> list[dict[str, Any]]:
        if not project_ids:
            return []
        try:
            response = (self._client.table(PROJECTS_TABLE)
                .select("id,title,original_url,description,budget,currency,posted_date,deadline,required_technologies,project_type,location,category")
                .in_("id", list(dict.fromkeys(project_ids))).execute())
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            return [deepcopy(row) for row in rows if isinstance(row, dict) and row.get("id") in project_ids]
        except Exception as exc:
            raise OpportunityRepositoryError("Canonical opportunity retrieval is unavailable.") from exc

    def get_qualification_config(self) -> dict[str, Any] | None:
        """Read only this trusted organization's current scoring configuration."""
        try:
            response = (self._client.table("organization_qualification_configs")
                        .select("organization_id,version,mandatory_eligibility_rules,commercial_scoring_weights,enabled,updated_by,updated_at")
                        .eq("organization_id", self.context.organization_id).limit(1).execute())
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            if not rows:
                return None
            row = rows[0]
            if not isinstance(row, dict) or row.get("organization_id") != self.context.organization_id:
                raise RuntimeError("database returned an unauthorized configuration")
            return deepcopy(row)
        except Exception as exc:
            raise OpportunityRepositoryError("Organization qualification configuration is unavailable.") from exc

    def get_association(self, association_id: str) -> dict[str, Any] | None:
        """Read a single association under the verified organization boundary."""
        try:
            response = (self._client.table(ASSOCIATION_TABLE).select("*")
                        .eq("organization_id", self.context.organization_id)
                        .eq("id", association_id).limit(1).execute())
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            if not rows:
                return None
            row = rows[0]
            if not isinstance(row, dict) or row.get("organization_id") != self.context.organization_id:
                raise RuntimeError("database returned an unauthorized association")
            return deepcopy(row)
        except Exception as exc:
            raise OpportunityRepositoryError("Organization opportunity retrieval is unavailable.") from exc

    def list_qualification_history(
        self, association_id: str, *, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Return bounded qualification history for one association and tenant.

        This history contains organization-private decision snapshots and is
        therefore Admin-only. The explicit projection omits idempotency keys.
        """
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        association_uuid = _require_uuid(association_id, "association_id")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("History limit must be between 1 and 100.")
        if type(offset) is not int or not 0 <= offset <= 10000:
            raise ValueError("History offset is outside the supported range.")
        try:
            response = (
                self._client.table("opportunity_qualification_history")
                .select("id,organization_id,association_id,actor_id,action,before_state,after_state,created_at")
                .eq("organization_id", self.context.organization_id)
                .eq("association_id", association_uuid)
                .order("created_at", desc=True)
                .range(offset, offset + limit - 1)
                .execute()
            )
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            if any(
                not isinstance(row, dict)
                or row.get("organization_id") != self.context.organization_id
                or row.get("association_id") != association_uuid
                for row in rows
            ):
                raise RuntimeError("database returned history outside the requested tenant scope")
            return [deepcopy(row) for row in rows]
        except (PermissionError, ValueError):
            raise
        except Exception as exc:
            raise OpportunityRepositoryError("Organization qualification history is unavailable.") from exc

    def find_canonical_matches(self, canonical_url: str) -> list[dict[str, Any]]:
        """Return limited non-sensitive canonical rows for exact-URL review."""
        normalized = canonicalize_generic_url(canonical_url)
        if normalized is None:
            raise ValueError("A valid opportunity URL is required.")
        try:
            response = (self._client.table(PROJECTS_TABLE)
                        .select("id,title,original_url,project_type,category")
                        .eq("original_url", normalized).limit(5).execute())
            rows = getattr(response, "data", None)
            if getattr(response, "error", None) is not None or not isinstance(rows, list):
                raise RuntimeError("invalid database response")
            matches = [
                {key: deepcopy(row.get(key)) for key in ("id", "title", "original_url", "project_type", "category")}
                for row in rows if isinstance(row, dict)
                and row.get("original_url") == normalized and row.get("id")
            ]
            if len(matches) > 5:
                raise RuntimeError("database returned too many canonical matches")
            return matches
        except Exception as exc:
            raise OpportunityRepositoryError("Canonical opportunity matching is unavailable.") from exc

    def promote_automated_truelancer_intake(
        self, *, intake_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Admin authorization required.")

        return self._rpc(
            "promote_automated_truelancer_intake",
            {
                "p_organization_id": self.context.organization_id,
                "p_actor_id": self.context.user_id,
                "p_intake_id": _require_uuid(intake_id, "intake ID"),
                "p_idempotency_key": idempotency_key,
            },
        )

    def link_manual_intake(self, *, intake_id: str, canonical_project_id: str, idempotency_key: str) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        return self._rpc("link_manual_opportunity_intake", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_intake_id": intake_id,
            "p_canonical_project_id": canonical_project_id,
            "p_idempotency_key": idempotency_key,
        })

    def record_eligibility(self, *, association_id: str, status: str, reason: str | None, idempotency_key: str) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Admin required until verified team ownership is represented.")
        return self._rpc("record_opportunity_eligibility", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_association_id": association_id,
            "p_eligibility_status": status,
            "p_reason": reason,
            "p_idempotency_key": idempotency_key,
        })

    def record_qualification(self, *, association_id: str, status: str, score: float | None, reason: str | None, idempotency_key: str) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        return self._rpc("record_opportunity_qualification", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_association_id": association_id,
            "p_status": status,
            "p_score": score,
            "p_reason": reason,
            "p_idempotency_key": idempotency_key,
        })

    def save_qualification_config(self, *, expected_version: int, eligibility_rules: dict[str, Any], scoring_weights: dict[str, Any] | None, enabled: bool, idempotency_key: str) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        return self._rpc("save_organization_qualification_config_cas", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_expected_version": expected_version,
            "p_mandatory_eligibility_rules": eligibility_rules,
            "p_commercial_scoring_weights": scoring_weights,
            "p_enabled": enabled,
            "p_idempotency_key": idempotency_key,
        })

    def record_qualification_evaluation(self, *, association_id: str, expected_config_version: int,
                                        eligibility_status: str, score: float | None,
                                        decision: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        return self._rpc("record_opportunity_evaluation", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_association_id": association_id,
            "p_expected_config_version": expected_config_version,
            "p_eligibility_status": eligibility_status,
            "p_score": score,
            "p_decision": decision,
            "p_idempotency_key": idempotency_key,
        })

    def manually_approve_opportunity(
        self,
        *,
        association_id: str,
        justification: str,
        confirmed: bool,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Persist an Admin decision without creating a commercial score.

        Organization and reviewer identities come only from the trusted
        authenticated membership context, never from request fields.
        """
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        association_uuid = _require_uuid(association_id, "association ID")
        if confirmed is not True:
            raise ValueError("Explicit approval confirmation is required.")
        if not isinstance(justification, str) or not 20 <= len(justification.strip()) <= 2000:
            raise ValueError("A meaningful approval justification is required.")
        if not isinstance(idempotency_key, str) or not 8 <= len(idempotency_key.strip()) <= 128:
            raise ValueError("A valid approval idempotency key is required.")
        if any(ord(character) < 32 or ord(character) == 127 for character in idempotency_key):
            raise ValueError("The approval idempotency key contains invalid characters.")
        return self._rpc("manually_approve_opportunity", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_association_id": association_uuid,
            "p_justification": justification.strip(),
            "p_confirmed": True,
            "p_idempotency_key": idempotency_key.strip(),
        })

    def record_initial_qualification_evaluation(
        self,
        *,
        association_id: str,
        expected_config_version: int,
        eligibility_status: str,
        score: float | None,
        decision: dict[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Persist the first automatic evaluation without replacing review.

        The database RPC locks the association, requires an active Admin and
        refuses to overwrite any existing evaluation/history. Actor and
        organization are always taken from this repository's trusted context.
        """
        if self.context.role != "admin":
            raise PermissionError("Organization Admin authorization is required.")
        return self._rpc("record_initial_opportunity_evaluation", {
            "p_organization_id": self.context.organization_id,
            "p_actor_id": self.context.user_id,
            "p_association_id": _require_uuid(association_id, "association ID"),
            "p_expected_config_version": expected_config_version,
            "p_eligibility_status": eligibility_status,
            "p_score": score,
            "p_decision": decision,
            "p_idempotency_key": idempotency_key,
        })
