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
import re
import threading
from typing import List, Optional
import uuid

from .contracts import (
    association_id_from_legacy_project_field,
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
    AssignmentRecommendationCandidate,
    AssignmentRecommendationResponse,
    AssignmentStatus,
    AvailabilityStatus,
    QualifiedOpportunityInfo,
    TeamMemberInfo,
)
from .repository import (
    AssignmentRepositoryProtocol,
    RepositoryInvariantError,
)
from .legacy_runtime import require_synthetic_test_runtime
from .context import TrustedBusinessContext
from .authorization import BusinessAuthorizationError, BusinessPermission, require_permission, require_mutation_role, require_service_binding, trusted_actor
from .notification_recipients import NotificationRecipientResolver, TenantNotificationDispatcher, dispatch_resolved_notification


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
        *,
        context: Optional[TrustedBusinessContext] = None,
        recipient_resolver: Optional[NotificationRecipientResolver] = None,
        notification_dispatcher: Optional[TenantNotificationDispatcher] = None,
    ) -> None:
        if context is None:
            require_synthetic_test_runtime()
        else:
            require_service_binding(context, repository, team_provider, opportunity_provider)
            if getattr(team_provider, "context", None) != context or getattr(opportunity_provider, "context", None) != context:
                raise BusinessAuthorizationError("Assignment providers must use the exact trusted context.")
        self.context = context
        self.repository = repository
        self.team_provider = team_provider
        self.opportunity_provider = opportunity_provider
        self.recipient_resolver = recipient_resolver
        self.notification_dispatcher = notification_dispatcher
        self._lock = threading.RLock()

    @property
    def bound_organization_id(self) -> Optional[str]:
        return self.context.organization_id if self.context is not None else None

    def _authorize(self, *, record: Optional[AssignmentRecord] = None, mutation: bool = False) -> None:
        if self.context is None:
            return
        ctx = self.context
        require_permission(ctx, BusinessPermission.READ_ORGANIZATION_OPPORTUNITIES)
        if ctx.role == "viewer":
            if mutation:
                raise BusinessAuthorizationError("Viewer access is read-only.")
            return
        if mutation and ctx.role not in {"admin", "team_manager"}:
            raise BusinessAuthorizationError("Assignment changes require Admin or Team Manager authority.")
        if mutation:
            require_mutation_role(ctx)
        if record is not None:
            if ctx.role == "admin":
                return
            if ctx.role == "team_manager":
                managed_employee_ids = {member.id for member in self.team_provider.list_members()}
                if not record.assigned_to or record.assigned_to not in managed_employee_ids:
                    raise BusinessAuthorizationError("Assignment is outside verified managed-team scope.")
            elif ctx.role == "employee":
                if ctx.user_id not in {record.assigned_to, *record.collaborator_ids}:
                    raise BusinessAuthorizationError("Assignment is outside the current user's ownership scope.")
            else:
                raise BusinessAuthorizationError("The current role cannot access assignments.")

    def _actor(self, actor_user_id: Optional[str]) -> Optional[str]:
        return trusted_actor(self.context, actor_user_id)

    def _actor_name(self, supplied_name: Optional[str]) -> Optional[str]:
        if self.context is None:
            return supplied_name
        member = self.team_provider.get_member(self.context.user_id)
        return member.name if member is not None else None

    def _require_existing_team_scope(self, record: Optional[AssignmentRecord]) -> None:
        if self.context is None or self.context.role != "team_manager":
            return
        if record is None or not record.assigned_to:
            raise BusinessAuthorizationError("Team Manager assignment requires an existing managed-team owner.")
        self._authorize(record=record)

    def _notify_assignment(self, event_kind: str, user_ids: tuple[str, ...], title: str, message: str) -> None:
        if self.context is None or self.recipient_resolver is None or self.notification_dispatcher is None:
            return
        try:
            dispatch_resolved_notification(
                resolver=self.recipient_resolver,
                dispatcher=self.notification_dispatcher,
                context=self.context,
                event_kind=event_kind,
                requested_user_ids=user_ids,
                title=title,
                message=message,
                notif_type="info",
            )
        except Exception:
            # Assignment is durable only in the injected repository; missing
            # notification capability never falls back to a broadcast.
            return

    def _require_qualified_opportunity(
        self, project_id: str
    ) -> QualifiedOpportunityInfo:
        clean_id = (project_id or "").strip()
        if not clean_id:
            raise OpportunityNotFoundError("A valid project_id is required.")

        opportunity = self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(clean_id)
        )
        if opportunity is None:
            raise OpportunityNotFoundError(
                f"Opportunity '{clean_id}' was not found."
            )
        if not opportunity.can_be_assigned:
            raise OpportunityNotQualifiedError(
                f"Opportunity '{clean_id}' is not approved for assignment "
                f"(qualifying_status='{opportunity.qualifying_status}')."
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

    @staticmethod
    def _skill_key(value: str) -> str:
        return re.sub(r"\s+", " ", value.casefold()).strip()

    def _select_round_robin_candidate(
        self, required_skills: Optional[list[str]] = None
    ) -> Optional[TeamMemberInfo]:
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
            if not candidate.is_available_for_auto_assignment:
                continue
            if required_skills:
                # Automatic skill-aware assignment is permitted only when the
                # complete, recorded requirement set is covered by verified
                # employee skills. Missing evidence never counts as a match.
                if candidate.skills is None:
                    continue
                available_skills = {self._skill_key(skill) for skill in candidate.skills}
                if not {self._skill_key(skill) for skill in required_skills}.issubset(available_skills):
                    continue
            return candidate

        return None

    def recommend_assignees(self, project_id: str) -> AssignmentRecommendationResponse:
        """Rank eligible employees from recorded skills and workload evidence.

        Skill fit is explicitly unknown if the project has no recorded
        requirements or the employee's skill profile has not been configured.
        No inferred skills or suitability scores are returned.
        """
        self._authorize(mutation=False)
        opportunity = self._require_qualified_opportunity(project_id)
        required = list(dict.fromkeys(
            value.strip() for value in opportunity.required_technologies
            if isinstance(value, str) and value.strip()
        ))
        members = self.team_provider.list_members()
        eligible = [member for member in members if member.is_available_for_auto_assignment]
        if not eligible:
            return AssignmentRecommendationResponse(
                opportunity_id=project_id,
                required_skills=required,
                status="no_eligible_employee",
                explanation="No employee is currently eligible, available, and within configured capacity.",
            )

        candidates = []
        for member in eligible:
            if not required or member.skills is None:
                candidates.append(AssignmentRecommendationCandidate(
                    employee_id=member.id,
                    employee_name=member.name,
                    availability=member.availability,
                    current_workload=member.current_workload,
                    capacity=member.max_workload,
                    skill_fit="unknown",
                    explanation=(
                        "Skill fit is unknown because project requirements are not recorded."
                        if not required else
                        "Skill fit is unknown because this employee has no verified skill profile."
                    ),
                ))
                continue

            available = {self._skill_key(skill): skill for skill in member.skills}
            matched = [skill for skill in required if self._skill_key(skill) in available]
            missing = [skill for skill in required if self._skill_key(skill) not in available]
            percent = round(100 * len(matched) / len(required), 2)
            fit = "matched" if not missing else ("partial" if matched else "no_match")
            candidates.append(AssignmentRecommendationCandidate(
                employee_id=member.id,
                employee_name=member.name,
                availability=member.availability,
                current_workload=member.current_workload,
                capacity=member.max_workload,
                skill_fit=fit,
                matched_skills=matched,
                missing_skills=missing,
                skill_match_percent=percent,
                explanation=(
                    "Verified profile covers all recorded project requirements."
                    if fit == "matched" else
                    "Verified profile covers some, but not all, recorded project requirements."
                    if fit == "partial" else
                    "No recorded project requirement matches this verified skill profile."
                ),
            ))

        candidates.sort(key=lambda candidate: (
            0 if candidate.skill_fit == "matched" else
            1 if candidate.skill_fit == "partial" else
            2 if candidate.skill_fit == "unknown" else 3,
            -(candidate.skill_match_percent or 0),
            candidate.current_workload / max(candidate.capacity, 1),
            candidate.current_workload,
            candidate.employee_name.casefold(),
        ))
        if required and all(member.skills is None for member in eligible):
            return AssignmentRecommendationResponse(
                opportunity_id=project_id,
                required_skills=required,
                status="insufficient_skill_evidence",
                candidates=candidates,
                explanation="Employee skill profiles are not configured, so a suitability recommendation cannot be made.",
            )
        status_value = "recommended" if any(c.skill_fit == "matched" for c in candidates) else (
            "insufficient_skill_evidence" if any(c.skill_fit == "unknown" for c in candidates) else "no_verified_match"
        )
        explanation = (
            "Candidates are ranked by complete skill coverage, workload, and capacity."
            if required else
            "Project requirements are missing; candidates are ordered by workload only and no skill-fit recommendation is made."
        )
        if required and status_value == "no_verified_match":
            explanation = "No currently available employee has a complete verified match for the recorded project requirements. Review partial matches or update skill profiles before automatic assignment."
        return AssignmentRecommendationResponse(
            opportunity_id=project_id,
            required_skills=required,
            status=status_value,
            candidates=candidates,
            explanation=explanation,
        )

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
        actor_user_id = self._actor(actor_user_id)
        actor_name = self._actor_name(actor_name)
        self._authorize(mutation=True)
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            self._require_existing_team_scope(current)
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
            self._notify_assignment(
                "assignment", (member.id,), "Opportunity assigned",
                f"An opportunity was assigned to you ({project_id}).",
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
        actor_user_id = self._actor(actor_user_id)
        actor_name = self._actor_name(actor_name)
        self._authorize(mutation=True)
        with self._lock:
            opportunity = self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            self._require_existing_team_scope(current)
            if current is not None and current.status == AssignmentStatus.ACTIVE:
                raise DuplicateAssignmentError(
                    f"Opportunity '{project_id}' already has an active owner "
                    f"('{current.assigned_to}')."
                )

            required_skills = [
                value.strip() for value in opportunity.required_technologies
                if isinstance(value, str) and value.strip()
            ]
            selected = self._select_round_robin_candidate(required_skills or None)
            now = datetime.now(timezone.utc)

            if selected is None:
                if self.context is not None and self.context.role == "team_manager":
                    raise AssigneeUnavailableError(
                        "No employee in the managed-team scope is available with capacity and the required skill evidence; an organization-wide queue entry requires Admin authority."
                    )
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
                    reason=reason or (
                        "No available employee has a verified complete match for the recorded project requirements; placed in shared queue for manual review."
                        if required_skills else
                        "No eligible available team member; placed in shared queue."
                    ),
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
                self._notify_assignment(
                    "assignment_queue", (), "Opportunity queued",
                    f"Opportunity {project_id} entered the organization assignment queue.",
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
                reason=reason or (
                    "Assigned automatically; verified employee skills cover all recorded project requirements."
                    if required_skills else
                    "Assigned under the existing availability and workload policy; skill fit was not assessed because project requirements were not recorded."
                ),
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
            self._notify_assignment(
                "assignment", (selected.id,), "Opportunity assigned",
                f"An opportunity was assigned to you ({project_id}).",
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
        actor_user_id = self._actor(actor_user_id)
        actor_name = self._actor_name(actor_name)
        self._authorize(mutation=True)
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is None:
                raise AssignmentNotFoundError(
                    f"Opportunity '{project_id}' has no current assignment to reassign."
                )
            self._authorize(record=current)
            self._authorize(record=current)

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
            self._notify_assignment(
                "reassignment",
                tuple(value for value in (previous_owner_id, new_member.id) if value),
                "Opportunity reassigned",
                f"Opportunity {project_id} ownership changed.",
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
        actor_user_id = self._actor(actor_user_id)
        self._authorize(mutation=True)
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is None:
                raise AssignmentNotFoundError(
                    f"Opportunity '{project_id}' must be assigned before adding collaborators."
                )
            self._authorize(record=current)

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
        actor_user_id = self._actor(actor_user_id)
        self._authorize(mutation=True)
        with self._lock:
            self._require_qualified_opportunity(project_id)
            current = self.repository.get_current_assignment(project_id)
            if current is None:
                raise AssignmentNotFoundError(
                    f"Opportunity '{project_id}' has no current assignment."
                )
            self._authorize(record=current)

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
        self._authorize()
        if self.context is not None:
            if assigned_to is not None and self.context.role != "admin" and assigned_to != self.context.user_id:
                raise BusinessAuthorizationError("Assignment listing cannot target another employee.")
            if self.context.role == "employee":
                assigned_to = self.context.user_id
        items, total, active_count, queued_count = self.repository.list_assignments(
            project_id=project_id,
            assigned_to=assigned_to,
            status=status,
            queued_only=queued_only,
            current_only=current_only,
            limit=limit,
            offset=offset,
        )
        if self.context is not None:
            visible = []
            for item in items:
                try:
                    self._authorize(record=item)
                except BusinessAuthorizationError:
                    continue
                visible.append(item)
            items = visible
            total = len(visible)
        return AssignmentListResponse(
            assignments=[self._enrich_names(item) for item in items],
            total=total,
            active_count=active_count,
            queued_count=queued_count,
        )

    def get_history(self, project_id: str) -> AssignmentHistoryResponse:
        self._authorize()
        clean_id = (project_id or "").strip()
        if not clean_id:
            raise OpportunityNotFoundError("A valid project_id is required.")

        opportunity = self.opportunity_provider.get_opportunity(
            association_id_from_legacy_project_field(clean_id)
        )
        assignments = self.repository.list_project_assignments(clean_id)
        history = self.repository.list_history(clean_id)

        if opportunity is None and not assignments and not history:
            raise OpportunityNotFoundError(
                f"Opportunity '{clean_id}' was not found."
            )

        current = self.repository.get_current_assignment(clean_id)
        if self.context is not None:
            self._authorize(record=current) if current is not None else None
            assignments = [row for row in assignments if self._visible_record(row)]
            history = [row for row in history if self._visible_history_actor(row.actor_user_id, current)]
        return AssignmentHistoryResponse(
            project_id=clean_id,
            current_assignment=self._enrich_names(current) if current else None,
            assignments=[self._enrich_names(row) for row in assignments],
            history=history,
        )

    def _visible_record(self, record: AssignmentRecord) -> bool:
        try:
            self._authorize(record=record)
            return True
        except BusinessAuthorizationError:
            return False

    def _visible_history_actor(self, actor_id: Optional[str], current: Optional[AssignmentRecord]) -> bool:
        if self.context is None or self.context.role == "admin":
            return True
        if current is not None and self._visible_record(current):
            return True
        return actor_id == self.context.user_id
