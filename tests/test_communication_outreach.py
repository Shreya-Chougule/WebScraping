import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from auth import create_access_token
from src.business_ops.assignment_service import AssignmentService
from src.business_ops.communication_service import (
    AutomationPausedError,
    ChannelNotPermittedError,
    CommunicationService,
    ContactOptedOutError,
    DailyLimitExceededError,
    DeliveryProviderError,
    DuplicateContactError,
    DuplicateOutreachError,
    InvalidCommunicationRequestError,
    MissingAssignedOwnerError,
)
from src.business_ops.contracts import (
    MockEmailDeliveryAdapter,
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockPlatformMessageAdapter,
    MockQualifiedOpportunityProvider,
    MockTeamProvider,
)
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.follow_up_service import FollowUpBlockedError, FollowUpService
from src.business_ops.models import (
    ApprovedKnowledgeEntry,
    AutomationSettingsUpdate,
    AvailabilityStatus,
    CommunicationChannel,
    CommunicationMode,
    ContactCreate,
    ContactUpdate,
    ConversationRecord,
    ConversationStatus,
    DeliveryStatus,
    DeliveryResult,
    InboundReplyRequest,
    MessageDirection,
    MessageTemplateCreate,
    MessageTemplateUpdate,
    OpportunityAutomationOverrideUpdate,
    OutreachRequest,
    FollowUpCreate,
    QualifiedOpportunityInfo,
    SendMessageRequest,
    TeamMemberInfo,
    TemplatePreviewRequest,
    TemplateType,
)
from src.business_ops.repository import (
    InMemoryAssignmentRepository,
    InMemoryCommunicationRepository,
)
from src.business_ops.router import (
    business_ops_router,
    get_trusted_business_context,
    get_assignment_service,
    get_communication_service,
    get_template_service,
)
from src.business_ops.template_service import (
    InvalidTemplatePlaceholderError,
    MissingApprovedKnowledgeError,
    MissingTemplatePlaceholderError,
    TemplateService,
)


def make_token(user_id: str, role: str = "viewer", full_name: str = "Test User") -> str:
    return create_access_token(
        {
            "sub": user_id,
            "email": f"{user_id}@scrapescout.test",
            "role": role,
            "full_name": full_name,
        }
    )


def build_comm_harness():
    assign_repo = InMemoryAssignmentRepository()
    comm_repo = InMemoryCommunicationRepository()
    team = MockTeamProvider(
        members=[
            TeamMemberInfo(
                id="emp-1",
                name="Aarav Mehta",
                availability=AvailabilityStatus.AVAILABLE,
                is_eligible=True,
                current_workload=0,
                max_workload=5,
            ),
            TeamMemberInfo(
                id="emp-2",
                name="Diya Kulkarni",
                availability=AvailabilityStatus.AVAILABLE,
                is_eligible=True,
                current_workload=0,
                max_workload=5,
            ),
        ]
    )
    opps = MockQualifiedOpportunityProvider(
        opportunities=[
            QualifiedOpportunityInfo(
                opportunity_association_id="proj-1",
                title="Custom SaaS CRM Portal",
                eligibility_status="eligible",
                qualifying_status="approved",
                commercial_fit_score=85.0,
                score_band="High",
                source_name="Truelancer",
                client_name="Acme Corp",
                is_qualified=True,
            ),
            QualifiedOpportunityInfo(
                opportunity_association_id="proj-2",
                title="AI Automation Workflow",
                eligibility_status="eligible",
                qualifying_status="approved",
                commercial_fit_score=80.0,
                score_band="High",
                source_name="ApiPartnerPlatform",
                client_name="Beta Labs",
                is_qualified=True,
            ),
            QualifiedOpportunityInfo(
                opportunity_association_id="proj-3",
                title="Vertical Fintech App",
                eligibility_status="eligible",
                qualifying_status="approved",
                commercial_fit_score=78.0,
                score_band="Medium",
                source_name="Truelancer",
                client_name="Gamma Fin",
                is_qualified=True,
            ),
        ]
    )
    kb = MockKnowledgeProvider()
    caps = MockPlatformCapabilityProvider()
    caps.set_capability("apipartnerplatform", "send_messages", "official_api")

    email_adapter = MockEmailDeliveryAdapter()
    platform_adapter = MockPlatformMessageAdapter()

    assign_svc = AssignmentService(
        repository=assign_repo,
        team_provider=team,
        opportunity_provider=opps,
    )
    tpl_svc = TemplateService(
        repository=comm_repo,
        knowledge_provider=kb,
        opportunity_provider=opps,
        team_provider=team,
    )
    comm_svc = CommunicationService(
        repository=comm_repo,
        assignment_repository=assign_repo,
        opportunity_provider=opps,
        platform_capability_provider=caps,
        template_service=tpl_svc,
        team_provider=team,
        delivery_adapters={
            CommunicationChannel.EMAIL: email_adapter,
            CommunicationChannel.PLATFORM: platform_adapter,
        },
    )

    app = FastAPI()
    app.include_router(business_ops_router)
    app.dependency_overrides[get_trusted_business_context] = lambda: TrustedBusinessContext(
        user_id="test-admin",
        organization_id="test-org",
        membership_id="test-membership",
        role="admin",
        team_ids=frozenset(),
    )
    app.dependency_overrides[get_assignment_service] = lambda: assign_svc
    app.dependency_overrides[get_template_service] = lambda: tpl_svc
    app.dependency_overrides[get_communication_service] = lambda: comm_svc

    return (
        assign_svc,
        tpl_svc,
        comm_svc,
        comm_repo,
        kb,
        caps,
        email_adapter,
        platform_adapter,
        TestClient(app),
    )


