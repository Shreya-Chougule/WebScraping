import json

from backend.src.chat.provider import GenerationResult
from backend.src.platforms.qualification import APPROVED_WEIGHTS, evaluate_opportunity
from backend.src.platforms.qualification_semantics import suggest_services_with_provider


class StubSemanticProvider:
    is_available = True

    def __init__(self, answer=None, error=None):
        self.answer = answer
        self.error = error
        self.context = None

    def generate(self, context):
        self.context = context
        if self.error:
            raise self.error
        return GenerationResult(answer=self.answer)


def _project():
    return {
        "title": "Python project",
        "description": "Seeking a Python helper for processing information and daily operations.",
        "original_url": "https://www.truelancer.com/freelance-project/synthetic-semantic",
    }


def _config():
    return {
        "version": 2,
        "enabled": True,
        "commercial_scoring_weights": dict(APPROVED_WEIGHTS),
        "mandatory_eligibility_rules": {
            "allowed_services": ["custom_software", "ai_ml", "web_development", "mobile_applications", "saas_development", "ui_ux"],
            "minimum_description_chars": 40,
            "reject_expired": True,
            "priority_bands": {"high": 80, "medium": 65, "low": 50},
            "minimum_qualification_score": 65,
        },
    }


def test_semantic_service_suggestion_requires_exact_source_quote_and_is_non_authoritative():
    project = _project()
    quote = "Python helper for processing information and daily operations"
    provider = StubSemanticProvider(json.dumps({"matches": [{"service": "custom_software", "quote": quote}]}))
    result = suggest_services_with_provider(project, provider, allowed_services=["custom_software"])
    assert result["status"] == "suggestions"
    assert result["suggestions"] == [{"service": "custom_software", "source_quote": quote}]
    assert "untrusted data" in provider.context.user_message
    decision = evaluate_opportunity(project, _config(), semantic_assessment=result)
    assert decision["eligibility"]["status"] == "pending"
    assert decision["qualification"]["status"] == "pending"
    assert decision["semantic_review"]["suggestions"] == result["suggestions"]


def test_semantic_hallucinated_quote_is_rejected():
    provider = StubSemanticProvider(json.dumps({
        "matches": [{"service": "custom_software", "quote": "We have a large enterprise CRM budget"}]
    }))
    result = suggest_services_with_provider(_project(), provider, allowed_services=["custom_software"])
    assert result["status"] == "unavailable"
    assert result["suggestions"] == []


def test_semantic_invalid_json_and_provider_failure_fall_back_without_claims():
    invalid = suggest_services_with_provider(
        _project(), StubSemanticProvider("not-json"), allowed_services=["custom_software"]
    )
    failed = suggest_services_with_provider(
        _project(), StubSemanticProvider(error=RuntimeError("synthetic provider failure")),
        allowed_services=["custom_software"],
    )
    assert invalid["status"] == failed["status"] == "unavailable"
    assert invalid["suggestions"] == failed["suggestions"] == []
    assert "synthetic provider failure" not in failed["reason"]


def test_semantic_provider_missing_or_disallowed_category_is_rejected():
    assert suggest_services_with_provider(_project(), None, allowed_services=["custom_software"])["status"] == "unavailable"
    provider = StubSemanticProvider(json.dumps({
        "matches": [{"service": "ai_ml", "quote": "Python helper for processing information"}]
    }))
    result = suggest_services_with_provider(_project(), provider, allowed_services=["custom_software"])
    assert result["status"] == "unavailable"
