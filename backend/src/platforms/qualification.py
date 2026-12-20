"""Evidence-aware, tenant-scoped commercial opportunity qualification.

Classifier confidence is intentionally not an input to the commercial score.
The evaluator returns pending review whenever eligibility or any weighted
criterion lacks sufficient evidence. Production qualification additionally
requires an enabled, versioned organization configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping
from urllib.parse import urlsplit


APPROVED_WEIGHTS = {
    "service_fit": 25,
    "technology_fit": 15,
    "commercial_potential": 20,
    "client_quality": 15,
    "market_potential": 10,
    "engagement_potential": 10,
    "feasibility": 5,
}
CRITERIA = tuple(APPROVED_WEIGHTS)
TARGET_SERVICE_TERMS = {
    "web_development": (
        "website", "websites", "web site", "web app", "web apps", "web application", "web applications", "web portal",
        "e-commerce site", "web development", "web platform",
    ),
    "mobile_applications": (
        "mobile app", "mobile apps", "mobile application", "mobile applications", "ios app", "android app",
        "react native", "flutter app",
    ),
    "custom_software": (
        "custom software", "software development", "business system",
        "business software", "enterprise software", "internal tool",
        "banking platform", "banking software", "inventory management system",
        "library management system", "financial management platform",
        "api development", "api integration", "system integration",
        "workflow automation", "business process automation", "process automation", "automation workflow", "workflow", "workflows",
        "software platform", "python software", "python application", "trading system", "automated trading system",
        "gameplay bot", "gameplay bots", "ai bot",
        "chatbot", "chatbots", "chat bot", "ai agent", "ai agents", "virtual assistant",
    ),
    "saas_development": (
        "saas", "subscription platform", "multi-tenant platform", "cloud software",
    ),
    "ai_ml": (
        "artificial intelligence", "machine learning", "ml model", "llm",
        "ai automation", "ai bot", "ai bots", "chatbot", "chatbots", "chat bot", "ai agent", "ai agents",
        "generative ai", "intelligent agent",
    ),
    "ui_ux": (
        "ui/ux", "user experience", "user interface", "interface design",
        "product design", "ux design", "ui design",
    ),
}
ACTION_PATTERNS = (
    r"\bbuild(?:s|ing)?\b", r"\bdevelop(?:s|ed|ment|er|ers|ing)?\b",
    r"\bcreat(?:e|es|ed|ing|ion)\b", r"\bimplement(?:s|ed|ing|ation)?\b",
    r"\bdesign(?:s|ed|ing)?\b", r"\bredesign(?:s|ed|ing)?\b",
    r"\bmigrat(?:e|es|ed|ing|ion)\b", r"\bintegrat(?:e|es|ed|ing|ion)\b",
    r"\bmaint(?:ain|ains|ained|aining|enance)\b", r"\bupgrad(?:e|es|ed|ing)\b",
    r"\blaunch(?:es|ed|ing)?\b", r"\bautomat(?:e|es|ed|ing|ion)\b",
    r"\bmoderniz(?:e|es|ed|ing|ation)\b", r"\bprogramm(?:er|ers|ing)?\b",
    r"\bcode(?:s|d|ing)?\b", r"\bengineer(?:s|ed|ing)?\b",
    r"\b(?:need|needs|needed|seeking|require|requires|requesting)\b",
)
ACTION_TERMS = ("build", "develop", "development", "developer", "create", "implement",
                "design", "redesign", "migrate", "integrate", "maintain", "upgrade",
                "launch", "automate", "automation", "modernize", "program", "code")
TECH_TERMS = {
    "react", "next.js", "vue", "angular", "typescript", "javascript", "python",
    "django", "fastapi", "node.js", "java", "swift", "kotlin", "flutter",
    "react native", "postgresql", "supabase", "machine learning", "llm",
}
PRIORITY_BANDS = ("high", "medium", "low")
TRUELANCER_LISTING_HOSTS = frozenset({"truelancer.com", "www.truelancer.com"})


class QualificationConfigurationError(ValueError):
    """Raised when an organization has not supplied a valid active rubric."""


@dataclass(frozen=True)
class CriterionResult:
    score: int | None
    reason: str
    evidence: tuple[str, ...] = ()
    provenance: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        result = {"score": self.score, "reason": self.reason, "evidence": list(self.evidence)}
        if self.provenance:
            result["provenance"] = dict(self.provenance)
        return result


def validate_qualification_config(config: dict[str, Any] | None) -> dict[str, Any]:
    """Validate explicit organization configuration; never activate defaults."""
    if not isinstance(config, dict) or config.get("enabled") is not True:
        raise QualificationConfigurationError("Qualification is not enabled for this organization.")
    if type(config.get("version")) is not int or config["version"] < 1:
        raise QualificationConfigurationError("A positive persisted configuration version is required.")
    weights = config.get("commercial_scoring_weights")
    if not isinstance(weights, dict) or set(weights) != set(CRITERIA):
        raise QualificationConfigurationError("A complete commercial scoring weight configuration is required.")
    if any(type(weights[name]) not in (int, float) or weights[name] < 0 for name in CRITERIA):
        raise QualificationConfigurationError("Scoring weights must be non-negative numbers.")
    if sum(weights.values()) != 100 or any(weights[name] != APPROVED_WEIGHTS[name] for name in CRITERIA):
        raise QualificationConfigurationError("Weights must match the approved 100-point model.")
    rules = config.get("mandatory_eligibility_rules")
    if not isinstance(rules, dict):
        raise QualificationConfigurationError("Mandatory eligibility rules are unavailable.")
    required_rules = {
        "allowed_services",
        "priority_bands",
        "minimum_qualification_score",
        "minimum_description_chars",
        "reject_expired",
    }
    # Missing fields are reported by the field-specific validation below.
    if set(rules) - required_rules:
        raise QualificationConfigurationError("Mandatory eligibility rules must match the supported configuration contract.")
    allowed = rules.get("allowed_services")
    if not isinstance(allowed, list) or not allowed or any(item not in TARGET_SERVICE_TERMS for item in allowed):
        raise QualificationConfigurationError("An explicit supported-services list is required.")
    bands = rules.get("priority_bands")
    if not isinstance(bands, dict) or set(bands) != set(PRIORITY_BANDS):
        raise QualificationConfigurationError("Priority bands must be configured explicitly.")
    if any(type(bands[key]) is not int or not 0 <= bands[key] <= 100 for key in PRIORITY_BANDS):
        raise QualificationConfigurationError("Priority band cutoffs must be integers from 0 to 100.")
    if not (bands["high"] > bands["medium"] > bands["low"]):
        raise QualificationConfigurationError("Priority band cutoffs must descend from high to low.")
    minimum = rules.get("minimum_qualification_score")
    if type(minimum) is not int or not 0 <= minimum <= 100:
        raise QualificationConfigurationError("An explicit minimum qualification score is required.")
    min_description = rules.get("minimum_description_chars")
    if type(min_description) is not int or min_description < 20:
        raise QualificationConfigurationError("A minimum description length must be configured.")
    if type(rules.get("reject_expired")) is not bool:
        raise QualificationConfigurationError("Expired-project handling must be configured explicitly.")
    if rules["reject_expired"] is not True:
        raise QualificationConfigurationError("Expired projects must remain ineligible.")
    return config


def _contains(text: str, terms: tuple[str, ...] | set[str]) -> list[str]:
    normalized = text.casefold()
    return [term for term in terms if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", normalized)]


def _action_evidence(text: str) -> list[str]:
    normalized = text.casefold()
    found = []
    for pattern in ACTION_PATTERNS:
        found.extend(match.group(0) for match in re.finditer(pattern, normalized))
    return list(dict.fromkeys(found))


def _deadline_state(value: Any, *, today: date) -> str:
    """Return future, expired, invalid, or missing without truncating bad dates."""
    if value in (None, ""):
        return "missing"
    try:
        if isinstance(value, datetime):
            deadline = value.date()
        elif isinstance(value, date):
            deadline = value
        else:
            raw = str(value).strip()
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                deadline = parsed.astimezone(timezone.utc).date() if parsed.tzinfo else parsed.date()
            except ValueError:
                deadline = date.fromisoformat(raw)
        return "expired" if deadline < today else "future"
    except (TypeError, ValueError, OverflowError):
        return "invalid"


def _verified_criterion(project: Mapping[str, Any], criterion: str) -> CriterionResult:
    """Read only explicitly verified, provenance-bearing structured evidence."""
    evidence_map = project.get("verified_qualification_evidence")
    item = evidence_map.get(criterion) if isinstance(evidence_map, dict) else None
    if not isinstance(item, dict) or item.get("verified") is not True:
        return CriterionResult(None, "No verified evidence is available for this criterion.")
    score = item.get("score")
    source_type = item.get("source_type")
    source_reference = item.get("source_reference")
    evidence = item.get("evidence")
    if (type(score) is not int or not 0 <= score <= 100
            or not isinstance(source_type, str) or not source_type.strip()
            or not isinstance(source_reference, str) or not source_reference.strip()
            or not isinstance(evidence, list) or not evidence
            or any(not isinstance(value, str) or not value.strip() for value in evidence)):
        return CriterionResult(None, "Verified evidence metadata is incomplete or invalid.")
    return CriterionResult(score, str(item.get("reason") or "Verified evidence was supplied."),
                           tuple(evidence[:8]),
                           {"kind": "verified_source", "source_type": source_type,
                            "source_reference": source_reference})


def _manual_criterion(value: Any, *, reviewer_id: str) -> CriterionResult:
    """Validate reviewer evidence again at the domain boundary."""
    if not isinstance(value, dict):
        raise ValueError("Manual criterion evidence must be an object.")
    score = value.get("score")
    reason = value.get("rationale")
    source_type = value.get("source_type")
    source_reference = value.get("source_reference")
    if type(score) is not int or not 0 <= score <= 100:
        raise ValueError("Manual criterion scores must be integers from 0 to 100.")
    if not isinstance(reason, str) or not 20 <= len(reason.strip()) <= 1000:
        raise ValueError("Manual evidence requires a documented rationale.")
    if not isinstance(source_type, str) or not source_type.strip() or not isinstance(source_reference, str) or not source_reference.strip():
        raise ValueError("Manual evidence requires a source type and reference.")
    return CriterionResult(score, reason.strip(), (source_reference.strip(),),
                           {"kind": "admin_review", "reviewer_id": reviewer_id,
                            "source_type": source_type, "source_reference": source_reference.strip()})


def _budget_evidence(project: dict[str, Any]) -> tuple[int | None, str]:
    raw = project.get("budget")
    currency = project.get("currency")
    if raw in (None, "") or not currency:
        return None, "Budget amount or currency is not provided."
    facts = _budget_facts(project)
    if facts["status"] in {"unparsed", "currency_unavailable"}:
        return None, "Budget is present but could not be interpreted safely."
    amounts = facts.get("amount")
    values = amounts if isinstance(amounts, list) else [amounts]
    if facts["status"] == "non_positive" or not values:
        return 0, "The stated budget is not a positive amount."
    return None, f"A stated {str(currency).upper()} budget exists, but amount alone cannot establish commercial potential."


def _budget_facts(project: Mapping[str, Any]) -> dict[str, Any]:
    """Extract explicit listing amounts without assigning a score or currency conversion."""
    raw = project.get("budget")
    currency = project.get("currency")
    if raw in (None, ""):
        return {"status": "missing", "amount": None, "currency": None}
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency.strip()):
        return {"status": "currency_unavailable", "amount": None, "currency": None}

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            parsed = Decimal(str(raw))
        except InvalidOperation:
            parsed = Decimal("NaN")
        if not parsed.is_finite():
            return {"status": "unparsed", "amount": None, "currency": currency.upper()}
        amounts = [parsed]
    elif isinstance(raw, str) and len(raw) <= 256:
        text = str(raw)
        token_pattern = re.compile(
            r"(?<![A-Za-z0-9.])(?P<sign>[+-]?)(?P<number>(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?)"
            r"\s*(?P<scale>[kKmMbB]?)(?![A-Za-z])"
        )
        matches = list(token_pattern.finditer(text))
        if not matches:
            return {"status": "unparsed", "amount": None, "currency": currency.upper()}
        amounts = []
        for index, match in enumerate(matches[:2]):
            try:
                amount = Decimal(match.group("number").replace(",", ""))
            except InvalidOperation:
                return {"status": "unparsed", "amount": None, "currency": currency.upper()}
            scale = match.group("scale").casefold()
            if not scale and index == 0 and len(matches) > 1:
                separator = text[match.end():matches[1].start()]
                next_scale = matches[1].group("scale").casefold()
                if next_scale and re.fullmatch(r"\s*(?:-|–|—|to)\s*", separator, re.IGNORECASE):
                    scale = next_scale
            amount *= {"": Decimal(1), "k": Decimal(1_000), "m": Decimal(1_000_000), "b": Decimal(1_000_000_000)}[scale]
            if match.group("sign") == "-":
                amount *= -1
            if not amount.is_finite():
                return {"status": "unparsed", "amount": None, "currency": currency.upper()}
            amounts.append(amount)
    else:
        return {"status": "unparsed", "amount": None, "currency": currency.upper()}

    if not amounts:
        return {"status": "unparsed", "amount": None, "currency": currency.upper()}
    if any(not value.is_finite() for value in amounts):
        return {"status": "unparsed", "amount": None, "currency": currency.upper()}
    normalized = [int(value) if value == value.to_integral_value() else float(value) for value in amounts]
    if any(value <= 0 for value in amounts):
        return {"status": "non_positive", "amount": normalized, "currency": currency.upper()}
    normalized_values = normalized
    return {
        "status": "available",
        "amount": normalized_values[0] if len(normalized_values) == 1 else normalized_values,
        "currency": currency.upper(),
    }


def summarize_commercial_score(
    criterion_scores: dict[str, int | float | None],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Aggregate complete, bounded criterion evidence under an active rubric.

    Tests may exercise this with synthetic evidence. The evaluator never fills
    unknown business evidence with a positive or zero score.
    """
    validated = validate_qualification_config(config)
    if not isinstance(criterion_scores, dict) or set(criterion_scores) != set(CRITERIA):
        raise ValueError("A score for each configured commercial criterion is required.")
    if any(
        type(criterion_scores[name]) not in (int, float)
        or not 0 <= criterion_scores[name] <= 100
        for name in CRITERIA
    ):
        raise ValueError("Commercial criterion scores must be known values from 0 to 100.")
    score = round(sum(
        criterion_scores[name] * validated["commercial_scoring_weights"][name]
        for name in CRITERIA
    ) / 100, 2)
    bands = validated["mandatory_eligibility_rules"]["priority_bands"]
    priority = (
        "high" if score >= bands["high"]
        else "medium" if score >= bands["medium"]
        else "low" if score >= bands["low"]
        else "poor"
    )
    return {
        "score": score,
        "priority": priority,
        "status": "approved" if score >= validated["mandatory_eligibility_rules"]["minimum_qualification_score"] else "rejected",
    }


