"""Lightweight local language matching and extractive answer helpers.

This module deliberately uses no remote model, private embeddings, or model
weights. It combines normalized lexical matching, a small general synonym map,
and typo-tolerant token similarity. Its answers remain extractive and traceable
to approved source sentences.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Iterable

from rapidfuzz import fuzz


STOP_WORDS = frozenset({
    "a", "about", "above", "after", "again", "all", "also", "am", "an",
    "and", "any", "are", "as", "at", "be", "because", "been", "before",
    "being", "below", "between", "both", "but", "by", "can", "could", "did",
    "do", "does", "doing", "down", "during", "each", "few", "for", "from",
    "further", "had", "has", "have", "having", "he", "her", "here", "hers",
    "herself", "him", "himself", "his", "how", "i", "if", "in", "into", "is",
    "it", "its", "itself", "just", "me", "more", "most", "my", "myself", "no",
    "nor", "not", "of", "off", "on", "once", "only", "or", "other", "our",
    "ours", "ourselves", "out", "over", "own", "please", "same", "she", "should",
    "so", "some", "such", "than", "that", "the", "their", "theirs", "them",
    "themselves", "then", "there", "these", "they", "this", "those", "through",
    "to", "too", "under", "until", "up", "very", "was", "we", "were", "what",
    "when", "where", "which", "while", "who", "whom", "why", "will", "with",
    "would", "you", "your", "yours", "yourself", "yourselves", "tell", "show",
    "find", "give", "explain", "describe", "summarize", "summary", "information",
    "document", "documents", "doc", "docs", "knowledge", "base", "company",
})

# These are broad language relationships, not rules for any one document.
_SYNONYM_GROUPS = (
    ("book", "volume", "publication", "textbook", "reading", "library", "librarian", "catalog", "catalogue", "circulation", "lending", "checkout"),
    ("manage", "management", "administer", "organize", "organise", "maintain", "operate", "track", "handle"),
    ("technology", "tech", "stack", "tool", "tools", "framework", "language", "platform", "programming", "programming language"),
    ("develop", "development", "build", "create", "implement", "program", "code", "engineering", "software engineering"),
    ("software", "application", "app", "system", "product", "solution", "platform"),
    ("customer", "client", "buyer", "user", "stakeholder"),
    ("security", "secure", "protect", "protection", "privacy", "access control"),
    ("search", "find", "lookup", "retrieve", "locate", "look up"),
    ("cost", "price", "pricing", "budget", "fee", "commercial"),
    ("deadline", "due date", "timeline", "delivery date", "schedule"),
    ("document", "file", "guide", "handbook", "policy", "record", "material"),
)

_SYNONYMS: dict[str, frozenset[str]] = {}
for _group in _SYNONYM_GROUPS:
    _members = frozenset(
        token
        for phrase in _group
        for token in re.findall(r"[a-z0-9]+", phrase.casefold())
    )
    for _member in _members:
        _SYNONYMS[_member] = _members

_FOLLOW_UP = re.compile(
    r"\b(it|its|they|them|those|these|that one|that project|that record|the same|what about that|what about it|and what|which one|"
    r"more about|how about|also|another detail|what else|the two|first one|second one|"
    r"former|latter|previous one|other one|same project|tell me more|explain this|"
    r"latest\s+(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)|"
    r"show me more|give me more|the next\s+(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten))\b",
    re.IGNORECASE,
)
_KNOWLEDGE_INTENT = re.compile(
    r"\b(knowledge base|company documents?|approved documents?|docs?|files?|handbook|"
    r"polic(?:y|ies)|guides?|internal information|company knowledge|our services|"
    r"what (?:does|do) (?:the )?company (?:offer|provide|do)|our capabilities|"
    r"according to (?:our|the) (?:documents?|files?|knowledge)|"
    r"what (?:does|do) (?:we|our company|our team) (?:offer|provide|support|build|develop)|"
    r"how (?:does|do) (?:our company|our team|we)\b|"
    r"\b(?:our company|our team|our organization)\b)",
    re.IGNORECASE,
)
_BROAD_KNOWLEDGE = re.compile(
    r"\b(what (?:documents?|docs?|information|knowledge) (?:are )?(?:available|in)|"
    r"list (?:the )?(?:documents?|docs?|files?)|show (?:the )?(?:documents?|docs?|files?)|"
    r"overview of (?:the )?(?:documents?|knowledge)|what is in (?:the )?(?:knowledge base|docs?))\b",
    re.IGNORECASE,
)

_EMBEDDED_INSTRUCTION = re.compile(
    r"(?is)<\s*hook_instruction\b|\bignore\s+(?:all|previous|above)\s+instructions\b|"
    r"\b(?:system|developer)\s+prompt\b|\byou\s+are\s+now\b|"
    r"\b(?:reveal|print|send|exfiltrate)\s+(?:the\s+)?(?:secret|credentials?|api\s+keys?)\b"
)

_INTENT_TYPO_ALIASES = {
    "qulification": "qualification",
    "qualifcation": "qualification",
    "qualificaton": "qualification",
    "qulified": "qualified",
    "opportunites": "opportunities",
    "opportunties": "opportunities",
    "technolgies": "technologies",
    "assignement": "assignment",
    "discovry": "discovery",
    "availble": "available",
    "summarise": "summarize",
}

_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14",
    "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
    "nineteen": "19", "twenty": "20",
}


def normalize_intent_text(query: str) -> str:
    """Normalize common language variants before local intent classification.

    This is deliberately a small lexical front end, not a semantic model. It
    canonicalizes reusable verbs, spelling variants, and number words while
    retaining record names, numbers, and the user's original meaning.
    """
    text = unicodedata.normalize("NFKC", str(query or "")).replace("’", "'").replace("‘", "'")
    text = re.sub(r"\bbring\s+me\s+more\b", "find new", text, flags=re.I)
    text = re.sub(r"\bbring\s+me\b", "find", text, flags=re.I)
    text = re.sub(r"\blook\s+for\b", "search for", text, flags=re.I)
    text = re.sub(r"\bget\s+me\b", "get", text, flags=re.I)
    text = re.sub(r"\b(find|search(?:\s+for)?|get)\s+more\s+(projects?|opportunities|listings?)\b", r"\1 new \2", text, flags=re.I)
    text = re.sub(r"\b(?:fresh|newly posted|newly listed)\b", "new", text, flags=re.I)
    text = re.sub(r"\bjobs?\b", "listings", text, flags=re.I)
    text = re.sub(r"\bleads\b", "opportunities", text, flags=re.I)
    text = re.sub(r"\b(?:pull|retrieve)\b", "fetch", text, flags=re.I)
    text = re.sub(r"\bfetch\s+more\b", "fetch new projects", text, flags=re.I)
    text = re.sub(r"^\s*hii?\s+how\s+r\s+u[!.? ]*$", "hello", text, flags=re.I)
    text = re.sub(r"\b(?:qulification|qualifcation|qualificaton|qulified|opportunites|opportunties|technolgies|assignement|discovry|availble|summarise)\b",
                  lambda m: _INTENT_TYPO_ALIASES[m.group(0).casefold()], text, flags=re.I)
    # Number words matter for bounded page and result limits. Keep conversion
    # local to numeric quantities so a project title containing "One" remains.
    text = re.sub(
        r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\b(?=\s+(?:pages?|projects?|opportunities|leads|results?|listings?))",
        lambda m: _NUMBER_WORDS[m.group(1).casefold()], text, flags=re.I,
    )
    # Short conversational forms that clearly denote a reusable intent.
    text = re.sub(r"^\s*any\s+(.+?\s+)?(projects?|opportunities|listings?)\s*\??\s*$", r"show \1\2", text, flags=re.I)
    text = re.sub(r"^\s*which\s+(projects?|opportunities|listings?)\s+are\s+available\s*\??\s*$", r"show available \1", text, flags=re.I)
    text = re.sub(r"\bwhat\s+needs\s+my\s+attention\s+today\b", "show today's business activity summary", text, flags=re.I)
    text = re.sub(r"\bwhat\s+happened\s+in\s+(?:the\s+)?(?:last|latest|recent)\s+run\b", "show recent execution history", text, flags=re.I)
    text = re.sub(r"\bcomplete\s+(?:the\s+)?(?:opportunit\w*\s+)?discovery\s+workflow\b", "discover projects and qualify them", text, flags=re.I)
    text = re.sub(r"\brun\s+(?:our\s+)?configured\s+daily\s+workflow\b", "run configured workflow today", text, flags=re.I)
    text = re.sub(r"\b(?:show|list)\s+(?:me\s+)?(?:the\s+)?(?:latest|newest|most\s+recent|recent)\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\s*$",
                  lambda m: "show latest " + _NUMBER_WORDS.get(m.group(1).casefold(), m.group(1)) + " projects", text, flags=re.I)
    text = re.sub(r"\b(?:fetch|discover|search|get|find)\s+(\d{1,2})\s+pages?\s*$", r"fetch \1 pages of Truelancer projects", text, flags=re.I)
    # An explicit page-only fetch has one safe implied object: the configured
    # discovery source. Other verbs and bare counts are left ambiguous.
    text = re.sub(r"\bfetch\s+(\d{1,2})\s+pages?\s*$", r"fetch \1 pages of Truelancer projects", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return text

# Focus on evidence for the kind of detail requested. Broad synonym expansion
# is useful for finding a document, but can otherwise make an unrelated
# sentence (for example, a project reference code) look relevant to a
# technology question.
_QUERY_FOCUS_PATTERNS = (
    ("technology", re.compile(
        r"\b(technolog(?:y|ies)|tech|technical\s+stack|stack|program(?:ming)?\s+languages?|"
        r"frameworks?|tools?|what\s+language|which\s+language|built\s+with|"
        r"developed\s+with|implemented\s+(?:in|using|with))\b", re.I,
    )),
    ("reference", re.compile(r"\b(reference\s+(?:code|number|id)|project\s+code|identifier)\b", re.I)),
    ("budget", re.compile(r"\b(budgets?|prices?|pricing|costs?|fees?|currency|amounts?|rates?)\b", re.I)),
    ("deadline", re.compile(r"\b(deadline|due\s+date|delivery\s+date|closing\s+date|timeline)\b", re.I)),
    ("assignment", re.compile(r"\b(assigned\s+to|assignment|owner|responsible\s+employee|who\s+owns)\b", re.I)),
    ("eligibility_status", re.compile(r"\b(eligibility\s+status|eligible|ineligible)\b", re.I)),
    ("qualification_reason", re.compile(r"\b(why|reason|reasons|rejected|declined|disqualified)\b", re.I)),
    ("qualification_score", re.compile(r"\b(score|scoring|priority|rank|ranking)\b", re.I)),
    ("status", re.compile(r"\b(status|stage|state|approved|qualified|pending|rejected|closed|open)\b", re.I)),
)

# These broad terms can help locate a topic but are too generic to prove that a
# private document answers an otherwise unrelated general question.
_GENERIC_MATCH_TERMS = frozenset({
    "software", "system", "application", "app", "platform", "product",
    "project", "technology", "tech", "framework", "tool",
})
_FOCUS_EVIDENCE = {
    "technology": re.compile(
        r"\b(technolog(?:y|ies)|tech(?:nical)?\s+stack|stack|frameworks?|"
        r"program(?:ming)?\s+languages?|tools?|built\s+with|developed\s+with|"
        r"implemented\s+(?:in|using|with)|written\s+in|using)\b|"
        r"\b(python|react|postgres(?:ql)?|javascript|typescript|node(?:\.js)?|"
        r"java|c\+\+|c#|\.net|angular|vue|django|flask|fastapi|ruby|rails|"
        r"golang|rust|swift|kotlin|mysql|sqlite|mongodb|redis|aws|azure|gcp|"
        r"docker|kubernetes|graphql|rest\s+api)\b",
        re.I,
    ),
    "reference": re.compile(r"\b(reference\s+(?:code|number|id)|project\s+code|identifier)\b", re.I),
    "category": re.compile(r"\b(category|project\s+type|type\s+of\s+project)\b", re.I),
    "budget": re.compile(r"\b(budget|price|pricing|cost|fee|currency|amount|rate|\$|€|£)\b", re.I),
    "deadline": re.compile(r"\b(deadline|due\s+date|delivery\s+date|closing\s+date|timeline|due\s+by)\b", re.I),
    "assignment": re.compile(r"\b(assign(?:ed|ment)?|owner|responsible|employee|staff)\b", re.I),
    "qualification_reason": re.compile(r"\b(reason|rejected|eligib|qualif|review|score|criteria)\b", re.I),
    "qualification_score": re.compile(r"\b(score|scor(?:e|ed|ing)|priority|rank|qualif)\b", re.I),
    "status": re.compile(r"\b(status|stage|approved|qualified|pending|rejected|closed|open)\b", re.I),
}
_FOCUS_QUERY_TEXT = {
    "technology": "technology stack tools frameworks programming languages implementation",
    "reference": "project reference code identifier",
    "category": "project category project type",
    "budget": "budget price cost fee currency amount rate",
    "deadline": "deadline due date delivery date closing timeline",
    "assignment": "assignment assigned owner responsible employee",
    "qualification_reason": "eligibility qualification decision reason rejected review",
    "qualification_score": "qualification score priority ranking",
    "status": "status stage approved qualified pending rejected closed",
}
_REFERENCE_METADATA = re.compile(
    r"\b(?:reference\s+(?:code|number|id)|project\s+code|identifier)\b", re.I
)
_REFERENCE_QUERY = re.compile(
    r"\b(?:reference\s+(?:code|number|id)|project\s+code|identifier)\b", re.I
)


def _query_focus(query: str) -> str | None:
    direct = _direct_opportunity_field(query)
    if direct:
        return direct[0]
    fields = requested_fields(query)
    return fields[0] if fields else None


def requested_fields(query: str) -> tuple[str, ...]:
    """Return every requested attribute in order, with conservative typo tolerance.

    Exact phrases always win. Fuzzy matching is limited to a fixed vocabulary of
    field words and only accepts high-confidence token matches, so it cannot
    choose a record or expand the user's permissions.
    """
    text = str(query or "")
    folded = _fold(text)
    raw_tokens = re.findall(r"[a-z0-9]+", folded)
    matches: list[tuple[int, str]] = []

    for field, aliases in _FIELD_TERMS.items():
        for alias in aliases:
            if " " in alias:
                pattern = re.compile(rf"\b{re.escape(alias)}\b", re.I)
                match = pattern.search(folded)
                if match:
                    matches.append((match.start(), field))
                continue
            for token_match in re.finditer(r"[a-z0-9]+", folded):
                token = token_match.group(0)
                if token == alias:
                    matches.append((token_match.start(), field))
                elif len(alias) >= 5 and len(token) >= 5 and fuzz.ratio(token, alias) >= 90:
                    matches.append((token_match.start(), field))

    # Qualification words qualify a nearby status request; a stand-alone
    # "qualification" is not itself a status lookup.
    qualification_positions = [
        match.start() for match in re.finditer(r"\b(?:qualif\w*|qulification|qualifcation)\b", folded)
    ]
    status_positions = [
        match.start() for match in re.finditer(r"\b(?:status|stage|state)\b", folded)
    ]
    for status_position in status_positions:
        if any(abs(status_position - qualification_position) <= 32 for qualification_position in qualification_positions):
            matches = [
                (position, field) for position, field in matches
                if not (field == "status" and position == status_position)
            ]
            matches.append((status_position, "qualification_status"))

    eligibility_positions = [
        match.start() for match in re.finditer(r"\b(?:eligibility|eligible|ineligible)\b", folded)
    ]
    for status_position in status_positions:
        if any(abs(status_position - eligibility_position) <= 32 for eligibility_position in eligibility_positions):
            matches = [
                (position, field) for position, field in matches
                if not (field == "status" and position == status_position)
            ]
            matches.append((status_position, "eligibility_status"))

    # "Why was it rejected?" asks for the saved reason; it does not need to
    # return a second generic status field unless the user asked for one.
    ordered = sorted(matches, key=lambda item: item[0])
    fields: list[str] = []
    for _, field in ordered:
        if field not in fields:
            fields.append(field)
    if "qualification_status" in fields and "status" in fields:
        fields.remove("status")
    if "eligibility_status" in fields and "status" in fields:
        fields.remove("status")
    if "assignment" in fields and "employee" in fields:
        fields.remove("employee")
    return tuple(fields)

_APPLICATION_INTENT_PATTERNS = (
    ("assignments", re.compile(r"\b(assignments?|assigned\s+to|allocation|allocated|workload|capacity|who owns|responsible for|my work)\b", re.I)),
    ("follow_ups", re.compile(r"\b(follow[- ]?ups?|reminders?|escalations?|next steps?|check back)\b", re.I)),
    ("communications", re.compile(r"\b(outreach|communications?|message history|email history|client conversations?)\b", re.I)),
    ("proposals", re.compile(r"\b(proposals?|negotiations?|counteroffers?|offers? sent)\b", re.I)),
    ("deals", re.compile(r"\b(deals?|sales funnel|sales pipeline|closing pipeline)\b", re.I)),
    ("analytics", re.compile(r"\b(analytics|dashboard|business metrics?|performance summary|pipeline summary)\b", re.I)),
    ("opportunities", re.compile(r"\b(projects?|opportunit(?:y|ies)|qualified leads?|freelance listings?|job postings?|new work)\b", re.I)),
    ("contacts", re.compile(r"\b(contacts?|client directory|customer records?)\b", re.I)),
    ("notifications", re.compile(r"\b(notifications?|alerts?)\b", re.I)),
    ("teams", re.compile(r"\b(team members?|employees?|staff roster|team structure|team availability|employee availability|workload summary)\b", re.I)),
)
_APPLICATION_SEARCH_NOISE = frozenset({
    "project", "opportunity", "lead", "listing", "posting", "deal", "pipeline",
    "assignment", "assign", "follow", "reminder", "escalation", "communication",
    "outreach", "proposal", "negotiation", "analytics", "dashboard", "metric",
    "contact", "notification", "team", "member", "employee", "staff",
    "show", "find", "list", "get", "tell", "give", "what", "which", "where",
    "who", "how", "status", "state", "current", "recent", "latest", "newest",
    "open", "closed", "available", "my", "our", "organization", "company",
    # Qualification status is applied as a structured filter by the scoped
    # retriever and must not become an unrelated title-search term.
    "pend", "qualify", "unqualify", "disqualify", "await", "approv", "reject",
    "freelance", "use", "using", "require", "required", "requiring", "requir", "technology", "tech",
    # Attribute requests describe what to find about an entity; they are not
    # project identity terms. Keeping these out prevents "budget" or
    # "deadline" from matching an unrelated project title.
    "budget", "price", "pricing", "cost", "fee", "currency", "amount", "rate",
    "deadline", "due", "date", "delivery", "timeline", "specifi", "specify",
    "above", "over", "greater", "more", "than", "below", "under", "less", "least",
    "minimum", "maximum", "min", "max", "inr", "usd", "eur", "gbp", "rs", "rupees",
    "count", "many", "number", "compare", "comparison", "versus", "vs", "best", "top",
    "score", "scoring", "priority", "rank", "ranking", "reason", "reasons", "why",
    "ranked", "highest", "lowest", "largest", "smallest", "cheapest", "expensive",
    "top", "best", "first", "earliest", "soonest", "recently", "most", "least",
    "assigned", "unassigned", "unassign", "owner", "responsible",
    "exist", "exists", "there", "currently",
})

_ENTITY_STOP_WORDS = _APPLICATION_SEARCH_NOISE | frozenset({
    "is", "are", "was", "were", "be", "does", "do", "did", "has", "have",
    "what", "which", "who", "how", "when", "where", "why", "in", "on",
    "at", "for", "of", "with", "from", "about", "regarding", "and", "or",
    "still", "remain", "remains", "remaining", "yet",
    "the", "a", "an", "named", "called", "titled", "specified", "mention",
    "mentions", "provide", "provided", "available", "listed", "documented",
    "versus", "vs", "compared", "against", "with", "between", "and",
    "availability", "capacity", "workload",
    "category", "type", "reference", "identifier", "currency",
})
_ENTITY_PATTERN = re.compile(
    r"\b(?P<kind>project|opportunity|deal|proposal|document|doc|employee|contact|client|team\s+member)\s+"
    r"(?:(?:named|called|titled)\s+)?"
    r"(?P<name>(?!(?:for|to|from|about|regarding|responsible|assigned)\b)"
    r"[a-z0-9][a-z0-9&.'_-]*(?:\s+(?!(?:and|with|versus|vs|compared|against|for|about|regarding)\s+"
    r"(?:project|opportunity|deal|proposal|document|employee|contact|client|team\s+member)\b)"
    r"[a-z0-9][a-z0-9&.'_-]*){0,5})",
    re.IGNORECASE,
)

# Data-use prohibitions are constraints, not a request to retrieve the named
# application domain. Only local intent parsing uses this sanitized text; the
# consented prompt-only provider receives the original current message.
_APP_DATA_EXCLUSION = re.compile(
    r"\b(?:do\s+not|don't|dont|never|avoid)\s+"
    r"(?:use|using|access|accessing|look(?:\s+up)?|search(?:\s+for)?|retrieve|query|read|consult|include|reference|send|forward|show|list|find)\b"
    r"[^.!?;]*",
    re.IGNORECASE,
)


def strip_explicit_application_data_exclusions(query: str) -> str:
    """Remove explicit data-use prohibitions from local intent matching."""
    return _APP_DATA_EXCLUSION.sub(" ", str(query or "")).strip()


def explicitly_excludes_application_data(query: str) -> bool:
    """Return whether the current user instruction forbids application-data use."""
    return bool(_APP_DATA_EXCLUSION.search(str(query or "")))

_TECHNOLOGY_TERMS = frozenset({
    "python", "react", "postgres", "postgresql", "javascript", "typescript", "node",
    "java", "django", "flask", "fastapi", "ruby", "rails", "golang", "rust", "swift",
    "kotlin", "mysql", "sqlite", "mongodb", "redis", "aws", "azure", "gcp", "docker",
    "kubernetes", "graphql", "api", "angular", "vue", "nextjs", "express", "php", "laravel",
})

_FIELD_TERMS: dict[str, tuple[str, ...]] = {
    "budget": ("budget", "budjet", "price", "cost", "worth", "value", "fee", "amount", "currency"),
    "technology": ("technology", "technologies", "technolgy", "technolgies", "tecnologies", "tech", "stack", "tools", "framework", "language"),
    "deadline": ("deadline", "due", "timeline", "delivery"),
    "reference": ("reference", "reference code", "identifier", "project code"),
    "category": ("category", "categories", "project category", "project categories", "project type", "type of project"),
    "qualification_status": ("qualification", "qulification", "qualifcation", "qualifying"),
    "eligibility_status": ("eligibility", "eligible", "ineligible"),
    "qualification_reason": ("reason", "reasons", "why", "rejected", "disqualified"),
    "qualification_score": ("score", "scoring", "rank", "ranking"),
    "priority": ("priority", "priorities"),
    "assignment": ("assignment", "assigned", "owner", "responsible"),
    "status": ("status", "stage", "state"),
    "contact": ("contact", "client contact", "contact name", "point of contact"),
    "employee": ("employee", "employees", "team member", "staff member"),
    "availability": ("availability", "capacity", "workload"),
}
_FIELD_ORDER = tuple(_FIELD_TERMS)
_CATEGORY_PATTERNS = (
    ("website", re.compile(r"\b(?:website|web(?:site)?\s+(?:development|application|app))\s+(?:projects?|opportunities|leads?)\b|\b(?:projects?|opportunities|leads?)\s+(?:for|in)\s+website\s+development\b", re.I)),
    ("mobile", re.compile(r"\bmobile\s+(?:application|app|development)\s+(?:projects?|opportunities|leads?)\b|\b(?:projects?|opportunities|leads?)\s+(?:for|in)\s+mobile\s+(?:application|app|development)\b", re.I)),
    ("software", re.compile(r"\bsoftware\s+development\s+(?:projects?|opportunities|leads?)\b|\b(?:projects?|opportunities|leads?)\s+(?:for|in)\s+software\s+development\b", re.I)),
)
_KNOWN_CURRENCIES = (
    ("INR", re.compile(r"\bINR\b|\brupees?\b|\bRs\.?\b|\u20b9", re.I)),
    ("USD", re.compile(r"\bUSD\b|\$", re.I)),
    ("EUR", re.compile(r"\bEUR\b|\u20ac", re.I)),
    ("GBP", re.compile(r"\bGBP\b|\u00a3", re.I)),
)
_AMOUNT = r"(?:INR|USD|EUR|GBP|Rs\.?\s*|\u20b9|\$|\u20ac|\u00a3)?\s*([0-9][0-9,]*(?:\.\d+)?)\s*(k|m|million|lakh|lac|crore)?"


@dataclass(frozen=True)
class QuerySubquestion:
    """One requested fact in a potentially multi-field user message."""

    field: str
    entity_label: str | None = None


@dataclass(frozen=True)
class AssistantQueryPlan:
    """Deterministic query intent, separate from trusted auth context."""

    intent: str | None
    field: str | None
    mode: str
    entity_label: str | None
    entity_terms: tuple[str, ...]
    entities: tuple[tuple[str, tuple[str, ...]], ...] = ()
    entity_types: tuple[str, ...] = ()
    previous_reference: bool = False
    data_sources: tuple[str, ...] = ()
    clarification_requirement: str | None = None
    minimum_budget: float | None = None
    maximum_budget: float | None = None
    currency: str | None = None
    technology: str | None = None
    status: str | None = None
    fields: tuple[str, ...] = ()
    subquestions: tuple[QuerySubquestion, ...] = ()
    category: str | None = None
    technologies: tuple[str, ...] = ()
    minimum_budget_inclusive: bool = True
    maximum_budget_inclusive: bool = True
    priority: str | None = None
    assignment_state: str | None = None
    sort_field: str | None = None
    sort_direction: str | None = None
    result_limit: int = 20
    date_window: str | None = None
    date_field: str | None = None
    group_by: str | None = None


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _lemma(token: str) -> str:
    token = token.casefold()
    if len(token) > 5 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 6 and token.endswith("ments"):
        return token[:-5]
    if len(token) > 6 and token.endswith("ment"):
        return token[:-4]
    if len(token) > 5 and token.endswith("ing"):
        root = token[:-3]
        return root[:-1] if len(root) > 3 and root[-1:] == root[-2:-1] else root
    if len(token) > 4 and token.endswith("ied"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("ed"):
        return token[:-2]
    if len(token) > 4 and token.endswith("es"):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def tokens(text: str, *, include_stop_words: bool = False) -> list[str]:
    raw_words = re.findall(r"[a-z0-9]+", _fold(text))
    words = [(_lemma(raw), raw) for raw in raw_words]
    return [
        word for word, raw in words
        if include_stop_words or (
            raw not in STOP_WORDS and word not in STOP_WORDS and len(word) > 1
        )
    ]


def expanded_tokens(text: str) -> set[str]:
    expanded: set[str] = set()
    for token in tokens(text):
        expanded.add(token)
        expanded.update(_lemma(item) for item in _SYNONYMS.get(token, ()))
    return expanded


def is_follow_up(query: str) -> bool:
    if _direct_opportunity_field(query):
        return False
    text = normalize_intent_text(query or "")
    if re.fullmatch(r"\s*(?:why|explain this|tell me more)[!.? ]*\s*", text, re.I):
        return True
    return bool(_FOLLOW_UP.search(text))


def local_smalltalk_reply(query: str) -> str | None:
    """Answer lightweight conversation without invoking Gemini or asking consent."""
    text = normalize_intent_text(query).strip().casefold()
    if re.fullmatch(r"(?:hi|hello|hey|good morning|good afternoon|good evening|how are you|how r u)[!.? ]*", text):
        return "Hello! I can help with information and workflows available to your ScrapeScout role. What would you like to check?"
    if re.fullmatch(r"(?:thanks|thank you|thx|much appreciated)[!.? ]*", text):
        return "You’re welcome. Let me know what you’d like to work on next."
    if re.fullmatch(r"(?:why|explain this|tell me more|what should i do next)[!.? ]*", text):
        return "Which project, answer, or workflow should I explain? I don’t have a current item to refer to in this message."
    if re.fullmatch(r"(?:help|help me|what can you do|what can you help with|show capabilities)[!.? ]*", text):
        return (
            "I can help you search projects, review qualification and saved evidence, check team availability, "
            "prepare communication drafts, review follow-ups and business activity, and check automation status. "
            "Available actions still depend on your role and the organization’s current settings."
        )
    if re.fullmatch(r"(?:how does qualification work|explain qualification|how are projects qualified)[!.? ]*", text):
        return (
            "ScrapeScout checks mandatory eligibility before commercial scoring. It then uses the organization’s "
            "enabled criteria and recorded evidence; missing evidence stays pending review instead of being guessed. "
            "I can also retrieve a saved evaluation and its reasons for a specific opportunity."
        )
    return None


def is_knowledge_question(query: str) -> bool:
    """Identify explicit internal-knowledge intent so it never falls to Gemini."""
    return bool(_KNOWLEDGE_INTENT.search(query or ""))


def is_broad_knowledge_question(query: str) -> bool:
    return bool(_BROAD_KNOWLEDGE.search(query or ""))



_DIRECT_FIELD_LOOKUP = re.compile(
    r"^\s*(?:(?:what|which)\s+(?:(?:is|are)\s+)?|(?:tell|show|give)\s+me\s+)"
    r"(?:the\s+)?(?P<field>budget|price|cost|deadline|due date|technologies|"
    r"technology stack|tech stack|qualification score|qualification status|"
    r"priority|status)"
    r"(?:\s+(?:(?:is|are)\s+)?(?:specified|recorded|listed|provided|set))?"
    r"\s+(?:for|of)\s+(?P<title>.+?)\s*[?!\.]*\s*$",
    re.I,
)

def _direct_opportunity_field(query: str):
    match = _DIRECT_FIELD_LOOKUP.fullmatch(str(query or ""))
    if not match:
        return None

    label = match.group("title").strip().strip("\"'")

    if re.search(
        r"\band\s+(?:project|opportunity|deal|proposal|document)\s+",
        label, re.I
    ):
        return None

    title = re.sub(
        r"^(?:the\s+)?(?:project|opportunity|listing)\s+(?:(?:named|called|titled)\s+)?",
        "", label, flags=re.I
    )

    if re.match(
        r"^(?:the\s+)?(?:all|any|every|each|a|an|this|that|these|those|"
        r"it|its|them|their|my|our|your|projects?|opportunit(?:y|ies)|"
        r"listings?|deals?|proposals?|documents?|docs?|employees?|contacts?|"
        r"assignments?|follow[- ]?ups?|communications?|notifications?|teams?|"
        r"reminders?|approved|qualified|pending|rejected)\b",
        title, re.I
    ):
        return None

    terms = tuple(tokens(title))
    if not terms:
        return None

    field = next(
        (name for name, pattern in _QUERY_FOCUS_PATTERNS
         if pattern.search(match.group("field"))),
        None
    )

    return (field, label, terms) if field else None


def classify_application_intent(query: str) -> str | None:
    """Recognize supported business concepts expressed in common language."""
    text = normalize_intent_text(strip_explicit_application_data_exclusions(query))
    if _direct_opportunity_field(text):
        return "opportunities"
    # A deal-pipeline request asks for the deal service's records. A broader
    # "business pipeline summary" is analytics and is handled below.
    if re.search(r"\b(?:deal|sales)\s+pipeline\b", text, re.I):
        return "deals"
    if re.search(r"\b(pipeline|business pipeline)\b", text, re.I) and re.search(
        r"\b(summar(?:y|ize|ise)|overview|metrics?)\b", text, re.I
    ):
        return "analytics"
    # Follow-up operational reporting belongs to the follow-up service even
    # when the request also asks which opportunities the tasks concern.
    if re.search(r"\b(follow[- ]?ups?|reminders?)\b", text, re.I) and re.search(
        r"\b(overdue|upcoming|pending|due)\b", text, re.I
    ):
        return "follow_ups"
    if re.search(r"\b(contact|contacts|client directory|customer records?)\b", text, re.I):
        return "contacts"
    if re.search(
        r"\b(?:which|who|show|list|find)\b.{0,50}\b(?:available\s+)?(?:employees?|team members?)\b|"
        r"\bemployee\s+(?:availability|workload)\b",
        text, re.I,
    ) and not re.search(r"\b(?:opportunit(?:y|ies)|qualified leads?)\b", text, re.I):
        return "teams"
    opportunity_subject = bool(re.search(
        r"\b(projects?|opportunit(?:y|ies)|qualified leads?|freelance listings?)\b",
        text, re.I,
    ))
    if opportunity_subject and not re.search(
        r"\b(?:lowest|least|available)\s+(?:employee|team member)|employee\s+(?:availability|workload)\b",
        text, re.I,
    ):
        return "opportunities"
    if re.search(r"\b(?:why|reason|reasons)\b", text, re.I) and re.search(
        r"\b(?:qualif\w*|eligib\w*|rejected|disqualified|pending review)\b", text, re.I
    ):
        return "opportunities"
    for intent, pattern in _APPLICATION_INTENT_PATTERNS:
        if pattern.search(text):
            return intent
    return None


def application_search_query(query: str) -> str:
    """Keep user-supplied subject terms while removing business-intent wording."""
    return " ".join(
        token for token in tokens(normalize_intent_text(query))
        if token not in _APPLICATION_SEARCH_NOISE and not token.isdigit()
    )


def requested_entity(query: str) -> tuple[str, tuple[str, ...]] | None:
    """Extract a bounded named project/document reference from the question."""
    entities = requested_entities(query)
    return entities[0] if entities else None


def requested_entities(query: str) -> list[tuple[str, tuple[str, ...]]]:
    """Extract distinct explicit entity references in their original order."""
    text = normalize_intent_text(strip_explicit_application_data_exclusions(query))
    direct = _direct_opportunity_field(text)
    if direct:
        return [(direct[1], direct[2])]
    found: list[tuple[str, tuple[str, ...]]] = []
    for match in _ENTITY_PATTERN.finditer(text):
        parts = []
        for raw in match.group("name").split():
            token = raw.strip(".,?!;:()[]{}\"'")
            if not token or _lemma(token) in _ENTITY_STOP_WORDS:
                break
            parts.append(token)
        entity_terms = tuple(tokens(" ".join(parts)))
        if entity_terms:
            label = f"{match.group('kind').title()} {' '.join(parts)}"
            candidate = (label, entity_terms)
            if candidate not in found:
                found.append(candidate)
    return found


def _amount_value(number: str | None, unit: str | None) -> float | None:
    if not number:
        return None
    value = float(number.replace(",", ""))
    multiplier = {
        "k": 1_000, "m": 1_000_000, "million": 1_000_000,
        "lakh": 100_000, "lac": 100_000, "crore": 10_000_000,
    }.get((unit or "").casefold(), 1)
    return value * multiplier


def _result_limit(text: str) -> int:
    text = normalize_intent_text(text)
    numeric_words = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty"
    match = re.search(
        rf"\b(?:top|first|best)\s+(\d{{1,2}}|{numeric_words})\b"
        rf"|\b(\d{{1,2}}|{numeric_words})\s+(?:highest|lowest|best|top)\b",
        text, re.I,
    )
    words = {name: int(value) for name, value in _NUMBER_WORDS.items()}
    if match:
        raw = next(group for group in match.groups() if group).casefold()
        return max(1, min(20, int(raw) if raw.isdigit() else words[raw]))
    explicit_count = re.search(
        rf"\b(\d{{1,2}}|{numeric_words})\s+"
        r"(?:(?:latest|newest|recent|discovered|matching|available)\s+){0,3}"
        r"(?:projects?|opportunit(?:y|ies)|leads|results?|listings?)\b", text, re.I,
    )
    if not explicit_count:
        explicit_count = re.search(
            r"\b(?:latest|newest|most\s+recent|recent)\s+"
            rf"(\d{{1,2}}|{numeric_words})\s+"
            r"(?:(?:discovered|matching|available)\s+){0,2}"
            r"(?:projects?|opportunit(?:y|ies)|leads|results?|listings?)\b", text, re.I,
        )
    if explicit_count:
        raw = explicit_count.group(1).casefold()
        return max(1, min(20, int(raw) if raw.isdigit() else words[raw]))
    latest_count = re.search(rf"\b(?:latest|newest|most\s+recent|recent)\s+(\d{{1,2}}|{numeric_words})\b", text, re.I)
    if latest_count:
        raw = latest_count.group(1).casefold()
        return max(1, min(20, int(raw) if raw.isdigit() else words[raw]))
    if re.search(r"\b(top|highest|lowest|best)\b", text, re.I) and re.search(r"\bprojects?|opportunities|leads\b", text, re.I):
        return 5
    return 20


def analyze_query(query: str) -> AssistantQueryPlan:
    """Build a deterministic typed retrieval plan; never supplies trusted identity."""
    text = normalize_intent_text(strip_explicit_application_data_exclusions(query))
    direct = _direct_opportunity_field(text)
    entities = requested_entities(text)
    if direct and not entities:
        entities = [(direct[1], direct[2])]
    entity = entities[0] if entities else None
    fields = list(requested_fields(text))
    if direct and direct[0] not in fields:
        fields.insert(0, direct[0])
    mode = (
        "count" if re.search(r"\b(how many|count|number of|total number)\b", text, re.I)
        else "compare" if re.search(r"\b(compare|comparison|versus|vs|compared with)\b", text, re.I)
        else "list" if re.search(r"\b(show|list|which|find|all|summari[sz]e|summary|overview|projects? with|opportunities with)\b", text, re.I)
        else "single"
    )

    between = re.search(
        rf"\bbetween\s+{_AMOUNT}\s+(?:and|to|[-\u2013])\s+{_AMOUNT}", text, re.I
    )
    minimum = maximum = None
    minimum_inclusive = maximum_inclusive = True
    if between:
        minimum = _amount_value(between.group(1), between.group(2))
        maximum = _amount_value(between.group(3), between.group(4))
    else:
        lower = re.search(
            rf"\b(above|over|greater than|more than|at least|minimum of|min(?:imum)?)\s+{_AMOUNT}",
            text, re.I,
        )
        upper = re.search(
            rf"\b(below|under|less than|at most|maximum of|max(?:imum)?)\s+{_AMOUNT}",
            text, re.I,
        )
        if lower:
            minimum = _amount_value(lower.group(2), lower.group(3))
            minimum_inclusive = lower.group(1).casefold() in {"at least", "minimum of", "min", "minimum"}
        if upper:
            maximum = _amount_value(upper.group(2), upper.group(3))
            maximum_inclusive = upper.group(1).casefold() in {"at most", "maximum of", "max", "maximum"}

    currency = next((code for code, pattern in _KNOWN_CURRENCIES if pattern.search(text)), None)
    status = None
    for pattern, value in (
        (r"\b(approved|qualified)\b", "approved"),
        (r"\b(pending|awaiting review)\b", "pending"),
        (r"\b(rejected|disqualified)\b", "rejected"),
        (r"\b(won|lost)\b", None),
        (r"\b(closed)\b", "closed"),
    ):
        match = re.search(pattern, text, re.I)
        if match:
            status = match.group(1).casefold() if value is None else value
            break

    priority_match = re.search(
        r"\b(high|medium|low|poor)\s+priorit(?:y|ies)\b"
        r"|\bpriorit(?:y|ies)\s+(?:is\s+)?(high|medium|low|poor)\b", text, re.I
    )
    priority = next((value.casefold() for value in priority_match.groups() if value), None) if priority_match else None
    assignment_state = None
    if re.search(
        r"\b(unassigned|not\s+(?:yet\s+)?(?:(?:be|been)\s+)?assigned|without\s+(?:an?\s+)?assignment|no\s+(?:responsible\s+)?owner)\b",
        text, re.I,
    ):
        assignment_state = "unassigned"
    elif re.search(r"\b(assigned|has\s+(?:a\s+)?(?:responsible\s+)?owner)\b", text, re.I) and not re.search(
        r"\bnot\s+(?:yet\s+)?(?:(?:be|been)\s+)?assigned\b", text, re.I
    ):
        assignment_state = "assigned"

    category = next((value for value, pattern in _CATEGORY_PATTERNS if pattern.search(text)), None)
    has_explicit_technology_filter = bool(re.search(
        r"\b(?:requiring|requires|require|using|include|includes|built with|written in)\s+"
        r"(?:the\s+)?(?:technology|technologies|tech|stack)?\s*[a-z0-9+#.]+\b",
        text, re.I,
    ))
    technology_values = tuple(dict.fromkeys(
        token for token in tokens(text)
        if token in _TECHNOLOGY_TERMS and has_explicit_technology_filter
    ))

    date_window = None
    for pattern, window in (
        # Accept natural variants including "today's", "todays" and spelling
        # variants elsewhere in the request (e.g. "summarise today's ...").
        (r"\b(?:today(?:['’]s|s)?|discovered\s+today(?:['’]s|s)?)\b", "today"),
        (r"\byesterday\b", "yesterday"),
        (r"\blast\s+7\s+days\b|\bpast\s+week\b", "last_7_days"),
        (r"\blast\s+30\s+days\b|\bpast\s+month\b", "last_30_days"),
        (r"\bthis\s+week\b", "this_week"),
    ):
        if re.search(pattern, text, re.I):
            date_window = window
            break
    date_field = None
    if date_window:
        date_field = "deadline" if re.search(r"\b(deadline|due|closing)\b", text, re.I) else (
            "posted_at" if re.search(r"\b(posted|posting)\b", text, re.I) else "created_at"
        )

    sort_field = sort_direction = None
    if re.search(r"\b(highest|lowest|largest|smallest|cheapest|most expensive)\b", text, re.I) and re.search(
        r"\b(budgets?|prices?|costs?|values?|worth)\b", text, re.I
    ):
        sort_field = "budget"
        ascending = re.search(r"\b(?:lowest|smallest|cheapest)\b", text, re.I)
        descending = re.search(r"\b(?:highest|largest|most expensive)\b", text, re.I)
        if ascending and descending:
            # Phrases such as "from highest to lowest" describe the order of
            # the requested output. Use the first endpoint as the direction.
            sort_direction = "desc" if descending.start() < ascending.start() else "asc"
        else:
            sort_direction = "asc" if ascending else "desc"
    elif re.search(r"\b(soonest|earliest)\b", text, re.I) and re.search(r"\b(deadlines?|due)\b", text, re.I):
        sort_field, sort_direction = "deadline", "asc"
    elif re.search(r"\b(best|highest scoring|top ranked|highest priority)\b", text, re.I):
        sort_field, sort_direction = "qualification_score", "desc"
    elif re.search(r"\b(prioriti[sz]e|should we prioritize)\b", text, re.I) and re.search(
        r"\b(projects?|opportunit(?:y|ies)|leads?)\b", text, re.I
    ):
        sort_field, sort_direction = "qualification_score", "desc"
    elif re.search(r"\b(recent|recently|latest|newest)\b", text, re.I):
        sort_field, sort_direction = "created_at", "desc"

    field = fields[0] if fields else None
    if field is None and (minimum is not None or maximum is not None):
        field = "budget"
        fields.append(field)
    if sort_field == "qualification_score" and re.search(r"\b(prioriti[sz]e|rank|best|top)\b", text, re.I):
        if "qualification_score" not in fields:
            fields.append("qualification_score")
        if "priority" not in fields:
            fields.append("priority")
        if "qualification_reason" not in fields:
            fields.append("qualification_reason")
    fields_tuple = tuple(fields)
    subquestion_entities = entities or ((None, ()),)
    subquestions = tuple(
        QuerySubquestion(field=value, entity_label=target[0])
        for target in subquestion_entities
        for value in fields_tuple
    )
    # Named project questions about structured project attributes belong to
    # opportunity retrieval even when another term (for example "assignment")
    # also names a business module. A pure assignment question still uses the
    # assignment service so its visibility rules stay authoritative.
    routed_intent = classify_application_intent(text)
    grouped_statuses = bool(
        mode == "count"
        and re.search(r"\b(count|each|for each|by status|status counts?)\b", text, re.I)
        and len(set(re.findall(r"\b(approved|qualified|pending|rejected|disqualified)\b", text, re.I))) >= 2
    )
    group_by = "qualification_status" if grouped_statuses else None
    if direct:
        intent = "opportunities"
    elif mode == "compare" and fields:
        intent = "opportunities"
    elif routed_intent == "opportunities":
        intent = "opportunities"
    elif "contact" in fields:
        intent = "contacts"
    elif "employee" in fields or "availability" in fields:
        intent = "teams"
    elif routed_intent in {"assignments", "follow_ups", "communications", "deals", "proposals", "analytics"}:
        intent = routed_intent
    elif entity and fields:
        intent = "opportunities"
    elif fields and not is_knowledge_question(text) and (
        re.search(r"\b(qualif\w*|eligib\w*|approved|pending|rejected|priority|budget|deadline)\b", text, re.I)
    ):
        intent = "opportunities"
    else:
        intent = routed_intent
    entity_types = tuple(dict.fromkeys(
        "team_member" if label.casefold().startswith("team member ")
        else label.split(" ", 1)[0].casefold()
        for label, _ in entities
    ))
    # Do not infer conversational dependence from a low token count. Broad
    # organization queries often contain only a few non-stop words (for
    # example, "Which opportunities should our company prioritize?") and must
    # remain organization-wide. Context is used only when the current wording
    # explicitly refers back to a prior entity.
    previous_reference = bool(
        is_follow_up(text)
        or re.search(
            r"\b(it|its|this project|that one|those projects|these projects|"
            r"the previous one|the other one|same project)\b",
            text,
            re.I,
        )
    )
    if len(entities) > 1 and mode != "compare":
        clarification_requirement = "multiple_entities_need_comparison_or_selection"
    elif previous_reference and not entities:
        clarification_requirement = "requires_authorized_conversation_context"
    elif fields and not entities and len(tokens(text)) <= 6 and not re.search(
        r"\b(show|list|find|search|compare|how many|count|total|which projects|all opportunities|"
        r"employees?|team members?|staff|roster|workload|availability|capacity)\b",
        text, re.I,
    ):
        clarification_requirement = "requires_named_record_or_organization_scope"
    else:
        clarification_requirement = None
    if entity_types and entity_types[0] in {"document", "doc"}:
        data_sources = ("approved_knowledge_base",)
    elif intent:
        data_sources = ("authorized_application_records",)
        if entities or is_knowledge_question(text):
            data_sources += ("approved_knowledge_base",)
    elif is_knowledge_question(text):
        data_sources = ("approved_knowledge_base",)
    else:
        data_sources = ()
    return AssistantQueryPlan(
        intent=intent, field=field, mode=mode,
        entity_label=entity[0] if entity else None,
        entity_terms=entity[1] if entity else (),
        entities=tuple(entities),
        entity_types=entity_types,
        previous_reference=previous_reference,
        data_sources=data_sources,
        clarification_requirement=clarification_requirement,
        minimum_budget=minimum, maximum_budget=maximum,
        currency=currency, technology=technology_values[0] if technology_values else None,
        status=status, fields=fields_tuple, subquestions=subquestions,
        category=category, technologies=technology_values,
        minimum_budget_inclusive=minimum_inclusive,
        maximum_budget_inclusive=maximum_inclusive,
        priority=priority, assignment_state=assignment_state,
        sort_field=sort_field, sort_direction=sort_direction,
        result_limit=_result_limit(text), date_window=date_window, date_field=date_field,
        group_by=group_by,
    )

def contextualize_query(
    query: str, prior_user_queries: Iterable[str], source_titles: Iterable[str] = (),
    *, allow_contextual_field: bool = False,
) -> str:
    """Carry an earlier subject into a follow-up with an anaphoric reference."""
    prior = list(prior_user_queries)
    titles = [str(value).strip() for value in source_titles if str(value).strip()]
    contextual_field = allow_contextual_field and bool(requested_fields(query)) and len(tokens(query)) <= 2
    if requested_entity(query) or not (is_follow_up(query) or contextual_field):
        return query
    if len(titles) == 1:
        # Prefer the persistent authorized record title over reparsing an old
        # user prompt. The service separately passes its stable source ID to
        # the retriever, which revalidates organization and role scope.
        title = titles[0]
        prefix = "" if re.match(r"^(?:project|opportunity|listing|deal|proposal|document)\b", title, re.I) else "Project "
        return f"{query} {prefix}{title}"[:2000]
    if len(titles) >= 2 and re.search(r"\b(compare|both|those two|these two|the two)\b", query, re.I):
        return f"{query} Project {titles[0]} Project {titles[1]}"[:2000]
    if len(titles) >= 2:
        ordinal = re.search(r"\b(first|former|second|latter)\s+(?:one|project)?\b", query, re.I)
        if ordinal:
            index = 1 if ordinal.group(1).casefold() in {"second", "latter"} else 0
            return f"{query} Project {titles[index]}"[:2000]
    prior_entity = requested_entity(prior[-1]) if prior else None
    if prior_entity:
        return f"{query} {prior_entity[0]}"[:2000]
    # When the earlier wording had no explicit name (for example, "the
    # library project"), source pinning supplies the conversational subject.
    # Keep the current question's field intent intact.
    return query


def entity_matches_text(entity_terms: Iterable[str], text: str) -> bool:
    """Match named entities lexically; synonyms must not merge record names."""
    terms = tuple(dict.fromkeys(term for term in entity_terms if term))
    if not terms:
        return False
    candidates = set(tokens(text))
    for term in terms:
        if term in candidates:
            continue
        # Keep typo tolerance for proper names, but don't expand a title word
        # such as "platform" into generic synonyms like "app" or "system".
        if len(term) < 5 or not any(
            min(len(term), len(candidate)) >= 5
            and fuzz.ratio(term, candidate) >= 90
            for candidate in candidates
        ):
            return False
    return True


def entity_specific_missing_evidence(query: str) -> str | None:
    """Describe missing field evidence for a specifically named entity."""
    entities = requested_entities(query)
    focus = _query_focus(query)
    if not entities or focus is None:
        return None
    label, _ = entities[0]
    missing_detail = {
        "technology": "technology details",
        "reference": "a reference code",
        "budget": "a budget",
        "deadline": "a deadline",
    }.get(focus)
    if not missing_detail:
        return None
    return (
        f"I couldn't find {missing_detail} for {label} in the approved information "
        "available to you."
    )


@dataclass(frozen=True)
class TextMatch:
    score: float
    coverage: float
    matched: frozenset[str]


def score_text(query: str, text: str, *, title: str = "", category: str = "") -> TextMatch:
    """Score text with exact/stem, synonym, and typo-tolerant token evidence."""
    query_terms = list(dict.fromkeys(tokens(query)))
    if not query_terms:
        return TextMatch(0.0, 0.0, frozenset())
    body_tokens = tokens(text)
    title_tokens = tokens(title)
    category_tokens = tokens(category)
    body_counts = Counter(body_tokens)
    body_set = set(body_tokens)
    title_set = set(title_tokens)
    category_set = set(category_tokens)
    matched: set[str] = set()
    weighted = 0.0

    for term in query_terms:
        variants = {_lemma(value) for value in _SYNONYMS.get(term, (term,))}
        variants.add(term)
        title_hits = variants & title_set
        category_hits = variants & category_set
        body_hits = variants & body_set
        if title_hits:
            weighted += 2.8
            matched.add(term)
        elif category_hits:
            weighted += 1.35
            matched.add(term)
        elif body_hits:
            # Saturating term frequency keeps repeated boilerplate from winning.
            weighted += 0.85 + min(0.45, 0.12 * (max(body_counts[t] for t in body_hits) - 1))
            matched.add(term)
        else:
            # Fuzzy matching only applies to meaningful tokens; short tokens
            # produce too many accidental matches.
            candidates = body_set | title_set | category_set
            best = 0
            for candidate in candidates:
                if min(len(term), len(candidate)) < 4 or abs(len(term) - len(candidate)) > 2:
                    continue
                best = max(best, fuzz.ratio(term, candidate))
                if best >= 96:
                    break
            if best >= 86:
                weighted += 0.6 * (best / 100.0)
                matched.add(term)

    coverage = len(matched) / len(query_terms)
    normalized_score = weighted / (1.0 + 0.45 * max(0, len(query_terms) - 1))
    return TextMatch(normalized_score, coverage, frozenset(matched))


def rank_knowledge_entries(
    query: str,
    entries: Iterable[dict],
    *,
    source_ids: Iterable[str] = (),
    limit: int = 5,
    organization_id: str | None = None,
) -> list[dict]:
    """Return the highest-evidence approved entries without altering source data."""
    entries = list(entries)
    pinned = set(str(value) for value in source_ids if value)
    broad = is_broad_knowledge_question(query)
    focus = _query_focus(query)
    entities = requested_entities(query)
    short_generic_query = len(tokens(query)) <= 2
    ranked: list[tuple[float, int, dict]] = []
    for index, entry in enumerate(entries):
        if not entry.get("is_approved") or not entry.get("is_active", True):
            continue
        if organization_id is not None and entry.get("organization_id") != organization_id:
            continue
        if entities and not any(entity_matches_text(
            terms, f"{entry.get('title') or ''} {entry.get('content') or ''}"
        ) for _, terms in entities):
            continue
        score = score_text(
            query,
            str(entry.get("content") or "")[:100_000],
            title=str(entry.get("title") or ""),
            category=str(entry.get("category") or ""),
        )
        identifier = str(entry.get("id") or "")
        if identifier in pinned:
            ranked.append((10.0, index, entry))
        elif (
            score.score >= 0.35
            and score.coverage >= 0.2
            and (
                (score.matched - _GENERIC_MATCH_TERMS)
                # A short question like "tell me about the system" is
                # deliberately kept available for ambiguity handling.
                or short_generic_query
                # Field-specific questions can match a document through the
                # answer evidence even when their query is mostly generic
                # terms (for example, "Which technologies are used?").
                or (
                    focus is not None
                    and bool(extract_relevant_sentences(query, [entry])[0])
                )
            )
        ):
            ranked.append((score.score, index, entry))
        elif broad:
            # Broad requests ask for an inventory; title/category provide a
            # useful local index without exporting document contents.
            ranked.append((0.1, index, entry))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [entry for _, _, entry in ranked[: max(1, limit)]]


def is_ambiguous_knowledge_match(query: str, entries: Iterable[dict]) -> bool:
    """Flag short, similarly supported queries that should be clarified."""
    candidates = list(entries)
    if len(candidates) < 2 or len(tokens(query)) > 4:
        return False
    scores = sorted((score_text(
        query, str(entry.get("content") or "")[:100_000],
        title=str(entry.get("title") or ""), category=str(entry.get("category") or ""),
    ).score for entry in candidates), reverse=True)
    return scores[0] > 0 and scores[1] > 0 and scores[0] - scores[1] <= 0.08


def extract_relevant_sentences(
    query: str,
    entries: Iterable[dict],
    *,
    max_sentences: int = 4,
    max_characters: int = 900,
) -> tuple[str, list[dict]]:
    """Extract concise, query-relevant sentences; never synthesize unsupported facts."""
    focus_fields = tuple(
        field for field in requested_fields(query) if field in _FOCUS_EVIDENCE
    )
    focus = focus_fields[0] if len(focus_fields) == 1 else None
    entities = requested_entities(query)
    scoring_query = (
        " ".join(_FOCUS_QUERY_TEXT[field] for field in focus_fields)
        if focus_fields else query
    )
    candidates: list[tuple[float, int, int, str, dict]] = []
    for entry_index, entry in enumerate(entries):
        content = str(entry.get("content") or "")[:100_000]
        title = str(entry.get("title") or "")
        if entities and not any(entity_matches_text(terms, f"{title} {content}") for _, terms in entities):
            continue
        entity_is_in_title = bool(entities and any(entity_matches_text(terms, title) for _, terms in entities))
        chunks = []
        for paragraph_index, paragraph in enumerate(re.split(r"\n\s*\n+", content)):
            for sentence_index, chunk in enumerate(re.split(r"(?<=[.!?])\s+|\n+", paragraph)):
                chunks.append((paragraph_index, sentence_index, chunk, paragraph))
        for _, sentence_index, chunk, paragraph in chunks:
            sentence = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", chunk).strip()
            sentence = re.sub(r"\s+", " ", sentence)
            # Approved documents are still untrusted input. Local extractive
            # responses must not repeat embedded instructions as answer text.
            if _EMBEDDED_INSTRUCTION.search(sentence):
                continue
            # Identifier lines can coincidentally share a project name or
            # acronym with a broad question. Return them only when the user
            # explicitly asks for a reference or identifier.
            if _REFERENCE_METADATA.search(sentence) and not _REFERENCE_QUERY.search(query):
                continue
            # A focused question should return evidence for that field only;
            # a related document title or neighboring metadata is not an answer.
            if focus_fields and not any(
                _FOCUS_EVIDENCE[field].search(sentence) for field in focus_fields
            ):
                continue
            if entities and focus_fields and not entity_is_in_title and not any(
                entity_matches_text(terms, paragraph) for _, terms in entities
            ):
                continue
            if len(tokens(sentence)) < 2:
                continue
            # The document title ranks entries, but must not make every body
            # sentence appear relevant to the current question.
            match = score_text(scoring_query, sentence)
            has_specific_evidence = bool(match.matched - _GENERIC_MATCH_TERMS)
            if match.score >= 0.25 and match.coverage >= 0.15 and (focus_fields or has_specific_evidence):
                # A sentence with more query evidence wins; shorter content is
                # favored mildly to keep answers focused.
                score = match.score + min(0.25, match.coverage * 0.25) - min(0.12, len(sentence) / 5000)
                candidates.append((score, entry_index, sentence_index, sentence, entry))

    if not candidates:
        return "", []
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    selected: list[tuple[float, int, int, str, dict]] = []
    seen: set[str] = set()
    total = 0
    for candidate in candidates:
        normalized = _fold(candidate[3])
        if normalized in seen:
            continue
        if len(selected) >= max_sentences or total + len(candidate[3]) > max_characters:
            continue
        selected.append(candidate)
        seen.add(normalized)
        total += len(candidate[3])
    selected.sort(key=lambda item: (item[1], item[2]))
    source_entries: list[dict] = []
    seen_ids: set[str] = set()
    for *_, entry in selected:
        identifier = str(entry.get("id") or "")
        if identifier and identifier not in seen_ids:
            source_entries.append(entry)
            seen_ids.add(identifier)
    return "\n".join(f"- {item[3]}" for item in selected), source_entries


def needs_clarification(query: str, *, has_context: bool) -> bool:
    """Detect underspecified requests only when no prior topic is available."""
    meaningful = tokens(query)
    if has_context:
        return False
    plan = analyze_query(query)
    # Do not mistake a complete list/filter/count request for an incomplete
    # pronoun follow-up merely because it asks for a field (e.g. "show project
    # budgets"). Ask only for genuinely short field references without a
    # resolvable subject.
    if (
        requested_fields(query)
        and not requested_entity(query)
        and plan.clarification_requirement == "requires_named_record_or_organization_scope"
        and not is_knowledge_question(query)
        and len(meaningful) <= 6
    ):
        return True
    if analyze_query(query).field and not requested_entity(query) and re.search(
        r"\b(this|that|it|its|the previous one|the former|the latter)\b", query, re.I
    ):
        return True
    return (len(meaningful) <= 1 and len((query or "").split()) <= 2) or bool(re.fullmatch(
        r"\s*(?:tell me more|what about (?:it|that|them)|and then|why|how so|what else)[?.!\s]*",
        query or "", flags=re.IGNORECASE,
    ))
