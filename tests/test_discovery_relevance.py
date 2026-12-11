from src.platforms.relevance import evaluate_company_relevance


def test_clear_service_deliverable_is_relevant_without_budget_or_configuration():
    result = evaluate_company_relevance({
        "title": "Build an AI chatbot for customer support",
        "description": "Develop an AI bot and integrate it with the existing help desk.",
        "budget": None,
        "required_technologies": [],
    })
    assert result["status"] == "relevant"
    assert "ai_agents_chatbots" in result["matched_services"]


def test_irrelevant_academic_hardware_and_content_listings_remain_labeled_downstream():
    cases = [
        {"title": "PhD thesis assistance in machine learning", "description": "Help with a thesis assignment."},
        {"title": "IC model testing", "description": "Test an integrated circuit design."},
        {"title": "Write cooking blog articles", "description": "Create recipe content."},
        {"title": "Sales specialist needed", "description": "Generate leads for a website development company."},
    ]
    for project in cases:
        assert evaluate_company_relevance(project)["status"] == "irrelevant"


def test_ambiguous_listing_is_pending_not_discarded_or_qualified():
    result = evaluate_company_relevance({
        "title": "Python specialist needed",
        "description": "Client details and deliverables are not provided.",
        "budget": None,
        "required_technologies": ["Python"],
    })
    assert result["status"] == "pending"
    assert result["matched_services"] == []
