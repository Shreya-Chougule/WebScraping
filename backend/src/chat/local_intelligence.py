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
    r"\b(it|they|them|that|those|these|the same|what about|and what|which one|"
    r"more about|how about|also|another detail|what else)\b", re.IGNORECASE,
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
    ("budget", re.compile(r"\b(budget|price|pricing|cost|fee|currency|amount|rate)\b", re.I)),
    ("deadline", re.compile(r"\b(deadline|due\s+date|delivery\s+date|closing\s+date|timeline)\b", re.I)),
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
    "budget": re.compile(r"\b(budget|price|pricing|cost|fee|currency|amount|rate|\$|€|£)\b", re.I),
    "deadline": re.compile(r"\b(deadline|due\s+date|delivery\s+date|closing\s+date|timeline|due\s+by)\b", re.I),
}
_FOCUS_QUERY_TEXT = {
    "technology": "technology stack tools frameworks programming languages implementation",
    "reference": "project reference code identifier",
    "budget": "budget price cost fee currency amount rate",
    "deadline": "deadline due date delivery date closing timeline",
}


def _query_focus(query: str) -> str | None:
    for focus, pattern in _QUERY_FOCUS_PATTERNS:
        if pattern.search(query or ""):
            return focus
    return None

_APPLICATION_INTENT_PATTERNS = (
    ("assignments", re.compile(r"\b(assignments?|assigned|allocation|allocated|workload|capacity|who owns|responsible for|my work)\b", re.I)),
    ("follow_ups", re.compile(r"\b(follow[- ]?ups?|reminders?|escalations?|next steps?|check back)\b", re.I)),
    ("communications", re.compile(r"\b(outreach|communications?|message history|email history|client conversations?)\b", re.I)),
    ("proposals", re.compile(r"\b(proposals?|negotiations?|counteroffers?|offers? sent)\b", re.I)),
    ("deals", re.compile(r"\b(deals?|sales funnel|sales pipeline|closing pipeline)\b", re.I)),
    ("analytics", re.compile(r"\b(analytics|dashboard|business metrics?|performance summary|pipeline summary)\b", re.I)),
    ("opportunities", re.compile(r"\b(projects?|opportunit(?:y|ies)|qualified leads?|freelance listings?|job postings?|new work)\b", re.I)),
    ("contacts", re.compile(r"\b(contacts?|client directory|customer records?)\b", re.I)),
    ("notifications", re.compile(r"\b(notifications?|alerts?)\b", re.I)),
    ("teams", re.compile(r"\b(team members?|employees?|staff roster|team structure)\b", re.I)),
)
_APPLICATION_SEARCH_NOISE = frozenset({
    "project", "opportunity", "lead", "listing", "posting", "deal", "pipeline",
    "assignment", "assign", "follow", "reminder", "escalation", "communication",
    "outreach", "proposal", "negotiation", "analytics", "dashboard", "metric",
    "contact", "notification", "team", "member", "employee", "staff",
    "show", "find", "list", "get", "tell", "give", "what", "which", "where",
    "who", "how", "status", "state", "current", "recent", "latest", "newest",
    "open", "closed", "available", "my", "our", "organization", "company",
    "freelance", "use", "using", "require", "required", "technology", "tech",
})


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
    return bool(_FOLLOW_UP.search(query or ""))


def is_knowledge_question(query: str) -> bool:
    """Identify explicit internal-knowledge intent so it never falls to Gemini."""
    return bool(_KNOWLEDGE_INTENT.search(query or ""))


def is_broad_knowledge_question(query: str) -> bool:
    return bool(_BROAD_KNOWLEDGE.search(query or ""))


def classify_application_intent(query: str) -> str | None:
    """Recognize supported business concepts expressed in common language."""
    for intent, pattern in _APPLICATION_INTENT_PATTERNS:
        if pattern.search(query or ""):
            return intent
    return None


def application_search_query(query: str) -> str:
    """Keep user-supplied subject terms while removing business-intent wording."""
    return " ".join(token for token in tokens(query) if token not in _APPLICATION_SEARCH_NOISE)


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
    short_generic_query = len(tokens(query)) <= 2
    ranked: list[tuple[float, int, dict]] = []
    for index, entry in enumerate(entries):
        if not entry.get("is_approved") or not entry.get("is_active", True):
            continue
        if organization_id is not None and entry.get("organization_id") != organization_id:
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
    focus = _query_focus(query)
    scoring_query = _FOCUS_QUERY_TEXT.get(focus, query)
    candidates: list[tuple[float, int, int, str, dict]] = []
    for entry_index, entry in enumerate(entries):
        content = str(entry.get("content") or "")[:100_000]
        chunks = re.split(r"(?<=[.!?])\s+|\n+", content)
        for sentence_index, chunk in enumerate(chunks):
            sentence = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", chunk).strip()
            sentence = re.sub(r"\s+", " ", sentence)
            # Approved documents are still untrusted input. Local extractive
            # responses must not repeat embedded instructions as answer text.
            if _EMBEDDED_INSTRUCTION.search(sentence):
                continue
            # A focused question should return evidence for that field only;
            # a related document title or neighboring metadata is not an answer.
            if focus and not _FOCUS_EVIDENCE[focus].search(sentence):
                continue
            if len(tokens(sentence)) < 2:
                continue
            # The document title ranks entries, but must not make every body
            # sentence appear relevant to the current question.
            match = score_text(scoring_query, sentence)
            has_specific_evidence = bool(match.matched - _GENERIC_MATCH_TERMS)
            if match.score >= 0.25 and match.coverage >= 0.15 and (focus or has_specific_evidence):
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
    return (len(meaningful) <= 1 and len((query or "").split()) <= 2) or bool(re.fullmatch(
        r"\s*(?:tell me more|what about (?:it|that|them)|and then|why|how so|what else)[?.!\s]*",
        query or "", flags=re.IGNORECASE,
    ))
