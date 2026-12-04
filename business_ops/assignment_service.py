"""
Business logic for Opportunity Assignment Management (Member 4).

Enforces:
- Single responsible owner invariant (plus shared queue when no eligible staff)
- Fair round-robin distribution across available, eligible employees
- Availability checks (Available, Busy, Unavailable, On leave)
- Workload limit protection
- Admin reassignment preserving assignment & ownership history
- Collaborator management
- Duplicate assignment prevention
"""

from datetime import datetime, timezone
import threading
from typing import List, Optional
import uuid

from .contracts import (
    QualifiedOpportunityProvider,
    TeamProvider,
)
from .models import (
    AssignmentAction,
    AssignmentHistoryEntry,
    AssignmentHistoryResponse,
    AssignmentListResponse,
    AssignmentMode,
    AssignmentRecord,
    AssignmentStatus,
    AvailabilityStatus,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from .repository import (
    AssignmentRepositoryProtocol,
    RepositoryInvariantError,
)


class AssignmentError(Exception):
    """Base error for Opportunity Assignment operations."""


class OpportunityNotFoundError(AssignmentError):
    """Raised when the target project/opportunity does not exist."""


class OpportunityNotQualifiedError(AssignmentError):
    """Raised when an opportunity is not eligible/qualified for assignment."""


class EmployeeNotFoundError(AssignmentError):
    """Raised when the requested team member does not exist."""


class AssigneeIneligibleError(AssignmentError):
    """Raised when a team member is not eligible for opportunity ownership."""


class AssigneeUnavailableError(AssignmentError):
    """Raised when a team member's availability blocks assignment."""


class WorkloadLimitExceededError(AssignmentError):
    """Raised when a team member has reached their active workload cap."""


class DuplicateAssignmentError(AssignmentError):
    """Raised when an operation would duplicate an active assignment or collaborator."""


class AssignmentNotFoundError(AssignmentError):
    """Raised when an opportunity has no current assignment to operate on."""


class CollaboratorNotFoundError(AssignmentError):
    """Raised when removing a user who is not a current collaborator."""


class InvalidAssignmentActionError(AssignmentError):
    """Raised for invalid ownership/collaborator state transitions."""


class AssignmentService:
    """Orchestrates opportunity assignment, round-robin, queue, and history."""

    def __init__(
        self,
        repository: AssignmentRepositoryProtocol,
        team_provider: TeamProvider,
        opportunity_provider: QualifiedOpportunityProvider,
    ) -> None:
        self.repository = repository
        self.team_provider = team_provider
        self.opportunity_provider = opportunity_provider
        self._lock = threading.RLock()

    def _require_qualified_opportunity(
        self, project_id: str
    ) -> QualifiedOpportunityInfo:
        clean_id = (project_id or "").strip()
        if not clean_id:
            raise OpportunityNotFoundError("A valid project_id is required.")

        opportunity = self.opportunity_provider.get_opportunity(clean_id)
        if opportunity is None:
            raise OpportunityNotFoundError(
                f"Opportunity '{clean_id}' was not found."
            )
        if not opportunity.can_be_assigned:
            raise OpportunityNotQualifiedError(
                f"Opportunity '{clean_id}' is not eligible for assignment "
                f"(status='{opportunity.eligibility_status}')."
            )
        return opportunity

    def _validate_assignee(
        self, user_id: str, *, allow_busy: bool = False
    ) -> TeamMemberInfo:
        clean_uid = (user_id or "").strip()
        if not clean_uid:
            raise EmployeeNotFoundError("A valid assignee user_id is required.")

        member = self.team_provider.get_member(clean_uid)
        if member is None:
            raise EmployeeNotFoundError(
                f"Team member '{clean_uid}' was not found."
            )
        if not member.is_eligible:
            raise AssigneeIneligibleError(
                f"Team member '{member.name}' is not eligible for assignment."
            )

        allowed_states = {AvailabilityStatus.AVAILABLE}
        if allow_busy:
            allowed_states.add(AvailabilityStatus.BUSY)

        if member.availability not in allowed_states:
            raise AssigneeUnavailableError(
                f"Team member '{member.name}' is currently '{member.availability.value}' "
                "and cannot receive new assignments."
            )

        if member.current_workload >= member.max_workload:
            raise WorkloadLimitExceededError(
                f"Team member '{member.name}' has reached their workload limit "
                f"({member.current_workload}/{member.max_workload})."
            )

        return member

    def _select_round_robin_candidate(self) -> Optional[TeamMemberInfo]:
        members = self.team_provider.list_members()
        if not members:
            return None

        last_user_id = self.repository.get_last_round_robin_user_id()
        start_idx = 0
        if last_user_id is not None:
            for idx, member in enumerate(members):
                if member.id == last_user_id:
                    start_idx = (idx + 1) % len(members)
                    break

        ordered_ring = members[start_idx:] + members[:start_idx]
        for candidate in ordered_ring:
            if candidate.is_available_for_auto_assignment:
                return candidate

        return None

    def _record_history(
        self,
        *,
        project_id: str,
        action: AssignmentAction,
        assignment_id: Optional[str],
        from_user_id: Optional[str] = None,
        to_user_id: Optional[str] = None,
        actor_user_id: Optional[str] = None,
        details: Optional[str] = None,
    ) -> AssignmentHistoryEntry:
        entry = AssignmentHistoryEntry(
            id=str(uuid.uuid4()),
            assignment_id=assignment_id,
            project_id=project_id,
            action=action,
            from_user_id=from_user_id,
            to_user_id=to_user_id,
            actor_user_id=actor_user_id,
            details=details,
            created_at=datetime.now(timezone.utc),
        )
        return self.repository.append_history(entry)

    def _enrich_names(self, record: AssignmentRecord) -> AssignmentRecord:
        assigned_to_name = record.assigned_to_name
        if record.assigned_to and not assigned_to_name:
            member = self.team_provider.get_member(record.assigned_to)
            if member is not None:
                assigned_to_name = member.name

        assigned_by_name = record.assigned_by_name
        if record.assigned_by and not assigned_by_name:
            actor = self.team_provider.get_member(record.assigned_by)
            if actor is not None:
                assigned_by_name = actor.name

        return record.model_copy(
            update={
                "assigned_to_name": assigned_to_name,
                "assigned_by_name": assigned_by_name,
            }
        )

    def manual_assign(
        self,
        project_id: str,
        assignee_id: str,
        *,
        actor_user_id: Optional[str] = None,
        actor_name: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> AssignmentRecord:
        """Manually assign an unassigned or queued opportunity to a team member."""
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is not None and current.status == AssignmentStatus.ACTIVE:
                raise DuplicateAssignmentError(
                    f"Opportunity '{project_id}' already has an active owner "
                    f"('{current.assigned_to}'). Use reassign to change ownership."
                )

            member = self._validate_assignee(assignee_id)
            now = datetime.now(timezone.utc)

            # A newly assigned owner cannot remain listed as a collaborator.
            if current is not None and member.id in current.collaborator_ids:
                self.repository.remove_collaborator(project_id, member.id)

            new_record = AssignmentRecord(
                id=str(uuid.uuid4()),
                project_id=project_id,
                assigned_to=member.id,
                assigned_to_name=member.name,
                assigned_by=actor_user_id,
                assigned_by_name=actor_name,
                assignment_mode=AssignmentMode.MANUAL,
                status=AssignmentStatus.ACTIVE,
                is_current=True,
                reason=reason,
                assigned_at=now,
            )

            close_status = (
                AssignmentStatus.RELEASED if current is not None else None
            )
            try:
                saved = self.repository.transition_current_assignment(
                    project_id=project_id,
                    new_record=new_record,
                    close_status=close_status,
                    ended_at=now,
                )
            except RepositoryInvariantError as exc:
                raise DuplicateAssignmentError(str(exc)) from exc

            self.team_provider.adjust_workload(member.id, 1)
            self._record_history(
                project_id=project_id,
                action=AssignmentAction.MANUAL_ASSIGNED,
                assignment_id=saved.id,
                from_user_id=None,
                to_user_id=member.id,
                actor_user_id=actor_user_id,
                details=reason or f"Manually assigned to {member.name}.",
            )
            return self._enrich_names(saved)

    def auto_assign(
        self,
        project_id: str,
        *,
        actor_user_id: Optional[str] = None,
        actor_name: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> AssignmentRecord:
        """
        Automatically assign a qualified opportunity via round-robin across
        available, eligible employees, or place it in the shared queue when none
        have availability and capacity.
        """
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is not None and current.status == AssignmentStatus.ACTIVE:
                raise DuplicateAssignmentError(
                    f"Opportunity '{project_id}' already has an active owner "
                    f"('{current.assigned_to}')."
                )

            selected = self._select_round_robin_candidate()
            now = datetime.now(timezone.utc)

            if selected is None:
                if current is not None and current.status == AssignmentStatus.QUEUED:
                    raise DuplicateAssignmentError(
                        f"Opportunity '{project_id}' is already in the shared assignment queue."
                    )

                queued_record = AssignmentRecord(
                    id=str(uuid.uuid4()),
                    project_id=project_id,
                    assigned_to=None,
                    assigned_to_name=None,
                    assigned_by=actor_user_id,
                    assigned_by_name=actor_name,
                    assignment_mode=AssignmentMode.SHARED_QUEUE,
                    status=AssignmentStatus.QUEUED,
                    is_current=True,
                    reason=reason or "No eligible available team member; placed in shared queue.",
                    assigned_at=now,
                )
                try:
                    saved = self.repository.transition_current_assignment(
                        project_id=project_id,
                        new_record=queued_record,
                    )
                except RepositoryInvariantError as exc:
                    raise DuplicateAssignmentError(str(exc)) from exc

                self._record_history(
                    project_id=project_id,
                    action=AssignmentAction.QUEUED,
                    assignment_id=saved.id,
                    actor_user_id=actor_user_id,
                    details=queued_record.reason,
                )
                return self._enrich_names(saved)

            if current is not None and selected.id in current.collaborator_ids:
                self.repository.remove_collaborator(project_id, selected.id)

            new_record = AssignmentRecord(
                id=str(uuid.uuid4()),
                project_id=project_id,
                assigned_to=selected.id,
                assigned_to_name=selected.name,
                assigned_by=actor_user_id,
                assigned_by_name=actor_name,
                assignment_mode=AssignmentMode.ROUND_ROBIN,
                status=AssignmentStatus.ACTIVE,
                is_current=True,
                reason=reason or "Assigned automatically via round-robin.",
                assigned_at=now,
            )

            close_status = (
                AssignmentStatus.RELEASED if current is not None else None
            )
            try:
                saved = self.repository.transition_current_assignment(
                    project_id=project_id,
                    new_record=new_record,
                    close_status=close_status,
                    ended_at=now,
                )
            except RepositoryInvariantError as exc:
                raise DuplicateAssignmentError(str(exc)) from exc

            self.repository.set_last_round_robin_user_id(selected.id)
            self.team_provider.adjust_workload(selected.id, 1)
            self._record_history(
                project_id=project_id,
                action=AssignmentAction.AUTO_ASSIGNED,
                assignment_id=saved.id,
                from_user_id=None,
                to_user_id=selected.id,
                actor_user_id=actor_user_id,
                details=new_record.reason,
            )
            return self._enrich_names(saved)

    def reassign(
        self,
        project_id: str,
        new_assignee_id: str,
        *,
        actor_user_id: str,
        actor_name: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> AssignmentRecord:
        """
        Reassign an opportunity to a new responsible owner while preserving
        the previous assignment record and ownership history.
        """
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is None:
                raise AssignmentNotFoundError(
                    f"Opportunity '{project_id}' has no current assignment to reassign."
                )

            if current.assigned_to == new_assignee_id:
                raise DuplicateAssignmentError(
                    f"Opportunity '{project_id}' is already assigned to '{new_assignee_id}'."
                )

            new_member = self._validate_assignee(new_assignee_id)
            now = datetime.now(timezone.utc)
            previous_owner_id = current.assigned_to

            if new_member.id in current.collaborator_ids:
                self.repository.remove_collaborator(project_id, new_member.id)

            new_record = AssignmentRecord(
                id=str(uuid.uuid4()),
                project_id=project_id,
                assigned_to=new_member.id,
                assigned_to_name=new_member.name,
                assigned_by=actor_user_id,
                assigned_by_name=actor_name,
                assignment_mode=AssignmentMode.REASSIGNED,
                status=AssignmentStatus.ACTIVE,
                is_current=True,
                reason=reason,
                assigned_at=now,
            )

            close_status = (
                AssignmentStatus.RELEASED
                if current.status == AssignmentStatus.QUEUED
                else AssignmentStatus.REASSIGNED
            )
            try:
                saved = self.repository.transition_current_assignment(
                    project_id=project_id,
                    new_record=new_record,
                    close_status=close_status,
                    ended_at=now,
                )
            except RepositoryInvariantError as exc:
                raise DuplicateAssignmentError(str(exc)) from exc

            if previous_owner_id:
                self.team_provider.adjust_workload(previous_owner_id, -1)
            self.team_provider.adjust_workload(new_member.id, 1)

            self._record_history(
                project_id=project_id,
                action=AssignmentAction.REASSIGNED,
                assignment_id=saved.id,
                from_user_id=previous_owner_id,
                to_user_id=new_member.id,
                actor_user_id=actor_user_id,
                details=reason or f"Reassigned to {new_member.name}.",
            )
            return self._enrich_names(saved)

    def add_collaborator(
        self,
        project_id: str,
        user_id: str,
        *,
        actor_user_id: Optional[str] = None,
    ) -> AssignmentRecord:
        """Add an assisting team member to an assigned opportunity."""
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is None:
                raise AssignmentNotFoundError(
                    f"Opportunity '{project_id}' must be assigned before adding collaborators."
                )

            clean_uid = (user_id or "").strip()
            member = self.team_provider.get_member(clean_uid)
            if member is None:
                raise EmployeeNotFoundError(
                    f"Team member '{clean_uid}' was not found."
                )
            if not member.is_eligible:
                raise AssigneeIneligibleError(
                    f"Team member '{member.name}' is not eligible to collaborate."
                )
            if member.availability in (
                AvailabilityStatus.UNAVAILABLE,
                AvailabilityStatus.ON_LEAVE,
            ):
                raise AssigneeUnavailableError(
                    f"Team member '{member.name}' is '{member.availability.value}' "
                    "and cannot be added as a collaborator."
                )
            if current.assigned_to == member.id:
                raise InvalidAssignmentActionError(
                    f"Team member '{member.name}' is already the responsible owner."
                )
            if member.id in current.collaborator_ids:
                raise DuplicateAssignmentError(
                    f"Team member '{member.name}' is already a collaborator on '{project_id}'."
                )

            updated_collabs = self.repository.add_collaborator(
                project_id=project_id,
                user_id=member.id,
                added_by=actor_user_id,
            )
            self._record_history(
                project_id=project_id,
                action=AssignmentAction.COLLABORATOR_ADDED,
                assignment_id=current.id,
                to_user_id=member.id,
                actor_user_id=actor_user_id,
                details=f"Added collaborator {member.name}.",
            )
            updated = current.model_copy(
                update={"collaborator_ids": updated_collabs}
            )
            return self._enrich_names(updated)

    def remove_collaborator(
        self,
        project_id: str,
        user_id: str,
        *,
        actor_user_id: Optional[str] = None,
    ) -> AssignmentRecord:
        """Remove a collaborator from an opportunity while keeping history."""
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is None:
                raise AssignmentNotFoundError(
                    f"Opportunity '{project_id}' has no current assignment."
                )

            clean_uid = (user_id or "").strip()
            if clean_uid not in current.collaborator_ids:
                raise CollaboratorNotFoundError(
                    f"User '{clean_uid}' is not a collaborator on opportunity '{project_id}'."
                )

            updated_collabs = self.repository.remove_collaborator(
                project_id=project_id,
                user_id=clean_uid,
            )
            self._record_history(
                project_id=project_id,
                action=AssignmentAction.COLLABORATOR_REMOVED,
                assignment_id=current.id,
                from_user_id=clean_uid,
                actor_user_id=actor_user_id,
                details=f"Removed collaborator {clean_uid}.",
            )
            updated = current.model_copy(
                update={"collaborator_ids": updated_collabs}
            )
            return self._enrich_names(updated)

    def list_assignments(
        self,
        *,
        project_id: Optional[str] = None,
        assigned_to: Optional[str] = None,
        status: Optional[AssignmentStatus] = None,
        queued_only: bool = False,
        current_only: bool = True,
        limit: int = 50,
        offset: int = 0,
    ) -> AssignmentListResponse:
        items, total, active_count, queued_count = self.repository.list_assignments(
            project_id=project_id,
            assigned_to=assigned_to,
            status=status,
            queued_only=queued_only,
            current_only=current_only,
            limit=limit,
            offset=offset,
        )
        return AssignmentListResponse(
            assignments=[self._enrich_names(item) for item in items],
            total=total,
            active_count=active_count,
            queued_count=queued_count,
        )

    def get_history(self, project_id: str) -> AssignmentHistoryResponse:
        clean_id = (project_id or "").strip()
        if not clean_id:
            raise OpportunityNotFoundError("A valid project_id is required.")

        opportunity = self.opportunity_provider.get_opportunity(clean_id)
        assignments = self.repository.list_project_assignments(clean_id)
        history = self.repository.list_history(clean_id)

        if opportunity is None and not assignments and not history:
            raise OpportunityNotFoundError(
                f"Opportunity '{clean_id}' was not found."
            )

        current = self.repository.get_current_assignment(clean_id)
        return AssignmentHistoryResponse(
            project_id=clean_id,
            current_assignment=self._enrich_names(current) if current else None,
            assignments=[self._enrich_names(row) for row in assignments],
            history=history,
        )
