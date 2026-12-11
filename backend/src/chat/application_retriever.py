"""Allow-listed assistant retrieval for synthetic demo and durable records.

The demo retriever reads synthetic organization records. The Supabase retriever
uses the verified context, persistent organization associations and the
assignment service. Neither exposes URLs, client/contact details, budgets or
free-text descriptions to the generation provider.
"""

from __future__ import annotations

import re
from typing import Callable, Iterable
from urllib.parse import urlsplit

from .service import ApplicationDataResult
from ..business_ops.context import TrustedBusinessContext
from .local_intelligence import (
    application_search_query,
    classify_application_intent,
    score_text,
)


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

    def retrieve(self, context: TrustedBusinessContext, query: str) -> ApplicationDataResult:
        if context != self._context:
            raise PermissionError("Assistant tool context does not match verified membership.")
        if not isinstance(query, str) or not query.strip():
            return ApplicationDataResult()

        normalized = " ".join(query.casefold().split())
        intent = classify_application_intent(normalized)
        if intent and intent != "opportunities":
            return ApplicationDataResult(
                intent="unsupported_application_data",
                available=False,
                limitation="This assistant environment does not yet provide authorized retrieval for assignments or business-operation records.",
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

        search_query = application_search_query(normalized)
        pending_only = bool(re.search(r"\b(awaiting|pending|unqualified)\b", normalized))
        qualified_only = bool(re.search(r"\bqualified\b", normalized)) and not pending_only
        disqualified_only = bool(re.search(r"\bdisqualified\b", normalized))
        recent = bool(re.search(r"\b(recent|recently|latest|newest|added today)\b", normalized))

        records = list(self._records_for_organization(context.organization_id))
        safe_rows = []
        for row in records:
            if row.get("organization_id") != context.organization_id:
                raise RuntimeError("Opportunity repository returned a different organization.")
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

            searchable = " ".join([
                str(row.get("title") or ""),
                str(row.get("category") or ""),
                str(row.get("project_type") or ""),
                str(row.get("source_name") or ""),
                " ".join(str(value) for value in row.get("required_technologies", []) if isinstance(value, str)),
            ]).casefold()
            match = score_text(search_query, searchable) if search_query else None
            if match and (match.score < 0.25 or match.coverage < 0.2):
                continue
            identifier = row.get("id")
            title = row.get("title")
            if not isinstance(identifier, str) or not identifier.strip() or not isinstance(title, str) or not title.strip():
                continue
            technologies = row.get("required_technologies", [])
            safe_rows.append({
                "id": identifier,
                "organization_id": context.organization_id,
                "title": title,
                "category": row.get("category") or "",
                "required_technologies": technologies if isinstance(technologies, list) else [],
                "qualifying_status": status,
                "created_at": str(row.get("created_at") or ""),
            })

        if recent:
            safe_rows.sort(key=lambda row: row["created_at"], reverse=True)
        return ApplicationDataResult(intent="opportunity_search", records=safe_rows[:5])


class SupabaseOpportunityAssistantRetriever:
    """Retrieve a small, authorized opportunity projection from durable storage.

    The repository is already bound to the verified organization. Employee and
    manager results are further narrowed through the assignment service; no
    client identities, contact data, budgets, free-text descriptions, or URLs
    are sent to the model.
    """

    def __init__(self, *, context: TrustedBusinessContext, repository, assignment_service, runtime=None):
        self._context = context
        self._repository = repository
        self._assignment_service = assignment_service
        self._runtime = runtime

    def retrieve(self, context: TrustedBusinessContext, query: str) -> ApplicationDataResult:
        if context != self._context:
            raise PermissionError("Assistant retrieval context does not match verified membership.")
        normalized = " ".join(str(query or "").casefold().split())
        if not normalized:
            return ApplicationDataResult()
        intent = classify_application_intent(normalized)
        if intent in {"contacts", "notifications", "teams"}:
            return ApplicationDataResult(
                intent="unsupported_application_data", available=False,
                limitation="That information is not currently available through the assistant's authorized retrieval tools.",
            )
        if intent is None:
            return ApplicationDataResult()

        associations = self._repository.list_associations()
        if context.role in {"employee", "team_manager"}:
            scoped = self._assignment_service.list_assignments(limit=1000)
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

        association_by_id = {str(row.get("id")): row for row in associations}
        if intent != "opportunities":
            return self._retrieve_business_records(intent, normalized, association_by_id)

        canonical_ids = [str(row.get("canonical_project_id")) for row in associations if row.get("canonical_project_id")]
        canonical_rows = self._repository.get_canonical_projects(canonical_ids)
        canonical_by_id = {str(row.get("id")): row for row in canonical_rows}
        search_query = application_search_query(normalized)
        pending_only = bool(re.search(r"\b(awaiting|pending|unqualified)\b", normalized))
        qualified_only = bool(re.search(r"\bqualified\b", normalized)) and not pending_only
        result = []
        for association in associations:
            if str(association.get("organization_id")) != context.organization_id:
                raise RuntimeError("Opportunity repository returned a different organization.")
            canonical = canonical_by_id.get(str(association.get("canonical_project_id")))
            if canonical is None:
                continue
            status = str(association.get("qualifying_status") or "pending_review").casefold()
            qualified = status in {"qualified", "approved"}
            if pending_only and qualified:
                continue
            if qualified_only and not qualified:
                continue
            technologies = canonical.get("required_technologies") or []
            original_url = canonical.get("original_url")
            externally_eligible_public_listing = _is_public_truelancer_listing(original_url)
            searchable = " ".join([
                str(canonical.get("title") or ""), str(canonical.get("category") or ""),
                str(canonical.get("project_type") or ""),
                " ".join(str(value) for value in technologies if isinstance(value, str)),
            ]).casefold()
            match = score_text(search_query, searchable) if search_query else None
            if match and (match.score < 0.25 or match.coverage < 0.2):
                continue
            result.append({
                "id": str(association["id"]),
                "organization_id": context.organization_id,
                "title": str(canonical.get("title") or "")[:200],
                "category": str(canonical.get("category") or "")[:80],
                "required_technologies": [str(value)[:60] for value in technologies[:20] if isinstance(value, str)],
                "qualifying_status": status,
                "created_at": str(association.get("created_at") or ""),
                **({"external_data_class": "public_opportunity_metadata"}
                   if externally_eligible_public_listing else {}),
            })
        result.sort(key=lambda row: row["created_at"], reverse=True)
        return ApplicationDataResult(intent="opportunity_search", records=result[:5])

    def _retrieve_business_records(self, intent, normalized, associations):
        if self._runtime is None:
            return ApplicationDataResult(intent=intent, available=False,
                limitation="Business-operation retrieval is unavailable in this runtime.")
        allowed_project_ids = set(associations)
        records = []
        try:
            if intent == "assignments":
                response = self._assignment_service.list_assignments(limit=100, current_only=True)
                for item in response.assignments:
                    project_id = str(item.project_id)
                    if project_id not in allowed_project_ids:
                        continue
                    records.append(self._record(
                        project_id, "Opportunity assignment", "assignment",
                        getattr(item.status, "value", item.status), None,
                    ))
            elif intent == "follow_ups":
                response = self._runtime.service("follow_up").list_follow_ups(limit=100)
                for item in response.follow_ups:
                    project_id = str(item.project_id)
                    if project_id not in allowed_project_ids:
                        continue
                    records.append(self._record(
                        project_id, "Follow-up", "follow_up",
                        getattr(item.status, "value", item.status), None,
                    ))
            elif intent == "communications":
                response = self._runtime.service("communication").list_conversations(limit=100)
                for item in response.conversations:
                    project_id = str(item.project_id)
                    if project_id not in allowed_project_ids:
                        continue
                    records.append(self._record(
                        project_id, "Outreach conversation", "conversation",
                        getattr(item.status, "value", item.status), None,
                    ))
            elif intent == "analytics":
                assignments = self._assignment_service.list_assignments(limit=100, current_only=True)
                deals = self._runtime.service("deal").list_deals(limit=100)
                follow_ups = self._runtime.service("follow_up").list_follow_ups(limit=100)
                visible_deals = [item for item in deals.deals if str(item.project_id) in allowed_project_ids]
                visible_follow_ups = [item for item in follow_ups.follow_ups if str(item.project_id) in allowed_project_ids]
                visible_assignments = [
                    item for item in assignments.assignments
                    if str(item.project_id) in allowed_project_ids
                ]
                summary = (
                    f"Linked opportunities: {len(associations)}. Current assignments: {len(visible_assignments)}. "
                    f"Deals: {len(visible_deals)}. Follow-ups: {len(visible_follow_ups)}."
                )
                if associations:
                    records.append(self._record(
                        next(iter(associations)), "Authorized dashboard summary", "analytics",
                        "available", None, summary=summary,
                    ))
            elif intent in {"deals", "proposals"}:
                deal_response = self._runtime.service("deal").list_deals(limit=100)
                visible_deals = [
                    item for item in deal_response.deals
                    if str(item.project_id) in allowed_project_ids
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
        except Exception:
            return ApplicationDataResult(
                intent=intent, available=False,
                limitation="Authorized business-operation data is temporarily unavailable.",
            )
        # A source association is an authorization boundary and may be repeated
        # when several events concern the same opportunity. Keep only the newest
        # five bounded references; no bodies, contact data or pricing is exposed.
        unique = {}
        for row in records:
            if row["id"] in associations:
                unique[row["id"]] = row
        return ApplicationDataResult(intent=intent, records=list(unique.values())[:5])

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
