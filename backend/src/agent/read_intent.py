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


def explicit_workflow_preview(text):
    """True only when a plan/preview is requested and execution is expressly denied."""
    preview = bool(re.search(r"\b(?:preview|dry[- ]run|plan only|proposed plan)\b", text, re.I))
    no_execution = bool(re.search(
        r"\b(?:do not|don't|never|without)\s+(?:actually\s+)?"
        r"(?:execute|run|perform|start|launch)\b|"
        r"\bno\s+(?:actions?|steps?|workflow)\s+(?:should\s+be\s+)?(?:executed|run|started)\b",
        text, re.I,
    ))
    return preview and no_execution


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

    aggregate_report = bool(
        re.search(r"\b(report|summary|summarize|counts?|breakdown|how many|statistics)\b", normalized, re.I)
        and re.search(r"\b(qualification|evaluations?)\b", normalized, re.I)
        and re.search(r"\b(opportunities|projects|leads|organization|organisation)\b", normalized, re.I)
    )

    if aggregate_report and (
        explicit_read_only(normalized)
        or not re.search(r"\b(evaluate|approve|reject|assign|execute|modify|delete|update|change|send)\b", normalized, re.I)
    ):
        return "analytics.business_summary"

    if (
        explicit_read_only(normalized)
        and re.search(r"\b(?:business pipeline|business performance|business summary)\b",
                      normalized, re.I)
        and re.search(r"\b(?:review|summarize|summarise|analyze|analyse|recommend)\b",
                      normalized, re.I)
    ):
        return "analytics.business_summary"

    return None
