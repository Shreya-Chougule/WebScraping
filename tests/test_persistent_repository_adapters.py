from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from src.business_ops.context import TrustedBusinessContext
from src.business_ops.persistent_notifications import ContextBoundSupabaseNotifications
from src.business_ops.persistent_schedule import ContextBoundSupabaseScheduleRepository
from src.business_ops.persistent_runtime import build_scoped_persistence_adapters
from src.chat.models import ChatMessage, Conversation, ConversationDetailResponse, MessageRole
from src.chat.repository import ContextBoundSupabaseChatRepository
from src.platforms.opportunity_repository import TrustedSupabaseOpportunityRepository


class _RpcCall:
    def __init__(self, client, name, params):
        self.client, self.name, self.params = client, name, params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        return SimpleNamespace(data=self.client.responses.get(self.name), error=None)


class _Query:
    def __init__(self, client, table):
        self.client, self.table_name = client, table
        self.filters = []
        self.membership_filters = []

    def select(self, *_args, **_kwargs): return self
    def eq(self, column, value): self.filters.append((column, value)); return self
    def limit(self, _value): return self
    def order(self, *_args, **_kwargs): return self
    def range(self, *_args): return self
    def in_(self, column, values): self.membership_filters.append((column, set(values))); return self
    def is_(self, column, value):
        self.filters.append((column, None if value == "null" else value)); return self

    def execute(self):
        self.client.queries.append((self.table_name, tuple(self.filters)))
        rows = list(self.client.rows.get(self.table_name, []))
        for column, value in self.filters:
            rows = [row for row in rows if row.get(column) == value]
        for column, values in self.membership_filters:
            rows = [row for row in rows if row.get(column) in values]
        return SimpleNamespace(data=rows, error=None, count=None)


class _Client:
    def __init__(self, rows=None, responses=None):
        self.rows = rows or {}
        self.responses = responses or {}
        self.calls, self.queries = [], []

    def rpc(self, name, params): return _RpcCall(self, name, params)
    def table(self, name): return _Query(self, name)


def _context(role="admin"):
    return TrustedBusinessContext(
        user_id="actor-a", organization_id="org-a", membership_id="membership-a",
        role=role, team_ids=frozenset({"team-a"}) if role == "team_manager" else frozenset(),
        member_team_ids=frozenset(), organization_team_ids=frozenset({"team-a"}),
    )


def test_schedule_repository_derives_actor_and_tenant_from_context():
    returned = {"organization_id": "org-a", "enabled": False, "configuration": {}}
    client = _Client(responses={"save_organization_schedule_config": returned})
    repository = ContextBoundSupabaseScheduleRepository(client, _context())
    assert repository.save(timezone_name="Asia/Kolkata", configuration={}, enabled=False,
                           idempotency_key="schedule-1") == returned
    name, params = client.calls[0]
    assert name == "save_organization_schedule_config"
    assert params["p_organization_id"] == "org-a"
    assert params["p_actor_id"] == "actor-a"
    assert "organization_id" not in params and "actor_id" not in params


def test_non_admin_cannot_change_persistent_schedule_configuration():
    client = _Client()
    repository = ContextBoundSupabaseScheduleRepository(client, _context("employee"))
    with pytest.raises(PermissionError):
        repository.save(timezone_name="UTC", configuration={}, enabled=False,
                        idempotency_key="schedule-2")
    assert client.calls == []


def test_notification_read_rpc_uses_only_current_recipient_context():
    client = _Client(responses={"mark_business_notification_read": True})
    repository = ContextBoundSupabaseNotifications(client, _context("viewer"))
    assert repository.mark_as_read("event-a") is True
    name, params = client.calls[0]
    assert name == "mark_business_notification_read"
    assert params == {"p_organization_id": "org-a", "p_user_id": "actor-a", "p_event_id": "event-a"}


def test_email_preference_false_is_a_valid_saved_recipient_preference():
    client = _Client(responses={"get_own_organization_email_preference": False})
    repository = ContextBoundSupabaseNotifications(client, _context("viewer"))

    assert repository.email_notifications_enabled() is False

    name, params = client.calls[0]
    assert name == "get_own_organization_email_preference"
    assert params == {"p_organization_id": "org-a", "p_user_id": "actor-a"}


