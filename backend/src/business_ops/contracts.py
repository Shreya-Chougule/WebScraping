"""
Typed dependency contracts and mock providers for Member 4 Business Operations.

Member 1 (TeamProvider) and Member 3 (QualifiedOpportunityProvider) own the
upstream schemas and services. Until their modules are merged into `main`,
AssignmentService consumes these structural Protocol interfaces backed by
replaceable mock providers.
"""

from dataclasses import dataclass
from typing import (
    Any,
    Dict,
    Generic,
    Iterable,
    List,
    Mapping,
    NewType,
    Optional,
    Protocol,
    Sequence,
    TypeVar,
    runtime_checkable,
)
import uuid

from .context import TrustedBusinessContext
from .models import (
    ApprovedKnowledgeEntry,
    AvailabilityStatus,
    CommunicationChannel,
    DeliveryResult,
    DeliveryStatus,
    PlatformCapabilityDecision,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)

OpportunityAssociationId = NewType("OpportunityAssociationId", str)
GlobalProjectId = NewType("GlobalProjectId", str)
RecordT = TypeVar("RecordT")


def association_id_from_legacy_project_field(value: str) -> OpportunityAssociationId:
    """Adapt a legacy Member 4 `project_id` value to the association-ID contract."""
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("A valid organization opportunity association ID is required.")
    return OpportunityAssociationId(value)


@dataclass(frozen=True)
class OrganizationOpportunityReference:
    """Explicit distinction between a tenant association and its shared source."""

    association_id: OpportunityAssociationId
    source_project_id: Optional[GlobalProjectId]
    qualifying_status: str

    @property
    def is_approved(self) -> bool:
        return self.qualifying_status == "approved"


@runtime_checkable
class TenantScopedOpportunityProvider(Protocol):
    """Lookup contract keyed only by an organization-owned association."""

    def get_association(
        self,
        *,
        context: TrustedBusinessContext,
        association_id: OpportunityAssociationId,
    ) -> Optional[OrganizationOpportunityReference]:
        """Return the association visible to this verified tenant context."""
        ...


@runtime_checkable
class TenantScopedRepository(Protocol, Generic[RecordT]):
    """Schema-neutral repository contract; every operation receives trusted scope.

    Implementations must scope with `context.organization_id`; caller filters
    cannot widen that scope. History actor identity comes from `context.user_id`,
    never from the supplied event details.
    """

    def get(
        self, *, context: TrustedBusinessContext, record_id: str
    ) -> Optional[RecordT]:
        ...

    def list(
        self,
        *,
        context: TrustedBusinessContext,
        filters: Mapping[str, object],
    ) -> Sequence[RecordT]:
        ...

    def create_idempotently(
        self,
        *,
        context: TrustedBusinessContext,
        idempotency_key: str,
        record: RecordT,
    ) -> RecordT:
        ...

    def create_child_idempotently(
        self,
        *,
        context: TrustedBusinessContext,
        parent_repository: "TenantScopedRepository[Any]",
        parent_record_id: str,
        parent_field: str,
        idempotency_key: str,
        record: RecordT,
    ) -> RecordT:
        """Create a child only when its explicit parent is visible in this tenant."""
        ...

    def update_with_history(
        self,
        *,
        context: TrustedBusinessContext,
        record_id: str,
        record: RecordT,
        event_type: str,
        details: Mapping[str, object],
    ) -> RecordT:
        """Atomically update a tenant record and append trusted actor history."""
        ...

    def delete_with_history(
        self,
        *,
        context: TrustedBusinessContext,
        record_id: str,
        event_type: str,
        details: Mapping[str, object],
    ) -> bool:
        """Delete a record while retaining its tenant-scoped history."""
        ...

    def append_history(
        self,
        *,
        context: TrustedBusinessContext,
        record_id: str,
        event_type: str,
        details: Mapping[str, object],
    ) -> None:
        ...


@runtime_checkable
class TeamProvider(Protocol):
    """Interface for retrieving team member availability and capacity."""

    def list_members(self) -> List[TeamMemberInfo]:
        """Return team members in deterministic order."""
        ...

    def get_member(self, user_id: str) -> Optional[TeamMemberInfo]:
        """Return a single team member by ID, or None if not found."""
        ...

    def adjust_workload(self, user_id: str, delta: int) -> None:
        """
        Notify the provider when an active assignment is added (+1) or
        released (-1). Database-backed providers that compute workload live
        from `opportunity_assignments` may treat this as a no-op.
        """
        ...


