"""Batch D agent-handler checks using isolated, tenant-bound service doubles."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.agent.domain_actions import AgentDomainActions
from src.agent.policy import AgentActionPolicy
from src.agent.registry import (AssignmentBatchInput, AssignmentInput, DraftEditInput,
    FollowUpInput, FollowUpUpdateInput, OutreachDraftInput, build_agent_action_registry)
from src.agent.runtime import AgentActionExecutor
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.models import CommunicationChannel, DeliveryStatus, FollowUpMode, FollowUpStatus


ORG = "10000000-0000-0000-0000-000000000001"
ADMIN = "20000000-0000-0000-0000-000000000002"
OPPORTUNITY = "30000000-0000-0000-0000-000000000003"
EMPLOYEE = "40000000-0000-0000-0000-000000000004"
CONVERSATION = "50000000-0000-0000-0000-000000000005"


def trusted(role="admin", user=ADMIN):
    return TrustedBusinessContext(
        user_id=user, organization_id=ORG, membership_id=f"membership-{user}",
        role=role, team_ids=frozenset(), organization_team_ids=frozenset(),
    )


class AssignmentStatus(str, Enum):
    ACTIVE = "active"


class AssignmentMode(str, Enum):
    MANUAL = "manual"


class AssignmentDouble:
    def __init__(self, context):
        self.context = context
        self.bound_organization_id = context.organization_id
        self.repository = SimpleNamespace(get_current_assignment=lambda _opportunity: None)
        self.calls = []

    def manual_assign(self, opportunity, employee, *, actor_user_id, reason):
        self.calls.append((opportunity, employee, actor_user_id, reason))
        return SimpleNamespace(
            id="assignment-0000001", project_id=opportunity, assigned_to=employee,
            assigned_to_name="Synthetic Employee", assigned_by=actor_user_id,
            collaborator_ids=[], status=AssignmentStatus.ACTIVE,
            assignment_mode=AssignmentMode.MANUAL, reason=reason,
        )

    def auto_assign(self, opportunity, *, actor_user_id, reason):
        self.calls.append((opportunity, None, actor_user_id, reason))
        return SimpleNamespace(
            id="assignment-0000002", project_id=opportunity, assigned_to=EMPLOYEE,
            assigned_to_name="Synthetic Employee", assigned_by=actor_user_id,
            collaborator_ids=[], status=AssignmentStatus.ACTIVE,
            assignment_mode=SimpleNamespace(value="round_robin"), reason=reason,
        )


def test_assignment_requires_coordinator_approval_and_uses_verified_actor():
    context = trusted()
    assignments = AssignmentDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(), assignment_service=assignments)
    registry = build_agent_action_registry(None, domain_actions=actions)
    executor = AgentActionExecutor(registry, AgentActionPolicy(registry))
    arguments = AssignmentInput(opportunity_reference=OPPORTUNITY, employee_reference=EMPLOYEE)

    blocked = executor.execute(action_id="assignments.create", arguments=arguments,
        context=context, idempotency_key="agent-assign-01")
    assert blocked.status == "denied"
    assert assignments.calls == []

    # This trusted boundary flag is supplied by the durable coordinator only,
    # after it has validated persisted approver and requester state.
    completed = executor.execute(action_id="assignments.create", arguments=arguments,
        context=context, approved_execution=True, idempotency_key="agent-assign-01")
    assert completed.status == "completed"
    assert assignments.calls == [(OPPORTUNITY, EMPLOYEE, ADMIN, "Approved assistant assignment request.")]
    assert completed.output["items"][0]["details"]["assigned_to"] == EMPLOYEE


def test_assignment_uses_existing_round_robin_for_available_employee_request():
    context = trusted()
    assignments = AssignmentDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(), assignment_service=assignments)
    result = actions.assign_opportunity(context, AssignmentInput(opportunity_reference=OPPORTUNITY),
        idempotency_key="agent-round-robin-01")
    assert assignments.calls == [(OPPORTUNITY, None, ADMIN, "Approved round-robin assignment request.")]
    assert result["items"][0]["details"]["assignment_mode"] == "round_robin"


def test_bounded_assignment_batch_uses_only_qualified_unassigned_rows():
    context = trusted()
    assignments = AssignmentDouble(context)
    opportunities = SimpleNamespace(get_association=lambda _reference: {
        "id": "assoc-0000001", "organization_id": ORG, "eligibility_status": "eligible",
        "qualifying_status": "approved", "workflow_status": "open", "title": "Synthetic qualified lead",
    })
    actions = AgentDomainActions(context=context, opportunity_repository=opportunities, assignment_service=assignments)
    result = actions.auto_assign_qualified(context, AssignmentBatchInput(
        association_references=("assoc-0000001",)), idempotency_key="agent-assignment-batch")
    assert len(assignments.calls) == 1
    assert assignments.calls[0][0] == "assoc-0000001"
    assert result["items"][0]["details"]["assignment_mode"] == "round_robin"
    assert "Assigned 1 approved opportunity" in result["message"]


class CommunicationDouble:
    def __init__(self, context, *, opted_out=False):
        self.context = context
        self.bound_organization_id = context.organization_id
        self.contact = SimpleNamespace(id="contact-0000001", name="Synthetic Contact", opted_out=opted_out)
        self.request = None
        self.dispatch_calls = 0

    def list_contacts(self, *, project_id, limit):
        assert project_id == OPPORTUNITY and limit == 50
        return SimpleNamespace(contacts=[self.contact])

    def trigger_outreach(self, opportunity, request, *, actor_user_id):
        assert opportunity == OPPORTUNITY and actor_user_id == self.context.user_id
        self.request = request
        if not request.draft_only:
            self.dispatch_calls += 1
        message = SimpleNamespace(
            id="draft-0000001", delivery_status=DeliveryStatus.MANUAL_PENDING,
            sent_at=None, subject=request.subject, body=request.body,
            requires_manual_action=True, manual_action_reason="human_review",
            template_version=None,
        )
        return SimpleNamespace(conversation=SimpleNamespace(id=CONVERSATION), message=message)


def test_outreach_action_persists_only_manual_review_draft():
    context = trusted()
    communications = CommunicationDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(),
                                 communication_service=communications)

    result = actions.prepare_outreach(context, OutreachDraftInput(
        opportunity_reference=OPPORTUNITY, purpose="Introduce the approved service fit",
        body="A synthetic draft for human review.",
    ), idempotency_key="agent-draft-01")

    assert result["available"] is True
    assert communications.request.channel == CommunicationChannel.EMAIL
    assert communications.request.draft_only is True
    assert communications.request.mark_manual_sent is False
    assert communications.request.body == "A synthetic draft for human review."
    assert communications.dispatch_calls == 0
    assert result["items"][0]["details"]["sent"] is False


def test_outreach_action_respects_opt_out_without_creating_a_draft():
    context = trusted()
    communications = CommunicationDouble(context, opted_out=True)
    actions = AgentDomainActions(context=context, opportunity_repository=object(),
                                 communication_service=communications)
    result = actions.prepare_outreach(context, OutreachDraftInput(
        opportunity_reference=OPPORTUNITY, purpose="Introduction", body="Draft text",
    ), idempotency_key="agent-draft-optout")
    assert result["available"] is False
    assert "opted out" in result["message"]
    assert communications.request is None


class FollowUpDouble:
    def __init__(self, context, *, confirmed=True, stop_reason=None, enabled=True):
        self.context = context
        self.bound_organization_id = context.organization_id
        self.confirmed = confirmed
        self.stop_reason = stop_reason
        self.created = []
        self.enabled = enabled
        status = "awaiting_reply" if confirmed else "open"
        self.communication_service = SimpleNamespace(
            get_conversation_detail=lambda _conversation: SimpleNamespace(conversation=SimpleNamespace(
                id=CONVERSATION, project_id=OPPORTUNITY, contact_id="contact-0000001",
                channel=CommunicationChannel.MANUAL, initial_outreach_sent=confirmed,
                last_outbound_at=datetime.now(timezone.utc) if confirmed else None,
                status=SimpleNamespace(value=status),
            ))
        )

    def _stop_reason(self, _project, _contact):
        return self.stop_reason

    def get_config(self, _project):
        return SimpleNamespace(enabled=self.enabled, interval_hours=[72], max_retries=2)

    def create_follow_up(self, payload, *, actor_user_id):
        self.created.append((payload, actor_user_id))
        return SimpleNamespace(
            id="follow-up-000001", stage=payload.stage, status=FollowUpStatus.PENDING,
            due_at=payload.due_at, mode=payload.mode, channel=payload.channel,
            max_retries=payload.max_retries, conversation_id=CONVERSATION,
            body=payload.body, template_id=payload.template_id,
        )

    def resolve_reminder(self, reminder_reference, *, context, resolution, idempotency_key):
        assert context == self.context
        self.reminder_resolution = (reminder_reference, resolution, idempotency_key)
        return SimpleNamespace(id=reminder_reference, title="Synthetic reminder", project_id=OPPORTUNITY,
            is_read=True, is_resolved=True, resolution=resolution)


@pytest.mark.parametrize(
    ("confirmed", "stop_reason", "expected_count"),
    [(True, None, 1), (False, None, 0), (True, "The contact opted out.", 0)],
)
def test_follow_up_action_requires_confirmed_outbound_and_no_stop_reason(confirmed, stop_reason, expected_count):
    context = trusted()
    follow_ups = FollowUpDouble(context, confirmed=confirmed, stop_reason=stop_reason)
    actions = AgentDomainActions(context=context, opportunity_repository=object(),
                                 communication_service=follow_ups.communication_service,
                                 follow_up_service=follow_ups)
    result = actions.schedule_follow_up(context, FollowUpInput(
        conversation_reference=CONVERSATION,
    ), idempotency_key="agent-follow-up-01")

    assert len(follow_ups.created) == expected_count
    if expected_count:
        payload, actor = follow_ups.created[0]
        assert actor == ADMIN
        assert payload.mode == FollowUpMode.MANUAL
        assert payload.max_retries == 2
        assert payload.interval_hours == 72
        assert result["items"][0]["details"]["sent"] is False
        assert "No message was sent" in result["message"]
    else:
        assert result["available"] is False


def test_follow_up_action_cannot_override_saved_interval_or_disabled_policy():
    context = trusted()
    service = FollowUpDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(),
        communication_service=service.communication_service, follow_up_service=service)
    with pytest.raises(ValueError, match="saved organization follow-up policy"):
        actions.schedule_follow_up(context, FollowUpInput(conversation_reference=CONVERSATION, interval_hours=24),
            idempotency_key="agent-follow-up-conflict")

    disabled = FollowUpDouble(context, enabled=False)
    actions = AgentDomainActions(context=context, opportunity_repository=object(),
        communication_service=disabled.communication_service, follow_up_service=disabled)
    result = actions.schedule_follow_up(context, FollowUpInput(conversation_reference=CONVERSATION),
        idempotency_key="agent-follow-up-disabled")
    assert result["available"] is False
    assert disabled.created == []


def test_follow_up_update_delegates_to_saved_policy_service_and_keeps_manual_mode():
    context = trusted()
    row = SimpleNamespace(id="follow-up-000001", template_id=None)
    class UpdateService:
        def __init__(self):
            self.context = context
            self.bound_organization_id = context.organization_id
            self.repository = SimpleNamespace(get_follow_up=lambda _reference: row)
        def update_follow_up_task(self, follow_up_id, **kwargs):
            self.request = (follow_up_id, kwargs)
            return SimpleNamespace(id=follow_up_id, stage=2, status=FollowUpStatus.PENDING,
                due_at=datetime.now(timezone.utc)+timedelta(hours=120), max_retries=2,
                project_id=OPPORTUNITY, body=kwargs.get("body"), template_id=None)
    service = UpdateService()
    actions = AgentDomainActions(context=context, opportunity_repository=object(), follow_up_service=service)
    result = actions.update_follow_up(context, FollowUpUpdateInput(
        follow_up_reference=row.id, stage=2, body="Revised synthetic reminder copy."),
        idempotency_key="follow-up-edit-01")
    follow_up_id, request = service.request
    assert follow_up_id == row.id
    assert request["stage"] == 2 and request["body"] == "Revised synthetic reminder copy."
    assert request["changed_fields"] == frozenset({"stage", "body"})
    assert result["items"][0]["details"]["sent"] is False
    assert "manual-review" in result["message"]


class DraftEditCommunicationDouble:
    def __init__(self, context):
        from src.business_ops.models import DeliveryStatus, MessageDirection, MessageKind
        self.context = context
        self.bound_organization_id = context.organization_id
        self.message = SimpleNamespace(id="draft-0000001", direction=MessageDirection.OUTBOUND,
            delivery_status=DeliveryStatus.MANUAL_PENDING, sent_at=None, external_message_id=None,
            message_kind=MessageKind.INTRODUCTION, context={"purpose": "original"}, subject="Before",
            body="Old text", requires_manual_action=True, manual_action_reason="human_review",
            created_at=datetime.now(timezone.utc))
        self.request = None

    def get_conversation_detail(self, conversation_id):
        assert conversation_id == CONVERSATION
        return SimpleNamespace(conversation=SimpleNamespace(id=CONVERSATION), messages=[self.message])

    def send_conversation_message(self, conversation_id, request, *, actor_user_id):
        from src.business_ops.models import DeliveryStatus
        assert conversation_id == CONVERSATION and actor_user_id == self.context.user_id
        self.request = request
        return SimpleNamespace(message=SimpleNamespace(
            id="draft-0000002", delivery_status=DeliveryStatus.MANUAL_PENDING, sent_at=None,
            subject=request.subject, body=request.body, template_version=None,
            context=request.context,
        ))


def test_edit_draft_creates_a_persisted_manual_revision_without_mutating_original():
    context = trusted()
    communications = DraftEditCommunicationDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(),
        communication_service=communications)
    result = actions.edit_draft(context, DraftEditInput(
        conversation_reference=CONVERSATION, message_reference="draft-0000001",
        body="Revised synthetic copy.", subject="Updated subject",
    ), idempotency_key="draft-revision-01")
    assert communications.request.channel == CommunicationChannel.MANUAL
    assert communications.request.mark_manual_sent is False
    assert communications.request.context["revision_of_message_id"] == "draft-0000001"
    assert result["items"][0]["details"]["sent"] is False
    assert "previous draft remains in history" in result["message"].casefold()


def test_reminder_resolution_uses_trusted_actor_and_persisted_resolution_note():
    from src.agent.registry import ReminderResolutionInput

    context = trusted()
    service = FollowUpDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(), follow_up_service=service)
    result = actions.resolve_reminder(context, ReminderResolutionInput(
        reminder_reference="reminder-0000001", resolution="The task was completed.",
    ), idempotency_key="reminder-resolution-01")
    assert service.reminder_resolution == (
        "reminder-0000001", "The task was completed.", "reminder-resolution-01",
    )
    assert result["items"][0]["status"] == "resolved"
    assert result["items"][0]["details"]["is_resolved"] is True


def test_reminder_resolution_remains_feature_gated_until_candidate_schema_is_installed():
    from src.agent.models import PolicyStatus
    from src.agent.registry import ReminderResolutionInput

    context = trusted()
    service = FollowUpDouble(context)
    actions = AgentDomainActions(context=context, opportunity_repository=object(), follow_up_service=service)
    registry = build_agent_action_registry(None, domain_actions=actions)
    policy = AgentActionPolicy(registry, feature_gates={"BUSINESS_REMINDER_RESOLUTION_ENABLED": False})
    decision = policy.evaluate(action_id="reminders.resolve", context=context,
        arguments=ReminderResolutionInput(reminder_reference="reminder-0000001", resolution="Done"),
        confirmed=True)
    assert decision.status == PolicyStatus.FEATURE_DISABLED
    assert not hasattr(service, "reminder_resolution")
