from backend.src.agent.read_intent import (
    protected_read_action, explicit_read_only
)
from backend.src.chat.context_budget import (
    compare_budgets, comparison_direction
)


def project(identifier, budget, currency="USD", org="org-1"):
    return {
        "id": identifier,
        "title": identifier,
        "organization_id": org,
        "budget": budget,
        "currency": currency,
    }


def test_pending_projects_read():
    assert protected_read_action(
        "Show me all pending projects."
    ) == "opportunities.search"


def test_explicit_business_review():
    query = (
        "Review our business pipeline and recommend what "
        "we should focus on next without changing any records."
    )
    assert explicit_read_only(query)
    assert protected_read_action(query) == "analytics.business_summary"


def test_mutation_not_treated_as_plain_read():
    assert protected_read_action(
        "Show pending projects and assign them."
    ) is None


def test_highest_budget():
    assert comparison_direction(
        "Which of these has the highest budget?"
    ) == "max"
    answer, rows = compare_budgets(
        [project("A", 263), project("B", 250), project("C", 60)],
        ["A", "B", "C"], "org-1", "max"
    )
    assert "263" in answer
    assert [row["id"] for row in rows] == ["A"]


def test_lowest_and_ties():
    answer, rows = compare_budgets(
        [project("A", 10), project("B", 10), project("C", 30)],
        ["A", "B", "C"], "org-1", "min"
    )
    assert "tie" in answer
    assert len(rows) == 2


def test_mixed_currencies():
    _, rows = compare_budgets(
        [project("A", 10), project("B", 1000, "INR")],
        ["A", "B"], "org-1", "max"
    )
    assert not rows


def test_missing_amount():
    _, rows = compare_budgets(
        [project("A", None), project("B", 10)],
        ["A", "B"], "org-1", "max"
    )
    assert not rows


def test_missing_record():
    _, rows = compare_budgets(
        [project("A", 10)], ["A", "B"], "org-1", "max"
    )
    assert not rows


def test_cross_organization_access_denied():
    _, rows = compare_budgets(
        [project("A", 10), project("B", 1000, org="org-2")],
        ["A", "B"], "org-1", "max"
    )
    assert not rows


def test_organization_qualification_report_routes_to_analytics():
    assert protected_read_action(
        "Provide a read-only qualification status report for all opportunities in my organization."
    ) == "analytics.business_summary"


def test_qualification_count_question_routes_to_analytics():
    assert protected_read_action(
        "How many opportunities are pending qualification?"
    ) == "analytics.business_summary"
