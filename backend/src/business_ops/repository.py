"""
Persistence layer for Opportunity Assignment Management.

Provides:
- `InMemoryAssignmentRepository` for isolated development and pytest runs
  without live Supabase credentials.
- `SupabaseAssignmentRepository` targeting the draft tables in
  `migrations/06_business_operations.sql`.
"""

from datetime import date, datetime, timedelta, timezone
import threading
from typing import Dict, List, Optional, Protocol, Tuple
import uuid

from .models import (
    AssignmentAction,
    AssignmentHistoryEntry,
    AssignmentMode,
    AssignmentRecord,
    AssignmentStatus,
    AutomationSettings,
    CommunicationChannel,
    CommunicationMode,
    ContactRecord,
    ConversationRecord,
    ConversationStatus,
    DeliveryStatus,
    MessageDirection,
    MessageKind,
    MessageRecord,
    MessageTemplateRecord,
    OpportunityAutomationOverride,
    TemplateType,
    FollowUpRecord,
    FollowUpConfig,
    FollowUpStatus,
    InternalReminderRecord,
    EscalationRecord,
    DealRecord,
    DealStageHistoryEntry,
    DealOwnershipHistoryEntry,
    DealActivity,
    DealNote,
    DealStage,
    DealStatus,
    ProposalRecord,
    ProposalVersionRecord,
    PricingLineItemRecord,
    PricingApprovalRecord,
    NegotiationRecord,
    CounterofferRecord,
    ProposalAuditRecord,
    ProposalStatus,
)


class RepositoryInvariantError(RuntimeError):
    """Raised when a persistence invariant (e.g. single current owner) is violated."""


class AssignmentRepositoryProtocol(Protocol):
    """Persistence contract for assignments, collaborators, history, and cursor."""

    def get_current_assignment(self, project_id: str) -> Optional[AssignmentRecord]:
        ...

    def list_assignments(
        self,
        project_id: Optional[str] = None,
        assigned_to: Optional[str] = None,
        status: Optional[AssignmentStatus] = None,
        queued_only: bool = False,
        current_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[AssignmentRecord], int, int, int]:
        ...

    def list_project_assignments(self, project_id: str) -> List[AssignmentRecord]:
        ...

    def transition_current_assignment(
        self,
        project_id: str,
        new_record: AssignmentRecord,
        close_status: Optional[AssignmentStatus] = None,
        ended_at: Optional[datetime] = None,
    ) -> AssignmentRecord:
        ...

    def get_collaborators(self, project_id: str) -> List[str]:
        ...

    def add_collaborator(
        self,
        project_id: str,
        user_id: str,
        added_by: Optional[str] = None,
    ) -> List[str]:
        ...

    def remove_collaborator(self, project_id: str, user_id: str) -> List[str]:
        ...

    def append_history(
        self, entry: AssignmentHistoryEntry
    ) -> AssignmentHistoryEntry:
        ...

    def list_history(self, project_id: str) -> List[AssignmentHistoryEntry]:
        ...

    def get_last_round_robin_user_id(self) -> Optional[str]:
        ...

    def set_last_round_robin_user_id(self, user_id: str) -> None:
        ...