@runtime_checkable
class QualifiedOpportunityProvider(Protocol):
    """Legacy test/development interface keyed by association ID, not project ID."""

    def get_opportunity(
        self, opportunity_association_id: OpportunityAssociationId
    ) -> Optional[QualifiedOpportunityInfo]:
        """Return opportunity qualification metadata, or None if not found."""
        ...

    def list_qualified_opportunities(self) -> List[QualifiedOpportunityInfo]:
        """Return all eligible qualified opportunities."""
        ...


class MockTeamProvider:
    """In-memory mock implementation of TeamProvider for isolated dev/tests."""

    def __init__(self, members: Optional[Iterable[TeamMemberInfo]] = None):
        if members is None:
            members = _default_mock_team()
        self._members: Dict[str, TeamMemberInfo] = {
            member.id: member.model_copy(deep=True) for member in members
        }

    def list_members(self) -> List[TeamMemberInfo]:
        return [member.model_copy(deep=True) for member in self._members.values()]

    def get_member(self, user_id: str) -> Optional[TeamMemberInfo]:
        member = self._members.get(user_id)
        return member.model_copy(deep=True) if member is not None else None

    def adjust_workload(self, user_id: str, delta: int) -> None:
        member = self._members.get(user_id)
        if member is None:
            return
        updated = max(0, member.current_workload + delta)
        self._members[user_id] = member.model_copy(
            update={"current_workload": updated}
        )

    def upsert_member(self, member: TeamMemberInfo) -> None:
        self._members[member.id] = member.model_copy(deep=True)


class MockQualifiedOpportunityProvider:
    """
    In-memory mock implementation of QualifiedOpportunityProvider for isolated
    development and testing.
    """

    def __init__(
        self,
        opportunities: Optional[Iterable[QualifiedOpportunityInfo]] = None,
    ):
        if opportunities is None:
            opportunities = _default_mock_opportunities()
        self._opportunities: Dict[
            OpportunityAssociationId, QualifiedOpportunityInfo
        ] = {
            association_id_from_legacy_project_field(
                opp.opportunity_association_id
            ): opp.model_copy(deep=True)
            for opp in opportunities
        }

    def get_opportunity(
        self, opportunity_association_id: OpportunityAssociationId
    ) -> Optional[QualifiedOpportunityInfo]:
        opp = self._opportunities.get(opportunity_association_id)
        return opp.model_copy(deep=True) if opp is not None else None

    def list_qualified_opportunities(self) -> List[QualifiedOpportunityInfo]:
        return [
            opp.model_copy(deep=True)
            for opp in self._opportunities.values()
            if opp.can_be_assigned
        ]

    def upsert_opportunity(self, opportunity: QualifiedOpportunityInfo) -> None:
        self._opportunities[
            association_id_from_legacy_project_field(
                opportunity.opportunity_association_id
            )
        ] = opportunity.model_copy(deep=True)


def _default_mock_team() -> List[TeamMemberInfo]:
    """Representative mock team members for local dev/API smoke usage."""
    return [
        TeamMemberInfo(
            id="emp-001",
            name="Aarav Mehta",
            email="aarav@tridenttechserv.local",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=1,
            max_workload=5,
        ),
        TeamMemberInfo(
            id="emp-002",
            name="Diya Kulkarni",
            email="diya@tridenttechserv.local",
            role="employee",
            availability=AvailabilityStatus.AVAILABLE,
            is_eligible=True,
            current_workload=2,
            max_workload=5,
        ),
        TeamMemberInfo(
            id="emp-003",
            name="Rohan Deshmukh",
            email="rohan@tridenttechserv.local",
            role="employee",
            availability=AvailabilityStatus.BUSY,
            is_eligible=True,
            current_workload=4,
            max_workload=5,
        ),
    ]