def test_email_preference_update_uses_only_the_authenticated_tenant_and_recipient():
    client = _Client(responses={"set_own_organization_email_preference": True})
    repository = ContextBoundSupabaseNotifications(client, _context("employee"))

    assert repository.set_email_notifications_enabled(True) is True

    name, params = client.calls[0]
    assert name == "set_own_organization_email_preference"
    assert params == {
        "p_organization_id": "org-a",
        "p_user_id": "actor-a",
        "p_enabled": True,
    }


def test_notification_listing_joins_only_current_users_receipts_and_events():
    client = _Client(rows={
        "business_notification_recipients": [
            {"organization_id": "org-a", "event_id": "event-a", "user_id": "actor-a", "read_at": None, "created_at": "2026-12-10T01:00:00Z"},
            {"organization_id": "org-a", "event_id": "event-b", "user_id": "actor-b", "read_at": None, "created_at": "2026-12-10T02:00:00Z"},
        ],
        "business_notification_events": [
            {"organization_id": "org-a", "id": "event-a", "category": "assignment", "payload": {"title": "Synthetic assignment"}, "created_at": "2026-12-10T01:00:00Z"},
        ],
    })
    repository = ContextBoundSupabaseNotifications(client, _context("viewer"))
    rows = repository.list_for_current_user(limit=20, unread_only=True)
    assert len(rows) == 1
    assert rows[0]["id"] == "event-a"
    assert rows[0]["recipient_user_id"] == "actor-a"
    assert ("business_notification_recipients", (("organization_id", "org-a"), ("user_id", "actor-a"), ("read_at", None))) in client.queries


def test_internal_email_delivery_status_fields_are_selected_when_only_notification_gate_is_enabled(monkeypatch):
    monkeypatch.setenv("MULTI_ADMIN_MANAGEMENT_ENABLED", "false")
    monkeypatch.setenv("INTERNAL_NOTIFICATION_EMAIL_ENABLED", "true")
    client = _Client(rows={
        "business_notification_recipients": [{
            "organization_id": "org-a", "event_id": "event-a", "user_id": "actor-a",
            "read_at": None, "created_at": "2026-12-20T01:00:00Z",
            "email_delivery_status": "accepted", "email_delivery_attempts": 1,
        }],
        "business_notification_events": [{
            "organization_id": "org-a", "id": "event-a", "category": "assignment",
            "payload": {"title": "Synthetic assignment"}, "created_at": "2026-12-20T01:00:00Z",
        }],
    })
    repository = ContextBoundSupabaseNotifications(client, _context("viewer"))

    rows = repository.list_for_current_user(limit=20)

    assert rows[0]["email_delivery_status"] == "accepted"
    assert rows[0]["email_delivery_attempts"] == 1


def test_notification_event_response_metadata_cannot_be_overridden_by_payload():
    from src.business_ops.notification_router import _notification_response

    response = _notification_response({
        "id": "event-from-database", "category": "assignment", "created_at": "now",
        "recipient_user_id": "actor-a", "read_at": None,
        "payload": {"id": "forged", "user_id": "actor-b", "is_read": True, "title": "Notice", "type": "info"},
    })
    assert response["id"] == "event-from-database"
    assert response["user_id"] == "actor-a"
    assert response["is_read"] is False
    assert response["title"] == "Notice"


def test_notification_read_for_unowned_recipient_event_returns_not_found():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.business_ops.notification_router import get_notification_repository, router

    client_adapter = _Client(responses={"mark_business_notification_read": False})
    repository = ContextBoundSupabaseNotifications(client_adapter, _context("viewer"))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_notification_repository] = lambda: repository
    response = TestClient(app).patch("/notifications/00000000-0000-0000-0000-000000000001/read")
    assert response.status_code == 404
    assert response.json()["detail"] == "Notification was not found."


def test_chat_repository_rejects_forged_conversation_owner_before_rpc():
    client = _Client()
    repository = ContextBoundSupabaseChatRepository(client, _context())
    conversation = Conversation(id="conversation-a", organization_id="org-b", user_id="actor-b",
                                title="forged", created_at=datetime.now(timezone.utc),
                                updated_at=datetime.now(timezone.utc))
    with pytest.raises(PermissionError):
        repository.create_conversation(conversation)
    assert client.calls == []


