import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.contracts import (
    MockEmailDeliveryAdapter,
    MockKnowledgeProvider,
    MockPlatformCapabilityProvider,
    MockQualifiedOpportunityProvider,
)
from src.business_ops.context import TrustedBusinessContext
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
    FollowUpCancelRequest,
    FollowUpMode,
    FollowUpStatus,
    ConversationRecord,
    ConversationStatus,
    EscalationRecord,
    EscalationStatus,
    CommunicationChannel,
    InboundReplyRequest,
    DeliveryResult,
    DeliveryStatus,
    InternalReminderRecord,
    OpportunityAutomationOverrideUpdate,
    QualifiedOpportunityInfo,
    ReminderType,
)
from src.business_ops.repository import (
    InMemoryAssignmentRepository,
    InMemoryCommunicationRepository,
)
from src.business_ops.assignment_service import AssignmentService
from src.business_ops.communication_service import CommunicationService
from src.business_ops.follow_up_service import (
    FollowUpAuthorizationError,
    FollowUpError,
    FollowUpService,
)
from src.business_ops.template_service import TemplateService
from backend.auth import CurrentUser, require_authenticated
from src.business_ops.router import (
    follow_ups_router,
    get_follow_up_service,
    get_trusted_business_context,
)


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


def confirm_outbound(repo, project_id, contact_id, channel=CommunicationChannel.EMAIL):
    """Seed the persisted marker a successful outbound delivery records."""
    now = datetime.now(timezone.utc)
    existing = repo.get_conversation_by_project_and_contact(
        project_id, contact_id, channel
    )
    if existing is not None:
        return repo.update_conversation(existing.model_copy(update={
            "initial_outreach_sent": True,
            "last_outbound_at": now,
        }))
    return repo.create_conversation(ConversationRecord(
        id=f"confirmed-{project_id}-{contact_id}-{channel.value}",
        project_id=project_id,
        contact_id=contact_id,
        channel=channel,
        status=ConversationStatus.AWAITING_REPLY,
        initial_outreach_sent=True,
        last_outbound_at=now,
        created_at=now,
        updated_at=now,
    ))


def test_manual_follow_up_requires_approval_and_has_timezone_due_date():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    confirm_outbound(comm.repository, "proj-001", contact.id)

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
    confirm_outbound(comm.repository, "proj-001", contact.id)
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


def test_follow_up_requires_confirmed_outbound_for_same_channel():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)

    with pytest.raises(FollowUpError, match="confirmed outbound communication"):
        followups.create_follow_up(FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.MANUAL,
        ))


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
            last_outbound_at=now,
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


def test_stop_state_on_another_channel_cancels_follow_up():
    repo, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    now = datetime.now(timezone.utc)
    repo.create_conversation(
        ConversationRecord(
            id="conv-platform",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.PLATFORM,
            status=ConversationStatus.DECLINED,
            initial_outreach_sent=True,
            last_outbound_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    repo.create_conversation(
        ConversationRecord(
            id="conv-email",
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            status=ConversationStatus.AWAITING_REPLY,
            initial_outreach_sent=True,
            last_outbound_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            channel=CommunicationChannel.EMAIL,
            mode=FollowUpMode.AUTOMATIC,
        )
    )

    cancelled = followups.execute_follow_up(record.id)

    assert cancelled.status == FollowUpStatus.CANCELLED
    assert "declined" in cancelled.last_error


def test_global_pause_cancels_pending_follow_ups():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    confirm_outbound(comm.repository, "proj-001", contact.id)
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
            last_outbound_at=now,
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
    confirm_outbound(repo, "proj-001", contact.id)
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
            opportunity_association_id="proj-002",
            title="Unapproved",
            eligibility_status="eligible",
            qualifying_status="rejected",
            is_qualified=True,
        )
    )
    contact2 = comm.create_contact(
        ContactCreate(
            project_id="proj-002",
            name="Unapproved Client",
            email="inactive@example.com",
            is_verified=True,
        )
    )
    confirm_outbound(repo, "proj-002", contact2.id)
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
            last_outbound_at=now,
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
        context=TrustedBusinessContext(
            user_id="emp-1",
            organization_id="org-1",
            membership_id="membership-1",
            role="employee",
            team_ids=frozenset(),
        ),
    )

    assert approved.status == FollowUpStatus.SENT, approved.last_error
    assert approved.approved_at is not None
    assert approved.approved_by == "emp-1"
    assert any(
        entry.action.value == "approved" and entry.actor_user_id == "emp-1"
        for entry in approved.history
    )


def test_due_follow_up_worker_processes_approved_manual_task_once_without_external_dispatch():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    confirm_outbound(comm.repository, "proj-001", contact.id)
    due = datetime.now(timezone.utc) - timedelta(seconds=1)
    record = followups.create_follow_up(FollowUpCreate(
        project_id="proj-001", contact_id=contact.id, due_at=due,
        mode=FollowUpMode.MANUAL, stage=1,
        channel=CommunicationChannel.EMAIL,
        body="Synthetic manual-review follow-up.",
    ))
    approved = followups.approve_follow_up(
        record.id,
        FollowUpApproveRequest(execute=False),
        context=TrustedBusinessContext(
            user_id="emp-1", organization_id="org-1", membership_id="membership-1",
            role="employee", team_ids=frozenset(),
        ),
    )
    assert approved.status == FollowUpStatus.PENDING
    assert approved.approved_at is not None

    result = followups.execute_due_follow_ups()

    assert result.total == 1
    assert result.follow_ups[0].id == record.id
    assert result.follow_ups[0].status == FollowUpStatus.SENT
    assert comm.delivery_adapters[CommunicationChannel.EMAIL].sent_log == []
    assert followups.execute_due_follow_ups().total == 0