def _default_mock_opportunities() -> List[QualifiedOpportunityInfo]:
    """Representative mock qualified opportunities for local dev/API smoke usage."""
    return [
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-001",
            source_project_id="global-proj-001",
            title="Multi-Tenant SaaS Analytics Portal",
            eligibility_status="eligible",
            qualifying_status="approved",
            commercial_fit_score=86.0,
            score_band="High",
            source_name="Truelancer",
            client_name="Acme Digital",
            is_qualified=True,
        ),
        QualifiedOpportunityInfo(
            opportunity_association_id="proj-002",
            source_project_id="global-proj-002",
            title="AI Support Triage Automation Pipeline",
            eligibility_status="eligible",
            qualifying_status="approved",
            commercial_fit_score=74.0,
            score_band="Medium",
            source_name="Truelancer",
            client_name="FinOps Labs",
            is_qualified=True,
        ),
    ]


# ============================================================
# KNOWLEDGE, PLATFORM CAPABILITY & DELIVERY CONTRACTS (PROMPT 3)
# ============================================================


@runtime_checkable
class KnowledgeProvider(Protocol):
    """
    Interface exposing ONLY approved and active company knowledge from Member 3.
    """

    def list_approved_knowledge(self) -> List[ApprovedKnowledgeEntry]:
        """Return all active and approved knowledge entries."""
        ...

    def get_company_profile_context(self) -> Dict[str, str]:
        """
        Return verified template context fields (`company_name`,
        `service_description`) derived exclusively from approved knowledge.
        """
        ...


@runtime_checkable
class PlatformCapabilityProvider(Protocol):
    """
    Interface querying Member 3's platform capability evaluation before
    automated platform communication.
    """

    def supports_capability(
        self, platform_key: str, capability_name: str
    ) -> PlatformCapabilityDecision:
        """Evaluate whether a platform supports automated execution of capability."""
        ...


@runtime_checkable
class OutboundDeliveryAdapter(Protocol):
    """Outbound adapter; external implementations must support idempotency."""

    channel: CommunicationChannel
    supports_idempotency: bool

    def send(
        self,
        *,
        recipient: str,
        subject: Optional[str],
        body: str,
        metadata: Optional[Dict[str, str]] = None,
    ) -> DeliveryResult:
        ...


class MockKnowledgeProvider:
    """
    Mock KnowledgeProvider with clearly labelled sample Trident Techserv data.

    Strictly hides unapproved or retired entries so automated messages never
    use unverified claims.
    """

    def __init__(
        self, entries: Optional[Iterable[ApprovedKnowledgeEntry]] = None
    ) -> None:
        if entries is None:
            entries = _default_mock_knowledge()
        self._entries: Dict[str, ApprovedKnowledgeEntry] = {
            entry.id: entry.model_copy(deep=True) for entry in entries
        }

    def list_approved_knowledge(self) -> List[ApprovedKnowledgeEntry]:
        return [
            entry.model_copy(deep=True)
            for entry in self._entries.values()
            if entry.is_approved and entry.is_active
        ]

    def get_company_profile_context(self) -> Dict[str, str]:
        approved = self.list_approved_knowledge()
        if not approved:
            return {}

        company_name = "Trident Techserv (Sample Approved Profile)"
        services: List[str] = []
        for entry in approved:
            if entry.metadata.get("company_name"):
                company_name = entry.metadata["company_name"]
            if entry.category == "service":
                services.append(entry.content)

        context: Dict[str, str] = {"company_name": company_name}
        if services:
            context["service_description"] = "; ".join(services)
        return context

    def upsert_entry(self, entry: ApprovedKnowledgeEntry) -> None:
        self._entries[entry.id] = entry.model_copy(deep=True)


class MockPlatformCapabilityProvider:
    """
    Mock PlatformCapabilityProvider reflecting compliant platform capabilities.

    By default, freelance marketplaces (`truelancer`, `upwork`, `freelancer`,
    `peopleperhour`, `guru`, `malt`) are `manual_only` for `send_messages`.
    """

    def __init__(
        self,
        capabilities_map: Optional[Dict[str, Dict[str, str]]] = None,
    ) -> None:
        self._map: Dict[str, Dict[str, str]] = (
            dict(capabilities_map)
            if capabilities_map is not None
            else _default_platform_capabilities()
        )

    def supports_capability(
        self, platform_key: str, capability_name: str
    ) -> PlatformCapabilityDecision:
        normalized = (platform_key or "").strip().lower() or "unknown"
        platform_caps = self._map.get(normalized, {})
        support_level = platform_caps.get(capability_name, "manual_only")
        is_automated = support_level in ("official_api", "authorized_provider")

        if is_automated:
            reason = (
                f"Platform '{normalized}' supports '{capability_name}' via "
                f"{support_level}."
            )
        elif support_level == "unsupported":
            reason = (
                f"Platform '{normalized}' does not support '{capability_name}'; "
                "manual handling is required."
            )
        else:
            reason = (
                f"Platform '{normalized}' only permits manual '{capability_name}' "
                "(manual_only); automated outreach is not permitted."
            )

        return PlatformCapabilityDecision(
            platform_key=normalized,
            capability_name=capability_name,
            support_level=support_level,  # type: ignore[arg-type]
            is_automated=is_automated,
            reason=reason,
        )

    def set_capability(
        self, platform_key: str, capability_name: str, support_level: str
    ) -> None:
        key = platform_key.strip().lower()
        self._map.setdefault(key, {})[capability_name] = support_level


