import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.contracts import (
    MockEmailDeliveryAdapter,
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockQualifiedOpportunityProvider,
)
from src.business_ops.models import (
    AutomationSettingsUpdate,
    CommunicationChannel,
    CommunicationMode,
    ContactCreate,
    EscalationActionRequest,
    EscalationCreate,
    EscalationReason,
    EscalationSeverity,
    FollowUpApproveRequest,
    FollowUpCreate,
    FollowUpMode,
    FollowUpStatus,
    ConversationRecord,
    ConversationStatus,
    CommunicationChannel,
    InboundReplyRequest,
    DeliveryResult,
    DeliveryStatus,
    OpportunityAutomationOverrideUpdate,
    QualifiedOpportunityInfo,
)
from src.business_ops.repository import (
    InMemoryAssignmentRepository,
    InMemoryCommunicationRepository,
)
from src.business_ops.assignment_service import AssignmentService
from src.business_ops.communication_service import CommunicationService
from src.business_ops.follow_up_service import (
    FollowUpError,
    FollowUpService,
)
from src.business_ops.template_service import TemplateService


def build_harness():
    opps = MockQualifiedOpportunityProvider()
    comm_repo = InMemoryCommunicationRepository()
    assign_repo = InMemoryAssignmentRepository()
    template_service = TemplateService(
        repository=comm_repo,
        knowledge_provider=MockKnowledgeProvider(),
        opportunity_provider=opps,
    )
    comm = CommunicationService(
        repository=comm_repo,
        assignment_repository=assign_repo,
        opportunity_provider=opps,
        platform_capability_provider=MockPlatformCapabilityProvider(),
        template_service=template_service,
        delivery_adapters={
            CommunicationChannel.EMAIL: MockEmailDeliveryAdapter(),
        },
    )
    followups = FollowUpService(
        repository=comm_repo,
        communication_service=comm,
        opportunity_provider=opps,
    )
    comm.follow_up_service = followups
    return comm_repo, comm, followups, opps


def create_contact(comm):
    return comm.create_contact(
        ContactCreate(
            project_id="proj-001",
            name="Test Client",
            email="client@example.com",
            is_verified=True,
        )
    )


def test_manual_follow_up_requires_approval_and_has_timezone_due_date():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)

    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            due_at=datetime.now(timezone.utc) + timedelta(hours=72),
            mode=FollowUpMode.MANUAL,
            stage=1,
        )
    )

    assert record.status == FollowUpStatus.PENDING
    assert record.due_at.tzinfo is not None
    assert record.approved_at is None


def test_duplicate_follow_up_is_prevented():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    payload = FollowUpCreate(
        project_id="proj-001",
        contact_id=contact.id,
        stage=2,
        mode=FollowUpMode.MANUAL,
        idempotency_key="follow-up-key-1",
    )

    first = followups.create_follow_up(payload)
    replay = followups.create_follow_up(payload)

    assert replay.id == first.id


def test_reply_cancels_pending_project_follow_ups():
    repo, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    now = datetime.now(timezone.utc)
    conversation = repo.create_conversation(
        ConversationRecord(
            id="conv-1",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.AWAITING_REPLY,
            initial_outreach_sent=True,
            created_at=now,
            updated_at=now,
        )
    )
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.MANUAL,
            stage=1,
        )
    )

    comm.record_inbound_reply(
        conversation.id,
        InboundReplyRequest(body="We are interested."),
        actor_user_id="emp-1",
    )

    cancelled = followups.repository.get_follow_up(record.id)
    assert cancelled.status == FollowUpStatus.CANCELLED


def test_global_pause_cancels_pending_follow_ups():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.AUTOMATIC,
            stage=1,
        )
    )

    comm.pause_global(actor_user_id="admin-1")

    cancelled = followups.repository.get_follow_up(record.id)
    assert cancelled.status == FollowUpStatus.CANCELLED


@pytest.mark.parametrize(
    ("reply_request", "expected_status"),
    [
        (InboundReplyRequest(body="We are declining." , is_decline=True), ConversationStatus.DECLINED),
        (InboundReplyRequest(body="Remove me.", is_opt_out=True), ConversationStatus.OPTED_OUT),
    ],
)
def test_decline_and_opt_out_cancel_pending_follow_ups(reply_request, expected_status):
    repo, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    now = datetime.now(timezone.utc)
    conversation = repo.create_conversation(
        ConversationRecord(
            id=f"conv-{expected_status.value}",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.AWAITING_REPLY,
            initial_outreach_sent=True,
            created_at=now,
            updated_at=now,
        )
    )
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.AUTOMATIC,
            stage=1,
        )
    )

    updated = comm.record_inbound_reply(conversation.id, reply_request)
    assert updated.conversation.status == expected_status
    assert followups.repository.get_follow_up(record.id).status == FollowUpStatus.CANCELLED


