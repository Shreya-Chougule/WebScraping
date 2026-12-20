"""Closed action catalog and strongly typed action input contracts.

Only actions constructed in this module are discoverable by the local planner.
Model output is always resolved by exact registered identifier and can never
select a Python callable, route, SQL statement, or arbitrary URL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Callable, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..business_ops.context import TrustedBusinessContext
from ..business_ops.models import DealStage
from .models import ActionCatalogEntry, ActionCategory, ActionRisk, InvocationMode


class StrictActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NoArguments(StrictActionInput):
    pass


class OpportunitySearchInput(StrictActionInput):
    query: str = Field(min_length=1, max_length=1200)
    limit: int = Field(default=5, ge=1, le=5)


class RecordSearchInput(StrictActionInput):
    query: str | None = Field(default=None, max_length=1200)
    limit: int = Field(default=5, ge=1, le=20)


class KnowledgeSearchInput(StrictActionInput):
    query: str = Field(min_length=2, max_length=1200)
    limit: int = Field(default=5, ge=1, le=10)


class NotificationListInput(StrictActionInput):
    unread_only: bool = False
    limit: int = Field(default=20, ge=1, le=50)


class NotificationTargetInput(StrictActionInput):
    notification_reference: str = Field(min_length=1, max_length=200)


class DiscoveryRunInput(StrictActionInput):
    platform: Literal["truelancer"] = "truelancer"
    query: str = Field(default="public freelance listings", min_length=2, max_length=1200)
    max_pages: int = Field(default=1, ge=1, le=3)
    project_category: Literal[
        "website", "web_application", "mobile_application", "software", "saas",
        "ai_ml", "automation", "api_integration", "ui_ux",
    ] | None = None
    technology: str | None = Field(default=None, min_length=1, max_length=80)
    minimum_budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    minimum_budget_inclusive: bool = True
    maximum_budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    maximum_budget_inclusive: bool = True
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")

    @model_validator(mode="after")
    def validate_discovery_filter_bounds(self):
        if ((self.minimum_budget is not None or self.maximum_budget is not None)
                and self.budget_currency is None):
            raise ValueError("A currency code is required for numeric budget filters.")
        if (self.minimum_budget is not None and self.maximum_budget is not None
                and self.minimum_budget > self.maximum_budget):
            raise ValueError("The minimum budget cannot exceed the maximum budget.")
        return self


class OpportunityRankInput(StrictActionInput):
    query: str | None = Field(default=None, max_length=1200)
    limit: int = Field(default=5, ge=1, le=20)
    technology: str | None = Field(default=None, min_length=1, max_length=80)
    service: str | None = Field(default=None, min_length=1, max_length=100)
    budget_currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    minimum_budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    minimum_budget_inclusive: bool = True
    maximum_budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    maximum_budget_inclusive: bool = True
    priority: Literal["high", "medium", "low", "poor"] | None = None
    status: Literal["approved", "pending", "rejected"] | None = "approved"
    attention_only: bool = False
    opportunity_reference: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_budget_filter(self):
        if ((self.minimum_budget is not None or self.maximum_budget is not None)
                and self.budget_currency is None):
            raise ValueError("A three-letter currency code is required for numeric budget filters.")
        if (self.minimum_budget is not None and self.maximum_budget is not None
                and self.minimum_budget > self.maximum_budget):
            raise ValueError("The minimum budget cannot exceed the maximum budget.")
        return self


class IntakeListInput(StrictActionInput):
    limit: int = Field(default=20, ge=1, le=20)


class IntakeCanonicalMatchInput(StrictActionInput):
    intake_reference: str = Field(min_length=1, max_length=200)


class IntakePromotionInput(StrictActionInput):
    intake_reference: str = Field(min_length=1, max_length=200)


class IntakeLinkInput(StrictActionInput):
    intake_reference: str = Field(min_length=1, max_length=200)
    canonical_project_reference: str = Field(min_length=1, max_length=200)


class ProjectExportInput(StrictActionInput):
    format: Literal["csv", "excel"] = "csv"
    search: str | None = Field(default=None, max_length=300)
    project_type: str | None = Field(default=None, max_length=80)
    technology: str | None = Field(default=None, max_length=80)
    location: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=80)


class DuplicateCheckInput(StrictActionInput):
    canonical_url: str = Field(min_length=1, max_length=2048)


class ManualIntakeSubmitInput(StrictActionInput):
    title: str = Field(min_length=1, max_length=200)
    original_url: str = Field(min_length=1, max_length=2048)
    description: str | None = Field(default=None, max_length=12000)
    budget: str | None = Field(default=None, max_length=200)
    currency: str | None = Field(default=None, max_length=12)
    posted_date: str | None = Field(default=None, max_length=80)
    deadline: str | None = Field(default=None, max_length=80)
    technologies: tuple[str, ...] = Field(default=(), max_length=30)
    project_type: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)


class QualificationHistoryInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=20, ge=1, le=100)


class QualificationBatchInput(StrictActionInput):
    # None means an explicit Admin request to evaluate pending records. An
    # empty tuple from a workflow binding means discovery found no promoted
    # associations and must never expand into an organization-wide batch.
    association_references: tuple[str, ...] | None = Field(default=None, max_length=5)
    limit: int = Field(default=5, ge=1, le=5)


class OpportunityTargetInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)


class AssignmentInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    employee_reference: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


class AssignmentBatchInput(StrictActionInput):
    # Empty is a valid no-op when a preceding workflow step found no approved
    # opportunities. It never expands to an organization-wide assignment.
    association_references: tuple[str, ...] = Field(min_length=0, max_length=5)
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def unique_associations(self):
        if len(set(self.association_references)) != len(self.association_references):
            raise ValueError("An opportunity may appear only once in an assignment batch.")
        return self


class CollaboratorInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    employee_reference: str = Field(min_length=1, max_length=200)


class ConversationTargetInput(StrictActionInput):
    conversation_reference: str = Field(min_length=1, max_length=200)


class CommunicationHistoryInput(StrictActionInput):
    opportunity_reference: str | None = Field(default=None, max_length=200)
    status: Literal["open", "awaiting_reply", "replied", "declined", "opted_out", "closed"] | None = None
    limit: int = Field(default=10, ge=1, le=20)


class ContactListInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=20, ge=1, le=50)


class TemplateListInput(StrictActionInput):
    template_type: Literal["introduction", "proposal_cover", "follow_up", "interested_response"] | None = None
    limit: int = Field(default=20, ge=1, le=50)


class OutreachDraftInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    purpose: str = Field(min_length=1, max_length=500)
    channel: str | None = Field(default=None, max_length=40)
    contact_reference: str | None = Field(default=None, max_length=200)
    template_reference: str | None = Field(default=None, max_length=200)
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=12000)


class DraftEditInput(StrictActionInput):
    conversation_reference: str = Field(min_length=1, max_length=200)
    message_reference: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=12000)
    subject: str | None = Field(default=None, max_length=300)


class InboundReplyInput(StrictActionInput):
    conversation_reference: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=12000)
    channel: Literal["platform", "email", "manual"] | None = None
    is_opt_out: bool = False
    is_decline: bool = False
    external_message_id: str | None = Field(default=None, max_length=200)


class ReplyDraftInput(StrictActionInput):
    conversation_reference: str = Field(min_length=1, max_length=200)
    purpose: str = Field(min_length=1, max_length=500)
    template_reference: str | None = Field(default=None, max_length=200)
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=12000)


class CommunicationDispatchInput(StrictActionInput):
    communication_reference: str = Field(min_length=1, max_length=200)


class FollowUpInput(StrictActionInput):
    conversation_reference: str | None = Field(default=None, max_length=200)
    follow_up_reference: str | None = Field(default=None, max_length=200)
    instruction: str | None = Field(default=None, max_length=500)
    interval_hours: int | None = Field(default=None, ge=1, le=8760)
    stage: int = Field(default=1, ge=1, le=100)
    template_reference: str | None = Field(default=None, max_length=200)
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=12000)


class FollowUpUpdateInput(StrictActionInput):
    follow_up_reference: str = Field(min_length=1, max_length=200)
    stage: int | None = Field(default=None, ge=1, le=100)
    interval_hours: int | None = Field(default=None, ge=1, le=8760)
    template_reference: str | None = Field(default=None, max_length=200)
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=12000)

    @model_validator(mode="after")
    def require_change(self):
        if all(value is None for value in (self.stage, self.interval_hours, self.template_reference, self.subject, self.body)):
            raise ValueError("At least one follow-up field must be updated.")
        return self


class FollowUpListInput(StrictActionInput):
    opportunity_reference: str | None = Field(default=None, max_length=200)
    status: Literal["pending", "due", "sent", "skipped", "cancelled", "failed"] | None = None
    overdue_only: bool = False
    upcoming_only: bool = False
    limit: int = Field(default=20, ge=1, le=50)


class FollowUpConfigChangeInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    interval_days: int | None = Field(default=None, ge=1, le=365)
    max_retries: int | None = Field(default=None, ge=0, le=20)

    @model_validator(mode="after")
    def require_change(self):
        if self.interval_days is None and self.max_retries is None:
            raise ValueError("Provide a follow-up interval or retry limit to change.")
        return self


class ReminderListInput(StrictActionInput):
    unread_only: bool = False
    limit: int = Field(default=20, ge=1, le=50)


class ReminderCreateInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=1000)
    due_in_hours: int | None = Field(default=None, ge=1, le=8760)
    follow_up_reference: str | None = Field(default=None, max_length=200)


class ReminderTargetInput(StrictActionInput):
    reminder_reference: str = Field(min_length=1, max_length=200)


class ReminderResolutionInput(StrictActionInput):
    reminder_reference: str = Field(min_length=1, max_length=200)
    resolution: str = Field(min_length=1, max_length=500)


class EscalationCreateInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    reason: Literal["overdue_follow_up", "repeated_delivery_failure", "unassigned_opportunity", "client_response_attention", "long_inactive_opportunity"]
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    recipient_role: Literal["admin", "team_manager", "employee"] | None = None
    follow_up_reference: str | None = Field(default=None, max_length=200)
    contact_reference: str | None = Field(default=None, max_length=200)
    details: str | None = Field(default=None, max_length=1000)


class EscalationListInput(StrictActionInput):
    opportunity_reference: str | None = Field(default=None, max_length=200)
    active_only: bool = True
    limit: int = Field(default=20, ge=1, le=50)


class EscalationTargetInput(StrictActionInput):
    escalation_reference: str = Field(min_length=1, max_length=200)
    resolution: str | None = Field(default=None, max_length=1000)


class AssignmentListInput(StrictActionInput):
    limit: int = Field(default=20, ge=1, le=50)


class ProposalMilestoneInput(StrictActionInput):
    title: str = Field(min_length=1, max_length=200)
    deliverable: str | None = Field(default=None, max_length=1000)
    target_date: date | None = None


class ProposalDraftInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)
    purpose: str | None = Field(default=None, max_length=500)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    scope_of_work: str | None = Field(default=None, max_length=4000)
    objectives: str | None = Field(default=None, max_length=4000)
    deliverables: str | None = Field(default=None, max_length=4000)
    milestones: tuple["ProposalMilestoneInput", ...] = Field(default=(), max_length=30)
    assumptions: str | None = Field(default=None, max_length=4000)
    exclusions: str | None = Field(default=None, max_length=4000)
    estimated_timeline: str | None = Field(default=None, max_length=500)
    template_reference: str | None = Field(default=None, max_length=200)


class ProposalHistoryInput(StrictActionInput):
    deal_reference: str | None = Field(default=None, max_length=200)
    proposal_reference: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, max_length=40)
    limit: int = Field(default=20, ge=1, le=50)


class ProposalUpdateDraftInput(StrictActionInput):
    proposal_reference: str = Field(min_length=1, max_length=200)
    revision_reason: str = Field(min_length=1, max_length=500)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    scope_of_work: str | None = Field(default=None, max_length=4000)
    objectives: str | None = Field(default=None, max_length=4000)
    deliverables: str | None = Field(default=None, max_length=4000)
    milestones: tuple[ProposalMilestoneInput, ...] | None = Field(default=None, max_length=30)
    assumptions: str | None = Field(default=None, max_length=4000)
    exclusions: str | None = Field(default=None, max_length=4000)
    estimated_timeline: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_proposal_change(self):
        if all(getattr(self, name) is None for name in (
            "title", "description", "scope_of_work", "objectives", "deliverables", "milestones",
            "assumptions", "exclusions", "estimated_timeline",
        )):
            raise ValueError("At least one proposal field must be updated.")
        return self


class ProposalReviewInput(StrictActionInput):
    proposal_reference: str = Field(min_length=1, max_length=200)
    comments: str | None = Field(default=None, max_length=1000)


class ProposalRejectionInput(StrictActionInput):
    proposal_reference: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=500)


class CounterofferDecisionInput(StrictActionInput):
    counteroffer_reference: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


class PricingLineInput(StrictActionInput):
    item_name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    quantity: Decimal = Field(default=Decimal("1"), gt=0, allow_inf_nan=False)
    unit: str = Field(default="unit", min_length=1, max_length=50)
    unit_price: Decimal = Field(ge=0, allow_inf_nan=False)
    discount_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100, allow_inf_nan=False)
    tax_rate: Decimal = Field(default=Decimal("0"), ge=0, le=100, allow_inf_nan=False)


class PricingDraftInput(StrictActionInput):
    proposal_reference: str = Field(min_length=1, max_length=200)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    pricing_type: Literal["fixed", "hourly", "milestone", "custom"] | None = None
    line_items: tuple[PricingLineInput, ...] = Field(min_length=1, max_length=20)


class PricingApprovalInput(StrictActionInput):
    proposal_reference: str = Field(min_length=1, max_length=200)
    comments: str | None = Field(default=None, max_length=1000)


class DealCreateInput(StrictActionInput):
    opportunity_reference: str = Field(min_length=1, max_length=200)
    contact_reference: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)


class DealHistoryInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)


class DealNextActionInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)
    next_action: str = Field(min_length=1, max_length=500)


class DealStateInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=500)


class DealClosureInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)
    outcome: Literal["WON", "LOST"]
    reason: str = Field(min_length=1, max_length=500)


class DealReopenInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)
    stage: DealStage
    reason: str = Field(min_length=1, max_length=500)


class NegotiationListInput(StrictActionInput):
    deal_reference: str | None = Field(default=None, max_length=200)
    proposal_reference: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=20, ge=1, le=50)


class CounterofferDraftInput(StrictActionInput):
    negotiation_reference: str = Field(min_length=1, max_length=200)
    counteroffer_amount: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    requested_scope_changes: str | None = Field(default=None, max_length=4000)
    requested_timeline_changes: str | None = Field(default=None, max_length=1000)
    payment_term_changes: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=1000)


class BusinessAnalyticsInput(StrictActionInput):
    period: Literal["today", "week", "month", "custom", "all"] = "month"
    start_date: date | None = None
    end_date: date | None = None
    team_reference: str | None = Field(default=None, max_length=200)
    employee_reference: str | None = Field(default=None, max_length=200)
    platform: str | None = Field(default=None, max_length=40)
    technology: str | None = Field(default=None, max_length=80)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")

    @model_validator(mode="after")
    def validate_period(self):
        if self.period == "custom" and (self.start_date is None or self.end_date is None):
            raise ValueError("A custom report needs both start and end dates.")
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("The report start date must not be after its end date.")
        if (self.start_date or self.end_date) and self.period != "custom":
            raise ValueError("Explicit dates are supported only for a custom period.")
        return self


class DealTransitionInput(StrictActionInput):
    deal_reference: str = Field(min_length=1, max_length=200)
    requested_stage: str = Field(min_length=1, max_length=80)
    reason: str | None = Field(default=None, max_length=500)


class AutomationChangeInput(StrictActionInput):
    scope: Literal["organization", "job"] = "organization"
    requested_state: Literal["pause", "resume", "enabled", "disabled"] | None = None
    job_id: str | None = Field(default=None, max_length=200)
    job_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.-]{1,79}$")
    workflow_template: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_.-]{1,79}$")
    daily_execution_budget: int | None = Field(default=None, ge=0, le=1000)
    provider_request_budget: int | None = Field(default=None, ge=0, le=1000)
    timezone_name: str | None = Field(default=None, min_length=1, max_length=100)
    quiet_hours_enabled: bool | None = None
    quiet_hours_start: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    quiet_hours_end: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    details: str | None = Field(default=None, max_length=500)


class AutomationScheduleInput(StrictActionInput):
    workflow_template: Literal[
        "business-report", "deal-review", "discovery-qualification-prioritization", "truelancer-discovery",
        "qualification-assignment-outreach", "reply-follow-up", "proposal-pricing-review",
        "follow-up-review",
    ]
    frequency: Literal["once", "daily", "weekly", "monthly"] = "daily"
    time_of_day: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    run_at: datetime | None = None
    weekday: int | None = Field(default=None, ge=0, le=6)
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    timezone_name: str | None = Field(default=None, min_length=1, max_length=100)
    name: str = Field(default="Assistant-proposed internal workflow", min_length=1, max_length=120)
    discovery_query: str = Field(default="public freelance listings", min_length=2, max_length=120)
    discovery_max_pages: int = Field(default=1, ge=1, le=3)
    discovery_technology: str | None = Field(default=None, min_length=1, max_length=80)
    discovery_minimum_budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    discovery_maximum_budget: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    discovery_budget_currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")

    @model_validator(mode="after")
    def schedule_shape(self):
        if self.frequency == "once":
            if self.run_at is None or self.run_at.tzinfo is None or self.run_at.utcoffset() is None:
                raise ValueError("A one-time workflow needs a timezone-aware run_at value.")
        elif self.time_of_day is None:
            raise ValueError("A recurring workflow needs a local time of day.")
        if self.frequency == "weekly" and self.weekday is None:
            raise ValueError("A weekly schedule needs a weekday.")
        if self.frequency == "monthly" and self.day_of_month is None:
            raise ValueError("A monthly schedule needs a day of the month.")
        if ((self.discovery_minimum_budget is not None or self.discovery_maximum_budget is not None)
                and self.discovery_budget_currency is None):
            raise ValueError("A currency code is required for discovery budget filters.")
        if (self.discovery_minimum_budget is not None and self.discovery_maximum_budget is not None
                and self.discovery_minimum_budget > self.discovery_maximum_budget):
            raise ValueError("The minimum discovery budget cannot exceed the maximum.")
        return self


class AutomationHistoryInput(StrictActionInput):
    period: Literal["today", "yesterday", "week", "all"] = "all"
    limit: int = Field(default=20, ge=1, le=100)


class OpportunitySummary(StrictActionInput):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=80)
    required_technologies: tuple[str, ...] = ()
    qualifying_status: str | None = Field(default=None, max_length=40)
    status: str | None = Field(default=None, max_length=40)
    stage: str | None = Field(default=None, max_length=40)
    summary: str | None = Field(default=None, max_length=300)


class OpportunitySearchOutput(StrictActionInput):
    available: bool = True
    intent: str = "opportunity_search"
    records: tuple[OpportunitySummary, ...] = ()
    limitation: str | None = Field(default=None, max_length=300)


class UnavailableActionOutput(StrictActionInput):
    available: bool = False
    message: str = Field(default="This action is not available.", max_length=300)


class ActionItem(StrictActionInput):
    id: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=80)
    source: str | None = Field(default=None, max_length=80)
    original_url: str | None = Field(default=None, max_length=2048)
    status: str | None = Field(default=None, max_length=80)
    is_private_intake: bool | None = None
    is_assignable: bool | None = None
    association_id: str | None = Field(default=None, max_length=200)
    qualification_score: float | None = Field(default=None, ge=0, le=100)
    priority: str | None = Field(default=None, max_length=40)
    eligibility_status: str | None = Field(default=None, max_length=40)
    qualification_status: str | None = Field(default=None, max_length=40)
    score: float | None = Field(default=None, ge=0, le=100)
    missing_evidence: tuple[str, ...] = Field(default=(), max_length=7)
    eligibility_reasons: tuple[str, ...] = Field(default=(), max_length=12)
    persisted: bool | None = None
    required_technologies: tuple[str, ...] = Field(default=(), max_length=20)
    budget: str | None = Field(default=None, max_length=200)
    currency: str | None = Field(default=None, max_length=12)
    ranking_reason: str | None = Field(default=None, max_length=400)
    recommended_next_action: str | None = Field(default=None, max_length=300)
    needs_attention: bool | None = None
    attention_reason: str | None = Field(default=None, max_length=300)
    details: dict[str, object] | None = None


class ActionItemsOutput(StrictActionInput):
    available: bool = True
    message: str = Field(min_length=1, max_length=1200)
    items: tuple[ActionItem, ...] = Field(default=(), max_length=100)
    outcome_reporting_available: bool | None = None
    ranking_basis: str | None = Field(default=None, max_length=80)


class DuplicateCheckOutput(StrictActionInput):
    available: bool = True
    duplicate: bool
    message: str = Field(min_length=1, max_length=300)
    matches: tuple[ActionItem, ...] = Field(default=(), max_length=10)


class IntakeSubmitOutput(StrictActionInput):
    available: bool = True
    intake_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=80)
    status: str = Field(min_length=1, max_length=40)
    is_private_intake: bool = True
    is_assignable: bool = False
    message: str = Field(min_length=1, max_length=300)


InputT = TypeVar("InputT", bound=BaseModel)
OutputT = TypeVar("OutputT", bound=BaseModel)
ActionHandler = Callable[..., OutputT]


@dataclass(frozen=True)
class AgentActionDefinition(Generic[InputT, OutputT]):
    action_id: str
    name: str
    description: str
    input_model: type[InputT]
    output_model: type[OutputT]
    category: ActionCategory
    risk: ActionRisk
    required_authorization_capability: str
    allowed_roles: frozenset[str]
    invocation_modes: tuple[InvocationMode, ...] = (InvocationMode.NATURAL_LANGUAGE,)
    confirmation_required: bool = False
    domain_approvals: tuple[str, ...] = ()
    operational_feature_gates: tuple[str, ...] = ()
    idempotency_required: bool = False
    external_side_effect: bool = False
    approval_execution_enabled: bool = False
    handler: ActionHandler[InputT, OutputT] | None = None
    availability_reason: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:[._][a-z0-9]+)+", self.action_id):
            raise ValueError("Action identifiers must be stable dotted names.")
        if not self.name.strip() or not self.description.strip():
            raise ValueError("Action name and description are required.")
        if not self.required_authorization_capability.strip():
            raise ValueError("Every action requires an authorization capability.")
        if not self.allowed_roles or not self.allowed_roles <= {
            "admin", "team_manager", "employee", "viewer"
        }:
            raise ValueError("Action roles must be known organization roles.")
        if self.handler is None and not self.availability_reason:
            raise ValueError("An action without a handler must state why it is unavailable.")

    @property
    def available(self) -> bool:
        return self.handler is not None

    def catalog_entry(self) -> ActionCatalogEntry:
        return ActionCatalogEntry(
            action_id=self.action_id,
            name=self.name,
            description=self.description,
            category=self.category,
            risk=self.risk,
            required_authorization_capability=self.required_authorization_capability,
            allowed_roles=tuple(sorted(self.allowed_roles)),
            invocation_modes=self.invocation_modes,
            confirmation_required=self.confirmation_required,
            domain_approvals=self.domain_approvals,
            operational_feature_gates=self.operational_feature_gates,
            idempotency_required=self.idempotency_required,
            external_side_effect=self.external_side_effect,
            available=self.available,
            availability_reason=self.availability_reason,
        )


class UnknownActionError(LookupError):
    pass


class DuplicateActionError(ValueError):
    pass


class SealedActionRegistryError(RuntimeError):
    pass


class AgentActionRegistry:
    """Exact-identifier registry; sealed registries cannot be mutated."""

    def __init__(self, definitions=(), *, sealed: bool = False) -> None:
        self._definitions: dict[str, AgentActionDefinition] = {}
        self._sealed = False
        for definition in definitions:
            self.register(definition)
        self._sealed = bool(sealed)

    def register(self, definition: AgentActionDefinition) -> None:
        if self._sealed:
            raise SealedActionRegistryError("The action registry is sealed.")
        if definition.action_id in self._definitions:
            raise DuplicateActionError(f"Action '{definition.action_id}' is already registered.")
        self._definitions[definition.action_id] = definition

    def seal(self) -> "AgentActionRegistry":
        self._sealed = True
        return self

    def resolve(self, action_id: str) -> AgentActionDefinition:
        definition = self._definitions.get(action_id)
        if definition is None:
            raise UnknownActionError("The requested action is not registered.")
        return definition

    def contains(self, action_id: str) -> bool:
        return action_id in self._definitions

    def catalog(self) -> tuple[ActionCatalogEntry, ...]:
        return tuple(self._definitions[key].catalog_entry() for key in sorted(self._definitions))

    def identifiers(self) -> tuple[str, ...]:
        return tuple(sorted(self._definitions))


def _unavailable(
    action_id: str,
    name: str,
    description: str,
    input_model: type[BaseModel],
    category: ActionCategory,
    risk: ActionRisk,
    capability: str,
    *,
    roles: frozenset[str] = frozenset({"admin", "team_manager", "employee"}),
    invocation_modes: tuple[InvocationMode, ...] = (InvocationMode.NATURAL_LANGUAGE,),
    confirmation: bool = True,
    approvals: tuple[str, ...] = (),
    gates: tuple[str, ...] = (),
    idempotency: bool = True,
    external: bool = False,
    reason: str = "No verified assistant handler is enabled in Batch A.",
) -> AgentActionDefinition:
    return AgentActionDefinition(
        action_id=action_id,
        name=name,
        description=description,
        input_model=input_model,
        output_model=UnavailableActionOutput,
        category=category,
        risk=risk,
        required_authorization_capability=capability,
        allowed_roles=roles,
        invocation_modes=invocation_modes,
        confirmation_required=confirmation,
        domain_approvals=approvals,
        operational_feature_gates=gates,
        idempotency_required=idempotency,
        external_side_effect=external,
        availability_reason=reason,
    )


def build_agent_action_registry(opportunity_retriever, *, domain_actions=None, automation_actions=None) -> AgentActionRegistry:
    """Build the fixed catalog and bind only verified scoped service handlers."""
    retriever_available = callable(getattr(opportunity_retriever, "retrieve", None))

    def read_application(context: TrustedBusinessContext, args: BaseModel, *, expected_intent: str):
        query = getattr(args, "query", None)
        if not isinstance(query, str) or not query.strip():
            query = "business activity summary" if expected_intent == "analytics" else "opportunities"
        typed_retrieve = getattr(opportunity_retriever, "retrieve_for_action", None)
        if callable(typed_retrieve):
            result = typed_retrieve(context, query, expected_intent=expected_intent)
        else:
            result = opportunity_retriever.retrieve(context, query)
        if not all(hasattr(result, name) for name in ("intent", "available", "records", "limitation")):
            raise TypeError("Application retriever returned an invalid result.")
        if not result.available:
            return OpportunitySearchOutput(available=False, intent=expected_intent, limitation=result.limitation)
        if result.intent != expected_intent:
            return OpportunitySearchOutput(
                available=False, intent=expected_intent,
                limitation="The requested application data is unavailable through this action.",
            )
        summaries = []
        for row in result.records[: args.limit]:
            if row.get("organization_id") != context.organization_id:
                raise PermissionError("Opportunity data did not match verified organization scope.")
            summaries.append(OpportunitySummary(
                id=str(row.get("id") or ""),
                title=str(row.get("title") or ""),
                category=str(row["category"])[:80] if row.get("category") else None,
                required_technologies=tuple(
                    str(value)[:60] for value in row.get("required_technologies", [])[:20]
                    if isinstance(value, str)
                ) if isinstance(row.get("required_technologies", []), list) else (),
                qualifying_status=str(row.get("qualifying_status") or row.get("qualification_status") or "unknown")[:40],
                status=str(row.get("status"))[:40] if row.get("status") else None,
                stage=str(row.get("stage"))[:40] if row.get("stage") else None,
                summary=str(row.get("summary"))[:300] if row.get("summary") else None,
            ))
        return OpportunitySearchOutput(intent=expected_intent, records=tuple(summaries))

    def search_opportunities(context: TrustedBusinessContext, args: OpportunitySearchInput):
        return read_application(context, args, expected_intent="opportunity_search")

    def read_activity_summary(context: TrustedBusinessContext, args: RecordSearchInput):
        return read_application(context, args, expected_intent="analytics")

    all_roles = frozenset({"admin", "team_manager", "employee"})
    read_roles = frozenset({"admin", "team_manager", "employee"})
    entries: list[AgentActionDefinition] = [
        AgentActionDefinition(
            action_id="opportunities.search",
            name="Search organization opportunities",
            description="Search already-persisted opportunities visible to the authenticated member.",
            input_model=OpportunitySearchInput,
            output_model=OpportunitySearchOutput,
            category=ActionCategory.READ_ONLY_RETRIEVAL,
            risk=ActionRisk.LOW,
            required_authorization_capability="opportunities.read",
            allowed_roles=read_roles,
            confirmation_required=False,
            idempotency_required=False,
            handler=search_opportunities if retriever_available else None,
            availability_reason=(None if retriever_available else
                                 "The scoped persistent application retriever is unavailable."),
        ),
        AgentActionDefinition(
            action_id="analytics.activity_summary",
            name="Read business activity summary",
            description="Read a bounded organization-scoped aggregate summary; it is not an event-by-event timeline.",
            input_model=RecordSearchInput,
            output_model=OpportunitySearchOutput,
            category=ActionCategory.READ_ONLY_RETRIEVAL,
            risk=ActionRisk.LOW,
            required_authorization_capability="analytics.read",
            allowed_roles=read_roles,
            confirmation_required=False,
            idempotency_required=False,
            handler=read_activity_summary if retriever_available else None,
            availability_reason=(None if retriever_available else
                                 "The scoped persistent application retriever is unavailable."),
        ),
        _unavailable("opportunities.rank", "Rank opportunities", "Return commercially ranked qualified opportunities.", OpportunityRankInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "opportunities.rank",
                     roles=frozenset({"admin", "team_manager", "employee"}),
                     confirmation=False, idempotency=False, reason="A scoped qualification repository is unavailable."),
        _unavailable("discovery.run", "Run project discovery", "Fetch a bounded set of public Truelancer listings through ScraperAPI, privately persist valid listings, then apply requested display filters.", DiscoveryRunInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.HIGH, "discovery.run", gates=("TRUELANCER_AUTOMATED_DISCOVERY_ENABLED",),
                     roles=frozenset({"admin"}), confirmation=True,
                     reason="Automated discovery requires the configured ScraperAPI provider and explicit server feature gate."),
        _unavailable("intakes.list", "List private discovery intake", "Retrieve organization-private discovery intake records.", IntakeListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "intakes.read",
                     roles=frozenset({"admin", "team_manager", "employee"}), confirmation=False, idempotency=False),
        _unavailable("intakes.canonical_matches", "Find existing canonical matches", "Find exact URL matches for one private intake record so an Admin can review a safe link.", IntakeCanonicalMatchInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "intakes.review",
                     roles=frozenset({"admin"}), confirmation=False, idempotency=False),
        _unavailable("intakes.promote", "Promote reviewed Truelancer intake", "Promote one reviewed Truelancer private intake record through the existing tenant-scoped promotion RPC; qualification remains subject to the active organization rules.", IntakePromotionInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "intakes.promote",
                     roles=frozenset({"admin"}), approvals=("admin_intake_promotion_review",),
                     gates=("INTAKE_PROMOTION_ENABLED",)),
        _unavailable("intakes.link_existing", "Link reviewed intake to an existing project", "After Admin approval, link one private intake record to an already existing canonical project; never publishes or creates a canonical record.", IntakeLinkInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "intakes.link",
                     roles=frozenset({"admin"}), approvals=("admin_intake_link_review",)),
        _unavailable("intakes.submit", "Add a project to private intake", "Save a user-supplied listing to organization-private review without publishing or assigning it.", ManualIntakeSubmitInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "intakes.submit",
                     roles=frozenset({"admin", "team_manager", "employee"}),
                     confirmation=True, idempotency=True,
                     reason="A trusted private-intake repository is unavailable."),
        _unavailable("opportunities.check_duplicate", "Check for an existing listing", "Check the canonical corpus and the caller's authorized private intake for an exact URL match.", DuplicateCheckInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "opportunities.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("qualification.evaluate", "Evaluate opportunity", "Evaluate eligibility and qualification under the active organization configuration.", OpportunityTargetInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.MODERATE, "qualification.evaluate", roles=frozenset({"admin"}),
                     gates=("QUALIFICATION_ATOMIC_RPC_ENABLED",), confirmation=True, idempotency=True,
                     reason="An enabled qualification configuration and atomic persistence are required."),
        _unavailable("qualification.evaluate_batch", "Evaluate pending opportunities", "Evaluate a bounded set of pending organization opportunities under the active qualification configuration.", QualificationBatchInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.MODERATE, "qualification.evaluate", roles=frozenset({"admin"}),
                     gates=("QUALIFICATION_ATOMIC_RPC_ENABLED",), confirmation=True, idempotency=True,
                     reason="An enabled qualification configuration and atomic persistence are required."),
        _unavailable("qualification.history", "Read qualification history", "Retrieve evidence and qualification history for an opportunity.", QualificationHistoryInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "qualification.history", roles=frozenset({"admin"}), confirmation=False, idempotency=False),
        _unavailable("discovery.capabilities", "Read discovery platform capabilities", "Show configured platform capabilities and distinguish supported automation from manual-only work.", NoArguments,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "platforms.capabilities",
                     roles=frozenset({"admin", "team_manager", "employee", "viewer"}), confirmation=False,
                     idempotency=False,
                     reason="The platform capability registry is unavailable."),
        _unavailable("knowledge.search", "Search approved company knowledge", "Search only active, approved Knowledge Base versions for the authenticated organization.", KnowledgeSearchInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "knowledge.read",
                     roles=read_roles, confirmation=False, idempotency=False,
                     reason="The approved, organization-scoped Knowledge Base retriever is unavailable."),
        _unavailable("notifications.list", "List my notifications", "Retrieve notifications addressed to the authenticated organization member.", NotificationListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "notifications.read",
                     roles=frozenset({"admin", "team_manager", "employee", "viewer"}),
                     confirmation=False, idempotency=False,
                     reason="The recipient-scoped notification repository is unavailable."),
        _unavailable("notifications.mark_read", "Mark my notification as read", "Mark one notification addressed to the authenticated member as read.", NotificationTargetInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.LOW, "notifications.write",
                     roles=frozenset({"admin", "team_manager", "employee", "viewer"})),
        _unavailable("notifications.mark_all_read", "Mark my notifications as read", "Mark notifications addressed to the authenticated member as read in the existing bounded repository operation.", NoArguments,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.LOW, "notifications.write",
                     roles=frozenset({"admin", "team_manager", "employee", "viewer"})),
        _unavailable("exports.projects", "Prepare a secure project export", "Prepare an authenticated download through the existing organization-scoped project export endpoint; only the authorized user downloads the generated file.", ProjectExportInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "exports.read",
                     roles=frozenset({"admin", "team_manager", "employee", "viewer"}),
                     confirmation=False, idempotency=False,
                     reason="The authenticated project export endpoint is unavailable."),
        _unavailable("discovery.compare_outcomes", "Compare platform outcomes", "Compare platforms using persisted organization outcome events only.", NoArguments,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "platforms.outcomes.read",
                     roles=frozenset({"admin", "team_manager"}), confirmation=False,
                     idempotency=False,
                     gates=("PLATFORM_OUTCOME_LEDGER_ENABLED",),
                     reason="The organization platform outcome ledger is not enabled."),
        _unavailable("team.eligible_employees", "List eligible employees", "Retrieve employees eligible for a particular assignment.", RecordSearchInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "team.workforce.read", roles=frozenset({"admin", "team_manager"}), confirmation=False, idempotency=False),
        _unavailable("team.availability", "Read team availability", "Retrieve authorized team availability and workload.", RecordSearchInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "team.workforce.read", roles=frozenset({"admin", "team_manager"}), confirmation=False, idempotency=False),
        _unavailable("assignments.unassigned", "List unassigned qualified opportunities", "List only approved, assignable opportunities not currently assigned.", AssignmentListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "assignments.read", roles=frozenset({"admin"}), confirmation=False, idempotency=False),
        _unavailable("assignments.recommend", "Recommend a suitable employee", "Rank eligible employees using explicitly recorded project requirements, verified employee skills, availability, capacity and workload; report skill fit as unknown when evidence is missing.", OpportunityTargetInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "team.workforce.read", roles=frozenset({"admin", "team_manager"}), confirmation=False, idempotency=False),
        _unavailable("assignments.create", "Assign opportunity", "Assign a qualified opportunity to an eligible employee.", AssignmentInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "assignments.write", roles=frozenset({"admin"})),
        _unavailable("assignments.auto_assign_qualified", "Assign approved opportunities", "Assign a bounded set of approved unassigned opportunities through the configured round-robin service.", AssignmentBatchInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.MODERATE, "assignments.write", roles=frozenset({"admin"})),
        _unavailable("assignments.reassign", "Reassign opportunity", "Reassign an opportunity within verified team scope.", AssignmentInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "assignments.reassign", roles=frozenset({"admin", "team_manager"})),
        _unavailable("assignments.history", "Read assignment history", "Retrieve assignment history visible to the authenticated member.", OpportunityTargetInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "assignments.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("assignments.collaborator_add", "Add an assignment collaborator", "Add an active eligible team member as a collaborator without changing the responsible owner.", CollaboratorInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "assignments.write", roles=frozenset({"admin", "team_manager"})),
        _unavailable("assignments.collaborator_remove", "Remove an assignment collaborator", "Remove a current collaborator while preserving the responsible owner.", CollaboratorInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "assignments.write", roles=frozenset({"admin", "team_manager"})),
        _unavailable("communications.contacts", "Review opportunity contacts", "List authorized contact records and their verification and opt-out status.", ContactListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "communications.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("communications.templates", "List communication templates", "List active organization templates by supported purpose.", TemplateListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "communications.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("communications.prepare_outreach", "Prepare outreach draft", "Create a private draft for human review without dispatch.", OutreachDraftInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "communications.draft"),
        _unavailable("communications.edit_draft", "Revise an unsent communication draft", "Save a new manual-review revision of an authorized unsent draft; the original is preserved.", DraftEditInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "communications.draft"),
        _unavailable("communications.dispatch", "Dispatch approved communication", "Send an already approved communication using an authorized provider.", CommunicationDispatchInput,
                     ActionCategory.EXTERNAL_COMMUNICATION, ActionRisk.CRITICAL, "communications.dispatch",
                     roles=frozenset({"admin"}), approvals=("authorized_message_dispatch",),
                     gates=("EXTERNAL_EMAIL_DISPATCH_ENABLED",), external=True,
                     reason="Email dispatch requires the explicit provider and organization gates."),
        _unavailable("communications.history", "Read communication history", "Retrieve authorized conversation and message status and history.", CommunicationHistoryInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "communications.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("communications.record_reply", "Record a manually received client reply", "Persist a reply received outside ScrapeScout and apply opt-out or decline stop conditions.", InboundReplyInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "communications.write", roles=read_roles),
        _unavailable("communications.review_reply", "Classify a conversation reply", "Classify the latest authorized reply locally and recommend a next step.", ConversationTargetInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "communications.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("follow_ups.schedule", "Schedule follow-up", "Create a follow-up under verified communication and stop-condition rules.", FollowUpInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "follow_ups.write"),
        _unavailable("follow_ups.cancel", "Cancel follow-up", "Cancel a follow-up when the domain rules permit it.", FollowUpInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "follow_ups.write"),
        _unavailable("follow_ups.update", "Update follow-up", "Update a pending manual follow-up under the saved organization policy and preserve its history.", FollowUpUpdateInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "follow_ups.write",
                     gates=("BUSINESS_FOLLOW_UP_EDIT_ENABLED",)),
        _unavailable("follow_ups.list", "List follow-ups", "List authorized pending, upcoming, overdue, or historical follow-up tasks.", FollowUpListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "follow_ups.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("follow_ups.update_config", "Update follow-up policy", "Change an opportunity's manual follow-up interval or retry limit through its existing Admin-only configuration service.", FollowUpConfigChangeInput,
                     ActionCategory.AUTOMATION_CONFIGURATION, ActionRisk.MODERATE, "follow_ups.configure", roles=frozenset({"admin"})),
        _unavailable("reminders.create", "Create an internal reminder", "Create a tenant-scoped internal reminder for the authenticated user.", ReminderCreateInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "reminders.write", roles=frozenset({"admin", "employee"})),
        _unavailable("reminders.list", "List internal reminders", "Retrieve reminders assigned to the authenticated user.", ReminderListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "reminders.read", roles=frozenset({"admin", "employee"}), confirmation=False, idempotency=False),
        _unavailable("reminders.acknowledge", "Acknowledge an internal reminder", "Mark a reminder assigned to the authenticated user as read.", ReminderTargetInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.LOW, "reminders.write", roles=frozenset({"admin", "employee"})),
        _unavailable("reminders.resolve", "Resolve an internal reminder", "Resolve a reminder assigned to the authenticated user with an audited note.", ReminderResolutionInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "reminders.write", roles=frozenset({"admin", "employee"}),
                     gates=("BUSINESS_REMINDER_RESOLUTION_ENABLED",)),
        _unavailable("communications.prepare_reply", "Prepare reply draft", "Prepare a private reply draft for human review.", ReplyDraftInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "communications.draft"),
        _unavailable("escalations.create", "Escalate an opportunity", "Create an internal escalation for an authorized actor to review.", EscalationCreateInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.HIGH, "escalations.create", roles=frozenset({"admin", "employee"})),
        _unavailable("escalations.list", "List internal escalations", "List authorized active or historical escalation records.", EscalationListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "escalations.read", roles=frozenset({"admin", "employee"}), confirmation=False, idempotency=False),
        _unavailable("escalations.acknowledge", "Acknowledge an escalation", "Acknowledge an escalation assigned to the authenticated actor.", EscalationTargetInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "escalations.write", roles=frozenset({"admin", "employee"})),
        _unavailable("escalations.resolve", "Resolve an escalation", "Resolve an escalation with a documented outcome.", EscalationTargetInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "escalations.write", roles=frozenset({"admin", "employee"})),
        _unavailable("deals.read", "Read deal status", "Retrieve deal state within authorized organization and assignment scope.", RecordSearchInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "deals.read", roles=read_roles, confirmation=False),
        _unavailable("deals.create", "Create an eligible deal", "Create an internal deal only for an approved opportunity with a verified active assignment.", DealCreateInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.HIGH, "deals.create"),
        _unavailable("deals.history", "Read deal history", "Review authorized deal stages, ownership changes, and activity history.", DealHistoryInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "deals.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("deals.update_next_action", "Update a deal next action", "Record an internal next step without changing client commitments.", DealNextActionInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.MODERATE, "deals.update"),
        _unavailable("deals.hold", "Put a deal on hold", "Place an authorized open deal on hold with an audit record.", DealStateInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "deals.transition"),
        _unavailable("deals.resume", "Resume a deal", "Resume an authorized held deal through the existing state machine.", DealStateInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "deals.transition"),
        _unavailable("proposals.create_draft", "Create proposal draft", "Create an internal proposal draft without sharing it externally.", ProposalDraftInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.MODERATE, "proposals.write"),
        _unavailable("proposals.update_draft", "Revise proposal draft", "Save a revised, versioned internal proposal draft for the authorized deal owner.", ProposalUpdateDraftInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "proposals.write"),
        _unavailable("proposals.submit_review", "Submit proposal for internal review", "Move an internal draft into the existing proposal approval workflow; nothing is sent externally.", ProposalReviewInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.HIGH, "proposals.write"),
        _unavailable("proposals.approve", "Approve a proposal internally", "Record an Admin's independent internal proposal approval; this does not share or send the proposal.", ProposalReviewInput,
                     ActionCategory.SENSITIVE_COMMERCIAL, ActionRisk.CRITICAL, "proposals.approve",
                     roles=frozenset({"admin"})),
        _unavailable("proposals.reject", "Reject a proposal internally", "Record an Admin's proposal review decision with a reason; this does not contact the client.", ProposalRejectionInput,
                     ActionCategory.SENSITIVE_COMMERCIAL, ActionRisk.HIGH, "proposals.reject",
                     roles=frozenset({"admin"})),
        _unavailable("proposals.mark_ready", "Prepare an approved proposal for sharing", "Mark an internally approved proposal ready for an authorized sharing workflow; no external submission occurs.", ProposalReviewInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.HIGH, "proposals.share_ready",
                     roles=frozenset({"admin"})),
        _unavailable("proposals.history", "Read proposal history", "Retrieve authorized proposal versions and internal review status.", ProposalHistoryInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "proposals.read", roles=read_roles, confirmation=False),
        _unavailable("pricing.read", "Read proposal pricing", "Retrieve pricing totals and line items for an authorized proposal.", ProposalHistoryInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.HIGH, "pricing.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("pricing.save_draft", "Save an unapproved pricing draft", "Save only user-supplied pricing lines; this does not approve or submit a price.", PricingDraftInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "pricing.write"),
        _unavailable("pricing.request_approval", "Submit pricing for human review", "Submit the saved price to the existing independent pricing-approval workflow; no price is approved or sent.", PricingApprovalInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.HIGH, "pricing.write"),
        _unavailable("negotiations.list", "Review negotiation history", "Retrieve recorded negotiation rounds within the authorized deal scope.", NegotiationListInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.HIGH, "negotiations.read", roles=read_roles, confirmation=False, idempotency=False),
        _unavailable("negotiations.counteroffer_draft", "Prepare a counteroffer draft", "Save a company counteroffer as pending internal review using an approved proposal price as its baseline; nothing is sent.", CounterofferDraftInput,
                     ActionCategory.INTERNAL_RECORD_CREATION, ActionRisk.CRITICAL, "pricing.write"),
        _unavailable("negotiations.accept_counteroffer", "Record an authorized counteroffer decision", "Accept a pending counteroffer only through the separately authorized independent pricing-review capability.", CounterofferDecisionInput,
                     ActionCategory.SENSITIVE_COMMERCIAL, ActionRisk.CRITICAL, "pricing.write"),
        _unavailable("negotiations.reject_counteroffer", "Record an authorized counteroffer decision", "Reject a pending counteroffer with a reason only through the separately authorized independent pricing-review capability.", CounterofferDecisionInput,
                     ActionCategory.SENSITIVE_COMMERCIAL, ActionRisk.CRITICAL, "pricing.write"),
        _unavailable("analytics.business_summary", "Prepare business-development summary", "Calculate bounded organization metrics from authorized persisted opportunities and business records.", BusinessAnalyticsInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "analytics.read", roles=frozenset({"admin", "team_manager"}), confirmation=False, idempotency=False),
        _unavailable("deals.transition", "Transition deal stage", "Move a deal through a permitted nonterminal stage.", DealTransitionInput,
                     ActionCategory.INTERNAL_RECORD_MODIFICATION, ActionRisk.HIGH, "deals.transition"),
        _unavailable("deals.close", "Request deal closure", "Request an explicit human-authorized Won or Lost decision.", DealClosureInput,
                     ActionCategory.SENSITIVE_COMMERCIAL, ActionRisk.CRITICAL, "deals.close", roles=frozenset({"admin", "team_manager", "employee"}),
                     ),
        _unavailable("deals.reopen", "Reopen a closed deal", "Return an explicitly closed deal to an open pipeline stage with an audit record.", DealReopenInput,
                     ActionCategory.SENSITIVE_COMMERCIAL, ActionRisk.CRITICAL, "deals.reopen", roles=frozenset({"admin", "team_manager", "employee"})),
        _unavailable("automation.get_config", "Read automation configuration", "Read the authenticated organization's automation configuration.", NoArguments,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "automation.read", roles=frozenset({"admin"}), confirmation=False, idempotency=False),
        _unavailable("automation.schedule", "Configure an internal workflow schedule", "Save an internal workflow schedule disabled for Admin review; this does not start a worker.", AutomationScheduleInput,
                     ActionCategory.AUTOMATION_CONFIGURATION, ActionRisk.MODERATE, "automation.configure", roles=frozenset({"admin"})),
        _unavailable("automation.propose_config", "Propose automation change", "Prepare a proposed automation setting without applying it.", AutomationChangeInput,
                     ActionCategory.AUTOMATION_CONFIGURATION, ActionRisk.MODERATE, "automation.configure", roles=frozenset({"admin"})),
        _unavailable("automation.enable", "Enable automation", "Request activation of an explicitly approved automation policy.", AutomationChangeInput,
                     ActionCategory.AUTOMATION_CONFIGURATION, ActionRisk.HIGH, "automation.enable", roles=frozenset({"admin"}),
                     gates=("SCHEDULER_ENABLED",), approvals=("admin_automation_approval",), external=True),
        _unavailable("automation.pause", "Pause automation", "Pause organization-scoped automation where an operational worker exists.", AutomationChangeInput,
                     ActionCategory.AUTOMATION_CONFIGURATION, ActionRisk.MODERATE, "automation.pause", roles=frozenset({"admin"})),
        _unavailable("automation.resume", "Resume automation", "Resume organization-scoped automation after authorization checks.", AutomationChangeInput,
                     ActionCategory.AUTOMATION_CONFIGURATION, ActionRisk.HIGH, "automation.resume", roles=frozenset({"admin"}),
                     approvals=("admin_automation_approval",)),
        _unavailable("automation.run", "Run a saved automation workflow", "Queue a saved workflow only when all explicit worker and organization gates are open.", AutomationChangeInput,
                     ActionCategory.WORKFLOW_EXECUTION, ActionRisk.HIGH, "automation.run", roles=frozenset({"admin"}),
                     gates=("AGENT_AUTOMATION_WORKER_ENABLED", "AGENT_ACTION_PERSISTENCE_ENABLED",
                            "AGENT_WORKFLOW_PERSISTENCE_ENABLED"), approvals=("admin_automation_approval",)),
        _unavailable("execution.history", "Read execution history", "Retrieve durable agent and automation execution history.", RecordSearchInput,
                     ActionCategory.READ_ONLY_RETRIEVAL, ActionRisk.LOW, "execution.history", roles=frozenset({"admin"}), confirmation=False,
                     idempotency=False),
    ]
    if domain_actions is not None:
        def bind(action_id: str, *, input_model: type[BaseModel], output_model: type[BaseModel], handler,
                 approval_execution_enabled: bool = False, availability_reason: str | None = None,
                 required_services: tuple[str, ...] = ()) -> None:
            for index, definition in enumerate(entries):
                if definition.action_id == action_id:
                    missing_services = tuple(
                        service_name for service_name in required_services
                        if (
                            getattr(domain_actions, service_name, None) is None
                            or getattr(getattr(domain_actions, service_name, None), "context", None)
                            != getattr(domain_actions, "_context", None)
                            or getattr(getattr(domain_actions, service_name, None), "bound_organization_id", None)
                            != getattr(getattr(domain_actions, "_context", None), "organization_id", None)
                        )
                    )
                    if missing_services:
                        readable = ", ".join(name.removeprefix("_").replace("_", " ") for name in missing_services)
                        entries[index] = replace(
                            definition, input_model=input_model, output_model=output_model,
                            handler=None, availability_reason=f"Required scoped service is unavailable: {readable}.",
                            approval_execution_enabled=False,
                        )
                        return
                    entries[index] = replace(
                        definition, input_model=input_model, output_model=output_model,
                        handler=handler, availability_reason=availability_reason,
                        approval_execution_enabled=approval_execution_enabled,
                    )
                    return
            raise ValueError(f"Action '{action_id}' is missing from the fixed catalog.")

        bind("opportunities.rank", input_model=OpportunityRankInput, output_model=ActionItemsOutput,
             handler=domain_actions.rank_qualified)
        bind("discovery.run", input_model=DiscoveryRunInput, output_model=ActionItemsOutput,
             handler=domain_actions.run_discovery, approval_execution_enabled=True)
        bind("discovery.capabilities", input_model=NoArguments, output_model=ActionItemsOutput,
             handler=domain_actions.capabilities)
        bind("knowledge.search", input_model=KnowledgeSearchInput, output_model=ActionItemsOutput,
             handler=domain_actions.search_knowledge, required_services=("_knowledge",))
        bind("notifications.list", input_model=NotificationListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_notifications, required_services=("_notifications",))
        bind("notifications.mark_read", input_model=NotificationTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.mark_notification_read, approval_execution_enabled=True,
             required_services=("_notifications",))
        bind("notifications.mark_all_read", input_model=NoArguments, output_model=ActionItemsOutput,
             handler=domain_actions.mark_all_notifications_read, approval_execution_enabled=True,
             required_services=("_notifications",))
        bind("exports.projects", input_model=ProjectExportInput, output_model=ActionItemsOutput,
             handler=domain_actions.prepare_project_export)
        bind("intakes.list", input_model=IntakeListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_private_intakes)
        bind("intakes.canonical_matches", input_model=IntakeCanonicalMatchInput, output_model=ActionItemsOutput,
             handler=domain_actions.private_intake_canonical_matches)
        bind("intakes.promote", input_model=IntakePromotionInput, output_model=ActionItemsOutput,
             handler=domain_actions.promote_private_intake, approval_execution_enabled=True)
        bind("intakes.link_existing", input_model=IntakeLinkInput, output_model=ActionItemsOutput,
             handler=domain_actions.link_private_intake, approval_execution_enabled=True)
        bind("opportunities.check_duplicate", input_model=DuplicateCheckInput, output_model=DuplicateCheckOutput,
             handler=domain_actions.check_duplicate)
        bind("intakes.submit", input_model=ManualIntakeSubmitInput, output_model=IntakeSubmitOutput,
             handler=domain_actions.submit_private_intake, approval_execution_enabled=True)
        bind("qualification.evaluate", input_model=OpportunityTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.evaluate_one, approval_execution_enabled=True)
        bind("qualification.evaluate_batch", input_model=QualificationBatchInput, output_model=ActionItemsOutput,
             handler=domain_actions.evaluate_pending, approval_execution_enabled=True)
        bind("qualification.history", input_model=QualificationHistoryInput, output_model=ActionItemsOutput,
             handler=domain_actions.qualification_history)
        bind("team.eligible_employees", input_model=RecordSearchInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_eligible_employees, required_services=("_assignments",))
        bind("team.availability", input_model=RecordSearchInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_team_availability, required_services=("_assignments",))
        bind("assignments.unassigned", input_model=AssignmentListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_unassigned_qualified, required_services=("_assignments",))
        bind("assignments.recommend", input_model=OpportunityTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.recommend_assignee, required_services=("_assignments",))
        bind("assignments.create", input_model=AssignmentInput, output_model=ActionItemsOutput,
             handler=domain_actions.assign_opportunity, approval_execution_enabled=True,
             required_services=("_assignments",))
        bind("assignments.auto_assign_qualified", input_model=AssignmentBatchInput, output_model=ActionItemsOutput,
             handler=domain_actions.auto_assign_qualified, approval_execution_enabled=True,
             required_services=("_assignments",))
        bind("assignments.reassign", input_model=AssignmentInput, output_model=ActionItemsOutput,
             handler=domain_actions.reassign_opportunity, approval_execution_enabled=True,
             required_services=("_assignments",))
        bind("assignments.history", input_model=OpportunityTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.assignment_history, required_services=("_assignments",))
        bind("assignments.collaborator_add", input_model=CollaboratorInput, output_model=ActionItemsOutput,
             handler=domain_actions.add_collaborator, approval_execution_enabled=True,
             required_services=("_assignments",))
        bind("assignments.collaborator_remove", input_model=CollaboratorInput, output_model=ActionItemsOutput,
             handler=domain_actions.remove_collaborator, approval_execution_enabled=True,
             required_services=("_assignments",))
        bind("communications.contacts", input_model=ContactListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_contacts, required_services=("_communications",))
        bind("communications.templates", input_model=TemplateListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_templates, required_services=("_templates",))
        bind("communications.prepare_outreach", input_model=OutreachDraftInput, output_model=ActionItemsOutput,
             handler=domain_actions.prepare_outreach, approval_execution_enabled=True,
             required_services=("_communications",))
        bind("communications.edit_draft", input_model=DraftEditInput, output_model=ActionItemsOutput,
             handler=domain_actions.edit_draft, approval_execution_enabled=True,
             required_services=("_communications",))
        bind("communications.dispatch", input_model=CommunicationDispatchInput, output_model=ActionItemsOutput,
             handler=domain_actions.dispatch_approved_communication, approval_execution_enabled=True,
             required_services=("_communications",))
        bind("communications.history", input_model=CommunicationHistoryInput, output_model=ActionItemsOutput,
             handler=domain_actions.communication_history, required_services=("_communications",))
        bind("communications.record_reply", input_model=InboundReplyInput, output_model=ActionItemsOutput,
             handler=domain_actions.record_inbound_reply, approval_execution_enabled=True,
             required_services=("_communications",))
        bind("communications.review_reply", input_model=ConversationTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.review_reply, required_services=("_communications",))
        bind("communications.prepare_reply", input_model=ReplyDraftInput, output_model=ActionItemsOutput,
             handler=domain_actions.prepare_reply, approval_execution_enabled=True,
             required_services=("_communications",))
        bind("follow_ups.schedule", input_model=FollowUpInput, output_model=ActionItemsOutput,
             handler=domain_actions.schedule_follow_up, approval_execution_enabled=True,
             required_services=("_communications", "_follow_ups"))
        bind("follow_ups.cancel", input_model=FollowUpInput, output_model=ActionItemsOutput,
             handler=domain_actions.cancel_follow_up, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("follow_ups.update", input_model=FollowUpUpdateInput, output_model=ActionItemsOutput,
             handler=domain_actions.update_follow_up, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("follow_ups.list", input_model=FollowUpListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_follow_ups, required_services=("_follow_ups",))
        bind("follow_ups.update_config", input_model=FollowUpConfigChangeInput, output_model=ActionItemsOutput,
             handler=domain_actions.update_follow_up_config, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("reminders.create", input_model=ReminderCreateInput, output_model=ActionItemsOutput,
             handler=domain_actions.create_reminder, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("reminders.list", input_model=ReminderListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_reminders, required_services=("_follow_ups",))
        bind("reminders.acknowledge", input_model=ReminderTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.acknowledge_reminder, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("reminders.resolve", input_model=ReminderResolutionInput, output_model=ActionItemsOutput,
             handler=domain_actions.resolve_reminder, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("escalations.create", input_model=EscalationCreateInput, output_model=ActionItemsOutput,
             handler=domain_actions.create_escalation, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("escalations.list", input_model=EscalationListInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_escalations, required_services=("_follow_ups",))
        bind("escalations.acknowledge", input_model=EscalationTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.acknowledge_escalation, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("escalations.resolve", input_model=EscalationTargetInput, output_model=ActionItemsOutput,
             handler=domain_actions.resolve_escalation, approval_execution_enabled=True,
             required_services=("_follow_ups",))
        bind("deals.read", input_model=RecordSearchInput, output_model=ActionItemsOutput,
             handler=domain_actions.list_deals, required_services=("_deals",))
        bind("deals.create", input_model=DealCreateInput, output_model=ActionItemsOutput,
             handler=domain_actions.create_deal, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("deals.history", input_model=DealHistoryInput, output_model=ActionItemsOutput,
             handler=domain_actions.deal_history, required_services=("_deals",))
        bind("deals.update_next_action", input_model=DealNextActionInput, output_model=ActionItemsOutput,
             handler=domain_actions.update_deal_next_action, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("deals.hold", input_model=DealStateInput, output_model=ActionItemsOutput,
             handler=domain_actions.hold_deal, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("deals.resume", input_model=DealStateInput, output_model=ActionItemsOutput,
             handler=domain_actions.resume_deal, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("deals.transition", input_model=DealTransitionInput, output_model=ActionItemsOutput,
             handler=domain_actions.transition_deal, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("deals.close", input_model=DealClosureInput, output_model=ActionItemsOutput,
             handler=domain_actions.close_deal, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("deals.reopen", input_model=DealReopenInput, output_model=ActionItemsOutput,
             handler=domain_actions.reopen_deal, approval_execution_enabled=True,
             required_services=("_deals",))
        bind("proposals.create_draft", input_model=ProposalDraftInput, output_model=ActionItemsOutput,
             handler=domain_actions.create_proposal_draft, approval_execution_enabled=True,
             required_services=("_deals", "_proposals"))
        bind("proposals.update_draft", input_model=ProposalUpdateDraftInput, output_model=ActionItemsOutput,
             handler=domain_actions.update_proposal_draft, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("proposals.submit_review", input_model=ProposalReviewInput, output_model=ActionItemsOutput,
             handler=domain_actions.submit_proposal_review, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("proposals.approve", input_model=ProposalReviewInput, output_model=ActionItemsOutput,
             handler=domain_actions.approve_proposal, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("proposals.reject", input_model=ProposalRejectionInput, output_model=ActionItemsOutput,
             handler=domain_actions.reject_proposal, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("proposals.mark_ready", input_model=ProposalReviewInput, output_model=ActionItemsOutput,
             handler=domain_actions.mark_proposal_ready, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("proposals.history", input_model=ProposalHistoryInput, output_model=ActionItemsOutput,
             handler=domain_actions.proposal_history, required_services=("_deals", "_proposals"))
        bind("pricing.read", input_model=ProposalHistoryInput, output_model=ActionItemsOutput,
             handler=domain_actions.read_pricing, required_services=("_proposals",))
        bind("pricing.save_draft", input_model=PricingDraftInput, output_model=ActionItemsOutput,
             handler=domain_actions.save_pricing_draft, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("pricing.request_approval", input_model=PricingApprovalInput, output_model=ActionItemsOutput,
             handler=domain_actions.request_pricing_review, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("negotiations.list", input_model=NegotiationListInput, output_model=ActionItemsOutput,
             handler=domain_actions.negotiation_history, required_services=("_deals", "_proposals"))
        bind("negotiations.counteroffer_draft", input_model=CounterofferDraftInput, output_model=ActionItemsOutput,
             handler=domain_actions.create_counteroffer_draft, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("negotiations.accept_counteroffer", input_model=CounterofferDecisionInput, output_model=ActionItemsOutput,
             handler=domain_actions.decide_counteroffer, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("negotiations.reject_counteroffer", input_model=CounterofferDecisionInput, output_model=ActionItemsOutput,
             handler=domain_actions.decide_counteroffer, approval_execution_enabled=True,
             required_services=("_proposals",))
        bind("analytics.business_summary", input_model=BusinessAnalyticsInput, output_model=ActionItemsOutput,
             handler=domain_actions.business_summary,
             required_services=("_assignments", "_communications", "_follow_ups", "_deals", "_proposals"))
        if domain_actions._platform_outcomes is not None:
            bind("discovery.compare_outcomes", input_model=NoArguments, output_model=ActionItemsOutput,
                 handler=domain_actions.compare_platform_outcomes)

        if automation_actions is not None:
            bind("automation.get_config", input_model=NoArguments, output_model=ActionItemsOutput,
                 handler=automation_actions.get_configuration)
            bind("execution.history", input_model=AutomationHistoryInput, output_model=ActionItemsOutput,
                 handler=automation_actions.execution_history)
            bind("automation.propose_config", input_model=AutomationChangeInput, output_model=ActionItemsOutput,
                 handler=automation_actions.propose_configuration, approval_execution_enabled=True)
            bind("automation.schedule", input_model=AutomationScheduleInput, output_model=ActionItemsOutput,
                 handler=automation_actions.schedule_workflow, approval_execution_enabled=True)
            bind("automation.pause", input_model=AutomationChangeInput, output_model=ActionItemsOutput,
                 handler=lambda context, arguments, *, idempotency_key: automation_actions.change_state(
                     context, arguments, idempotency_key=idempotency_key, operation="pause"),
                 approval_execution_enabled=True)
            bind("automation.enable", input_model=AutomationChangeInput, output_model=ActionItemsOutput,
                 handler=lambda context, arguments, *, idempotency_key: automation_actions.change_state(
                     context, arguments, idempotency_key=idempotency_key, operation="enable"),
                 approval_execution_enabled=True)
            bind("automation.resume", input_model=AutomationChangeInput, output_model=ActionItemsOutput,
                 handler=lambda context, arguments, *, idempotency_key: automation_actions.change_state(
                     context, arguments, idempotency_key=idempotency_key, operation="resume"),
                 approval_execution_enabled=True)
            bind("automation.run", input_model=AutomationChangeInput, output_model=ActionItemsOutput,
                 handler=automation_actions.run_saved_workflow, approval_execution_enabled=True)

    return AgentActionRegistry(entries, sealed=True)
