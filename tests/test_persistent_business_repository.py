from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.persistent_business_repository import PersistentBusinessRepository
from backend.src.business_ops.persistent_runtime import build_persistent_business_operations
from backend.src.business_ops.models import (
    CommunicationChannel, DeliveryStatus, InternalReminderRecord,
    MessageDirection, MessageKind, MessageRecord, ProposalMilestone, ProposalRecord, ReminderType,
)


ORG = "org-a"
ACTOR = "actor-a"
NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)


def context(role="admin"):
    return TrustedBusinessContext(user_id=ACTOR, organization_id=ORG,
        membership_id="membership-a", role=role,
        team_ids=frozenset({"team-a"}) if role == "team_manager" else frozenset(),
        member_team_ids=frozenset(), organization_team_ids=frozenset({"team-a"}))


class Query:
    def __init__(self, client, table):
        self.client, self.table, self.filters = client, table, []
        self.update_values = None
        self.start = self.end = None
    def select(self, *_args, **_kwargs): return self
    def update(self, values): self.update_values = values; return self
    def eq(self, key, value): self.filters.append((key, value)); return self
    def order(self, *_args, **_kwargs): return self
    def limit(self, *_args): return self
    def range(self, start, end): self.start, self.end = start, end; return self
    def execute(self):
        self.client.queries.append((self.table, tuple(self.filters)))
        rows = [r.copy() for r in self.client.rows.get(self.table, [])
                if self.client.ignore_filters or all(r.get(k) == v for k, v in self.filters)]
        if self.update_values is not None:
            for stored in self.client.rows.get(self.table, []):
                if self.client.ignore_filters or all(stored.get(k) == v for k, v in self.filters):
                    stored.update(self.update_values)
            rows = [r.copy() for r in self.client.rows.get(self.table, [])
                    if self.client.ignore_filters or all(r.get(k) == v for k, v in self.filters)]
        if self.start is not None: rows = rows[self.start:self.end + 1]
        return SimpleNamespace(data=rows, count=len(rows), error=None)


class RPC:
    def __init__(self, client, name, params): self.client, self.name, self.params = client, name, params
    def execute(self):
        self.client.calls.append((self.name, self.params))
        return SimpleNamespace(data=self.client.rpc_results[self.name], error=None)


class Client:
    def __init__(self): self.rows, self.queries, self.calls, self.rpc_results = {}, [], [], {}; self.ignore_filters = False
    def table(self, name): return Query(self, name)
    def rpc(self, name, params): return RPC(self, name, params)


def test_persistent_conversation_and_message_calls_bind_tenant_and_actor():
    client = Client()
    client.rpc_results["open_business_conversation"] = [{
        "id": "conversation-a", "organization_id": ORG, "opportunity_id": "opp-a",
        "contact_id": "contact-a", "owner_user_id": ACTOR, "channel": "email",
        "status": "open", "data": {}, "created_at": NOW, "updated_at": NOW,
    }]
    client.rpc_results["append_business_message"] = [{
        "id": "message-a", "organization_id": ORG, "conversation_id": "conversation-a",
        "actor_id": ACTOR, "direction": "outbound", "kind": "manual_log",
        "delivery_status": "dry_run_sent", "idempotency_key": "message-key", "body": "hello",
        "provider_message_id": None, "data": {"opportunity_id": "opp-a", "contact_id": "contact-a",
            "channel": "email", "body": "hello", "message_kind": "manual_log",
            "context": {"revision_of_message_id": "prior-draft", "revision_number": "1"}}, "created_at": NOW,
    }]
    repo = PersistentBusinessRepository(client=client, context=context())
    conversation = repo.create_conversation(SimpleNamespace(project_id="opp-a", contact_id="contact-a",
        channel=SimpleNamespace(value="email")))
    assert conversation.id == "conversation-a"
    call, params = client.calls[0]
    assert call == "open_business_conversation"
    assert params["p_organization_id"] == ORG and params["p_actor_id"] == ACTOR
    stored = repo.create_message(MessageRecord(id="message-a", conversation_id="conversation-a",
        project_id="opp-a", contact_id="contact-a", direction=MessageDirection.OUTBOUND,
        message_kind=MessageKind.MANUAL_LOG, channel=CommunicationChannel.EMAIL, body="hello",
        context={"revision_of_message_id": "prior-draft", "revision_number": "1"},
        sender_user_id="forged-actor", delivery_status=DeliveryStatus.DRY_RUN_SENT,
        idempotency_key="message-key", created_at=NOW))
    assert stored.id == "message-a"
    assert stored.context["revision_of_message_id"] == "prior-draft"
    call, params = client.calls[1]
    assert call == "append_business_message"
    assert params["p_actor_id"] == ACTOR
    assert params["p_data"]["opportunity_id"] == "opp-a"
    assert params["p_data"]["contact_id"] == "contact-a"
    assert params["p_data"]["context"] == {
        "revision_of_message_id": "prior-draft", "revision_number": "1",
    }


