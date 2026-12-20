"""Organization-bound adapters for shared team, opportunity and platform data.

All dependencies are injected. These adapters neither initialize database
clients nor activate scraping or outbound communication.
"""

from __future__ import annotations

import os
import re
import requests
from typing import Any, Mapping, Optional, Protocol, Sequence

from .authorization import require_context
from .context import TrustedBusinessContext
from .contracts import OrganizationOpportunityReference
from .models import (
    AvailabilityStatus,
    CommunicationChannel,
    DeliveryResult,
    DeliveryStatus,
    PlatformCapabilityDecision,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)


class ProviderUnavailable(RuntimeError):
    """A required authoritative provider is missing or unavailable."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class ResendEmailDeliveryAdapter:
    """Server-side Resend adapter with one-shot, idempotent provider requests.

    The business service still enforces verified recipient, opt-out, approval,
    channel policy and the external-dispatch feature gate. HTTP 2xx means the
    provider accepted the message; it is not evidence of inbox delivery.
    """

    channel = CommunicationChannel.EMAIL
    supports_idempotency = True
    _EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")

    def __init__(self, *, api_key: str, from_email: str, timeout: float = 12.0,
                 max_attempts: int = 2, post=None) -> None:
        if not api_key or not from_email or not 2 <= timeout <= 30 or not 1 <= max_attempts <= 2:
            raise ValueError("A valid server email provider configuration is required.")
        if not self._EMAIL.fullmatch(from_email.strip()):
            raise ValueError("A valid configured sender address is required.")
        self._api_key = api_key
        self._from_email = from_email.strip()
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._post = post or requests.post

    def send(self, *, recipient: str, subject: str | None, body: str,
             metadata: dict[str, str] | None = None) -> DeliveryResult:
        recipient = recipient.strip() if isinstance(recipient, str) else ""
        idempotency_key = str((metadata or {}).get("idempotency_key") or "").strip()
        if not self._EMAIL.fullmatch(recipient) or not subject or not body.strip():
            raise ProviderUnavailable("The verified email payload is incomplete.")
        if not 8 <= len(idempotency_key) <= 200:
            raise ProviderUnavailable("A stable delivery idempotency key is required.")
        response = None
        for attempt in range(self._max_attempts):
            try:
                response = self._post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {self._api_key}", "Idempotency-Key": idempotency_key},
                    json={"from": self._from_email, "to": [recipient], "subject": subject, "text": body},
                    timeout=self._timeout,
                )
            except requests.RequestException as exc:
                if attempt + 1 < self._max_attempts:
                    continue
                raise ProviderUnavailable("The email provider did not confirm acceptance.", retryable=True) from exc
            response_status = int(getattr(response, "status_code", 0))
            if 200 <= response_status < 300:
                break
            if response_status == 429 or response_status >= 500:
                if attempt + 1 < self._max_attempts:
                    continue
                raise ProviderUnavailable("The email provider did not confirm acceptance.", retryable=True)
            raise ProviderUnavailable("The email provider rejected the message.")
        if response is None:
            raise ProviderUnavailable("The email provider did not confirm acceptance.", retryable=True)
        try:
            payload = response.json()
        except (ValueError, AttributeError) as exc:
            raise ProviderUnavailable("The email provider returned an invalid acceptance response.") from exc
        message_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(message_id, str) or not message_id.strip():
            raise ProviderUnavailable("The email provider did not return an acceptance reference.")
        return DeliveryResult(
            delivered=True,
            delivery_status=DeliveryStatus.SENT,
            external_message_id=message_id[:200],
            detail="The provider accepted the email for delivery; inbox delivery is not yet confirmed.",
            is_dry_run=False,
        )


def configured_email_delivery_adapters(environ: Mapping[str, str] | None = None) -> dict:
    """Resolve only an explicitly selected provider; keep all secrets server-side."""
    values = environ if environ is not None else os.environ
    if str(values.get("OUTBOUND_EMAIL_PROVIDER", "")).strip().casefold() != "resend":
        return {}
    api_key = str(values.get("RESEND_API_KEY", "")).strip()
    from_email = str(values.get("RESEND_FROM_EMAIL", "")).strip()
    if not api_key or not from_email:
        return {}
    try:
        timeout = float(values.get("EMAIL_DELIVERY_TIMEOUT_SECONDS", "12"))
        max_attempts = int(values.get("EMAIL_DELIVERY_MAX_ATTEMPTS", "2"))
    except (TypeError, ValueError):
        return {}
    if not 2 <= timeout <= 30 or not 1 <= max_attempts <= 2:
        return {}
    return {CommunicationChannel.EMAIL: ResendEmailDeliveryAdapter(
        api_key=api_key, from_email=from_email, timeout=timeout, max_attempts=max_attempts,
    )}


class ActiveMembershipDirectory(Protocol):
    def list_active_members(self, organization_id: str) -> Sequence[Mapping[str, Any]]: ...
    def list_active_team_memberships(self, organization_id: str, user_id: str) -> Sequence[Mapping[str, Any]]: ...


class AssignmentEligibilityDirectory(Protocol):
    def get_eligibility(self, organization_id: str, user_id: str) -> Mapping[str, Any]: ...


class AssignmentWorkloadDirectory(Protocol):
    def get_workload(self, organization_id: str, user_id: str) -> Mapping[str, Any]: ...


class ContextualTeamProvider:
    """TeamProvider adapter bound to one verified request context.

    Eligibility, availability, capacity and workload must come from explicit
    injected directories. No default eligibility or capacity is inferred.
    """

    def __init__(
        self,
        *,
        context: TrustedBusinessContext,
        membership_directory: ActiveMembershipDirectory,
        eligibility_directory: AssignmentEligibilityDirectory,
        workload_directory: AssignmentWorkloadDirectory,
    ) -> None:
        self._context = require_context(context)
        if self._context.role not in {"admin", "team_manager", "employee", "viewer"}:
            raise PermissionError("The active organization role cannot resolve team membership.")
        if self._context.role == "team_manager" and not self._context.team_ids:
            raise PermissionError("A validated managed team is required.")
        if not all((membership_directory, eligibility_directory, workload_directory)):
            raise ProviderUnavailable("Assignment eligibility providers are unavailable.")
        self._memberships = membership_directory
        self._eligibility = eligibility_directory
        self._workload = workload_directory

    @property
    def context(self) -> TrustedBusinessContext:
        return self._context

    def list_members(self) -> list[TeamMemberInfo]:
        # Viewers may use read operations that need a provider instance, but
        # never receive employee/assignment directory details.
        if self._context.role == "viewer":
            return []
        result: list[TeamMemberInfo] = []
        rows = self._memberships.list_active_members(self._context.organization_id)
        for row in rows:
            # Require explicit org and active status from the membership source.
            if row.get("organization_id") != self._context.organization_id or row.get("status") != "active":
                continue
            user_id = row.get("user_id")
            role = row.get("role")
            if not isinstance(user_id, str) or role != "employee":
                continue
            if self._context.role == "employee" and user_id != self._context.user_id:
                continue
            member_teams = row.get("member_team_ids")
            if not isinstance(member_teams, (tuple, list, set, frozenset)):
                raise ProviderUnavailable("Verified team membership data is incomplete.")
            verified_rows = self._memberships.list_active_team_memberships(
                self._context.organization_id, user_id
            )
            verified_teams = set()
            for team_row in verified_rows:
                if (
                    team_row.get("organization_id") != self._context.organization_id
                    or team_row.get("user_id") != user_id
                    or team_row.get("status") != "active"
                    or team_row.get("team_status") != "active"
                ):
                    continue
                team_id = team_row.get("team_id")
                if isinstance(team_id, str) and team_id.strip():
                    verified_teams.add(team_id)
            member_team_set = frozenset(str(value) for value in member_teams) & verified_teams
            if self._context.role == "team_manager" and not (member_team_set & self._context.team_ids):
                continue
            eligibility = self._eligibility.get_eligibility(self._context.organization_id, user_id)
            workload = self._workload.get_workload(self._context.organization_id, user_id)
            if eligibility.get("organization_id") != self._context.organization_id or eligibility.get("user_id") != user_id:
                raise ProviderUnavailable("Eligibility data does not match the active organization member.")
            if workload.get("organization_id") != self._context.organization_id or workload.get("user_id") != user_id:
                raise ProviderUnavailable("Workload data does not match the active organization member.")
            if "availability" not in eligibility or "is_eligible" not in eligibility:
                raise ProviderUnavailable("Approved assignment eligibility rules are not configured.")
            if "current_workload" not in workload or "max_workload" not in workload:
                raise ProviderUnavailable("Assignment capacity data is not configured.")
            result.append(TeamMemberInfo(
                id=user_id,
                name=str(row.get("full_name") or user_id),
                email=row.get("email") if isinstance(row.get("email"), str) else None,
                role="employee",
                availability=AvailabilityStatus(eligibility["availability"]),
                is_eligible=bool(eligibility["is_eligible"]),
                current_workload=int(workload["current_workload"]),
                max_workload=int(workload["max_workload"]),
            skills=(
                list(eligibility["skills"])
                if isinstance(eligibility.get("skills"), (list, tuple))
                and all(isinstance(skill, str) for skill in eligibility["skills"])
                else None
            ),
            ))
        return result

    def get_member(self, user_id: str) -> Optional[TeamMemberInfo]:
        return next((member for member in self.list_members() if member.id == user_id), None)

    def adjust_workload(self, user_id: str, delta: int) -> None:
        # Workload is derived from persisted assignments; a process-local delta
        # cannot provide the required cross-worker atomicity.
        return None


class ContextualAssociationReader(Protocol):
    def get_association(
        self, *, context: TrustedBusinessContext, association_id: str
    ) -> Optional[OrganizationOpportunityReference]: ...


class ContextualOpportunityDetails(Protocol):
    def get_qualified_opportunity(
        self, *, context: TrustedBusinessContext, association_id: str
    ) -> Optional[QualifiedOpportunityInfo]: ...


class ContextualQualifiedOpportunityProvider:
    """Expose only approved opportunity associations belonging to context org."""

    def __init__(
        self,
        *,
        context: TrustedBusinessContext,
        association_reader: ContextualAssociationReader,
        details_reader: ContextualOpportunityDetails,
    ) -> None:
        self._context = require_context(context)
        self._associations = association_reader
        self._details = details_reader

    @property
    def context(self) -> TrustedBusinessContext:
        return self._context

    def get_opportunity(self, association_id: str) -> Optional[QualifiedOpportunityInfo]:
        association = self._associations.get_association(
            context=self._context, association_id=association_id
        )
        if (
            association is None
            or str(association.association_id) != association_id
            or not association.is_approved
        ):
            return None
        details = self._details.get_qualified_opportunity(
            context=self._context, association_id=association_id
        )
        if details is None or details.opportunity_association_id != association_id or not details.can_be_assigned:
            return None
        return details.model_copy(deep=True)

    def list_qualified_opportunities(self) -> list[QualifiedOpportunityInfo]:
        # The association owner must provide an organization-scoped listing;
        # this interface intentionally has no global-list fallback.
        list_for_context = getattr(self._associations, "list_associations", None)
        if not callable(list_for_context):
            raise ProviderUnavailable("Organization-scoped opportunity listing is unavailable.")
        result = []
        for association in list_for_context(context=self._context):
            if not association.is_approved:
                continue
            details = self.get_opportunity(str(association.association_id))
            if details is not None:
                result.append(details)
        return result


class PlatformRegistryCapabilityProvider:
    """Adapt Member 3's registry without implying messaging permission."""

    _SUPPORTED = {
        "official_api": "official_api",
        "authorized_provider": "authorized_provider",
        "manual_only": "manual_only",
        "unsupported": "unsupported",
    }

    def __init__(self, registry: Any) -> None:
        if registry is None or not callable(getattr(registry, "get", None)):
            raise ProviderUnavailable("Platform registry is unavailable.")
        self._registry = registry

    def supports_capability(self, platform_key: str, capability_name: str) -> PlatformCapabilityDecision:
        adapter = self._registry.get(platform_key)
        if adapter is None:
            return PlatformCapabilityDecision(
                platform_key=platform_key,
                capability_name=capability_name,
                support_level="unsupported",
                is_automated=False,
                reason="No registered platform adapter is available.",
            )
        profile = getattr(adapter, "profile", None)
        capabilities = getattr(profile, "capabilities", None)
        raw = getattr(capabilities, capability_name, None) if capabilities is not None else None
        value = getattr(raw, "value", raw)
        normalized = str(value or "unsupported").lower()
        # CapabilitySupport enum values are not themselves approval to send;
        # only explicit official/authorized mechanisms can be automated.
        support = self._SUPPORTED.get(normalized, "unsupported")
        automated = support in {"official_api", "authorized_provider"}
        return PlatformCapabilityDecision(
            platform_key=str(getattr(adapter, "platform_key", platform_key)),
            capability_name=capability_name,
            support_level=support,
            is_automated=automated,
            reason=("Authorized provider capability is declared." if automated else "Manual or unsupported capability; no automated dispatch is permitted."),
        )


