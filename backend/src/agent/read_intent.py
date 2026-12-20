"""Protect clear read-only requests from unrelated model actions."""

import re


def explicit_read_only(text):
    return bool(re.search(
        r"\b(?:read[- ]only|without\s+(?:changing|modifying|updating|"
        r"creating|deleting|altering|making changes)|"
        r"(?:do not|don't|never)\s+(?:change|modify|update|create|"
        r"delete|alter|send|execute))\b",
        text, re.I,
    ))


def protected_read_action(text):
    normalized = " ".join(text.strip().split())

    if re.fullmatch(
        r"(?:please\s+)?(?:show(?: me)?|list|display|give me)\s+"
        r"(?:all\s+)?(?:the\s+)?"
        r"(?:(?:pending|approved|qualified|rejected|"
        r"unqualified|disqualified)\s+)?"
        r"(?:saved\s+)?"
        r"(?:projects?|opportunity|opportunities|leads?)"
        r"(?:\s+please)?[.!?]?",
        normalized, re.I,
    ):
        return "opportunities.search"

    if (
        explicit_read_only(normalized)
        and re.search(r"\b(?:business pipeline|business performance|business summary)\b",
                      normalized, re.I)
        and re.search(r"\b(?:review|summarize|summarise|analyze|analyse|recommend)\b",
                      normalized, re.I)
    ):
        return "analytics.business_summary"

    return None