# ============================================================
# CONTACT MANAGEMENT TESTS
# ============================================================


def test_contact_creation_validation_and_duplicate_prevention():
    _, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()

    # Scraped contact defaults to unverified (never assumed legitimate)
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Acme Founder",
            email="founder@acme.example",
            platform_handle="acme_founder",
            platform_key="truelancer",
        )
    )
    assert contact.is_verified is False
    assert contact.opted_out is False
    assert contact.source_name == "Truelancer"

    # Duplicate email on the same project is rejected
    with pytest.raises(DuplicateContactError):
        comm_svc.create_contact(
            ContactCreate(
                project_id="proj-1",
                name="Duplicate Email",
                email="FOUNDER@ACME.EXAMPLE",
            )
        )

    # Duplicate platform handle on same project + platform is rejected
    with pytest.raises(DuplicateContactError):
        comm_svc.create_contact(
            ContactCreate(
                project_id="proj-1",
                name="Duplicate Handle",
                platform_handle="acme_founder",
                platform_key="truelancer",
            )
        )

    # Invalid email format is rejected by Pydantic
    with pytest.raises(ValueError):
        ContactCreate(project_id="proj-1", name="Bad", email="not-an-email")

    # Verify contact explicitly
    verified = comm_svc.update_contact(contact.id, ContactUpdate(is_verified=True))
    assert verified.is_verified is True


# ============================================================
# TEMPLATE & KNOWLEDGE GROUNDING TESTS
# ============================================================


def test_template_creation_versioning_and_rendering_with_approved_knowledge():
    _, tpl_svc, _, _, kb, _, _, _, _ = build_comm_harness()

    tpl = tpl_svc.create_template(
        MessageTemplateCreate(
            name="Intro Template",
            template_type=TemplateType.INTRODUCTION,
            channel=CommunicationChannel.EMAIL,
            subject_template="Proposal inquiry for {project_title}",
            body_template=(
                "Hi {client_name}, {company_name} offers {service_description} "
                "and would like to discuss {project_title}."
            ),
        ),
        actor_user_id="admin-1",
    )
    assert tpl.version == 1
    assert set(tpl.placeholders) == {
        "project_title",
        "client_name",
        "company_name",
        "service_description",
    }

    preview = tpl_svc.preview_template(
        tpl.id,
        TemplatePreviewRequest(
            project_id="proj-1",
            context={
                # Even if caller attempts to pass fabricated company claims,
                # approved knowledge overrides company_name/service_description.
                "company_name": "Fabricated Inc",
                "service_description": "Guaranteed 100% magic delivery",
            },
        ),
    )
    assert "Trident Techserv" in preview.rendered_body
    assert "Fabricated Inc" not in preview.rendered_body
    assert "Unapproved draft pricing claim" not in preview.rendered_body
    assert preview.knowledge_entry_ids == ["kb-sample-001"]

    # Updating template increments version and keeps history
    updated = tpl_svc.update_template(
        tpl.id,
        MessageTemplateUpdate(
            body_template="Hello {client_name}, {company_name} can help with {project_title}.",
            change_note="Simplified greeting",
        ),
        actor_user_id="admin-1",
    )
    assert updated.version == 2
    assert len(updated.version_history) == 2

    # Removing all approved knowledge blocks rendering templates requiring it
    kb.upsert_entry(
        ApprovedKnowledgeEntry(
            id="kb-sample-001",
            document_id="doc-sample-profile",
            version_number=1,
            title="Retired",
            category="service",
            content="Retired",
            is_approved=True,
            is_active=False,
        )
    )
    with pytest.raises(MissingApprovedKnowledgeError):
        tpl_svc.preview_template(tpl.id, TemplatePreviewRequest(project_id="proj-1"))


