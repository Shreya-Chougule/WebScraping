"""Fail-closed Supabase read adapter for approved tenant-owned tables.

This adapter deliberately implements reads only. The unapproved Member 4 schema
does not establish atomic transaction/RPC contracts for writes or history. Such
operations fail closed until an approved persistence capability is injected.
The client is always injected; this module never initializes or contacts Supabase.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Optional, Sequence, TypeVar

from .authorization import require_context
from .context import TrustedBusinessContext

RecordT = TypeVar("RecordT")
_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")


class RepositoryCapabilityUnavailable(RuntimeError):
    """A required schema or transactional persistence capability is absent."""


class TenantScopedSupabaseReadRepository:
    """Organization-bound read adapter over an injected Supabase-compatible client.

    ``table_name`` and ``id_column`` are explicit deployment configuration and
    must be validated against the reviewed live catalog before construction in
    any environment. Caller filters cannot override the tenant predicate.
    """

    def __init__(
        self,
        *,
        client: Any,
        table_name: str,
        bound_organization_id: str,
        select_columns: Sequence[str],
        row_authorizer: Callable[[TrustedBusinessContext, Any], bool],
        id_column: str = "id",
        row_decoder: Any = None,
        max_page_size: int = 200,
    ) -> None:
        if not callable(getattr(client, "table", None)) or not _IDENTIFIER.fullmatch(table_name or ""):
            raise ValueError("An injected client and safe table identifier are required.")
        if not _IDENTIFIER.fullmatch(id_column or ""):
            raise ValueError("A safe record identifier column is required.")
        if (
            not isinstance(select_columns, (tuple, list))
            or not select_columns
            or any(not isinstance(column, str) or not _IDENTIFIER.fullmatch(column) for column in select_columns)
            or len(set(select_columns)) != len(select_columns)
        ):
            raise ValueError("An explicit, unique column projection is required.")
        required_scope_columns = {id_column, "organization_id", "team_id"}
        if not required_scope_columns.issubset(set(select_columns)):
            raise ValueError("The projection must include identity, organization, and team scope columns.")
        if not isinstance(bound_organization_id, str) or not bound_organization_id.strip():
            raise ValueError("A verified organization binding is required.")
        if not isinstance(max_page_size, int) or not 1 <= max_page_size <= 1000:
            raise ValueError("Page size must be between 1 and 1000.")
        self._client = client
        self._table_name = table_name
        self._organization_id = bound_organization_id
        self._id_column = id_column
        self._select_columns = tuple(select_columns)
        if not callable(row_authorizer):
            raise ValueError("An explicit trusted row-authorization policy is required.")
        self._row_authorizer = row_authorizer
        self._row_decoder = row_decoder or (lambda value: value)
        self._max_page_size = max_page_size

    def _assert_context(self, context: TrustedBusinessContext) -> TrustedBusinessContext:
        ctx = require_context(context)
        if ctx.organization_id != self._organization_id:
            raise PermissionError("Repository organization does not match verified membership.")
        return ctx

    def get(self, *, context: TrustedBusinessContext, record_id: str) -> Optional[RecordT]:
        context = self._assert_context(context)
        if not isinstance(record_id, str) or not record_id.strip():
            raise ValueError("A record identifier is required.")
        response = (
            self._client.table(self._table_name)
            .select(",".join(self._select_columns))
            .eq("organization_id", self._organization_id)
            .eq(self._id_column, record_id)
            .limit(1)
            .execute()
        )
        rows = self._rows(response)
        if not rows:
            return None
        decoded = self._decode(rows[0])
        team_id = decoded.get("team_id") if isinstance(decoded, Mapping) else getattr(decoded, "team_id", None)
        if team_id is not None and not context.can_access_team(str(team_id)):
            return None
        if not self._row_authorizer(context, decoded):
            return None
        return decoded

    def list(
        self,
        *,
        context: TrustedBusinessContext,
        filters: Mapping[str, object],
        limit: int = 100,
    ) -> Sequence[RecordT]:
        context = self._assert_context(context)
        if "organization_id" in filters:
            if filters["organization_id"] != self._organization_id:
                raise ValueError("Caller filters cannot override organization scope.")
        requested_team = filters.get("team_id")
        if requested_team is not None and not context.can_access_team(str(requested_team)):
            raise PermissionError("Requested team is outside verified membership scope.")
        if not isinstance(limit, int) or not 1 <= limit <= self._max_page_size:
            raise ValueError("Requested page size exceeds the configured limit.")
        query = (
            self._client.table(self._table_name)
            .select(",".join(self._select_columns))
            .eq("organization_id", self._organization_id)
        )
        for key, value in filters.items():
            if key == "organization_id":
                continue
            if not _IDENTIFIER.fullmatch(key or ""):
                raise ValueError("A filter name is invalid.")
            query = query.eq(key, value)
        rows = self._rows(query.limit(limit).execute())
        decoded = [self._decode(row) for row in rows]
        # Defense in depth for permissive/misbehaving fake clients and accidental
        # query-builder regressions. Missing tenant fields fail closed as well.
        for row in decoded:
            row_org = row.get("organization_id") if isinstance(row, Mapping) else getattr(row, "organization_id", None)
            if row_org != self._organization_id:
                raise RuntimeError("Database returned a row outside the bound organization.")
            team_id = row.get("team_id") if isinstance(row, Mapping) else getattr(row, "team_id", None)
            if team_id is not None and not context.can_access_team(str(team_id)):
                raise RuntimeError("Database returned a row outside verified team scope.")
        return tuple(row for row in decoded if self._row_authorizer(context, row))

    def _decode(self, row: Any) -> RecordT:
        decoded = self._row_decoder(row)
        row_org = decoded.get("organization_id") if isinstance(decoded, Mapping) else getattr(decoded, "organization_id", None)
        if row_org != self._organization_id:
            raise RuntimeError("Database row is missing or violates tenant ownership.")
        if isinstance(decoded, Mapping):
            has_team_scope = "team_id" in decoded
        else:
            has_team_scope = hasattr(decoded, "team_id")
        if not has_team_scope:
            raise RuntimeError("Database row is missing required team-scope metadata.")
        return decoded

    @staticmethod
    def _rows(response: Any) -> list[Any]:
        if response is None or getattr(response, "error", None) is not None:
            raise RepositoryCapabilityUnavailable("The database read failed.")
        if not hasattr(response, "data") or response.data is None:
            raise RepositoryCapabilityUnavailable("The database read did not return a valid response.")
        if not isinstance(response.data, list):
            raise RepositoryCapabilityUnavailable("The database read returned an invalid row set.")
        return response.data

    def create_idempotently(self, **_kwargs: Any) -> RecordT:
        raise RepositoryCapabilityUnavailable("Tenant-safe atomic create is not approved/configured.")

    def create_child_idempotently(self, **_kwargs: Any) -> RecordT:
        raise RepositoryCapabilityUnavailable("Tenant-safe transactional child creation is not approved/configured.")

    def update_with_history(self, **_kwargs: Any) -> RecordT:
        raise RepositoryCapabilityUnavailable("Atomic tenant update plus history is not approved/configured.")

    def delete_with_history(self, **_kwargs: Any) -> bool:
        raise RepositoryCapabilityUnavailable("Tenant-safe deletion plus audit history is not approved/configured.")

    def append_history(self, **_kwargs: Any) -> None:
        raise RepositoryCapabilityUnavailable("Append-only tenant audit persistence is not approved/configured.")