def test_follow_up_approval_rejects_viewer():
    _, comm, followups, _ = build_harness()
    contact = create_contact(comm)
    confirm_outbound(comm.repository, "proj-001", contact.id)
    record = followups.create_follow_up(
        FollowUpCreate(
            project_id="proj-001",
            contact_id=contact.id,
            mode=FollowUpMode.MANUAL,
            stage=1,
        )
    )

    with pytest.raises(FollowUpAuthorizationError):
        followups.approve_follow_up(
            record.id,
            FollowUpApproveRequest(),
            context=TrustedBusinessContext(
                user_id="viewer-1",
                organization_id="org-1",
                membership_id="membership-2",
                role="viewer",
                team_ids=frozenset(),
            ),
        )


def test_follow_up_approval_rejects_body_supplied_actor_and_missing_membership():
    _, _, followups, _ = build_harness()
    app = FastAPI()
    app.include_router(follow_ups_router)
    current_user = CurrentUser(
        id="employee-1",
        email="employee@example.test",
        role="employee",
        organization_id="org-1",
        membership_id="membership-1",
        team_ids=(),
    )
    app.dependency_overrides[require_authenticated] = lambda: current_user
    app.dependency_overrides[get_follow_up_service] = lambda: followups
    client = TestClient(app)

    forged_actor = client.post(
        "/follow-ups/follow-up-1/approve",
        json={"approved_by": "attacker", "execute": False},
    )
    assert forged_actor.status_code == 422

    current_user.organization_id = None
    current_user.membership_id = None
    missing_membership = client.post(
        "/follow-ups/follow-up-1/approve",
        json={"execute": False},
    )
    assert missing_membership.status_code == 403
    current_user.organization_id = "org-1"
    current_user.membership_id = "membership-1"
    execute_attempt = client.post(
        "/follow-ups/follow-up-1/approve",
        json={"execute": True},
    )
    assert execute_attempt.status_code == 503
    with pytest.raises(ValidationError):
        FollowUpCancelRequest(reason="cancel", actor_user_id="attacker")
    with pytest.raises(ValidationError):
        EscalationActionRequest(actor_user_id="attacker")


def test_reminder_read_is_owner_scoped_and_does_not_acknowledge_escalation():
    repository, _, followups, _ = build_harness()
    now = datetime.now(timezone.utc)
    escalation = repository.create_escalation(
        EscalationRecord(
            id="escalation-1",
            reason=EscalationReason.OVERDUE_FOLLOW_UP,
            severity=EscalationSeverity.MEDIUM,
            responsible_user_id="employee-1",
            created_at=now,
            updated_at=now,
        )
    )
    repository.create_reminder(
        InternalReminderRecord(
            id="reminder-1",
            reminder_type=ReminderType.OPPORTUNITY_ATTENTION,
            title="Review escalation",
            message="A response is overdue.",
            escalation_id=escalation.id,
            responsible_user_id="employee-1",
            created_at=now,
        )
    )
    context = TrustedBusinessContext(
        user_id="employee-1",
        organization_id="org-1",
        membership_id="membership-1",
        role="employee",
        team_ids=frozenset(),
    )

    app = FastAPI()
    app.include_router(follow_ups_router)
    app.dependency_overrides[get_trusted_business_context] = lambda: context
    app.dependency_overrides[get_follow_up_service] = lambda: followups
    response = TestClient(app).patch(
        "/follow-ups/reminders/reminder-1/read",
        json={"responsible_user_id": "attacker"},
    )

    assert response.status_code == 200
    assert response.json()["is_read"] is True
    marked = followups.mark_reminder_read("reminder-1", context=context)
    assert marked.is_read is True
    own_reminders = followups.list_reminders(
        responsible_user_id="employee-1",
        unread_only=False,
    )
    assert own_reminders.reminders[0].is_read is True
    assert followups.list_reminders(
        responsible_user_id="employee-1",
        unread_only=True,
    ).total == 0
    assert followups.list_reminders(
        responsible_user_id="another-user",
    ).total == 0
    assert repository.get_escalation(escalation.id).status == EscalationStatus.ACTIVE
    assert repository.get_escalation(escalation.id).acknowledged_at is None

    other_user = TrustedBusinessContext(
        user_id="another-user",
        organization_id="org-1",
        membership_id="membership-2",
        role="employee",
        team_ids=frozenset(),
    )
    with pytest.raises(FollowUpAuthorizationError):
        followups.mark_reminder_read("reminder-1", context=other_user)
    with pytest.raises(ValidationError):
        FollowUpApproveRequest.model_validate(
            {"organization_id": "org-attacker", "role": "admin"}
        )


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
            last_outbound_at=now,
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
            last_outbound_at=now,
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


def test_escalation_role_selection_requires_trusted_recipient_resolution():
    _, _, followups, _ = build_harness()
    with pytest.raises(FollowUpAuthorizationError, match="trusted organization recipient resolver"):
        followups.create_escalation(EscalationCreate(
            reason=EscalationReason.OVERDUE_FOLLOW_UP,
            project_id="proj-001",
            recipient_role="team_manager",
            idempotency_key="manager-role-requires-trusted-resolver",
        ))