def test_template_rejects_invalid_and_missing_placeholders():
    _, tpl_svc, _, _, _, _, _, _, _ = build_comm_harness()

    with pytest.raises(InvalidTemplatePlaceholderError):
        tpl_svc.create_template(
            MessageTemplateCreate(
                name="Unsupported Placeholder",
                template_type=TemplateType.INTRODUCTION,
                body_template="We promise {guaranteed_discount} off!",
            )
        )

    with pytest.raises(InvalidTemplatePlaceholderError):
        tpl_svc.create_template(
            MessageTemplateCreate(
                name="Malformed Placeholder",
                template_type=TemplateType.INTRODUCTION,
                body_template="Hello {client_name",
            )
        )

    tpl = tpl_svc.create_template(
        MessageTemplateCreate(
            name="Needs Client & Budget",
            template_type=TemplateType.PROPOSAL_COVER,
            body_template="Hi {client_name}, budget note: {budget}.",
            requires_approved_knowledge=False,
        )
    )

    with pytest.raises(MissingTemplatePlaceholderError):
        tpl_svc.preview_template(
            tpl.id, TemplatePreviewRequest(context={"client_name": "Alice"})
        )


# ============================================================
# COMMUNICATION MODES, PAUSES, CAPABILITIES & SAFETY TESTS
# ============================================================


def test_manual_mode_default_and_manual_logging():
    (
        assign_svc,
        _,
        comm_svc,
        _,
        _,
        _,
        email_adapter,
        platform_adapter,
        _,
    ) = build_comm_harness()

    # Safe defaults: manual mode & automatic sending disabled
    settings = comm_svc.get_automation_settings()
    assert settings.communication_mode == CommunicationMode.MANUAL
    assert settings.automatic_sending_enabled is False

    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Acme Founder",
            email="founder@acme.example",
            is_verified=True,
        )
    )

    # Triggering outreach in default manual mode must NOT dispatch externally
    res = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            subject="Hello",
            body="Initial outreach text",
        ),
        actor_user_id="emp-1",
    )
    assert res.conversation.owner_user_id == "emp-1"
    assert res.message.audience == "external_client"
    assert res.message.delivery_status == DeliveryStatus.MANUAL_PENDING
    assert res.message.requires_manual_action is True
    assert email_adapter.sent_log == []
    assert platform_adapter.sent_log == []

    # Manual communication log records manual_sent without adapter dispatch
    follow = comm_svc.send_conversation_message(
        res.conversation.id,
        SendMessageRequest(
            channel=CommunicationChannel.MANUAL,
            body="Sent intro manually on Truelancer web UI.",
            mark_manual_sent=True,
        ),
        actor_user_id="emp-1",
    )
    assert follow.message.delivery_status == DeliveryStatus.MANUAL_SENT
    assert follow.conversation.status == ConversationStatus.AWAITING_REPLY
    assert email_adapter.sent_log == []
    assert platform_adapter.sent_log == []


def test_automatic_mode_dry_run_and_unverified_contact_guard():
    assign_svc, tpl_svc, comm_svc, comm_repo, _, _, email_adapter, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    assign_svc.manual_assign("proj-3", "emp-2")

    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        ),
        actor_user_id="admin-1",
    )

    tpl = tpl_svc.create_template(
        MessageTemplateCreate(
            name="Auto Intro",
            template_type=TemplateType.INTRODUCTION,
            channel=CommunicationChannel.EMAIL,
            subject_template="Hello regarding {project_title}",
            body_template="Hi {client_name}, {company_name} provides {service_description}.",
        )
    )

    # 1. Unverified contact email must NOT be auto-sent
    unverified_contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-3",
            name="Scraped Lead",
            email="scraped@gamma.example",
            is_verified=False,
        )
    )
    unverified_res = comm_svc.trigger_outreach(
        "proj-3",
        OutreachRequest(
            contact_id=unverified_contact.id,
            channel=CommunicationChannel.EMAIL,
            template_id=tpl.id,
        ),
    )
    assert unverified_res.message.delivery_status == DeliveryStatus.MANUAL_PENDING
    assert unverified_res.message.requires_manual_action is True
    assert "not verified" in (unverified_res.message.manual_action_reason or "").lower()
    assert len(email_adapter.sent_log) == 0

    # 2. Verified contact dispatches in dry-run/mock mode (no real email sent)
    verified_contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Verified Client",
            email="client@acme.example",
            is_verified=True,
        )
    )
    auto_res = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=verified_contact.id,
            channel=CommunicationChannel.EMAIL,
            template_id=tpl.id,
        ),
    )
    assert auto_res.message.delivery_status == DeliveryStatus.DRY_RUN_SENT
    assert auto_res.message.external_message_id.startswith("dryrun-email-")
    assert auto_res.conversation.status == ConversationStatus.OPEN
    assert auto_res.conversation.initial_outreach_sent is False
    assert len(email_adapter.sent_log) == 1

    # A local dry-run is preparation only and must not satisfy the follow-up
    # service's confirmed-outbound prerequisite.
    follow_up_svc = FollowUpService(
        repository=comm_repo,
        communication_service=comm_svc,
        opportunity_provider=comm_svc.opportunity_provider,
    )
    with pytest.raises(FollowUpBlockedError, match="confirmed outbound communication"):
        follow_up_svc.create_follow_up(
            FollowUpCreate(
                project_id="proj-1",
                contact_id=verified_contact.id,
                channel=CommunicationChannel.EMAIL,
            )
        )


