"""Organization-scoped in-memory adapters for repository contract tests only."""

from copy import deepcopy
from datetime import datetime, timezone
import threading
from typing import Any, Generic, Iterable, Mapping, Optional, TypeVar
import uuid

from .context import TrustedBusinessContext
from .contracts import OrganizationOpportunityReference, TenantScopedRepository
from .authorization import require_context, require_mutation_role

RecordT = TypeVar("RecordT")


def _value(record: Any, key: str) -> Any:
    if isinstance(record, Mapping):
        return record.get(key)
    return getattr(record, key, None)


def _has_record_access(context: TrustedBusinessContext, record: Any) -> bool:
    team_id = _value(record, "team_id")
    if team_id is not None and not context.can_access_team(team_id):
        return False
    if context.role == "admin":
        # Admin team-specific access still requires an organization team ID.
        return True
    if context.role == "team_manager":
        return team_id is not None and context.can_access_team(team_id)
    if context.role == "employee":
        owners = {
            _value(record, name)
            for name in ("owner_user_id", "assigned_to", "responsible_user_id")
        }
        owners.update(_value(record, "owner_user_ids") or ())
        collaborators = _value(record, "collaborator_ids") or ()
        return context.user_id in owners or context.user_id in collaborators
    # Viewer access to operational records is withheld until a read contract is
    # approved; organization-wide opportunity visibility is a separate surface.
    return False


