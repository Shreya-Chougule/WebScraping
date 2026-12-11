"""Organization- and recipient-scoped Supabase notification persistence."""

from __future__ import annotations

import uuid
from typing import Any, Mapping

from .authorization import require_context
from .context import TrustedBusinessContext


class NotificationPersistenceUnavailable(RuntimeError):
    pass


class ContextBoundSupabaseNotifications:
    """Recipient directory, dispatcher, listing, unread count, and read receipts."""

    is_persistent = True

    def __init__(self, client: Any, context: TrustedBusinessContext):
        self.context = require_context(context)
        if not callable(getattr(client, "table", None)) or not callable(getattr(client, "rpc", None)):
            raise ValueError("An injected Supabase-compatible client is required.")
        self._client = client
        self.organization_id = self.context.organization_id
        self.bound_organization_id = self.context.organization_id

    @staticmethod
    def _data(response: Any) -> list[dict[str, Any]]:
        data = getattr(response, "data", None)
        if getattr(response, "error", None) is not None or not isinstance(data, list):
            raise NotificationPersistenceUnavailable("Tenant notification persistence is unavailable.")
        if any(not isinstance(row, dict) for row in data):
            raise NotificationPersistenceUnavailable("Tenant notification response is malformed.")
        return data

    def get_recipient(self, organization_id: str, user_id: str) -> Mapping[str, Any] | None:
        if organization_id != self.organization_id:
            return None
        members = self._data(self._client.table("organization_memberships").select(
            "organization_id,user_id,role,status"
        ).eq("organization_id", self.organization_id).eq("user_id", user_id).limit(1).execute())
        if not members:
            return None
        member = members[0]
        if (member.get("organization_id") != self.organization_id
                or member.get("user_id") != user_id):
            raise NotificationPersistenceUnavailable("Membership response did not match the requested recipient.")
        if member.get("status") != "active":
            return None
        teams = self._data(self._client.table("team_memberships").select(
            "organization_id,team_id,status"
        ).eq("organization_id", self.organization_id).eq("user_id", user_id).eq("status", "active").execute())
        capabilities = self._data(self._client.table("organization_member_capabilities").select(
            "organization_id,capability"
        ).eq("organization_id", self.organization_id).eq("user_id", user_id).execute())
        if any(row.get("organization_id") != self.organization_id or row.get("user_id") != user_id
               for row in teams + capabilities):
            raise NotificationPersistenceUnavailable("Database returned a recipient outside the bound organization.")
        return {
            "organization_id": member.get("organization_id"),
            "user_id": member.get("user_id"),
            "role": member.get("role"),
            "status": member.get("status"),
            "team_ids": tuple(str(row["team_id"]) for row in teams if row.get("team_id")),
            "capabilities": tuple(str(row["capability"]) for row in capabilities if row.get("capability")),
        }

    def list_recipients(self, organization_id: str):
        if organization_id != self.organization_id:
            return ()
        rows = self._data(self._client.table("organization_memberships").select(
            "organization_id,user_id"
        ).eq("organization_id", self.organization_id).eq("status", "active").execute())
        if any(row.get("organization_id") != self.organization_id or not row.get("user_id") for row in rows):
            raise NotificationPersistenceUnavailable("Membership listing returned an invalid tenant row.")
        recipients = []
        for row in rows:
            recipient = self.get_recipient(self.organization_id, str(row.get("user_id", "")))
            if recipient is not None:
                recipients.append(recipient)
        return tuple(recipients)

    def create_notification(self, *, organization_id: str, recipient_user_id: str,
                            title: str, message: str, notif_type: str,
                            link: str | None = None, idempotency_key: str | None = None,
                            event_kind: str | None = None) -> None:
        if organization_id != self.organization_id or not event_kind:
            raise PermissionError("Notification organization and event must come from trusted dispatch context.")
        if event_kind not in {"assignment", "assignment_queue", "reassignment", "follow_up",
                              "reminder", "escalation", "chat_escalation", "deal_update", "pricing_approval", "proposal"}:
            raise ValueError("Unsupported notification event kind.")
        event_key = idempotency_key or str(uuid.uuid4())
        # Dispatcher is invoked once per authorized recipient, so scope its key
        # per recipient to keep unique events idempotent without widening access.
        event_key = f"{event_key}:{recipient_user_id}"
        payload = {"title": title, "message": message, "type": notif_type, "link": link}
        try:
            response = self._client.rpc("create_business_notification", {
                "p_organization_id": self.organization_id,
                "p_actor_id": self.context.user_id,
                "p_event_key": event_key,
                "p_category": event_kind,
                "p_resource_type": None,
                "p_resource_id": None,
                "p_payload": payload,
                "p_recipient_ids": [recipient_user_id],
                "p_team_id": None,
            }).execute()
            if getattr(response, "error", None) is not None or getattr(response, "data", None) is None:
                raise RuntimeError("notification RPC failed")
        except Exception as exc:
            raise NotificationPersistenceUnavailable("Tenant-scoped notification creation failed.") from exc

    def list_for_current_user(self, *, limit: int = 50, offset: int = 0,
                              unread_only: bool = False) -> list[dict[str, Any]]:
        if not 1 <= limit <= 200 or offset < 0:
            raise ValueError("Invalid notification page window.")
        query = self._client.table("business_notification_recipients").select(
            "organization_id,event_id,user_id,read_at,created_at"
        ).eq("organization_id", self.organization_id).eq("user_id", self.context.user_id)
        if unread_only:
            query = query.is_("read_at", "null")
        receipts = self._data(query.order("created_at", desc=True)
                              .range(offset, offset + limit - 1).execute())
        if any(row.get("organization_id") != self.organization_id
               or row.get("user_id") != self.context.user_id for row in receipts):
            raise NotificationPersistenceUnavailable("Notification receipt scope could not be verified.")
        event_ids = [row.get("event_id") for row in receipts if row.get("event_id")]
        if not event_ids:
            return []
        events = self._data(self._client.table("business_notification_events").select(
            "organization_id,id,category,resource_type,resource_id,payload,created_at"
        ).eq("organization_id", self.organization_id).in_("id", event_ids).execute())
        indexed = {row["id"]: row for row in events if row.get("organization_id") == self.organization_id}
        if len(indexed) != len(set(event_ids)):
            raise NotificationPersistenceUnavailable("Notification event ownership could not be verified.")
        result = []
        for receipt in receipts:
            event = indexed.get(receipt.get("event_id"))
            if event is None:
                continue
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            result.append({**event, **payload, "recipient_user_id": self.context.user_id,
                           "read_at": receipt.get("read_at")})
        return result

    def unread_count(self) -> int:
        return self.total_count(unread_only=True)

    def total_count(self, *, unread_only: bool = False) -> int:
        query = self._client.table("business_notification_recipients").select(
            "event_id", count="exact", head=True
        ).eq("organization_id", self.organization_id).eq("user_id", self.context.user_id)
        if unread_only:
            query = query.is_("read_at", "null")
        response = query.execute()
        count = getattr(response, "count", None)
        if getattr(response, "error", None) is not None or not isinstance(count, int) or count < 0:
            raise NotificationPersistenceUnavailable("Notification count is unavailable.")
        return count

    def mark_as_read(self, event_id: str) -> bool:
        try:
            response = self._client.rpc("mark_business_notification_read", {
                "p_organization_id": self.organization_id,
                "p_user_id": self.context.user_id,
                "p_event_id": event_id,
            }).execute()
            if getattr(response, "error", None) is not None:
                raise RuntimeError("read receipt RPC failed")
            return getattr(response, "data", None) is True
        except Exception as exc:
            raise NotificationPersistenceUnavailable("Notification read receipt update failed.") from exc

    def mark_all_as_read(self, *, batch_size: int = 200, safety_limit: int = 10000) -> int:
        if not 1 <= batch_size <= 200 or not 1 <= safety_limit <= 10000:
            raise ValueError("Invalid notification receipt batch limit.")
        marked = 0
        while marked < safety_limit:
            page = self.list_for_current_user(
                limit=min(batch_size, safety_limit - marked), offset=0, unread_only=True
            )
            if not page:
                break
            progressed = 0
            for item in page:
                event_id = item.get("id")
                if not isinstance(event_id, str) or not event_id:
                    raise NotificationPersistenceUnavailable("Notification event identifier is invalid.")
                if self.mark_as_read(event_id):
                    progressed += 1
            marked += progressed
            if progressed == 0:
                break
        return marked