def test_unrecognized_email_adapter_is_never_called():
    assign_svc, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        )
    )
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Verified Client",
            email="client@acme.example",
            is_verified=True,
        )
    )

    class ExternalAdapter:
        called = False

        def send(self, **_kwargs):
            self.called = True
            raise AssertionError("External delivery must remain disabled.")

    adapter = ExternalAdapter()
    comm_svc.delivery_adapters[CommunicationChannel.EMAIL] = adapter
    result = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            body="A manually reviewed message.",
        ),
    )

    assert adapter.called is False
    assert result.message.delivery_status == DeliveryStatus.MANUAL_PENDING
    assert "dispatch is disabled" in (result.message.manual_action_reason or "")


def test_external_delivery_requires_explicit_gate_and_idempotent_provider_contract():
    assign_svc, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    comm_svc.update_automation_settings(AutomationSettingsUpdate(
        communication_mode=CommunicationMode.AUTOMATIC,
        automatic_sending_enabled=True,
    ))
    contact = comm_svc.create_contact(ContactCreate(
        project_id="proj-1", name="Synthetic Contact", email="client@example.test", is_verified=True,
    ))

    class AuthorizedSyntheticAdapter:
        supports_idempotency = True

        def __init__(self):
            self.calls = []

        def send(self, **kwargs):
            self.calls.append(kwargs)
            return DeliveryResult(
                delivered=True, delivery_status=DeliveryStatus.SENT,
                external_message_id="synthetic-provider-message",
                detail="Synthetic provider result", is_dry_run=False,
            )

    adapter = AuthorizedSyntheticAdapter()
    comm_svc.delivery_adapters[CommunicationChannel.EMAIL] = adapter
    payload = OutreachRequest(
        contact_id=contact.id, channel=CommunicationChannel.EMAIL,
        body="Synthetic approved message.", idempotency_key="synthetic-send-once",
    )

    # Explicitly enabled only in this synthetic test, an adapter must declare
    # idempotency support and receives the durable key for retry safety.
    assert comm_svc.external_dispatch_enabled is False
    comm_svc.external_dispatch_enabled = True
    sent = comm_svc.trigger_outreach("proj-1", payload)
    assert sent.message.delivery_status == DeliveryStatus.SENT
    assert sent.message.sent_at is not None
    assert adapter.calls[0]["metadata"]["idempotency_key"] == "synthetic-send-once"
    replay = comm_svc.trigger_outreach("proj-1", payload)
    assert replay.idempotent_replay is True
    assert len(adapter.calls) == 1


def test_email_draft_is_not_dispatched_and_admin_reviewed_send_is_idempotent():
    assign_svc, _, comm_svc, repository, _, _, mock_adapter, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(ContactCreate(
        project_id="proj-1", name="Synthetic verified contact",
        email="recipient@example.test", is_verified=True,
    ))
    draft = comm_svc.trigger_outreach("proj-1", OutreachRequest(
        contact_id=contact.id, channel=CommunicationChannel.EMAIL,
        subject="Synthetic subject", body="Synthetic review-only body.",
        draft_only=True, idempotency_key="email-draft-request-0001",
    ))
    assert draft.message.delivery_status == DeliveryStatus.MANUAL_PENDING
    assert draft.message.sent_at is None
    assert draft.conversation.initial_outreach_sent is False
    assert mock_adapter.sent_log == []

    class AuthorizedSyntheticAdapter:
        supports_idempotency = True

        def __init__(self):
            self.calls = []

        def send(self, **kwargs):
            self.calls.append(kwargs)
            return DeliveryResult(
                delivered=True, delivery_status=DeliveryStatus.SENT,
                external_message_id="synthetic-accepted-001",
                detail="Synthetic provider accepted the test message.", is_dry_run=False,
            )

    adapter = AuthorizedSyntheticAdapter()
    comm_svc.delivery_adapters[CommunicationChannel.EMAIL] = adapter
    comm_svc.external_dispatch_enabled = True
    readiness = comm_svc.delivery_readiness()
    assert readiness.reviewed_admin_send_available is True
    assert readiness.automatic_email_available is False

    sent = comm_svc.dispatch_reviewed_email_draft(
        draft.conversation.id, draft.message.id, confirmed=True,
        idempotency_key="reviewed-send-request-0001", actor_user_id="test-admin",
    )
    assert sent.message.delivery_status == DeliveryStatus.SENT
    assert sent.message.context["source_draft_id"] == draft.message.id
    assert sent.conversation.initial_outreach_sent is True
    follow_ups = FollowUpService(
        repository=repository,
        communication_service=comm_svc,
        opportunity_provider=comm_svc.opportunity_provider,
    )
    scheduled = follow_ups.create_follow_up(FollowUpCreate(
        project_id="proj-1", contact_id=contact.id,
        channel=CommunicationChannel.EMAIL,
        idempotency_key="reviewed-email-follow-up-0001",
    ))
    assert scheduled.status.value == "pending"
    replay = comm_svc.dispatch_reviewed_email_draft(
        draft.conversation.id, draft.message.id, confirmed=True,
        idempotency_key="reviewed-send-request-0002", actor_user_id="test-admin",
    )
    assert replay.idempotent_replay is True
    assert replay.message.id == sent.message.id
    assert len(adapter.calls) == 1
    assert repository.get_conversation(draft.conversation.id).status == ConversationStatus.AWAITING_REPLY


