from datetime import datetime, timezone

import pytest

from src.business_ops.authorization import BusinessAuthorizationError
from src.business_ops.context import TrustedBusinessContext
from src.business_ops.models import (
    AutomationSettings, CommunicationChannel, ContactRecord, MessageTemplateRecord, TemplateType,
    TemplateVersionRecord,
)
from src.business_ops.persistent_contacts_templates import PersistentContactsTemplatesRepository


NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)
ORG = "org-a"
ACTOR = "user-a"


def context(role="admin", user=ACTOR, organization=ORG):
    return TrustedBusinessContext(user_id=user, organization_id=organization,
        membership_id="membership-a", role=role, team_ids=frozenset(),
        member_team_ids=frozenset(), organization_team_ids=frozenset())


class Response:
    def __init__(self, data, count=None):
        self.data, self.count, self.error = data, count, None


class Query:
    def __init__(self, client, table):
        self.client, self.table_name, self.filters = client, table, []
        self.limit_n, self.range_n = None, None
    def select(self, *_args, **_kwargs): return self
    def eq(self, key, value): self.filters.append((key, value)); return self
    def limit(self, value): self.limit_n = value; return self
    def range(self, start, end): self.range_n = (start, end); return self
    def order(self, *_args, **_kwargs): return self
    def execute(self):
        self.client.queries.append((self.table_name, tuple(self.filters)))
        rows = [r.copy() for r in self.client.rows.get(self.table_name, [])
                if self.client.ignore_filters or all(r.get(k) == v for k, v in self.filters)]
        if self.range_n:
            rows = rows[self.range_n[0]:self.range_n[1] + 1]
        elif self.limit_n:
            rows = rows[:self.limit_n]
        return Response(rows, len(rows))


class Rpc:
    def __init__(self, client, name, params): self.client, self.name, self.params = client, name, params
    def execute(self):
        self.client.calls.append((self.name, self.params.copy()))
        result = self.client.rpc_results[self.name]
        return Response(result if isinstance(result, bool) else [result.copy()])


class Client:
    def __init__(self):
        self.rows, self.queries, self.calls, self.rpc_results = {}, [], [], {}
        self.ignore_filters = False
    def table(self, name): return Query(self, name)
    def rpc(self, name, params): return Rpc(self, name, params)


def contact_row(org=ORG):
    return {"id":"contact-a", "organization_id":org, "opportunity_id":"opp-a",
        "owner_user_id":ACTOR, "email":"person@example.test", "verified":False,
        "opted_out":False, "data":{"name":"Person", "platform_handle":"handle",
        "platform_key":"network", "source_name":"fixture"}, "created_at":NOW, "updated_at":NOW}


def test_contact_create_uses_trusted_tenant_actor_and_scoped_rpc():
    client = Client(); client.rpc_results["create_business_contact"] = contact_row()
    repo = PersistentContactsTemplatesRepository(client=client, context=context("employee"))
    contact = ContactRecord(id="contact-a", project_id="opp-a", name="Person",
        email="person@example.test", platform_handle="handle", platform_key="network",
        source_name="fixture", created_at=NOW, updated_at=NOW)
    stored = repo.create_contact(contact)
    assert stored.project_id == "opp-a"
    name, args = client.calls[0]
    assert name == "create_business_contact"
    assert args["p_organization_id"] == ORG
    assert args["p_actor_id"] == ACTOR


def test_contact_reader_rejects_out_of_tenant_database_result():
    client = Client(); client.rows["business_contacts"] = [contact_row("org-other")]
    client.ignore_filters = True
    repo = PersistentContactsTemplatesRepository(client=client, context=context())
    with pytest.raises(RuntimeError, match="outside the trusted organization"):
        repo.get_contact("contact-a")
    assert ("organization_id", ORG) in client.queries[0][1]


def test_employee_contact_read_is_limited_to_owned_contacts():
    client = Client(); client.rows["business_contacts"] = [contact_row()]
    repo = PersistentContactsTemplatesRepository(client=client, context=context("employee"))
    assert repo.get_contact("contact-a").id == "contact-a"
    filters = dict(client.queries[0][1])
    assert filters["organization_id"] == ORG and filters["owner_user_id"] == ACTOR


def test_assigned_employee_can_read_tenant_automation_override_for_outreach():
    client = Client()
    repo = PersistentContactsTemplatesRepository(client=client, context=context("employee"))
    assert repo.get_opportunity_override("opp-a") is None
    assert client.queries[0] == (
        "opportunity_automation_overrides",
        (("organization_id", ORG), ("opportunity_id", "opp-a")),
    )


def test_manager_contact_access_fails_closed_until_team_relationship_is_persisted():
    ctx = TrustedBusinessContext(user_id=ACTOR, organization_id=ORG, membership_id="membership-a",
        role="team_manager", team_ids=frozenset({"team-a"}), member_team_ids=frozenset(),
        organization_team_ids=frozenset())
    repo = PersistentContactsTemplatesRepository(client=Client(), context=ctx)
    with pytest.raises(BusinessAuthorizationError, match="Team Manager contact scope"):
        repo.get_contact("contact-a")