def test_persistent_conversation_projection_update_is_tenant_and_owner_bound():
    client = Client()
    client.rows["business_conversations"] = [{
        "id": "conversation-a", "organization_id": ORG, "opportunity_id": "opp-a",
        "contact_id": "contact-a", "owner_user_id": ACTOR, "channel": "email",
        "status": "open", "data": {}, "created_at": NOW, "updated_at": NOW,
    }]
    client.rpc_results["transition_business_conversation"] = [{
        **client.rows["business_conversations"][0],
        "data": {"initial_outreach_sent": True},
        "status": "awaiting_reply",
    }]
    repo = PersistentBusinessRepository(client=client, context=context("employee"))
    from backend.src.business_ops.models import ConversationRecord, ConversationStatus
    updated = repo.update_conversation(ConversationRecord(
        id="conversation-a", project_id="opp-a", contact_id="contact-a", owner_user_id=ACTOR,
        channel=CommunicationChannel.EMAIL, status=ConversationStatus.AWAITING_REPLY,
        initial_outreach_sent=True, created_at=NOW, updated_at=NOW,
    ))
    assert updated.id == "conversation-a"
    call, params = client.calls[-1]
    assert call == "transition_business_conversation"
    assert params["p_organization_id"] == ORG
    assert params["p_actor_id"] == ACTOR
    assert params["p_target_status"] == "awaiting_reply"
    assert params["p_initial_outreach_sent"] is True
    assert ("organization_id", ORG) in client.queries[-1][1]


def test_persistent_conversation_projection_rejects_foreign_owner():
    client = Client()
    client.rows["business_conversations"] = [{
        "id": "conversation-a", "organization_id": ORG, "opportunity_id": "opp-a",
        "contact_id": "contact-a", "owner_user_id": "employee-b", "channel": "email",
        "status": "open", "data": {}, "created_at": NOW, "updated_at": NOW,
    }]
    repo = PersistentBusinessRepository(client=client, context=context("employee"))
    with pytest.raises(Exception, match="owner or an administrator"):
        repo.update_conversation(repo.get_conversation("conversation-a"))


def test_follow_up_list_is_tenant_scoped_and_decodes_candidate_statuses():
    client = Client()
    client.rows["business_follow_ups"] = [{"id": "f1", "organization_id": ORG,
        "opportunity_id": "opp-a", "contact_id": "contact-a", "conversation_id": "c1",
        "status": "approved", "due_at": NOW, "idempotency_key": "f-key", "data": {"stage": 2},
        "created_at": NOW, "updated_at": NOW}]
    repo = PersistentBusinessRepository(client=client, context=context("employee"))
    rows, count = repo.list_follow_ups(project_id="opp-a", limit=5)
    assert count == 1 and rows[0].status.value == "due" and rows[0].stage == 2
    assert ("organization_id", ORG) in client.queries[0][1]


def test_persistent_reminder_creation_uses_tenant_bound_audited_rpc():
    client = Client()
    client.rpc_results["create_business_reminder"] = [{
        "id": "reminder-a", "organization_id": ORG, "opportunity_id": "opp-a",
        "recipient_user_id": ACTOR, "created_by": ACTOR,
        "reminder_type": "opportunity_attention", "status": "pending",
        "data": {"title": "Synthetic reminder", "message": "Test only"},
        "created_at": NOW,
    }]
    repo = PersistentBusinessRepository(client=client, context=context("employee"))
    reminder = repo.create_reminder(InternalReminderRecord(
        id="reminder-a", reminder_type=ReminderType.OPPORTUNITY_ATTENTION,
        title="Synthetic reminder", message="Test only", project_id="opp-a",
        responsible_user_id=ACTOR, created_at=NOW,
    ))
    call, params = client.calls[-1]
    assert call == "create_business_reminder"
    assert params["p_organization_id"] == ORG
    assert params["p_actor_id"] == ACTOR
    assert params["p_recipient_id"] == ACTOR
    assert reminder.id == "reminder-a" and reminder.title == "Synthetic reminder"


