"""Deterministic company-service relevance labels for discovered listings.

Relevance is a review aid. It is deliberately independent of discovery,
eligibility, commercial scoring, qualification configuration, and Gemini.
"""

from __future__ import annotations

import re
from typing import Any


SERVICE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("website_development", (r"\bwebsite?s?\b", r"\bweb site?s?\b")),
    ("web_applications", (r"\bweb\s*apps?\b", r"\bweb\s+applications?\b", r"\bweb\s+portals?\b")),
    ("mobile_applications", (r"\bmobile\s+apps?\b", r"\bandroid\s+apps?\b", r"\bios\s+apps?\b", r"\breact\s+native\b", r"\bflutter\b")),
    ("custom_software", (r"\bcustom\s+software\b", r"\bbusiness\s+systems?\b", r"\bdesktop\s+software\b", r"\bsoftware\s+development\b")),
    ("saas", (r"\bsaas\b", r"\bsoftware\s+as\s+a\s+service\b")),
    ("ai_ml", (r"\bmachine\s+learning\b", r"\bai\s+(?:solutions?|systems?|models?|tools?)\b", r"\bartificial\s+intelligence\b")),
    ("ai_agents_chatbots", (r"\bai\s+(?:agents?|bots?|chatbots?)\b", r"\bchatbots?\b", r"\bconversational\s+agents?\b")),
    ("business_automation", (r"\bworkflow\s+automation\b", r"\bbusiness\s+process\s+automation\b", r"\bautomated\s+workflows?\b")),
    ("api_integration", (r"\bapi\s+(?:development|integration|integrations)\b", r"\bsystem\s+integration\b", r"\bintegrate\s+(?:an?\s+)?(?:api|systems?)\b")),
    ("ui_ux", (r"\bui\s*/\s*ux\b", r"\buser\s+experience\b", r"\buser\s+interface\b")),
)

DELIVERABLE_PATTERNS = (
    r"\b(?:develop\w*|build\w*|creat\w*|design\w*|implement\w*|deliver\w*|redesign\w*|autom\w*|integrat\w*)\b",
    r"\b(?:need|looking\s+for|seeking|require|project|develop(?:er|ment)?\s+needed)\b",
)

OUT_OF_SCOPE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("academic_assignment", (r"\bthesis\b", r"\bdissertation\b", r"\bacademic\s+(?:assignment|project|research)\b", r"\bassignment\s+help\b", r"\bhomework\b")),
    ("training_or_tutoring", (r"\btutor(?:ing)?\b", r"\btraining\s+(?:course|materials?|sessions?)\b", r"\bteach(?:er|ing)?\s+(?:me|students?)\b")),
    ("hardware_or_mechanical_only", (r"\bpcb\s+design\b", r"\bcircuit\s+design\b", r"\belectrical\s+engineering\b", r"\bmechanical\s+engineering\b", r"\bcad\s+model(?:ing)?\b", r"\bhardware\s+only\b", r"\b(?:ic|integrated\s+circuit)\s+(?:model(?:ing)?|design|testing)\b", r"\bfpga\s+(?:design|testing)\b")),
    ("content_writing", (r"\bcontent\s+writer\b", r"\bwrite\s+(?:blog\s+)?articles?\b", r"\bblog\s+(?:writer|writing|articles?)\b")),
    ("unrelated_role", (r"\b(?:sales|recruitment|lead\s+generation|seo\s+specialist)\s+(?:representative|manager|specialist|executive|agent|needed)\b", r"\bvirtual\s+assistant\b")),
)


def _field(project: Any, key: str) -> Any:
    if isinstance(project, dict):
        return project.get(key)
    return getattr(project, key, None)


def evaluate_company_relevance(project: Any) -> dict[str, Any]:
    """Return relevant/irrelevant/pending with transparent, non-commercial evidence."""
    title = _field(project, "title")
    description = _field(project, "description")
    technologies = _field(project, "technologies")
    if technologies is None:
        technologies = _field(project, "required_technologies")
    category = _field(project, "category")
    project_type = _field(project, "project_type")
    text = " ".join(
        part for part in (
            title if isinstance(title, str) else "",
            description if isinstance(description, str) else "",
            " ".join(str(item) for item in technologies if isinstance(item, str))
            if isinstance(technologies, (list, tuple)) else "",
            category if isinstance(category, str) else "",
            project_type if isinstance(project_type, str) else "",
        ) if part
    ).lower()

    matched_services = [
        service for service, patterns in SERVICE_PATTERNS
        if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)
    ]
    has_deliverable_context = any(
        re.search(pattern, text, flags=re.IGNORECASE)
        for pattern in DELIVERABLE_PATTERNS
    )
    exclusions = [
        label for label, patterns in OUT_OF_SCOPE_PATTERNS
        if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)
    ]

    title_text = title.lower() if isinstance(title, str) else ""
    unrelated_title_role = bool(re.search(
        r"\b(?:sales|lead\s+generation|marketing|seo|recruitment)\b",
        title_text,
        flags=re.IGNORECASE,
    ))
    service_in_title = any(
        re.search(pattern, title_text, flags=re.IGNORECASE)
        for _service, patterns in SERVICE_PATTERNS
        for pattern in patterns
    )

    strong_exclusions = [item for item in exclusions if item != "unrelated_role"]
    if strong_exclusions:
        return {
            "status": "irrelevant",
            "matched_services": matched_services,
            "reasons": ["The listing contains a clear academic, training, hardware, or non-software work signal."],
            "evidence": {"out_of_scope_signals": strong_exclusions},
        }

    if unrelated_title_role and not service_in_title:
        return {
            "status": "irrelevant",
            "matched_services": matched_services,
            "reasons": ["The listing title identifies a non-software sales, marketing, SEO, or recruitment role."],
            "evidence": {"out_of_scope_signals": ["unrelated_role"]},
        }

    if matched_services and has_deliverable_context:
        return {
            "status": "relevant",
            "matched_services": matched_services,
            "reasons": ["The listing describes a deliverable in a configured company service area."],
            "evidence": {"service_terms_present": True, "deliverable_context_present": True},
        }

    if exclusions and not matched_services:
        return {
            "status": "irrelevant",
            "matched_services": [],
            "reasons": ["The listing appears to request work outside the configured company services."],
            "evidence": {"out_of_scope_signals": exclusions},
        }

    if matched_services:
        return {
            "status": "pending",
            "matched_services": matched_services,
            "reasons": ["A service-related term appears, but the requested commercial deliverable is unclear."],
            "evidence": {"service_terms_present": True, "deliverable_context_present": has_deliverable_context},
        }

    return {
        "status": "pending",
        "matched_services": [],
        "reasons": ["Available listing text does not establish a clear company-service match."],
        "evidence": {"service_terms_present": False, "deliverable_context_present": has_deliverable_context},
    }