class SupabaseBusinessDirectory:
    """Read membership, workforce and recipient facts from tenant-owned rows.

    The service-role client is used only behind the authenticated service
    boundary. Every lookup pins organization and user identifiers, and missing
    workforce configuration is represented as ineligible rather than guessed.
    """

    is_persistent = True

    def __init__(self, client: Any) -> None:
        if not callable(getattr(client, "table", None)):
            raise ProviderUnavailable("Supabase membership directory is unavailable.")
        self._client = client

    @staticmethod
    def _rows(response: Any) -> list[dict[str, Any]]:
        rows = getattr(response, "data", None)
        if getattr(response, "error", None) is not None or not isinstance(rows, list):
            raise ProviderUnavailable("Tenant membership or workforce data is unavailable.")
        if any(not isinstance(row, dict) for row in rows):
            raise ProviderUnavailable("Tenant membership or workforce data is malformed.")
        return rows

    def list_active_members(self, organization_id: str) -> Sequence[Mapping[str, Any]]:
        memberships = self._rows(self._client.table("organization_memberships")
            .select("organization_id,user_id,role,status")
            .eq("organization_id", organization_id).eq("status", "active").execute())
        if any(row.get("organization_id") != organization_id for row in memberships):
            raise ProviderUnavailable("Membership query crossed organization scope.")
        user_ids = [row["user_id"] for row in memberships if row.get("user_id")]
        profiles = self._rows(self._client.table("users")
            .select("id,email,full_name").in_("id", user_ids).execute()) if user_ids else []
        by_id = {row.get("id"): row for row in profiles}
        if set(by_id) - set(user_ids):
            raise ProviderUnavailable("Profile query returned an unrelated identity.")
        result = []
        for member in memberships:
            user_id = member.get("user_id")
            profile = by_id.get(user_id, {})
            teams = self._rows(self._client.table("team_memberships")
                .select("organization_id,team_id,user_id,status")
                .eq("organization_id", organization_id).eq("user_id", user_id)
                .eq("status", "active").execute())
            if any(row.get("organization_id") != organization_id or row.get("user_id") != user_id for row in teams):
                raise ProviderUnavailable("Team membership query crossed organization scope.")
            result.append({**member,
                "full_name": profile.get("full_name") or profile.get("email") or user_id,
                "email": profile.get("email"),
                "member_team_ids": tuple(str(row["team_id"]) for row in teams if row.get("team_id")),
            })
        return tuple(result)

    def list_active_team_memberships(self, organization_id: str, user_id: str) -> Sequence[Mapping[str, Any]]:
        rows = self._rows(self._client.table("team_memberships")
            .select("organization_id,team_id,user_id,status")
            .eq("organization_id", organization_id).eq("user_id", user_id)
            .eq("status", "active").execute())
        if any(row.get("organization_id") != organization_id or row.get("user_id") != user_id for row in rows):
            raise ProviderUnavailable("Team membership query crossed organization scope.")
        team_ids = [row["team_id"] for row in rows if row.get("team_id")]
        teams = self._rows(self._client.table("teams").select("id,organization_id,status")
            .eq("organization_id", organization_id).in_("id", team_ids).execute()) if team_ids else []
        by_id = {row.get("id"): row for row in teams}
        return tuple({**row, "team_status": by_id.get(row.get("team_id"), {}).get("status", "inactive")}
                     for row in rows)

    def get_eligibility(self, organization_id: str, user_id: str) -> Mapping[str, Any]:
        workforce_columns = "organization_id,user_id,availability,capacity,current_workload"
        if os.getenv("WORKFORCE_SKILLS_ENABLED", "false").strip().lower() == "true":
            workforce_columns += ",skills"
        rows = self._rows(self._client.table("organization_workforce_settings")
            .select(workforce_columns)
            .eq("organization_id", organization_id).eq("user_id", user_id).limit(1).execute())
        if not rows:
            return {"organization_id": organization_id, "user_id": user_id,
                    "availability": "unavailable", "is_eligible": False}
        row = rows[0]
        if row.get("organization_id") != organization_id or row.get("user_id") != user_id:
            raise ProviderUnavailable("Workforce query crossed organization scope.")
        row["is_eligible"] = int(row.get("capacity", 0)) > 0
        return row

    def get_workload(self, organization_id: str, user_id: str) -> Mapping[str, Any]:
        rows = self._rows(self._client.table("organization_workforce_settings")
            .select("organization_id,user_id,capacity,current_workload")
            .eq("organization_id", organization_id).eq("user_id", user_id).limit(1).execute())
        if not rows:
            return {"organization_id": organization_id, "user_id": user_id,
                    "current_workload": 0, "max_workload": 0}
        row = rows[0]
        if row.get("organization_id") != organization_id or row.get("user_id") != user_id:
            raise ProviderUnavailable("Workforce query crossed organization scope.")
        return {**row, "max_workload": row.get("capacity", 0)}