def test_proposal_version_decoder_normalizes_optional_null_snapshot_fields():
    decoded = PersistentBusinessRepository._version({
        "id": "version-a", "proposal_id": "proposal-a", "version": 2,
        "snapshot": {"title": "Synthetic proposal", "description": None,
                     "scope": "", "exclusions": None},
        "created_by": ACTOR, "created_at": NOW,
    })
    assert decoded.snapshot == {
        "title": "Synthetic proposal", "description": "", "scope": "", "exclusions": ""
    }


def test_persistent_proposal_version_returns_snapshot_committed_by_atomic_rpc():
    client = Client()
    client.rows["business_proposal_versions"] = [{
        "id": "version-a", "organization_id": ORG, "proposal_id": "proposal-a",
        "version": 2, "snapshot": {"title": "Synthetic", "description": None},
        "created_by": ACTOR, "created_at": NOW,
    }]
    repo = PersistentBusinessRepository(client=client, context=context("employee"))
    from backend.src.business_ops.models import ProposalVersionRecord
    stored = repo.add_proposal_version(ProposalVersionRecord(
        id="version-a", proposal_id="proposal-a", version=2,
        snapshot={"title": "Synthetic", "description": "", "currency": "USD"},
        created_by=ACTOR, created_at=NOW,
    ))
    assert stored.id == "version-a"
    assert stored.snapshot == {"title": "Synthetic", "description": ""}


def test_follow_up_list_loads_persisted_history_in_order():
    client = Client()
    client.rows["business_follow_ups"] = [{"id": "f1", "organization_id": ORG,
        "opportunity_id": "opp-a", "contact_id": "contact-a", "conversation_id": "c1",
        "status": "pending", "due_at": NOW, "idempotency_key": "f-key",
        "data": {"lifecycle_status": "pending", "stage": 1}, "created_at": NOW, "updated_at": NOW}]
    client.rows["business_follow_up_history"] = [{"id": "h1", "organization_id": ORG,
        "follow_up_id": "f1", "action": "created", "actor_id": ACTOR,
        "after_state": {"reason": "synthetic"}, "created_at": NOW}]
    repo = PersistentBusinessRepository(client=client, context=context("employee"))
    rows, total = repo.list_follow_ups(project_id="opp-a")
    assert total == 1 and rows[0].history[0].action.value == "created"
    assert rows[0].history[0].actor_user_id == ACTOR
    assert all(("organization_id", ORG) in filters for _, filters in client.queries)


@pytest.mark.parametrize("operation", ["list_reminders", "list_escalations"])
def test_team_manager_cannot_read_unscoped_persistent_reminder_or_escalation(operation):
    repo = PersistentBusinessRepository(client=Client(), context=context("team_manager"))
    with pytest.raises(PermissionError, match="scope is unavailable"):
        getattr(repo, operation)()


def test_cross_tenant_rows_are_rejected_even_when_client_ignores_filters():
    client = Client(); client.ignore_filters = True
    client.rows["business_conversations"] = [{"organization_id": "org-b", "id": "c1"}]
    repo = PersistentBusinessRepository(client=client, context=context())
    with pytest.raises(RuntimeError, match="outside the trusted organization"):
        repo.get_conversation("c1")


def test_deal_creation_uses_scoped_rpc_and_persists_safe_business_fields():
    client = Client()
    client.rpc_results["create_business_deal_details"] = [{"id": "deal-a",
        "organization_id": ORG, "opportunity_id": "opp-a", "contact_id": "contact-a",
        "owner_user_id": ACTOR, "stage": "NEW", "status": "open",
        "idempotency_key": "deal-key", "data": {"title": "Synthetic deal"},
        "created_at": NOW, "updated_at": NOW}]
    repo = PersistentBusinessRepository(client=client, context=context())
    from backend.src.business_ops.models import DealRecord
    result = repo.create_deal(DealRecord(id="deal-a", project_id="opp-a", contact_id="contact-a",
        title="Synthetic deal", owner_user_id=ACTOR, idempotency_key="deal-key",
        created_by="forged-actor", created_at=NOW, updated_at=NOW))
    assert result.title == "Synthetic deal"
    name, args = client.calls[0]
    assert name == "create_business_deal_details"
    assert args["p_organization_id"] == ORG and args["p_actor_id"] == ACTOR
    assert args["p_data"]["created_by"] == ACTOR
    assert args["p_data"]["title"] == "Synthetic deal"


