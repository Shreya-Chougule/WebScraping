"""Local hybrid routing and a disabled-by-default structured planner boundary."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..chat.local_intelligence import (
    classify_application_intent,
    normalize_intent_text,
    _result_limit,
    strip_explicit_application_data_exclusions,
)
from ..chat.provider import external_prompt_is_eligible
from ..business_ops.models import DealStage
from .models import (
    ActionPlanStep,
    AgentActionPlan,
    ActionCategory,
    IntentKind,
    PlanStatus,
    PolicyDecision,
    PolicyStatus,
    StepStatus,
)
from .registry import AgentActionRegistry, UnknownActionError


class StrictPlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProposedStep(StrictPlanModel):
    action_id: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    depends_on: tuple[str, ...] = ()


class StructuredActionProposal(StrictPlanModel):
    steps: tuple[ProposedStep, ...] = Field(default=(), max_length=5)
    clarification_question: str | None = Field(default=None, max_length=400)
    assistant_message: str | None = Field(default=None, max_length=1200)


class SafeActionMetadata(StrictPlanModel):
    action_id: str
    name: str
    description: str
    category: ActionCategory
    available: bool


class SafePlanningRequest(StrictPlanModel):
    """Only the current user prompt and non-sensitive registry metadata cross the boundary."""

    current_user_input: str = Field(min_length=1, max_length=4000)
    # The registry is intentionally extensible and already exceeds the old
    # Batch A limit. Metadata is still fixed, non-sensitive catalog data.
    available_action_metadata: tuple[SafeActionMetadata, ...] = Field(max_length=128)
    # Used only by the backend provider rate limiter. Excluded from serialized
    # planning requests, prompts, logs, and Gemini payloads.
    requester_id: str | None = Field(default=None, max_length=200, exclude=True)


class PlanningUnavailable(RuntimeError):
    pass


@runtime_checkable
class StructuredPlanningTransport(Protocol):
    """Provider adapter contract. The output is untrusted and always revalidated."""

    def propose(self, request: SafePlanningRequest) -> StructuredActionProposal | dict[str, Any]:
        ...


class GeminiFunctionCallingPlannerTransport:
    """Adapt the existing Gemini provider to prompt-only structured planning."""

    def __init__(self, provider: Any) -> None:
        self._provider = provider

    def propose(self, request: SafePlanningRequest) -> StructuredActionProposal | dict[str, Any]:
        planner = getattr(self._provider, "plan_actions", None)
        if not callable(planner):
            raise PlanningUnavailable("Structured Gemini planning is unavailable.")
        return planner(
            user_message=request.current_user_input,
            action_metadata=[item.model_dump(mode="json") for item in request.available_action_metadata],
            external_processing_consent=True,
            requester_id=request.requester_id,
        )


class GeminiActionPlanningBoundary:
    """Consent boundary for prompt-only Gemini routing and structured proposals."""

    def __init__(
        self,
        transport: StructuredPlanningTransport | None = None,
        *,
        enabled: bool = False,
        allow_external_data: bool = False,
        allowed_data_classes: frozenset[str] = frozenset(),
    ) -> None:
        self._transport = transport
        self._enabled = bool(enabled)
        self._allow_external_data = bool(allow_external_data)
        self._allowed_data_classes = frozenset(allowed_data_classes)

    @property
    def is_available(self) -> bool:
        return bool(
            self._enabled and self._transport is not None
            and "user_prompt" in self._allowed_data_classes
        )

    def propose(
        self,
        *,
        message: str,
        registry: AgentActionRegistry,
        external_processing_consent: bool,
        requester_id: str | None = None,
    ) -> StructuredActionProposal:
        if not self.is_available:
            raise PlanningUnavailable("Structured external action planning is disabled.")
        if not external_processing_consent:
            raise PlanningUnavailable("Explicit external-processing consent is required.")
        if not external_prompt_is_eligible(message):
            raise PlanningUnavailable("The current prompt is restricted from external processing.")

        catalog = tuple(
            SafeActionMetadata(
                action_id=item.action_id,
                name=item.name,
                description=item.description,
                category=item.category,
                available=item.available,
            )
            for item in registry.catalog()
        )
        request = SafePlanningRequest(
            current_user_input=message,
            available_action_metadata=catalog,
            requester_id=requester_id,
        )
        try:
            raw = self._transport.propose(request)
            proposal = raw if isinstance(raw, StructuredActionProposal) else StructuredActionProposal.model_validate(raw)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PlanningUnavailable("The planner returned an invalid structured proposal.") from exc
        return proposal


class LocalIntentRouter:
    """Small deterministic business-command router; it never executes actions."""

    _automation_control = re.compile(r"\b(pause|stop|resume|restart)\b", re.I)
    _automation_enable = re.compile(r"\b(enable|activate|turn on|schedule|configure)\b", re.I)
    _automation_status = re.compile(r"\b(show|check|what is|what's|status of)\b.{0,70}\b(automation|workflows?)\b|\bautomation status\b", re.I)
    _provider_budget_status = re.compile(
        r"\b(?:provider|scraperapi|scraper api|discovery|request|credit)\b.{0,60}\b"
        r"(?:budget|quota|credits?|requests?\s+(?:used|remaining|left))\b|"
        r"\b(?:budget|quota|credits?|provider requests?)\b.{0,60}\b"
        r"(?:remaining|left|used|available|usage)\b",
        re.I,
    )
    _automation_history = re.compile(r"\b(show|review|list|what happened|activities?)\b.{0,90}\b(automated|automation|workflow runs?)\b|\bautomated activities\b", re.I)
    _execution_history = re.compile(r"\b(show|review|list|summari[sz]e|what happened|recent)\b.{0,90}\b(scraping activity|discovery runs?|assistant action executions?|execution history)\b|\b(scraping activity|discovery run history|assistant execution history|recent execution history)\b", re.I)
    _automation_approvals = re.compile(r"\b(which|what|show|list)\b.{0,60}\b(workflows?|actions?)\b.{0,50}\b(require|need|await|pending)\b.{0,30}\b(approval|review)\b|\bapproval requirements\b", re.I)
    _automation_run_now = re.compile(r"\b(run|execute|start)\b.{0,70}\b(workflow|automation|report|review)\b.{0,40}\b(now|today|immediately)\b|\b(run now)\b", re.I)
    _automation_schedule = re.compile(r"\b(schedule|set up|configure)\b.{0,120}\b(qualification|business report|deal review|follow[- ]?up review|proposal review|workflow|discovery|every day|daily|weekly|monthly|tomorrow)\b|\b(daily|weekly|monthly)\b.{0,50}\b(discovery|truelancer)\b|\b(enable|start|turn on)\b.{0,80}\b(daily|weekly|monthly)\b.{0,50}\b(discovery|truelancer)\b|\b(?:run|repeat|do)\b.{0,80}\b(?:tomorrow|once|one[- ]time|on\s+20\d{2}-\d{2}-\d{2})\b", re.I)
    _follow_up_config = re.compile(r"\b(change|set|update|configure)\b.{0,60}\bfollow[- ]?up\b.{0,60}\b(interval|frequency|every)\b", re.I)
    _discovery = re.compile(r"\b(find|discover|search|fetch|get)\b.{0,80}\b(projects?|opportunit(?:y|ies)|listings?)\b", re.I)
    _explicit_discovery = re.compile(r"\b(discover|fetch|scrape|run discovery|start discovery)\b", re.I)
    _rank = re.compile(r"\b(best|top|rank|prioriti[sz]e|suitable|most promising)\b.{0,100}\b(projects?|opportunit(?:y|ies)|leads?)\b|\b(projects?|opportunit(?:y|ies)|leads?)\b.{0,100}\b(suitable|most promising)\b|\b(?:top|best)\s+\d+\b", re.I)
    _rank_explanation = re.compile(r"\bwhy\b.{0,100}\b(rank(?:ed|ing)?|higher|priority)\b|\bwhy\b.{0,80}\b(opportunit\w*|project|lead)\b.{0,80}\b(rank(?:ed|ing)?|higher|priority)\b", re.I)
    _compare_platforms = re.compile(r"\b(compare|rank|show)\b.{0,80}\b(platforms?|sources?)\b.{0,80}\b(outcomes?|performance|results?)\b|\b(platforms?|sources?)\b.{0,80}\b(outcomes?|performance)\b", re.I)
    _capabilities = re.compile(
        r"\b(what|which|show|list|compare)\b.{0,70}\b(platforms?|sources?)\b.{0,70}\b(capabilit(?:y|ies)|support|automation|available)\b"
        r"|\b(what|which|show|list)\b.{0,50}\b(available|supported)\b.{0,40}\b(platforms?|sources?)\b",
        re.I,
    )
    _knowledge_search = re.compile(r"\b(knowledge base|company knowledge|approved document|company documents?|our documentation|company docs?)\b", re.I)
    _notification_list = re.compile(r"\b(notifications?|alerts?)\b", re.I)
    _notification_mark_read = re.compile(r"\b(mark|set)\b.{0,40}\b(notification|notifications|alerts?)\b.{0,40}\b(read|as read)\b", re.I)
    _export_projects = re.compile(r"\b(export|download)\b.{0,80}\b(projects?|opportunit(?:y|ies)|leads?)\b|\b(projects?|opportunit(?:y|ies)|leads?)\b.{0,80}\b(export|download)\b", re.I)
    _intake_list = re.compile(r"\b(show|list|review|open)\b.{0,80}\b(private\s+)?(discovery\s+)?intakes?\b|\bprivate\s+discovery\s+intake\b", re.I)
    _intake_submit = re.compile(r"\b(add|save|submit|put)\b.{0,80}\b(project|opportunit\w*|listing)\b.{0,50}\b(intake|review)\b|\b(add|save|submit)\b.{0,60}\b(intake|private review)\b", re.I)
    _intake_matches = re.compile(r"\b(find|show|check|review)\b.{0,80}\b(canonical matches|existing canonical projects?)\b|\b(canonical matches)\b.{0,70}\b(intake)\b", re.I)
    _intake_promote = re.compile(r"\b(promote|approve for qualification|move)\b.{0,80}\b(private\s+)?(discovery\s+)?intake\b|\bpromote\s+(?:this|that|selected)\s+intake\b", re.I)
    _intake_link = re.compile(r"\b(link|attach)\b.{0,80}\b(intake|private listing)\b.{0,100}\b(canonical project|existing project)\b", re.I)
    _duplicate_check = re.compile(r"\b(check|see|find out|verify)\b.{0,100}\b(duplicate|already exists|already in|existing listing)\b|\b(whether|if)\b.{0,60}\b(opportunit\w*|project|listing)\b.{0,60}\b(already exists|duplicate)\b", re.I)
    _qualification_history = re.compile(r"\b(why|show|read|review)\b.{0,80}\b(qualification|eligibility|evaluation)\b.{0,80}\b(history|rejected|pending|reason|evidence)\b|\bwhy\s+(?:was|is)\b.{0,80}\b(rejected|unqualified|pending)\b", re.I)
    _qualification = re.compile(r"\b(evaluate|qualif(?:y|ication)|score)\b.{0,100}\b(projects?|opportunit(?:y|ies)|leads?|them|these|those)\b|\b(?:evaluate|qualif(?:y|ication)|score)\b.{0,40}\b(pending|opportunit(?:y|ies)|leads?)\b", re.I)
    _assignment = re.compile(r"\b(assign|reassign|allocate)\b.{0,120}\b(projects?|opportunit\w*|leads?|employees?|team|them|these|available)\b", re.I)
    _assignment_batch = re.compile(r"\b(assign|allocate)\b.{0,100}\b(approved|qualified)\s+(opportunit\w*|projects?|leads?)\b.{0,70}\b(available|team|employees?|round[ -]?robin)\b", re.I)
    _assignment_history = re.compile(r"\b(show|read|review|check|get)\b.{0,70}\b(assignment|ownership)\b.{0,40}\b(history|changes|events)\b|\bassignment history\b", re.I)
    _collaborator_change = re.compile(r"\b(add|remove)\b.{0,60}\bcollaborators?\b", re.I)
    _assignment_recommend = re.compile(r"\b(recommend|suggest)\b.{0,60}\b(employee|owner|assignee|person)\b|\bwho should\b.{0,50}\b(assign|own)\b", re.I)
    _unassigned = re.compile(r"\b(unassigned|without an owner|not assigned)\b.{0,50}\b(opportunities|projects|leads)?\b|\b(show|list|find)\b.{0,50}\b(unassigned|unowned)\b", re.I)
    _team_availability = re.compile(
        r"\b(team availability|available employees|employees\s+(?:are\s+)?available|"
        r"who is available|who's available|who has capacity|employee workload|"
        r"lowest workload|least workload|overloaded employees?|employees? with (?:available )?capacity|"
        r"everyone'?s workload|team workload|what is my team working on)\b",
        # Organization/team workload is read through the same scoped roster service.
        re.I,
    )
    _team_members = re.compile(r"\b(show|list|find)\b.{0,50}\b(eligible employees|team members|employees|staff)\b", re.I)
    _outreach = re.compile(r"\b(prepare|draft|write|create)\b.{0,100}\b(outreach|message|email|reply|response)\b", re.I)
    _draft_edit = re.compile(r"\b(edit|revise|update)\b.{0,80}\b(draft|unsent message)\b", re.I)
    _dispatch = re.compile(r"\b(send|dispatch|deliver)\b.{0,100}\b(outreach|message|email|reply|response)\b", re.I)
    _contact_list = re.compile(r"\b(show|list|find|review)\b.{0,60}\b(contacts?|client contacts?)\b", re.I)
    _template_list = re.compile(r"\b(show|list|find|review)\b.{0,60}\b(templates?)\b", re.I)
    _communication_history = re.compile(r"\b(show|list|review|read|get)\b.{0,80}\b(communication|conversation|message)\b.{0,40}\b(history|status|records?)\b|\b(conversation|communication) history\b", re.I)
    _reply_review = re.compile(r"\b(review|classify|summari[sz]e)\b.{0,50}\b(reply|response)\b|\bwhat did (?:the )?client reply\b", re.I)
    _reply_record = re.compile(r"\b(record|log|save)\b.{0,70}\b(inbound|received|client)\b.{0,40}\b(reply|response|message)\b", re.I)
    _reply_prepare = re.compile(r"\b(prepare|draft|write)\b.{0,60}\b(reply|response)\b", re.I)
    _follow_up = re.compile(r"\b(schedule|cancel|process|run|prepare|follow\s+up)\b.{0,100}\b(follow[- ]?ups?|reminders?|pending\s+clients?)\b", re.I)
    _follow_up_list = re.compile(r"\b(show|list|review|check)\b.{0,60}\b(follow[- ]?ups?|follow-up tasks?)\b|\b(upcoming|overdue|pending) follow[- ]?ups?\b", re.I)
    _follow_up_update = re.compile(r"\b(edit|update|change|reschedule)\b.{0,80}\b(follow[- ]?up(?:\s+task)?)\b", re.I)
    _reminder_list = re.compile(r"\b(show|list|review|check)\b.{0,50}\b(reminders?)\b", re.I)
    _reminder_create = re.compile(r"\b(create|add|set|make)\b.{0,70}\b(reminder|remind me)\b|\bremind me to\b", re.I)
    _reminder_ack = re.compile(r"\b(mark|acknowledge|clear)\b.{0,50}\b(reminder)\b", re.I)
    _reminder_resolve = re.compile(r"\b(resolve|complete|finish)\b.{0,50}\b(reminder)\b", re.I)
    _escalation_list = re.compile(r"\b(show|list|review|check)\b.{0,60}\b(escalations?)\b", re.I)
    _escalation_create = re.compile(r"\b(escalate|raise an escalation|create an escalation)\b", re.I)
    _escalation_ack = re.compile(r"\b(acknowledge|accept)\b.{0,50}\b(escalation)\b", re.I)
    _escalation_resolve = re.compile(r"\b(resolve|close)\b.{0,50}\b(escalation)\b", re.I)
    _proposal = re.compile(r"\b(prepare|draft|create|make)\b.{0,100}\b(proposal|counteroffer|negotiation)\b", re.I)
    _deal_create = re.compile(r"\b(create|open|start)\b.{0,60}\b(deal|opportunity deal)\b", re.I)
    _deal_history = re.compile(r"\b(show|read|review|get)\b.{0,60}\b(deal)\b.{0,50}\b(history|activity|timeline)\b|\bdeal history\b", re.I)
    _deal_read = re.compile(r"\b(show|list|find|search|review|get|which)\b.{0,70}\b(deals?|deal pipeline)\b|\b(deals? in|deals? under)\b", re.I)
    _deal_hold = re.compile(r"\b(hold|put|place)\b.{0,60}\b(deal)\b", re.I)
    _deal_resume = re.compile(r"\b(resume|release)\b.{0,60}\b(deal)\b", re.I)
    _deal_close = re.compile(r"\b(close|mark)\b.{0,120}\bdeal\b", re.I)
    _deal_reopen = re.compile(r"\breopen\b.{0,100}\bdeal\b", re.I)
    _deal_transition = re.compile(r"\b(move|advance|progress|transition)\b.{0,60}\b(deal)\b.{0,60}\b(stage|next)\b|\badvance\s+deal\b", re.I)
    _deal_next_action = re.compile(r"\b(update|set|record)\b.{0,60}\b(deal)\b.{0,60}\b(next action|next step)\b", re.I)
    _proposal_history = re.compile(r"\b(show|list|review|find|get)\b.{0,70}\b(proposals?|proposal versions?|proposal history)\b", re.I)
    _proposal_approve = re.compile(r"\bapprove\b.{0,70}\bproposal\b|\bproposal\b.{0,50}\bapprove\b", re.I)
    _proposal_reject = re.compile(r"\b(reject|decline)\b.{0,70}\bproposal\b|\bproposal\b.{0,50}\b(reject|decline)\b", re.I)
    _proposal_ready = re.compile(r"\b(prepare|mark)\b.{0,80}\b(approved\s+)?proposal\b.{0,50}\b(ready|sharing|submission)\b|\b(ready|prepare)\b.{0,70}\bproposal\b.{0,50}\b(share|submit|send)\b", re.I)
    _proposal_review = re.compile(r"\b(submit|request)\b.{0,70}\b(proposal)\b.{0,60}\b(review|approval)\b|\bproposal\b.{0,40}\b(for review|for approval)\b", re.I)
    _proposal_update = re.compile(r"\b(revise|edit|update)\b.{0,70}\b(proposal)\b", re.I)
    _pricing_read = re.compile(r"\b(show|read|review|get|break down)\b.{0,60}\b(pricing|price breakdown|proposal cost|quote details)\b", re.I)
    _pricing_review = re.compile(r"\b(request|submit)\b.{0,70}\b(pricing|price)\b.{0,60}\b(review|approval)\b|\b(pricing|price)\b.{0,40}\b(for review|for approval)\b", re.I)
    _pricing_draft = re.compile(r"\b(save|create|prepare)\b.{0,60}\b(pricing|price)\b.{0,40}\b(draft|estimate)\b", re.I)
    _counteroffer_draft = re.compile(r"\b(prepare|draft|create)\b.{0,70}\b(counteroffer)\b", re.I)
    _counteroffer_decision = re.compile(r"\b(accept|approve|reject|decline)\b.{0,70}\bcounteroffer\b", re.I)
    _negotiation_history = re.compile(r"\b(show|list|review|read|get|summari[sz]e)\b.{0,70}\b(negotiation|counteroffer)\b.{0,50}\b(history|round|status|details)?\b|\bnegotiation history\b", re.I)
    _business_summary = re.compile(r"\b(business|pipeline|sales|commercial)\b.{0,60}\b(summary|metrics|performance|report)\b|\b(summarize|summarise|report on)\b.{0,60}\b(deals|proposals|pipeline|business activity)\b", re.I)
    _activity = re.compile(r"\b(today'?s?|daily|recent|business)\b.{0,60}\b(activity|activities|summary|metrics|dashboard)\b|\b(show|summari[sz]e)\b.{0,60}\b(activity|activities)\b", re.I)
    _opportunity_read = re.compile(
        r"\b(show|list|display|find|search|get|(?:latest|newest|most\s+recent)(?=\s+\d))\b"
        r".{0,100}\b(pending|qualified|unqualified|disqualified|projects?|opportunit\w*|freelance|leads?)\b",
        re.I,
    )
    _rank_status = re.compile(r"\b(pending|approved|qualified|rejected|disqualified)\b", re.I)
    _rank_filter = re.compile(
        r"\b(budget|priority|attention|immediate|urgent|above|over|below|under|at least|minimum|maximum)\b",
        re.I,
    )
    _mutating_verb = re.compile(r"\b(assign|reassign|create|update|delete|send|schedule|enable|activate|pause|resume|close|approve|qualify|evaluate|run|start)\b", re.I)

    def __init__(self, registry: AgentActionRegistry) -> None:
        self._registry = registry

    def plan(self, message: str) -> AgentActionPlan | None:
        if not isinstance(message, str) or not message.strip():
            return self._clarification("What would you like me to do?")
        text = normalize_intent_text(strip_explicit_application_data_exclusions(message))
        if len(text) > 4000:
            return self._unsupported("This request is too long to route safely.")

        if self._discovery.search(text):
            named_sources = re.findall(
                r"\b(truelancer|upwork|freelancer(?:\.com)?|guru|peopleperhour|malt|himalayas)\b",
                text, re.I,
            )
            unsupported_sources = {source.casefold() for source in named_sources if source.casefold() != "truelancer"}
            if unsupported_sources and not re.search(r"\btruelancer\b", text, re.I):
                return self._unsupported(
                    "Automated discovery is currently available only for the configured Truelancer source. "
                    "No other marketplace was contacted."
                )

        from .read_intent import protected_read_action

        protected_action = protected_read_action(text)
        if (
            protected_action == "opportunities.search"
            and re.search(r"\ball\b", text, re.I)
            and self._registry.resolve("opportunities.search").available
        ):
            return self._action_plan(
                text, [(0, protected_action, {"query": text, "limit": 5}, None)]
            )
        if protected_action == "analytics.business_summary":
            period = (
                "today" if re.search(r"\btoday\b", text, re.I)
                else "week" if re.search(r"\bthis week\b", text, re.I)
                else "month" if re.search(r"\bthis month\b", text, re.I)
                else "all"
            )
            return self._action_plan(
                text, [(0, protected_action, {"period": period}, None)]
            )

        matches: list[tuple[int, str, dict[str, Any], str | None]] = []
        knowledge_match = self._knowledge_search.search(text)
        if knowledge_match:
            query = text[:1200]
            matches.append((knowledge_match.start(), "knowledge.search", {"query": query, "limit": 5}, None))
        notification_match = self._notification_list.search(text)
        if notification_match and re.search(r"\b(show|list|check|find|any|unread|new|recent)\b", text, re.I):
            matches.append((notification_match.start(), "notifications.list", {
                "unread_only": bool(re.search(r"\bunread\b", text, re.I)), "limit": 20,
            }, None))
        if self._notification_mark_read.search(text):
            match = self._notification_mark_read.search(text)
            if re.search(r"\ball\b", text, re.I):
                matches.append((match.start(), "notifications.mark_all_read", {}, None))
            else:
                reference = self._extract_named_reference(text, r"notification|alert")
                question = None if reference else "Which notification should I mark as read? Please provide its notification ID."
                matches.append((match.start(), "notifications.mark_read",
                                {"notification_reference": reference} if reference else {}, question))
        export_match = self._export_projects.search(text)
        if export_match:
            ranked = self._rank_arguments(text)
            category_match = re.search(r"\b(website|web application|mobile application|software|saas|ai/ml|ui/ux)\b", text, re.I)
            project_type_match = re.search(r"\b(project type)\s+(website|web application|mobile application|software|saas)\b", text, re.I)
            output_format = "excel" if re.search(r"\b(excel|xlsx)\b", text, re.I) else "csv"
            export_args = {"format": output_format}
            if ranked.get("technology"):
                export_args["technology"] = ranked["technology"]
            if category_match:
                export_args["category"] = category_match.group(1)
            if project_type_match:
                export_args["project_type"] = project_type_match.group(2)
            matches.append((export_match.start(), "exports.projects", export_args, None))
        if self._intake_promote.search(text):
            match = self._intake_promote.search(text)
            intake_reference = self._extract_named_reference(text, r"intake")
            matches.append((match.start(), "intakes.promote",
                            {"intake_reference": intake_reference} if intake_reference else {},
                            None if intake_reference else "Which reviewed intake record should I promote? Please provide its ID. This action requires authorized Admin review."))
        elif self._intake_link.search(text):
            match = self._intake_link.search(text)
            intake_reference = self._extract_named_reference(text, r"intake")
            canonical_reference = self._extract_named_reference(text, r"canonical project")
            missing = []
            if not intake_reference:
                missing.append("the private intake ID")
            if not canonical_reference:
                missing.append("the existing canonical project ID")
            question = None if not missing else "Please provide " + " and ".join(missing) + ". Linking requires an Admin review."
            matches.append((match.start(), "intakes.link_existing", {
                "intake_reference": intake_reference,
                "canonical_project_reference": canonical_reference,
            }, question))
        elif self._intake_matches.search(text):
            match = self._intake_matches.search(text)
            intake_reference = self._extract_named_reference(text, r"intake")
            question = None if intake_reference else "Which private intake should I check? Please provide its intake ID."
            matches.append((match.start(), "intakes.canonical_matches",
                            {"intake_reference": intake_reference} if intake_reference else {}, question))
        history_match = self._qualification_history.search(text)
        if history_match:
            association = self._extract_reference(text)
            args = {"opportunity_reference": association, "limit": 20} if association else {}
            question = None if association else "Which opportunity’s qualification history should I review? Please provide its opportunity ID."
            matches.append((history_match.start(), "qualification.history", args, question))

        if self._compare_platforms.search(text):
            match = self._compare_platforms.search(text)
            matches.append((match.start(), "discovery.compare_outcomes", {}, None))
        elif self._capabilities.search(text):
            match = self._capabilities.search(text)
            matches.append((match.start(), "discovery.capabilities", {}, None))

        if self._intake_list.search(text):
            match = self._intake_list.search(text)
            matches.append((match.start(), "intakes.list", {"limit": 20}, None))
        if self._intake_submit.search(text):
            match = self._intake_submit.search(text)
            url_match = re.search(r"https://[^\s<>\"']+", text, re.I)
            quoted_title = re.search(r"(?:title\s*[:=]?\s*)?['\"]([^'\"]{1,200})['\"]", text, re.I)
            args: dict[str, Any] = {}
            if url_match:
                args["original_url"] = url_match.group(0).rstrip(".,);]")
            if quoted_title:
                args["title"] = quoted_title.group(1).strip()
            question = None if {"title", "original_url"} <= args.keys() else "Please provide the project title and its public listing URL so I can request approval to save it for review."
            matches.append((match.start(), "intakes.submit", args, question))
        if self._duplicate_check.search(text):
            match = self._duplicate_check.search(text)
            url_match = re.search(r"https://[^\s<>\"']+", text, re.I)
            args = {"canonical_url": url_match.group(0).rstrip(".,);]")} if url_match else {}
            question = None if args else "Which public project listing URL should I check?"
            matches.append((match.start(), "opportunities.check_duplicate", args, question))

        if self._qualification.search(text) and not history_match:
            match = self._qualification.search(text)
            association = self._extract_reference(text)
            if association:
                matches.append((match.start(), "qualification.evaluate", {"opportunity_reference": association}, None))
            else:
                matches.append((match.start(), "qualification.evaluate_batch", {"limit": 5}, None))

        if self._rank_explanation.search(text):
            match = self._rank_explanation.search(text)
            association = self._extract_reference(text)
            question = None if association else "Which opportunity reference should I explain? Please provide its opportunity ID."
            matches.append((match.start(), "opportunities.rank", {
                "limit": 5, "opportunity_reference": association,
            }, question))
        elif self._rank.search(text):
            match = self._rank.search(text)
            question = self._budget_currency_question(text)
            matches.append((match.start(), "opportunities.rank", self._rank_arguments(text), question))

        compound_workflow = bool(self._qualification.search(text) or self._assignment.search(text))
        discovery_filters = self._rank_arguments(text)
        has_budget_filter = any(discovery_filters.get(key) is not None for key in (
            "minimum_budget", "maximum_budget",
        )) or bool(re.search(
            r"\b(?:over|above|at least|minimum(?: of)?|under|below|up to|maximum(?: of)?)\s+"
            r"(?:\d[\d,]*(?:\.\d+)?|(?:USD|EUR|GBP|CAD|AUD|INR)\s+\d[\d,]*(?:\.\d+)?)\b",
            text, re.I,
        ))
        discovery_has_filter = bool(discovery_filters.get("technology") and has_budget_filter) or bool(
            re.search(r"\b(new|latest|recent|Truelancer)\b", text, re.I)
        ) or bool(re.search(
            r"\b(website|web\s+application|web\s+app|web\s+development|mobile\s+application|mobile\s+app|"
            r"custom\s+software|software|saas|machine\s+learning|ai\s*/?\s*ml|ai\s+agent|ai\s+automation|chatbot|"
            r"workflow\s+automation|business\s+process\s+automation|api\s+integration|system\s+integration|ui\s*/?\s*ux)\b",
            text, re.I,
        )) or bool(discovery_filters.get("technology") and not self._rank_status.search(text))
        if self._discovery.search(text) and (
            self._explicit_discovery.search(text) or compound_workflow or discovery_has_filter
        ):
            match = self._discovery.search(text)
            question = self._budget_currency_question(text)
            matches.append((match.start(), "discovery.run", self.discovery_arguments(text), question))
        opportunity_reference = self._extract_reference(text)
        employee_reference = self._extract_named_reference(text, "employee")
        conversation_reference = self._extract_named_reference(text, "conversation")
        follow_up_reference = self._extract_named_reference(text, "follow[- ]?up")
        reminder_reference = self._extract_named_reference(text, "reminder")
        escalation_reference = self._extract_named_reference(text, "escalation")

        if self._assignment_history.search(text):
            match = self._assignment_history.search(text)
            question = None if opportunity_reference else "Which opportunity's assignment history should I review? Please provide its ID."
            matches.append((match.start(), "assignments.history",
                            {"opportunity_reference": opportunity_reference} if opportunity_reference else {}, question))
        if self._collaborator_change.search(text):
            match = self._collaborator_change.search(text)
            action_id = "assignments.collaborator_remove" if re.search(r"\b(remove)\b", match.group(0), re.I) else "assignments.collaborator_add"
            missing = []
            args = {}
            if opportunity_reference:
                args["opportunity_reference"] = opportunity_reference
            else:
                missing.append("the opportunity ID")
            if employee_reference:
                args["employee_reference"] = employee_reference
            else:
                missing.append("the employee ID")
            question = None if not missing else "Please provide " + " and ".join(missing) + " for this collaborator change."
            matches.append((match.start(), action_id, args, question))
        if self._assignment_recommend.search(text):
            match = self._assignment_recommend.search(text)
            question = None if opportunity_reference else "Which opportunity should I find an eligible owner for? Please provide its ID."
            matches.append((match.start(), "assignments.recommend",
                            {"opportunity_reference": opportunity_reference} if opportunity_reference else {}, question))
        elif self._unassigned.search(text):
            match = self._unassigned.search(text)
            matches.append((match.start(), "assignments.unassigned", {"limit": 20}, None))
        elif self._team_availability.search(text):
            match = self._team_availability.search(text)
            query = ("overloaded" if re.search(r"\boverloaded\b", match.group(0), re.I)
                     else "lowest workload" if re.search(r"\b(lowest|least) workload\b", match.group(0), re.I)
                     else "availability")
            limit = 1 if query == "lowest workload" else 20
            matches.append((match.start(), "team.availability", {"query": query, "limit": limit}, None))
        elif self._team_members.search(text):
            match = self._team_members.search(text)
            matches.append((match.start(), "team.eligible_employees", {"query": "eligible employees", "limit": 20}, None))

        batch_assignment = self._assignment_batch.search(text)
        if batch_assignment:
            association_references = list(dict.fromkeys(re.findall(
                r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", text, re.I
            )))[:5]
            question = None if association_references else (
                "First list the unassigned qualified leads, then provide up to five opportunity IDs to assign."
            )
            matches.append((batch_assignment.start(), "assignments.auto_assign_qualified",
                            {"association_references": association_references,
                             "reason": "Owner-approved bounded round-robin assignment request."}, question))
        elif self._assignment.search(text) and not self._collaborator_change.search(text) and not self._assignment_history.search(text) and not self._assignment_recommend.search(text):
            match = self._assignment.search(text)
            args = {"opportunity_reference": opportunity_reference} if opportunity_reference else {}
            if employee_reference:
                args["employee_reference"] = employee_reference
            missing = []
            if not opportunity_reference:
                missing.append("the opportunity ID")
            round_robin = bool(re.search(
                r"\b(available|any available|whoever is available|round[ -]?robin|automatically)\b",
                text, re.I,
            ))
            if not employee_reference and not round_robin:
                missing.append("an eligible employee ID")
            question = None if not missing else "Please provide " + " and ".join(missing) + " before I request the assignment."
            action_id = "assignments.reassign" if re.search(r"\b(reassign)\b", match.group(0), re.I) else "assignments.create"
            matches.append((match.start(), action_id, args, question))

        if self._contact_list.search(text):
            match = self._contact_list.search(text)
            question = None if opportunity_reference else "Which opportunity's authorized contacts should I show? Please provide its ID."
            matches.append((match.start(), "communications.contacts",
                            {"opportunity_reference": opportunity_reference} if opportunity_reference else {}, question))
        if self._template_list.search(text):
            match = self._template_list.search(text)
            matches.append((match.start(), "communications.templates", {"limit": 20}, None))
        if self._communication_history.search(text):
            match = self._communication_history.search(text)
            args = {"opportunity_reference": opportunity_reference, "limit": 10}
            matches.append((match.start(), "communications.history", args, None))
        if self._reply_review.search(text):
            match = self._reply_review.search(text)
            question = None if conversation_reference else "Which conversation should I review? Please provide its ID."
            matches.append((match.start(), "communications.review_reply",
                            {"conversation_reference": conversation_reference} if conversation_reference else {}, question))
        if self._reply_record.search(text):
            match = self._reply_record.search(text)
            body = self._extract_quoted(text)
            args = {"conversation_reference": conversation_reference} if conversation_reference else {}
            if body:
                args["body"] = body
            missing = []
            if not conversation_reference:
                missing.append("the conversation ID")
            if not body:
                missing.append("the exact reply text in quotes")
            question = None if not missing else "Please provide " + " and ".join(missing) + "; I won't infer a client's message."
            matches.append((match.start(), "communications.record_reply", args, question))
        if self._draft_edit.search(text):
            match = self._draft_edit.search(text)
            message_reference = self._extract_named_reference(text, "message|draft")
            body = self._extract_quoted(text)
            args = {"conversation_reference": conversation_reference,
                    "message_reference": message_reference, "body": body}
            missing = []
            if not conversation_reference:
                missing.append("the conversation ID")
            if not message_reference:
                missing.append("the draft message ID")
            if not body:
                missing.append("the revised text in quotes")
            question = None if not missing else "Please provide " + ", ".join(missing) + "."
            matches.append((match.start(), "communications.edit_draft",
                            {key: value for key, value in args.items() if value is not None}, question))
        elif self._reply_prepare.search(text):
            match = self._reply_prepare.search(text)
            args = {"conversation_reference": conversation_reference, "purpose": "Prepare a factual reply draft"}
            question = None if conversation_reference else "Which conversation should the reply draft be for? Please provide its ID."
            matches.append((match.start(), "communications.prepare_reply", args, question))
        elif self._outreach.search(text):
            match = self._outreach.search(text)
            args = {"opportunity_reference": opportunity_reference}
            missing = []
            if not opportunity_reference:
                missing.append("the opportunity ID")
            missing.append("what the draft should cover")
            question = "Please provide " + " and ".join(missing) + "."
            matches.append((match.start(), "communications.prepare_outreach", args, question))
        if self._dispatch.search(text):
            match = self._dispatch.search(text)
            matches.append((match.start(), "communications.dispatch", {}, "Which already approved communication do you mean?"))
        if self._follow_up_update.search(text) and not self._follow_up_config.search(text):
            match = self._follow_up_update.search(text)
            follow_up_reference = self._extract_named_reference(text, "follow[- ]?up")
            stage_match = re.search(r"\bstage\s+(\d{1,2})\b", text, re.I)
            body = self._extract_quoted(text) if re.search(r"\b(message|body|text)\b", text, re.I) else None
            args = {"follow_up_reference": follow_up_reference}
            if stage_match:
                args["stage"] = int(stage_match.group(1))
            if body:
                args["body"] = body
            missing = []
            if not follow_up_reference:
                missing.append("the follow-up ID")
            if not stage_match and not body and not re.search(r"\b(subject|template)\b", text, re.I):
                missing.append("the change to make (stage, message, subject, or template)")
            question = None if not missing else "Please provide " + " and ".join(missing) + "."
            matches.append((match.start(), "follow_ups.update", args, question))
        elif self._follow_up_list.search(text):
            match = self._follow_up_list.search(text)
            args = {"limit": 20, "opportunity_reference": opportunity_reference}
            if re.search(r"\boverdue\b", text, re.I):
                args["overdue_only"] = True
            elif re.search(r"\b(upcoming|pending)\b", text, re.I):
                args["upcoming_only"] = True
            matches.append((match.start(), "follow_ups.list", args, None))
        elif self._follow_up.search(text):
            match = self._follow_up.search(text)
            if re.search(r"\b(cancel|stop)\b", text, re.I):
                action_id = "follow_ups.cancel"
                args = {"follow_up_reference": follow_up_reference} if follow_up_reference else {}
                question = None if follow_up_reference else "Which follow-up should I cancel? Please provide its ID."
            else:
                action_id = "follow_ups.schedule"
                args = {"conversation_reference": conversation_reference, "stage": 1}
                question = None if conversation_reference else "Which conversation should I schedule a manual follow-up for? Please provide its ID."
            matches.append((match.start(), action_id, args, question))

        if self._reminder_resolve.search(text):
            match = self._reminder_resolve.search(text)
            resolution = self._extract_quoted(text)
            question = None
            if not reminder_reference or not resolution:
                needs = []
                if not reminder_reference:
                    needs.append("the reminder ID")
                if not resolution:
                    needs.append("a short resolution note in quotes")
                question = "Please provide " + " and ".join(needs) + "."
            args = {"reminder_reference": reminder_reference, "resolution": resolution} if reminder_reference and resolution else {}
            matches.append((match.start(), "reminders.resolve", args, question))
        elif self._reminder_ack.search(text):
            match = self._reminder_ack.search(text)
            question = None if reminder_reference else "Which reminder should I acknowledge? Please provide its ID."
            matches.append((match.start(), "reminders.acknowledge",
                            {"reminder_reference": reminder_reference} if reminder_reference else {}, question))
        elif self._reminder_create.search(text):
            match = self._reminder_create.search(text)
            title = self._extract_quoted(text) or "Follow-up reminder"
            args = {"opportunity_reference": opportunity_reference, "title": title,
                    "message": title, "due_in_hours": self._extract_hours(text)}
            question = None if opportunity_reference else "Which opportunity is this reminder for? Please provide its ID."
            matches.append((match.start(), "reminders.create", args, question))
        elif self._reminder_list.search(text):
            match = self._reminder_list.search(text)
            matches.append((match.start(), "reminders.list", {"limit": 20}, None))

        if self._escalation_resolve.search(text):
            match = self._escalation_resolve.search(text)
            resolution = self._extract_quoted(text)
            args = {"escalation_reference": escalation_reference, "resolution": resolution} if escalation_reference else {}
            missing = []
            if not escalation_reference:
                missing.append("the escalation ID")
            if not resolution:
                missing.append("a short resolution note in quotes")
            question = None if not missing else "Please provide " + " and ".join(missing) + "."
            matches.append((match.start(), "escalations.resolve", args, question))
        elif self._escalation_ack.search(text):
            match = self._escalation_ack.search(text)
            question = None if escalation_reference else "Which escalation should I acknowledge? Please provide its ID."
            matches.append((match.start(), "escalations.acknowledge",
                            {"escalation_reference": escalation_reference} if escalation_reference else {}, question))
        elif self._escalation_list.search(text):
            match = self._escalation_list.search(text)
            matches.append((match.start(), "escalations.list", {"limit": 20, "active_only": True}, None))
        elif self._escalation_create.search(text):
            match = self._escalation_create.search(text)
            args = {"opportunity_reference": opportunity_reference}
            if re.search(r"\bteam manager\b", text, re.I):
                args["recipient_role"] = "team_manager"
            elif re.search(r"\b(admin|administrator)\b", text, re.I):
                args["recipient_role"] = "admin"
            reason_patterns = {
                "overdue_follow_up": r"\boverdue\b",
                "repeated_delivery_failure": r"\b(repeated|delivery failure|failed delivery)\b",
                "unassigned_opportunity": r"\b(unassigned|no owner)\b",
                "client_response_attention": r"\b(client reply|client response|reply)\b",
                "long_inactive_opportunity": r"\b(inactive|no activity)\b",
            }
            reason = next((key for key, pattern in reason_patterns.items() if re.search(pattern, text, re.I)), None)
            if reason:
                args["reason"] = reason
            question = None if opportunity_reference and reason else "Provide the opportunity ID and the reason for escalation (overdue follow-up, delivery failure, unassigned, client reply, or inactivity)."
            matches.append((match.start(), "escalations.create", args, question))
        commercial_specific = False
        if self._deal_create.search(text):
            match = self._deal_create.search(text)
            opportunity = self._extract_named_reference(text, r"opportunit(?:y|ies)|project")
            contact = self._extract_named_reference(text, r"contact")
            args = {"opportunity_reference": opportunity, "contact_reference": contact}
            title = self._extract_quoted(text)
            if title:
                args["title"] = title[:200]
            missing = []
            if not opportunity:
                missing.append("the qualified opportunity ID")
            if not contact:
                missing.append("the verified contact ID")
            if not title:
                missing.append("a deal title in quotes")
            question = None if not missing else "Please provide " + ", ".join(missing[:-1]) + (" and " if len(missing) > 1 else "") + missing[-1] + "."
            matches.append((match.start(), "deals.create", args, question))
            commercial_specific = True
        elif self._deal_history.search(text):
            match = self._deal_history.search(text)
            reference = self._extract_named_reference(text, r"deal")
            matches.append((match.start(), "deals.history", {"deal_reference": reference} if reference else {},
                            None if reference else "Which deal should I review? Please provide its deal ID."))
            commercial_specific = True
        elif self._deal_close.search(text):
            match = self._deal_close.search(text)
            reference = self._extract_named_reference(text, r"deal")
            outcome = re.search(r"\b(won|lost)\b", text, re.I)
            reason = self._extract_quoted(text)
            args = {"deal_reference": reference,
                    "outcome": outcome.group(1).upper() if outcome else None,
                    "reason": reason}
            question = None
            if not reference:
                question = "Which deal should be reviewed, and should it be marked Won or Lost? Include the documented reason in quotes."
            elif not outcome or not reason:
                question = "Please confirm whether the deal is Won or Lost and provide the documented reason in quotes. A human review is required before closure."
            matches.append((match.start(), "deals.close", args, question))
        elif self._deal_reopen.search(text):
            match = self._deal_reopen.search(text)
            reference = self._extract_named_reference(text, r"deal")
            stage_values = [stage.value for stage in DealStage
                            if stage not in {DealStage.WON, DealStage.LOST, DealStage.ON_HOLD}]
            stage_match = re.search(
                r"\b(?:to|stage)\s+([a-z][a-z ]{0,40}?)(?=\s+(?:because|since|for|with reason)\b|[,;.!?]|[\"']|$)",
                text, re.I,
            )
            stage = None
            if stage_match:
                normalized = stage_match.group(1).strip().upper().replace(" ", "_")
                if normalized in stage_values:
                    stage = normalized
            reason = self._extract_quoted(text)
            args = {"deal_reference": reference, "stage": stage, "reason": reason}
            question = None
            if not reference or not stage or not reason:
                question = "Please provide the deal ID, an open pipeline stage, and the documented reason in quotes. Reopening requires human approval."
            matches.append((match.start(), "deals.reopen", args, question))
        elif self._deal_hold.search(text) or self._deal_resume.search(text):
            match = self._deal_hold.search(text) or self._deal_resume.search(text)
            reference = self._extract_named_reference(text, r"deal")
            hold = bool(self._deal_hold.search(text))
            action = "deals.hold" if hold else "deals.resume"
            args = {"deal_reference": reference} if reference else {}
            question = None if reference else "Which deal should I update? Please provide its deal ID."
            matches.append((match.start(), action, args, question))
            commercial_specific = True
        elif self._deal_transition.search(text):
            match = self._deal_transition.search(text)
            reference = self._extract_named_reference(text, r"deal")
            stage = "NEXT" if re.search(r"\b(next|advance|progress)\b", text, re.I) else None
            args = {"deal_reference": reference, "requested_stage": stage}
            question = None if reference and stage else "Please provide the deal ID and confirm whether to move it to the next stage. Won or Lost decisions need the explicit deal review workflow."
            matches.append((match.start(), "deals.transition", args, question))
            commercial_specific = True
        elif self._deal_next_action.search(text):
            match = self._deal_next_action.search(text)
            reference = self._extract_named_reference(text, r"deal")
            quoted = self._extract_quoted(text)
            args = {"deal_reference": reference, "next_action": quoted}
            question = None if reference and quoted else "Please provide the deal ID and the internal next action in quotes."
            matches.append((match.start(), "deals.update_next_action", args, question))
            commercial_specific = True
        elif self._deal_read.search(text):
            match = self._deal_read.search(text)
            matches.append((match.start(), "deals.read", {"query": text[:1200], "limit": 20}, None))
            commercial_specific = True

        if self._pricing_review.search(text):
            match = self._pricing_review.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            args = {"proposal_reference": reference} if reference else {}
            matches.append((match.start(), "pricing.request_approval", args,
                            None if reference else "Which proposal's pricing should I submit for internal review? Please provide its proposal ID."))
            commercial_specific = True
        elif self._pricing_draft.search(text):
            match = self._pricing_draft.search(text)
            matches.append((match.start(), "pricing.save_draft", {}, "Please provide a proposal ID, currency, and the exact pricing line items. I won't infer amounts."))
            commercial_specific = True
        elif self._pricing_read.search(text):
            match = self._pricing_read.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            args = {"proposal_reference": reference} if reference else {}
            matches.append((match.start(), "pricing.read", args,
                            None if reference else "Which proposal's pricing would you like to review? Please provide its proposal ID."))
            commercial_specific = True
        elif self._proposal_approve.search(text):
            match = self._proposal_approve.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            args = {"proposal_reference": reference, "comments": self._extract_quoted(text)}
            matches.append((match.start(), "proposals.approve", args,
                            None if reference else "Which pending proposal should be reviewed? Please provide its proposal ID."))
            commercial_specific = True
        elif self._proposal_reject.search(text):
            match = self._proposal_reject.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            reason = self._extract_quoted(text)
            args = {"proposal_reference": reference, "reason": reason}
            question = None
            if not reference:
                question = "Which proposal should be rejected? Please provide its proposal ID and a review reason."
            elif not reason:
                question = "What is the review reason for rejecting this proposal? Please provide it in quotes."
            matches.append((match.start(), "proposals.reject", args, question))
            commercial_specific = True
        elif self._proposal_ready.search(text):
            match = self._proposal_ready.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            args = {"proposal_reference": reference, "comments": self._extract_quoted(text)}
            matches.append((match.start(), "proposals.mark_ready", args,
                            None if reference else "Which internally approved proposal should be prepared? Please provide its proposal ID."))
            commercial_specific = True
        elif self._proposal_review.search(text):
            match = self._proposal_review.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            args = {"proposal_reference": reference} if reference else {}
            matches.append((match.start(), "proposals.submit_review", args,
                            None if reference else "Which proposal should I submit for internal review? Please provide its proposal ID."))
            commercial_specific = True
        elif self._proposal_update.search(text):
            match = self._proposal_update.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            args = {"proposal_reference": reference, "revision_reason": "User-requested proposal revision"}
            matches.append((match.start(), "proposals.update_draft", args,
                            "Please provide the proposal ID and the exact draft field you want changed."))
            commercial_specific = True
        elif self._proposal_history.search(text):
            match = self._proposal_history.search(text)
            reference = self._extract_named_reference(text, r"proposal")
            deal_reference = self._extract_named_reference(text, r"deal")
            status = "PENDING_APPROVAL" if re.search(r"\b(pending|awaiting)\b.{0,30}\b(approval|review)\b", text, re.I) else None
            args = {"proposal_reference": reference, "deal_reference": deal_reference, "status": status, "limit": 20}
            matches.append((match.start(), "proposals.history", args, None))
            commercial_specific = True
        elif self._counteroffer_draft.search(text):
            match = self._counteroffer_draft.search(text)
            reference = self._extract_named_reference(text, r"negotiation")
            matches.append((match.start(), "negotiations.counteroffer_draft",
                            {"negotiation_reference": reference} if reference else {},
                            None if reference else "Which negotiation should this internal counteroffer draft relate to? Please provide its negotiation ID."))
            commercial_specific = True
        elif self._counteroffer_decision.search(text):
            match = self._counteroffer_decision.search(text)
            reference = self._extract_named_reference(text, r"counteroffer")
            reason = self._extract_quoted(text)
            accepted = bool(re.match(r"\s*(accept|approve)", match.group(1), re.I))
            action_id = "negotiations.accept_counteroffer" if accepted else "negotiations.reject_counteroffer"
            question = None
            if not reference:
                question = "Which counteroffer should the authorized reviewer decide? Please provide its counteroffer ID and a reason in quotes."
            elif not reason:
                question = "Please provide the review reason in quotes before I prepare this counteroffer decision."
            matches.append((match.start(), action_id,
                            {"counteroffer_reference": reference, "reason": reason}, question))
            commercial_specific = True
        elif self._negotiation_history.search(text):
            match = self._negotiation_history.search(text)
            proposal_reference = self._extract_named_reference(text, r"proposal")
            deal_reference = self._extract_named_reference(text, r"deal")
            args = {"proposal_reference": proposal_reference, "deal_reference": deal_reference, "limit": 20}
            matches.append((match.start(), "negotiations.list", args,
                            None if proposal_reference or deal_reference else "Which deal or proposal should I review? Please provide its ID."))
            commercial_specific = True

        if self._proposal.search(text) and not commercial_specific:
            match = self._proposal.search(text)
            deal_reference = self._extract_named_reference(text, r"deal")
            args = {"deal_reference": deal_reference} if deal_reference else {}
            matches.append((match.start(), "proposals.create_draft", args,
                            None if deal_reference else "Which deal should the proposal draft be for? Please provide its deal ID."))

        if self._automation_approvals.search(text):
            match = self._automation_approvals.search(text)
            matches.append((match.start(), "automation.get_config", {}, None))
        elif self._provider_budget_status.search(text):
            match = self._provider_budget_status.search(text)
            matches.append((match.start(), "automation.get_config", {}, None))
        elif self._automation_status.search(text) and re.search(r"\b(automation|workflow)\b", text, re.I):
            match = self._automation_status.search(text)
            matches.append((match.start(), "automation.get_config", {}, None))
        elif self._execution_history.search(text):
            match = self._execution_history.search(text)
            period = "yesterday" if re.search(r"\byesterday\b", text, re.I) else "today" if re.search(r"\btoday\b", text, re.I) else "week" if re.search(r"\b(this week|last week)", text, re.I) else "all"
            matches.append((match.start(), "execution.history", {"period": period, "limit": 50}, None))
        elif self._automation_history.search(text):
            match = self._automation_history.search(text)
            period = "yesterday" if re.search(r"\byesterday\b", text, re.I) else "today" if re.search(r"\btoday\b", text, re.I) else "week" if re.search(r"\b(this week|last week)\b", text, re.I) else "all"
            matches.append((match.start(), "execution.history", {"period": period, "limit": 50}, None))
        elif self._automation_run_now.search(text) and re.search(r"\b(report|workflow|automation|review)\b", text, re.I):
            match = self._automation_run_now.search(text)
            matches.append((match.start(), "automation.run", {"scope": "organization", "details": text[:500]}, None))
        elif self._automation_schedule.search(text):
            match = self._automation_schedule.search(text)
            time_match = re.search(r"\b(?:at\s+)?(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)\b|\b(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)\b", text, re.I)
            hour = minute = None
            if time_match:
                if time_match.group(1):
                    hour = int(time_match.group(1)) % 12
                    minute = int(time_match.group(2) or 0)
                    if time_match.group(3).casefold().startswith("p"):
                        hour += 12
                else:
                    hour, minute = int(time_match.group(4)), int(time_match.group(5))
            once_match = re.search(r"\b(tomorrow|once|one[- ]time|on\s+(20\d{2}-\d{2}-\d{2}))\b", text, re.I)
            frequency = ("once" if once_match else "weekly" if re.search(r"\b(weekly|every week)\b", text, re.I)
                         else "monthly" if re.search(r"\b(monthly|every month)\b", text, re.I) else "daily")
            template = ("truelancer-discovery" if re.search(r"\b(truelancer|public freelance listing|project discovery|daily discovery|scheduled discovery|discovery)\b", text, re.I)
                        else "discovery-qualification-prioritization" if re.search(r"\b(qualification|qualify|opportunit(?:y|ies))\b", text, re.I)
                        else "deal-review" if re.search(r"\bdeal\b", text, re.I)
                        else "follow-up-review" if re.search(r"follow[- ]?up", text, re.I)
                        else "proposal-pricing-review" if re.search(r"proposal", text, re.I)
                        else "business-report")
            args: dict[str, Any] = {"workflow_template": template, "frequency": frequency}
            question = None
            if template == "truelancer-discovery":
                discovery = self.discovery_arguments(text)
                args.update({
                    "discovery_query": "public freelance listings",
                    "discovery_max_pages": discovery["max_pages"],
                    "discovery_technology": discovery["technology"],
                    "discovery_minimum_budget": discovery["minimum_budget"],
                    "discovery_maximum_budget": discovery["maximum_budget"],
                    "discovery_budget_currency": discovery["budget_currency"],
                })
            tz_match = re.search(r"\b(IST|Asia/Kolkata)\b", text, re.I)
            timezone_name = "Asia/Kolkata" if tz_match or frequency == "once" else None
            if timezone_name:
                args["timezone_name"] = timezone_name
            if hour is None:
                question = "What local time should this workflow use? For example, 9:00 AM."
            else:
                args["time_of_day"] = f"{hour:02d}:{minute:02d}"
            if frequency == "once" and hour is not None:
                zone = ZoneInfo(timezone_name or "Asia/Kolkata")
                explicit_date = re.search(r"\bon\s+(20\d{2}-\d{2}-\d{2})\b", text, re.I)
                target_date = (datetime.strptime(explicit_date.group(1), "%Y-%m-%d").date()
                               if explicit_date else datetime.now(zone).date() + timedelta(days=1))
                run_at = datetime.strptime(
                    f"{target_date.isoformat()} {hour:02d}:{minute:02d}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=zone)
                if run_at <= datetime.now(zone):
                    question = "That time has already passed. Which future date and local time should I use?"
                else:
                    args["run_at"] = run_at.isoformat()
            if frequency == "weekly":
                weekday_match = re.search(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text, re.I)
                weekdays = {"monday":0,"tuesday":1,"wednesday":2,"thursday":3,"friday":4,"saturday":5,"sunday":6}
                if weekday_match:
                    args["weekday"] = weekdays[weekday_match.group(1).casefold()]
                else:
                    question = "Which weekday should I use for the weekly workflow?"
            if frequency == "monthly":
                day_match = re.search(r"\b(?:day\s+|on\s+(?:the\s+)?)(\d{1,2})(?:st|nd|rd|th)?\b", text, re.I)
                if day_match and 1 <= int(day_match.group(1)) <= 31:
                    args["day_of_month"] = int(day_match.group(1))
                else:
                    question = "Which day of the month should I use? Choose 1 through 31."
            matches.append((match.start(), "automation.schedule", args, question))
        elif self._follow_up_config.search(text):
            match = self._follow_up_config.search(text)
            reference = self._extract_named_reference(text, r"opportunity|project")
            amount_match = re.search(
                r"\b(?:to|every)\s+(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten)\s+days?\b",
                text, re.I,
            )
            amount_words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                            "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
            interval_days = None
            if amount_match:
                raw_amount = amount_match.group(1).casefold()
                interval_days = int(raw_amount) if raw_amount.isdigit() else amount_words[raw_amount]
            question = None
            if not reference:
                question = "Follow-up intervals are configured per opportunity. Which opportunity ID should I update?"
            elif interval_days is None or not 1 <= interval_days <= 365:
                question = "What interval in days should I save? Choose 1 through 365."
            matches.append((match.start(), "follow_ups.update_config",
                            {"opportunity_reference": reference, "interval_days": interval_days}, question))
        elif self._automation_control.search(text) and re.search(r"\b(automation|outreach|discovery|scheduler|schedule|assignment)\b", text, re.I):
            match = self._automation_control.search(text)
            operation = "pause" if re.search(r"\b(pause|stop)\b", text, re.I) else "resume"
            all_scope = bool(re.search(r"\b(all|everything|entire organization)\b", text, re.I)) or not re.search(r"\b(outreach|discovery|assignment|qualification|deal|proposal|follow[- ]?up)\b", text, re.I)
            args = {"scope": "organization" if all_scope else "job", "requested_state": operation}
            if not all_scope:
                job_key = re.search(r"\bjob(?:\s+key)?\s*[:#=]?\s*([a-z][a-z0-9_.-]{1,79})\b", text, re.I)
                if job_key:
                    args["job_key"] = job_key.group(1).lower()
                else:
                    workflow_by_subject = (
                        (r"\boutreach\b", "qualification-assignment-outreach"),
                        (r"\bassign(?:ment)?s?\b", "qualification-assignment-outreach"),
                        (r"\b(discovery|truelancer)\b", "truelancer-discovery"),
                        (r"\bqualification\b", "discovery-qualification-prioritization"),
                        (r"\bdeal\b", "deal-review"),
                        (r"\bproposal\b", "proposal-pricing-review"),
                        (r"follow[- ]?up", "follow-up-review"),
                    )
                    selected_template = next((template for pattern, template in workflow_by_subject
                                              if re.search(pattern, text, re.I)), None)
                    if selected_template:
                        args["workflow_template"] = selected_template
                    else:
                        question = "Which saved workflow should I update? Provide its job key or choose the organization-wide setting."
                        matches.append((match.start(), f"automation.{operation}", args, question))
                        job_key = None
                if job_key or args.get("workflow_template"):
                    matches.append((match.start(), f"automation.{operation}", args, None))
            else:
                matches.append((match.start(), f"automation.{operation}", args, None))
        elif self._automation_enable.search(text) and re.search(r"\b(automation|discovery|scheduler|schedule)\b", text, re.I):
            match = self._automation_enable.search(text)
            matches.append((match.start(), "automation.enable", {"scope": "organization", "details": text[:500]}, None))

        if self._business_summary.search(text):
            match = self._business_summary.search(text)
            period = "today" if re.search(r"\btoday\b", text, re.I) else "week" if re.search(r"\bthis week\b", text, re.I) else "month" if re.search(r"\bthis month|monthly\b", text, re.I) else "all"
            arguments: dict[str, Any] = {"period": period}
            date_range = re.search(r"\b(20\d{2}-\d{2}-\d{2})\s+(?:to|through|until)\s+(20\d{2}-\d{2}-\d{2})\b", text, re.I)
            if date_range:
                arguments.update(period="custom", start_date=date_range.group(1), end_date=date_range.group(2))
            team_reference = self._extract_named_reference(text, r"team")
            employee_reference = self._extract_named_reference(text, r"employee|member")
            if team_reference:
                arguments["team_reference"] = team_reference
            if employee_reference:
                arguments["employee_reference"] = employee_reference
            platform = re.search(r"\bplatform\s*(?:is|=|:)\s*([A-Za-z0-9_-]{2,40})", text, re.I)
            technology = re.search(r"\btechnology\s*(?:is|=|:)\s*([A-Za-z0-9_+#.-]{1,80})", text, re.I)
            currency = re.search(r"\bcurrency\s*(?:is|=|:)\s*([A-Za-z]{3})\b", text, re.I)
            if platform:
                arguments["platform"] = platform.group(1)
            if technology:
                arguments["technology"] = technology.group(1)
            if currency:
                arguments["currency"] = currency.group(1).upper()
            matches.append((match.start(), "analytics.business_summary", arguments, None))
        elif self._activity.search(text):
            match = self._activity.search(text)
            matches.append((match.start(), "analytics.activity_summary", {"query": text, "limit": 5}, None))
        elif self._opportunity_read.search(text) and not matches:
            match = self._opportunity_read.search(text)
            requested_limit = min(5, _result_limit(text))
            if ((self._rank_status.search(text) or self._rank_filter.search(text))
                    and self._registry.resolve("opportunities.rank").available):
                question = self._budget_currency_question(text)
                matches.append((match.start(), "opportunities.rank", self._rank_arguments(text), question))
            else:
                matches.append((match.start(), "opportunities.search", {"query": text, "limit": requested_limit}, None))

        # Remove accidental duplicate detections of the same action, preserving
        # the earliest occurrence and user-requested sequence.
        ordered: list[tuple[int, str, dict[str, Any], str | None]] = []
        seen: set[str] = set()
        for item in sorted(matches, key=lambda value: value[0]):
            if item[1] not in seen:
                ordered.append(item)
                seen.add(item[1])
        if ordered:
            return self._action_plan(text, ordered)

        if self._mutating_verb.search(text):
            return self._unsupported("I recognized an operation request, but it does not match an approved assistant action.")

        # Existing deterministic app intent matching remains useful for
        # information requests the action registry has not yet adopted.
        existing_intent = classify_application_intent(text)
        if existing_intent:
            return self._application_information(existing_intent)
        return AgentActionPlan(intent=IntentKind.CONVERSATIONAL, status=PlanStatus.PROPOSED, planner="local")

    @staticmethod
    def _extract_reference(text: str) -> str | None:
        match = re.search(
            r"\b(?:association|opportunity|project)(?:\s+(?:id|reference))?\s*[:#=]?\s*"
            r"([0-9a-f]{8}-[0-9a-f-]{27,}|[A-Za-z0-9_-]{12,})\b",
            text,
            re.I,
        )
        return match.group(1) if match else None

    @staticmethod
    def _extract_named_reference(text: str, label_pattern: str) -> str | None:
        match = re.search(
            rf"\b(?:{label_pattern})(?:\s+(?:id|reference))?\s*[:#=]?\s*"
            r"([0-9a-f]{8}-[0-9a-f-]{27,}|[A-Za-z0-9_-]{12,})\b",
            text,
            re.I,
        )
        return match.group(1) if match else None

    @staticmethod
    def _extract_quoted(text: str) -> str | None:
        match = re.search(r"['\"]([^'\"]{1,12000})['\"]", text)
        value = match.group(1).strip() if match else ""
        return value or None

    @staticmethod
    def _extract_hours(text: str) -> int | None:
        match = re.search(r"\bin\s+(\d{1,4})\s+(hours?|days?)\b", text, re.I)
        if match:
            amount = int(match.group(1))
            hours = amount * (24 if match.group(2).casefold().startswith("day") else 1)
            return min(8760, max(1, hours))
        if re.search(r"\btomorrow\b", text, re.I):
            return 24
        if re.search(r"\bnext week\b", text, re.I):
            return 168
        return None

    @staticmethod
    def _rank_arguments(text: str) -> dict[str, Any]:
        args: dict[str, Any] = {"query": text, "limit": 5, "status": "approved"}
        requested_limit = _result_limit(text)
        if requested_limit != 20:
            args["limit"] = requested_limit
        status_match = re.search(r"\b(approved|qualified|pending|rejected|disqualified)\b", text, re.I)
        if status_match:
            status = status_match.group(1).casefold()
            args["status"] = "approved" if status == "qualified" else "rejected" if status == "disqualified" else status
        priority_match = re.search(r"\b(high|medium|low|poor)\s+priority\b|\bpriority\s+(high|medium|low|poor)\b", text, re.I)
        if priority_match:
            args["priority"] = next(value for value in priority_match.groups() if value).casefold()
        technology_match = re.search(
            r"\b(Python|React(?: Native)?|TypeScript|JavaScript|PostgreSQL|Django|FastAPI|Node(?:\.js)?|"
            r"Java|Swift|Kotlin|Flutter|Vue|Angular|AWS|Azure|Docker|Kubernetes|GraphQL)\b", text, re.I,
        )
        if technology_match:
            args["technology"] = technology_match.group(1)
        if re.search(r"\b(immediate|urgent|needs? attention|require(?:s)? attention)\b", text, re.I):
            args["attention_only"] = True
        service_match = re.search(
            r"\b(web application|web development|mobile application|mobile app|custom software|SaaS|"
            r"AI(?:/ML| agent| chatbot| automation)?|workflow automation|API development|UI/UX)\b", text, re.I,
        )
        if service_match:
            args["service"] = service_match.group(1)
        currency_match = re.search(r"\b(USD|EUR|GBP|CAD|AUD|INR)\b", text, re.I)
        currency_code = r"(?:USD|EUR|GBP|CAD|AUD|INR)\s+"
        minimum_match = re.search(
            rf"\b(?:over|above|at least|minimum(?: of)?)\s+(?:{currency_code})?(\d[\d,]*(?:\.\d+)?)\b",
            text, re.I,
        )
        maximum_match = re.search(
            rf"\b(?:under|below|up to|maximum(?: of)?)\s+(?:{currency_code})?(\d[\d,]*(?:\.\d+)?)\b",
            text, re.I,
        )
        between_match = re.search(
            rf"\bbetween\s+(?:{currency_code})?(\d[\d,]*(?:\.\d+)?)\s+(?:and|to)\s+(?:{currency_code})?(\d[\d,]*(?:\.\d+)?)\b",
            text, re.I,
        )
        if between_match:
            minimum_match = minimum_match or between_match
            maximum_match = maximum_match or between_match
        if currency_match and (minimum_match or maximum_match):
            args["budget_currency"] = currency_match.group(1).upper()
            if minimum_match:
                raw_minimum = between_match.group(1) if between_match else minimum_match.group(1)
                args["minimum_budget"] = float(raw_minimum.replace(",", ""))
                args["minimum_budget_inclusive"] = bool(between_match) or not bool(re.search(r"\b(over|above)\b", text, re.I))
            if maximum_match:
                raw_maximum = between_match.group(2) if between_match else maximum_match.group(1)
                args["maximum_budget"] = float(raw_maximum.replace(",", ""))
                args["maximum_budget_inclusive"] = bool(between_match) or not bool(re.search(r"\b(under|below)\b", text, re.I))
        return args

    @staticmethod
    def discovery_arguments(text: str) -> dict[str, Any]:
        """Parse only bounded listing filters; the provider fetch remains broad."""
        ranked = LocalIntentRouter._rank_arguments(text)
        pages_match = re.search(r"\b(?:first\s+)?([1-3])\s+pages?\b", text, re.I)
        category_match = re.search(
            r"\b(website|web\s+application|web\s+app|web\s+development|mobile\s+application|mobile\s+app|"
            r"custom\s+software|software|saas|machine\s+learning|ai\s*/?\s*ml|ai\s+agent|ai\s+automation|"
            r"chatbot|workflow\s+automation|business\s+process\s+automation|api\s+integration|"
            r"system\s+integration|ui\s*/?\s*ux)\b", text, re.I,
        )
        raw_category = category_match.group(1).casefold().replace(" ", "_") if category_match else None
        category_aliases = {
            "web_development": "website",
            "web_application": "web_application", "web_app": "web_application",
            "mobile_application": "mobile_application", "mobile_app": "mobile_application",
            "custom_software": "software", "machine_learning": "ai_ml", "ai_ml": "ai_ml",
            "ai_agent": "ai_ml", "chatbot": "ai_ml", "workflow_automation": "automation",
            "ai_automation": "automation",
            "business_process_automation": "automation", "api_integration": "api_integration",
            "system_integration": "api_integration", "ui_ux": "ui_ux",
        }
        project_category = category_aliases.get(raw_category, raw_category)
        topical_terms = []
        if project_category:
            topical_terms.append(category_match.group(1))
        if ranked.get("technology"):
            topical_terms.append(ranked["technology"])
        return {
            "platform": "truelancer",
            "query": " ".join(topical_terms)[:120] or "software developer",
            "max_pages": int(pages_match.group(1)) if pages_match else 1,
            "project_category": project_category,
            "technology": ranked.get("technology"),
            "minimum_budget": ranked.get("minimum_budget"),
            "minimum_budget_inclusive": ranked.get("minimum_budget_inclusive", True),
            "maximum_budget": ranked.get("maximum_budget"),
            "maximum_budget_inclusive": ranked.get("maximum_budget_inclusive", True),
            "budget_currency": ranked.get("budget_currency"),
        }

    @staticmethod
    def _budget_currency_question(text: str) -> str | None:
        has_numeric_bound = bool(re.search(
            r"\b(?:over|above|at least|minimum(?: of)?|under|below|up to|maximum(?: of)?)\s+"
            r"(?:\d[\d,]*(?:\.\d+)?|(?:USD|EUR|GBP|CAD|AUD|INR)\s+\d[\d,]*(?:\.\d+)?)\b",
            text, re.I,
        )) or bool(re.search(
            r"\bbetween\s+(?:\d[\d,]*(?:\.\d+)?|(?:USD|EUR|GBP|CAD|AUD|INR)\s+\d[\d,]*(?:\.\d+)?)\s+(?:and|to)\s+\d[\d,]*(?:\.\d+)?\b",
            text, re.I,
        ))
        has_currency = bool(re.search(r"\b(?:USD|EUR|GBP|CAD|AUD|INR)\b", text, re.I))
        return ("Which currency should I use for that budget range? I won't convert currencies."
                if has_numeric_bound and not has_currency else None)

    def _action_plan(self, text, ordered) -> AgentActionPlan:
        multi = len(ordered) > 1
        intent = IntentKind.MULTI_ACTION if multi else IntentKind.SINGLE_ACTION
        if any(item[1].startswith("automation.") for item in ordered):
            intent = IntentKind.AUTOMATION_CONTROL if "pause" in text.casefold() or "resume" in text.casefold() else IntentKind.AUTOMATION_CONFIGURATION
        steps: list[ActionPlanStep] = []
        all_unavailable = True
        any_approval = False
        any_clarification = False
        previous_ids: list[str] = []
        for index, (_, action_id, raw_args, question) in enumerate(ordered):
            missing: tuple[str, ...] = ()
            try:
                definition = self._registry.resolve(action_id)
            except UnknownActionError:
                decision = PolicyDecision(status=PolicyStatus.UNSUPPORTED_ACTION, reason_code="unknown_action",
                    explanation="This action is not registered.", allowed=False)
                status = StepStatus.UNAVAILABLE
                arguments = {}
            else:
                fields = set(definition.input_model.model_fields)
                arguments = {key: value for key, value in raw_args.items() if key in fields and value is not None}
                missing = tuple(
                    name for name, field in definition.input_model.model_fields.items()
                    if field.is_required() and name not in arguments
                )
                if not definition.available:
                    requirements = tuple(
                        ["verified_action_handler"]
                        + (["user_confirmation"] if definition.confirmation_required else [])
                        + list(definition.domain_approvals)
                        + [f"feature_gate:{gate}" for gate in definition.operational_feature_gates]
                        + [f"input:{name}" for name in missing]
                    )
                    policy_status = (
                        PolicyStatus.OPERATIONALLY_RESTRICTED if definition.external_side_effect
                        else PolicyStatus.MISSING_DEPENDENCY
                    )
                    decision = PolicyDecision(status=policy_status,
                        reason_code="action_not_available", explanation=definition.availability_reason or "The action is unavailable.",
                        allowed=False, requirements=tuple(requirements))
                    status = StepStatus.UNAVAILABLE
                elif missing:
                    decision = PolicyDecision(status=PolicyStatus.INVALID_INPUT, reason_code="missing_required_information",
                        explanation="More information is needed before this action can be planned.", allowed=False,
                        requirements=missing)
                    status = StepStatus.PROPOSED
                    any_clarification = True
                else:
                    decision = PolicyDecision(status=PolicyStatus.PENDING, reason_code="policy_pending",
                        explanation="Authorization is evaluated immediately before execution.", allowed=False)
                    # Planning lacks trusted request context. The executor
                    # re-evaluates policy immediately before a handler runs.
                    status = StepStatus.PROPOSED
                    all_unavailable = False
                if question:
                    any_clarification = True
                if definition.confirmation_required or definition.domain_approvals:
                    any_approval = True
            step_id = f"step-{index + 1}"
            dependencies = (previous_ids[-1],) if multi and previous_ids else ()
            steps.append(ActionPlanStep(step_id=step_id, action_id=action_id,
                arguments=arguments, depends_on=dependencies, status=status, policy=decision,
                missing_information=missing,
                ambiguity=(question,) if question else ()))
            previous_ids.append(step_id)

        status = PlanStatus.UNAVAILABLE if all_unavailable else PlanStatus.PROPOSED
        if any_clarification and not multi:
            status = PlanStatus.CLARIFICATION_REQUIRED
        elif any_approval and not all_unavailable:
            status = PlanStatus.APPROVAL_REQUIRED
        clarification = next((question for _, _, _, question in ordered if question), None)
        if clarification is None:
            clarification = next((step.ambiguity[0] for step in steps if step.ambiguity), None)
        return AgentActionPlan(intent=intent, status=status, steps=tuple(steps),
            clarification_question=clarification, planner="local")

    @staticmethod
    def _clarification(question: str) -> AgentActionPlan:
        return AgentActionPlan(intent=IntentKind.AMBIGUOUS, status=PlanStatus.CLARIFICATION_REQUIRED,
            clarification_question=question, planner="local")

    @staticmethod
    def _unsupported(message: str) -> AgentActionPlan:
        decision = PolicyDecision(status=PolicyStatus.UNSUPPORTED_ACTION, reason_code="unsupported_instruction",
            explanation=message, allowed=False)
        step = ActionPlanStep(step_id="step-1", action_id="agent.unsupported", arguments={},
            status=StepStatus.UNAVAILABLE, policy=decision)
        return AgentActionPlan(intent=IntentKind.UNSUPPORTED, status=PlanStatus.UNAVAILABLE,
            steps=(step,), planner="local")

    @staticmethod
    def _application_information(intent: str) -> AgentActionPlan:
        # Legacy read-only retrieval remains handled by ChatService. This plan
        # records the recognized information intent without replacing it.
        return AgentActionPlan(intent=IntentKind.APPLICATION_INFORMATION,
            status=PlanStatus.PROPOSED, validation_errors=(f"existing_read_intent:{intent}",), planner="local")


def validate_structured_proposal(
    proposal: StructuredActionProposal,
    registry: AgentActionRegistry,
) -> AgentActionPlan:
    """Validate provider proposals against exact IDs and registered input schemas."""
    steps: list[ActionPlanStep] = []
    previous: set[str] = set()
    for index, proposed in enumerate(proposal.steps):
        try:
            definition = registry.resolve(proposed.action_id)
            validated = definition.input_model.model_validate(proposed.arguments)
        except UnknownActionError as exc:
            raise PlanningUnavailable("The planner selected an unregistered action.") from exc
        except (ValidationError, TypeError, ValueError) as exc:
            raise PlanningUnavailable("The planner supplied invalid action arguments.") from exc
        step_id = f"step-{index + 1}"
        if any(dependency not in previous for dependency in proposed.depends_on):
            raise PlanningUnavailable("The planner returned invalid step dependencies.")
        decision = PolicyDecision(
            status=PolicyStatus.MISSING_AUTHORIZATION,
            reason_code="trusted_policy_not_yet_evaluated",
            explanation="The backend must evaluate permissions and approvals before execution.",
            allowed=False,
        )
        steps.append(ActionPlanStep(step_id=step_id, action_id=definition.action_id,
            arguments=validated.model_dump(mode="json"), depends_on=proposed.depends_on,
            status=StepStatus.PROPOSED, policy=decision))
        previous.add(step_id)
    return AgentActionPlan(intent=IntentKind.MULTI_ACTION if len(steps) > 1 else IntentKind.SINGLE_ACTION,
        status=PlanStatus.PROPOSED, steps=tuple(steps),
        clarification_question=proposal.clarification_question, planner="gemini")