def test_chat_application_source_references_are_persisted_and_tenant_validated():
    now = datetime.now(timezone.utc)
    client = _Client(
        rows={
            "assistant_conversations": [{
                "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-a",
                "created_at": now, "updated_at": now,
            }],
            "organization_opportunity_associations": [{
                "id": "opportunity-a", "organization_id": "org-a",
            }],
        },
        responses={"append_assistant_message": {
            "id": "message-a", "organization_id": "org-a",
            "conversation_id": "conversation-a", "user_id": "actor-a",
            "role": "assistant", "content": "A verified synthetic opportunity.",
            "created_at": now, "metadata": {"application_source_ids": ["opportunity-a"]},
        }},
    )
    repository = ContextBoundSupabaseChatRepository(client, _context())
    message = ChatMessage(
        id="message-a", conversation_id="conversation-a", role=MessageRole.ASSISTANT,
        content="A verified synthetic opportunity.", created_at=now,
        application_source_ids=["opportunity-a"],
    )
    stored = repository.add_message(message)
    assert stored.application_source_ids == ["opportunity-a"]
    name, params = client.calls[-1]
    assert name == "append_assistant_message"
    assert params["p_metadata"]["application_source_ids"] == ["opportunity-a"]
    assert ("organization_opportunity_associations", (("organization_id", "org-a"),)) in client.queries


def test_chat_repository_persists_private_intake_source_with_tenant_and_actor_scope():
    now = datetime.now(timezone.utc)
    client = _Client(
        rows={
            "assistant_conversations": [{
                "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-a",
                "created_at": now, "updated_at": now,
            }],
            "manual_opportunity_intakes": [{
                "id": "intake-a", "organization_id": "org-a", "submitted_by": "actor-a",
                "status": "pending_review",
            }],
        },
        responses={"append_assistant_message": {
            "id": "message-a", "organization_id": "org-a",
            "conversation_id": "conversation-a", "user_id": "actor-a",
            "role": "assistant", "content": "Today’s discovered listing is Sample project.",
            "created_at": now,
            "metadata": {
                "application_source_ids": ["intake-a"],
                "application_source_types": {"intake-a": "private_intake"},
            },
        }},
    )
    repository = ContextBoundSupabaseChatRepository(client, _context())
    stored = repository.add_message(ChatMessage(
        id="message-a", conversation_id="conversation-a", role=MessageRole.ASSISTANT,
        content="Today’s discovered listing is Sample project.", created_at=now,
        application_source_ids=["intake-a"],
        application_source_types={"intake-a": "private_intake"},
    ))

    assert stored.application_source_ids == ["intake-a"]
    name, params = client.calls[-1]
    assert name == "append_assistant_message"
    assert params["p_metadata"]["application_source_types"] == {"intake-a": "private_intake"}
    assert ("manual_opportunity_intakes", (("organization_id", "org-a"),)) in client.queries


def test_chat_repository_rejects_private_intake_source_from_another_submitter():
    now = datetime.now(timezone.utc)
    client = _Client(rows={
        "assistant_conversations": [{
            "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-a",
            "created_at": now, "updated_at": now,
        }],
        "manual_opportunity_intakes": [{
            "id": "intake-other", "organization_id": "org-a", "submitted_by": "actor-b",
            "status": "pending_review",
        }],
    })
    repository = ContextBoundSupabaseChatRepository(client, _context("employee"))

    with pytest.raises(PermissionError, match="accessible"):
        repository.add_message(ChatMessage(
            id="message-a", conversation_id="conversation-a", role=MessageRole.ASSISTANT,
            content="A private listing.", created_at=now,
            application_source_ids=["intake-other"],
            application_source_types={"intake-other": "private_intake"},
        ))
    assert client.calls == []
    assert ("manual_opportunity_intakes", (("organization_id", "org-a"), ("submitted_by", "actor-a"))) in client.queries