def test_deal_ownership_history_includes_atomic_reassignments_and_reason():
    client = Client()
    client.rows["business_deal_history"] = [{
        "id": "history-a", "organization_id": ORG, "deal_id": "deal-a",
        "actor_id": ACTOR, "action": "owner_reassigned",
        "before_state": {"owner_user_id": "employee-a"},
        "after_state": {"owner_user_id": "employee-b", "_reason": "Capacity balancing"},
        "created_at": NOW,
    }]
    repo = PersistentBusinessRepository(client=client, context=context())
    history = repo.list_deal_ownership_history("deal-a")
    assert len(history) == 1
    assert history[0].from_owner_user_id == "employee-a"
    assert history[0].to_owner_user_id == "employee-b"
    assert history[0].changed_by == ACTOR
    assert history[0].reason == "Capacity balancing"
    assert ("organization_id", ORG) in client.queries[0][1]


def test_pricing_replacement_uses_atomic_tenant_rpc_and_stable_payload_key():
    client = Client()
    client.rpc_results["replace_business_pricing_lines"] = []
    client.rows["business_proposals"] = [{"organization_id": ORG, "id": "proposal-a",
        "deal_id": "deal-a", "current_version": 2, "status": "DRAFT", "pricing_status": "NOT_SUBMITTED",
        "currency": "USD", "created_at": NOW, "updated_at": NOW, "data": {"title": "T"}}]
    client.rows["business_deals"] = [{"organization_id": ORG, "id": "deal-a", "opportunity_id": "opp-a",
        "contact_id": "contact-a", "owner_user_id": ACTOR, "stage": "NEW", "status": "open",
        "created_at": NOW, "updated_at": NOW, "data": {"title": "D"}}]
    repo = PersistentBusinessRepository(client=client, context=context())
    from decimal import Decimal
    from backend.src.business_ops.models import PricingLineItemRecord
    repo.replace_pricing_lines("proposal-a", 2, [PricingLineItemRecord(
        id="line-a", proposal_id="proposal-a", version=2, item_name="Work", quantity=Decimal("1"),
        unit="hour", unit_price=Decimal("25"), discount_percent=Decimal("0"), tax_rate=Decimal("0"),
        subtotal=Decimal("25"), discount_amount=Decimal("0"), taxable_amount=Decimal("25"),
        tax_amount=Decimal("0"), final_line_total=Decimal("25"))])
    name, args = client.calls[0]
    assert name == "replace_business_pricing_lines"
    assert args["p_organization_id"] == ORG and args["p_actor_id"] == ACTOR
    assert args["p_version"] == 2 and args["p_currency"] == "USD"
    assert args["p_lines"][0]["item_name"] == "Work"
    assert args["p_idempotency_key"].startswith("pricing:")


def test_proposal_review_transition_uses_trusted_actor_and_agent_idempotency_key():
    client = Client()
    client.rpc_results["transition_business_proposal"] = [{
        "organization_id": ORG, "id": "proposal-a", "deal_id": "deal-a",
        "created_by": "employee-author", "current_version": 1,
        "status": "APPROVED", "pricing_status": "NOT_SUBMITTED", "currency": "USD",
        "created_at": NOW, "updated_at": NOW, "data": {"title": "Synthetic proposal"},
    }]
    client.rows["business_deals"] = [{"organization_id": ORG, "id": "deal-a",
        "opportunity_id": "opportunity-a", "contact_id": "contact-a", "owner_user_id": ACTOR,
        "stage": "PROPOSAL_IN_PROGRESS", "status": "open", "created_at": NOW,
        "updated_at": NOW, "data": {"title": "Synthetic deal"}}]
    repo = PersistentBusinessRepository(client=client, context=context())
    proposal = repo.transition_proposal_atomic(
        "proposal-a", "approve", "Reviewed synthetic scope", "agent-proposal-approval-1"
    )
    assert proposal.status.value == "APPROVED"
    name, args = client.calls[0]
    assert name == "transition_business_proposal"
    assert args == {
        "p_organization_id": ORG, "p_actor_id": ACTOR, "p_proposal_id": "proposal-a",
        "p_action": "approve", "p_reason": "Reviewed synthetic scope",
        "p_idempotency_key": "agent-proposal-approval-1",
    }