class SupabasePricingCapabilityResolver:
    """Explicit reviewer capability lookup; roles alone never grant review."""

    is_persistent = True

    def __init__(self, client: Any, context: TrustedBusinessContext) -> None:
        self._client = client
        self.context = require_context(context)
        self.bound_organization_id = context.organization_id

    def permits(self, *, context: TrustedBusinessContext, capability: str) -> bool:
        if context != self.context or capability != "review_pricing":
            return False
        try:
            members = self._client.table("organization_memberships").select(
                "organization_id,user_id,status").eq("organization_id", context.organization_id) \
                .eq("user_id", context.user_id).eq("status", "active").limit(1).execute()
            caps = self._client.table("organization_member_capabilities").select(
                "organization_id,user_id,capability").eq("organization_id", context.organization_id) \
                .eq("user_id", context.user_id).eq("capability", "pricing_approval_review").limit(1).execute()
            member_rows, capability_rows = getattr(members, "data", None), getattr(caps, "data", None)
            return (getattr(members, "error", None) is None and getattr(caps, "error", None) is None
                    and isinstance(member_rows, list) and len(member_rows) == 1
                    and isinstance(capability_rows, list) and len(capability_rows) == 1
                    and member_rows[0].get("organization_id") == context.organization_id
                    and member_rows[0].get("user_id") == context.user_id
                    and member_rows[0].get("status") == "active"
                    and capability_rows[0].get("organization_id") == context.organization_id
                    and capability_rows[0].get("user_id") == context.user_id
                    and capability_rows[0].get("capability") == "pricing_approval_review")
        except Exception:
            return False