def test_reviewed_email_dispatch_requires_confirmation_and_respects_opt_out():
    assign_svc, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(ContactCreate(
        project_id="proj-1", name="Synthetic contact", email="recipient@example.test", is_verified=True,
    ))
    draft = comm_svc.trigger_outreach("proj-1", OutreachRequest(
        contact_id=contact.id, channel=CommunicationChannel.EMAIL,
        subject="Review", body="Draft", draft_only=True,
        idempotency_key="email-draft-request-0002",
    ))
    comm_svc.external_dispatch_enabled = True
    with pytest.raises(InvalidCommunicationRequestError, match="confirmation"):
        comm_svc.dispatch_reviewed_email_draft(
            draft.conversation.id, draft.message.id, confirmed=False,
            idempotency_key="reviewed-send-request-0003", actor_user_id="test-admin",
        )
    comm_svc.update_contact(contact.id, ContactUpdate(opted_out=True))
    with pytest.raises(ContactOptedOutError):
        comm_svc.dispatch_reviewed_email_draft(
            draft.conversation.id, draft.message.id, confirmed=True,
            idempotency_key="reviewed-send-request-0004", actor_user_id="test-admin",
        )


def test_delivery_status_is_sanitized_and_admin_dispatch_route_is_role_gated():
    *_, client = build_comm_harness()
    status_response = client.get(
        "/communications/delivery-status",
        headers={"Authorization": f"Bearer {make_token('viewer-1', 'viewer')}"},
    )
    assert status_response.status_code == 200
    status_data = status_response.json()
    assert status_data["external_dispatch_enabled"] is False
    assert status_data["reviewed_admin_send_available"] is False
    assert "api_key" not in status_response.text.lower()

    body = {"confirmed": True, "idempotency_key": "reviewed-send-request-0005"}
    denied = client.post(
        "/communications/conversations/missing/drafts/missing/dispatch",
        json=body,
        headers={"Authorization": f"Bearer {make_token('viewer-1', 'viewer')}"},
    )
    assert denied.status_code == 403
    admin_disabled = client.post(
        "/communications/conversations/missing/drafts/missing/dispatch",
        json=body,
        headers={"Authorization": f"Bearer {make_token('admin-1', 'admin')}"},
    )
    assert admin_disabled.status_code == 409
    assert "delivery is not enabled" in admin_disabled.json()["detail"]


def test_enabled_delivery_adapter_failure_is_sanitized_and_not_reported_as_sent():
    assign_svc, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    comm_svc.update_automation_settings(AutomationSettingsUpdate(
        communication_mode=CommunicationMode.AUTOMATIC,
        automatic_sending_enabled=True,
    ))
    contact = comm_svc.create_contact(ContactCreate(
        project_id="proj-1", name="Synthetic Contact", email="client@example.test", is_verified=True,
    ))

    class FailingSyntheticAdapter:
        supports_idempotency = True

        def send(self, **_kwargs):
            raise RuntimeError("private-provider-token")

    comm_svc.external_dispatch_enabled = True
    comm_svc.delivery_adapters[CommunicationChannel.EMAIL] = FailingSyntheticAdapter()
    with pytest.raises(DeliveryProviderError) as error:
        comm_svc.trigger_outreach("proj-1", OutreachRequest(
            contact_id=contact.id, channel=CommunicationChannel.EMAIL,
            body="Synthetic message", idempotency_key="synthetic-send-error",
        ))
    assert "private-provider-token" not in str(error.value)
    assert "did not confirm" in str(error.value)