def test_proposal_ready_transition_uses_atomic_review_rpc_and_agent_idempotency_key():
    client = Client()
    client.rpc_results["transition_business_proposal"] = [{
        "organization_id": ORG, "id": "proposal-a", "deal_id": "deal-a",
        "created_by": "employee-author", "current_version": 2,
        "status": "READY_FOR_CLIENT", "pricing_status": "APPROVED", "currency": "USD",
        "created_at": NOW, "updated_at": NOW, "data": {"title": "Synthetic proposal"},
    }]
    client.rows["business_deals"] = [{"organization_id": ORG, "id": "deal-a",
        "opportunity_id": "opportunity-a", "contact_id": "contact-a", "owner_user_id": ACTOR,
        "stage": "PROPOSAL_IN_PROGRESS", "status": "open", "created_at": NOW,
        "updated_at": NOW, "data": {"title": "Synthetic deal"}}]
    repo = PersistentBusinessRepository(client=client, context=context())
    proposal = repo.transition_proposal_atomic(
        "proposal-a", "ready", "Approved for permitted sharing", "agent-proposal-ready-1"
    )
    assert proposal.status.value == "READY_FOR_CLIENT"
    name, args = client.calls[0]
    assert name == "transition_business_proposal"
    assert args["p_action"] == "ready"
    assert args["p_idempotency_key"] == "agent-proposal-ready-1"


def test_proposal_objectives_and_milestones_round_trip_through_existing_jsonb_contract():
    client = Client()
    client.rows["business_deals"] = [{"organization_id": ORG, "id": "deal-a",
        "opportunity_id": "opportunity-a", "contact_id": "contact-a", "owner_user_id": ACTOR,
        "stage": "PROPOSAL_IN_PROGRESS", "status": "open", "created_at": NOW,
        "updated_at": NOW, "data": {"title": "Synthetic deal"}}]
    client.rpc_results["create_business_proposal"] = [{
        "organization_id": ORG, "id": "proposal-a", "deal_id": "deal-a", "created_by": ACTOR,
        "current_version": 1, "status": "DRAFT", "pricing_status": "NOT_SUBMITTED", "currency": "USD",
        "created_at": NOW, "updated_at": NOW,
        "data": {"title": "Synthetic proposal", "objectives": "Reduce manual library checkout work",
                 "milestones": [{"title": "Catalog workflow", "deliverable": "Approved workflow design",
                                 "target_date": "2027-01-15"}]},
    }]
    repo = PersistentBusinessRepository(client=client, context=context())
    proposal = ProposalRecord(id="proposal-a", deal_id="deal-a", contact_id="contact-a",
        project_id="opportunity-a", title="Synthetic proposal", objectives="Reduce manual library checkout work",
        milestones=[ProposalMilestone(title="Catalog workflow", deliverable="Approved workflow design",
                                      target_date="2027-01-15")],
        created_at=NOW, updated_at=NOW)
    restored = repo.create_proposal(proposal)
    assert restored.objectives == proposal.objectives
    assert restored.milestones == proposal.milestones
    _, args = client.calls[0]
    assert args["p_snapshot"]["objectives"] == proposal.objectives
    assert args["p_snapshot"]["milestones"][0]["title"] == "Catalog workflow"


def test_runtime_constructs_six_services_on_same_persistent_repository():
    client = Client()
    class Scoped:
        def __init__(self): self.context = context()
    class Registry:
        def get(self, _key): return None
    class Resolver:
        bound_organization_id = ORG
    class Dispatcher:
        bound_organization_id = ORG
    class Capability:
        bound_organization_id = ORG
    resolver, dispatcher = Resolver(), Dispatcher()
    runtime = build_persistent_business_operations(client=client, context=context(),
        team_provider=Scoped(), opportunity_provider=Scoped(), knowledge_provider=Scoped(),
        platform_capability_provider=__import__("backend.src.business_ops.providers", fromlist=["PlatformRegistryCapabilityProvider"]).PlatformRegistryCapabilityProvider(Registry()),
        recipient_resolver=resolver, notification_dispatcher=dispatcher,
        pricing_capability_resolver=Capability())
    assert set(runtime.services) == {"assignment", "communication", "follow_up", "template", "deal", "proposal"}
    repo = runtime.service("communication").repository
    assert repo.is_persistent and repo.organization_id == ORG
    assert runtime.service("follow_up").repository is repo
    assert runtime.service("proposal").repository is repo
