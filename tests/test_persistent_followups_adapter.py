from types import SimpleNamespace

import pytest

from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.persistent_followups import (
    PersistentFollowUpError,
    PersistentFollowUpRPCAdapter,
)


ORG = "org-verified"
ACTOR = "actor-verified"


def context(role="employee", organization_id=ORG):
    return TrustedBusinessContext(
        user_id=ACTOR,
        organization_id=organization_id,
        membership_id="membership-verified",
        role=role,
        team_ids=frozenset({"managed-team"}) if role == "team_manager" else frozenset(),
    )


class FakeRPC:
    def __init__(self, client, name, params):
        self.client = client
        self.name = name
        self.params = params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        if self.client.error:
            return SimpleNamespace(data=None, error=self.client.error)
        return SimpleNamespace(data={"id": "stored", "organization_id": ORG}, error=None)


class FakeClient:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def rpc(self, name, params):
        return FakeRPC(self, name, params)


def test_follow_up_create_and_transition_use_only_verified_identity():
    client = FakeClient()
    adapter = PersistentFollowUpRPCAdapter(client=client, bound_organization_id=ORG)
    adapter.create_follow_up(
        context=context(), follow_up_id="f1", opportunity_id="o1", contact_id="c1",
        conversation_id="cv1", confirmed_outbound_message_id="m1", due_at="2030-01-01T00:00:00Z",
        idempotency_key="create-1", data={"stage": 1},
    )
    adapter.transition_follow_up(
        context=context(), follow_up_id="f1", action="cancel", idempotency_key="cancel-1",
        reason="client reply",
    )

    create_name, create_args = client.calls[0]
    assert create_name == "create_business_follow_up"
    assert create_args["p_organization_id"] == ORG
    assert create_args["p_actor_id"] == ACTOR
    assert create_args["p_confirmed_outbound_message_id"] == "m1"
    assert "organization_id" not in create_args
    transition_name, transition_args = client.calls[1]
    assert transition_name == "transition_business_follow_up"
    assert transition_args["p_actor_id"] == ACTOR
    assert transition_args["p_action"] == "cancel"


def test_reminder_ack_and_escalation_operations_use_tenant_bound_rpcs():
    client = FakeClient()
    adapter = PersistentFollowUpRPCAdapter(client=client, bound_organization_id=ORG)
    adapter.create_reminder(
        context=context(), reminder_id="r1", opportunity_id="o1", recipient_id=ACTOR,
        reminder_type="due_follow_up", data={"title": "Reminder"}, idempotency_key="r-create",
    )
    adapter.acknowledge_reminder(context=context(), reminder_id="r1", idempotency_key="r-ack")
    adapter.create_escalation(
        context=context(), escalation_id="e1", opportunity_id="o1", contact_id="c1",
        follow_up_id="f1", recipient_id=ACTOR, data={"severity": "high"}, idempotency_key="e-create",
    )
    adapter.transition_escalation(
        context=context(), escalation_id="e1", action="resolved", resolution="Reviewed",
        idempotency_key="e-resolve",
    )
    assert [name for name, _ in client.calls] == [
        "create_business_reminder", "acknowledge_business_reminder",
        "create_business_escalation", "transition_business_escalation",
    ]
    assert all(args["p_organization_id"] == ORG and args["p_actor_id"] == ACTOR
               for _, args in client.calls)


@pytest.mark.parametrize("role", ["viewer", "team_manager"])
def test_viewer_and_unverified_manager_authority_fail_before_rpc(role):
    client = FakeClient()
    adapter = PersistentFollowUpRPCAdapter(client=client, bound_organization_id=ORG)
    with pytest.raises(PermissionError):
        adapter.acknowledge_reminder(context=context(role=role), reminder_id="r1", idempotency_key="ack")
    assert client.calls == []


def test_mismatched_organization_binding_fails_before_rpc():
    client = FakeClient()
    adapter = PersistentFollowUpRPCAdapter(client=client, bound_organization_id=ORG)
    with pytest.raises(PermissionError):
        adapter.acknowledge_reminder(
            context=context(organization_id="other-org"), reminder_id="r1", idempotency_key="ack"
        )
    assert client.calls == []


def test_database_failure_is_closed_without_echoing_database_error():
    client = FakeClient(error="sensitive query details")
    adapter = PersistentFollowUpRPCAdapter(client=client, bound_organization_id=ORG)
    with pytest.raises(PersistentFollowUpError, match="persistence is unavailable") as exc:
        adapter.acknowledge_reminder(context=context(), reminder_id="r1", idempotency_key="ack")
    assert "sensitive query details" not in str(exc.value)