def test_chat_repository_persists_notification_source_only_for_current_recipient():
    now = datetime.now(timezone.utc)
    client = _Client(
        rows={
            "assistant_conversations": [{
                "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-a",
                "created_at": now, "updated_at": now,
            }],
            "business_notification_recipients": [{
                "event_id": "event-a", "organization_id": "org-a", "user_id": "actor-a",
            }],
        },
        responses={"append_assistant_message": {
            "id": "message-a", "organization_id": "org-a",
            "conversation_id": "conversation-a", "user_id": "actor-a",
            "role": "assistant", "content": "One unread notice.", "created_at": now,
            "metadata": {
                "application_source_ids": ["event-a"],
                "application_source_types": {"event-a": "notification"},
            },
        }},
    )
    repository = ContextBoundSupabaseChatRepository(client, _context("viewer"))
    stored = repository.add_message(ChatMessage(
        id="message-a", conversation_id="conversation-a", role=MessageRole.ASSISTANT,
        content="One unread notice.", created_at=now, application_source_ids=["event-a"],
        application_source_types={"event-a": "notification"},
    ))

    assert stored.application_source_ids == ["event-a"]
    assert ("business_notification_recipients", (("organization_id", "org-a"), ("user_id", "actor-a"))) in client.queries


def test_chat_repository_rejects_cross_tenant_application_source_reference():
    now = datetime.now(timezone.utc)
    client = _Client(
        rows={
            "assistant_conversations": [{
                "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-a",
                "created_at": now, "updated_at": now,
            }],
            "organization_opportunity_associations": [{
                "id": "opportunity-other", "organization_id": "org-b",
            }],
        }
    )
    repository = ContextBoundSupabaseChatRepository(client, _context())
    message = ChatMessage(
        id="message-a", conversation_id="conversation-a", role=MessageRole.ASSISTANT,
        content="A message", created_at=now, application_source_ids=["opportunity-other"],
    )
    with pytest.raises(PermissionError, match="active organization and role scope"):
        repository.add_message(message)
    assert client.calls == []


def test_persistent_chat_history_hydrates_application_and_knowledge_source_ids():
    now = datetime.now(timezone.utc)
    client = _Client(rows={
        "assistant_conversations": [{
            "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-a",
            "title": "Synthetic history", "created_at": now, "updated_at": now,
        }],
        "assistant_messages": [{
            "id": "message-a", "organization_id": "org-a", "conversation_id": "conversation-a",
            "user_id": "actor-a", "role": "assistant", "content": "Synthetic grounded answer",
            "created_at": now, "metadata": {
                "application_source_ids": ["association-a"],
                "application_source_types": {"association-a": "opportunity"},
            },
        }],
        "assistant_message_sources": [{
            "organization_id": "org-a", "message_id": "message-a",
            "document_version_id": "version-a",
        }],
    })
    repository = ContextBoundSupabaseChatRepository(client, _context())

    history = repository.list_messages("conversation-a")

    assert len(history) == 1
    assert history[0].application_source_ids == ["association-a"]
    assert history[0].application_source_types == {"association-a": "opportunity"}
    assert history[0].knowledge_source_ids == ["version-a"]
    detail = ConversationDetailResponse(
        conversation=repository.get_conversation("conversation-a"), messages=history
    ).model_dump(mode="json")
    assert detail["messages"][0]["application_source_ids"] == ["association-a"]
    assert detail["messages"][0]["knowledge_source_ids"] == ["version-a"]
    assert ("assistant_message_sources", (("organization_id", "org-a"),)) in client.queries


def test_admin_chat_history_remains_private_to_current_conversation_owner():
    client = _Client(rows={"assistant_conversations": [{
        "id": "conversation-a", "organization_id": "org-a", "user_id": "actor-b",
        "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc),
    }]})
    repository = ContextBoundSupabaseChatRepository(client, _context("admin"))
    assert repository.get_conversation("conversation-a") is None
    table_name, filters = client.queries[0]
    assert table_name == "assistant_conversations"
    assert ("organization_id", "org-a") in filters
    assert ("user_id", "actor-a") in filters


def test_persistent_adapter_factory_binds_every_adapter_to_same_context():
    context = _context()
    adapters = build_scoped_persistence_adapters(client=_Client(), context=context)
    assert adapters.context is context
    for adapter in (adapters.opportunity, adapters.assignment, adapters.notifications,
                    adapters.chat, adapters.schedule, adapters.contacts_templates,
                    adapters.follow_up_rpcs, adapters.business, adapters.knowledge,
                    adapters.membership):
        if hasattr(adapter, "context"):
            assert adapter.context is context
        if hasattr(adapter, "bound_organization_id"):
            assert adapter.bound_organization_id == context.organization_id
    assert adapters.knowledge.is_persistent is True