class MockPlatformMessageAdapter:
    """Dry-run platform messaging adapter. Records payloads in memory only."""

    channel = CommunicationChannel.PLATFORM

    def __init__(self) -> None:
        self.sent_log: List[Dict[str, Optional[str]]] = []

    def send(
        self,
        *,
        recipient: str,
        subject: Optional[str],
        body: str,
        metadata: Optional[Dict[str, str]] = None,
    ) -> DeliveryResult:
        msg_id = f"dryrun-platform-{uuid.uuid4().hex[:12]}"
        self.sent_log.append(
            {
                "channel": "platform",
                "recipient": recipient,
                "subject": subject,
                "body": body,
                "external_message_id": msg_id,
            }
        )
        return DeliveryResult(
            delivered=True,
            delivery_status=DeliveryStatus.DRY_RUN_SENT,
            external_message_id=msg_id,
            detail="Simulated platform message recorded in dry-run mode (not sent externally).",
            is_dry_run=True,
        )


class MockEmailDeliveryAdapter:
    """Dry-run email delivery adapter. Records payloads in memory only."""

    channel = CommunicationChannel.EMAIL

    def __init__(self) -> None:
        self.sent_log: List[Dict[str, Optional[str]]] = []

    def send(
        self,
        *,
        recipient: str,
        subject: Optional[str],
        body: str,
        metadata: Optional[Dict[str, str]] = None,
    ) -> DeliveryResult:
        msg_id = f"dryrun-email-{uuid.uuid4().hex[:12]}"
        self.sent_log.append(
            {
                "channel": "email",
                "recipient": recipient,
                "subject": subject,
                "body": body,
                "external_message_id": msg_id,
            }
        )
        return DeliveryResult(
            delivered=True,
            delivery_status=DeliveryStatus.DRY_RUN_SENT,
            external_message_id=msg_id,
            detail="Simulated email recorded in dry-run mode (not sent externally).",
            is_dry_run=True,
        )


def _default_mock_knowledge() -> List[ApprovedKnowledgeEntry]:
    """Clearly labelled sample approved knowledge entries (until Member 3 merges)."""
    return [
        ApprovedKnowledgeEntry(
            id="kb-sample-001",
            document_id="doc-sample-profile",
            version_number=1,
            title="[SAMPLE] Trident Techserv Core Engineering Services",
            category="service",
            content=(
                "Custom SaaS engineering, AI-powered workflow automation, and "
                "vertical software product delivery"
            ),
            metadata={"company_name": "Trident Techserv"},
            is_approved=True,
            is_active=True,
        ),
        ApprovedKnowledgeEntry(
            id="kb-sample-unapproved",
            document_id="doc-sample-draft",
            version_number=1,
            title="[SAMPLE UNAPPROVED] Draft Pricing Sheet",
            category="pricing",
            content="Unapproved draft pricing claim — must never be exposed.",
            metadata={},
            is_approved=False,
            is_active=True,
        ),
    ]


def _default_platform_capabilities() -> Dict[str, Dict[str, str]]:
    return {
        "truelancer": {"send_messages": "manual_only", "read_replies": "manual_only"},
        "upwork": {"send_messages": "manual_only", "read_replies": "manual_only"},
        "freelancer": {"send_messages": "manual_only", "read_replies": "manual_only"},
        "peopleperhour": {"send_messages": "manual_only", "read_replies": "manual_only"},
        "guru": {"send_messages": "manual_only", "read_replies": "manual_only"},
        "malt": {"send_messages": "manual_only", "read_replies": "manual_only"},
    }