def test_conversations_and_idempotency_are_separated_by_channel():
    assign_svc, _, comm_svc, repo, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Multi-channel Client",
            email="client@acme.example",
            platform_handle="acme-client",
            platform_key="truelancer",
            is_verified=True,
        )
    )
    idempotency_key = "same-client-operation"

    platform_result = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=contact.id,
            channel=CommunicationChannel.PLATFORM,
            body="Manual platform message.",
            idempotency_key=idempotency_key,
        ),
    )
    email_result = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            body="Manual email message.",
            idempotency_key=idempotency_key,
        ),
    )

    assert platform_result.conversation.id != email_result.conversation.id
    assert platform_result.conversation.channel == CommunicationChannel.PLATFORM
    assert email_result.conversation.channel == CommunicationChannel.EMAIL
    assert repo.get_conversation_by_project_and_contact(
        "proj-1", contact.id, CommunicationChannel.PLATFORM
    ).id == platform_result.conversation.id
    assert repo.get_conversation_by_project_and_contact(
        "proj-1", contact.id, CommunicationChannel.EMAIL
    ).id == email_result.conversation.id


def test_contact_opt_out_stops_all_channel_conversations_for_opportunity():
    _, _, comm_svc, repo, _, _, _, _, _ = build_comm_harness()
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Client",
            email="client@acme.example",
            platform_handle="acme-client",
            is_verified=True,
        )
    )
    now = datetime.now(timezone.utc)
    conversations = [
        repo.create_conversation(
            ConversationRecord(
                id=f"conversation-{channel.value}",
                project_id="proj-1",
                contact_id=contact.id,
                channel=channel,
                created_at=now,
                updated_at=now,
            )
        )
        for channel in (
            CommunicationChannel.EMAIL,
            CommunicationChannel.PLATFORM,
        )
    ]

    comm_svc.update_contact(
        contact.id,
        ContactUpdate(opted_out=True),
    )

    for conversation in conversations:
        updated = repo.get_conversation(conversation.id)
        assert updated.status == ConversationStatus.OPTED_OUT


def test_message_and_reply_channels_must_match_conversation():
    _, _, comm_svc, repo, _, _, _, _, _ = build_comm_harness()
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Client",
            email="client@acme.example",
            is_verified=True,
        )
    )
    now = datetime.now(timezone.utc)
    conversation = repo.create_conversation(
        ConversationRecord(
            id="email-conversation",
            project_id="proj-1",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            created_at=now,
            updated_at=now,
        )
    )

    with pytest.raises(InvalidCommunicationRequestError, match="must match"):
        comm_svc.send_conversation_message(
            conversation.id,
            SendMessageRequest(
                channel=CommunicationChannel.PLATFORM,
                body="Wrong-channel message.",
            ),
        )
    with pytest.raises(InvalidCommunicationRequestError, match="must match"):
        comm_svc.record_inbound_reply(
            conversation.id,
            InboundReplyRequest(
                body="Wrong-channel reply.",
                channel=CommunicationChannel.PLATFORM,
            ),
        )


def test_unsupported_platform_messaging_creates_manual_pending():
    assign_svc, _, comm_svc, _, _, _, _, platform_adapter, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    assign_svc.manual_assign("proj-2", "emp-2")

    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        ),
        actor_user_id="admin-1",
    )

    # Truelancer is manual_only -> must NOT send, must create manual_pending with explanation
    tl_contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Truelancer Client",
            platform_handle="tl_client",
            platform_key="truelancer",
            is_verified=True,
        )
    )
    tl_res = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=tl_contact.id,
            channel=CommunicationChannel.PLATFORM,
            body="Hello from Trident Techserv",
        ),
    )
    assert tl_res.message.delivery_status == DeliveryStatus.MANUAL_PENDING
    assert tl_res.message.requires_manual_action is True
    assert "manual_only" in (tl_res.message.manual_action_reason or "")
    assert len(platform_adapter.sent_log) == 0

    # Platform with official_api uses dry-run platform adapter
    api_contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-2",
            name="API Client",
            platform_handle="beta_user",
            platform_key="apipartnerplatform",
            is_verified=True,
        )
    )
    api_res = comm_svc.trigger_outreach(
        "proj-2",
        OutreachRequest(
            contact_id=api_contact.id,
            channel=CommunicationChannel.PLATFORM,
            body="Hello via official API mock",
        ),
    )
    assert api_res.message.delivery_status == DeliveryStatus.DRY_RUN_SENT
    assert api_res.message.external_message_id.startswith("dryrun-platform-")
    assert len(platform_adapter.sent_log) == 1


def test_global_pause_and_per_opportunity_pause():
    assign_svc, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Acme",
            email="acme@example.com",
            is_verified=True,
        )
    )

    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        )
    )

    # Global pause blocks outreach
    comm_svc.pause_global(actor_user_id="admin-1")
    with pytest.raises(AutomationPausedError):
        comm_svc.trigger_outreach(
            "proj-1",
            OutreachRequest(
                contact_id=contact.id,
                channel=CommunicationChannel.EMAIL,
                body="Blocked by global pause",
            ),
        )

    comm_svc.resume_global(actor_user_id="admin-1")

    # Per-opportunity pause blocks outreach for proj-1
    comm_svc.set_opportunity_override(
        "proj-1",
        OpportunityAutomationOverrideUpdate(is_paused=True, reason="Hold pending review"),
        actor_user_id="admin-1",
    )
    with pytest.raises(AutomationPausedError):
        comm_svc.trigger_outreach(
            "proj-1",
            OutreachRequest(
                contact_id=contact.id,
                channel=CommunicationChannel.EMAIL,
                body="Blocked by opportunity pause",
            ),
        )