def test_opportunity_pause_and_closed_state_block_execution():
    repo, comm, followups, opps = build_harness()
    contact = create_contact(comm)
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.AUTOMATIC,
            stage=1,
        )
    )

    comm.set_opportunity_override(
        "proj-001",
        OpportunityAutomationOverrideUpdate(is_paused=True),
        actor_user_id="admin-1",
    )
    paused = followups.execute_follow_up(record.id)
    assert paused.status == FollowUpStatus.CANCELLED

    opps.upsert_opportunity(
        QualifiedOpportunityInfo(
            project_id="proj-002",
            title="Inactive",
            eligibility_status="inactive",
            is_qualified=False,
        )
    )
    contact2 = comm.create_contact(
        ContactCreate(
            project_id="proj-002",
            name="Inactive Client",
            email="inactive@example.com",
            is_verified=True,
        )
    )
    closed = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-002",
            contact_id=contact2.id,
            mode=FollowUpMode.AUTOMATIC,
            stage=1,
        )
    )
    closed = followups.execute_follow_up(closed.id)
    assert closed.status == FollowUpStatus.CANCELLED


def test_approved_manual_follow_up_executes_as_manual_sent():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    now = datetime.now(timezone.utc)
    followups.repository.create_conversation(
        ConversationRecord(
            id="conv-manual",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.OPEN,
            initial_outreach_sent=True,
            created_at=now,
            updated_at=now,
        )
    )
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.MANUAL,
            stage=1,
            body="Following up on your project.",
        )
    )

    approved = followups.approve_follow_up(
        record.id,
        FollowUpApproveRequest(execute=True),
        actor_user_id="emp-1",
    )

    assert approved.status == FollowUpStatus.SENT, approved.last_error
    assert approved.approved_at is not None


def test_failed_delivery_is_not_marked_sent():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    now = datetime.now(timezone.utc)
    followups.repository.create_conversation(
        ConversationRecord(
            id="conv-failed",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.OPEN,
            initial_outreach_sent=True,
            created_at=now,
            updated_at=now,
        )
    )
    comm.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        )
    )

    class FailedEmailAdapter:
        channel = CommunicationChannel.EMAIL

        def send(self, **kwargs):
            return DeliveryResult(
                delivered=False,
                delivery_status=DeliveryStatus.FAILED,
                detail="Simulated delivery failure",
                is_dry_run=False,
            )

    comm.delivery_adapters[CommunicationChannel.EMAIL] = FailedEmailAdapter()
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.AUTOMATIC,
            stage=1,
        )
    )

    failed = followups.execute_follow_up(record.id)
    assert failed.status == FollowUpStatus.FAILED
    assert failed.last_error


def test_concurrent_execution_does_not_duplicate_delivery():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    now = datetime.now(timezone.utc)
    conversation = followups.repository.create_conversation(
        ConversationRecord(
            id="conv-concurrent",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.OPEN,
            initial_outreach_sent=True,
            created_at=now,
            updated_at=now,
        )
    )
    comm.update_automation_settings(
        AutomationSettingsUpdate(
            communication_mode=CommunicationMode.AUTOMATIC,
            automatic_sending_enabled=True,
        )
    )
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.AUTOMATIC,
            stage=1,
            idempotency_key="concurrent-follow-up",
        )
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(followups.execute_follow_up, record.id)
            for _ in range(2)
        ]
        for future in futures:
            try:
                future.result()
            except Exception:
                pass

    messages = followups.repository.list_messages(conversation.id)
    assert sum(1 for message in messages if message.idempotency_key == "concurrent-follow-up") <= 1


def test_active_escalation_is_deduplicated():
    _, _, followups, _ = build_harness()
    payload = EscalationCreate(
        reason=EscalationReason.OVERDUE_FOLLOW_UP,
        severity=EscalationSeverity.HIGH,
        project_id="proj-001",
        follow_up_id="follow-1",
    )

    first = followups.create_escalation(payload)
    try:
        followups.create_escalation(payload)
        assert False, "Duplicate escalation should have been rejected"
    except FollowUpError:
        pass

    resolved = followups.resolve_escalation(
        first.id,
        EscalationActionRequest(resolution="Issue resolved."),
        actor_user_id="emp-1",
    )
    assert resolved.resolution == "Issue resolved."