def test_runtime_knowledge_repository_cannot_substitute_tenant_or_actor():
    adapters = build_scoped_persistence_adapters(client=_Client(), context=_context("employee"))
    with pytest.raises(PermissionError, match="organization must match"):
        adapters.knowledge.get_document("org-b", "document-a")
    with pytest.raises(AttributeError):
        getattr(adapters.knowledge, "_record_review_decision")
    assert adapters.knowledge.get_document("org-a", "document-a") is None


def test_backend_package_runtime_keeps_context_and_chat_repository_import_identity():
    # Production imports through backend.src.*. The runtime must use relative
    # sibling imports so its context is the same class seen by chat adapters.
    from backend.src.business_ops.context import TrustedBusinessContext as BackendContext
    from backend.src.business_ops.persistent_runtime import build_persistent_application_runtime

    context = BackendContext(
        user_id="actor-a", organization_id="org-a", membership_id="membership-a",
        role="admin", team_ids=frozenset(), member_team_ids=frozenset(),
        organization_team_ids=frozenset(),
    )
    from types import SimpleNamespace

    provider = SimpleNamespace(context=context, bound_organization_id="org-a")
    runtime = build_persistent_application_runtime(
        client=_Client(), context=context,
        team_provider=provider, opportunity_provider=provider, knowledge_provider=provider,
        platform_capability_provider=provider, recipient_resolver=provider,
        notification_dispatcher=provider, pricing_capability_resolver=provider,
    )

    from backend.src.chat.repository import ContextBoundSupabaseChatRepository as BackendChatRepository

    assert isinstance(runtime.adapters.chat, BackendChatRepository)
    assert runtime.adapters.chat.context is context
    assert runtime.context is context
    assert set(runtime.business_operations.services) == {
        "assignment", "communication", "template", "follow_up", "deal", "proposal"
    }
    assert all(service.context is context for service in runtime.business_operations.services.values())


def test_main_application_imports_through_backend_package_namespace():
    # Uvicorn's `backend.main:app` form must not depend on an implicit `src`
    # top-level package path being added to sys.path by a particular launcher.
    import backend.main as main

    assert main.app is not None


def test_manual_qualification_repository_uses_trusted_admin_identity_and_tenant():
    result = {
        "organization_id": "org-a", "id": "association-a",
        "qualifying_status": "approved", "qualification_method": "manual",
        "qualification_score": None,
    }
    client = _Client(responses={"manually_approve_opportunity": result})
    repository = TrustedSupabaseOpportunityRepository(client, _context("admin"))
    assert repository.manually_approve_opportunity(
        association_id="11111111-1111-4111-8111-111111111111",
        justification="A sufficiently detailed synthetic business justification.",
        confirmed=True,
        idempotency_key="manual-approval-repo-01",
    ) == result
    name, params = client.calls[0]
    assert name == "manually_approve_opportunity"
    assert params == {
        "p_organization_id": "org-a",
        "p_actor_id": "actor-a",
        "p_association_id": "11111111-1111-4111-8111-111111111111",
        "p_justification": "A sufficiently detailed synthetic business justification.",
        "p_confirmed": True,
        "p_idempotency_key": "manual-approval-repo-01",
    }


def test_manual_qualification_repository_denies_non_admin_and_invalid_key():
    client = _Client()
    viewer_repository = TrustedSupabaseOpportunityRepository(client, _context("viewer"))
    with pytest.raises(PermissionError):
        viewer_repository.manually_approve_opportunity(
            association_id="11111111-1111-4111-8111-111111111111",
            justification="A sufficiently detailed synthetic business justification.",
            confirmed=True,
            idempotency_key="manual-approval-repo-02",
        )
    admin_repository = TrustedSupabaseOpportunityRepository(client, _context("admin"))
    with pytest.raises(ValueError, match="idempotency"):
        admin_repository.manually_approve_opportunity(
            association_id="11111111-1111-4111-8111-111111111111",
            justification="A sufficiently detailed synthetic business justification.",
            confirmed=True,
            idempotency_key="short",
        )
    assert client.calls == []
