"""Allow-listed assistant retrieval for synthetic demo and durable records.

The demo retriever reads synthetic organization records. The Supabase retriever
uses the verified context, persistent organization associations and the
assignment service. Neither exposes URLs, client/contact details, budgets or
free-text descriptions to the generation provider.
"""

from __future__ import annotations

import re
import logging
from datetime import date, datetime, time, timedelta
from typing import Callable, Iterable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .service import ApplicationDataResult
from ..business_ops.context import TrustedBusinessContext
from .local_intelligence import (
    analyze_query,
    application_search_query,
    classify_application_intent,
    entity_matches_text,
    score_text,
)

logger = logging.getLogger("scrapescout.chat.application_retriever")


def _budget_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str):
        return None
    match = re.search(
        r"(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>k|m|million|lakh|lac|crore)?\b",
        value, re.I,
    )
    if not match:
        return None
    number = float(match.group("number").replace(",", ""))
    multiplier = {
        "k": 1_000, "m": 1_000_000, "million": 1_000_000,
        "lakh": 100_000, "lac": 100_000, "crore": 10_000_000,
    }.get((match.group("unit") or "").casefold(), 1)
    return number * multiplier


def _currency_code(value: object) -> str | None:
    text = str(value or "").casefold()
    if re.search(r"\binr\b|\brupees?\b|\brs\.?\b|\u20b9", text):
        return "INR"
    if re.search(r"\busd\b|\$", text):
        return "USD"
    if re.search(r"\beur\b|\u20ac", text):
        return "EUR"
    if re.search(r"\bgbp\b|\u00a3", text):
        return "GBP"
    return None


def _date_value(value: object, timezone_name: str = "Asia/Kolkata") -> datetime | None:
    zone = ZoneInfo(timezone_name)
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = datetime.combine(date.fromisoformat(value.strip()[:10]), time.min)
            except ValueError:
                return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)


def _matches_date_window(
    value: object,
    window: str | None,
    *,
    now: datetime | None = None,
    timezone_name: str = "Asia/Kolkata",
) -> bool:
    if not window:
        return True
    zone = ZoneInfo(timezone_name)
    target = _date_value(value, timezone_name)
    if target is None:
        return False
    current = (now or datetime.now(zone)).astimezone(zone)
    if window == "today":
        return target.date() == current.date()
    if window == "yesterday":
        return target.date() == (current.date() - timedelta(days=1))
    if window == "last_7_days":
        return current - timedelta(days=7) <= target <= current
    if window == "last_30_days":
        return current - timedelta(days=30) <= target <= current
    if window == "this_week":
        week_start = current.date() - timedelta(days=current.weekday())
        return week_start <= target.date() <= current.date()
    return False


def _category_matches(row: dict, wanted: str | None) -> bool:
    if not wanted:
        return True
    value = " ".join(str(row.get(key) or "") for key in ("category", "project_type", "title")).casefold()
    patterns = {
        "website": r"\b(website|web site|web application|web app|web development)\b",
        "mobile": r"\b(mobile|android|ios|mobile application|mobile app)\b",
        "software": r"\b(software|saas|custom application|custom system)\b",
    }
    return bool(re.search(patterns[wanted], value))


def _sort_key(row: dict, field: str):
    if field == "budget":
        value = _budget_number(row.get("budget"))
    elif field == "qualification_score":
        try:
            value = float(row.get("qualification_score")) if row.get("qualification_score") is not None else None
        except (TypeError, ValueError):
            value = None
    elif field == "priority":
        value = {"high": 4, "medium": 3, "low": 2, "poor": 1}.get(
            str(row.get("priority") or "").casefold()
        )
    elif field == "deadline":
        value = _date_value(row.get("deadline"))
    else:
        value = _date_value(row.get("created_at"))
    return (value is not None, value)


def _assignment_state(row: dict) -> bool | None:
    """Return assignment presence only when the record contains authoritative evidence."""
    for key in ("assigned_to", "assigned_to_id", "assigned_user_id", "assigned_to_name"):
        if key in row:
            return bool(row.get(key))
    if "is_assigned" in row:
        return bool(row.get("is_assigned"))
    status = str(row.get("assignment_status") or "").casefold()
    if status in {"active", "assigned", "current"}:
        return True
    if status in {"unassigned", "none", "cancelled", "canceled", "inactive"}:
        return False
    return None


def _search_subject(query: str, plan) -> str:
    """Leave only free-text subject terms after structured filters are parsed."""
    # Structured attribute requests operate on the organization-scoped result
    # set (or the explicitly pinned prior record). Do not let a misspelled
    # field label such as "qulification status" become a fuzzy title filter.
    if plan.fields and not plan.entities and plan.mode != "compare":
        return ""
    terms = application_search_query(query).split()
    if not terms or plan.entities:
        return ""
    non_subject = {
        "budget", "budgets", "price", "pricing", "cost", "costs", "amount", "currency",
        "deadline", "due", "date", "delivery", "timeline", "technology", "technologies",
        "technol", "stack", "framework", "qualification", "qualifying", "qualifi",
        "eligibility", "eligible", "status", "stage", "approved", "qualified", "pending",
        "rejected", "disqualified", "reason", "reasons", "score", "scoring", "priority",
        "rank", "ranking", "assigned", "unassigned", "assignment", "employee", "employees",
        "above", "over", "greater", "than", "least", "minimum", "maximum", "include",
        "including", "specified", "recorded", "listed", "currently", "existing", "existing",
        "company", "suitable", "prioritize", "prioritise", "today", "discovered", "summarize",
        "summarise", "summary", "compare", "compared", "based", "why", "still", "should",
        "highest", "lowest", "sorted", "sort", "from", "descending", "ascending",
        "qualification", "qualifying", "qualifi", "eligible", "eligibility", "include",
        "including", "require", "required", "requiring", "five", "four", "three", "two",
        "one", "six", "seven", "eight", "nine", "ten", "company", "our", "existing",
        "business", "pipeline", "lead", "leads", "approved", "pending", "rejected",
        "statu", "approv", "reject", "pend", "bas", "categor", "discover", "includ",
        "eligibility", "eligible", "ineligible",
        "yet", "employe", "employ", "employee", "employees", "assigned", "unassigned",
    }
    filter_terms: set[str] = set()
    category_terms = {
        "website": {"website", "web", "site", "development", "application", "app"},
        "mobile": {"mobile", "android", "ios", "development", "application", "app"},
        "software": {"software", "saas", "custom", "development", "application", "system"},
    }
    if plan.category:
        filter_terms.update(category_terms.get(plan.category, set()))
    for value in plan.technologies:
        filter_terms.update(re.findall(r"[a-z0-9+#.]+", value.casefold()))
    if plan.priority:
        filter_terms.update({"high", "medium", "low", "poor", "priority", "priorities"})
    return " ".join(
        term for term in terms
        if term.casefold() not in filter_terms and term.casefold() not in non_subject
    )


def _qualification_bucket(value: object) -> str:
    status = str(value or "").casefold()
    if status in {"qualified", "approved", "accepted"}:
        return "approved"
    if status in {"pending", "pending_review", "awaiting_qualification", "awaiting_review", "in_review"}:
        return "pending"
    if status in {"rejected", "disqualified", "declined", "ineligible"}:
        return "rejected"
    return "unknown"


def _comparison_order(row: dict, query: str, fallback: int = 0) -> tuple[int, int]:
    title = str(row.get("title") or "").casefold()
    position = query.casefold().find(title) if title else -1
    return (position if position >= 0 else 10**9, fallback)


