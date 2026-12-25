"""Tenant-bound domain handlers for registered assistant actions.

Handlers delegate to the existing trusted repositories and qualification
engine. This module never accepts actor, organization, role, SQL, URL-fetch or
provider-selection instructions from the model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo
from typing import Any

from ..business_ops.context import TrustedBusinessContext
from ..business_ops.assignment_service import DuplicateAssignmentError
from ..business_ops.models import (
    CommunicationChannel, ConversationStatus, DeliveryStatus, EscalationCreate,
    EscalationReason, EscalationSeverity, EscalationStatus, FollowUpCreate,
    FollowUpMode, FollowUpStatus, InboundReplyRequest, MessageKind,
    ReminderType, SendMessageRequest, TemplateType,
    FollowUpConfigUpdate,
    CounterofferActionRequest, CounterofferCreate, DealCloseRequest, DealCreate, DealHoldRequest,
    DealReopenRequest, DealResumeRequest, DealStage, DealStageUpdate, DealUpdate, NegotiationCreate, PricingApprovalRequest,
    PricingLineItemCreate, PricingRequest, ProposalActionRequest, ProposalCreate,
    ProposalMilestone, ProposalRejectRequest, ProposalUpdate, TemplatePreviewRequest,
)
from ..extraction_schema import ExtractedProject
from ..normalization import canonicalize_generic_url
from ..chat.local_intelligence import application_search_query, score_text
from ..platforms.discovery_config import (
    truelancer_discovery_readiness,
)
from ..platforms.qualification import (
    QualificationConfigurationError,
    evaluate_opportunity,
    validate_qualification_config,
)

_PENDING_QUALIFICATION_STATES = frozenset({
    "pending", "pending_review", "awaiting_qualification", "awaiting_review", "in_review",
})
_APPROVED_QUALIFICATION_STATES = frozenset({"approved", "qualified", "accepted"})
_REJECTED_QUALIFICATION_STATES = frozenset({"rejected", "disqualified", "declined", "ineligible"})


def _qualification_state(row: dict[str, Any]) -> str:
    return str(row.get("qualifying_status") or row.get("qualification_status") or "").strip().casefold()


class AgentDomainActions:
    """Request-scoped façade over existing organization-bound services."""

    def __init__(self, *, context: TrustedBusinessContext, opportunity_repository: Any,
                 assignment_service: Any = None, platform_registry: Any = None,
                 platform_outcome_repository: Any = None, communication_service: Any = None,
                 follow_up_service: Any = None, template_service: Any = None,
                 deal_service: Any = None, proposal_service: Any = None,
                 knowledge_retriever: Any = None, notification_repository: Any = None) -> None:
        self._context = context
        self._opportunities = opportunity_repository
        self._assignments = assignment_service
        self._platforms = platform_registry
        self._platform_outcomes = platform_outcome_repository
        self._communications = communication_service
        self._follow_ups = follow_up_service
        self._templates = template_service or getattr(communication_service, "template_service", None)
        self._deals = deal_service
        self._proposals = proposal_service
        self._knowledge = knowledge_retriever
        self._notifications = notification_repository

    def _assert_context(self, context: TrustedBusinessContext) -> None:
        if context != self._context:
            raise PermissionError("The action context does not match the verified membership.")

    @staticmethod
    def _bounded_limit(value: int, *, maximum: int = 20) -> int:
        if type(value) is not int or value < 1 or value > maximum:
            raise ValueError("The requested result limit is outside the supported range.")
        return value

    @staticmethod
    def _service_item(record: Any, *, title: str, status: str | None = None,
                      record_id: str | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
        if hasattr(record, "model_dump"):
            data = record.model_dump(mode="json")
        elif isinstance(record, dict):
            data = dict(record)
        else:
            data = {}
        identity = record_id or data.get("id") or data.get("project_id") or data.get("conversation_id")
        resolved_status = status or data.get("status")
        return {
            "id": str(identity)[:200] if identity else None,
            "title": str(title)[:200],
            "status": str(getattr(resolved_status, "value", resolved_status))[:80] if resolved_status else None,
            "details": details if details is not None else data,
        }

    def _require_service(self, context: TrustedBusinessContext, service: Any, label: str) -> Any:
        self._assert_context(context)
        if service is None or getattr(service, "context", None) != context:
            raise RuntimeError(f"The verified {label} service is unavailable.")
        if getattr(service, "bound_organization_id", None) != context.organization_id:
            raise PermissionError(f"The {label} service is outside the active organization.")
        return service

    @staticmethod
    def _saved_decision(association: dict[str, Any]) -> dict[str, Any]:
        value = association.get("qualification_reason")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                return {}
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _single_budget_amount(value: Any) -> float | None:
        """Compare only an unambiguous single observed amount; never convert currency."""
        if value in (None, "") or isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value) if value >= 0 else None
        numbers = re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w.])", str(value))
        if len(numbers) != 1:
            return None
        try:
            result = float(numbers[0].replace(",", ""))
        except ValueError:
            return None
        return result if result >= 0 else None

    def capabilities(self, context: TrustedBusinessContext, _arguments: Any) -> dict[str, Any]:
        self._assert_context(context)
        if self._platforms is None:
            return {"available": False, "message": "Platform capability information is unavailable."}
        items = []
        for profile in self._platforms.list_profiles():
            automation_supported = profile.capabilities.is_automated("discover_opportunities")
            platform_permission = bool(profile.compliance.allows_automated_discovery)
            runtime_enabled = False
            provider_configured = False
            automated_max_pages = 0
            automated_discovery_reason = "Automated retrieval is not configured for this platform."
            automated_discovery_available = False
            if profile.platform_key == "truelancer":
                readiness = truelancer_discovery_readiness(
                    platform_key=profile.platform_key,
                    policy_allows=profile.compliance.allows_automated_discovery,
                )
                runtime_enabled = os.getenv(
                    "TRUELANCER_AUTOMATED_DISCOVERY_ENABLED", "false"
                ).strip().lower() == "true"
                provider = os.getenv("SCRAPING_PROVIDER", "").strip().lower()
                provider_configured = provider in {"scraperapi", "scraper_api", "scraper-api"} and bool(
                    os.getenv("SCRAPER_API_KEY", "").strip()
                )
                automated_max_pages = readiness["automated_discovery_max_pages"]
                automated_discovery_reason = readiness["automated_discovery_reason"]
                automated_discovery_available = readiness["automated_discovery_available"]
            items.append({
                "title": profile.display_name,
                "status": profile.integration_status.value,
                "details": {
                    "platform_key": profile.platform_key,
                    "capabilities": profile.capabilities.to_dict(),
                    "automated_discovery_supported": automation_supported,
                    "platform_permission_confirmed": platform_permission,
                    "automated_discovery_enabled": runtime_enabled,
                    "provider_configured": provider_configured,
                    "automated_discovery_available": automated_discovery_available,
                    "automated_discovery_max_pages": automated_max_pages,
                    "automated_discovery_requires_admin": profile.platform_key == "truelancer",
                    "automated_discovery_reason": automated_discovery_reason,
                    "automated_discovery_permitted": (
                        automated_discovery_available and automation_supported and platform_permission
                        and runtime_enabled and provider_configured
                    ),
                    "manual_discovery_available": profile.capabilities.requires_manual_fallback("discover_opportunities"),
                },
            })
        return {
            "available": True,
            "items": items,
            "outcome_reporting_available": self._platform_outcomes is not None,
            "message": "Platform availability reflects the owner-approved policy, backend provider configuration, and explicit server feature gates.",
        }

    def search_knowledge(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        """Search approved local KB versions; content stays inside this request."""
        self._assert_context(context)
        retriever = self._require_service(context, self._knowledge, "Knowledge Base")
        rows = retriever.retrieve_relevant(context.organization_id, arguments.query, arguments.limit)
        if not isinstance(rows, list):
            raise RuntimeError("The approved Knowledge Base search returned an invalid response.")
        items = []
        for row in rows:
            if (not isinstance(row, dict) or row.get("organization_id") != context.organization_id
                    or row.get("is_approved") is not True or row.get("is_active") is not True):
                continue
            content = str(row.get("content") or "")
            sentences = re.split(r"(?<=[.!?])\s+", content.strip())
            relevant = [sentence.strip() for sentence in sentences
                        if sentence.strip() and score_text(arguments.query, sentence).score > 0]
            excerpt = " ".join(relevant[:2]) or content[:300]
            items.append({
                "id": str(row.get("id") or "")[:100] or None,
                "title": str(row.get("title") or "Approved document")[:160],
                "status": "approved evidence",
                "details": {
                    "version_number": row.get("version_number"),
                    "excerpt": excerpt[:600],
                    "source": row.get("href") if isinstance(row.get("href"), str) and row["href"].startswith("/settings/knowledge?") else None,
                },
            })
        message = (f"Found {len(items)} approved source(s) in the Company Knowledge Base."
                   if items else "No matching evidence was found in the approved Company Knowledge Base.")
        return {"available": True, "message": message, "items": items}

    def list_notifications(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        """List only the authenticated user's organization-scoped notification receipts."""
        self._assert_context(context)
        repository = self._require_service(context, self._notifications, "notification")
        rows = repository.list_for_current_user(limit=arguments.limit, unread_only=arguments.unread_only)
        if not isinstance(rows, list):
            raise RuntimeError("The notification service returned an invalid response.")
        items = []
        for row in rows:
            if (not isinstance(row, dict) or row.get("organization_id") != context.organization_id
                    or row.get("recipient_user_id") != context.user_id):
                raise PermissionError("A notification was outside the authenticated recipient scope.")
            link = row.get("link")
            safe_link = link if isinstance(link, str) and link.startswith("/") and not link.startswith("//") else None
            items.append({
                "id": str(row.get("id") or "")[:100] or None,
                "title": str(row.get("title") or "Notification")[:180],
                "status": "unread" if not row.get("read_at") else "read",
                "details": {"message": str(row.get("message") or "")[:800],
                            "type": str(row.get("type") or row.get("category") or "info")[:40],
                            "created_at": row.get("created_at"), "link": safe_link},
            })
        unread_count = repository.unread_count()
        return {"available": True,
                "message": f"You have {unread_count} unread notification(s); showing {len(items)} matching notification(s).",
                "items": items}

    def mark_notification_read(self, context: TrustedBusinessContext, arguments: Any,
                               *, idempotency_key: str | None = None) -> dict[str, Any]:
        repository = self._require_service(context, self._notifications, "notification")
        if not callable(getattr(repository, "mark_as_read", None)):
            raise RuntimeError("The notification read-receipt service is unavailable.")
        changed = repository.mark_as_read(arguments.notification_reference)
        return {"available": True,
                "message": ("The notification was marked as read." if changed else
                            "No unread notification was changed; it may already be read or unavailable."),
                "items": [{"id": arguments.notification_reference, "title": "Your notification",
                           "status": "read" if changed else "unchanged"}]}

    def mark_all_notifications_read(self, context: TrustedBusinessContext, _arguments: Any,
                                    *, idempotency_key: str | None = None) -> dict[str, Any]:
        repository = self._require_service(context, self._notifications, "notification")
        if not callable(getattr(repository, "mark_all_as_read", None)):
            raise RuntimeError("The notification read-receipt service is unavailable.")
        count = repository.mark_all_as_read()
        if type(count) is not int or count < 0 or count > 10000:
            raise RuntimeError("The notification service returned an invalid update count.")
        return {"available": True,
                "message": f"Marked {count} of your notification(s) as read.",
                "items": [{"title": "Your notifications", "status": "read",
                           "details": {"marked_read": count}}]}

    def prepare_project_export(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        """Expose a filtered path to the existing authenticated export endpoint.

        Project rows are produced by that route under its normal tenant and
        role checks; no project content is copied into this assistant result.
        """
        self._assert_context(context)
        filters = {
            key: getattr(arguments, key, None)
            for key in ("search", "project_type", "technology", "location", "category")
            if getattr(arguments, key, None)
        }
        query = urlencode({"format": arguments.format, **filters})
        return {
            "available": True,
            "message": "Your organization-scoped export is ready. Downloading it will use the records your role is allowed to access.",
            "items": [{"title": f"Project export ({arguments.format.upper()})",
                       "status": "ready_to_download",
                       "details": {"download_path": f"/projects/export?{query}",
                                   "format": arguments.format,
                                   "generated_when_downloaded": True}}],
        }

    def _admin_private_intake(self, context: TrustedBusinessContext, intake_reference: str) -> dict[str, Any]:
        self._assert_context(context)
        if context.role != "admin":
            raise PermissionError("Only an organization Admin may review or link private intake.")
        rows = self._opportunities.list_manual_intakes(limit=1000)
        for row in rows:
            if row.get("organization_id") != context.organization_id:
                raise PermissionError("A private-intake record was outside the trusted organization scope.")
            if str(row.get("id")) == intake_reference:
                return row
        raise ValueError("The private intake record is not available in this organization.")

    def private_intake_canonical_matches(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        row = self._admin_private_intake(context, arguments.intake_reference)
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        canonical_url = canonicalize_generic_url(payload.get("original_url"))
        if not canonical_url:
            return {"available": True, "items": [],
                    "message": "This private intake record has no valid canonical URL to match."}
        matches = self._opportunities.find_canonical_matches(canonical_url)
        items = [{"id": str(match.get("id") or ""),
                  "title": str(match.get("title") or "Untitled canonical project")[:200],
                  "status": "existing_canonical_project", "original_url": canonical_url}
                 for match in matches if isinstance(match, dict)][:10]
        return {"available": True, "items": items,
                "message": (f"Found {len(items)} existing canonical match(es). Linking requires an explicit Admin review; no record was changed."
                            if items else "No exact canonical match was found. The intake remains private and unchanged.")}

    def promote_private_intake(self, context: TrustedBusinessContext, arguments: Any, *, idempotency_key: str | None = None) -> dict[str, Any]:
        row = self._admin_private_intake(context, arguments.intake_reference)
        if os.getenv("INTAKE_PROMOTION_ENABLED", "false").strip().lower() != "true":
            return {"available": False, "items": [], "message": "Private intake promotion is disabled for this server."}
        if not idempotency_key or len(idempotency_key) < 8:
            raise ValueError("A durable request identifier is required for intake promotion.")
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        if str(payload.get("source_name") or "").casefold() != "truelancer":
            return {"available": False, "items": [],
                    "message": "Only reviewed Truelancer intake can use the configured automated promotion workflow."}
        repository = self._opportunities
        if (getattr(repository, "context", None) != context
                or getattr(repository, "bound_organization_id", None) != context.organization_id):
            raise PermissionError("The organization-scoped intake repository is unavailable.")
        promoter = getattr(repository, "promote_automated_truelancer_intake", None)
        if not callable(promoter):
            return {"available": False, "items": [], "message": "The private-intake promotion service is unavailable."}
        result = promoter(intake_id=str(row["id"]), idempotency_key=idempotency_key)
        if not isinstance(result, dict) or result.get("organization_id") != context.organization_id:
            raise PermissionError("The promotion result did not confirm this organization scope.")
        association_id = result.get("organization_opportunity_association_id") or result.get("association_id") or result.get("id")
        status = str(result.get("qualifying_status") or result.get("status") or "pending review")
        return {"available": True, "items": [self._service_item(
                    result, title=str(result.get("title") or payload.get("title") or "Promoted private intake"),
                    record_id=str(association_id) if association_id else None, status=status,
                    details={"is_private_intake": False, "is_assignable": status == "approved",
                             "eligibility_status": result.get("eligibility_status"),
                             "qualification_status": result.get("qualifying_status"),
                             "qualification_score": result.get("qualification_score")})],
                "message": "Reviewed Truelancer intake was promoted through the authorized repository. Its saved qualification result and assignment eligibility remain governed by the organization rules."}

    def link_private_intake(self, context: TrustedBusinessContext, arguments: Any,
                            *, idempotency_key: str | None = None) -> dict[str, Any]:
        row = self._admin_private_intake(context, arguments.intake_reference)
        if not idempotency_key or len(idempotency_key) < 8:
            raise ValueError("A durable request identifier is required for intake linking.")
        canonical_id = str(arguments.canonical_project_reference)
        canonical_rows = self._opportunities.get_canonical_projects([canonical_id])
        if not any(str(item.get("id")) == canonical_id for item in canonical_rows if isinstance(item, dict)):
            raise ValueError("The selected canonical project is not available for review.")
        if not callable(getattr(self._opportunities, "link_manual_intake", None)):
            raise RuntimeError("The approved private-intake linking service is unavailable.")
        linked = self._opportunities.link_manual_intake(
            intake_id=str(row["id"]), canonical_project_id=canonical_id,
            idempotency_key=idempotency_key,
        )
        if not isinstance(linked, dict) or not linked:
            raise RuntimeError("The private-intake link was not confirmed by the repository.")
        return {"available": True,
                "items": [{"id": str(linked.get("association_id") or linked.get("id") or ""),
                           "title": str(linked.get("title") or "Reviewed project link")[:200],
                           "status": "linked_to_existing_canonical_project",
                           "is_private_intake": False,
                           "is_assignable": False}],
                "message": "The private intake was linked to the selected existing canonical project. This did not publish a new project or make it assignable."}

    def run_discovery(self, context: TrustedBusinessContext, arguments: Any,
                      *, idempotency_key: str | None = None) -> dict[str, Any]:
        self._assert_context(context)
        if context.role != "admin":
            raise PermissionError("Organization Admin authorization is required for automated discovery.")
        # Reuse the same processing path as the authenticated dashboard route:
        # validation, private intake, organization rubric screening, filtered
        # promotion, atomic qualification, run metrics, and audit recording.
        # This removes a second discovery implementation that previously saved
        # listings but skipped the route's qualification pipeline.
        from types import SimpleNamespace
        from fastapi import HTTPException
        from ..platforms.models import AutomatedDiscoveryRequest
        from ..platforms.router import discover_platform_opportunities

        if self._platforms is None or not callable(
            getattr(self._opportunities, "submit_automated_intake", None)
        ):
            raise RuntimeError("The verified discovery persistence path is unavailable.")
        try:
            payload = AutomatedDiscoveryRequest(
                query=arguments.query,
                max_pages=arguments.max_pages,
                project_category=arguments.project_category,
                technology=arguments.technology,
                minimum_budget=arguments.minimum_budget,
                minimum_budget_inclusive=arguments.minimum_budget_inclusive,
                maximum_budget=arguments.maximum_budget,
                maximum_budget_inclusive=arguments.maximum_budget_inclusive,
                budget_currency=arguments.budget_currency,
            )
            current_user = SimpleNamespace(
                id=context.user_id, organization_id=context.organization_id,
                membership_id=context.membership_id, role=context.role,
            )
            outcome = discover_platform_opportunities(
                platform_key=arguments.platform,
                payload=payload,
                current_user=current_user,
                registry=self._platforms,
                opportunity_repository=self._opportunities,
                ledger_repository=self._platform_outcomes,
            )
        except HTTPException as exc:
            # The executor records a failed action with sanitized diagnostics;
            # do not return an available result that could be stored as success.
            raise RuntimeError("The approved discovery workflow did not complete.") from exc

        from .registry import ActionItemsOutput
        counts = {
            key: outcome.get(key) for key in (
                "records_examined", "records_extracted", "records_normalized", "records_screened",
                "records_relevant", "records_irrelevant", "records_relevance_pending",
                "records_expired_or_closed",
                "records_persisted_or_reused", "records_persistence_succeeded",
                "records_existing_before_run", "records_existing_count_available",
                "records_matching_filters", "records_qualification_approved",
                "records_qualification_rejected", "records_qualification_pending",
                "records_eligibility_eligible", "records_eligibility_ineligible",
                "records_eligibility_pending", "records_qualification_persisted",
                "records_qualification_existing_preserved", "records_automatically_promoted",
                "records_qualification_persistence_failed",
                "records_skipped_invalid", "records_skipped_duplicate_in_batch",
                "records_skipped_invalid_record", "records_skipped_missing_url",
                "records_skipped_invalid_url", "records_skipped_duplicate_existing",
                "records_persistence_failed",
                "run_status", "qualification_status", "applied_filters", "warnings",
            ) if key in outcome
        }
        items: list[dict[str, Any]] = [{
            "title": "Truelancer discovery run",
            "category": "discovery",
            "status": str(outcome.get("run_status") or "failed"),
            "details": counts,
        }]
        for row in (outcome.get("queued_opportunities") or []):
            if not row.get("matches_requested_filters"):
                continue
            items.append({
                "id": row.get("association_id") or row.get("manual_intake_id"),
                "association_id": row.get("association_id"),
                "title": str(row.get("title") or "Untitled listing")[:200],
                "source": str(row.get("source_name") or "Truelancer")[:80],
                "original_url": row.get("application_link"),
                "status": str(row.get("qualification_status") or "pending_review"),
                "eligibility_status": row.get("eligibility_status"),
                "qualification_status": row.get("qualification_status"),
                "qualification_score": row.get("qualification_score"),
                "priority": row.get("qualification_priority"),
                "is_private_intake": True,
                "is_assignable": bool(row.get("is_assignable")),
                "details": {
                    "manual_intake_id": row.get("manual_intake_id"),
                    "matches_requested_filters": True,
                    "company_relevance": row.get("company_relevance"),
                    "qualification_persistence_status": row.get("qualification_persistence_status"),
                    "missing_evidence": row.get("missing_evidence") or [],
                    "preliminary_ranking": row.get("preliminary_ranking"),
                },
            })
        message = (
            f"Discovery {outcome.get('run_status', 'did not complete')}: "
            f"examined {outcome.get('records_examined', 0)}, extracted {outcome.get('records_extracted', 0)}, "
            f"saved or reused {outcome.get('records_persistence_succeeded', 0)}, "
            f"matched {outcome.get('records_matching_filters', 0)}, and persisted "
            f"{outcome.get('records_qualification_persisted', 0)} qualification result(s)."
        )
        if outcome.get("warnings"):
            message += " Some records need review; see the run details."
        return ActionItemsOutput(available=True, message=message, items=tuple(items)).model_dump(mode="json")

    def compare_platform_outcomes(self, context: TrustedBusinessContext, _arguments: Any) -> dict[str, Any]:
        self._assert_context(context)
        if self._platform_outcomes is None or self._platforms is None:
            return {"available": False, "message": "Organization platform outcome history is not enabled."}
        metrics = self._platform_outcomes.get_metrics(context.organization_id)
        measured_platforms = {metric.platform_key for metric in metrics}
        rows = [row for row in self._platforms.get_dynamic_ranking(metrics)
                if row.get("platform_key") in measured_platforms]
        items = [{
            "title": row["display_name"],
            "status": row["integration_status"],
            "qualification_score": float(row["business_value_score"]),
            "details": {key: value for key, value in row.items()
                        if key not in {"display_name", "integration_status", "business_value_score"}},
        } for row in rows]
        return {"available": True, "ranking_basis": "persisted_organization_business_outcomes",
                "items": items, "message": f"Compared {len(items)} platforms using saved organization outcomes."}

    def list_private_intakes(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        self._assert_context(context)
        if context.role == "viewer":
            raise PermissionError("Viewers cannot access unreviewed private intake.")
        limit = self._bounded_limit(arguments.limit)
        rows = self._opportunities.list_manual_intakes(limit=limit)
        items = []
        for row in rows:
            if row.get("organization_id") != context.organization_id:
                raise PermissionError("An intake record was outside the trusted organization scope.")
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            items.append({
                "id": str(row.get("id") or ""),
                "title": str(payload.get("title") or "Untitled project")[:200],
                "source": str(payload.get("source_name") or "Manual")[:80],
                "original_url": str(payload.get("original_url") or "")[:2048],
                "status": str(row.get("status") or "pending_review")[:40],
                "is_private_intake": True,
                "is_assignable": False,
            })
        return {"available": True, "items": items,
                "message": f"Found {len(items)} private intake record{'s' if len(items) != 1 else ''}. They remain private and are not assignable until reviewed and linked."}

    def check_duplicate(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        self._assert_context(context)
        canonical = canonicalize_generic_url(arguments.canonical_url)
        if canonical is None:
            raise ValueError("A valid public project URL is required.")
        canonical_matches = self._opportunities.find_canonical_matches(canonical)
        url_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        private_matches = []
        if context.role != "viewer":
            for row in self._opportunities.list_manual_intakes(limit=100):
                if row.get("organization_id") != context.organization_id:
                    raise PermissionError("An intake record was outside the trusted organization scope.")
                if row.get("canonical_url_hash") == url_hash:
                    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
                    private_matches.append({
                        "title": str(payload.get("title") or "Untitled project")[:200],
                        "status": str(row.get("status") or "pending_review")[:40],
                        "is_private_intake": True,
                    })
        matches = [{"title": str(row.get("title") or "Untitled project")[:200],
                    "source": "canonical_corpus"} for row in canonical_matches]
        matches.extend({**row, "source": "private_intake"} for row in private_matches)
        return {"available": True, "duplicate": bool(matches), "matches": matches[:10],
                "message": ("A matching listing already exists." if matches else
                            "No matching canonical or visible private-intake listing was found.")}

    def submit_private_intake(self, context: TrustedBusinessContext, arguments: Any,
                              *, idempotency_key: str | None = None) -> dict[str, Any]:
        self._assert_context(context)
        if context.role == "viewer":
            raise PermissionError("Viewers cannot submit private project intake.")
        canonical = canonicalize_generic_url(arguments.original_url)
        if canonical is None:
            raise ValueError("A valid public listing URL is required.")
        try:
            parsed = urlsplit(canonical)
        except ValueError as exc:
            raise ValueError("A valid public listing URL is required.") from exc
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ValueError("Only a public HTTPS listing URL can be added.")
        profile = None
        if self._platforms is not None:
            for candidate in self._platforms.list_profiles():
                if parsed.hostname in candidate.allowed_hosts:
                    profile = candidate
                    break
        if profile is None:
            raise ValueError("This listing source is not configured for private intake.")
        # A canonical URL has one organization-level private intake identity.
        # This stable key prevents duplicate rows across separate assistant turns.
        intake_key = hashlib.sha256(
            f"agent-private-intake\n{context.organization_id}\n{canonical}".encode("utf-8")
        ).hexdigest()
        technologies = list(arguments.technologies or [])
        project = ExtractedProject(
            title=arguments.title.strip(),
            description=arguments.description,
            budget=arguments.budget,
            currency=arguments.currency,
            posted_date=arguments.posted_date,
            deadline=arguments.deadline,
            technologies=technologies,
            project_type=arguments.project_type,
            source_name=profile.display_name,
            original_url=canonical,
            location=arguments.location,
            category=arguments.category,
        )
        result = self._opportunities.submit_manual_intake(project, idempotency_key=intake_key)
        if result.get("organization_id") != context.organization_id or result.get("submitted_by") != context.user_id:
            raise PermissionError("Private intake persistence did not confirm the trusted actor and organization.")
        return {
            "available": True,
            "intake_id": str(result.get("id") or ""),
            "title": project.title[:200],
            "source": profile.display_name,
            "status": str(result.get("status") or "pending_review"),
            "is_private_intake": True,
            "is_assignable": False,
            "message": "Saved to private intake for review. It has not been published, qualified or assigned.",
        }

    def rank_qualified(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        self._assert_context(context)
        limit = self._bounded_limit(arguments.limit, maximum=20)
        if context.role not in {"admin", "team_manager", "employee"}:
            raise PermissionError("This role cannot view qualified opportunities.")
        associations = self._opportunities.list_associations(qualifying_status=arguments.status)
        if context.role != "admin":
            if self._assignments is None:
                raise PermissionError("Assignment-scoped opportunity access is unavailable.")
            assignment_result = self._assignments.list_assignments(limit=1000)
            assignment_rows = getattr(assignment_result, "assignments", assignment_result)
            visible_ids = {str(getattr(row, "project_id", "")) for row in assignment_rows}
            associations = [row for row in associations if str(row.get("id")) in visible_ids]
        if any(row.get("organization_id") != context.organization_id for row in associations):
            raise PermissionError("A qualification association was outside the trusted organization scope.")
        canonical_ids = [str(row.get("canonical_project_id")) for row in associations if row.get("canonical_project_id")]
        projects = self._opportunities.get_canonical_projects(canonical_ids)
        by_id = {str(row.get("id")): row for row in projects}
        ranked = []
        for row in associations:
            if arguments.opportunity_reference and str(row.get("id")) != arguments.opportunity_reference:
                continue
            project = by_id.get(str(row.get("canonical_project_id")))
            if not project:
                continue
            saved_decision = self._saved_decision(row)
            saved_qualification = saved_decision.get("qualification")
            saved_qualification = saved_qualification if isinstance(saved_qualification, dict) else {}
            eligibility = saved_decision.get("eligibility")
            eligibility = eligibility if isinstance(eligibility, dict) else {}
            score = row.get("qualification_score")
            if not isinstance(score, (int, float)) or isinstance(score, bool):
                score = None
            status = str(row.get("qualifying_status") or "pending").casefold()
            priority = row.get("priority") or row.get("qualification_priority") or saved_qualification.get("priority")
            priority = str(priority).casefold() if isinstance(priority, str) else None
            technologies = project.get("required_technologies") or []
            if isinstance(technologies, str):
                technologies = [part.strip() for part in technologies.split(",") if part.strip()]
            technologies = [str(value)[:60] for value in technologies[:20] if isinstance(value, str)]
            title = str(project.get("title") or "Untitled project")[:200]
            category = str(project.get("category") or project.get("project_type") or "")[:80]
            budget = project.get("budget")
            budget = str(budget)[:200] if budget not in (None, "") else None
            currency = project.get("currency")
            currency = str(currency)[:12] if currency not in (None, "") else None
            corpus = " ".join((title, category, str(project.get("project_type") or ""),
                               str(project.get("description") or ""), *technologies))
            if arguments.technology and not any(
                arguments.technology.casefold() in value.casefold() for value in technologies
            ):
                continue
            if arguments.service and arguments.service.casefold() not in corpus.casefold():
                continue
            if arguments.priority and priority != arguments.priority:
                continue
            budget_amount = self._single_budget_amount(budget)
            if arguments.budget_currency and (currency or "").casefold() != arguments.budget_currency.casefold():
                continue
            if arguments.minimum_budget is not None or arguments.maximum_budget is not None:
                if budget_amount is None or (currency or "").casefold() != arguments.budget_currency.casefold():
                    continue
                if arguments.minimum_budget is not None and (
                    budget_amount < arguments.minimum_budget
                    if arguments.minimum_budget_inclusive
                    else budget_amount <= arguments.minimum_budget
                ):
                    continue
                if arguments.maximum_budget is not None and (
                    budget_amount > arguments.maximum_budget
                    if arguments.maximum_budget_inclusive
                    else budget_amount >= arguments.maximum_budget
                ):
                    continue
            if arguments.attention_only and status != "pending" and priority != "high":
                continue
            eligibility_status = str(row.get("eligibility_status") or eligibility.get("status") or "pending").casefold()
            if arguments.status == "approved" and eligibility_status != "eligible":
                continue
            ranked.append({
                "association_id": str(row.get("id") or ""),
                "title": title,
                "category": category,
                "qualification_score": float(score) if score is not None else None,
                "priority": priority or "unknown",
                "status": status,
                "qualification_status": status,
                "eligibility_status": eligibility_status,
                "required_technologies": technologies,
                "budget": budget,
                "currency": currency,
                "missing_evidence": list((saved_qualification.get("missing_evidence") or [])[:7]),
                "eligibility_reasons": list((eligibility.get("reasons") or [])[:8]),
                "corpus": corpus,
            })

        search_query = application_search_query(arguments.query or "")
        search_query = " ".join(word for word in search_query.split() if word.casefold() not in {
            "best", "top", "five", "rank", "ranked", "suitable", "prioritize", "prioritise",
            "priority", "today", "company", "organization", "business", "our", "immediate",
            "attention", "highest", "promising", "why", "higher",
            "show", "find", "list", "display", "get", "pending", "approved", "qualified",
            "rejected", "disqualified", "status", "projects", "project", "opportunities",
            "opportunity", "leads", "lead", "above", "below", "over", "under", "minimum",
            "maximum", "budget", "least", "up", "to", "usd", "eur", "gbp", "cad", "aud", "inr",
        })
        search_query = " ".join(word for word in search_query.split() if not re.fullmatch(r"\d+(?:\.\d+)?", word))
        if search_query:
            ranked = [item for item in ranked
                      if (match := score_text(search_query, item["corpus"])).coverage >= 0.5
                      and match.score >= 0.2]

        def sort_key(item: dict[str, Any]):
            score_value = item["qualification_score"]
            priority_order = {"high": 0, "medium": 1, "low": 2, "poor": 3}
            return (score_value is None, -(score_value or 0), priority_order.get(item["priority"], 4),
                    item["title"].casefold())

        ranked.sort(key=sort_key)
        items = []
        for position, item in enumerate(ranked[:limit], start=1):
            status = item["status"]
            priority = item["priority"]
            needs_attention = status == "pending" or priority == "high"
            attention_reason = (
                "Qualification is pending; review the missing evidence before assignment."
                if status == "pending" else
                "The saved qualification priority is high; review the next internal step."
                if priority == "high" else None
            )
            if status == "approved":
                next_action = "Review assignment eligibility before preparing any outreach."
            elif status == "pending":
                next_action = "Review the missing qualification evidence before deciding whether to qualify."
            else:
                next_action = "Review the recorded rejection rationale; do not assign this opportunity automatically."
            if item["qualification_score"] is not None:
                rank_reason = f"Ranked #{position} by persisted qualification score ({item['qualification_score']}/100) and saved priority ({priority})."
            else:
                rank_reason = "No persisted commercial score is available; this record is shown for status review only."
            items.append({key: value for key, value in item.items() if key != "corpus"} | {
                "ranking_reason": rank_reason,
                "recommended_next_action": next_action,
                "needs_attention": needs_attention,
                "attention_reason": attention_reason,
            })
        message = (f"Found {len(items)} authorized opportunity record{'s' if len(items) != 1 else ''} "
                   f"for status {arguments.status or 'any'} using saved qualification evidence."
                   if items else "No opportunity records matched those filters in your authorized scope.")
        return {"available": True, "items": items, "message": message,
                "ranking_basis": "persisted_qualification_score_and_priority"}

    def _evaluate_one(self, context: TrustedBusinessContext, association_id: str,
                      config: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        association = self._opportunities.get_association(association_id)
        if not association or association.get("organization_id") != context.organization_id:
            raise PermissionError("The opportunity is not available in this organization.")
        canonical_id = str(association.get("canonical_project_id") or "")
        projects = self._opportunities.get_canonical_projects([canonical_id])
        project = next((row for row in projects if str(row.get("id")) == canonical_id), None)
        if project is None:
            raise ValueError("The linked project record is unavailable.")
        decision = evaluate_opportunity(project, config)
        evaluation_key = hashlib.sha256(
            f"agent-qualification\n{context.organization_id}\n{idempotency_key}\n{association_id}".encode("utf-8")
        ).hexdigest()
        saved = self._opportunities.record_qualification_evaluation(
            association_id=association_id,
            expected_config_version=int(config["version"]),
            eligibility_status=decision["eligibility"]["status"],
            score=decision["qualification"]["score"],
            decision=decision,
            idempotency_key=evaluation_key,
        )
        if saved.get("organization_id") != context.organization_id or str(saved.get("id")) != association_id:
            raise PermissionError("Qualification persistence did not confirm the requested association.")
        item = {
            "association_id": association_id,
            "title": str(project.get("title") or "Untitled project")[:200],
            "eligibility_status": decision["eligibility"]["status"],
            "qualification_status": decision["qualification"]["status"],
            "score": decision["qualification"]["score"],
            "priority": decision["qualification"]["priority"],
            "missing_evidence": decision["qualification"]["missing_evidence"],
            "eligibility_reasons": decision["eligibility"]["reasons"][:8],
            "details": {"criteria": decision["criteria"]},
            "persisted": True,
        }
        if decision["qualification"]["status"] == "pending":
            self._notify_qualification_review(context, item, int(config["version"]))
        return item

    def _notify_qualification_review(self, context: TrustedBusinessContext,
                                     item: dict[str, Any], config_version: int) -> None:
        """Best-effort, idempotent notification to active same-org Admins."""
        if self._notifications is None:
            return
        try:
            from ..business_ops.notification_recipients import (
                NotificationRecipientResolver, dispatch_resolved_notification,
            )
            title = str(item.get("title") or "Opportunity")[:160]
            score = item.get("score")
            score_text = f" with a saved score of {score}/100" if isinstance(score, (int, float)) and not isinstance(score, bool) else " with scoring evidence still incomplete"
            dispatch_resolved_notification(
                resolver=NotificationRecipientResolver(self._notifications),
                dispatcher=self._notifications,
                context=context,
                event_kind="qualification_review",
                requested_user_ids=(),
                title="Qualification review needed",
                message=f"{title} remains pending{score_text}. Review its saved evidence in Qualified Leads.",
                notif_type="warning",
                idempotency_key=(
                    "qualification-review:" + hashlib.sha256(
                        f"{context.organization_id}:{item.get('association_id')}:{config_version}".encode("utf-8")
                    ).hexdigest()
                ),
            )
        except Exception as exc:
            # The qualification transaction is already durable. Notification is supplementary.
            import logging
            logging.getLogger(__name__).warning("Qualification review notification was suppressed (%s).", type(exc).__name__)

    def evaluate_one(self, context: TrustedBusinessContext, arguments: Any,
                     *, idempotency_key: str | None = None) -> dict[str, Any]:
        self._assert_context(context)
        if context.role != "admin":
            raise PermissionError("Only an organization Admin can persist qualification evaluations.")
        if not idempotency_key:
            raise ValueError("A persistent action idempotency key is required.")
        config = self._opportunities.get_qualification_config()
        try:
            validated = validate_qualification_config(config)
        except QualificationConfigurationError:
            return {"available": False, "items": [],
                    "message": "Qualification is not enabled with a valid saved organization policy. Ask an Admin to review the configuration."}
        item = self._evaluate_one(context, arguments.opportunity_reference, validated, idempotency_key)
        return {"available": True, "items": [item], "message": self._evaluation_message([item])}

    def evaluate_pending(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        self._assert_context(context)
        if context.role != "admin":
            raise PermissionError("Only an organization Admin can persist qualification evaluations.")
        if not idempotency_key:
            raise ValueError("A persistent action idempotency key is required.")
        config = self._opportunities.get_qualification_config()
        try:
            validated = validate_qualification_config(config)
        except QualificationConfigurationError:
            return {"available": False, "items": [],
                    "message": "Qualification is not enabled with a valid saved organization policy. Ask an Admin to review the configuration."}
        if arguments.association_references is not None:
            association_ids = list(arguments.association_references)
            already_evaluated_pending = 0
        else:
            associations = self._opportunities.list_associations()
            if any(row.get("organization_id") != context.organization_id for row in associations):
                raise PermissionError("A qualification association was outside the trusted organization scope.")
            pending = [row for row in associations if _qualification_state(row) in _PENDING_QUALIFICATION_STATES]
            unevaluated = [row for row in pending if row.get("qualification_config_version") is None]
            already_evaluated_pending = len(pending) - len(unevaluated)
            association_ids = [
                str(row.get("id")) for row in unevaluated if row.get("id")
            ][:arguments.limit]
        if len(association_ids) > arguments.limit:
            raise ValueError("The batch exceeds its configured per-request limit.")
        items = []
        for association_id in association_ids:
            association = self._opportunities.get_association(association_id)
            if not association or association.get("organization_id") != context.organization_id:
                raise PermissionError("A qualification association was outside the trusted organization scope.")
            # Initial discovery qualification and human-reviewed decisions are
            # already durable. A workflow retry must report them, not append a
            # second evaluation history row or overwrite a human decision.
            existing_version = association.get("qualification_config_version")
            if existing_version is not None:
                canonical_id = str(association.get("canonical_project_id") or "")
                projects = self._opportunities.get_canonical_projects([canonical_id]) if canonical_id else []
                project = next((row for row in projects if str(row.get("id")) == canonical_id), {})
                items.append({
                    "association_id": association_id,
                    "title": str(project.get("title") or "Previously evaluated opportunity")[:200],
                    "eligibility_status": str(association.get("eligibility_status") or "pending"),
                    "qualification_status": str(association.get("qualifying_status") or "pending"),
                    "score": association.get("qualification_score"),
                    "priority": association.get("priority"),
                    "missing_evidence": [],
                    "eligibility_reasons": [],
                    "details": {"already_evaluated": True, "configuration_version": existing_version},
                    "persisted": True,
                })
                continue
            child_key = hashlib.sha256(f"{idempotency_key}\n{association_id}".encode("utf-8")).hexdigest()
            items.append(self._evaluate_one(context, association_id, validated, child_key))
        message = self._evaluation_message(items)
        if already_evaluated_pending:
            preserved = (
                f" {already_evaluated_pending} pending record(s) already have a saved configuration version; "
                "their decisions and history were preserved and not evaluated again."
            )
            message = ("No unevaluated pending records were selected." if not items else message) + preserved
        return {
            "available": True, "items": items, "message": message,
        }

    @staticmethod
    def _evaluation_message(items: list[dict[str, Any]]) -> str:
        if not items:
            return "There are no pending opportunities to evaluate."
        label = "opportunity" if len(items) == 1 else "opportunities"
        lines = [f"Evaluated {len(items)} {label} under the active organization rubric:"]
        for item in items[:5]:
            status = item["qualification_status"]
            score = f" ({item['score']}/100)" if item["score"] is not None else " (score pending evidence)"
            missing = ", ".join(item["missing_evidence"][:4])
            detail = f"; still needs {missing}" if missing else ""
            lines.append(f"• {item['title']}: {status}{score}{detail}.")
        return "\n".join(lines)

    def qualification_history(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        self._assert_context(context)
        if context.role != "admin":
            raise PermissionError("Qualification history is restricted to organization Admins.")
        association = self._opportunities.get_association(arguments.opportunity_reference)
        if not association or association.get("organization_id") != context.organization_id:
            raise PermissionError("The opportunity is not available in this organization.")
        rows = self._opportunities.list_qualification_history(
            arguments.opportunity_reference, limit=arguments.limit, offset=0,
        )
        items = [{
            "title": str(row.get("action") or "Qualification evaluation")[:80],
            "status": str(row.get("created_at") or "")[:40],
            "eligibility_status": (row.get("after_state") or {}).get("eligibility_status"),
            "qualification_status": (row.get("after_state") or {}).get("qualifying_status"),
            "score": (row.get("after_state") or {}).get("qualification_score"),
            "details": {"evaluation": (row.get("after_state") or {}).get("evaluation")},
        } for row in rows]
        return {"available": True, "items": items,
                "message": f"Found {len(items)} qualification history record{'s' if len(items) != 1 else ''}."}

    def list_eligible_employees(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        provider = getattr(service, "team_provider", None)
        if provider is None:
            return {"available": False, "items": [], "message": "Verified team availability is unavailable."}
        members = provider.list_members()
        eligible = [member for member in members if member.is_available_for_auto_assignment]
        query = (arguments.query or "").casefold().strip()
        if query:
            eligible = [member for member in eligible if query in member.name.casefold() or query in member.id.casefold()]
        eligible.sort(key=lambda member: (
            member.current_workload / max(member.max_workload, 1),
            member.current_workload, member.name.casefold(),
        ))
        items = [self._service_item(member, title=member.name, status=member.availability.value,
            details={"eligible": member.is_eligible, "available": member.availability.value == "available",
                     "current_workload": member.current_workload, "max_workload": member.max_workload,
                     "remaining_capacity": max(0, member.max_workload - member.current_workload),
                     "verified_skills": member.skills})
            for member in eligible[:arguments.limit]]
        return {"available": True, "items": items,
                "message": f"Found {len(items)} eligible employee{'s' if len(items) != 1 else ''} with current capacity."}

    def list_team_availability(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        provider = getattr(service, "team_provider", None)
        if provider is None:
            return {"available": False, "items": [], "message": "Verified team availability is unavailable."}
        members = provider.list_members()
        query = (arguments.query or "").casefold().strip()
        if query == "overloaded":
            members = [member for member in members if member.current_workload > member.max_workload]
        elif query not in {"", "availability", "lowest workload"}:
            members = [member for member in members if query in member.name.casefold() or query in member.id.casefold()]
        members.sort(key=lambda member: (
            member.current_workload / max(member.max_workload, 1),
            member.current_workload, member.name.casefold(),
        ))
        items = [self._service_item(member, title=member.name, status=member.availability.value,
            details={"eligible": member.is_eligible, "current_workload": member.current_workload,
                     "max_workload": member.max_workload,
                     "has_capacity": member.has_capacity,
                     "verified_skills": member.skills,
                     "recommendation_basis": "availability and workload view; use project-specific assignment recommendations to assess recorded skill fit"})
            for member in members[:arguments.limit]]
        if query == "lowest workload":
            message = (f"{items[0]['title']} has the lowest verified workload among visible team members."
                       if items else "No team member is visible in the current role scope.")
        elif query == "overloaded":
            message = (f"Found {len(items)} member{'s' if len(items) != 1 else ''} above configured workload capacity."
                       if items else "No visible team member is above configured workload capacity.")
        else:
            message = "Workload recommendations use verified availability and capacity; employee skill-fit data is not available to this action."
        return {"available": True, "items": items, "message": message}

    def list_unassigned_qualified(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        if context.role not in {"admin", "team_manager"}:
            raise PermissionError("Only Admins and Team Managers can review unassigned qualified opportunities.")
        associations = self._opportunities.list_associations(qualifying_status="approved")
        if any(row.get("organization_id") != context.organization_id for row in associations):
            raise PermissionError("An opportunity association was outside the verified organization.")
        current_result = service.list_assignments(current_only=True, limit=1000)
        current = getattr(current_result, "assignments", current_result)
        assigned_ids = {str(getattr(row, "project_id", "")) for row in current
                        if getattr(row, "status", None) is not None
                        and str(getattr(row.status, "value", row.status)) in {"active", "queued"}}
        visible = []
        for row in associations:
            association_id = str(row.get("id") or "")
            if not association_id or association_id in assigned_ids:
                continue
            if context.role == "team_manager" and row.get("team_id") not in context.team_ids:
                continue
            visible.append(row)
        canonical_ids = [str(row.get("canonical_project_id")) for row in visible if row.get("canonical_project_id")]
        projects = self._opportunities.get_canonical_projects(canonical_ids[:arguments.limit])
        project_by_id = {str(row.get("id")): row for row in projects}
        items = []
        for row in visible:
            project = project_by_id.get(str(row.get("canonical_project_id")))
            if project is None:
                continue
            items.append({"id": str(row["id"]), "association_id": str(row["id"]),
                "title": str(project.get("title") or "Untitled opportunity")[:200],
                "status": "approved_unassigned", "is_assignable": True,
                "details": {"qualification_status": "approved", "source": str(project.get("source_name") or "")[:80]}})
            if len(items) >= arguments.limit:
                break
        return {"available": True, "items": items,
                "message": f"Found {len(items)} approved opportunity{'ies' if len(items) != 1 else ''} without a current assignment."}

    def recommend_assignee(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        recommendation = service.recommend_assignees(arguments.opportunity_reference)
        items = [self._service_item(candidate, title=candidate.employee_name,
            record_id=candidate.employee_id,
            status=candidate.skill_fit, details={
                "employee_id": candidate.employee_id,
                "availability": candidate.availability.value,
                "current_workload": candidate.current_workload,
                "capacity": candidate.capacity,
                "skill_fit": candidate.skill_fit,
                "matched_skills": candidate.matched_skills,
                "missing_skills": candidate.missing_skills,
                "skill_match_percent": candidate.skill_match_percent,
                "explanation": candidate.explanation,
            }) for candidate in recommendation.candidates]
        return {"available": recommendation.status != "no_eligible_employee",
                "items": items,
                "message": recommendation.explanation,
                "status": recommendation.status,
                "required_skills": recommendation.required_skills}

    def assign_opportunity(self, context: TrustedBusinessContext, arguments: Any,
                           *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required for assignment.")
        current = service.repository.get_current_assignment(arguments.opportunity_reference)
        if current is not None and str(getattr(current.status, "value", current.status)) == "active":
            if arguments.employee_reference and current.assigned_to == arguments.employee_reference:
                record = current
                message = "This opportunity is already assigned to that employee; no duplicate assignment was created."
            else:
                raise ValueError("This opportunity already has a responsible owner. Use the reassignment action to change ownership.")
        elif arguments.employee_reference:
            record = service.manual_assign(arguments.opportunity_reference, arguments.employee_reference,
                actor_user_id=context.user_id, reason=arguments.reason or "Approved assistant assignment request.")
            message = "The qualified opportunity was assigned through the existing assignment service."
        else:
            record = service.auto_assign(arguments.opportunity_reference, actor_user_id=context.user_id,
                reason=arguments.reason or "Approved round-robin assignment request.")
            message = ("The opportunity was placed in the shared queue because no employee had capacity."
                       if str(getattr(record.status, "value", record.status)) == "queued"
                       else "The qualified opportunity was assigned using the approved round-robin policy.")
        return {"available": True, "items": [self._service_item(record,
            title=f"Assignment for opportunity {record.project_id}", status=record.status.value,
            details={"opportunity_reference": record.project_id, "assigned_to": record.assigned_to,
                     "assigned_to_name": record.assigned_to_name, "collaborator_ids": list(record.collaborator_ids),
                     "assignment_mode": record.assignment_mode.value, "reason": record.reason})],
            "message": message}

    def auto_assign_qualified(self, context: TrustedBusinessContext, arguments: Any,
                              *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        if context.role != "admin":
            raise PermissionError("Only an organization Admin can request batch assignment.")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required for batch assignment.")
        references = tuple(arguments.association_references)
        if len(references) > 5 or len(set(references)) != len(references):
            raise ValueError("Select at most five distinct approved opportunity references.")
        if not references:
            return {"available": True, "items": [],
                    "message": "No approved opportunities were available for assignment; no assignment records were changed."}
        assigned: list[dict[str, Any]] = []
        failures: list[str] = []
        for association_id in references:
            association = self._opportunities.get_association(association_id)
            if not association or association.get("organization_id") != context.organization_id:
                raise PermissionError("An opportunity was unavailable outside this organization.")
            if (association.get("eligibility_status") != "eligible"
                    or association.get("qualifying_status", association.get("qualification_status")) != "approved"
                    or association.get("workflow_status") != "open"):
                raise ValueError("Only open, eligible, commercially approved opportunities may be assigned.")
            current = service.repository.get_current_assignment(association_id)
            if current is not None and str(getattr(current.status, "value", current.status)) == "active":
                assigned.append(self._service_item(current,
                    title=f"Assignment for opportunity {association_id}", status="already_assigned",
                    details={"opportunity_reference": association_id, "assigned_to": current.assigned_to,
                        "assigned_to_name": current.assigned_to_name, "changed": False}))
                continue
            try:
                record = service.auto_assign(
                    association_id, actor_user_id=context.user_id,
                    reason=arguments.reason or "Approved bounded round-robin assignment batch.",
                )
                assigned.append(self._service_item(record,
                    title=f"Assignment for {association.get('title') or association_id}", status=record.status.value,
                    details={"opportunity_reference": association_id, "assigned_to": record.assigned_to,
                        "assigned_to_name": record.assigned_to_name,
                        "assignment_mode": record.assignment_mode.value,
                        "collaborator_ids": list(record.collaborator_ids)}))
            except DuplicateAssignmentError:
                failures.append(association_id)
        changed_count = sum(1 for item in assigned if item.get("status") != "already_assigned")
        message = f"Assigned {changed_count} approved opportunity{'ies' if changed_count != 1 else ''} using the configured round-robin policy."
        if failures:
            message += f" {len(failures)} changed concurrently and were left unchanged; refresh their assignment status before retrying."
        unchanged_count = len(assigned) - changed_count
        if unchanged_count:
            message += f" {unchanged_count} already had a responsible owner and were left unchanged."
        return {"available": True, "items": assigned, "message": message}

    def reassign_opportunity(self, context: TrustedBusinessContext, arguments: Any,
                             *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required for reassignment.")
        if not arguments.employee_reference:
            raise ValueError("Choose an eligible employee before requesting reassignment.")
        current = service.repository.get_current_assignment(arguments.opportunity_reference)
        if current is not None and current.assigned_to == arguments.employee_reference:
            record = current
            message = "This opportunity is already assigned to that employee; no duplicate reassignment was created."
        else:
            record = service.reassign(arguments.opportunity_reference, arguments.employee_reference,
                actor_user_id=context.user_id, reason=arguments.reason or "Approved assistant reassignment request.")
            message = "The responsible owner was changed and the assignment service preserved its history."
        return {"available": True, "items": [self._service_item(record,
            title=f"Assignment for opportunity {record.project_id}", status=record.status.value,
            details={"opportunity_reference": record.project_id, "assigned_to": record.assigned_to,
                     "assigned_to_name": record.assigned_to_name, "assignment_mode": record.assignment_mode.value})],
            "message": message}

    def assignment_history(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        history = service.get_history(arguments.opportunity_reference)
        items = [self._service_item(row, title=f"{row.action.value.replace('_', ' ').title()}",
            status=row.action.value, details={"actor": row.actor_user_id, "from_user": row.from_user_id,
                "to_user": row.to_user_id, "details": row.details, "created_at": row.created_at.isoformat()})
            for row in history.history]
        if history.current_assignment:
            items.insert(0, self._service_item(history.current_assignment,
                title="Current responsible owner", status=history.current_assignment.status.value,
                details={"assigned_to": history.current_assignment.assigned_to,
                         "assigned_to_name": history.current_assignment.assigned_to_name,
                         "collaborator_ids": history.current_assignment.collaborator_ids,
                         "assignment_mode": history.current_assignment.assignment_mode.value}))
        return {"available": True, "items": items,
                "message": f"Found {len(history.history)} assignment history event{'s' if len(history.history) != 1 else ''}."}

    def add_collaborator(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required for collaborator changes.")
        current = service.repository.get_current_assignment(arguments.opportunity_reference)
        if current is None:
            raise ValueError("Assign a responsible employee before adding collaborators.")
        if arguments.employee_reference in current.collaborator_ids:
            members = current.collaborator_ids
        else:
            members = service.add_collaborator(arguments.opportunity_reference, arguments.employee_reference,
                                               actor_user_id=context.user_id)
        return {"available": True, "items": [self._service_item(current,
            title="Assignment collaborators", status="updated",
            details={"opportunity_reference": arguments.opportunity_reference, "collaborator_ids": list(members)})],
            "message": "The collaborator list is up to date; the responsible owner remains unchanged."}

    def remove_collaborator(self, context: TrustedBusinessContext, arguments: Any,
                            *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._assignments, "assignment")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required for collaborator changes.")
        current = service.repository.get_current_assignment(arguments.opportunity_reference)
        if current is None:
            raise ValueError("The current assignment is unavailable.")
        if arguments.employee_reference not in current.collaborator_ids:
            members = current.collaborator_ids
        else:
            members = service.remove_collaborator(arguments.opportunity_reference, arguments.employee_reference,
                                                  actor_user_id=context.user_id)
        return {"available": True, "items": [self._service_item(current,
            title="Assignment collaborators", status="updated",
            details={"opportunity_reference": arguments.opportunity_reference, "collaborator_ids": list(members)})],
            "message": "The collaborator list is up to date; the responsible owner remains unchanged."}

    def list_contacts(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        result = service.list_contacts(project_id=arguments.opportunity_reference, limit=arguments.limit)
        contacts = getattr(result, "contacts", [])
        items = [self._service_item(contact, title=contact.name, status=("opted_out" if contact.opted_out
            else "verified" if contact.is_verified else "unverified"), details={
                "email": contact.email, "platform_handle": contact.platform_handle,
                "source_name": contact.source_name, "verified": contact.is_verified,
                "opted_out": contact.opted_out,
            }) for contact in contacts]
        return {"available": True, "items": items,
                "message": f"Found {len(items)} authorized contact record{'s' if len(items) != 1 else ''}. Contact information is not permission to send a message."}

    def list_templates(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._templates, "template")
        template_type = TemplateType(arguments.template_type) if arguments.template_type else None
        templates = service.list_templates(template_type=template_type, active_only=True)
        templates = templates[:arguments.limit]
        items = [self._service_item(template, title=template.name,
            status=f"active · v{template.version}", details={"template_type": template.template_type.value,
                "channel": template.channel.value if template.channel else None,
                "version": template.version, "requires_approved_knowledge": template.requires_approved_knowledge})
            for template in templates]
        return {"available": True, "items": items,
                "message": f"Found {len(items)} active template{'s' if len(items) != 1 else ''} in this organization."}

    def _template_for_draft(self, template_id: str | None, template_type: TemplateType):
        if template_id:
            template = self._templates.get_template(template_id)
            if not template.is_active or template.template_type != template_type:
                raise ValueError("Choose an active template for the requested message type.")
            return template
        matches = self._templates.list_templates(template_type=template_type, active_only=True)
        if len(matches) == 1:
            return matches[0]
        return None

    def prepare_outreach(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required before saving an outreach draft.")
        if arguments.channel not in (None, "manual"):
            raise ValueError("The assistant can only prepare a manual-review draft; it cannot dispatch email or platform messages.")
        if arguments.template_reference:
            template = self._template_for_draft(arguments.template_reference, TemplateType.INTRODUCTION)
        elif arguments.body:
            template = None
        else:
            template = self._template_for_draft(None, TemplateType.INTRODUCTION)
        if not arguments.body and template is None:
            templates = service.template_service.list_templates(template_type=TemplateType.INTRODUCTION, active_only=True)
            reason = ("More than one active introduction template is available. Choose a template before continuing."
                      if templates else "No active introduction template is configured. Add a template or provide a draft body.")
            return {"available": False, "items": [], "message": reason}
        contacts = service.list_contacts(project_id=arguments.opportunity_reference,
            limit=50).contacts
        if arguments.contact_reference:
            contact = next((row for row in contacts if row.id == arguments.contact_reference), None)
            if contact is None:
                raise PermissionError("The selected contact is outside this opportunity or authorization scope.")
        elif len(contacts) == 1:
            contact = contacts[0]
        elif not contacts:
            return {"available": False, "items": [], "message": "Add an authorized contact record before preparing outreach."}
        else:
            return {"available": False, "items": [], "message": "Choose which authorized contact this draft is for."}
        if contact.opted_out:
            return {"available": False, "items": [], "message": "This contact has opted out. No draft was created."}
        from ..business_ops.models import OutreachRequest
        response = service.trigger_outreach(arguments.opportunity_reference, OutreachRequest(
            contact_id=contact.id, channel=CommunicationChannel.EMAIL,
            template_id=template.id if template else None, subject=arguments.subject,
            body=arguments.body, context={"purpose": arguments.purpose},
            idempotency_key=f"agent-outreach:{hashlib.sha256((context.organization_id + ':' + idempotency_key).encode()).hexdigest()}",
            mark_manual_sent=False, draft_only=True,
        ), actor_user_id=context.user_id)
        if response.message.delivery_status != DeliveryStatus.MANUAL_PENDING or response.message.sent_at is not None:
            raise RuntimeError("The communication service did not confirm draft-only status.")
        return {"available": True, "items": [self._service_item(response.message,
            title=f"Outreach draft for {contact.name}", status=response.message.delivery_status.value,
            details={"conversation_reference": response.conversation.id,
                "message_reference": response.message.id, "contact_name": contact.name,
                "recipient_email": (getattr(contact, "email", None)
                    if getattr(contact, "email", None) and getattr(contact, "is_verified", False) else None),
                "recipient_email_status": ("verified"
                    if getattr(contact, "email", None) and getattr(contact, "is_verified", False)
                    else "missing_or_unverified"),
                "template_version": response.message.template_version,
                "subject": response.message.subject, "body": response.message.body,
                "requires_manual_action": response.message.requires_manual_action,
                "manual_action_reason": response.message.manual_action_reason,
                "sent": False})],
            "message": "The draft is saved for human review. No email or platform message was sent."}

    def dispatch_approved_communication(self, context: TrustedBusinessContext, arguments: Any,
                                        *, idempotency_key: str | None = None) -> dict[str, Any]:
        """Dispatch one reviewed email draft through the existing guarded service."""
        service = self._require_service(context, self._communications, "communication")
        if context.role != "admin":
            raise PermissionError("Only an organization Admin can authorize external email dispatch.")
        if not idempotency_key:
            raise ValueError("A durable delivery identifier is required.")
        if not getattr(service, "external_dispatch_enabled", False):
            return {"available": False, "items": [],
                    "message": "External email delivery is disabled or its provider is not configured. The draft remains saved."}
        detail = service.get_conversation_detail(arguments.communication_reference)
        draft = next((message for message in reversed(detail.messages)
            if message.direction.value == "outbound"
            and message.delivery_status == DeliveryStatus.MANUAL_PENDING
            and message.sent_at is None), None)
        if draft is None:
            return {"available": False, "items": [],
                    "message": "No unsent draft is available in that conversation. No email was sent."}
        if draft.channel != CommunicationChannel.EMAIL:
            raise ValueError("Only email drafts can be sent through the configured email provider.")
        payload = SendMessageRequest(
            channel=CommunicationChannel.EMAIL,
            message_kind=draft.message_kind,
            subject=draft.subject,
            body=draft.body,
            context=dict(draft.context),
            idempotency_key=f"agent-email-dispatch:{hashlib.sha256((context.organization_id + ':' + idempotency_key).encode()).hexdigest()}",
            mark_manual_sent=False,
        )
        response = service.dispatch_reviewed_email_draft(
            detail.conversation.id, draft.id, confirmed=True,
            idempotency_key=payload.idempotency_key, actor_user_id=context.user_id,
        )
        status_value = str(getattr(response.message.delivery_status, "value", response.message.delivery_status))
        if status_value not in {DeliveryStatus.SENT.value, DeliveryStatus.DELIVERED.value}:
            return {"available": False, "items": [],
                    "message": "The email was not accepted for delivery. The saved communication remains available for review."}
        return {"available": True, "items": [self._service_item(
            response.message, title="Email accepted by provider", status=status_value,
            details={"conversation_reference": response.conversation.id,
                "message_reference": response.message.id,
                "provider_reference": response.message.external_message_id,
                "delivery_confirmed": status_value == DeliveryStatus.DELIVERED.value})],
            "message": ("The configured email provider accepted the message. Inbox delivery has not been confirmed."
                        if status_value == DeliveryStatus.SENT.value else "Email delivery was confirmed by the provider.")}

    def edit_draft(self, context: TrustedBusinessContext, arguments: Any,
                   *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to revise a draft.")
        detail = service.get_conversation_detail(arguments.conversation_reference)
        original = next((row for row in detail.messages if row.id == arguments.message_reference), None)
        if original is None:
            raise PermissionError("The draft is not available in this conversation's authorized scope.")
        if (original.direction.value != "outbound"
                or original.delivery_status not in {DeliveryStatus.DRAFT, DeliveryStatus.MANUAL_PENDING}
                or original.sent_at is not None or original.external_message_id is not None
                or original.message_kind == MessageKind.CLIENT_REPLY):
            return {"available": False, "items": [],
                    "message": "Only an unsent draft can be revised. Sent communication history is immutable."}
        revision_of = original.context.get("revision_of_message_id") or original.id
        prior_revisions = [row for row in detail.messages
            if row.context.get("revision_of_message_id") == revision_of]
        revision_number = len(prior_revisions) + 1
        scoped_key = "agent-draft-revision:" + hashlib.sha256(
            f"{context.organization_id}:{detail.conversation.id}:{original.id}:{idempotency_key}".encode()
        ).hexdigest()
        response = service.send_conversation_message(detail.conversation.id, SendMessageRequest(
            channel=CommunicationChannel.MANUAL,
            message_kind=original.message_kind,
            subject=arguments.subject if arguments.subject is not None else original.subject,
            body=arguments.body,
            context={"revision_of_message_id": revision_of,
                     "revision_number": str(revision_number)},
            idempotency_key=scoped_key,
            mark_manual_sent=False,
        ), actor_user_id=context.user_id)
        if response.message.delivery_status != DeliveryStatus.MANUAL_PENDING or response.message.sent_at is not None:
            raise RuntimeError("The communication service did not confirm the revised draft remains unsent.")
        return {"available": True, "items": [self._service_item(response.message,
            title=f"Draft revision {revision_number}", status=response.message.delivery_status.value,
            details={"conversation_reference": detail.conversation.id,
                "revised_existing_draft": True, "revision_number": revision_number,
                "subject": response.message.subject, "body": response.message.body,
                "sent": False})],
            "message": "A new unsent draft revision was saved for human review. The previous draft remains in history."}

    def communication_history(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        status = ConversationStatus(arguments.status) if arguments.status else None
        conversations = service.list_conversations(project_id=arguments.opportunity_reference,
            status=status, limit=arguments.limit).conversations
        items = []
        for conversation in conversations:
            detail = service.get_conversation_detail(conversation.id)
            messages = detail.messages[-5:]
            items.append(self._service_item(conversation, title=f"Conversation · {conversation.channel.value}",
                status=conversation.status.value, details={"owner_user_id": conversation.owner_user_id,
                    "initial_outreach_sent": conversation.initial_outreach_sent,
                    "last_outbound_at": conversation.last_outbound_at.isoformat() if conversation.last_outbound_at else None,
                    "last_inbound_at": conversation.last_inbound_at.isoformat() if conversation.last_inbound_at else None,
                    "message_count": len(detail.messages), "recent_messages": [{
                        "direction": message.direction.value, "kind": message.message_kind.value,
                        "delivery_status": message.delivery_status.value,
                        "created_at": message.created_at.isoformat(),
                        "body_preview": message.body[:500],
                    } for message in messages]}))
        return {"available": True, "items": items,
                "message": f"Found {len(items)} conversation{'s' if len(items) != 1 else ''} in your authorized scope."}

    @staticmethod
    def _reply_assessment(body: str) -> tuple[str, str]:
        value = body.casefold()
        if re.search(r"\b(stop|unsubscribe|opt\s*out|remove me|do not contact|don't contact)\b", value):
            return "opt_out", "Respect the request immediately and do not contact this person again."
        if re.search(r"\b(not interested|no thanks|decline|not proceeding|pass on this)\b", value):
            return "declined", "Record the decline and stop follow-ups for this conversation."
        if re.search(r"\b(price|pricing|budget|discount|contract|legal|deadline|scope|terms|commitment)\b", value):
            return "sensitive_review", "Route pricing, scope, timing, and contract questions to an authorized human reviewer."
        if re.search(r"\b(interested|sounds good|let's talk|let us talk|schedule a meeting|book a call)\b", value):
            return "interested", "Acknowledge the interest and have the assigned owner confirm the next step."
        if "?" in body or re.search(r"\b(could you|can you|please explain|what is|how does)\b", value):
            return "question", "Review the question and prepare a factual, human-reviewed response."
        return "needs_review", "The reply is ambiguous. Ask the opportunity owner to review it before responding."

    def review_reply(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        detail = service.get_conversation_detail(arguments.conversation_reference)
        last_inbound = next((row for row in reversed(detail.messages) if row.direction.value == "inbound"), None)
        if last_inbound is None:
            return {"available": True, "items": [], "message": "There is no recorded client reply to review yet."}
        intent, recommendation = self._reply_assessment(last_inbound.body)
        items = [self._service_item(last_inbound, title=f"Reply review · {intent}", status=intent,
            details={"recommended_next_action": recommendation,
                     "message_reference": last_inbound.id, "conversation_reference": detail.conversation.id,
                     "requires_human_review": intent in {"opt_out", "declined", "sensitive_review", "needs_review"}})]
        return {"available": True, "items": items,
                "message": f"This reply appears to be {intent.replace('_', ' ')}. {recommendation}"}

    def record_inbound_reply(self, context: TrustedBusinessContext, arguments: Any,
                             *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to record a reply.")
        intent, recommendation = self._reply_assessment(arguments.body)
        channel = CommunicationChannel(arguments.channel) if arguments.channel else None
        scoped_key = "agent-inbound:" + hashlib.sha256(
            f"{context.organization_id}:{arguments.conversation_reference}:{idempotency_key}".encode()
        ).hexdigest()
        response = service.record_inbound_reply(arguments.conversation_reference, InboundReplyRequest(
            body=arguments.body, channel=channel,
            is_opt_out=arguments.is_opt_out or intent == "opt_out",
            is_decline=arguments.is_decline or intent == "declined",
            external_message_id=arguments.external_message_id,
            idempotency_key=scoped_key,
        ), actor_user_id=context.user_id)
        return {"available": True, "items": [self._service_item(response.message,
            title=f"Recorded reply · {intent.replace('_', ' ')}", status=response.conversation.status.value,
            details={"conversation_reference": response.conversation.id,
                "message_reference": response.message.id, "idempotent_replay": response.idempotent_replay,
                "recommended_next_action": recommendation})],
            "message": "The received reply was recorded in the organization conversation history. " + recommendation}

    def prepare_reply(self, context: TrustedBusinessContext, arguments: Any,
                      *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._communications, "communication")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required before saving a reply draft.")
        detail = service.get_conversation_detail(arguments.conversation_reference)
        if any(row.direction.value == "inbound" and self._reply_assessment(row.body)[0] == "opt_out"
               for row in detail.messages[-5:]):
            return {"available": False, "items": [], "message": "This contact has asked not to be contacted. No reply draft was created."}
        last_inbound = next((row for row in reversed(detail.messages) if row.direction.value == "inbound"), None)
        if last_inbound is None:
            return {"available": False, "items": [], "message": "Record a received reply before preparing a response draft."}
        intent, recommendation = self._reply_assessment(last_inbound.body)
        if intent in {"declined", "sensitive_review"}:
            return {"available": False, "items": [], "message": recommendation + " No response draft was created."}
        template = self._template_for_draft(arguments.template_reference, TemplateType.INTERESTED_RESPONSE) if arguments.template_reference else None
        if not arguments.body and template is None:
            template = self._template_for_draft(None, TemplateType.INTERESTED_RESPONSE)
        if not arguments.body and template is None:
            return {"available": False, "items": [],
                    "message": "Choose an active response template or provide a draft for human review."}
        response = service.send_conversation_message(detail.conversation.id, SendMessageRequest(
            channel=CommunicationChannel.MANUAL, message_kind=MessageKind.INTERESTED_RESPONSE,
            template_id=template.id if template else None, subject=arguments.subject,
            body=arguments.body, context={"purpose": arguments.purpose},
            idempotency_key="agent-reply:" + hashlib.sha256(
                f"{context.organization_id}:{idempotency_key}".encode()).hexdigest(),
            mark_manual_sent=False,
        ), actor_user_id=context.user_id)
        if response.message.delivery_status != DeliveryStatus.MANUAL_PENDING or response.message.sent_at is not None:
            raise RuntimeError("The communication service did not confirm draft-only status.")
        return {"available": True, "items": [self._service_item(response.message,
            title=f"Reply draft · {intent.replace('_', ' ')}", status=response.message.delivery_status.value,
            details={"conversation_reference": detail.conversation.id,
                "message_reference": response.message.id, "subject": response.message.subject,
                "body": response.message.body, "sent": False})],
            "message": "The reply draft is saved for human review. It has not been sent."}

    def schedule_follow_up(self, context: TrustedBusinessContext, arguments: Any,
                           *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required before scheduling a follow-up.")
        if not arguments.conversation_reference:
            raise ValueError("Provide the conversation reference for the follow-up.")
        detail = service.communication_service.get_conversation_detail(arguments.conversation_reference)
        conversation = detail.conversation
        if conversation.initial_outreach_sent is not True or conversation.last_outbound_at is None:
            return {"available": False, "items": [],
                    "message": "A follow-up can only be scheduled after a confirmed outbound message."}
        stop_reason = service._stop_reason(conversation.project_id, conversation.contact_id)
        if stop_reason:
            return {"available": False, "items": [], "message": f"A follow-up was not scheduled. {stop_reason}"}
        config = service.get_config(conversation.project_id)
        if config is None:
            return {"available": False, "items": [],
                    "message": "An Admin must save follow-up intervals for this opportunity before a follow-up can be scheduled."}
        if not config.enabled:
            return {"available": False, "items": [], "message": "Follow-ups are disabled for this opportunity."}
        if arguments.stage > len(config.interval_hours):
            return {"available": False, "items": [],
                    "message": "This follow-up stage has no saved interval. Ask an Admin to update the opportunity's follow-up policy."}
        interval = config.interval_hours[arguments.stage - 1]
        if arguments.interval_hours is not None and arguments.interval_hours != interval:
            raise ValueError("The requested interval does not match the saved organization follow-up policy.")
        template = self._templates.get_template(arguments.template_reference) if arguments.template_reference else None
        if template is not None and (not template.is_active or template.template_type != TemplateType.FOLLOW_UP):
            raise ValueError("Choose an active follow-up template.")
        due_at = datetime.now(timezone.utc) + timedelta(hours=interval)
        scoped_key = "agent-follow-up:" + hashlib.sha256(
            f"{context.organization_id}:{arguments.conversation_reference}:{idempotency_key}".encode()
        ).hexdigest()
        record = service.create_follow_up(FollowUpCreate(
            project_id=conversation.project_id, contact_id=conversation.contact_id,
            due_at=due_at, interval_hours=interval, stage=arguments.stage,
            mode=FollowUpMode.MANUAL, channel=conversation.channel,
            template_id=template.id if template else None, subject=arguments.subject,
            body=arguments.body, idempotency_key=scoped_key, max_retries=config.max_retries,
        ), actor_user_id=context.user_id)
        return {"available": True, "items": [self._service_item(record,
            title=f"Follow-up stage {record.stage}", status=record.status.value,
            details={"conversation_reference": record.conversation_id,
                "due_at": record.due_at.isoformat(), "mode": record.mode.value,
                "channel": record.channel.value, "attempt_limit": record.max_retries,
                "message_prepared": bool(record.body or record.template_id), "sent": False})],
            "message": "The follow-up is saved as a manual-review task. No message was sent and unattended scheduling remains off."}

    def update_follow_up(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to update a follow-up.")
        existing = service.repository.get_follow_up(arguments.follow_up_reference)
        if existing is None:
            raise ValueError("The follow-up is not available in your authorized scope.")
        changed_fields = frozenset(arguments.model_fields_set) & frozenset(
            {"stage", "interval_hours", "template_reference", "subject", "body"}
        )
        template_id = existing.template_id
        if "template_reference" in changed_fields:
            template = self._templates.get_template(arguments.template_reference) if arguments.template_reference else None
            if template is None or not template.is_active or template.template_type != TemplateType.FOLLOW_UP:
                raise ValueError("Choose an active follow-up template.")
            template_id = template.id
        record = service.update_follow_up_task(
            existing.id, context=context, idempotency_key=idempotency_key,
            stage=arguments.stage, interval_hours=arguments.interval_hours,
            template_id=template_id, subject=arguments.subject, body=arguments.body,
            changed_fields=frozenset("template_id" if item == "template_reference" else item
                                     for item in changed_fields),
        )
        return {"available": True, "items": [self._service_item(record,
            title=f"Follow-up stage {record.stage}", status=record.status.value,
            details={"opportunity_reference": record.project_id,
                "due_at": record.due_at.isoformat(), "attempt_limit": record.max_retries,
                "message_prepared": bool(record.body or record.template_id), "sent": False})],
            "message": "The pending follow-up was updated under the saved organization policy. It remains manual-review only."}

    def update_follow_up_config(self, context: TrustedBusinessContext, arguments: Any,
                                *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if context.role != "admin":
            raise PermissionError("Organization Admin authorization is required to change follow-up policy.")
        if not idempotency_key:
            raise ValueError("A durable approval request identifier is required to change follow-up policy.")
        existing = service.get_config(arguments.opportunity_reference)
        existing_intervals = list(existing.interval_hours) if existing else [72, 120, 168]
        updates: dict[str, Any] = {}
        if arguments.interval_days is not None:
            hours = arguments.interval_days * 24
            updates["interval_hours"] = [hours] * max(1, len(existing_intervals))
        if arguments.max_retries is not None:
            updates["max_retries"] = arguments.max_retries
        saved = service.update_config(
            arguments.opportunity_reference,
            FollowUpConfigUpdate(**updates),
            actor_user_id=context.user_id,
        )
        return {"available": True, "items": [self._service_item(
            saved, title="Follow-up policy", status="saved",
            details={"opportunity_reference": saved.project_id,
                     "interval_hours": saved.interval_hours,
                     "max_retries": saved.max_retries,
                     "mode": saved.mode.value,
                     "enabled": saved.enabled,
                     "updated_by": saved.updated_by,
                     "updated_at": saved.updated_at.isoformat(),
                     "external_execution_enabled": False})],
            "message": "The Admin-approved follow-up settings were saved. Follow-up messages remain manual-review only and existing reply, opt-out, closure, and pause stop conditions still apply."}

    def resolve_reminder(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to resolve a reminder.")
        reminder = service.resolve_reminder(
            arguments.reminder_reference, context=context,
            resolution=arguments.resolution, idempotency_key=idempotency_key,
        )
        return {"available": True, "items": [self._service_item(reminder,
            title=reminder.title, status="resolved", details={
                "project_reference": reminder.project_id,
                "is_read": reminder.is_read,
                "is_resolved": reminder.is_resolved,
                "resolution": reminder.resolution,
            })], "message": "The reminder was resolved and the action was recorded in its history."}

    def cancel_follow_up(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to cancel a follow-up.")
        if not arguments.follow_up_reference:
            raise ValueError("Provide the follow-up reference to cancel.")
        record = service.repository.get_follow_up(arguments.follow_up_reference)
        if record is None:
            raise ValueError("The follow-up is not available in your authorized scope.")
        if record.status == FollowUpStatus.CANCELLED:
            return {"available": True, "items": [self._service_item(record,
                title=f"Follow-up stage {record.stage}", status=record.status.value)],
                "message": "This follow-up is already cancelled; no duplicate transition was recorded."}
        cancelled = service.cancel_follow_up(record.id, reason=arguments.instruction or "Cancelled by approved assistant action.",
            actor_user_id=context.user_id)
        return {"available": True, "items": [self._service_item(cancelled,
            title=f"Follow-up stage {cancelled.stage}", status=cancelled.status.value,
            details={"project_id": cancelled.project_id, "cancelled_at": cancelled.cancelled_at.isoformat() if cancelled.cancelled_at else None})],
            "message": "The follow-up was cancelled. Its history remains available."}

    def list_follow_ups(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        status = FollowUpStatus(arguments.status) if arguments.status else None
        result = service.list_follow_ups(project_id=arguments.opportunity_reference, status=status,
            overdue_only=arguments.overdue_only, upcoming_only=arguments.upcoming_only,
            limit=arguments.limit)
        items = [self._service_item(row, title=f"Follow-up stage {row.stage}", status=row.status.value,
            details={"opportunity_reference": row.project_id, "contact_reference": row.contact_id,
                "conversation_reference": row.conversation_id, "due_at": row.due_at.isoformat(),
                "mode": row.mode.value, "attempts": row.retry_count, "attempt_limit": row.max_retries,
                "channel": row.channel.value, "history_count": len(row.history)})
            for row in result.follow_ups]
        return {"available": True, "items": items,
                "message": f"Found {result.total} follow-up task{'s' if result.total != 1 else ''} in your authorized scope."}

    def create_reminder(self, context: TrustedBusinessContext, arguments: Any,
                        *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required before creating a reminder.")
        due_at = datetime.now(timezone.utc) + timedelta(hours=arguments.due_in_hours) if arguments.due_in_hours else None
        record = service.create_internal_reminder(context=context, project_id=arguments.opportunity_reference,
            title=arguments.title, message=arguments.message, due_at=due_at,
            follow_up_id=arguments.follow_up_reference, idempotency_key=idempotency_key)
        return {"available": True, "items": [self._service_item(record, title=record.title,
            status="read" if record.is_read else "pending",
            details={"opportunity_reference": record.project_id,
                "due_at": record.due_at.isoformat() if record.due_at else None,
                "follow_up_reference": record.follow_up_id, "is_read": record.is_read})],
            "message": "The internal reminder is saved for the authenticated user."}

    def list_reminders(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        result = service.list_reminders(unread_only=arguments.unread_only, limit=arguments.limit)
        items = [self._service_item(row, title=row.title, status="read" if row.is_read else "pending",
            details={"message": row.message, "opportunity_reference": row.project_id,
                "due_at": row.due_at.isoformat() if row.due_at else None,
                "created_at": row.created_at.isoformat(), "follow_up_reference": row.follow_up_id})
            for row in result.reminders]
        return {"available": True, "items": items,
                "message": f"Found {result.total} internal reminder{'s' if result.total != 1 else ''} assigned to you."}

    def acknowledge_reminder(self, context: TrustedBusinessContext, arguments: Any,
                             *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to acknowledge a reminder.")
        record = service.mark_reminder_read(arguments.reminder_reference, context=context)
        return {"available": True, "items": [self._service_item(record, title=record.title,
            status="read", details={"opportunity_reference": record.project_id,
                "due_at": record.due_at.isoformat() if record.due_at else None})],
            "message": "The reminder was acknowledged."}

    def create_escalation(self, context: TrustedBusinessContext, arguments: Any,
                          *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required before creating an escalation.")
        record = service.create_escalation(EscalationCreate(
            reason=EscalationReason(arguments.reason), severity=EscalationSeverity(arguments.severity),
            recipient_role=arguments.recipient_role,
            project_id=arguments.opportunity_reference, contact_id=arguments.contact_reference,
            follow_up_id=arguments.follow_up_reference, details=arguments.details,
            idempotency_key=idempotency_key,
        ))
        return {"available": True, "items": [self._service_item(record,
            title=f"{record.severity.value.title()} escalation · {record.reason.value.replace('_', ' ')}",
            status=record.status.value, details={"opportunity_reference": record.project_id,
                "follow_up_reference": record.follow_up_id, "responsible_user_id": record.responsible_user_id,
                "history": record.history})],
            "message": "The internal escalation was saved for human review. No client message was sent."}

    def list_escalations(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        result = service.list_escalations(project_id=arguments.opportunity_reference,
            active_only=arguments.active_only, limit=arguments.limit)
        items = [self._service_item(row,
            title=f"{row.severity.value.title()} escalation · {row.reason.value.replace('_', ' ')}",
            status=row.status.value, details={"opportunity_reference": row.project_id,
                "follow_up_reference": row.follow_up_id, "details": row.details,
                "responsible_user_id": row.responsible_user_id,
                "history": row.history}) for row in result.escalations]
        return {"available": True, "items": items,
                "message": f"Found {result.total} escalation record{'s' if result.total != 1 else ''} in your authorized scope."}

    def acknowledge_escalation(self, context: TrustedBusinessContext, arguments: Any,
                               *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to acknowledge an escalation.")
        record = service.acknowledge_escalation(arguments.escalation_reference, actor_user_id=context.user_id)
        return {"available": True, "items": [self._service_item(record,
            title=f"Escalation · {record.reason.value.replace('_', ' ')}", status=record.status.value,
            details={"opportunity_reference": record.project_id, "history": record.history})],
            "message": "The escalation was acknowledged and its history was preserved."}

    def resolve_escalation(self, context: TrustedBusinessContext, arguments: Any,
                           *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._follow_ups, "follow-up")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to resolve an escalation.")
        if not arguments.resolution:
            raise ValueError("Add a short resolution note before closing the escalation.")
        record = service.resolve_escalation(arguments.escalation_reference,
            actor_user_id=context.user_id, resolution=arguments.resolution)
        return {"available": True, "items": [self._service_item(record,
            title=f"Escalation · {record.reason.value.replace('_', ' ')}", status=record.status.value,
            details={"opportunity_reference": record.project_id, "resolution": record.resolution,
                "history": record.history})],
            "message": "The escalation was resolved with a recorded note."}

    # Batch E: proposal and deal actions. All identifiers are resolved by the
    # existing request-scoped services; model arguments never select a tenant.
    def list_deals(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        response = service.list_deals(search=arguments.query, limit=arguments.limit)
        items = []
        for deal in response.deals:
            items.append({
                "id": str(deal.id), "title": str(deal.title)[:200],
                "status": getattr(deal.status, "value", str(deal.status)),
                "category": "deal", "source": "persisted_deal",
                "details": {
                    "stage": getattr(deal.stage, "value", str(deal.stage)),
                    "owner_user_id": deal.owner_user_id,
                    "next_action": deal.next_action,
                    "next_action_due_at": deal.next_action_due_at.isoformat() if deal.next_action_due_at else None,
                    "expected_close_at": deal.expected_close_at.isoformat() if deal.expected_close_at else None,
                    "created_at": deal.created_at.isoformat(),
                },
            })
        return {"available": True, "items": items,
                "message": f"Found {response.total} deal record{'s' if response.total != 1 else ''} in your authorized scope."}

    def create_deal(self, context: TrustedBusinessContext, arguments: Any,
                    *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to create a deal.")
        deal = service.create_deal(DealCreate(
            project_id=arguments.opportunity_reference,
            contact_id=arguments.contact_reference,
            title=arguments.title,
            description=arguments.description,
            idempotency_key=idempotency_key,
        ), actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{
            "id": deal.id, "title": deal.title, "status": deal.status.value,
            "category": "deal", "details": {"stage": deal.stage.value,
                "owner_user_id": deal.owner_user_id, "opportunity_reference": deal.project_id},
        }], "message": "The eligible opportunity was saved as a deal. No client communication was sent."}

    def deal_history(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        history = service.get_history(arguments.deal_reference, actor_role=context.role)
        stages = [{"from": item.from_stage.value if item.from_stage else None,
                   "to": item.to_stage.value, "reason": item.reason,
                   "at": item.changed_at.isoformat()} for item in history.stages[-20:]]
        activities = [{"type": item.activity_type.value, "description": item.description[:500],
                       "at": item.created_at.isoformat()} for item in history.activities[-20:]]
        ownership = [{"from": item.from_owner_user_id, "to": item.to_owner_user_id,
                      "reason": item.reason, "at": item.changed_at.isoformat()}
                     for item in history.ownership[-20:]]
        return {"available": True, "items": [{"id": arguments.deal_reference,
            "title": "Deal activity history", "category": "deal_history",
            "details": {"stage_changes": stages, "ownership_changes": ownership,
                        "activities": activities}}],
            "message": "Retrieved recorded deal history in your authorized scope."}

    def update_deal_next_action(self, context: TrustedBusinessContext, arguments: Any,
                                *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to update a deal.")
        deal = service.update_deal(arguments.deal_reference,
            DealUpdate(next_action=arguments.next_action),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": deal.id, "title": deal.title,
            "status": deal.status.value, "category": "deal",
            "details": {"stage": deal.stage.value, "next_action": deal.next_action}}],
            "message": "The internal next action was recorded. No client commitment was made."}

    def hold_deal(self, context: TrustedBusinessContext, arguments: Any,
                  *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to hold a deal.")
        deal = service.hold_deal(arguments.deal_reference,
            DealHoldRequest(reason=arguments.reason), actor_user_id=context.user_id,
            actor_role=context.role)
        return {"available": True, "items": [{"id": deal.id, "title": deal.title,
            "status": deal.status.value, "category": "deal", "details": {"stage": deal.stage.value}}],
            "message": "The deal was placed on hold with its history recorded."}

    def resume_deal(self, context: TrustedBusinessContext, arguments: Any,
                    *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to resume a deal.")
        deal = service.resume_deal(arguments.deal_reference,
            DealResumeRequest(reason=arguments.reason), actor_user_id=context.user_id,
            actor_role=context.role)
        return {"available": True, "items": [{"id": deal.id, "title": deal.title,
            "status": deal.status.value, "category": "deal", "details": {"stage": deal.stage.value}}],
            "message": "The deal was resumed through the existing pipeline rules."}

    def transition_deal(self, context: TrustedBusinessContext, arguments: Any,
                        *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to change a deal stage.")
        requested = arguments.requested_stage.strip().upper()
        if requested == "NEXT":
            current = service.get_deal(arguments.deal_reference)
            order = service.STAGE_ORDER
            try:
                index = order.index(current.stage)
            except ValueError as exc:
                raise ValueError("The current deal stage cannot be advanced automatically.") from exc
            if index + 1 >= len(order):
                raise ValueError("There is no next nonterminal deal stage. Closure requires the deal review workflow.")
            target = order[index + 1]
        else:
            try:
                target = DealStage(requested)
            except ValueError as exc:
                raise ValueError("Choose a supported pipeline stage. Won and Lost require the explicit deal review workflow.") from exc
        deal = service.transition_stage(arguments.deal_reference,
            DealStageUpdate(stage=target, reason=arguments.reason),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": deal.id, "title": deal.title,
            "status": deal.status.value, "category": "deal", "details": {"stage": deal.stage.value}}],
            "message": f"The deal moved to {deal.stage.value}. The existing transition rules and audit history were applied."}

    def close_deal(self, context: TrustedBusinessContext, arguments: Any,
                   *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to close a deal.")
        deal = service.close_deal(arguments.deal_reference,
            DealCloseRequest(stage=arguments.outcome, reason=arguments.reason), context=context)
        return {"available": True, "items": [{"id": deal.id, "title": deal.title,
            "status": deal.status.value, "category": "deal",
            "details": {"stage": deal.stage.value, "decision_reason": arguments.reason}}],
            "message": f"The deal was explicitly recorded as {arguments.outcome}. The authorized business review and audit controls were applied; no client message was sent."}

    def reopen_deal(self, context: TrustedBusinessContext, arguments: Any,
                    *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._deals, "deal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to reopen a deal.")
        deal = service.reopen_deal(arguments.deal_reference,
            DealReopenRequest(stage=arguments.stage, reason=arguments.reason),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": deal.id, "title": deal.title,
            "status": deal.status.value, "category": "deal",
            "details": {"stage": deal.stage.value, "decision_reason": arguments.reason}}],
            "message": "The deal was reopened through the existing pipeline rules and audit history. No external action occurred."}

    def create_proposal_draft(self, context: TrustedBusinessContext, arguments: Any,
                              *, idempotency_key: str | None = None) -> dict[str, Any]:
        deals = self._require_service(context, self._deals, "deal")
        proposals = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to create a proposal.")
        deal = deals.get_deal(arguments.deal_reference)
        query = " ".join(filter(None, [arguments.purpose, deal.title, deal.description]))[:1000]
        sources: list[dict[str, Any]] = []
        knowledge_status = "unavailable"
        if self._knowledge is not None:
            try:
                entries = self._knowledge.retrieve_relevant(context.organization_id, query, limit=3)
                sources = [{"title": str(entry.get("title") or "Approved company reference")[:200],
                            "version": entry.get("version_number"),
                            "href": entry.get("href")}
                           for entry in entries if entry.get("is_approved") and entry.get("is_active")]
                knowledge_status = "available" if sources else "no_matching_evidence"
            except Exception:
                knowledge_status = "temporarily_unavailable"
        preview = None
        template_label = None
        if arguments.template_reference:
            templates = self._require_service(context, self._templates, "template")
            template = templates.get_template(arguments.template_reference)
            if not template.is_active or template.template_type != TemplateType.PROPOSAL_COVER:
                raise ValueError("Select an active approved proposal-cover template.")
            rendered = templates.preview_template(template.id, TemplatePreviewRequest(
                project_id=deal.project_id, contact_id=deal.contact_id,
            ))
            template_label = {"name": template.name, "version": rendered.version}
            preview = {"subject": rendered.rendered_subject,
                       "body": rendered.rendered_body[:3000],
                       "source_titles": [source["title"] for source in sources]}
        title = arguments.title or f"Proposal: {deal.title}"[:200]
        proposal = proposals.create_proposal(ProposalCreate(
            deal_id=deal.id, title=title,
            description=arguments.description if arguments.description is not None else deal.description,
            scope_of_work=arguments.scope_of_work, objectives=arguments.objectives,
            deliverables=arguments.deliverables,
            milestones=[ProposalMilestone(**item.model_dump()) for item in arguments.milestones],
            assumptions=arguments.assumptions, exclusions=arguments.exclusions,
            estimated_timeline=arguments.estimated_timeline,
            idempotency_key=idempotency_key,
        ), actor_user_id=context.user_id, actor_role=context.role)
        missing = []
        if not proposal.scope_of_work:
            missing.append("confirmed project scope")
        if not proposal.deliverables:
            missing.append("specific deliverables")
        if not proposal.estimated_timeline:
            missing.append("a human-confirmed delivery timeline")
        if not sources:
            missing.append("matching approved company capability evidence")
        missing.append("approved pricing; no amount was inferred")
        return {"available": True, "items": [{"id": proposal.id, "title": proposal.title,
            "status": proposal.status.value, "category": "proposal",
            "details": {"deal_reference": proposal.deal_id, "version": proposal.current_version,
                "objectives": getattr(proposal, "objectives", None),
                "scope_of_work": proposal.scope_of_work,
                "deliverables": proposal.deliverables,
                "milestones": [item.model_dump(mode="json") for item in getattr(proposal, "milestones", ())],
                "estimated_timeline": proposal.estimated_timeline,
                "pricing_status": proposal.pricing_status.value, "missing_information": missing,
                "knowledge_status": knowledge_status, "sources": sources,
                "selected_template": template_label, "template_preview": preview,
                "external_submission": "not performed"}}],
            "message": "Created an internal proposal draft. Missing requirements remain blank; no pricing, delivery commitment, approval, or external submission was inferred."}

    def update_proposal_draft(self, context: TrustedBusinessContext, arguments: Any,
                              *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to revise a proposal.")
        payload = ProposalUpdate(
            title=arguments.title, description=arguments.description,
            scope_of_work=arguments.scope_of_work, objectives=arguments.objectives,
            deliverables=arguments.deliverables,
            milestones=([ProposalMilestone(**item.model_dump()) for item in arguments.milestones]
                        if arguments.milestones is not None else None),
            assumptions=arguments.assumptions, exclusions=arguments.exclusions,
            estimated_timeline=arguments.estimated_timeline,
            revision_reason=arguments.revision_reason,
        )
        proposal = service.update_proposal(arguments.proposal_reference, payload,
            actor_user_id=context.user_id, actor_role=context.role)
        versions = service.list_versions(proposal.id)
        return {"available": True, "items": [{"id": proposal.id, "title": proposal.title,
            "status": proposal.status.value, "category": "proposal",
            "details": {"version": proposal.current_version, "version_count": versions.total,
                        "objectives": proposal.objectives,
                        "milestone_count": len(proposal.milestones),
                        "pricing_status": proposal.pricing_status.value,
                        "revision_reason": arguments.revision_reason}}],
            "message": "The proposal draft was revised and its version history was preserved."}

    def submit_proposal_review(self, context: TrustedBusinessContext, arguments: Any,
                               *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to submit a proposal for review.")
        proposal = service.submit_approval(arguments.proposal_reference,
            ProposalActionRequest(comments=arguments.comments, idempotency_key=idempotency_key),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": proposal.id, "title": proposal.title,
            "status": proposal.status.value, "category": "proposal",
            "details": {"version": proposal.current_version,
                        "approval_status": "pending human review"}}],
            "message": "The proposal is awaiting internal human review. It has not been approved or sent."}

    def approve_proposal(self, context: TrustedBusinessContext, arguments: Any,
                         *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to record proposal approval.")
        proposal = service.approve_proposal(arguments.proposal_reference,
            ProposalActionRequest(comments=arguments.comments, idempotency_key=idempotency_key),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": proposal.id, "title": proposal.title,
            "status": proposal.status.value, "category": "proposal",
            "details": {"version": proposal.current_version,
                "review": "authorized Admin approval", "external_submission": "not performed"}}],
            "message": "The proposal was approved internally by an authorized reviewer. It was not shared with the client."}

    def reject_proposal(self, context: TrustedBusinessContext, arguments: Any,
                        *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to record proposal rejection.")
        proposal = service.reject_proposal(arguments.proposal_reference,
            ProposalRejectRequest(reason=arguments.reason, idempotency_key=idempotency_key),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": proposal.id, "title": proposal.title,
            "status": proposal.status.value, "category": "proposal",
            "details": {"version": proposal.current_version, "review_reason": arguments.reason,
                "external_submission": "not performed"}}],
            "message": "The proposal review decision was recorded with its reason. No client communication occurred."}

    def mark_proposal_ready(self, context: TrustedBusinessContext, arguments: Any,
                            *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to prepare a proposal for sharing.")
        proposal = service.mark_ready(arguments.proposal_reference,
            ProposalActionRequest(comments=arguments.comments, idempotency_key=idempotency_key),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": proposal.id, "title": proposal.title,
            "status": proposal.status.value, "category": "proposal",
            "details": {"version": proposal.current_version,
                        "pricing_status": proposal.pricing_status.value,
                        "external_submission": "not performed"}}],
            "message": "The approved proposal is ready for an authorized sharing workflow. Nothing was sent externally."}

    def proposal_history(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        deals = self._require_service(context, self._deals, "deal")
        proposals = self._require_service(context, self._proposals, "proposal")
        rows = []
        if arguments.proposal_reference:
            rows = [proposals.get_proposal(arguments.proposal_reference)]
        else:
            if arguments.deal_reference:
                deal_rows = [deals.get_deal(arguments.deal_reference)]
            else:
                deal_rows = deals.list_deals(limit=500).deals
            for deal in deal_rows:
                rows.extend(proposals.list_proposals(deal.id).proposals)
        if arguments.status:
            wanted = arguments.status.casefold()
            rows = [row for row in rows if row.status.value.casefold() == wanted
                    or row.pricing_status.value.casefold() == wanted]
        rows = rows[:arguments.limit]
        items = []
        for proposal in rows:
            versions = proposals.list_versions(proposal.id)
            audits = proposals.list_audit(proposal.id, actor_role=context.role)
            items.append({"id": proposal.id, "title": proposal.title,
                "status": proposal.status.value, "category": "proposal",
                "details": {"deal_reference": proposal.deal_id,
                    "current_version": proposal.current_version,
                    "version_count": versions.total,
                    "pricing_status": proposal.pricing_status.value,
                    "approval_history": [{"event": row.event_type,
                        "description": row.description, "at": row.created_at.isoformat()}
                        for row in audits[-10:] if "approv" in row.event_type or "pric" in row.event_type]}})
        return {"available": True, "items": items,
            "message": f"Found {len(items)} proposal record{'s' if len(items) != 1 else ''} in your authorized scope."}

    def read_pricing(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        if not arguments.proposal_reference:
            raise ValueError("Provide a proposal reference to review its pricing.")
        service = self._require_service(context, self._proposals, "proposal")
        proposal = service.get_proposal(arguments.proposal_reference)
        summary = service.get_pricing(proposal.id)
        lines = [{"item": line.item_name, "quantity": str(line.quantity),
                  "unit": line.unit, "unit_price": str(line.unit_price),
                  "discount_percent": str(line.discount_percent),
                  "tax_rate": str(line.tax_rate), "total": str(line.final_line_total)}
                 for line in summary.line_items[:20]]
        return {"available": True, "items": [{"id": proposal.id,
            "title": proposal.title, "status": proposal.pricing_status.value,
            "category": "proposal_pricing", "currency": summary.currency,
            "details": {"version": summary.version, "subtotal": str(summary.subtotal),
                "discounts": str(summary.total_discounts), "tax": str(summary.tax_amount),
                "total": str(summary.final_total), "line_items": lines}}],
            "message": "Retrieved the saved proposal pricing. Approval status is shown separately; no price was changed."}

    def save_pricing_draft(self, context: TrustedBusinessContext, arguments: Any,
                           *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to save pricing.")
        payload = PricingRequest(
            currency=arguments.currency,
            pricing_type=arguments.pricing_type,
            line_items=[PricingLineItemCreate(**line.model_dump()) for line in arguments.line_items],
        )
        summary = service.put_pricing(arguments.proposal_reference, payload,
            actor_user_id=context.user_id, actor_role=context.role)
        proposal = service.get_proposal(arguments.proposal_reference)
        return {"available": True, "items": [{"id": proposal.id,
            "title": proposal.title, "status": proposal.pricing_status.value,
            "category": "pricing_draft", "currency": summary.currency,
            "details": {"version": summary.version, "subtotal": str(summary.subtotal),
                "discounts": str(summary.total_discounts), "tax": str(summary.tax_amount),
                "total": str(summary.final_total), "approval_status": proposal.pricing_status.value}}],
            "message": "Saved the supplied pricing as an unapproved draft. No amounts were inferred, approved, or sent."}

    def request_pricing_review(self, context: TrustedBusinessContext, arguments: Any,
                               *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to request pricing review.")
        approval = service.submit_pricing_approval(arguments.proposal_reference,
            PricingApprovalRequest(comments=arguments.comments, idempotency_key=idempotency_key),
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": approval.id,
            "title": "Pricing approval request", "status": approval.status.value,
            "category": "pricing_review", "details": {"proposal_reference": approval.proposal_id,
                "version": approval.version}}],
            "message": "The pricing draft is awaiting an independent authorized reviewer. No approval or external submission occurred."}

    def negotiation_history(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        deals = self._require_service(context, self._deals, "deal")
        proposals = self._require_service(context, self._proposals, "proposal")
        if arguments.proposal_reference:
            proposal_rows = [proposals.get_proposal(arguments.proposal_reference)]
        elif arguments.deal_reference:
            deal = deals.get_deal(arguments.deal_reference)
            proposal_rows = proposals.list_proposals(deal.id).proposals
        else:
            raise ValueError("Provide an authorized deal or proposal reference.")
        items = []
        for proposal in proposal_rows:
            rounds = proposals.list_negotiations(proposal.id, actor_role=context.role)
            for negotiation in rounds.negotiations:
                counteroffers = proposals.list_counteroffers(negotiation.id)
                items.append({"id": negotiation.id,
                    "title": f"Negotiation round {negotiation.round_number}",
                    "status": negotiation.status.value, "category": "negotiation",
                    "details": {"proposal_reference": proposal.id,
                        "recorded_feedback": negotiation.feedback,
                        "requested_scope_changes": negotiation.requested_scope_changes,
                        "requested_price_change": str(negotiation.requested_price_change)
                            if negotiation.requested_price_change is not None else None,
                        "requested_timeline_change": negotiation.requested_timeline_change,
                        "payment_term_requests": negotiation.payment_term_requests,
                        "counteroffers": [{"status": row.status.value,
                            "currency": row.currency, "amount": str(row.counteroffer_amount)
                                if row.counteroffer_amount is not None else None,
                            "created_at": row.created_at.isoformat()} for row in counteroffers[:10]],
                        "created_at": negotiation.created_at.isoformat()}})
        return {"available": True, "items": items[:arguments.limit],
            "message": f"Found {len(items)} recorded negotiation round{'s' if len(items) != 1 else ''}. No unrecorded client response was assumed."}

    def create_counteroffer_draft(self, context: TrustedBusinessContext, arguments: Any,
                                  *, idempotency_key: str | None = None) -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to save a counteroffer draft.")
        negotiation = service.get_negotiation(arguments.negotiation_reference, actor_role=context.role)
        proposal = service.get_proposal(negotiation.proposal_id)
        if proposal.pricing_status.value != "APPROVED":
            raise ValueError("An approved proposal price is required as the counteroffer baseline.")
        pricing = service.get_pricing(proposal.id)
        if not pricing.line_items or pricing.final_total <= 0:
            raise ValueError("A non-zero saved price is required before preparing a counteroffer.")
        payload = CounterofferCreate(
            original_amount=pricing.final_total,
            counteroffer_amount=arguments.counteroffer_amount,
            currency=arguments.currency or pricing.currency,
            requested_scope_changes=arguments.requested_scope_changes,
            requested_timeline_changes=arguments.requested_timeline_changes,
            payment_term_changes=arguments.payment_term_changes,
            reason=arguments.reason,
            submitted_by_party="company",
            idempotency_key=idempotency_key,
        )
        row = service.create_counteroffer(negotiation.id, payload,
            actor_user_id=context.user_id, actor_role=context.role)
        return {"available": True, "items": [{"id": row.id,
            "title": "Counteroffer draft", "status": row.status.value,
            "category": "counteroffer", "currency": row.currency,
            "details": {"proposal_reference": row.proposal_id,
                "original_amount": str(row.original_amount),
                "counteroffer_amount": str(row.counteroffer_amount) if row.counteroffer_amount is not None else None,
                "requested_scope_changes": row.requested_scope_changes,
                "requested_timeline_changes": row.requested_timeline_changes,
                "payment_term_changes": row.payment_term_changes,
                "review_required": True, "external_delivery": "not performed"}}],
            "message": "Saved a company counteroffer draft for internal review. No negotiation message was sent."}

    def decide_counteroffer(self, context: TrustedBusinessContext, arguments: Any,
                            *, idempotency_key: str | None = None,
                            action_id: str = "negotiations.accept_counteroffer") -> dict[str, Any]:
        service = self._require_service(context, self._proposals, "proposal")
        if not idempotency_key:
            raise ValueError("A durable request identifier is required to record a counteroffer decision.")
        request = CounterofferActionRequest(comments=arguments.reason,
                                            idempotency_key=idempotency_key)
        if action_id == "negotiations.accept_counteroffer":
            row = service.accept_counteroffer(arguments.counteroffer_reference, request,
                actor_user_id=context.user_id, actor_role=context.role)
            verb = "accepted"
        elif action_id == "negotiations.reject_counteroffer":
            row = service.reject_counteroffer(arguments.counteroffer_reference, request,
                actor_user_id=context.user_id, actor_role=context.role)
            verb = "rejected"
        else:
            raise ValueError("The requested negotiation decision is not registered.")
        return {"available": True, "items": [{"id": row.id, "title": "Counteroffer decision",
            "status": row.status.value, "category": "counteroffer",
            "details": {"reason": arguments.reason, "external_delivery": "not performed"}}],
            "message": f"The counteroffer was {verb} through the existing independent pricing-review controls. No message was sent."}

    def accept_counteroffer(self, context: TrustedBusinessContext, arguments: Any,
                            *, idempotency_key: str | None = None) -> dict[str, Any]:
        return self.decide_counteroffer(context, arguments, idempotency_key=idempotency_key,
                                        action_id="negotiations.accept_counteroffer")

    def reject_counteroffer(self, context: TrustedBusinessContext, arguments: Any,
                            *, idempotency_key: str | None = None) -> dict[str, Any]:
        return self.decide_counteroffer(context, arguments, idempotency_key=idempotency_key,
                                        action_id="negotiations.reject_counteroffer")

    def business_summary(self, context: TrustedBusinessContext, arguments: Any) -> dict[str, Any]:
        """Compute bounded, role-scoped metrics from existing persisted services."""
        assignments_service = self._require_service(context, self._assignments, "assignment")
        communication = self._require_service(context, self._communications, "communication")
        followups_service = self._require_service(context, self._follow_ups, "follow-up")
        deals_service = self._require_service(context, self._deals, "deal")
        proposals_service = self._require_service(context, self._proposals, "proposal")

        tz = ZoneInfo("Asia/Kolkata")
        today = datetime.now(tz).date()
        if arguments.period == "today":
            start_day = end_day = today
        elif arguments.period == "week":
            start_day, end_day = today - timedelta(days=today.weekday()), today
        elif arguments.period == "month":
            start_day, end_day = today.replace(day=1), today
        elif arguments.period == "custom":
            start_day, end_day = arguments.start_date, arguments.end_date
        else:
            start_day = end_day = None

        def in_period(record: Any) -> bool:
            if start_day is None and end_day is None:
                return True
            value = getattr(record, "created_at", None)
            if value is None and isinstance(record, dict):
                value = record.get("created_at")
            if isinstance(value, str):
                try:
                    value = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    return False
            if not isinstance(value, datetime):
                return False
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            local_day = value.astimezone(tz).date()
            return (start_day is None or local_day >= start_day) and (end_day is None or local_day <= end_day)

        # Keep every service request within conservative repository limits.
        # Reports explicitly identify potentially incomplete result pages.
        page_limit = 100
        report_items: list[dict[str, Any]] = []

        def metric(title: str, value: Any = None, *, unit: str = "records",
                   denominator: int | None = None, status: str = "available",
                   explanation: str | None = None, category: str = "business_metric") -> None:
            report_items.append({"title": title, "status": status, "category": category,
                "details": {"value": value, "unit": unit, "denominator": denominator,
                            "explanation": explanation}})

        associations = self._opportunities.list_associations()
        if any(row.get("organization_id") != context.organization_id for row in associations):
            raise PermissionError("Opportunity data did not match verified organization scope.")
        assignment_response = assignments_service.list_assignments(limit=page_limit, current_only=True)
        assignment_rows = list(assignment_response.assignments)
        assignments_truncated = len(assignment_rows) >= page_limit or int(getattr(assignment_response, "total", len(assignment_rows)) or 0) > len(assignment_rows)
        team_member_ids: set[str] | None = None
        if arguments.team_reference:
            if not context.can_access_team(arguments.team_reference):
                raise PermissionError("The requested team is outside the authenticated member's scope.")
            team_provider = getattr(assignments_service, "team_provider", None)
            list_active_members = getattr(team_provider, "list_active_members", None)
            if not callable(list_active_members):
                raise RuntimeError("Team-filtered reporting is unavailable because scoped membership data is not configured.")
            members = list_active_members(context.organization_id)
            team_member_ids = set()
            for member in members:
                if member.get("organization_id") != context.organization_id:
                    raise PermissionError("Team reporting data did not match verified organization scope.")
                if arguments.team_reference in {str(value) for value in member.get("member_team_ids", ())}:
                    user_id = member.get("user_id")
                    if user_id:
                        team_member_ids.add(str(user_id))
        assigned_ids = {str(row.project_id) for row in assignment_rows}
        team_project_ids = ({str(row.project_id) for row in assignment_rows
                             if str(getattr(row, "assigned_to", "")) in team_member_ids}
                            if team_member_ids is not None else None)
        canonical_ids = [str(row.get("canonical_project_id")) for row in associations
                         if row.get("canonical_project_id")]
        canonical_rows = self._opportunities.get_canonical_projects(canonical_ids)
        canonical_by_id = {str(row.get("id")): row for row in canonical_rows}

        allowed_associations = []
        for row in associations:
            if context.role != "admin" and str(row.get("id")) not in assigned_ids:
                continue
            canonical = canonical_by_id.get(str(row.get("canonical_project_id")))
            if arguments.platform and str((canonical or {}).get("source_platform") or
                    (canonical or {}).get("platform") or row.get("source_platform") or "").casefold() != arguments.platform.casefold():
                continue
            if arguments.technology and arguments.technology.casefold() not in {
                str(value).casefold() for value in (canonical or {}).get("required_technologies", [])
            }:
                continue
            if arguments.employee_reference and str(row.get("id")) not in {
                str(item.project_id) for item in assignment_rows
                if str(getattr(item, "assigned_to", "")) == arguments.employee_reference
            }:
                continue
            if team_project_ids is not None and str(row.get("id")) not in team_project_ids:
                continue
            if in_period(row):
                allowed_associations.append(row)
        project_ids = {str(row.get("id")) for row in allowed_associations}
        if not arguments.platform and not arguments.technology and not arguments.employee_reference and not arguments.team_reference:
            metric("Discovered organization opportunities", len(allowed_associations))
        else:
            metric("Filtered organization opportunities", len(allowed_associations),
                   explanation="Team, employee, platform, and technology filters apply to this report's opportunity scope.")

        priority_counts: dict[str, int] = {}
        for row in allowed_associations:
            value = str(row.get("priority") or row.get("score_band") or "").strip().casefold()
            if value in {"high", "medium", "low", "poor"}:
                priority_counts[value] = priority_counts.get(value, 0) + 1
        if priority_counts:
            for band, count in sorted(priority_counts.items()):
                metric(f"Opportunity priority · {band.title()}", count,
                       category="opportunity_priority")
        else:
            metric("Opportunity priority distribution", status="unavailable",
                   explanation="No priority-band evidence is recorded for the filtered opportunities.",
                   category="opportunity_priority")

        evaluated = [row for row in allowed_associations if _qualification_state(row)
                     in _APPROVED_QUALIFICATION_STATES | _REJECTED_QUALIFICATION_STATES]
        qualified = sum(1 for row in allowed_associations if _qualification_state(row)
                        in _APPROVED_QUALIFICATION_STATES)
        metric("Qualified opportunities", qualified)
        metric("Rejected opportunities", len(evaluated) - qualified)

        pending_qualification = sum(
            1 for row in allowed_associations
            if _qualification_state(row) in _PENDING_QUALIFICATION_STATES
        )

        metric("Pending qualification", pending_qualification)
        pending_unevaluated = sum(
            1 for row in allowed_associations
            if _qualification_state(row) in _PENDING_QUALIFICATION_STATES
            and row.get("qualification_config_version") is None
        )
        metric("Pending qualification not yet evaluated", pending_unevaluated,
               explanation="These records have no saved qualification configuration version and are eligible for the pending batch evaluator.")
        metric("Pending qualification with saved evaluation", pending_qualification - pending_unevaluated,
               explanation="These records remain pending because evidence is incomplete; their saved evaluation is preserved and is not repeated automatically.")
        if evaluated:
            metric("Opportunity qualification rate", round(qualified / len(evaluated) * 100, 1),
                   unit="percent", denominator=len(evaluated),
                   explanation="Qualified records divided by records with an approved or rejected evaluation.")
        else:
            metric("Opportunity qualification rate", status="unavailable",
                   explanation="No evaluated opportunity records are available for this period.")

        assignments = [row for row in assignment_rows if str(row.project_id) in project_ids and in_period(row)]
        workload: dict[str, dict[str, Any]] = {}
        for row in assignments:
            key = str(getattr(row, "assigned_to", "") or "unassigned")
            entry = workload.setdefault(key, {"count": 0, "name": getattr(row, "assigned_to_name", None)})
            entry["count"] += 1
        for employee, details in sorted(workload.items(), key=lambda pair: (-pair[1]["count"], pair[0]))[:20]:
            # Do not expose internal membership UUIDs when a profile name is
            # unavailable in the authorized assignment projection.
            metric(f"Workload · {details.get('name') or 'Team member'}", details["count"],
                   unit="current assignments", status="partial" if assignments_truncated else "available",
                   explanation="The service returned a bounded page of assignments." if assignments_truncated else None,
                   category="employee_workload")
        metric("Current assignments", len(assignments),
               status="partial" if assignments_truncated else "available",
               explanation="The service returned a bounded page of assignments." if assignments_truncated else None)

        conversations_response = communication.list_conversations(limit=page_limit)
        conversation_rows = list(conversations_response.conversations)
        conversations_truncated = len(conversation_rows) >= page_limit or int(getattr(conversations_response, "total", len(conversation_rows)) or 0) > len(conversation_rows)
        conversations = [row for row in conversation_rows
                         if str(row.project_id) in project_ids and in_period(row)]
        replied = sum(1 for row in conversations if getattr(row.status, "value", row.status) == "replied")
        if conversations:
            metric("Recorded client response rate", round(replied / len(conversations) * 100, 1),
                   unit="percent", denominator=len(conversations),
                   status="partial" if conversations_truncated else "available",
                   explanation=("Replied conversation records divided by the retrieved page; results are partial because more records exist. This does not imply external delivery."
                                if conversations_truncated else
                                "Replied conversation records divided by all visible conversation records; this does not imply external delivery."))
        else:
            metric("Recorded client response rate", status="unavailable",
                   explanation="No conversation records are available for this period.")

        follow_response = followups_service.list_follow_ups(limit=page_limit)
        follow_rows = list(follow_response.follow_ups)
        followups_truncated = len(follow_rows) >= page_limit or int(getattr(follow_response, "total", len(follow_rows)) or 0) > len(follow_rows)
        followups = [row for row in follow_rows
                     if str(row.project_id) in project_ids and in_period(row)]
        pending_followups = [row for row in followups
                             if getattr(row.status, "value", row.status) in {"pending", "approved", "queued"}]
        overdue_response = followups_service.list_follow_ups(overdue_only=True, limit=page_limit)
        overdue_rows = list(overdue_response.follow_ups)
        overdue_truncated = len(overdue_rows) >= page_limit or int(getattr(overdue_response, "total", len(overdue_rows)) or 0) > len(overdue_rows)
        overdue = [row for row in overdue_rows if str(row.project_id) in project_ids and in_period(row)]
        metric("Pending follow-ups", len(pending_followups),
               status="partial" if followups_truncated else "available",
               explanation="The service returned a bounded page of follow-ups." if followups_truncated else None)
        metric("Overdue follow-ups", len(overdue),
               status="partial" if overdue_truncated else "available",
               explanation="The service returned a bounded page of overdue follow-ups." if overdue_truncated else None)

        deal_response = deals_service.list_deals(limit=page_limit)
        deal_rows = list(deal_response.deals)
        deals_truncated = len(deal_rows) >= page_limit or int(getattr(deal_response, "total", len(deal_rows)) or 0) > len(deal_rows)
        visible_deals = [row for row in deal_rows
                         if str(row.project_id) in project_ids and in_period(row)]
        stages: dict[str, int] = {}
        for row in visible_deals:
            stage = getattr(row.stage, "value", str(row.stage))
            stages[stage] = stages.get(stage, 0) + 1
        for stage, count in sorted(stages.items()):
            metric(f"Deals · {stage.replace('_', ' ').title()}", count,
                   status="partial" if deals_truncated else "available",
                   explanation="The service returned a bounded page of deals." if deals_truncated else None,
                   category="deal_pipeline")
        decided = sum(1 for row in visible_deals if getattr(row.status, "value", row.status) in {"won", "lost"})
        won = sum(1 for row in visible_deals if getattr(row.status, "value", row.status) == "won")
        if decided:
            metric("Recorded deal win rate", round(won / decided * 100, 1), unit="percent",
                   denominator=decided, status="partial" if deals_truncated else "available",
                   explanation=("Calculated from the retrieved deal page; results are partial because more deals exist."
                                if deals_truncated else "Won deals divided by explicitly closed Won or Lost deals."))
        else:
            metric("Recorded deal win rate", status="unavailable",
                   explanation="There are no explicitly closed deals in this period.")

        proposals_seen = []
        proposals_truncated = deals_truncated or len(visible_deals) > 500
        for deal in visible_deals[:500]:
            proposal_response = proposals_service.list_proposals(deal.id)
            proposal_rows = list(proposal_response.proposals)
            proposals_truncated = proposals_truncated or (
                int(getattr(proposal_response, "total", len(proposal_rows)) or 0) > len(proposal_rows)
            )
            proposals_seen.extend(row for row in proposal_rows if in_period(row))
        proposal_status_counts: dict[str, int] = {}
        for proposal in proposals_seen:
            status = proposal.status.value
            proposal_status_counts[status] = proposal_status_counts.get(status, 0) + 1
        if proposals_seen:
            for status, count in sorted(proposal_status_counts.items()):
                metric(f"Proposals · {status.replace('_', ' ').title()}", count,
                       status="partial" if proposals_truncated else "available",
                       explanation="Proposal metrics use a bounded set of visible deals." if proposals_truncated else None,
                       category="proposal_status")
        else:
            metric("Proposals", 0, explanation="No proposal records were found for visible deals.", category="proposal_status")
        awaiting = sum(1 for row in proposals_seen if row.status.value == "PENDING_APPROVAL")
        metric("Proposals awaiting approval", awaiting,
               status="partial" if proposals_truncated else "available",
               explanation="Proposal metrics use a bounded set of visible deals." if proposals_truncated else None,
               category="proposal_status")

        approved_totals: dict[str, Decimal] = {}
        for proposal in proposals_seen:
            if proposal.pricing_status.value != "APPROVED":
                continue
            currency = proposal.currency.upper()
            if arguments.currency and currency != arguments.currency.upper():
                continue
            pricing = proposals_service.get_pricing(proposal.id)
            if pricing.line_items:
                approved_totals[currency] = approved_totals.get(currency, Decimal("0")) + pricing.final_total
        if approved_totals:
            for currency, total in sorted(approved_totals.items()):
                metric(f"Approved proposal value · {currency}", str(total.quantize(Decimal("0.01"))),
                       unit=currency, status="partial" if proposals_truncated else "available",
                       explanation="Approved totals use a bounded set of visible deals." if proposals_truncated else None,
                       category="approved_commercial_value")
        else:
            metric("Approved proposal value", status="unavailable",
                   explanation=(f"No approved proposal values were recorded{f' in {arguments.currency.upper()}' if arguments.currency else ''}."),
                   category="approved_commercial_value")

        metric("Recorded deal value", status="unavailable",
               explanation="Deal records do not contain a stored amount and currency. Approved proposal values are reported separately.",
               category="deal_value")

        outcome_reporting = self._platform_outcomes is not None
        if outcome_reporting and arguments.period == "all" and not any((arguments.platform,
                arguments.technology, arguments.employee_reference, arguments.team_reference, arguments.currency)):
            metrics = self._platform_outcomes.get_metrics(context.organization_id)
            for item in metrics:
                metric(f"Platform outcomes · {item.platform_key}", item.to_dict(),
                       unit="recorded event counts", category="platform_outcome")
        elif not outcome_reporting:
            metric("Platform outcome metrics", status="unavailable",
                   explanation="The organization platform outcome ledger is not enabled.", category="platform_outcome")
        else:
            metric("Platform outcome metrics", status="unavailable",
                   explanation="Platform event metrics are available only as all-time organization totals without other filters.",
                   category="platform_outcome")

        recommendations: list[dict[str, Any]] = []

        if pending_qualification:
            recommendations.append({
                "title": "Review pending opportunity qualifications",
                "category": "recommended_internal_action",
                "details": {
                    "count": pending_qualification,
                    "evidence": "Persisted opportunities awaiting qualification",
                    "external_action": "not performed",
                },
            })
        overdue_metric = next((row for row in report_items if row["title"] == "Overdue follow-ups"), None)
        if overdue_metric and overdue_metric["details"].get("value", 0):
            recommendations.append({"title": "Review overdue follow-ups",
                "category": "recommended_internal_action", "details": {
                    "count": overdue_metric["details"]["value"],
                    "evidence": overdue_metric["title"], "external_action": "not performed"}})
        pending_metric = next((row for row in report_items if row["title"] == "Proposals awaiting approval"), None)
        if pending_metric and pending_metric["details"].get("value", 0):
            recommendations.append({"title": "Review proposals awaiting approval",
                "category": "recommended_internal_action", "details": {
                    "count": pending_metric["details"]["value"],
                    "evidence": pending_metric["title"], "external_action": "not performed"}})
        open_without_next_action = sum(1 for row in visible_deals
            if getattr(row.status, "value", row.status) == "open"
            and not getattr(row, "next_action", None))
        if open_without_next_action:
            recommendations.append({"title": "Record internal next steps for open deals",
                "category": "recommended_internal_action", "details": {
                    "count": open_without_next_action,
                    "evidence": "Persisted open deals with no recorded next action",
                    "external_action": "not performed"}})
        report_items.extend(recommendations)

        period_text = "all recorded time" if start_day is None else f"{start_day.isoformat()} to {end_day.isoformat()} (Asia/Kolkata)"
        summary_lines = [f"Business summary for {period_text}:", ""]

        headline_metrics = {
            "Discovered organization opportunities",
            "Filtered organization opportunities",
            "Qualified opportunities",
            "Pending qualification",
            "Pending qualification not yet evaluated",
            "Pending qualification with saved evaluation",
            "Rejected opportunities",
            "Current assignments",
            "Pending follow-ups",
            "Overdue follow-ups",
            "Proposals awaiting approval",
        }

        for item in report_items:
            title = item.get("title", "")
            if (
                title not in headline_metrics
                and item.get("category") != "deal_pipeline"
            ):
                continue

            details = item.get("details") or {}
            value = details.get("value")
            status = item.get("status")

            if value is None or status == "unavailable":
                summary_lines.append(f"- {title}: unavailable")
            else:
                suffix = " (partial)" if status == "partial" else ""
                summary_lines.append(f"- {title}: {value}{suffix}")

        summary_lines.extend(["", "Recommended next steps:"])

        if recommendations:
            for recommendation in recommendations[:5]:
                title = recommendation.get("title") or "Review available records"
                count = (recommendation.get("details") or {}).get("count")
                suffix = f" ({count} records)" if count is not None else ""
                summary_lines.append(f"- {title}{suffix}")
        else:
            summary_lines.append(
                "- No priority action was identified from the available evidence."
            )

        summary_lines.extend(["", "No business records were changed."])

        message = "\n".join(summary_lines)
        if len(message) > 1200:
            message = message[:1100].rsplit("\n", 1)[0] + (
                "\nAdditional metrics are available in execution details."
                "\nNo business records were changed."
            )

        return {"available": True, "items": report_items,
            "outcome_reporting_available": outcome_reporting,
            "message": message}