def test_contact_update_actor_is_trusted_and_reconsent_is_admin_only():
    client = Client(); client.rpc_results["update_business_contact"] = contact_row()
    client.rpc_results["record_admin_attested_contact_reconsent"] = contact_row()
    repo = PersistentContactsTemplatesRepository(client=client, context=context())
    repo.update_contact(ContactRecord(id="contact-a", project_id="opp-a", name="Person",
        created_at=NOW, updated_at=NOW))
    assert client.calls[0][1]["p_actor_id"] == ACTOR
    assert client.calls[0][1]["p_organization_id"] == ORG
    repo.record_verified_reconsent(contact_id="contact-a", consent_source="verified email",
        verification_reference="case-123", idempotency_key="reconsent-1")
    assert client.calls[1][0] == "record_admin_attested_contact_reconsent"
    employee_repo = PersistentContactsTemplatesRepository(client=Client(), context=context("employee"))
    with pytest.raises(BusinessAuthorizationError):
        employee_repo.record_verified_reconsent(contact_id="contact-a", consent_source="x",
            verification_reference="y", idempotency_key="z")


def test_template_creation_and_version_reads_are_org_scoped_and_admin_written():
    client = Client()
    template = {"id":"template-a", "organization_id":ORG, "name":"Intro",
        "template_type":"introduction", "channel":"manual", "status":"active",
        "current_version":1, "requires_approved_knowledge":True, "created_by":ACTOR,
        "created_at":NOW, "updated_at":NOW, "template_data":{"subject_template":"Hello", "placeholders":[]}}
    version = {"id":"version-a", "organization_id":ORG, "template_id":"template-a", "version":1,
        "body":"Hello", "subject_template":"Hello", "placeholders":[],
        "knowledge_version_ids":["kb-version-a"], "created_by":ACTOR,
        "created_at":NOW, "change_note":"Initial version"}
    client.rpc_results["create_business_template"] = template
    client.rows["business_template_versions"] = [version]
    repo = PersistentContactsTemplatesRepository(client=client, context=context())
    record = MessageTemplateRecord(id="template-a", name="Intro", template_type=TemplateType.INTRODUCTION,
        channel=CommunicationChannel.MANUAL, subject_template="Hello", body_template="Hello",
        version=1, knowledge_version_ids=["kb-version-a"],
        version_history=[TemplateVersionRecord(version_number=1, body_template="Hello",
            knowledge_version_ids=["kb-version-a"], updated_at=NOW)],
        created_at=NOW, updated_at=NOW)
    saved = repo.create_template(record)
    assert saved.version == 1 and saved.body_template == "Hello"
    assert client.calls[0][1]["p_actor_id"] == ACTOR
    assert client.calls[0][1]["p_knowledge_version_ids"] == ["kb-version-a"]
    assert saved.knowledge_version_ids == ["kb-version-a"]
    assert saved.version_history[0].knowledge_version_ids == ["kb-version-a"]
    assert all(("organization_id", ORG) in filters for _, filters in client.queries)


def test_non_admin_cannot_write_templates_and_viewer_sees_active_only():
    employee_client = Client()
    employee_repo = PersistentContactsTemplatesRepository(client=employee_client, context=context("employee"))
    record = MessageTemplateRecord(id="t", name="Intro", template_type=TemplateType.INTRODUCTION,
        body_template="Hello", created_at=NOW, updated_at=NOW)
    with pytest.raises(BusinessAuthorizationError):
        employee_repo.create_template(record)

    viewer_client = Client(); viewer_client.rows["business_templates"] = []
    viewer_repo = PersistentContactsTemplatesRepository(client=viewer_client, context=context("viewer"))
    assert viewer_repo.list_templates() == []
    assert ("status", "active") in viewer_client.queries[0][1]


def test_automation_settings_persist_public_daily_limit_to_database_column():
    client = Client()
    client.rpc_results["save_business_operations_config"] = True
    client.rows["organization_automation_settings"] = [{
        "organization_id": ORG, "communication_mode": "manual", "enabled": False,
        "daily_limit": 47, "settings": {"global_paused": True,
            "permitted_channels": ["manual"]}, "updated_by": ACTOR, "updated_at": NOW,
    }]
    repo = PersistentContactsTemplatesRepository(client=client, context=context())
    saved = repo.save_automation_settings(AutomationSettings(
        communication_mode="manual", automatic_sending_enabled=False,
        global_paused=True, permitted_channels=[CommunicationChannel.MANUAL],
        daily_sending_limit=47, updated_at=NOW,
    ))
    name, params = client.calls[0]
    assert name == "save_business_operations_config"
    assert params["p_configuration"]["daily_limit"] == 47
    assert "daily_sending_limit" not in params["p_configuration"]
    assert params["p_organization_id"] == ORG and params["p_actor_id"] == ACTOR
    assert saved.daily_sending_limit == 47