class LocalOpportunityAssistantRetriever:
    """Search synthetic organization-owned opportunities using trusted context."""

    _STOP_WORDS = {
        "a", "about", "added", "all", "and", "are", "available", "for", "find",
        "from", "in", "list", "me", "my", "of", "opportunity", "opportunities",
        "please", "project", "projects", "recent", "recently", "related", "require",
        "required", "requiring", "requires", "show", "the", "to", "what", "which",
        "with", "technology", "technologies", "awaiting", "pending", "qualification",
        "status", "qualified", "disqualified", "unqualified",
        "lead", "leads",
    }

    def __init__(
        self,
        *,
        context: TrustedBusinessContext,
        records_for_organization: Callable[[str], Iterable[dict]],
    ) -> None:
        self._context = context
        self._records_for_organization = records_for_organization

    def retrieve_for_action(self, context, query, *, expected_intent):
        intents = {
            "opportunity_search": "opportunities",
            "analytics": "analytics",
        }
        if expected_intent not in intents:
            raise ValueError("Unsupported registered retrieval action.")
        return self.retrieve(
            context, query,
            _action_intent=intents[expected_intent],
        )

    def retrieve(
        self, context: TrustedBusinessContext, query: str,
        source_ids: Iterable[str] = (),
        *, _action_intent: str | None = None,
    ) -> ApplicationDataResult:
        if context != self._context:
            raise PermissionError("Assistant tool context does not match verified membership.")
        if not isinstance(query, str) or not query.strip():
            return ApplicationDataResult()

        normalized = " ".join(query.casefold().split())
        intent = classify_application_intent(normalized)
        plan = analyze_query(normalized)
        intent = plan.intent or intent
        if _action_intent is not None:
            if _action_intent not in {"opportunities", "analytics"}:
                raise ValueError("Unsupported registered retrieval intent.")
            from dataclasses import replace as replace_query_plan
            plan = replace_query_plan(plan, intent=_action_intent)
            intent = _action_intent
        if intent and intent != "opportunities":
            return ApplicationDataResult(
                intent="unsupported_application_data",
                available=False,
                limitation="This assistant environment does not yet provide authorized retrieval for that business information.",
            )

        if intent != "opportunities":
            return ApplicationDataResult()

        # The current opportunity records do not carry a verified team owner.
        # Admin and Employee have approved organization-wide opportunity read
        # access; a Team Manager cannot safely be narrowed to managed teams yet.
        if context.role not in {"admin", "employee"}:
            return ApplicationDataResult(
                intent="opportunity_search",
                available=False,
                limitation="Opportunity search is unavailable for this role until records can be scoped to verified managed teams.",
            )

        search_query = _search_subject(normalized, plan)
        pending_only = plan.group_by is None and (plan.status == "pending" or bool(re.search(r"\b(awaiting|pending|unqualified)\b", normalized)))
        qualified_only = plan.group_by is None and (plan.status == "approved" or bool(re.search(r"\b(qualified|approved)\b", normalized)))
        disqualified_only = plan.group_by is None and bool(re.search(r"\b(disqualified|rejected)\b", normalized))
        recent = bool(re.search(r"\b(recent|recently|latest|newest|added today)\b", normalized))
        authorized_source_ids = {str(value) for value in source_ids if value}

        records = list(self._records_for_organization(context.organization_id))
        safe_rows = []
        assignment_filter_unavailable = False
        for row in records:
            if row.get("organization_id") != context.organization_id:
                raise RuntimeError("Opportunity repository returned a different organization.")
            if authorized_source_ids and str(row.get("id")) not in authorized_source_ids:
                continue
            if row.get("is_duplicate") is True:
                continue
            status = str(row.get("qualifying_status") or row.get("qualification_status") or "unknown").casefold()
            is_qualified = row.get("is_qualified") is True or status in {"qualified", "approved"}
            if pending_only and (is_qualified or status not in {"pending", "pending_review", "awaiting_qualification"}):
                continue
            if qualified_only and not is_qualified:
                continue
            if disqualified_only and status not in {"disqualified", "rejected"}:
                continue

            title = str(row.get("title") or "")
            if plan.entities and not any(entity_matches_text(terms, title) for _, terms in plan.entities):
                continue
            technologies = row.get("required_technologies", [])
            technologies = technologies if isinstance(technologies, list) else []
            searchable_technology = " ".join(str(value) for value in technologies if isinstance(value, str))
            technology_set = searchable_technology.casefold()
            if plan.technologies and any(value.casefold() not in technology_set for value in plan.technologies):
                # Permit a technology present in the project title/category,
                # while requiring actual evidence in the record.
                title_category = f"{title} {row.get('category') or ''}".casefold()
                if any(value.casefold() not in title_category for value in plan.technologies):
                    continue
            if not _category_matches(row, plan.category):
                continue
            budget = _budget_number(row.get("budget"))
            if plan.minimum_budget is not None and (
                budget is None or budget < plan.minimum_budget
                or (budget == plan.minimum_budget and not plan.minimum_budget_inclusive)
            ):
                continue
            if plan.maximum_budget is not None and (
                budget is None or budget > plan.maximum_budget
                or (budget == plan.maximum_budget and not plan.maximum_budget_inclusive)
            ):
                continue
            row_currency = _currency_code(row.get("currency") or row.get("budget"))
            if plan.currency and (budget is None or row_currency != plan.currency):
                continue
            if plan.priority and str(row.get("priority") or "").casefold() != plan.priority:
                continue
            assignment_present = _assignment_state(row)
            if plan.assignment_state and assignment_present is None:
                assignment_filter_unavailable = True
                continue
            if plan.assignment_state == "assigned" and assignment_present is not True:
                continue
            if plan.assignment_state == "unassigned" and assignment_present is not False:
                continue
            if plan.date_window and not _matches_date_window(row.get(plan.date_field or "created_at"), plan.date_window):
                continue

            searchable = " ".join([
                title,
                str(row.get("category") or ""),
                str(row.get("project_type") or ""),
                str(row.get("source_name") or ""),
                " ".join(str(value) for value in row.get("required_technologies", []) if isinstance(value, str)),
            ]).casefold()
            match = score_text(search_query, searchable) if search_query else None
            minimum_coverage = 0.45 if plan.mode == "single" and len(search_query.split()) >= 3 else 0.2
            if match and not plan.entities and plan.mode != "compare" and (
                match.score < 0.25 or match.coverage < minimum_coverage
            ):
                continue
            identifier = row.get("id")
            title = row.get("title")
            if not isinstance(identifier, str) or not identifier.strip() or not isinstance(title, str) or not title.strip():
                continue
            safe_row = {
                "id": identifier,
                "organization_id": context.organization_id,
                "title": title,
                "category": row.get("category") or "",
                "required_technologies": technologies if isinstance(technologies, list) else [],
                "qualifying_status": status,
                "qualification_status": status,
                "created_at": str(row.get("created_at") or ""),
                "project_type": str(row.get("project_type") or ""),
            }
            if "budget" in plan.fields or "currency" in plan.fields or plan.minimum_budget is not None or plan.maximum_budget is not None:
                safe_row["budget"] = row.get("budget")
                safe_row["currency"] = row.get("currency")
            if "deadline" in plan.fields:
                safe_row["deadline"] = row.get("deadline")
            if "qualification_reason" in plan.fields:
                safe_row["qualification_reason"] = row.get("qualification_reason")
                safe_row["eligibility_status"] = row.get("eligibility_status")
            if "eligibility_status" in plan.fields:
                safe_row["eligibility_status"] = row.get("eligibility_status")
            if "qualification_score" in plan.fields or "priority" in plan.fields or plan.sort_field == "qualification_score":
                safe_row["qualification_score"] = row.get("qualification_score")
                safe_row["priority"] = row.get("priority")
            if "assignment" in plan.fields:
                safe_row["assigned_to_name"] = row.get("assigned_to_name")
                safe_row["assignment_lookup_available"] = assignment_present is not None
            if match is not None:
                safe_row["_query_match_score"] = match.score
                safe_row["_query_match_coverage"] = match.coverage
            safe_rows.append(safe_row)

        if assignment_filter_unavailable:
            return ApplicationDataResult(
                intent="opportunity_search", available=False,
                limitation="Assignment status is unavailable for some projects, so I couldn't safely apply that filter.",
            )

        sort_field = plan.sort_field or ("created_at" if recent else None)
        sort_direction = plan.sort_direction or ("desc" if recent else "asc")
        limitation = None
        grouped_counts = None
        if plan.group_by == "qualification_status":
            grouped_counts = {status: 0 for status in ("approved", "pending", "rejected")}
            for row in safe_rows:
                bucket = _qualification_bucket(row.get("qualifying_status"))
                if bucket in grouped_counts:
                    grouped_counts[bucket] += 1
        if plan.mode == "compare" and plan.entities and sort_field is None:
            def comparison_order(row):
                for index, (_, terms) in enumerate(plan.entities):
                    if entity_matches_text(terms, str(row.get("title") or "")):
                        return index
                return len(plan.entities)
            safe_rows.sort(key=comparison_order)
        elif plan.mode == "compare" and not plan.entities:
            matched = [row for row in safe_rows if row.get("_query_match_coverage", 0) >= 0.25]
            matched.sort(key=lambda row: (
                row.get("_query_match_score", 0), row.get("_query_match_coverage", 0)
            ), reverse=True)
            safe_rows = matched[:2]
            safe_rows.sort(key=lambda row: _comparison_order(row, normalized))
        if sort_field == "budget":
            budget_rows = [row for row in safe_rows if _budget_number(row.get("budget")) is not None]
            currencies = {_currency_code(row.get("currency") or row.get("budget")) for row in budget_rows}
            has_unknown_currency = None in currencies
            currencies.discard(None)
            if not plan.currency and (len(currencies) > 1 or has_unknown_currency):
                limitation = (
                    "Budgets use different or unrecorded currencies, so I have not ranked them against each other."
                )
            else:
                known = [row for row in safe_rows if _sort_key(row, "budget")[1] is not None]
                unknown = [row for row in safe_rows if _sort_key(row, "budget")[1] is None]
                known.sort(key=lambda row: _sort_key(row, "budget")[1], reverse=sort_direction != "asc")
                safe_rows = known + unknown
        elif sort_field:
            known = [row for row in safe_rows if _sort_key(row, sort_field)[1] is not None]
            unknown = [row for row in safe_rows if _sort_key(row, sort_field)[1] is None]
            known.sort(key=lambda row: _sort_key(row, sort_field)[1], reverse=sort_direction != "asc")
            safe_rows = known + unknown
        elif plan.mode != "compare":
            safe_rows.sort(key=lambda row: row["created_at"], reverse=True)
        for row in safe_rows:
            row.pop("_query_match_score", None)
            row.pop("_query_match_coverage", None)
        if plan.mode == "count":
            return ApplicationDataResult(
                intent="opportunity_search", records=safe_rows[:plan.result_limit],
                total_count=sum(grouped_counts.values()) if grouped_counts is not None else len(safe_rows),
                limitation=limitation, grouped_counts=grouped_counts,
            )
        return ApplicationDataResult(
            intent="opportunity_search", records=safe_rows[:plan.result_limit],
            total_count=sum(grouped_counts.values()) if grouped_counts is not None else len(safe_rows),
            limitation=limitation, grouped_counts=grouped_counts,
        )

    def resolve_source_titles(self, context: TrustedBusinessContext, source_ids: list[str]) -> list[str]:
        if context != self._context:
            raise PermissionError("Assistant source context does not match verified membership.")
        wanted = set(source_ids)
        if not wanted:
            return []
        rows = self._records_for_organization(context.organization_id)
        by_id = {
            str(row.get("id")): str(row.get("title"))[:200]
            for row in rows
            if row.get("organization_id") == context.organization_id
            and str(row.get("id")) in wanted
            and isinstance(row.get("title"), str) and row.get("title").strip()
        }
        return [by_id[identifier] for identifier in source_ids if identifier in by_id][:5]

    def retrieve_with_context(
        self, context: TrustedBusinessContext, query: str, source_ids: Iterable[str]
    ) -> ApplicationDataResult:
        """Pin a follow-up to prior records after rechecking organization scope."""
        return self.retrieve(context, query, source_ids=source_ids)