def test_duplicate_outreach_idempotency_and_daily_sending_limits():
    assign_svc, _, comm_svc, _, _, _, email_adapter, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    assign_svc.manual_assign("proj-2", "emp-2")

    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
            daily_sending_limit=1,
        )
    )

    c1 = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="C1",
            email="c1@example.com",
            is_verified=True,
        )
    )
    c2 = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-2",
            name="C2",
            email="c2@example.com",
            is_verified=True,
        )
    )

    # First outreach succeeds (consumes daily limit 1/1)
    first = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=c1.id,
            channel=CommunicationChannel.EMAIL,
            body="First intro",
            idempotency_key="outreach-proj1-v1",
        ),
    )
    assert first.idempotent_replay is False

    # Same idempotency_key replays without sending duplicate
    replay = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=c1.id,
            channel=CommunicationChannel.EMAIL,
            body="First intro",
            idempotency_key="outreach-proj1-v1",
        ),
    )
    assert replay.idempotent_replay is True
    assert replay.message.id == first.message.id
    assert len(email_adapter.sent_log) == 1

    # Different idempotency_key / second outreach on same project+contact is rejected
    with pytest.raises(DuplicateOutreachError):
        comm_svc.trigger_outreach(
            "proj-1",
            OutreachRequest(
                contact_id=c1.id,
                channel=CommunicationChannel.EMAIL,
                body="Duplicate attempt",
                idempotency_key="outreach-proj1-v2",
            ),
        )

    # Second project hits daily sending limit (1/1)
    with pytest.raises(DailyLimitExceededError):
        comm_svc.trigger_outreach(
            "proj-2",
            OutreachRequest(
                contact_id=c2.id,
                channel=CommunicationChannel.EMAIL,
                body="Over daily limit",
            ),
        )


def test_opt_out_and_inbound_reply_recording_and_assignment_requirement():
    assign_svc, _, comm_svc, comm_repo, _, _, _, _, _ = build_comm_harness()

    # Unassigned opportunity cannot initiate outreach
    unassigned_contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Client",
            email="client@example.com",
            is_verified=True,
        )
    )
    with pytest.raises(MissingAssignedOwnerError):
        comm_svc.trigger_outreach(
            "proj-1",
            OutreachRequest(
                contact_id=unassigned_contact.id,
                channel=CommunicationChannel.EMAIL,
                body="No owner yet",
            ),
        )

    assign_svc.manual_assign("proj-1", "emp-1")
    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        )
    )

    outreach = comm_svc.trigger_outreach(
        "proj-1",
        OutreachRequest(
            contact_id=unassigned_contact.id,
            channel=CommunicationChannel.EMAIL,
            body="Hello!",
        ),
    )

    # Normal reply updates status to REPLIED
    reply = comm_svc.record_inbound_reply(
        outreach.conversation.id,
        InboundReplyRequest(body="Thanks, please share more details."),
    )
    assert reply.message.direction == MessageDirection.INBOUND
    assert reply.message.delivery_status == DeliveryStatus.RECEIVED
    assert reply.conversation.status == ConversationStatus.REPLIED

    # Opt-out reply marks contact opted_out=True and blocks all future outreach
    opt_out_reply = comm_svc.record_inbound_reply(
        outreach.conversation.id,
        InboundReplyRequest(body="Please remove me from your list.", is_opt_out=True),
    )
    assert opt_out_reply.conversation.status == ConversationStatus.OPTED_OUT
    assert comm_repo.get_contact(unassigned_contact.id).opted_out is True

    with pytest.raises(ContactOptedOutError):
        comm_svc.send_conversation_message(
            outreach.conversation.id,
            SendMessageRequest(
                channel=CommunicationChannel.EMAIL,
                body="Should never be sent after opt-out",
            ),
        )


def test_recorded_inbound_reply_is_idempotent_and_rejects_changed_payload():
    assign_svc, _, comm_svc, comm_repo, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(ContactCreate(
        project_id="proj-1", name="Synthetic contact", email="reply-test@example.test", is_verified=True,
    ))
    initial = comm_svc.trigger_outreach("proj-1", OutreachRequest(
        contact_id=contact.id, channel=CommunicationChannel.MANUAL,
        body="Synthetic draft; not dispatched.", mark_manual_sent=False,
    ))
    payload = InboundReplyRequest(body="Please share the overview.", idempotency_key="reply-agent-test-001")

    first = comm_svc.record_inbound_reply(initial.conversation.id, payload)
    replay = comm_svc.record_inbound_reply(initial.conversation.id, payload)
    assert first.idempotent_replay is False
    assert replay.idempotent_replay is True
    assert replay.message.id == first.message.id
    messages = comm_repo.list_messages(initial.conversation.id)
    assert sum(message.direction == MessageDirection.INBOUND for message in messages) == 1

    with pytest.raises(InvalidCommunicationRequestError, match="already used for different content"):
        comm_svc.record_inbound_reply(initial.conversation.id, InboundReplyRequest(
            body="Changed reply content.", idempotency_key="reply-agent-test-001",
        ))