class InMemoryTenantScopedRepository(Generic[RecordT]):
    """Test adapter that enforces the organization-scoped repository protocol."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[tuple[str, str], RecordT] = {}
        self._idempotency: dict[tuple[str, str], tuple[str, RecordT]] = {}
        self._history: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._deleted: set[tuple[str, str]] = set()

    @staticmethod
    def _record_key(
        context: TrustedBusinessContext, record: RecordT
    ) -> tuple[str, str]:
        require_context(context)
        record_id = _value(record, "id")
        if (
            _value(record, "organization_id") != context.organization_id
            or not isinstance(record_id, str)
            or not record_id.strip()
        ):
            raise ValueError("Record tenant and identity must match trusted context.")
        if not _has_record_access(context, record):
            raise PermissionError("Record is outside verified ownership or team scope.")
        return context.organization_id, record_id

    def get(
        self, *, context: TrustedBusinessContext, record_id: str
    ) -> Optional[RecordT]:
        context = require_context(context)
        with self._lock:
            record = self._records.get((context.organization_id, record_id))
            if record is None or not _has_record_access(context, record):
                return None
            return deepcopy(record)

    def list(
        self,
        *,
        context: TrustedBusinessContext,
        filters: Mapping[str, object],
    ) -> tuple[RecordT, ...]:
        context = require_context(context)
        with self._lock:
            if "organization_id" in filters and filters["organization_id"] != context.organization_id:
                raise ValueError("Caller filters cannot override organization scope.")
            if (
                context.role in {"team_manager", "employee"}
                and "team_id" in filters
                and not context.can_access_team(filters["team_id"])
            ):
                raise PermissionError("Requested team is outside the validated team scope.")
            rows = []
            for (organization_id, _), record in self._records.items():
                if organization_id != context.organization_id:
                    continue
                if not _has_record_access(context, record):
                    continue
                if all(
                    key == "organization_id" or _value(record, key) == expected
                    for key, expected in filters.items()
                ):
                    rows.append(deepcopy(record))
            return tuple(rows)

    def create_idempotently(
        self,
        *,
        context: TrustedBusinessContext,
        idempotency_key: str,
        record: RecordT,
    ) -> RecordT:
        context = require_mutation_role(context)
        with self._lock:
            if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                raise ValueError("A non-empty idempotency key is required.")
            key = self._record_key(context, record)
            scoped_idempotency_key = (context.organization_id, idempotency_key)
            prior = self._idempotency.get(scoped_idempotency_key)
            if prior is not None:
                prior_id, prior_record = prior
                if (context.organization_id, prior_id) in self._deleted:
                    raise ValueError("Idempotency key belongs to a deleted record.")
                if prior_id != key[1] or prior_record != record:
                    raise ValueError("Idempotency key was reused for a different record.")
                return deepcopy(prior_record)
            if key in self._deleted:
                raise ValueError("Deleted record IDs cannot be reused.")
            existing = self._records.get(key)
            if context.role != "admin" and not _has_record_access(context, record):
                raise PermissionError("Record creation is outside verified ownership or team scope.")
            if existing is not None and existing != record:
                raise ValueError("Record ID already exists in this organization.")
            stored = deepcopy(record)
            self._records[key] = stored
            self._idempotency[scoped_idempotency_key] = (key[1], stored)
            return deepcopy(stored)

    def create_child_idempotently(
        self,
        *,
        context: TrustedBusinessContext,
        parent_repository: TenantScopedRepository[Any],
        parent_record_id: str,
        parent_field: str,
        idempotency_key: str,
        record: RecordT,
    ) -> RecordT:
        context = require_mutation_role(context)
        if not isinstance(parent_field, str) or not parent_field.strip():
            raise ValueError("An explicit child parent field is required.")
        parent = parent_repository.get(context=context, record_id=parent_record_id)
        if (
            parent is None
            or _value(parent, "id") != parent_record_id
            or _value(parent, "organization_id") != context.organization_id
        ):
            raise LookupError("Parent record was not found in the active organization.")
        if _value(record, parent_field) != parent_record_id:
            raise ValueError("Child parent reference must match the visible parent.")
        return self.create_idempotently(
            context=context,
            idempotency_key=idempotency_key,
            record=record,
        )

    def update_with_history(
        self,
        *,
        context: TrustedBusinessContext,
        record_id: str,
        record: RecordT,
        event_type: str,
        details: Mapping[str, object],
    ) -> RecordT:
        context = require_mutation_role(context)
        with self._lock:
            key = self._record_key(context, record)
            existing = self._records.get(key)
            if (
                key[1] != record_id
                or existing is None
                or not _has_record_access(context, existing)
            ):
                raise LookupError("Record was not found in the active organization.")
            if context.role != "admin" and any(
                _value(existing, field) != _value(record, field)
                for field in ("owner_user_id", "assigned_to", "responsible_user_id")
            ):
                raise PermissionError("Ownership changes require organization administration.")
            if context.role != "admin" and not _has_record_access(context, record):
                raise PermissionError("Updated record is outside verified ownership or team scope.")
            stored = deepcopy(record)
            self._records[key] = stored
            for idempotency_key, (prior_id, _) in tuple(self._idempotency.items()):
                if idempotency_key[0] == context.organization_id and prior_id == record_id:
                    self._idempotency[idempotency_key] = (prior_id, stored)
            self._append_history(
                context, key, event_type, details,
                record=stored,
            )
            return deepcopy(stored)

    def delete_with_history(
        self,
        *,
        context: TrustedBusinessContext,
        record_id: str,
        event_type: str,
        details: Mapping[str, object],
    ) -> bool:
        context = require_mutation_role(context)
        if context.role != "admin":
            raise PermissionError("Record deletion requires organization administration.")
        with self._lock:
            key = (context.organization_id, record_id)
            existing = self._records.get(key)
            if existing is None or not _has_record_access(context, existing):
                return False
            del self._records[key]
            self._deleted.add(key)
            self._append_history(context, key, event_type, details, record=existing)
            return True

    def _append_history(
        self,
        context: TrustedBusinessContext,
        key: tuple[str, str],
        event_type: str,
        details: Mapping[str, object],
        *,
        record: Any = None,
    ) -> None:
        safe_details = {
            str(name): deepcopy(value)
            for name, value in details.items()
            if name not in {"actor_user_id", "organization_id", "record_id"}
        }
        event = {
            "organization_id": context.organization_id,
            "record_id": key[1],
            "event_type": event_type,
            "actor_user_id": context.user_id,
            "team_id": _value(record, "team_id"),
            "owner_user_ids": tuple(
                value for value in (
                    _value(record, "owner_user_id"),
                    _value(record, "assigned_to"),
                    _value(record, "responsible_user_id"),
                ) if isinstance(value, str) and value
            ),
            "collaborator_ids": tuple(_value(record, "collaborator_ids") or ()),
            "details": safe_details,
        }
        self._history.setdefault(key, []).append(event)

    def append_history(
        self,
        *,
        context: TrustedBusinessContext,
        record_id: str,
        event_type: str,
        details: Mapping[str, object],
    ) -> None:
        context = require_mutation_role(context)
        with self._lock:
            key = (context.organization_id, record_id)
            existing = self._records.get(key)
            if existing is None or not _has_record_access(context, existing):
                raise LookupError("Record was not found in the active organization.")
            self._append_history(
                context, key, event_type, details,
                record=existing,
            )

    def list_history(
        self, *, context: TrustedBusinessContext, record_id: str
    ) -> tuple[dict[str, Any], ...]:
        context = require_context(context)
        with self._lock:
            record = self._records.get((context.organization_id, record_id))
            history = self._history.get((context.organization_id, record_id), [])
            if record is not None and not _has_record_access(context, record):
                return ()
            if record is None:
                history = [
                    event for event in history
                    if _has_record_access(context, {
                        "organization_id": context.organization_id,
                        "team_id": event.get("team_id"),
                        "owner_user_ids": event.get("owner_user_ids", ()),
                        "collaborator_ids": event.get("collaborator_ids", ()),
                    })
                ]
            return tuple(
                deepcopy(history)
            )


class InMemoryTenantScopedOpportunityProvider:
    """Test provider keyed by organization and association ID, never source ID."""

    def __init__(
        self,
        associations: Iterable[
            tuple[str, OrganizationOpportunityReference]
        ] = (),
    ) -> None:
        self._associations = {
            (organization_id, str(reference.association_id)): deepcopy(reference)
            for organization_id, reference in associations
        }

    def get_association(
        self,
        *,
        context: TrustedBusinessContext,
        association_id: str,
    ) -> Optional[OrganizationOpportunityReference]:
        association = self._associations.get((context.organization_id, association_id))
        return deepcopy(association) if association is not None else None


class InMemoryTenantNotificationStore:
    """Synthetic notification directory, dispatcher, and per-user read receipts.

    This adapter is for isolated tests/local contract exercises only. It is
    deliberately not wired by production dependencies or the legacy global
    notifications routes.
    """

    def __init__(self, recipients: Iterable[Mapping[str, Any]] = ()) -> None:
        self._lock = threading.RLock()
        self._recipients: dict[tuple[str, str], dict[str, Any]] = {}
        self._notifications: dict[str, dict[str, Any]] = {}
        self._idempotency: dict[tuple[str, str, str], str] = {}
        self._reads: set[tuple[str, str]] = set()
        for recipient in recipients:
            row = deepcopy(dict(recipient))
            organization_id = row.get("organization_id")
            user_id = row.get("user_id")
            if not isinstance(organization_id, str) or not organization_id.strip():
                raise ValueError("Notification recipients require an organization scope.")
            if not isinstance(user_id, str) or not user_id.strip():
                raise ValueError("Notification recipients require a user identity.")
            row["organization_id"] = organization_id.strip()
            row["user_id"] = user_id.strip()
            self._recipients[(row["organization_id"], row["user_id"])] = row

    def get_recipient(self, organization_id: str, user_id: str) -> Mapping[str, Any] | None:
        with self._lock:
            row = self._recipients.get((organization_id, user_id))
            return deepcopy(row) if row is not None else None

    def list_recipients(self, organization_id: str) -> tuple[Mapping[str, Any], ...]:
        with self._lock:
            return tuple(
                deepcopy(row) for (org, _), row in self._recipients.items()
                if org == organization_id
            )

    def create_notification(
        self,
        *,
        organization_id: str,
        recipient_user_id: str,
        title: str,
        message: str,
        notif_type: str,
        link: str | None = None,
        idempotency_key: str | None = None,
        event_kind: str | None = None,
    ) -> None:
        with self._lock:
            recipient = self._recipients.get((organization_id, recipient_user_id))
            if recipient is None or recipient.get("status") != "active":
                raise PermissionError("Notification recipient is not an active organization member.")
            key = None
            if idempotency_key is not None:
                if not idempotency_key.strip():
                    raise ValueError("Notification idempotency key cannot be empty.")
                key = (organization_id, recipient_user_id, idempotency_key)
                prior_id = self._idempotency.get(key)
                if prior_id is not None:
                    return
            notification_id = str(uuid.uuid4())
            self._notifications[notification_id] = {
                "id": notification_id,
                "organization_id": organization_id,
                "recipient_user_id": recipient_user_id,
                "title": title,
                "message": message,
                "type": notif_type,
                "event_kind": event_kind,
                "link": link,
                "created_at": datetime.now(timezone.utc),
            }
            if key is not None:
                self._idempotency[key] = notification_id

    def list_for_current_user(
        self,
        *,
        context: TrustedBusinessContext,
        unread_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        ctx = require_context(context)
        if limit < 1 or limit > 200 or offset < 0:
            raise ValueError("Notification pagination is invalid.")
        self._require_active_recipient(ctx.organization_id, ctx.user_id)
        with self._lock:
            rows = [
                dict(row, is_read=(row["id"], ctx.user_id) in self._reads)
                for row in self._notifications.values()
                if row["organization_id"] == ctx.organization_id
                and row["recipient_user_id"] == ctx.user_id
            ]
            rows.sort(key=lambda row: row["created_at"], reverse=True)
            unread_count = sum(not row["is_read"] for row in rows)
            visible = [row for row in rows if not unread_only or not row["is_read"]]
            return {
                "notifications": deepcopy(visible[offset:offset + limit]),
                "unread_count": unread_count,
                "total": len(visible),
            }

    def unread_count(self, *, context: TrustedBusinessContext) -> int:
        return self.list_for_current_user(context=context, limit=200)["unread_count"]

    def mark_as_read(self, *, context: TrustedBusinessContext, notification_id: str) -> bool:
        ctx = require_context(context)
        self._require_active_recipient(ctx.organization_id, ctx.user_id)
        with self._lock:
            row = self._notifications.get(notification_id)
            if (
                row is None
                or row["organization_id"] != ctx.organization_id
                or row["recipient_user_id"] != ctx.user_id
            ):
                return False
            self._reads.add((notification_id, ctx.user_id))
            return True

    def mark_all_as_read(self, *, context: TrustedBusinessContext) -> int:
        ctx = require_context(context)
        self._require_active_recipient(ctx.organization_id, ctx.user_id)
        with self._lock:
            unread = [
                notification_id for notification_id, row in self._notifications.items()
                if row["organization_id"] == ctx.organization_id
                and row["recipient_user_id"] == ctx.user_id
                and (notification_id, ctx.user_id) not in self._reads
            ]
            self._reads.update((notification_id, ctx.user_id) for notification_id in unread)
            return len(unread)

    def _require_active_recipient(self, organization_id: str, user_id: str) -> None:
        recipient = self._recipients.get((organization_id, user_id))
        if recipient is None or recipient.get("status") != "active":
            raise PermissionError("Notification access requires active organization membership.")