class SupabaseOpportunityAssistantRetriever:
    """Retrieve a small, authorized opportunity projection from durable storage.

    The repository is already bound to the verified organization. Employee and
    manager results are further narrowed through the assignment service; no
    client identities, contact data, budgets, free-text descriptions, or URLs
    are sent to the model.
    """

    def __init__(
        self, *, context: TrustedBusinessContext, repository, assignment_service,
        runtime=None, notification_repository=None, timezone_provider: Callable[[], object] | None = None,
    ):
        self._context = context
        self._repository = repository
        self._assignment_service = assignment_service
        self._runtime = runtime
        self._timezone_provider = timezone_provider
        if notification_repository is not None and getattr(notification_repository, "context", None) != context:
            raise PermissionError("Notification retrieval must use the exact verified membership context.")
        self._notification_repository = notification_repository

    def retrieve_for_action(self, context, query, *, expected_intent):
        intents = {
            "opportunity_search": "opportunities",
            "analytics": "analytics",
        }
        if expected_intent not in intents:
            raise ValueError("Unsupported registered retrieval action.")
        return self.retrieve(
            context, query,
            _action_intent=intents[expected_intent],
        )

    def retrieve(
        self, context: TrustedBusinessContext, query: str,
        source_ids: Iterable[str] = (),
        *, _action_intent: str | None = None,
    ) -> ApplicationDataResult:
        if context != self._context:
            raise PermissionError("Assistant retrieval context does not match verified membership.")
        normalized = " ".join(str(query or "").casefold().split())
        if not normalized:
            return ApplicationDataResult()
        intent = classify_application_intent(normalized)
        plan = analyze_query(normalized)
        intent = plan.intent or intent
        if _action_intent is not None:
            if _action_intent not in {"opportunities", "analytics"}:
                raise ValueError("Unsupported registered retrieval intent.")
            from dataclasses import replace as replace_query_plan
            plan = replace_query_plan(plan, intent=_action_intent)
            intent = _action_intent
        if intent is None:
            return ApplicationDataResult()
        timezone_name = "Asia/Kolkata"
        if plan.date_window and self._timezone_provider is not None:
            try:
                configured = self._timezone_provider()
                if isinstance(configured, dict):
                    configured = configured.get("timezone_name")
                if configured:
                    timezone_name = str(configured)
                ZoneInfo(timezone_name)
            except Exception:
                return ApplicationDataResult(
                    intent="opportunity_search", available=False,
                    limitation="The organization time zone could not be verified, so I couldn't safely determine which records are from today.",
                )

        try:
            associations = self._repository.list_associations()
        except Exception as exc:
            logger.warning("assistant_retrieval_failed stage=organization_associations error_type=%s",
                           type(exc).__name__)
            return ApplicationDataResult(
                intent="opportunity_search", available=False,
                limitation="I couldn’t retrieve the organization’s opportunity records just now. Please retry shortly.",
            )
        if context.role in {"employee", "team_manager"}:
            try:
                scoped = self._assignment_service.list_assignments(limit=1000)
            except Exception as exc:
                logger.warning("assistant_retrieval_failed stage=assignment_scope error_type=%s",
                               type(exc).__name__)
                return ApplicationDataResult(
                    intent="opportunity_search", available=False,
                    limitation="I couldn’t verify your opportunity access scope just now. Please retry shortly.",
                )
            assignment_rows = getattr(scoped, "assignments", scoped)
            visible_ids = {str(getattr(item, "project_id", "")) for item in assignment_rows}
            # Association identifiers, not shared canonical identifiers, are
            # the externally visible organization-owned project IDs.
            associations = [row for row in associations if str(row.get("id")) in visible_ids]
        elif context.role not in {"admin", "viewer"}:
            return ApplicationDataResult(
                intent="opportunity_search", available=False,
                limitation="Opportunity retrieval is not authorized for this role.",
            )

        requested_source_ids = {str(value) for value in source_ids if value}
        if requested_source_ids and intent not in {"notifications", "teams"}:
            associations = [
                row for row in associations
                if str(row.get("id")) in requested_source_ids
            ]

        association_by_id = {str(row.get("id")): row for row in associations}
        canonical_ids = [str(row.get("canonical_project_id")) for row in associations if row.get("canonical_project_id")]
        try:
            canonical_rows = self._repository.get_canonical_projects(canonical_ids) if canonical_ids else []
        except Exception as exc:
            logger.warning("assistant_retrieval_failed stage=canonical_opportunities error_type=%s",
                           type(exc).__name__)
            return ApplicationDataResult(
                intent="opportunity_search", available=False,
                limitation="I couldn’t load the saved opportunity details just now. Please retry shortly.",
            )
        canonical_by_id = {str(row.get("id")): row for row in canonical_rows}
        if intent != "opportunities":
            return self._retrieve_business_records(
                intent, normalized, association_by_id, canonical_by_id, plan,
                source_ids=requested_source_ids,
            )
        search_query = _search_subject(normalized, plan)
        pending_only = plan.group_by is None and (plan.status == "pending" or bool(re.search(r"\b(awaiting|pending|unqualified)\b", normalized)))
        qualified_only = plan.group_by is None and (plan.status == "approved" or bool(re.search(r"\b(qualified|approved)\b", normalized)))
        rejected_only = plan.group_by is None and bool(re.search(r"\b(rejected|disqualified)\b", normalized))
        result = []
        assignment_names: dict[str, str] = {}
        assignment_lookup_available = True
        if plan.assignment_state == "unassigned" and qualified_only and not any(
            str(row.get("qualifying_status") or "pending_review").casefold()
            in {"qualified", "approved"}
            for row in associations
        ):
            # The authorized approved set is empty. Report that fact without
            # asking the assignment service to resolve assignments for records
            # that do not exist in this scope.
            return ApplicationDataResult(
                intent="opportunity_search", records=[], total_count=0,
                summary_text="There are no approved opportunities to check for assignment.",
            )
        if "assignment" in plan.fields or plan.assignment_state:
            try:
                current_assignments = self._assignment_service.list_assignments(
                    limit=1000, current_only=True
                )
                assignment_rows = getattr(current_assignments, "assignments", current_assignments)
                assigned_project_ids = {
                    str(getattr(item, "project_id", ""))
                    for item in assignment_rows
                    if getattr(item, "project_id", None) and getattr(item, "assigned_to", None)
                }
                assignment_names = {
                    str(getattr(item, "project_id", "")): str(getattr(item, "assigned_to_name", ""))[:120]
                    for item in assignment_rows
                    if getattr(item, "project_id", None) and getattr(item, "assigned_to_name", None)
                }
            except Exception:
                assignment_lookup_available = False
                assigned_project_ids = set()
        else:
            assigned_project_ids = set()
        if plan.assignment_state and not assignment_lookup_available:
            return ApplicationDataResult(
                intent="opportunity_search", available=False,
                limitation="Assignment status is temporarily unavailable, so I couldn't safely filter these projects.",
            )
        for association in associations:
            if str(association.get("organization_id")) != context.organization_id:
                raise RuntimeError("Opportunity repository returned a different organization.")
            canonical = canonical_by_id.get(str(association.get("canonical_project_id")))
            if canonical is None:
                continue
            title = str(canonical.get("title") or "")
            if plan.entities and not any(entity_matches_text(terms, title) for _, terms in plan.entities):
                continue
            status = str(association.get("qualifying_status") or "pending_review").casefold()
            qualified = status in {"qualified", "approved"}
            if pending_only and qualified:
                continue
            if qualified_only and not qualified:
                continue
            if rejected_only and status not in {"rejected", "disqualified"}:
                continue
            technologies = canonical.get("required_technologies") or []
            technologies_text = " ".join(str(value) for value in technologies if isinstance(value, str))
            if plan.technologies and any(
                value.casefold() not in technologies_text.casefold()
                for value in plan.technologies
            ):
                title_category = f"{title} {canonical.get('category') or ''}".casefold()
                if any(value.casefold() not in title_category for value in plan.technologies):
                    continue
            if not _category_matches({
                "category": canonical.get("category"),
                "project_type": canonical.get("project_type"),
                "title": title,
            }, plan.category):
                continue
            budget = _budget_number(canonical.get("budget"))
            if plan.minimum_budget is not None and (
                budget is None or budget < plan.minimum_budget
                or (budget == plan.minimum_budget and not plan.minimum_budget_inclusive)
            ):
                continue
            if plan.maximum_budget is not None and (
                budget is None or budget > plan.maximum_budget
                or (budget == plan.maximum_budget and not plan.maximum_budget_inclusive)
            ):
                continue
            row_currency = _currency_code(canonical.get("currency") or canonical.get("budget"))
            if plan.currency and (budget is None or row_currency != plan.currency):
                continue
            if plan.group_by is None and plan.status == "approved" and not qualified:
                continue
            if plan.group_by is None and plan.status == "pending" and status not in {"pending", "pending_review", "awaiting_qualification"}:
                continue
            if plan.group_by is None and plan.status == "rejected" and status not in {"rejected", "disqualified"}:
                continue
            if plan.priority and str(association.get("priority") or "").casefold() != plan.priority:
                continue
            assigned = str(association.get("id")) in assigned_project_ids
            if plan.assignment_state == "assigned" and not assigned:
                continue
            if plan.assignment_state == "unassigned" and assigned:
                continue
            if plan.date_window and not _matches_date_window(
                canonical.get(plan.date_field or "created_at")
                or association.get(plan.date_field or "created_at"),
                plan.date_window,
                timezone_name=timezone_name,
            ):
                continue
            original_url = canonical.get("original_url")
            externally_eligible_public_listing = _is_public_truelancer_listing(original_url)
            searchable = " ".join([
                title, str(canonical.get("category") or ""),
                str(canonical.get("project_type") or ""),
                technologies_text,
            ]).casefold()
            match = score_text(search_query, searchable) if search_query else None
            minimum_coverage = 0.45 if plan.mode == "single" and len(search_query.split()) >= 3 else 0.2
            if match and not plan.entities and plan.mode != "compare" and (
                match.score < 0.25 or match.coverage < minimum_coverage
            ):
                continue
            row = {
                "id": str(association["id"]),
                "organization_id": context.organization_id,
                "title": title[:200],
                "category": str(canonical.get("category") or "")[:80],
                "required_technologies": [str(value)[:60] for value in technologies[:20] if isinstance(value, str)],
                "qualifying_status": status,
                "created_at": str(association.get("created_at") or ""),
                **({"external_data_class": "public_opportunity_metadata"}
                   if externally_eligible_public_listing else {}),
            }
            if "budget" in plan.fields or plan.minimum_budget is not None or plan.maximum_budget is not None:
                row["budget"] = canonical.get("budget")
                row["currency"] = canonical.get("currency")
            if "deadline" in plan.fields:
                row["deadline"] = canonical.get("deadline")
            if "qualification_reason" in plan.fields:
                row["qualification_reason"] = association.get("qualification_reason")
                row["eligibility_status"] = association.get("eligibility_status")
            needs_evaluation_history = bool(
                set(plan.fields).intersection({"qualification_reason", "qualification_score", "priority"})
                or plan.sort_field == "qualification_score"
            )
            if needs_evaluation_history and context.role == "admin":
                history_reader = getattr(self._repository, "list_qualification_history", None)
                association_id = str(association.get("id") or "")
                if callable(history_reader) and re.fullmatch(
                    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                    association_id,
                ):
                    try:
                        history = history_reader(association_id, limit=1, offset=0)
                        latest = history[0] if history else {}
                        after_state = latest.get("after_state") if isinstance(latest, dict) else {}
                        after_state = after_state if isinstance(after_state, dict) else {}
                        evaluation = after_state.get("evaluation")
                        evaluation = evaluation if isinstance(evaluation, dict) else {}
                        eligibility = evaluation.get("eligibility") or {}
                        qualification = evaluation.get("qualification") or {}
                        eligibility = eligibility if isinstance(eligibility, dict) else {}
                        qualification = qualification if isinstance(qualification, dict) else {}
                        if row.get("qualification_reason") in (None, "") and (eligibility or qualification):
                            row["qualification_reason"] = {
                                "eligibility": eligibility,
                                "qualification": qualification,
                            }
                        if row.get("qualification_score") is None:
                            row["qualification_score"] = (
                                after_state.get("qualification_score")
                                if after_state.get("qualification_score") is not None
                                else qualification.get("score")
                            )
                        if row.get("priority") in (None, ""):
                            row["priority"] = (
                                after_state.get("priority")
                                or after_state.get("qualification_priority")
                                or qualification.get("priority")
                            )
                        row["qualifying_status"] = after_state.get(
                            "qualifying_status", row["qualifying_status"]
                        )
                    except Exception:
                        # Current authoritative fields remain usable; missing
                        # history is never replaced with a guessed score.
                        pass
            if "eligibility_status" in plan.fields:
                row["eligibility_status"] = association.get("eligibility_status")
            if "qualification_score" in plan.fields or "priority" in plan.fields or plan.sort_field == "qualification_score":
                row["qualification_score"] = (
                    association.get("qualification_score")
                    if association.get("qualification_score") is not None
                    else row.get("qualification_score")
                )
                row["priority"] = association.get("priority") or row.get("priority")
            if "assignment" in plan.fields:
                row["assigned_to_name"] = assignment_names.get(str(association.get("id")))
                row["assignment_lookup_available"] = assignment_lookup_available
            if match is not None:
                row["_query_match_score"] = match.score
                row["_query_match_coverage"] = match.coverage
            result.append(row)

        # Discovery summaries and intake questions use the tenant-scoped
        # private intake repository. These rows remain explicitly noncanonical
        # and nonassignable until an Admin completes the review/link workflow.
        discovery_scope_requested = bool(re.search(
            r"\b(discover\w*|scrap\w*|retriev\w*|private\s+intake|intakes?)\b",
            normalized, re.I,
        ))
        if (discovery_scope_requested or requested_source_ids) and context.role != "viewer":
            list_intakes = getattr(self._repository, "list_manual_intakes", None)
            if callable(list_intakes):
                try:
                    intakes = list_intakes(limit=100)
                except Exception as exc:
                    logger.warning("assistant_retrieval_failed stage=private_discovery_intakes error_type=%s",
                                   type(exc).__name__)
                    return ApplicationDataResult(
                        intent="opportunity_search", available=False,
                        limitation="Private discovery records are temporarily unavailable, so I couldn't complete that discovery summary.",
                    )
                for intake in intakes:
                    if not isinstance(intake, dict) or intake.get("organization_id") != context.organization_id:
                        raise RuntimeError("Private intake repository returned an unauthorized record.")
                    payload = intake.get("payload") if isinstance(intake.get("payload"), dict) else {}
                    title = str(payload.get("title") or "").strip()
                    identifier = intake.get("id")
                    if not title or not isinstance(identifier, str) or not identifier:
                        continue
                    if requested_source_ids and identifier not in requested_source_ids:
                        continue
                    created_at = str(intake.get("submitted_at") or intake.get("created_at") or "")
                    if plan.date_window and not _matches_date_window(
                        created_at, plan.date_window, timezone_name=timezone_name
                    ):
                        continue
                    technologies = payload.get("required_technologies") or []
                    technologies = technologies if isinstance(technologies, list) else []
                    if plan.technologies and any(
                        value.casefold() not in " ".join(map(str, technologies)).casefold()
                        and value.casefold() not in title.casefold()
                        for value in plan.technologies
                    ):
                        continue
                    if not _category_matches({
                        "category": payload.get("category"),
                        "project_type": payload.get("project_type"),
                        "title": title,
                    }, plan.category):
                        continue
                    intake_budget = _budget_number(payload.get("budget"))
                    if plan.minimum_budget is not None and (
                        intake_budget is None or intake_budget < plan.minimum_budget
                        or (intake_budget == plan.minimum_budget and not plan.minimum_budget_inclusive)
                    ):
                        continue
                    if plan.maximum_budget is not None and (
                        intake_budget is None or intake_budget > plan.maximum_budget
                        or (intake_budget == plan.maximum_budget and not plan.maximum_budget_inclusive)
                    ):
                        continue
                    if plan.currency and _currency_code(payload.get("currency") or payload.get("budget")) != plan.currency:
                        continue
                    intake_row = {
                        "id": identifier,
                        "organization_id": context.organization_id,
                        "title": title[:200],
                        "category": str(payload.get("category") or payload.get("project_type") or "")[:80],
                        "project_type": str(payload.get("project_type") or "")[:80],
                        "required_technologies": technologies,
                        "qualifying_status": "pending_review",
                        "status": str(intake.get("status") or "pending_review"),
                        "record_type": "private_intake",
                        "is_private_intake": True,
                        "is_assignable": False,
                        "created_at": created_at,
                    }
                    if "budget" in plan.fields or plan.minimum_budget is not None or plan.maximum_budget is not None:
                        intake_row["budget"] = payload.get("budget")
                        intake_row["currency"] = payload.get("currency")
                    if "deadline" in plan.fields:
                        intake_row["deadline"] = payload.get("deadline")
                    result.append(intake_row)
                if plan.date_window == "today" and not result:
                    summary_text = f"No discovery listings were recorded for today ({timezone_name})."
        sort_field = plan.sort_field
        if sort_field is None and (
            plan.field == "qualification_score"
            or re.search(r"\b(best|top|highest|rank(?:ed|ing)?)\b", normalized)
        ):
            sort_field = "qualification_score"
        sort_direction = plan.sort_direction or ("desc" if sort_field != "deadline" else "asc")
        limitation = None
        grouped_counts = None
        if plan.group_by == "qualification_status":
            grouped_counts = {status: 0 for status in ("approved", "pending", "rejected")}
            for row in result:
                bucket = _qualification_bucket(row.get("qualifying_status"))
                if bucket in grouped_counts:
                    grouped_counts[bucket] += 1
        if plan.mode == "compare" and plan.entities and sort_field is None:
            def comparison_order(row):
                for index, (_, terms) in enumerate(plan.entities):
                    if entity_matches_text(terms, str(row.get("title") or "")):
                        return index
                return len(plan.entities)
            result.sort(key=comparison_order)
        elif plan.mode == "compare" and not plan.entities:
            matched = [row for row in result if row.get("_query_match_coverage", 0) >= 0.25]
            matched.sort(key=lambda row: (
                row.get("_query_match_score", 0), row.get("_query_match_coverage", 0)
            ), reverse=True)
            result = matched[:2]
            result.sort(key=lambda row: _comparison_order(row, normalized))
        if sort_field == "budget":
            budget_rows = [row for row in result if _budget_number(row.get("budget")) is not None]
            currencies = {
                _currency_code(row.get("currency") or row.get("budget"))
                for row in budget_rows
            }
            has_unknown_currency = None in currencies
            currencies.discard(None)
            if not plan.currency and (len(currencies) > 1 or has_unknown_currency):
                limitation = (
                    "Budgets use different or unrecorded currencies, so I have not ranked them against each other."
                )
            else:
                known = [row for row in result if _sort_key(row, sort_field)[1] is not None]
                unknown = [row for row in result if _sort_key(row, sort_field)[1] is None]
                known.sort(key=lambda row: _sort_key(row, sort_field)[1], reverse=sort_direction != "asc")
                result = known + unknown
        elif sort_field:
            known = [row for row in result if _sort_key(row, sort_field)[1] is not None]
            unknown = [row for row in result if _sort_key(row, sort_field)[1] is None]
            known.sort(key=lambda row: _sort_key(row, sort_field)[1], reverse=sort_direction != "asc")
            result = known + unknown
        elif plan.mode != "compare":
            result.sort(key=lambda row: row["created_at"], reverse=True)
        for row in result:
            row.pop("_query_match_score", None)
            row.pop("_query_match_coverage", None)
        return ApplicationDataResult(
            intent="opportunity_search", records=result[:plan.result_limit],
            total_count=sum(grouped_counts.values()) if grouped_counts is not None else len(result),
            limitation=limitation, grouped_counts=grouped_counts,
            summary_text=locals().get("summary_text"),
        )

    def retrieve_with_context(
        self, context: TrustedBusinessContext, query: str, source_ids: Iterable[str]
    ) -> ApplicationDataResult:
        return self.retrieve(context, query, source_ids=source_ids)

    def resolve_source_records(
        self, context: TrustedBusinessContext, source_ids: list[str],
        *, source_types: dict[str, str] | None = None,
    ) -> list[dict[str, str]]:
        """Hydrate bounded source labels after repeating current role/tenant checks."""
        if context != self._context:
            raise PermissionError("Assistant source context does not match verified membership.")
        if not source_ids or len(source_ids) > 10:
            return []
        types = source_types or {}
        by_id: dict[str, tuple[str, str]] = {}

        intake_ids = [identifier for identifier in source_ids if types.get(identifier) == "private_intake"]
        if intake_ids and context.role != "viewer":
            reader = getattr(self._repository, "get_manual_intake_sources", None)
            if callable(reader):
                rows = reader(intake_ids)
            else:
                rows = getattr(self._repository, "list_manual_intakes", lambda **_: [])(limit=100)
                rows = [row for row in rows if str(row.get("id")) in set(intake_ids)]
            for row in rows:
                payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
                title = str(payload.get("title") or "Private discovery listing").strip()[:200]
                if row.get("organization_id") == context.organization_id and str(row.get("id")) in intake_ids:
                    by_id[str(row["id"])] = (title or "Private discovery listing", "private_intake")

        notification_ids = [identifier for identifier in source_ids if types.get(identifier) == "notification"]
        if notification_ids and self._notification_repository is not None:
            notifications = self._notification_repository.list_for_current_user(limit=100)
            for row in notifications:
                identifier = str(row.get("id") or row.get("event_id") or "")
                if identifier in notification_ids:
                    by_id[identifier] = (str(row.get("title") or "Notification")[:160], "notification")

        employee_ids = [identifier for identifier in source_ids if types.get(identifier) == "employee"]
        team_provider = getattr(self._assignment_service, "team_provider", None)
        if employee_ids and team_provider is not None and context.role != "viewer":
            for member in team_provider.list_members():
                identifier = str(getattr(member, "id", ""))
                name = getattr(member, "name", None)
                if identifier in employee_ids and name:
                    by_id[identifier] = (str(name)[:160], "employee")

        opportunity_ids = [
            identifier for identifier in source_ids
            if types.get(identifier, "opportunity") == "opportunity"
        ]
        if opportunity_ids and context.role in {"admin", "employee", "team_manager"}:
            associations = self._repository.list_associations()
            if context.role in {"employee", "team_manager"}:
                if self._assignment_service is None:
                    associations = []
                else:
                    scoped = self._assignment_service.list_assignments(limit=1000)
                    assignment_rows = getattr(scoped, "assignments", scoped)
                    visible_ids = {str(getattr(item, "project_id", "")) for item in assignment_rows}
                    associations = [row for row in associations if str(row.get("id")) in visible_ids]
            associations = [
                row for row in associations
                if row.get("organization_id") == context.organization_id
                and str(row.get("id")) in opportunity_ids and row.get("canonical_project_id")
            ]
            canonical_ids = [str(row["canonical_project_id"]) for row in associations]
            canonical_rows = self._repository.get_canonical_projects(canonical_ids)
            canonical_by_id = {str(row.get("id")): row for row in canonical_rows}
            for row in associations:
                project = canonical_by_id.get(str(row.get("canonical_project_id")))
                title = str(project.get("title") or "") if project else ""
                if title:
                    by_id[str(row["id"])] = (title[:200], "opportunity")

        return [
            {"id": identifier, "title": by_id[identifier][0], "record_type": by_id[identifier][1]}
            for identifier in source_ids if identifier in by_id
        ][:5]

    def resolve_source_titles(
        self, context: TrustedBusinessContext, source_ids: list[str],
        *, source_types: dict[str, str] | None = None,
    ) -> list[str]:
        """Resolve current authorized source names for conversational follow-ups."""
        return [row["title"] for row in self.resolve_source_records(
            context, source_ids, source_types=source_types,
        )]

    def _retrieve_business_records(
        self, intent, normalized, associations, canonicals, plan,
        *, source_ids: set[str] | None = None,
    ):
        if self._runtime is None:
            return ApplicationDataResult(intent=intent, available=False,
                limitation="Business-operation retrieval is unavailable in this runtime.")
        allowed_project_ids = set(associations)
        title_by_id = {
            association_id: str(canonicals.get(str(association.get("canonical_project_id")), {}).get("title") or "")
            for association_id, association in associations.items()
        }

        def allowed_entity(project_id: str) -> bool:
            project_entities = [
                terms for label, terms in plan.entities
                if label.casefold().startswith(("project ", "opportunity ", "deal ", "proposal "))
            ]
            return not project_entities or any(
                entity_matches_text(terms, title_by_id.get(project_id, ""))
                for terms in project_entities
            )

        records = []
        try:
            if intent == "assignments":
                response = self._assignment_service.list_assignments(limit=100, current_only=True)
                employee_entities = [
                    terms for label, terms in plan.entities
                    if label.casefold().startswith(("employee ", "team member "))
                ]
                for item in response.assignments:
                    project_id = str(item.project_id)
                    if project_id not in allowed_project_ids or not allowed_entity(project_id):
                        continue
                    employee_name = str(getattr(item, "assigned_to_name", ""))
                    if employee_entities and not any(
                        entity_matches_text(terms, employee_name) for terms in employee_entities
                    ):
                        continue
                    row = self._record(
                        project_id, "Opportunity assignment", "assignment",
                        getattr(item.status, "value", item.status), None,
                    )
                    row["title"] = title_by_id.get(project_id) or row["title"]
                    if getattr(item, "assigned_to_name", None):
                        row["assigned_to_name"] = str(item.assigned_to_name)[:120]
                    records.append(row)
            elif intent == "follow_ups":
                overdue_only = bool(re.search(r"\boverdue|past due|late follow[- ]?ups?\b", normalized, re.I))
                response = self._runtime.service("follow_up").list_follow_ups(
                    limit=100, overdue_only=overdue_only,
                )
                for item in response.follow_ups:
                    project_id = str(item.project_id)
                    if project_id not in allowed_project_ids or not allowed_entity(project_id):
                        continue
                    if overdue_only and str(getattr(item.status, "value", item.status)).casefold() not in {
                        "pending", "due", "failed",
                    }:
                        continue
                    row = self._record(
                        project_id, title_by_id.get(project_id) or "Follow-up", "follow_up",
                        getattr(item.status, "value", item.status), None,
                        summary=f"Stage {getattr(item, 'stage', 'unknown')}; due {getattr(item, 'due_at', 'date not recorded')}",
                    )
                    row["deadline"] = str(getattr(item, "due_at", "") or "")
                    records.append(row)
                business_total_count = len(records)
            elif intent == "communications":
                response = self._runtime.service("communication").list_conversations(limit=100)
                for item in response.conversations:
                    project_id = str(item.project_id)
                    if project_id not in allowed_project_ids or not allowed_entity(project_id):
                        continue
                    records.append(self._record(
                        project_id, "Outreach conversation", "conversation",
                        getattr(item.status, "value", item.status), None,
                    ))
            elif intent == "contacts":
                communication = self._runtime.service("communication")
                contact_count = 0
                project_scoped = any(
                    label.casefold().startswith(("project ", "opportunity "))
                    for label, _ in plan.entities
                )
                contact_entities = [
                    terms for label, terms in plan.entities
                    if label.casefold().startswith(("contact ", "client "))
                ]
                for project_id in allowed_project_ids:
                    if not allowed_entity(project_id):
                        continue
                    response = communication.list_contacts(project_id=project_id, limit=100)
                    contacts = [
                        contact for contact in response.contacts
                        if getattr(contact, "project_id", None) == project_id
                        and (not contact_entities or any(
                            entity_matches_text(terms, str(getattr(contact, "name", "")))
                            for terms in contact_entities
                        ))
                    ]
                    contact_count += (
                        len(contacts) if contact_entities
                        else int(getattr(response, "total", len(contacts)))
                    )
                    if not contacts:
                        if not project_scoped:
                            continue
                    row = self._record(
                        project_id, title_by_id.get(project_id) or "Project contact",
                        "contact", "available", None,
                    )
                    # Names and contact lifecycle flags are returned only after
                    # the business service authorizes the current user for the
                    # associated opportunity. Email, handles and phone details
                    # remain out of assistant responses.
                    row["contact_names"] = [
                        {
                            "name": str(contact.name)[:160],
                            "verified": bool(contact.is_verified),
                            "opted_out": bool(contact.opted_out),
                        }
                        for contact in contacts[:10]
                    ]
                    row["summary"] = "; ".join(
                        item["name"]
                        + (" (verified)" if item["verified"] else " (not verified)")
                        + (" (opted out)" if item["opted_out"] else "")
                        for item in row["contact_names"]
                    )[:500] or "No project contact is recorded."
                    records.append(row)
                business_total_count = contact_count
            elif intent == "teams":
                if self._context.role == "viewer":
                    return ApplicationDataResult(
                        intent=intent, available=False,
                        limitation="Employee availability is not available for your read-only role.",
                    )
                team_provider = getattr(self._assignment_service, "team_provider", None)
                if team_provider is None:
                    return ApplicationDataResult(
                        intent=intent, available=False,
                        limitation="Employee availability is temporarily unavailable.",
                    )
                members = team_provider.list_members()
                employee_entities = [
                    terms for label, terms in plan.entities
                    if label.casefold().startswith(("employee ", "team member "))
                ]
                availability_filter = None
                if re.search(r"\b(available|free|capacity)\b", normalized):
                    availability_filter = "available"
                elif re.search(r"\b(unavailable|busy|at capacity)\b", normalized):
                    availability_filter = "unavailable"
                member_rows = list(members or [])
                for member in member_rows:
                    member_id = str(getattr(member, "id", ""))
                    member_name = str(getattr(member, "name", ""))
                    if not member_id or not member_name:
                        continue
                    if source_ids and member_id not in source_ids:
                        continue
                    if employee_entities and not any(
                        entity_matches_text(terms, member_name) for terms in employee_entities
                    ):
                        continue
                    available_value = getattr(member, "is_available_for_auto_assignment", None)
                    available = available_value is True
                    if availability_filter == "available" and not available:
                        continue
                    if availability_filter == "unavailable" and available:
                        continue
                    availability = getattr(member, "availability", None)
                    availability = getattr(availability, "value", availability) or "unknown"
                    raw_workload = getattr(member, "current_workload", None)
                    raw_capacity = getattr(member, "max_workload", None)
                    workload = raw_workload if type(raw_workload) is int and raw_workload >= 0 else None
                    capacity = raw_capacity if type(raw_capacity) is int and raw_capacity >= 0 else None
                    workload_summary = (
                        f"Current workload: {workload} of {capacity} assignments"
                        if workload is not None and capacity is not None
                        else "Current workload or capacity is not recorded"
                    )
                    availability_summary = (
                        "available for assignment" if available
                        else "availability or capacity is not verified"
                        if available_value is None
                        else "not currently available for assignment"
                    )
                    row = self._record(
                        member_id, member_name, "employee",
                        str(availability), None,
                        summary=f"{workload_summary}; {availability_summary}",
                    )
                    row["employee_name"] = member_name[:160]
                    row["availability"] = str(availability)[:40]
                    row["current_workload"] = workload
                    row["max_workload"] = capacity
                    row["is_available_for_auto_assignment"] = available
                    records.append(row)
                if re.search(r"\b(lowest|least|smallest)\b", normalized) and re.search(
                    r"\b(workload|assignments?|capacity)\b", normalized
                ):
                    records.sort(key=lambda row: (
                        row.get("current_workload") is None,
                        row.get("current_workload") if row.get("current_workload") is not None else 0,
                        row.get("employee_name", "").casefold(),
                    ))
                elif re.search(r"\b(highest|most|largest)\b", normalized) and re.search(
                    r"\b(workload|assignments?|capacity)\b", normalized
                ):
                    records.sort(key=lambda row: (-row.get("current_workload", 0), row.get("employee_name", "").casefold()))
                business_total_count = len(records)
                if not records:
                    if not member_rows:
                        summary_text = "No team members are currently listed for this organization."
                    elif employee_entities:
                        summary_text = "I couldn't find an employee matching that name in the team information available to you."
                    elif availability_filter == "available":
                        availability_known = all(
                            getattr(member, "is_available_for_auto_assignment", None) is not None
                            for member in member_rows
                        )
                        summary_text = (
                            "No employees currently meet the availability and capacity requirements."
                            if availability_known
                            else "Employee availability or capacity is not fully recorded, so I can't confirm who is eligible."
                        )
                    elif re.search(r"\b(workload|assignments?|capacity)\b", normalized):
                        summary_text = "Employee records are available, but workload data is not recorded well enough to rank them."
            elif intent == "notifications":
                if self._notification_repository is None:
                    return ApplicationDataResult(
                        intent=intent, available=False,
                        limitation="Your notifications are temporarily unavailable.",
                    )
                unread_only = bool(re.search(r"\b(unread|not read)\b", normalized))
                notifications = self._notification_repository.list_for_current_user(
                    limit=min(100, max(1, plan.result_limit)), unread_only=unread_only,
                )
                if source_ids:
                    notifications = [
                        row for row in notifications
                        if str(row.get("id") or row.get("event_id") or "") in source_ids
                    ]
                business_total_count = (
                    len(notifications) if source_ids else self._notification_repository.total_count(
                        unread_only=unread_only
                    )
                )
                for event in notifications:
                    event_id = str(event.get("id") or event.get("event_id") or "")
                    if not event_id:
                        continue
                    read_at = event.get("read_at")
                    title = str(event.get("title") or event.get("category") or "Notification")[:160]
                    message = str(event.get("message") or "")[:300]
                    row = self._record(
                        event_id, title, "notification",
                        "read" if read_at else "unread", None, summary=message,
                    )
                    row["notification_title"] = title
                    row["notification_message"] = message
                    row["created_at"] = str(event.get("created_at") or "")
                    records.append(row)
            elif intent == "analytics":
                assignments = self._assignment_service.list_assignments(limit=100, current_only=True)
                deals = self._runtime.service("deal").list_deals(limit=100)
                follow_ups = self._runtime.service("follow_up").list_follow_ups(limit=100)
                visible_deals = [item for item in deals.deals if str(item.project_id) in allowed_project_ids and allowed_entity(str(item.project_id))]
                visible_follow_ups = [item for item in follow_ups.follow_ups if str(item.project_id) in allowed_project_ids and allowed_entity(str(item.project_id))]
                visible_assignments = [
                    item for item in assignments.assignments
                    if str(item.project_id) in allowed_project_ids and allowed_entity(str(item.project_id))
                ]
                status_counts = {status: 0 for status in ("approved", "pending", "rejected")}
                for association in associations.values():
                    bucket = _qualification_bucket(association.get("qualifying_status"))
                    if bucket in status_counts:
                        status_counts[bucket] += 1
                active_deal_count = sum(
                    1 for item in visible_deals
                    if str(getattr(item.status, "value", item.status)).casefold()
                    not in {"won", "lost", "closed", "cancelled", "canceled"}
                )
                pending_private_intakes = None
                if self._context.role != "viewer":
                    list_intakes = getattr(self._repository, "list_manual_intakes", None)
                    if callable(list_intakes):
                        try:
                            pending_private_intakes = len(list_intakes(limit=100))
                        except Exception:
                            pending_private_intakes = None
                summary_parts = [
                    f"Organization opportunities: {len(associations)}",
                    f"Qualification approved: {status_counts['approved']}",
                    f"Qualification pending: {status_counts['pending']}",
                    f"Qualification rejected: {status_counts['rejected']}",
                    f"Current assignments: {len(visible_assignments)}",
                    f"Active deals: {active_deal_count}",
                    f"Follow-ups: {len(visible_follow_ups)}",
                ]
                if pending_private_intakes is not None:
                    summary_parts.append(f"Private intake awaiting review: {pending_private_intakes}")
                summary = ". ".join(summary_parts) + "."
                summary_text = summary
                business_total_count = len(associations)
            elif intent in {"deals", "proposals"}:
                deal_response = self._runtime.service("deal").list_deals(limit=100)
                visible_deals = [
                    item for item in deal_response.deals
                    if str(item.project_id) in allowed_project_ids and allowed_entity(str(item.project_id))
                ]
                if intent == "deals":
                    records.extend(self._record(
                        str(item.project_id), str(item.title)[:200], "deal",
                        getattr(item.status, "value", item.status),
                        getattr(item.stage, "value", item.stage),
                    ) for item in visible_deals)
                else:
                    proposal_service = self._runtime.service("proposal")
                    for deal in visible_deals[:20]:
                        response = proposal_service.list_proposals(str(deal.id))
                        records.extend(self._record(
                            str(deal.project_id), "Proposal", "proposal",
                            getattr(item.status, "value", item.status), None,
                        ) for item in response.proposals)
        except Exception as exc:
            logger.warning("assistant_retrieval_failed stage=business_records intent=%s error_type=%s",
                           intent, type(exc).__name__)
            return ApplicationDataResult(
                intent=intent, available=False,
                limitation=(
                    "Employee workload and availability could not be retrieved right now. Please try again shortly."
                    if intent == "teams"
                    else "Authorized business-operation data is temporarily unavailable."
                ),
            )
        # A source association is an authorization boundary and may be repeated
        # when several events concern the same opportunity. Keep only the newest
        # five bounded references; no bodies, contact data or pricing is exposed.
        unique = {}
        for row in records:
            if intent in {"notifications", "teams"} or row["id"] in associations:
                unique[row["id"]] = row
        total_count = locals().get("business_total_count")
        if total_count is None:
            total_count = len(unique)
        return ApplicationDataResult(
            intent=intent, records=list(unique.values())[:plan.result_limit],
            total_count=total_count, summary_text=locals().get("summary_text"),
        )

    def _record(self, association_id, title, kind, status, stage, *, summary=""):
        return {
            "id": association_id,
            "organization_id": self._context.organization_id,
            "title": title[:200],
            "category": kind,
            "record_type": kind,
            "status": str(status or "unknown")[:40],
            "stage": str(stage)[:40] if stage is not None else None,
            "summary": str(summary)[:500],
            "required_technologies": [],
            "qualifying_status": "not_applicable",
        }


def _is_public_truelancer_listing(value: object) -> bool:
    """Classify only canonical HTTPS Truelancer listings as public metadata.

    The Gemini adapter still applies its separate server allow-list and
    per-message consent. This classification does not make company status,
    private client details, or other records externally eligible.
    """
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = urlsplit(value)
        return bool(
            parsed.scheme == "https"
            and parsed.hostname in {"truelancer.com", "www.truelancer.com"}
            and parsed.username is None
            and parsed.password is None
            and parsed.port in {None, 443}
        )
    except ValueError:
        return False