def evaluate_opportunity(
    project: dict[str, Any],
    config: dict[str, Any] | None,
    *,
    evidence_completion: Mapping[str, Any] | None = None,
    reviewer_id: str | None = None,
    semantic_assessment: Mapping[str, Any] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Evaluate hard eligibility before evidence-based commercial scoring.

    Automatic evidence is deliberately conservative. Listing text may support
    service fit, but technology terms do not prove company capability. Other
    criteria require explicitly verified source evidence or documented Admin
    review supplied to this function.
    """
    try:
        validated = validate_qualification_config(config)
    except QualificationConfigurationError as exc:
        return {
            "eligibility": {"status": "pending", "reasons": [str(exc)], "matched_services": []},
            "qualification": {"status": "pending", "score": None, "priority": None,
                              "config_version": config.get("version") if isinstance(config, dict) else None,
                              "missing_evidence": list(CRITERIA), "recommendation": "review"},
            "criteria": {name: CriterionResult(None, "No active configured rubric.").as_dict() for name in CRITERIA},
        }

    title = str(project.get("title") or "").strip()
    description = str(project.get("description") or "").strip()
    original_url = str(project.get("original_url") or "")
    content = " ".join((title, description))
    normalized_content = content.casefold()
    rules = validated["mandatory_eligibility_rules"]
    reasons: list[str] = []
    eligibility = "eligible"
    hard_ineligible = False
    today = today or date.today()

    if not title or len(description) < rules["minimum_description_chars"]:
        eligibility = "pending"
        reasons.append("A title and sufficiently detailed project description are required for review.")
    try:
        parsed_url = urlsplit(original_url)
        listing_url_valid = (
            parsed_url.scheme == "https"
            and parsed_url.hostname in TRUELANCER_LISTING_HOSTS
            and parsed_url.path.startswith("/freelance-project/")
            and bool(parsed_url.path.removeprefix("/freelance-project/").strip("/"))
            and parsed_url.username is None and parsed_url.password is None
            and parsed_url.port in (None, 443) and not parsed_url.fragment
        )
    except ValueError:
        listing_url_valid = False
    if not listing_url_valid:
        eligibility = "pending"
        reasons.append("A canonical HTTPS Truelancer project listing URL is required.")

    availability = project.get("is_available", project.get("availability", project.get("listing_status")))
    unavailable_states = {"closed", "expired", "awarded", "cancelled", "canceled", "unavailable", "deleted"}
    active_states = {"open", "available", "active", "published"}
    if availability is False or (isinstance(availability, str) and availability.strip().casefold() in unavailable_states):
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The listing is marked closed, expired, awarded, cancelled or unavailable.")
    elif availability is not None and availability is not True and not (
        isinstance(availability, str) and availability.strip().casefold() in active_states
    ):
        eligibility = "pending"
        reasons.append("The listing availability could not be validated.")

    deadline_state = _deadline_state(project.get("deadline"), today=today)
    if deadline_state == "expired":
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The stated project deadline has passed.")
    elif deadline_state == "invalid":
        eligibility = "pending"
        reasons.append("The stated deadline could not be validated.")

    # Separate academic work, instructional jobs, sales/recruitment roles and
    # hardware-only work from commercial software deliverables. Broad words
    # such as "developer" or "automation" are not enough to approve a listing.
    academic_assistance = re.search(
        r"\b(?:thesis|dissertation)\s+(?:assistance|help|writing|editing|support)\b"
        r"|\b(?:assignment|homework|coursework)\s+(?:help|assistance|writing)\b"
        r"|\bessay writing\b|\bacademic writing\b|\bacademic assignment\b",
        normalized_content,
    )
    instructional_role = re.search(
        r"\b(?:trainer|tutor|instructor|teacher)\b"
        r"|\b(?:training|tutoring)\s+(?:sessions|classes|lessons)\b",
        normalized_content,
    )
    sales_role = re.search(
        r"\b(?:salesperson|sales person|sales representative|sales specialist|"
        r"lead generation specialist|business development representative)\b"
        r"|\b(?:generate leads|drive sales|cold calling|sales outreach)\b",
        normalized_content,
    )
    role_recruitment = re.search(
        r"\b(?:join our team|join the team|full[- ]time|part[- ]time|job opening|"
        r"project based role|project-based role|employment opportunity)\b",
        normalized_content,
    ) and re.search(r"\b(?:developer|engineer|programmer|specialist|analyst|designer|consultant)\b", normalized_content)
    nonsoftware_scope = re.search(
        r"\b(roof(?:ing)?|plumbing|mechanical design|semiconductor|integrated circuit|"
        r"ic model|pcb(?:s)?|printed circuit board|electrical wiring|civil engineering|"
        r"delta plc|allen[- ]bradley|\bplc\b|\bhmi\b|\bvmc\b|\bmcam\b|\bcnc\b)\b",
        normalized_content,
    )
    explicit_software_deliverable = bool(re.search(
        r"\b(software|application|app|website|web site|platform|api|chat ?bot|agent|automation|workflow|system|interface|product design)\b",
        normalized_content,
    ))
    if academic_assistance:
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The requested work is academic assistance rather than a commercial software deliverable.")
    elif instructional_role and not explicit_software_deliverable:
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The listing requests training or tutoring services rather than a software product.")
    elif sales_role:
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The requested work is sales or lead generation rather than software delivery.")
    elif role_recruitment:
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The listing is recruiting for a role rather than requesting a scoped software deliverable.")
    elif nonsoftware_scope and not explicit_software_deliverable:
        hard_ineligible = True
        eligibility = "ineligible"
        reasons.append("The requested deliverable is outside the configured software and design services.")

    possible_compliance_risk = re.search(
        r"\b(?:gameplay bots?|game bots?|botting|automated gameplay)\b", normalized_content
    )
    if possible_compliance_risk and not hard_ineligible:
        eligibility = "pending"
        reasons.append("Automated gameplay may conflict with platform or game rules and requires compliance review.")

    allowed_services = rules["allowed_services"]
    matched_services = [
        service for service in allowed_services
        if _contains(normalized_content, TARGET_SERVICE_TERMS[service])
    ]
    actions = _action_evidence(content)
    if hard_ineligible:
        service_result = CriterionResult(
            None,
            "A mandatory eligibility rule excludes this listing; service keywords do not override that result.",
            tuple(matched_services),
        )
    elif matched_services and actions:
        # Explicit target-service work supports a conservative fit score, not
        # an assumption of perfect commercial fit.
        service_score = 80 if explicit_software_deliverable else 70
        service_result = CriterionResult(
            service_score,
            "A configured service and requested implementation action are stated; commercial fit still needs review.",
            tuple(matched_services + ["requested implementation action"]),
        )
    else:
        service_result = CriterionResult(
            None,
            "The listing does not clearly state a configured service and actionable deliverable; review manually rather than reject from missing keywords.",
            tuple(matched_services),
        )
        if not hard_ineligible:
            eligibility = "pending"
            reasons.append("The requested software or design outcome needs manual review.")

    if hard_ineligible:
        eligibility = "ineligible"
    elif eligibility == "eligible" and (not title or len(description) < rules["minimum_description_chars"] or not listing_url_valid):
        eligibility = "pending"

    verified = {name: _verified_criterion(project, name) for name in CRITERIA}
    criteria: dict[str, CriterionResult] = {
        "service_fit": service_result,
        "technology_fit": verified["technology_fit"],
        "commercial_potential": verified["commercial_potential"],
        "client_quality": verified["client_quality"],
        "market_potential": verified["market_potential"],
        "engagement_potential": verified["engagement_potential"],
        "feasibility": verified["feasibility"],
    }
    if deadline_state in {"expired", "invalid"}:
        criteria["feasibility"] = CriterionResult(
            None,
            "An expired or invalid deadline cannot support a positive feasibility assessment.",
        )

    recurring = _contains(normalized_content, ("long-term", "long term", "ongoing", "retainer", "recurring", "maintenance contract"))
    one_time = _contains(normalized_content, ("one-time", "one time", "fixed-scope", "single delivery"))
    if criteria["engagement_potential"].score is None and recurring:
        criteria["engagement_potential"] = CriterionResult(
            80, "The listing explicitly describes ongoing or recurring work.", tuple(recurring)
        )
    elif criteria["engagement_potential"].score is None and one_time:
        criteria["engagement_potential"] = CriterionResult(
            60, "The listing describes a bounded one-time engagement; this is not an automatic rejection.", tuple(one_time)
        )

    if criteria["commercial_potential"].score is None:
        budget_score, budget_reason = _budget_evidence(project)
        criteria["commercial_potential"] = CriterionResult(
            budget_score,
            budget_reason if budget_score is not None else (
                "A stated budget alone does not establish commercial suitability; verified scope, expected effort, "
                "currency-specific requirements and organization commercial criteria are needed."
                if project.get("budget") not in (None, "")
                else "No verified budget, scope/effort assessment and organization commercial requirements are available."
            ),
            (str(project.get("currency", "")).upper(),) if project.get("budget") not in (None, "") and project.get("currency") else (),
        )

    if evidence_completion:
        if not reviewer_id:
            raise ValueError("A trusted reviewer identity is required for manual evidence.")
        unknown_names = set(evidence_completion) - set(CRITERIA)
        if unknown_names:
            raise ValueError("Manual evidence names an unsupported scoring criterion.")
        if eligibility != "eligible":
            raise ValueError("Manual commercial evidence cannot override pending or ineligible eligibility.")
        for name, evidence in evidence_completion.items():
            if criteria[name].score is not None:
                raise ValueError("Manual evidence may only complete a criterion that is currently unknown.")
            criteria[name] = _manual_criterion(evidence, reviewer_id=reviewer_id)

    technologies = project.get("required_technologies") or project.get("technologies") or []
    if isinstance(technologies, str):
        technologies = [part.strip() for part in technologies.split(",") if part.strip()]
    recognized_tech = [str(item).strip() for item in technologies if str(item).strip()]
    missing_evidence = [name for name in CRITERIA if criteria[name].score is None]

    weights = validated["commercial_scoring_weights"]
    known_weight = sum(
        weights[name] for name in CRITERIA
        if criteria[name].score is not None
    )
    lower = round(sum(
        weights[name] * criteria[name].score / 100
        for name in CRITERIA
        if criteria[name].score is not None
    ), 2)
    upper = round(lower + 100 - known_weight, 2)
    score = None
    priority = None
    qualification_status = "pending"
    if eligibility == "ineligible":
        qualification_status = "rejected"
    elif eligibility == "eligible" and not missing_evidence:
        summary = summarize_commercial_score({name: criteria[name].score for name in CRITERIA}, validated)
        score, priority, qualification_status = summary["score"], summary["priority"], summary["status"]
    else:
        reasons.append("Commercial qualification remains pending because verified criterion evidence is incomplete.")

    preliminary_priority_bands: list[str] = []
    if eligibility == "eligible" and qualification_status == "pending":
        bands = validated["mandatory_eligibility_rules"]["priority_bands"]
        # This is an evidence-bounded range, not a predicted final score. A
        # band is listed only when some score permitted by the unknown
        # criteria could fall inside that band.
        if upper >= bands["high"]:
            preliminary_priority_bands.append("high")
        if upper >= bands["medium"] and lower < bands["high"]:
            preliminary_priority_bands.append("medium")
        if upper >= bands["low"] and lower < bands["medium"]:
            preliminary_priority_bands.append("low")
        if lower < bands["low"]:
            preliminary_priority_bands.append("poor")

    available_client_fields = [
        field for field in ("client_name", "client_rating", "client_completed_projects", "client_payment_verified")
        if project.get(field) not in (None, "", [], {})
    ]
    return {
        "eligibility": {
            "status": eligibility,
            "reasons": reasons,
            "matched_services": matched_services,
            "actions": actions,
            "excluded_scope": (
                "academic" if academic_assistance else
                "instructional" if instructional_role and not explicit_software_deliverable else
                "sales" if sales_role else
                "recruitment" if role_recruitment and not explicit_software_deliverable else
                "nonsoftware" if nonsoftware_scope and not explicit_software_deliverable else None
            ),
        },
        "qualification": {
            "status": qualification_status, "score": score, "priority": priority,
            "config_version": validated.get("version"),
            "missing_evidence": missing_evidence,
            "preliminary_priority_bands": preliminary_priority_bands,
            "recommendation": (
            "do_not_qualify" if eligibility == "ineligible" or qualification_status == "rejected"
            else "review" if eligibility == "pending" or missing_evidence
            else "qualify"
            ),
        },
        "criteria": {name: result.as_dict() for name, result in criteria.items()},
        "evidence_context": {
            "listing_technologies": recognized_tech,
            "text_technology_mentions": sorted(_contains(content, TECH_TERMS)),
            "requested_technologies": recognized_tech or sorted(_contains(content, TECH_TERMS)),
            "company_services_considered": list(allowed_services),
            "budget_facts": _budget_facts(project),
            "deadline_state": deadline_state,
            "available_client_fields": available_client_fields,
            "verified_criterion_names": [
                name for name in CRITERIA
                if criteria[name].provenance and criteria[name].provenance.get("kind") == "verified_source"
            ],
            "preliminary_screening": {
                "review_state": (
                    "excluded" if eligibility == "ineligible"
                    else "service_match" if eligibility == "eligible"
                    else "needs_eligibility_review"
                ),
                "known_weight_percent": known_weight,
                "minimum_possible_score": lower if eligibility != "ineligible" else None,
                "maximum_possible_score": upper if eligibility != "ineligible" else None,
            },
        },
        "semantic_review": dict(semantic_assessment) if semantic_assessment else None,
    }
