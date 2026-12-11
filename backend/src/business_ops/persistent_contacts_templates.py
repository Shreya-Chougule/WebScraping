"""Tenant-bound persistence for contacts and message templates.

The client is injected by an approved runtime; this module never initializes a
Supabase client. Writes use the narrowly scoped RPCs in migration 20261208_08.
Reads always include the trusted organization predicate and re-check returned
tenant identity. Production route activation remains separately gated.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Optional, Sequence

from .authorization import BusinessAuthorizationError, require_context
from .context import TrustedBusinessContext
from .models import (
    CommunicationChannel,
    ContactRecord,
    MessageTemplateRecord,
    TemplateType,
    TemplateVersionRecord,
    AutomationSettings,
    OpportunityAutomationOverride,
    FollowUpConfig,
)


class PersistentContactsTemplatesRepository:
    """Subset of CommunicationRepositoryProtocol backed by an injected client."""

    is_persistent = True

    def __init__(self, *, client: Any, context: TrustedBusinessContext) -> None:
        self.context = require_context(context)
        if not callable(getattr(client, "table", None)) or not callable(getattr(client, "rpc", None)):
            raise ValueError("An injected Supabase-compatible client is required.")
        self.client = client
        self.organization_id = self.context.organization_id
        self.bound_organization_id = self.organization_id

    def _assert_role(self, roles: set[str]) -> None:
        if self.context.role not in roles:
            raise BusinessAuthorizationError("The current role cannot access this record.")

    def _query(self, response: Any) -> list[dict[str, Any]]:
        if response is None or getattr(response, "error", None) is not None:
            raise RuntimeError("Persistent contact/template operation failed.")
        data = getattr(response, "data", None)
        if isinstance(data, Mapping):
            rows = [dict(data)]
        elif isinstance(data, list) and all(isinstance(row, Mapping) for row in data):
            rows = [dict(row) for row in data]
        else:
            raise RuntimeError("Persistent contact/template response was invalid.")
        for row in rows:
            if row.get("organization_id") != self.organization_id:
                raise RuntimeError("Database returned data outside the trusted organization.")
        return rows

    def _rpc_one(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        rows = self._query(self.client.rpc(name, params).execute())
        if len(rows) != 1:
            raise RuntimeError("Persistent write did not return exactly one row.")
        return rows[0]

    @staticmethod
    def _contact(row: Mapping[str, Any]) -> ContactRecord:
        data = row.get("data") or {}
        if not isinstance(data, Mapping):
            raise RuntimeError("Contact metadata is malformed.")
        return ContactRecord(
            id=str(row["id"]), project_id=str(row["opportunity_id"]),
            name=str(data.get("name") or ""), email=row.get("email"),
            platform_handle=data.get("platform_handle"), platform_key=data.get("platform_key"),
            source_name=data.get("source_name"), is_verified=bool(row.get("verified")),
            opted_out=bool(row.get("opted_out")),
            opted_out_at=data.get("opted_out_at"),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    @staticmethod
    def _template(row: Mapping[str, Any], versions: Sequence[Mapping[str, Any]]) -> MessageTemplateRecord:
        data = row.get("template_data") or {}
        if not isinstance(data, Mapping):
            raise RuntimeError("Template metadata is malformed.")
        snapshots = [TemplateVersionRecord(
            version_number=int(version["version"]),
            subject_template=version.get("subject_template"),
            body_template=str(version["body"]),
            placeholders=list(version.get("placeholders") or []),
            knowledge_version_ids=[str(item) for item in (version.get("knowledge_version_ids") or [])],
            updated_by=str(version["created_by"]) if version.get("created_by") else None,
            updated_at=version["created_at"], change_note=version.get("change_note"),
        ) for version in versions]
        snapshots.sort(key=lambda item: item.version_number)
        current = next((item for item in snapshots if item.version_number == int(row["current_version"])), None)
        if current is None:
            raise RuntimeError("Template current version is missing.")
        return MessageTemplateRecord(
            id=str(row["id"]), name=str(row["name"]),
            template_type=TemplateType(row["template_type"]),
            channel=CommunicationChannel(row["channel"]),
            subject_template=current.subject_template, body_template=current.body_template,
            placeholders=current.placeholders, version=int(row["current_version"]),
            version_history=snapshots,
            knowledge_version_ids=list(current.knowledge_version_ids),
            requires_approved_knowledge=bool(row["requires_approved_knowledge"]),
            is_active=row["status"] == "active",
            created_by=str(row["created_by"]) if row.get("created_by") else None,
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    def _get_contact_row(self, contact_id: str) -> Optional[dict[str, Any]]:
        query = self.client.table("business_contacts").select("*").eq("organization_id", self.organization_id).eq("id", contact_id)
        if self.context.role == "employee":
            query = query.eq("owner_user_id", self.context.user_id)
        elif self.context.role == "team_manager":
            # The candidate schema does not yet represent opportunity/team ownership.
            raise BusinessAuthorizationError("Team Manager contact scope is unavailable in the candidate schema.")
        elif self.context.role == "viewer":
            raise BusinessAuthorizationError("Viewer contact access is not enabled for this service contract.")
        rows = self._query(query.limit(1).execute())
        return rows[0] if rows else None

    def create_contact(self, contact: ContactRecord) -> ContactRecord:
        self._assert_role({"admin", "employee"})
        row = self._rpc_one("create_business_contact", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_contact_id": contact.id, "p_opportunity_id": contact.project_id,
            "p_name": contact.name, "p_email": contact.email,
            "p_platform_handle": contact.platform_handle, "p_platform_key": contact.platform_key,
            "p_source_name": contact.source_name, "p_verified": contact.is_verified,
            "p_opted_out": contact.opted_out, "p_idempotency_key": contact.id,
        })
        return self._contact(row)

    def get_contact(self, contact_id: str) -> Optional[ContactRecord]:
        row = self._get_contact_row(contact_id)
        return self._contact(row) if row else None

    def list_contacts(self, *, project_id: Optional[str] = None, verified_only: bool = False,
                      opted_out: Optional[bool] = None, limit: int = 50, offset: int = 0):
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Contact pagination is invalid.")
        self._assert_role({"admin", "employee"})
        query = self.client.table("business_contacts").select("*", count="exact").eq("organization_id", self.organization_id)
        if self.context.role == "employee":
            query = query.eq("owner_user_id", self.context.user_id)
        if project_id is not None:
            query = query.eq("opportunity_id", project_id)
        if verified_only:
            query = query.eq("verified", True)
        if opted_out is not None:
            query = query.eq("opted_out", opted_out)
        response = query.order("created_at", desc=True).range(offset, offset + limit - 1).execute()
        rows = self._query(response)
        return [self._contact(row) for row in rows], int(getattr(response, "count", None) or len(rows))

    def update_contact(self, contact: ContactRecord) -> ContactRecord:
        self._assert_role({"admin", "employee"})
        row = self._rpc_one("update_business_contact", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_contact_id": contact.id, "p_name": contact.name, "p_email": contact.email,
            "p_platform_handle": contact.platform_handle, "p_platform_key": contact.platform_key,
            "p_source_name": contact.source_name, "p_verified": contact.is_verified,
            "p_opted_out": contact.opted_out,
            "p_idempotency_key": f"contact-update:{contact.id}:{contact.updated_at.isoformat()}",
        })
        return self._contact(row)

    def record_verified_reconsent(self, *, contact_id: str, consent_source: str,
                                  verification_reference: str, idempotency_key: str) -> ContactRecord:
        self._assert_role({"admin"})
        row = self._rpc_one("record_admin_attested_contact_reconsent", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_contact_id": contact_id, "p_consent_source": consent_source,
            "p_verification_reference": verification_reference, "p_idempotency_key": idempotency_key,
        })
        return self._contact(row)

    def _template_versions(self, template_id: str) -> list[dict[str, Any]]:
        response = (self.client.table("business_template_versions").select("*")
                    .eq("organization_id", self.organization_id).eq("template_id", template_id)
                    .order("version", desc=False).execute())
        return self._query(response)

    def _get_template_row(self, template_id: str, *, include_retired: bool = False) -> Optional[dict[str, Any]]:
        self._assert_role({"admin", "employee", "team_manager", "viewer"})
        query = self.client.table("business_templates").select("*").eq("organization_id", self.organization_id).eq("id", template_id)
        if self.context.role != "admin" or not include_retired:
            query = query.eq("status", "active")
        rows = self._query(query.limit(1).execute())
        return rows[0] if rows else None

    def create_template(self, template: MessageTemplateRecord) -> MessageTemplateRecord:
        self._assert_role({"admin"})
        row = self._rpc_one("create_business_template", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_template_id": template.id, "p_name": template.name,
            "p_template_type": template.template_type.value,
            "p_channel": template.channel.value if template.channel else "manual",
            "p_subject_template": template.subject_template, "p_body_template": template.body_template,
            "p_placeholders": template.placeholders,
            "p_requires_approved_knowledge": template.requires_approved_knowledge,
            "p_is_active": template.is_active,
            "p_knowledge_version_ids": template.knowledge_version_ids,
            "p_idempotency_key": template.id,
        })
        return self._template(row, self._template_versions(template.id))

    def get_template(self, template_id: str) -> Optional[MessageTemplateRecord]:
        row = self._get_template_row(template_id, include_retired=self.context.role == "admin")
        return self._template(row, self._template_versions(template_id)) if row else None

    def list_templates(self, *, template_type: Optional[TemplateType] = None, active_only: bool = False):
        self._assert_role({"admin", "employee", "team_manager", "viewer"})
        query = self.client.table("business_templates").select("*").eq("organization_id", self.organization_id)
        if active_only or self.context.role != "admin":
            query = query.eq("status", "active")
        if template_type is not None:
            query = query.eq("template_type", template_type.value)
        rows = self._query(query.order("created_at", desc=True).limit(200).execute())
        return [self._template(row, self._template_versions(str(row["id"]))) for row in rows]

    def update_template(self, template: MessageTemplateRecord) -> MessageTemplateRecord:
        self._assert_role({"admin"})
        row = self._rpc_one("update_business_template_version", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_template_id": template.id, "p_expected_version": template.version,
            "p_name": template.name, "p_template_type": template.template_type.value,
            "p_channel": template.channel.value if template.channel else "manual",
            "p_subject_template": template.subject_template, "p_body_template": template.body_template,
            "p_placeholders": template.placeholders,
            "p_requires_approved_knowledge": template.requires_approved_knowledge,
            "p_is_active": template.is_active,
            "p_knowledge_version_ids": template.knowledge_version_ids,
            "p_change_note": template.version_history[-1].change_note if template.version_history else None,
            "p_idempotency_key": f"{template.id}:{template.version}",
        })
        return self._template(row, self._template_versions(template.id))

    def get_automation_settings(self):
        rows = self._query(
            self.client.table("organization_automation_settings").select("*")
            .eq("organization_id", self.organization_id).limit(1).execute()
        )
        from datetime import datetime, timezone
        row = rows[0] if rows else {}
        settings = dict(row.get("settings") or {})
        settings.update({
            "communication_mode": row.get("communication_mode", "manual"),
            "automatic_sending_enabled": bool(row.get("enabled", False)),
            "global_paused": bool(settings.get("global_paused", False)),
            "permitted_channels": settings.get("permitted_channels", ["manual", "email", "platform"]),
            "daily_sending_limit": int(row.get("daily_limit", 20)),
            "updated_by": row.get("updated_by"),
            "updated_at": row.get("updated_at") or datetime.now(timezone.utc),
        })
        return AutomationSettings.model_validate(settings)

    def save_automation_settings(self, settings):
        self._assert_role({"admin"})
        payload = settings.model_dump(mode="json", exclude={"updated_by", "updated_at"}) \
            if hasattr(settings, "model_dump") else dict(settings)
        # The persisted column uses the existing database name; translate the
        # public model's explicit setting instead of silently storing 0.
        if "daily_sending_limit" in payload:
            payload["daily_limit"] = payload.pop("daily_sending_limit")
        idempotency_key = self._config_key("automation", payload)
        response = self.client.rpc("save_business_operations_config", {
            "p_organization_id": self.organization_id,
            "p_actor_id": self.context.user_id,
            "p_kind": "automation",
            "p_opportunity_id": None,
            "p_configuration": payload,
            "p_enabled": bool(payload.get("automatic_sending_enabled", False)),
            "p_idempotency_key": idempotency_key,
        }).execute()
        if getattr(response, "error", None) is not None or getattr(response, "data", None) is not True:
            raise RuntimeError("Automation settings could not be persisted.")
        return self.get_automation_settings()

    def _config_key(self, kind: str, payload: Mapping[str, Any]) -> str:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        return f"{kind}:{self.context.user_id}:{digest}"

    def get_opportunity_override(self, project_id: str):
        # Reading the tenant's automation mode is necessary for an authorized
        # assigned employee to prepare outreach. Mutation remains Admin-only
        # in save_opportunity_override and the transactional RPC.
        self._assert_role({"admin", "employee"})
        rows = self._query(self.client.table("opportunity_automation_overrides").select("*")
            .eq("organization_id", self.organization_id).eq("opportunity_id", project_id)
            .limit(1).execute())
        if not rows:
            return None
        row = rows[0]
        value = dict(row.get("override") or {})
        return OpportunityAutomationOverride(project_id=project_id,
            is_paused=bool(value.get("is_paused", False)),
            mode_override=value.get("mode_override"),
            permitted_channels_override=value.get("permitted_channels_override"),
            reason=value.get("reason"), updated_by=row.get("updated_by"),
            updated_at=row.get("updated_at"))

    def save_opportunity_override(self, override: OpportunityAutomationOverride):
        self._assert_role({"admin"})
        payload = override.model_dump(mode="json", exclude={"project_id", "updated_by", "updated_at"})
        response = self.client.rpc("save_business_operations_config", {
            "p_organization_id": self.organization_id, "p_actor_id": self.context.user_id,
            "p_kind": "opportunity_override", "p_opportunity_id": override.project_id,
            "p_configuration": payload, "p_enabled": True,
            "p_idempotency_key": self._config_key(f"override:{override.project_id}", payload),
        }).execute()
        if getattr(response, "error", None) is not None or getattr(response, "data", None) is not True:
            raise RuntimeError("Opportunity automation override could not be persisted.")
        return self.get_opportunity_override(override.project_id)

    def get_follow_up_config(self, project_id: str):
        self._assert_role({"admin"})
        rows = self._query(self.client.table("business_follow_up_configs").select("*")
            .eq("organization_id", self.organization_id).eq("opportunity_id", project_id)
            .limit(1).execute())
        if not rows:
            return None
        row = rows[0]
        data = dict(row.get("configuration") or {})
        from datetime import datetime, timezone
        return FollowUpConfig(project_id=project_id, enabled=bool(row.get("enabled", False)),
            mode=data.get("mode", "manual"), interval_hours=data.get("interval_hours", [72,120,168]),
            max_retries=int(data.get("max_retries", 3)), updated_by=row.get("updated_by"),
            updated_at=row.get("updated_at") or datetime.now(timezone.utc))

    def save_follow_up_config(self, config: FollowUpConfig):
        self._assert_role({"admin"})
        project_id = config.project_id
        configuration = config.model_dump(mode="json", exclude={"project_id", "enabled", "updated_by", "updated_at"})
        response = self.client.rpc("save_business_operations_config", {
            "p_organization_id": self.organization_id,
            "p_actor_id": self.context.user_id,
            "p_kind": "follow_up",
            "p_opportunity_id": project_id,
            "p_configuration": configuration,
            "p_enabled": config.enabled,
            "p_idempotency_key": self._config_key(f"follow-up:{project_id}", {**configuration, "enabled": config.enabled}),
        }).execute()
        if getattr(response, "error", None) is not None or getattr(response, "data", None) is not True:
            raise RuntimeError("Follow-up configuration could not be persisted.")
        return self.get_follow_up_config(project_id)

    def __getattr__(self, name: str):
        # Do not make unsupported communication operations appear operational.
        if name.startswith(("create_", "update_", "save_", "append_", "delete_", "add_", "remove_")):
            raise RuntimeError(f"Persistent operation {name} is not implemented in this adapter slice.")
        raise AttributeError(name)
