"""Post-persistence, evidence-based filters for discovered public listings."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from .discovery_config import configured_max_discovery_pages


def _value(project: Any, key: str) -> Any:
    return project.get(key) if isinstance(project, dict) else getattr(project, key, None)


def observed_budget_amount(value: Any) -> float | None:
    """Return one explicit amount only; ranges and unknown formats stay unknown."""
    if value in (None, "") or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    amounts = re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w.])", str(value))
    if len(amounts) != 1:
        return None
    try:
        parsed = float(amounts[0].replace(",", ""))
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def listing_is_closed_or_expired(project: Any, *, today: date | None = None) -> bool:
    """Recognize explicit closed states/deadlines without treating unknown as expired."""
    availability = str(_value(project, "availability") or "").strip().casefold()
    if availability in {"closed", "expired", "cancelled", "canceled", "awarded", "filled", "complete", "completed"}:
        return True
    deadline = _value(project, "deadline")
    if isinstance(deadline, datetime):
        return deadline.date() < (today or date.today())
    if isinstance(deadline, date):
        return deadline < (today or date.today())
    if not isinstance(deadline, str) or not deadline.strip():
        return False
    raw = deadline.strip()
    parsed = None
    try:
        parsed = date.fromisoformat(raw[:10])
    except ValueError:
        for pattern in ("%d %b %Y", "%b %d, %Y", "%d/%m/%Y", "%m/%d/%Y"):
            try:
                parsed = datetime.strptime(raw, pattern).date()
                break
            except ValueError:
                continue
    return bool(parsed is not None and parsed < (today or date.today()))


def matches_discovery_filters(
    project: Any,
    *,
    project_category: str | None = None,
    technology: str | None = None,
    minimum_budget: float | None = None,
    minimum_budget_inclusive: bool = True,
    maximum_budget: float | None = None,
    maximum_budget_inclusive: bool = True,
    budget_currency: str | None = None,
) -> bool:
    """Filter the display/result set without suppressing private persistence."""
    if project_category:
        category_text = " ".join(str(_value(project, key) or "") for key in (
            "title", "description", "category", "project_type",
        )).casefold()
        category_patterns = {
            "website": (r"\bwebsites?\b", r"\bwebsite development\b", r"\bweb design\b"),
            "web_application": (r"\bweb applications?\b", r"\bweb apps?\b", r"\bweb platform\b"),
            "mobile_application": (r"\bmobile applications?\b", r"\bmobile apps?\b", r"\bandroid\b", r"\bios app\b"),
            "software": (r"\bsoftware development\b", r"\bcustom software\b", r"\bbusiness system\b", r"\bsoftware engineer\b"),
            "saas": (r"\bsaas\b", r"\bsubscription platform\b", r"\bsoftware as a service\b"),
            "ai_ml": (r"\bai\b", r"\bmachine learning\b", r"\bml\b", r"\bchatbots?\b", r"\bai agents?\b"),
            "automation": (r"\bautomation\b", r"\bautomate\w*\b", r"\bworkflow automation\b", r"\bbusiness process automation\b"),
            "api_integration": (r"\bapis?\b", r"\bintegrat(?:e|ion|ing)\b", r"\bsystem integration\b"),
            "ui_ux": (r"\bui\s*/?\s*ux\b", r"\buser experience\b", r"\buser interface\b"),
        }
        patterns = category_patterns.get(project_category)
        if patterns is None or not any(re.search(pattern, category_text) for pattern in patterns):
            return False
    if technology:
        technologies = _value(project, "technologies") or _value(project, "required_technologies") or []
        if isinstance(technologies, str):
            technologies = [part.strip() for part in re.split(r"[,;/]", technologies) if part.strip()]
        searchable = " ".join((
            str(_value(project, "title") or ""),
            str(_value(project, "description") or ""),
            str(_value(project, "category") or ""),
            " ".join(str(item) for item in technologies if isinstance(item, str))
            if isinstance(technologies, (tuple, list)) else "",
        )).casefold()
        if technology.casefold() not in searchable:
            return False
    if minimum_budget is not None or maximum_budget is not None:
        amount = observed_budget_amount(_value(project, "budget"))
        currency = str(_value(project, "currency") or "").casefold()
        if amount is None or not budget_currency or currency != budget_currency.casefold():
            return False
        if minimum_budget is not None and (
            amount < minimum_budget if minimum_budget_inclusive else amount <= minimum_budget
        ):
            return False
        if maximum_budget is not None and (
            amount > maximum_budget if maximum_budget_inclusive else amount >= maximum_budget
        ):
            return False
    return True