class InMemoryAssignmentRepository:
    """Thread-safe in-memory store enforcing single-current-owner invariants."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._assignments: List[AssignmentRecord] = []
        self._collaborators: Dict[str, List[str]] = {}
        self._history: List[AssignmentHistoryEntry] = []
        self._last_round_robin_user_id: Optional[str] = None

    def _with_collaborators(self, record: AssignmentRecord) -> AssignmentRecord:
        collabs = list(self._collaborators.get(record.project_id, []))
        return record.model_copy(update={"collaborator_ids": collabs})

    def get_current_assignment(self, project_id: str) -> Optional[AssignmentRecord]:
        with self._lock:
            current_rows = [
                row
                for row in self._assignments
                if row.project_id == project_id and row.is_current
            ]
            if len(current_rows) > 1:
                raise RepositoryInvariantError(
                    f"Multiple current assignments detected for project '{project_id}'."
                )
            if not current_rows:
                return None
            return self._with_collaborators(current_rows[0])

    def list_assignments(
        self,
        project_id: Optional[str] = None,
        assigned_to: Optional[str] = None,
        status: Optional[AssignmentStatus] = None,
        queued_only: bool = False,
        current_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[AssignmentRecord], int, int, int]:
        with self._lock:
            current_rows = [row for row in self._assignments if row.is_current]
            active_count = sum(
                1 for row in current_rows if row.status == AssignmentStatus.ACTIVE
            )
            queued_count = sum(
                1 for row in current_rows if row.status == AssignmentStatus.QUEUED
            )

            filtered = list(self._assignments)
            if current_only:
                filtered = [row for row in filtered if row.is_current]
            if project_id is not None:
                filtered = [row for row in filtered if row.project_id == project_id]
            if assigned_to is not None:
                filtered = [row for row in filtered if row.assigned_to == assigned_to]
            if queued_only:
                filtered = [
                    row for row in filtered if row.status == AssignmentStatus.QUEUED
                ]
            elif status is not None:
                filtered = [row for row in filtered if row.status == status]

            filtered.sort(key=lambda r: r.assigned_at, reverse=True)
            total = len(filtered)
            page = [
                self._with_collaborators(row)
                for row in filtered[offset : offset + limit]
            ]
            return page, total, active_count, queued_count

    def list_project_assignments(self, project_id: str) -> List[AssignmentRecord]:
        with self._lock:
            rows = [
                self._with_collaborators(row)
                for row in self._assignments
                if row.project_id == project_id
            ]
            rows.sort(key=lambda r: r.assigned_at, reverse=True)
            return rows

    def transition_current_assignment(
        self,
        project_id: str,
        new_record: AssignmentRecord,
        close_status: Optional[AssignmentStatus] = None,
        ended_at: Optional[datetime] = None,
    ) -> AssignmentRecord:
        with self._lock:
            existing_current_indices = [
                idx
                for idx, row in enumerate(self._assignments)
                if row.project_id == project_id and row.is_current
            ]
            if len(existing_current_indices) > 1:
                raise RepositoryInvariantError(
                    f"Multiple current assignments detected for project '{project_id}'."
                )

            if existing_current_indices:
                if close_status is None:
                    raise RepositoryInvariantError(
                        f"Current assignment already exists for project '{project_id}'."
                    )
                idx = existing_current_indices[0]
                old_row = self._assignments[idx]
                self._assignments[idx] = old_row.model_copy(
                    update={
                        "is_current": False,
                        "status": close_status,
                        "ended_at": ended_at or datetime.now(timezone.utc),
                    }
                )

            if not new_record.is_current:
                raise RepositoryInvariantError(
                    "Newly created current assignment must have is_current=True."
                )

            # Enforce single-current-owner invariant right before append.
            if any(
                row.project_id == project_id and row.is_current
                for row in self._assignments
            ):
                raise RepositoryInvariantError(
                    f"Current assignment already exists for project '{project_id}'."
                )

            stored = new_record.model_copy(deep=True)
            self._assignments.append(stored)
            return self._with_collaborators(stored)

    def get_collaborators(self, project_id: str) -> List[str]:
        with self._lock:
            return list(self._collaborators.get(project_id, []))

    def add_collaborator(
        self,
        project_id: str,
        user_id: str,
        added_by: Optional[str] = None,
    ) -> List[str]:
        with self._lock:
            collabs = self._collaborators.setdefault(project_id, [])
            if user_id in collabs:
                raise RepositoryInvariantError(
                    f"User '{user_id}' is already a collaborator on project '{project_id}'."
                )
            collabs.append(user_id)
            return list(collabs)

    def remove_collaborator(self, project_id: str, user_id: str) -> List[str]:
        with self._lock:
            collabs = self._collaborators.get(project_id, [])
            if user_id not in collabs:
                raise RepositoryInvariantError(
                    f"User '{user_id}' is not a collaborator on project '{project_id}'."
                )
            collabs.remove(user_id)
            return list(collabs)

    def append_history(
        self, entry: AssignmentHistoryEntry
    ) -> AssignmentHistoryEntry:
        with self._lock:
            stored = entry.model_copy(deep=True)
            self._history.append(stored)
            return stored.model_copy(deep=True)

    def list_history(self, project_id: str) -> List[AssignmentHistoryEntry]:
        with self._lock:
            rows = [
                entry.model_copy(deep=True)
                for entry in self._history
                if entry.project_id == project_id
            ]
            rows.sort(key=lambda e: e.created_at, reverse=True)
            return rows

    def get_last_round_robin_user_id(self) -> Optional[str]:
        with self._lock:
            return self._last_round_robin_user_id

    def set_last_round_robin_user_id(self, user_id: str) -> None:
        with self._lock:
            self._last_round_robin_user_id = user_id


class SupabaseAssignmentRepository:
    """
    Supabase-backed persistence repository for Member 4 Assignment Management.

    Targets tables defined in `migrations/06_business_operations.sql` and should
    be enabled only after Member 1 / Project Owner apply that migration.
    """

    def __init__(self, client) -> None:
        self.client = client

    @staticmethod
    def _row_to_assignment(
        row: dict, collaborator_ids: Optional[List[str]] = None
    ) -> AssignmentRecord:
        return AssignmentRecord(
            id=str(row["id"]),
            project_id=str(row["project_id"]),
            assigned_to=str(row["assigned_to"]) if row.get("assigned_to") else None,
            assigned_to_name=row.get("assigned_to_name"),
            assigned_by=str(row["assigned_by"]) if row.get("assigned_by") else None,
            assigned_by_name=row.get("assigned_by_name"),
            assignment_mode=AssignmentMode(row["assignment_mode"]),
            status=AssignmentStatus(row["status"]),
            is_current=bool(row.get("is_current", True)),
            collaborator_ids=list(collaborator_ids or []),
            reason=row.get("reason"),
            assigned_at=row["assigned_at"],
            ended_at=row.get("ended_at"),
        )

    def get_collaborators(self, project_id: str) -> List[str]:
        resp = (
            self.client.table("opportunity_collaborators")
            .select("user_id")
            .eq("project_id", project_id)
            .order("added_at", desc=False)
            .execute()
        )
        return [str(r["user_id"]) for r in (resp.data or []) if r.get("user_id")]

    def get_current_assignment(self, project_id: str) -> Optional[AssignmentRecord]:
        resp = (
            self.client.table("opportunity_assignments")
            .select("*")
            .eq("project_id", project_id)
            .eq("is_current", True)
            .execute()
        )
        rows = resp.data or []
        if len(rows) > 1:
            raise RepositoryInvariantError(
                f"Multiple current assignments detected for project '{project_id}'."
            )
        if not rows:
            return None
        return self._row_to_assignment(rows[0], self.get_collaborators(project_id))

    def list_assignments(
        self,
        project_id: Optional[str] = None,
        assigned_to: Optional[str] = None,
        status: Optional[AssignmentStatus] = None,
        queued_only: bool = False,
        current_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[AssignmentRecord], int, int, int]:
        active_resp = (
            self.client.table("opportunity_assignments")
            .select("id", count="exact")
            .eq("is_current", True)
            .eq("status", AssignmentStatus.ACTIVE.value)
            .execute()
        )
        queued_resp = (
            self.client.table("opportunity_assignments")
            .select("id", count="exact")
            .eq("is_current", True)
            .eq("status", AssignmentStatus.QUEUED.value)
            .execute()
        )

        query = self.client.table("opportunity_assignments").select("*", count="exact")
        if current_only:
            query = query.eq("is_current", True)
        if project_id is not None:
            query = query.eq("project_id", project_id)
        if assigned_to is not None:
            query = query.eq("assigned_to", assigned_to)
        if queued_only:
            query = query.eq("status", AssignmentStatus.QUEUED.value)
        elif status is not None:
            query = query.eq("status", status.value)

        query = query.order("assigned_at", desc=True).range(offset, offset + limit - 1)
        resp = query.execute()
        rows = resp.data or []
        records = [
            self._row_to_assignment(r, self.get_collaborators(str(r["project_id"])))
            for r in rows
        ]
        total = resp.count if resp.count is not None else len(records)
        return (
            records,
            total,
            active_resp.count or 0,
            queued_resp.count or 0,
        )

    def list_project_assignments(self, project_id: str) -> List[AssignmentRecord]:
        resp = (
            self.client.table("opportunity_assignments")
            .select("*")
            .eq("project_id", project_id)
            .order("assigned_at", desc=True)
            .execute()
        )
        collabs = self.get_collaborators(project_id)
        return [self._row_to_assignment(r, collabs) for r in (resp.data or [])]

    def transition_current_assignment(
        self,
        project_id: str,
        new_record: AssignmentRecord,
        close_status: Optional[AssignmentStatus] = None,
        ended_at: Optional[datetime] = None,
    ) -> AssignmentRecord:
        current = self.get_current_assignment(project_id)
        if current is not None:
            if close_status is None:
                raise RepositoryInvariantError(
                    f"Current assignment already exists for project '{project_id}'."
                )
            (
                self.client.table("opportunity_assignments")
                .update(
                    {
                        "is_current": False,
                        "status": close_status.value,
                        "ended_at": (ended_at or datetime.now(timezone.utc)).isoformat(),
                    }
                )
                .eq("id", current.id)
                .eq("is_current", True)
                .execute()
            )

        payload = {
            "id": new_record.id or str(uuid.uuid4()),
            "project_id": project_id,
            "assigned_to": new_record.assigned_to,
            "assigned_by": new_record.assigned_by,
            "assignment_mode": new_record.assignment_mode.value,
            "status": new_record.status.value,
            "is_current": True,
            "reason": new_record.reason,
            "assigned_at": new_record.assigned_at.isoformat(),
            "ended_at": None,
        }
        try:
            resp = (
                self.client.table("opportunity_assignments")
                .insert(payload)
                .execute()
            )
        except Exception as exc:
            if "23505" in str(exc) or "uq_opportunity_assignments_one_current" in str(
                exc
            ):
                raise RepositoryInvariantError(
                    f"Concurrent current assignment conflict for project '{project_id}'."
                ) from exc
            raise

        created = (resp.data or [payload])[0]
        return self._row_to_assignment(created, self.get_collaborators(project_id))

    def add_collaborator(
        self,
        project_id: str,
        user_id: str,
        added_by: Optional[str] = None,
    ) -> List[str]:
        try:
            (
                self.client.table("opportunity_collaborators")
                .insert(
                    {
                        "project_id": project_id,
                        "user_id": user_id,
                        "added_by": added_by,
                    }
                )
                .execute()
            )
        except Exception as exc:
            if "23505" in str(exc) or "unique" in str(exc).lower():
                raise RepositoryInvariantError(
                    f"User '{user_id}' is already a collaborator on project '{project_id}'."
                ) from exc
            raise
        return self.get_collaborators(project_id)

    def remove_collaborator(self, project_id: str, user_id: str) -> List[str]:
        resp = (
            self.client.table("opportunity_collaborators")
            .delete()
            .eq("project_id", project_id)
            .eq("user_id", user_id)
            .execute()
        )
        if not resp.data:
            raise RepositoryInvariantError(
                f"User '{user_id}' is not a collaborator on project '{project_id}'."
            )
        return self.get_collaborators(project_id)

    def append_history(
        self, entry: AssignmentHistoryEntry
    ) -> AssignmentHistoryEntry:
        payload = {
            "id": entry.id,
            "assignment_id": entry.assignment_id,
            "project_id": entry.project_id,
            "action": entry.action.value,
            "from_user_id": entry.from_user_id,
            "to_user_id": entry.to_user_id,
            "actor_user_id": entry.actor_user_id,
            "details": entry.details,
            "created_at": entry.created_at.isoformat(),
        }
        self.client.table("assignment_history").insert(payload).execute()
        return entry

    def list_history(self, project_id: str) -> List[AssignmentHistoryEntry]:
        resp = (
            self.client.table("assignment_history")
            .select("*")
            .eq("project_id", project_id)
            .order("created_at", desc=True)
            .execute()
        )
        return [
            AssignmentHistoryEntry(
                id=str(row["id"]),
                assignment_id=(
                    str(row["assignment_id"]) if row.get("assignment_id") else None
                ),
                project_id=str(row["project_id"]),
                action=AssignmentAction(row["action"]),
                from_user_id=(
                    str(row["from_user_id"]) if row.get("from_user_id") else None
                ),
                to_user_id=str(row["to_user_id"]) if row.get("to_user_id") else None,
                actor_user_id=(
                    str(row["actor_user_id"]) if row.get("actor_user_id") else None
                ),
                details=row.get("details"),
                created_at=row["created_at"],
            )
            for row in (resp.data or [])
        ]

    def get_last_round_robin_user_id(self) -> Optional[str]:
        resp = (
            self.client.table("assignment_round_robin_state")
            .select("last_assigned_user_id")
            .eq("cursor_key", "default")
            .execute()
        )
        rows = resp.data or []
        if not rows or not rows[0].get("last_assigned_user_id"):
            return None
        return str(rows[0]["last_assigned_user_id"])

    def set_last_round_robin_user_id(self, user_id: str) -> None:
        (
            self.client.table("assignment_round_robin_state")
            .upsert(
                {
                    "cursor_key": "default",
                    "last_assigned_user_id": user_id,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                on_conflict="cursor_key",
            )
            .execute()
        )


# ============================================================
# COMMUNICATION & OUTREACH REPOSITORY (PROMPT 3)
# ============================================================


class CommunicationRepositoryProtocol(Protocol):
    """Persistence contract for contacts, templates, automation, and messages."""

    def create_contact(self, contact: ContactRecord) -> ContactRecord:
        ...

    def get_contact(self, contact_id: str) -> Optional[ContactRecord]:
        ...

    def list_contacts(
        self,
        *,
        project_id: Optional[str] = None,
        verified_only: bool = False,
        opted_out: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[ContactRecord], int]:
        ...

    def update_contact(self, contact: ContactRecord) -> ContactRecord:
        ...

    def get_automation_settings(self) -> AutomationSettings:
        ...

    def save_automation_settings(
        self, settings: AutomationSettings
    ) -> AutomationSettings:
        ...

    def get_opportunity_override(
        self, project_id: str
    ) -> Optional[OpportunityAutomationOverride]:
        ...

    def save_opportunity_override(
        self, override: OpportunityAutomationOverride
    ) -> OpportunityAutomationOverride:
        ...

    def create_template(
        self, template: MessageTemplateRecord
    ) -> MessageTemplateRecord:
        ...

    def get_template(self, template_id: str) -> Optional[MessageTemplateRecord]:
        ...

    def list_templates(
        self,
        *,
        template_type: Optional[TemplateType] = None,
        active_only: bool = False,
    ) -> List[MessageTemplateRecord]:
        ...

    def update_template(
        self, template: MessageTemplateRecord
    ) -> MessageTemplateRecord:
        ...

    def get_conversation(
        self, conversation_id: str
    ) -> Optional[ConversationRecord]:
        ...

    def get_conversation_by_project_and_contact(
        self, project_id: str, contact_id: str
    ) -> Optional[ConversationRecord]:
        ...

    def create_conversation(
        self, conversation: ConversationRecord
    ) -> ConversationRecord:
        ...

    def update_conversation(
        self, conversation: ConversationRecord
    ) -> ConversationRecord:
        ...

    def list_conversations(
        self,
        *,
        project_id: Optional[str] = None,
        owner_user_id: Optional[str] = None,
        status: Optional[ConversationStatus] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[ConversationRecord], int]:
        ...

    def find_message_by_idempotency_key(
        self, project_id: str, idempotency_key: str
    ) -> Optional[MessageRecord]:
        ...

    def has_initial_outreach(self, project_id: str, contact_id: str) -> bool:
        ...

    def create_message(self, message: MessageRecord) -> MessageRecord:
        ...

    def list_messages(self, conversation_id: str) -> List[MessageRecord]:
        ...

    def count_outbound_sent_on_date(self, target_date: date) -> int:
        ...


class InMemoryCommunicationRepository:
    """Thread-safe in-memory persistence for outreach and communication."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._contacts: Dict[str, ContactRecord] = {}
        self._automation_settings = AutomationSettings(
            communication_mode=CommunicationMode.MANUAL,
            automatic_sending_enabled=False,
            global_paused=False,
            permitted_channels=[
                CommunicationChannel.MANUAL,
                CommunicationChannel.EMAIL,
                CommunicationChannel.PLATFORM,
            ],
            daily_sending_limit=20,
            updated_at=datetime.now(timezone.utc),
        )
        self._opportunity_overrides: Dict[str, OpportunityAutomationOverride] = {}
        self._templates: Dict[str, MessageTemplateRecord] = {}
        self._conversations: Dict[str, ConversationRecord] = {}
        self._messages: List[MessageRecord] = []
        self._follow_ups: Dict[str, FollowUpRecord] = {}
        self._follow_up_configs: Dict[str, FollowUpConfig] = {}
        self._reminders: Dict[str, InternalReminderRecord] = {}
        self._escalations: Dict[str, EscalationRecord] = {}
        self._deals: Dict[str, DealRecord] = {}
        self._deal_stage_history: Dict[str, List[DealStageHistoryEntry]] = {}
        self._deal_ownership_history: Dict[str, List[DealOwnershipHistoryEntry]] = {}
        self._deal_activities: Dict[str, List[DealActivity]] = {}
        self._deal_notes: Dict[str, List[DealNote]] = {}
        self._proposals: Dict[str, ProposalRecord] = {}
        self._proposal_versions: Dict[str, List[ProposalVersionRecord]] = {}
        self._pricing_lines: Dict[str, List[PricingLineItemRecord]] = {}
        self._pricing_approvals: Dict[str, List[PricingApprovalRecord]] = {}
        self._negotiations: Dict[str, NegotiationRecord] = {}
        self._counteroffers: Dict[str, CounterofferRecord] = {}
        self._proposal_audit: List[ProposalAuditRecord] = []

    @staticmethod
    def _contact_conflicts(
        candidate: ContactRecord, existing: ContactRecord
    ) -> Optional[str]:
        if candidate.id == existing.id or candidate.project_id != existing.project_id:
            return None
        if (
            candidate.email
            and existing.email
            and candidate.email.strip().lower() == existing.email.strip().lower()
        ):
            return (
                f"A contact with email '{candidate.email}' already exists for "
                f"project '{candidate.project_id}'."
            )
        if (
            candidate.platform_handle
            and existing.platform_handle
            and candidate.platform_handle.strip().lower()
            == existing.platform_handle.strip().lower()
            and (candidate.platform_key or "").strip().lower()
            == (existing.platform_key or "").strip().lower()
        ):
            return (
                f"A contact with handle '{candidate.platform_handle}' already "
                f"exists for project '{candidate.project_id}'."
            )
        return None

    def create_contact(self, contact: ContactRecord) -> ContactRecord:
        with self._lock:
            for existing in self._contacts.values():
                conflict = self._contact_conflicts(contact, existing)
                if conflict:
                    raise RepositoryInvariantError(conflict)
            stored = contact.model_copy(deep=True)
            self._contacts[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_contact(self, contact_id: str) -> Optional[ContactRecord]:
        with self._lock:
            contact = self._contacts.get(contact_id)
            return contact.model_copy(deep=True) if contact else None

    def list_contacts(
        self,
        *,
        project_id: Optional[str] = None,
        verified_only: bool = False,
        opted_out: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[ContactRecord], int]:
        with self._lock:
            rows = list(self._contacts.values())
            if project_id is not None:
                rows = [r for r in rows if r.project_id == project_id]
            if verified_only:
                rows = [r for r in rows if r.is_verified]
            if opted_out is not None:
                rows = [r for r in rows if r.opted_out is opted_out]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            total = len(rows)
            return [r.model_copy(deep=True) for r in rows[offset : offset + limit]], total

    def update_contact(self, contact: ContactRecord) -> ContactRecord:
        with self._lock:
            if contact.id not in self._contacts:
                raise RepositoryInvariantError(f"Contact '{contact.id}' not found.")
            for existing in self._contacts.values():
                conflict = self._contact_conflicts(contact, existing)
                if conflict:
                    raise RepositoryInvariantError(conflict)
            stored = contact.model_copy(deep=True)
            self._contacts[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_automation_settings(self) -> AutomationSettings:
        with self._lock:
            return self._automation_settings.model_copy(deep=True)

    def save_automation_settings(
        self, settings: AutomationSettings
    ) -> AutomationSettings:
        with self._lock:
            self._automation_settings = settings.model_copy(deep=True)
            return self._automation_settings.model_copy(deep=True)

    def get_opportunity_override(
        self, project_id: str
    ) -> Optional[OpportunityAutomationOverride]:
        with self._lock:
            override = self._opportunity_overrides.get(project_id)
            return override.model_copy(deep=True) if override else None

    def save_opportunity_override(
        self, override: OpportunityAutomationOverride
    ) -> OpportunityAutomationOverride:
        with self._lock:
            stored = override.model_copy(deep=True)
            self._opportunity_overrides[stored.project_id] = stored
            return stored.model_copy(deep=True)

    def create_template(
        self, template: MessageTemplateRecord
    ) -> MessageTemplateRecord:
        with self._lock:
            if any(
                t.name.strip().lower() == template.name.strip().lower()
                for t in self._templates.values()
            ):
                raise RepositoryInvariantError(
                    f"Template named '{template.name}' already exists."
                )
            stored = template.model_copy(deep=True)
            self._templates[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_template(self, template_id: str) -> Optional[MessageTemplateRecord]:
        with self._lock:
            tpl = self._templates.get(template_id)
            return tpl.model_copy(deep=True) if tpl else None

    def list_templates(
        self,
        *,
        template_type: Optional[TemplateType] = None,
        active_only: bool = False,
    ) -> List[MessageTemplateRecord]:
        with self._lock:
            rows = list(self._templates.values())
            if template_type is not None:
                rows = [r for r in rows if r.template_type == template_type]
            if active_only:
                rows = [r for r in rows if r.is_active]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return [r.model_copy(deep=True) for r in rows]

    def update_template(
        self, template: MessageTemplateRecord
    ) -> MessageTemplateRecord:
        with self._lock:
            if template.id not in self._templates:
                raise RepositoryInvariantError(f"Template '{template.id}' not found.")
            if any(
                t.id != template.id
                and t.name.strip().lower() == template.name.strip().lower()
                for t in self._templates.values()
            ):
                raise RepositoryInvariantError(
                    f"Template named '{template.name}' already exists."
                )
            stored = template.model_copy(deep=True)
            self._templates[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_conversation(
        self, conversation_id: str
    ) -> Optional[ConversationRecord]:
        with self._lock:
            conv = self._conversations.get(conversation_id)
            return conv.model_copy(deep=True) if conv else None

    def get_conversation_by_project_and_contact(
        self, project_id: str, contact_id: str
    ) -> Optional[ConversationRecord]:
        with self._lock:
            for conv in self._conversations.values():
                if conv.project_id == project_id and conv.contact_id == contact_id:
                    return conv.model_copy(deep=True)
            return None

    def create_conversation(
        self, conversation: ConversationRecord
    ) -> ConversationRecord:
        with self._lock:
            existing = self.get_conversation_by_project_and_contact(
                conversation.project_id, conversation.contact_id
            )
            if existing is not None:
                raise RepositoryInvariantError(
                    f"Conversation already exists for project '{conversation.project_id}' "
                    f"and contact '{conversation.contact_id}'."
                )
            stored = conversation.model_copy(deep=True)
            self._conversations[stored.id] = stored
            return stored.model_copy(deep=True)

    def update_conversation(
        self, conversation: ConversationRecord
    ) -> ConversationRecord:
        with self._lock:
            if conversation.id not in self._conversations:
                raise RepositoryInvariantError(
                    f"Conversation '{conversation.id}' not found."
                )
            stored = conversation.model_copy(deep=True)
            self._conversations[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_conversations(
        self,
        *,
        project_id: Optional[str] = None,
        owner_user_id: Optional[str] = None,
        status: Optional[ConversationStatus] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[ConversationRecord], int]:
        with self._lock:
            rows = list(self._conversations.values())
            if project_id is not None:
                rows = [r for r in rows if r.project_id == project_id]
            if owner_user_id is not None:
                rows = [r for r in rows if r.owner_user_id == owner_user_id]
            if status is not None:
                rows = [r for r in rows if r.status == status]
            rows.sort(key=lambda r: r.updated_at, reverse=True)
            total = len(rows)
            return [r.model_copy(deep=True) for r in rows[offset : offset + limit]], total

    def find_message_by_idempotency_key(
        self, project_id: str, idempotency_key: str
    ) -> Optional[MessageRecord]:
        with self._lock:
            for msg in self._messages:
                if (
                    msg.project_id == project_id
                    and msg.idempotency_key == idempotency_key
                ):
                    return msg.model_copy(deep=True)
            return None

    def has_initial_outreach(self, project_id: str, contact_id: str) -> bool:
        with self._lock:
            sent_states = {
                DeliveryStatus.DRY_RUN_SENT,
                DeliveryStatus.SENT,
                DeliveryStatus.DELIVERED,
                DeliveryStatus.MANUAL_SENT,
                DeliveryStatus.MANUAL_PENDING,
            }
            return any(
                msg.project_id == project_id
                and msg.contact_id == contact_id
                and msg.direction == MessageDirection.OUTBOUND
                and msg.message_kind == MessageKind.INTRODUCTION
                and msg.delivery_status in sent_states
                for msg in self._messages
            )

    def create_message(self, message: MessageRecord) -> MessageRecord:
        with self._lock:
            if message.idempotency_key:
                existing = self.find_message_by_idempotency_key(
                    message.project_id, message.idempotency_key
                )
                if existing is not None:
                    raise RepositoryInvariantError(
                        f"Duplicate idempotency_key '{message.idempotency_key}' "
                        f"for project '{message.project_id}'."
                    )
            stored = message.model_copy(deep=True)
            self._messages.append(stored)
            return stored.model_copy(deep=True)

    def list_messages(self, conversation_id: str) -> List[MessageRecord]:
        with self._lock:
            rows = [
                msg.model_copy(deep=True)
                for msg in self._messages
                if msg.conversation_id == conversation_id
            ]
            rows.sort(key=lambda m: m.created_at)
            return rows

    def count_outbound_sent_on_date(self, target_date: date) -> int:
        with self._lock:
            counted_statuses = {
                DeliveryStatus.DRY_RUN_SENT,
                DeliveryStatus.SENT,
                DeliveryStatus.DELIVERED,
            }
            count = 0
            for msg in self._messages:
                if (
                    msg.direction == MessageDirection.OUTBOUND
                    and msg.delivery_status in counted_statuses
                ):
                    ts = msg.sent_at or msg.created_at
                    if ts.astimezone(timezone.utc).date() == target_date:
                        count += 1
            return count

    def create_follow_up(self, follow_up: FollowUpRecord) -> FollowUpRecord:
        with self._lock:
            if follow_up.idempotency_key:
                existing = self.find_follow_up_by_idempotency_key(
                    follow_up.project_id, follow_up.idempotency_key
                )
                if existing is not None:
                    raise RepositoryInvariantError(
                        f"Duplicate follow-up idempotency_key '{follow_up.idempotency_key}'."
                    )
            for existing in self._follow_ups.values():
                if (
                    existing.project_id == follow_up.project_id
                    and existing.contact_id == follow_up.contact_id
                    and existing.stage == follow_up.stage
                    and existing.status in {
                        FollowUpStatus.PENDING,
                        FollowUpStatus.DUE,
                    }
                ):
                    raise RepositoryInvariantError(
                        f"An active follow-up already exists for project "
                        f"'{follow_up.project_id}', contact '{follow_up.contact_id}', "
                        f"stage '{follow_up.stage}'."
                    )
            stored = follow_up.model_copy(deep=True)
            self._follow_ups[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_follow_up(self, follow_up_id: str) -> Optional[FollowUpRecord]:
        with self._lock:
            row = self._follow_ups.get(follow_up_id)
            return row.model_copy(deep=True) if row else None

    def find_follow_up_by_idempotency_key(
        self, project_id: str, idempotency_key: str
    ) -> Optional[FollowUpRecord]:
        with self._lock:
            for row in self._follow_ups.values():
                if row.project_id == project_id and row.idempotency_key == idempotency_key:
                    return row.model_copy(deep=True)
            return None

    def update_follow_up(self, follow_up: FollowUpRecord) -> FollowUpRecord:
        with self._lock:
            if follow_up.id not in self._follow_ups:
                raise RepositoryInvariantError(f"Follow-up '{follow_up.id}' not found.")
            stored = follow_up.model_copy(deep=True)
            self._follow_ups[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_follow_ups(
        self,
        *,
        project_id: Optional[str] = None,
        contact_id: Optional[str] = None,
        status: Optional[FollowUpStatus] = None,
        overdue_only: bool = False,
        upcoming_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[FollowUpRecord], int]:
        with self._lock:
            now = datetime.now(timezone.utc)
            rows = list(self._follow_ups.values())
            if project_id:
                rows = [r for r in rows if r.project_id == project_id]
            if contact_id:
                rows = [r for r in rows if r.contact_id == contact_id]
            if status:
                rows = [r for r in rows if r.status == status]
            if overdue_only:
                rows = [
                    r for r in rows
                    if r.status in {FollowUpStatus.PENDING, FollowUpStatus.DUE, FollowUpStatus.FAILED}
                    and r.due_at.astimezone(timezone.utc) < now
                ]
            if upcoming_only:
                rows = [
                    r for r in rows
                    if r.status in {FollowUpStatus.PENDING, FollowUpStatus.DUE}
                    and r.due_at.astimezone(timezone.utc) >= now
                ]
            rows.sort(key=lambda r: r.due_at)
            total = len(rows)
            return [r.model_copy(deep=True) for r in rows[offset:offset + limit]], total

    def get_follow_up_config(self, project_id: str) -> Optional[FollowUpConfig]:
        with self._lock:
            row = self._follow_up_configs.get(project_id)
            return row.model_copy(deep=True) if row else None

    def save_follow_up_config(self, config: FollowUpConfig) -> FollowUpConfig:
        with self._lock:
            stored = config.model_copy(deep=True)
            self._follow_up_configs[stored.project_id] = stored
            return stored.model_copy(deep=True)

    def create_reminder(self, reminder: InternalReminderRecord) -> InternalReminderRecord:
        with self._lock:
            stored = reminder.model_copy(deep=True)
            self._reminders[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_reminders(
        self,
        *,
        responsible_user_id: Optional[str] = None,
        unread_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[InternalReminderRecord], int]:
        with self._lock:
            rows = list(self._reminders.values())
            if responsible_user_id:
                rows = [r for r in rows if r.responsible_user_id in (None, responsible_user_id)]
            if unread_only:
                rows = [r for r in rows if not r.is_read]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            total = len(rows)
            return [r.model_copy(deep=True) for r in rows[offset:offset + limit]], total

    def create_escalation(self, escalation: EscalationRecord) -> EscalationRecord:
        with self._lock:
            for existing in self._escalations.values():
                if (
                    existing.reason == escalation.reason
                    and existing.project_id == escalation.project_id
                    and existing.follow_up_id == escalation.follow_up_id
                    and existing.status.value != "resolved"
                ):
                    raise RepositoryInvariantError(
                        "A duplicate active escalation already exists for this issue."
                    )
            stored = escalation.model_copy(deep=True)
            self._escalations[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_escalation(self, escalation_id: str) -> Optional[EscalationRecord]:
        with self._lock:
            row = self._escalations.get(escalation_id)
            return row.model_copy(deep=True) if row else None

    def update_escalation(self, escalation: EscalationRecord) -> EscalationRecord:
        with self._lock:
            if escalation.id not in self._escalations:
                raise RepositoryInvariantError(f"Escalation '{escalation.id}' not found.")
            stored = escalation.model_copy(deep=True)
            self._escalations[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_escalations(
        self,
        *,
        project_id: Optional[str] = None,
        active_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[EscalationRecord], int]:
        with self._lock:
            rows = list(self._escalations.values())
            if project_id:
                rows = [r for r in rows if r.project_id == project_id]
            if active_only:
                rows = [r for r in rows if r.status.value != "resolved"]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            total = len(rows)
            return [r.model_copy(deep=True) for r in rows[offset:offset + limit]], total

    def find_deal_by_idempotency_key(
        self, idempotency_key: str
    ) -> Optional[DealRecord]:
        with self._lock:
            for deal in self._deals.values():
                if deal.idempotency_key == idempotency_key:
                    return deal.model_copy(deep=True)
            return None

    def find_active_deal(
        self, project_id: str, contact_id: str
    ) -> Optional[DealRecord]:
        with self._lock:
            for deal in self._deals.values():
                if (
                    deal.project_id == project_id
                    and deal.contact_id == contact_id
                    and deal.status in {DealStatus.OPEN, DealStatus.ON_HOLD}
                ):
                    return deal.model_copy(deep=True)
            return None

    def create_deal(self, deal: DealRecord) -> DealRecord:
        with self._lock:
            if deal.idempotency_key:
                replay = self.find_deal_by_idempotency_key(deal.idempotency_key)
                if replay is not None:
                    return replay
            if self.find_active_deal(deal.project_id, deal.contact_id) is not None:
                raise RepositoryInvariantError(
                    "An active deal already exists for this opportunity and client."
                )
            stored = deal.model_copy(deep=True)
            self._deals[stored.id] = stored
            self._deal_stage_history[stored.id] = []
            self._deal_ownership_history[stored.id] = []
            self._deal_activities[stored.id] = []
            self._deal_notes[stored.id] = []
            return stored.model_copy(deep=True)

    def get_deal(self, deal_id: str) -> Optional[DealRecord]:
        with self._lock:
            deal = self._deals.get(deal_id)
            return deal.model_copy(deep=True) if deal else None

    def update_deal(self, deal: DealRecord) -> DealRecord:
        with self._lock:
            if deal.id not in self._deals:
                raise RepositoryInvariantError(f"Deal '{deal.id}' not found.")
            stored = deal.model_copy(deep=True)
            self._deals[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_deals(
        self,
        *,
        owner_user_id: Optional[str] = None,
        stage: Optional[DealStage] = None,
        status: Optional[DealStatus] = None,
        open_only: bool = False,
        closed_only: bool = False,
        won_only: bool = False,
        lost_only: bool = False,
        on_hold_only: bool = False,
        overdue_next_action: bool = False,
        closing_soon: bool = False,
        search: Optional[str] = None,
        client_search: Optional[str] = None,
        project_id: Optional[str] = None,
        created_from: Optional[datetime] = None,
        created_to: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[DealRecord], int]:
        with self._lock:
            now = datetime.now(timezone.utc)
            rows = list(self._deals.values())
            if owner_user_id:
                rows = [r for r in rows if r.owner_user_id == owner_user_id]
            if stage:
                rows = [r for r in rows if r.stage == stage]
            if status:
                rows = [r for r in rows if r.status == status]
            if open_only:
                rows = [r for r in rows if r.status in {DealStatus.OPEN, DealStatus.ON_HOLD}]
            if closed_only:
                rows = [r for r in rows if r.status in {DealStatus.WON, DealStatus.LOST}]
            if won_only:
                rows = [r for r in rows if r.status == DealStatus.WON]
            if lost_only:
                rows = [r for r in rows if r.status == DealStatus.LOST]
            if on_hold_only:
                rows = [r for r in rows if r.status == DealStatus.ON_HOLD]
            if overdue_next_action:
                rows = [
                    r for r in rows
                    if r.next_action_due_at is not None
                    and r.next_action_due_at.astimezone(timezone.utc) < now
                    and r.status in {DealStatus.OPEN, DealStatus.ON_HOLD}
                ]
            if closing_soon:
                rows = [
                    r for r in rows
                    if r.expected_close_at is not None
                    and r.status in {DealStatus.OPEN, DealStatus.ON_HOLD}
                    and now <= r.expected_close_at.astimezone(timezone.utc) <= now + timedelta(days=14)
                ]
            if search:
                needle = search.strip().lower()
                rows = [r for r in rows if needle in r.title.lower()]
            if client_search:
                needle = client_search.strip().lower()
                rows = [
                    r for r in rows
                    if (
                        (contact := self._contacts.get(r.contact_id)) is not None
                        and (
                            needle in contact.name.lower()
                            or (contact.email and needle in contact.email.lower())
                        )
                    )
                ]
            if project_id:
                rows = [r for r in rows if r.project_id == project_id]
            if created_from:
                rows = [r for r in rows if r.created_at.astimezone(timezone.utc) >= created_from.astimezone(timezone.utc)]
            if created_to:
                rows = [r for r in rows if r.created_at.astimezone(timezone.utc) <= created_to.astimezone(timezone.utc)]
            rows.sort(key=lambda r: r.updated_at, reverse=True)
            total = len(rows)
            return [r.model_copy(deep=True) for r in rows[offset:offset + limit]], total

    def add_deal_stage_history(self, entry: DealStageHistoryEntry) -> DealStageHistoryEntry:
        with self._lock:
            self._deal_stage_history.setdefault(entry.deal_id, []).append(entry.model_copy(deep=True))
            return entry.model_copy(deep=True)

    def list_deal_stage_history(self, deal_id: str) -> List[DealStageHistoryEntry]:
        with self._lock:
            return [e.model_copy(deep=True) for e in self._deal_stage_history.get(deal_id, [])]

    def add_deal_ownership_history(self, entry: DealOwnershipHistoryEntry) -> DealOwnershipHistoryEntry:
        with self._lock:
            self._deal_ownership_history.setdefault(entry.deal_id, []).append(entry.model_copy(deep=True))
            return entry.model_copy(deep=True)

    def list_deal_ownership_history(self, deal_id: str) -> List[DealOwnershipHistoryEntry]:
        with self._lock:
            return [e.model_copy(deep=True) for e in self._deal_ownership_history.get(deal_id, [])]

    def add_deal_activity(self, activity: DealActivity) -> DealActivity:
        with self._lock:
            if activity.idempotency_key:
                for existing in self._deal_activities.get(activity.deal_id, []):
                    if existing.idempotency_key == activity.idempotency_key:
                        return existing.model_copy(deep=True)
            rows = self._deal_activities.setdefault(activity.deal_id, [])
            rows.append(activity.model_copy(deep=True))
            return activity.model_copy(deep=True)

    def list_deal_activities(self, deal_id: str) -> List[DealActivity]:
        with self._lock:
            return [a.model_copy(deep=True) for a in self._deal_activities.get(deal_id, [])]

    def add_deal_note(self, note: DealNote) -> DealNote:
        with self._lock:
            rows = self._deal_notes.setdefault(note.deal_id, [])
            rows.append(note.model_copy(deep=True))
            return note.model_copy(deep=True)

    def list_deal_notes(self, deal_id: str) -> List[DealNote]:
        with self._lock:
            return [n.model_copy(deep=True) for n in self._deal_notes.get(deal_id, [])]

    def find_proposal_by_idempotency_key(
        self, deal_id: str, idempotency_key: str
    ) -> Optional[ProposalRecord]:
        with self._lock:
            for proposal in self._proposals.values():
                if proposal.deal_id == deal_id and proposal.idempotency_key == idempotency_key:
                    return proposal.model_copy(deep=True)
            return None

    def find_active_proposal(self, deal_id: str) -> Optional[ProposalRecord]:
        with self._lock:
            active_statuses = {
                ProposalStatus.DRAFT,
                ProposalStatus.PENDING_APPROVAL,
                ProposalStatus.APPROVED,
                ProposalStatus.READY_FOR_CLIENT,
                ProposalStatus.SHARED,
            }
            for proposal in self._proposals.values():
                if proposal.deal_id == deal_id and proposal.status in active_statuses:
                    return proposal.model_copy(deep=True)
            return None

    def create_proposal(self, proposal: ProposalRecord) -> ProposalRecord:
        with self._lock:
            if proposal.idempotency_key:
                replay = self.find_proposal_by_idempotency_key(
                    proposal.deal_id, proposal.idempotency_key
                )
                if replay is not None:
                    return replay
            if self.find_active_proposal(proposal.deal_id) is not None:
                raise RepositoryInvariantError(
                    "An active proposal already exists for this deal."
                )
            stored = proposal.model_copy(deep=True)
            self._proposals[stored.id] = stored
            self._proposal_versions[stored.id] = []
            self._pricing_lines[stored.id] = []
            self._pricing_approvals[stored.id] = []
            return stored.model_copy(deep=True)

    def get_proposal(self, proposal_id: str) -> Optional[ProposalRecord]:
        with self._lock:
            proposal = self._proposals.get(proposal_id)
            return proposal.model_copy(deep=True) if proposal else None

    def update_proposal(self, proposal: ProposalRecord) -> ProposalRecord:
        with self._lock:
            if proposal.id not in self._proposals:
                raise RepositoryInvariantError(f"Proposal '{proposal.id}' not found.")
            stored = proposal.model_copy(deep=True)
            self._proposals[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_proposals(self, deal_id: str) -> List[ProposalRecord]:
        with self._lock:
            rows = [
                p.model_copy(deep=True)
                for p in self._proposals.values()
                if p.deal_id == deal_id
            ]
            rows.sort(key=lambda p: p.created_at, reverse=True)
            return rows

    def add_proposal_version(
        self, version: ProposalVersionRecord
    ) -> ProposalVersionRecord:
        with self._lock:
            rows = self._proposal_versions.setdefault(version.proposal_id, [])
            rows.append(version.model_copy(deep=True))
            rows.sort(key=lambda v: v.version)
            return version.model_copy(deep=True)

    def list_proposal_versions(self, proposal_id: str) -> List[ProposalVersionRecord]:
        with self._lock:
            return [
                v.model_copy(deep=True)
                for v in self._proposal_versions.get(proposal_id, [])
            ]

    def replace_pricing_lines(
        self, proposal_id: str, version: int, lines: List[PricingLineItemRecord]
    ) -> List[PricingLineItemRecord]:
        with self._lock:
            if not lines:
                self._pricing_lines[proposal_id] = []
            else:
                self._pricing_lines[proposal_id] = [
                    line.model_copy(deep=True) for line in lines
                ]
            return [line.model_copy(deep=True) for line in self._pricing_lines[proposal_id]]

    def list_pricing_lines(
        self, proposal_id: str, version: Optional[int] = None
    ) -> List[PricingLineItemRecord]:
        with self._lock:
            rows = [
                line.model_copy(deep=True)
                for line in self._pricing_lines.get(proposal_id, [])
                if version is None or line.version == version
            ]
            return rows

    def add_pricing_approval(
        self, approval: PricingApprovalRecord
    ) -> PricingApprovalRecord:
        with self._lock:
            rows = self._pricing_approvals.setdefault(approval.proposal_id, [])
            rows.append(approval.model_copy(deep=True))
            return approval.model_copy(deep=True)

    def list_pricing_approvals(
        self, proposal_id: str
    ) -> List[PricingApprovalRecord]:
        with self._lock:
            return [
                approval.model_copy(deep=True)
                for approval in self._pricing_approvals.get(proposal_id, [])
            ]

    def create_negotiation(self, negotiation: NegotiationRecord) -> NegotiationRecord:
        with self._lock:
            if negotiation.idempotency_key:
                for existing in self._negotiations.values():
                    if (
                        existing.proposal_id == negotiation.proposal_id
                        and existing.idempotency_key == negotiation.idempotency_key
                    ):
                        return existing.model_copy(deep=True)
            stored = negotiation.model_copy(deep=True)
            self._negotiations[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_negotiation(self, negotiation_id: str) -> Optional[NegotiationRecord]:
        with self._lock:
            negotiation = self._negotiations.get(negotiation_id)
            return negotiation.model_copy(deep=True) if negotiation else None

    def update_negotiation(
        self, negotiation: NegotiationRecord
    ) -> NegotiationRecord:
        with self._lock:
            if negotiation.id not in self._negotiations:
                raise RepositoryInvariantError(
                    f"Negotiation '{negotiation.id}' not found."
                )
            stored = negotiation.model_copy(deep=True)
            self._negotiations[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_negotiations(self, proposal_id: str) -> List[NegotiationRecord]:
        with self._lock:
            rows = [
                negotiation.model_copy(deep=True)
                for negotiation in self._negotiations.values()
                if negotiation.proposal_id == proposal_id
            ]
            rows.sort(key=lambda n: (n.round_number, n.created_at))
            return rows

    def create_counteroffer(
        self, counteroffer: CounterofferRecord
    ) -> CounterofferRecord:
        with self._lock:
            if counteroffer.idempotency_key:
                for existing in self._counteroffers.values():
                    if existing.idempotency_key == counteroffer.idempotency_key:
                        return existing.model_copy(deep=True)
            stored = counteroffer.model_copy(deep=True)
            self._counteroffers[stored.id] = stored
            return stored.model_copy(deep=True)

    def get_counteroffer(
        self, counteroffer_id: str
    ) -> Optional[CounterofferRecord]:
        with self._lock:
            counteroffer = self._counteroffers.get(counteroffer_id)
            return counteroffer.model_copy(deep=True) if counteroffer else None

    def update_counteroffer(
        self, counteroffer: CounterofferRecord
    ) -> CounterofferRecord:
        with self._lock:
            if counteroffer.id not in self._counteroffers:
                raise RepositoryInvariantError(
                    f"Counteroffer '{counteroffer.id}' not found."
                )
            stored = counteroffer.model_copy(deep=True)
            self._counteroffers[stored.id] = stored
            return stored.model_copy(deep=True)

    def list_counteroffers(self, negotiation_id: str) -> List[CounterofferRecord]:
        with self._lock:
            rows = [
                counteroffer.model_copy(deep=True)
                for counteroffer in self._counteroffers.values()
                if counteroffer.negotiation_id == negotiation_id
            ]
            rows.sort(key=lambda c: c.created_at)
            return rows

    def add_proposal_audit(self, audit: ProposalAuditRecord) -> ProposalAuditRecord:
        with self._lock:
            stored = audit.model_copy(deep=True)
            self._proposal_audit.append(stored)
            return stored.model_copy(deep=True)

    def list_proposal_audit(
        self, proposal_id: Optional[str] = None
    ) -> List[ProposalAuditRecord]:
        with self._lock:
            rows = [
                audit.model_copy(deep=True)
                for audit in self._proposal_audit
                if proposal_id is None or audit.proposal_id == proposal_id
            ]
            rows.sort(key=lambda audit: audit.created_at)
            return rows