def test_disallowed_channel_is_blocked():
    assign_svc, _, comm_svc, _, _, _, _, _, _ = build_comm_harness()
    assign_svc.manual_assign("proj-1", "emp-1")
    contact = comm_svc.create_contact(
        ContactCreate(
            project_id="proj-1",
            name="Acme",
            email="acme@example.com",
            is_verified=True,
        )
    )

    comm_svc.update_automation_settings(
        AutomationSettingsUpdate(permitted_channels=[CommunicationChannel.MANUAL])
    )
    with pytest.raises(ChannelNotPermittedError):
        comm_svc.trigger_outreach(
            "proj-1",
            OutreachRequest(
                contact_id=contact.id,
                channel=CommunicationChannel.EMAIL,
                body="Email channel disallowed",
            ),
        )


# ============================================================
# ROUTER HTTP & RBAC TESTS
# ============================================================


def test_communication_router_endpoints_end_to_end_and_rbac():
    _, _, _, _, _, _, email_adapter, _, client = build_comm_harness()
    admin_headers = {"Authorization": f"Bearer {make_token('admin-1', 'admin')}"}
    viewer_headers = {"Authorization": f"Bearer {make_token('emp-1', 'viewer')}"}

    # 1. Assign proj-1 via Prompt 2 endpoint
    assign_res = client.post("/assignments/auto-assign/proj-1", headers=viewer_headers)
    assert assign_res.status_code == 201
    assert assign_res.json()["assigned_to"] == "emp-1"

    # 2. Non-admin cannot change global automation settings or pause
    assert (
        client.put(
            "/automation/settings",
            headers=viewer_headers,
            json={"communication_mode": "automatic"},
        ).status_code
        == 403
    )
    assert client.post("/automation/pause", headers=viewer_headers).status_code == 403

    # 3. Admin enables automatic mode
    settings_res = client.put(
        "/automation/settings",
        headers=admin_headers,
        json={"communication_mode": "automatic", "daily_sending_limit": 10},
    )
    assert settings_res.status_code == 200
    assert settings_res.json()["automatic_sending_enabled"] is True

    # 4. Create & verify contact
    c_res = client.post(
        "/contacts",
        headers=viewer_headers,
        json={
            "project_id": "proj-1",
            "name": "Acme CTO",
            "email": "cto@acme.example",
        },
    )
    assert c_res.status_code == 201
    contact_id = c_res.json()["id"]
    assert c_res.json()["is_verified"] is False

    patch_res = client.patch(
        f"/contacts/{contact_id}",
        headers=viewer_headers,
        json={"is_verified": True},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["is_verified"] is True

    # 5. Create & preview template
    tpl_res = client.post(
        "/templates",
        headers=viewer_headers,
        json={
            "name": "Intro Email",
            "template_type": "introduction",
            "channel": "email",
            "subject_template": "Regarding {project_title}",
            "body_template": "Hi {client_name}, {company_name} offers {service_description}.",
        },
    )
    assert tpl_res.status_code == 201
    tpl_id = tpl_res.json()["id"]

    prev_res = client.post(
        f"/templates/{tpl_id}/preview",
        headers=viewer_headers,
        json={"project_id": "proj-1", "contact_id": contact_id},
    )
    assert prev_res.status_code == 200
    assert "Trident Techserv" in prev_res.json()["rendered_body"]

    # 6. Trigger outreach (dry-run)
    out_res = client.post(
        "/communications/outreach/proj-1",
        headers=viewer_headers,
        json={
            "contact_id": contact_id,
            "channel": "email",
            "template_id": tpl_id,
            "idempotency_key": "http-outreach-1",
        },
    )
    assert out_res.status_code == 201
    conv_id = out_res.json()["conversation"]["id"]
    assert out_res.json()["message"]["delivery_status"] == "dry_run_sent"
    assert len(email_adapter.sent_log) == 1

    # 7. Record reply & retrieve conversation detail
    rep_res = client.post(
        f"/communications/conversations/{conv_id}/replies",
        headers=viewer_headers,
        json={"body": "Interested, let's schedule a call."},
    )
    assert rep_res.status_code == 201
    assert rep_res.json()["conversation"]["status"] == "replied"

    detail_res = client.get(
        f"/communications/conversations/{conv_id}",
        headers=viewer_headers,
    )
    assert detail_res.status_code == 200
    assert len(detail_res.json()["messages"]) == 2