class SupabaseQualifiedOpportunitySource:
    """Adapt tenant-owned qualification rows and shared canonical project data."""

    is_persistent = True

    def __init__(self, repository: Any, context: TrustedBusinessContext) -> None:
        self._repository = repository
        self.context = require_context(context)
        self.bound_organization_id = context.organization_id

    def list_associations(self, *, context: TrustedBusinessContext):
        if context != self.context:
            raise PermissionError("Opportunity scope differs from verified membership.")
        return [OrganizationOpportunityReference(
            association_id=str(row["id"]),
            source_project_id=str(row["canonical_project_id"]),
            qualifying_status=str(row.get("qualifying_status", "pending")),
        ) for row in self._repository.list_associations()]

    def get_association(self, *, context: TrustedBusinessContext, association_id: str):
        if context != self.context:
            raise PermissionError("Opportunity scope differs from verified membership.")
        return next((row for row in self.list_associations(context=context)
                     if str(row.association_id) == str(association_id)), None)

    def get_qualified_opportunity(self, *, context: TrustedBusinessContext, association_id: str):
        association = self.get_association(context=context, association_id=association_id)
        if association is None or not association.is_approved:
            return None
        projects = self._repository.get_canonical_projects([str(association.source_project_id)])
        project = next((item for item in projects if str(item.get("id")) == str(association.source_project_id)), None)
        if project is None:
            return None
        row = next((item for item in self._repository.list_associations()
                    if str(item.get("id")) == str(association_id)
                    and item.get("organization_id") == self.context.organization_id), None)
        if row is None:
            return None
        return QualifiedOpportunityInfo(
            opportunity_association_id=str(association_id),
            source_project_id=str(project["id"]),
            title=str(project.get("title") or ""),
            eligibility_status=str(row.get("eligibility_status", "pending")),
            qualifying_status=str(row.get("qualifying_status", "pending")),
            commercial_fit_score=float(row["qualification_score"]) if row.get("qualification_score") is not None else None,
            required_technologies=list(project.get("required_technologies") or []),
            source_name=None,
            is_qualified=row.get("qualifying_status") == "approved",
        )
