from datetime import date, timedelta

import pytest

from backend.src.platforms.qualification import (
    APPROVED_WEIGHTS,
    QualificationConfigurationError,
    evaluate_opportunity,
    summarize_commercial_score,
    validate_qualification_config,
)


def _config(**updates):
    result = {
        "version": 3,
        "enabled": True,
        "commercial_scoring_weights": dict(APPROVED_WEIGHTS),
        "mandatory_eligibility_rules": {
            "allowed_services": ["web_development", "mobile_applications", "custom_software", "saas_development", "ai_ml", "ui_ux"],
            "minimum_description_chars": 40,
            "reject_expired": True,
            "priority_bands": {"high": 80, "medium": 65, "low": 50},
            "minimum_qualification_score": 65,
        },
    }
    result.update(updates)
    return result


def _project(**updates):
    result = {
        "title": "Build a booking web application",
        "description": "Develop a customer booking application with an admin workflow and clear scope.",
        "original_url": "https://www.truelancer.com/freelance-project/synthetic-project",
        "required_technologies": ["React", "Python"],
        "project_type": "Web application",
        "category": "Software",
        "deadline": (date.today() + timedelta(days=30)).isoformat(),
        "budget": None,
        "currency": None,
    }
    result.update(updates)
    return result


def test_missing_or_disabled_configuration_never_qualifies():
    decision = evaluate_opportunity(_project(), None)
    assert decision["eligibility"]["status"] == "pending"
    assert decision["qualification"]["status"] == "pending"
    assert decision["qualification"]["score"] is None
    assert all(item["score"] is None for item in decision["criteria"].values())
    disabled = evaluate_opportunity(_project(), _config(enabled=False))
    assert disabled["qualification"]["status"] == "pending"
    assert disabled["qualification"]["score"] is None


def test_evaluator_scores_supported_business_outcome_separately_from_classifier_confidence():
    project = _project(confidence_score=0.03)
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == "eligible"
    assert decision["criteria"]["service_fit"]["score"] == 80
    assert decision["criteria"]["technology_fit"]["score"] is None
    assert decision["qualification"]["config_version"] == 3
    assert decision["qualification"]["score"] is None
    assert decision["qualification"]["status"] == "pending"
    assert decision["criteria"]["client_quality"]["score"] is None
    assert decision["criteria"]["commercial_potential"]["score"] is None


def test_technical_keywords_without_business_outcome_do_not_qualify():
    project = _project(title="React Python developer", description="React and Python technologies.")
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == "pending"
    assert decision["qualification"]["score"] is None
    assert any("needs manual review" in reason for reason in decision["eligibility"]["reasons"])


def test_unrelated_business_scope_and_expired_deadline_are_ineligible():
    unrelated = evaluate_opportunity(
        _project(title="Build a residential roof", description="Develop a home roofing project with a detailed scope."),
        _config(),
    )
    assert unrelated["eligibility"]["status"] == "ineligible"
    assert unrelated["qualification"]["status"] == "rejected"
    expired = evaluate_opportunity(
        _project(deadline=(date.today() - timedelta(days=1)).isoformat()), _config()
    )
    assert expired["eligibility"]["status"] == "ineligible"


def test_known_unavailable_listing_is_ineligible_and_unknown_availability_is_pending():
    unavailable = evaluate_opportunity(_project(is_available=False), _config())
    assert unavailable["eligibility"]["status"] == "ineligible"
    unknown = evaluate_opportunity(_project(availability="not-sure"), _config())
    assert unknown["eligibility"]["status"] == "pending"
    assert any("availability could not be validated" in reason for reason in unknown["eligibility"]["reasons"])


def test_missing_client_budget_market_and_engagement_evidence_remain_unknown():
    decision = evaluate_opportunity(_project(), _config())
    for criterion in ("commercial_potential", "client_quality", "market_potential", "engagement_potential"):
        assert decision["criteria"][criterion]["score"] is None
    assert decision["qualification"]["score"] is None


def test_configuration_requires_explicit_priority_and_minimum_thresholds():
    config = _config()
    del config["mandatory_eligibility_rules"]["priority_bands"]
    with pytest.raises(QualificationConfigurationError, match="Priority bands"):
        validate_qualification_config(config)


def test_configuration_requires_the_approved_weights_and_full_service_list():
    config = _config()
    config["commercial_scoring_weights"]["service_fit"] = 20
    with pytest.raises(QualificationConfigurationError, match="approved 100-point model"):
        validate_qualification_config(config)


def test_configuration_rejects_unrecognized_eligibility_rules():
    config = _config()
    config["mandatory_eligibility_rules"]["automatic_approval"] = True
    with pytest.raises(QualificationConfigurationError, match="supported configuration contract"):
        validate_qualification_config(config)


def test_configuration_cannot_disable_expired_project_rejection():
    config = _config()
    config["mandatory_eligibility_rules"]["reject_expired"] = False
    with pytest.raises(QualificationConfigurationError, match="must remain ineligible"):
        validate_qualification_config(config)


@pytest.mark.parametrize(
    ("criterion_value", "expected_priority", "expected_status"),
    [(80, "high", "approved"), (65, "medium", "approved"),
     (50, "low", "rejected"), (49, "poor", "rejected")],
)
def test_commercial_score_boundaries_use_configured_bands_and_threshold(
    criterion_value, expected_priority, expected_status
):
    summary = summarize_commercial_score(
        {name: criterion_value for name in APPROVED_WEIGHTS}, _config()
    )
    assert summary == {
        "score": criterion_value,
        "priority": expected_priority,
        "status": expected_status,
    }


def test_scoring_rejects_unknown_or_out_of_range_criterion_evidence():
    with pytest.raises(ValueError, match="known values"):
        summarize_commercial_score(
            {name: None for name in APPROVED_WEIGHTS}, _config()
        )
    invalid = {name: 50 for name in APPROVED_WEIGHTS}
    invalid["client_quality"] = 101
    with pytest.raises(ValueError, match="from 0 to 100"):
        summarize_commercial_score(invalid, _config())


@pytest.mark.parametrize("project,eligibility_status,qualification_status", [
    (_project(
        title="PhD thesis assistance on machine learning",
        description="Help write a doctoral thesis about machine learning research methods.",
    ), "ineligible", "rejected"),
    (_project(
        title="IC model testing",
        description="Test semiconductor integrated circuit models and report engineering results.",
    ), "ineligible", "rejected"),
])
def test_technical_or_academic_keywords_alone_do_not_establish_commercial_eligibility(
    project, eligibility_status, qualification_status
):
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == eligibility_status
    assert decision["qualification"]["status"] == qualification_status
    assert decision["qualification"]["score"] is None


@pytest.mark.parametrize("url", [
    "https://example.com/freelance-project/listing",
    "http://www.truelancer.com/freelance-project/listing",
    "https://www.truelancer.com.evil.invalid/freelance-project/listing",
    "https://www.truelancer.com/freelance-jobs/listing",
    "https://user:pass@www.truelancer.com/freelance-project/listing",
])
def test_noncanonical_or_untrusted_listing_urls_remain_pending(url):
    decision = evaluate_opportunity(_project(original_url=url), _config())
    assert decision["eligibility"]["status"] == "pending"
    assert any("canonical HTTPS Truelancer" in reason for reason in decision["eligibility"]["reasons"])
    assert decision["qualification"]["score"] is None


def test_parser_metrics_distinguish_invalid_records_missing_urls_and_duplicates():
    import json
    from src.truelancer_parser import parse_truelancer_html

    records = [
        {"title": "Build a web application", "description": "Develop a booking platform.",
         "link": "https://www.truelancer.com/freelance-project/one"},
        {"title": "Duplicate", "description": "Duplicate listing.",
         "link": "https://truelancer.com/freelance-project/one/"},
        {"title": "Missing URL", "description": "Project listing without an available link."},
        {"title": "Invalid URL", "description": "Project has an untrusted link.",
         "link": "https://example.invalid/freelance-project/x"},
        {"title": ""},
        None,
    ]
    document = '<script id="__NEXT_DATA__">' + json.dumps(
        {"props": {"pageProps": {"data": {"projects": {"data": records}}}}}
    ) + "</script>"
    metrics = {}
    projects = parse_truelancer_html(document, metrics=metrics)
    assert len(projects) == 3
    assert metrics == {
        "records_examined": 6,
        "skipped_duplicate_in_batch": 1,
        "skipped_missing_url": 1,
        "skipped_invalid_url": 1,
        "skipped_invalid_record": 2,
    }


def test_truelancer_fixture_is_evaluated_without_inventing_commercial_evidence():
    from pathlib import Path
    from src.truelancer_parser import parse_truelancer_file

    fixture = Path(__file__).resolve().parents[1] / "test_data" / "truelancer_listings.html"
    projects = parse_truelancer_file(str(fixture))
    assert len(projects) == 15

    decisions = [
        evaluate_opportunity({
            "title": item.title,
            "description": item.description,
            "original_url": item.original_url,
            "budget": item.budget,
            "currency": item.currency,
            "deadline": item.deadline,
            "required_technologies": item.technologies,
            "category": item.category,
        }, _config())
        for item in projects
    ]
    assert {result["eligibility"]["status"] for result in decisions} <= {
        "eligible", "ineligible", "pending"
    }
    assert any(result["eligibility"]["status"] == "ineligible" for result in decisions)
    assert any(result["eligibility"]["status"] == "pending" for result in decisions)
    assert all(result["qualification"]["score"] is None for result in decisions)
    assert all(result["criteria"]["client_quality"]["score"] is None for result in decisions)
    assert all(result["criteria"]["market_potential"]["score"] is None for result in decisions)


def test_all_fifteen_review_fixture_projects_are_screened_by_deliverable_not_keyword_alone():
    from pathlib import Path
    from src.truelancer_parser import parse_truelancer_file

    fixture = Path(__file__).resolve().parents[1] / "test_data" / "truelancer_listings.html"
    projects = parse_truelancer_file(str(fixture))
    expected = [
        "pending", "ineligible", "ineligible", "pending", "ineligible",
        "ineligible", "ineligible", "eligible", "ineligible", "ineligible",
        "eligible", "eligible", "ineligible", "ineligible", "ineligible",
    ]
    decisions = [
        evaluate_opportunity({
            "title": item.title, "description": item.description,
            "original_url": item.original_url, "budget": item.budget,
            "currency": item.currency, "deadline": item.deadline,
            "required_technologies": item.technologies, "category": item.category,
        }, _config())
        for item in projects
    ]
    assert [item["eligibility"]["status"] for item in decisions] == expected
    assert decisions[0]["qualification"]["recommendation"] == "review"
    assert "compliance review" in " ".join(decisions[0]["eligibility"]["reasons"])
    assert "custom_software" in decisions[7]["eligibility"]["matched_services"]
    assert decisions[7]["criteria"]["service_fit"]["score"] == 80
    assert "custom_software" in decisions[10]["eligibility"]["matched_services"]
    assert "ai_ml" in decisions[11]["eligibility"]["matched_services"]
    for decision in decisions:
        if decision["eligibility"]["status"] == "ineligible":
            assert decision["qualification"]["recommendation"] == "do_not_qualify"
            assert decision["criteria"]["service_fit"]["score"] is None
        assert decision["qualification"]["score"] is None


@pytest.mark.parametrize("project", [
    _project(title="Generative AI Trainer for Online Sessions", description="Conduct live data science and generative AI training sessions."),
    _project(title="Sales and Lead Generation Specialist", description="Generate leads and drive sales for our website development services."),
    _project(title="Remote Software Developer for Project Based Role", description="Join our team as a remote software developer for a project based role."),
    _project(title="PLC and HMI Engineer", description="Program Delta PLC and HMI hardware at industrial sites."),
    _project(title="PCB Prototype Design", description="Design printed circuit boards and test hardware prototypes."),
])
def test_training_sales_recruitment_and_hardware_roles_are_not_approved_from_service_words(project):
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == "ineligible"
    assert decision["qualification"]["recommendation"] == "do_not_qualify"
    assert decision["criteria"]["service_fit"]["score"] is None


@pytest.mark.parametrize("project,service", [
    (_project(title="Build an AI bot", description="Develop a support chatbot that automates customer intake and escalation."), "ai_ml"),
    (_project(title="Python software development", description="Develop a Python business system that automates invoice approval workflows."), "custom_software"),
    (_project(title="Mobile app developer", description="Developing an Android mobile application for field teams."), "mobile_applications"),
    (_project(title="Workflow automation", description="Automate a business workflow by integrating its API with an internal software system."), "custom_software"),
])
def test_eligibility_recognizes_requested_deliverables_and_grammatical_variants(project, service):
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == "eligible"
    assert service in decision["eligibility"]["matched_services"]
    assert decision["criteria"]["service_fit"]["score"] < 100


def test_ambiguous_technical_listing_needs_review_instead_of_keyword_rejection():
    decision = evaluate_opportunity(
        _project(title="Python specialist", description="Seeking help with a Python-based business process and related operations."),
        _config(),
    )
    assert decision["eligibility"]["status"] == "pending"
    assert decision["qualification"]["recommendation"] == "review"


@pytest.mark.parametrize("state", ["closed", "cancelled", "awarded", "expired"])
def test_closed_listing_remains_ineligible_even_when_service_matches(state):
    decision = evaluate_opportunity(_project(availability=state), _config())
    assert decision["eligibility"]["status"] == "ineligible"
    assert decision["qualification"]["status"] == "rejected"
    assert decision["criteria"]["feasibility"]["score"] is None


@pytest.mark.parametrize("deadline", ["not-a-date", "2026-02-31", "2026-12-08T25:99:00Z"])
def test_invalid_deadline_stays_pending_and_does_not_gain_feasibility_score(deadline):
    project = _project(deadline=deadline, verified_qualification_evidence={
        "feasibility": {"verified": True, "score": 95, "evidence": ["synthetic deadline review"],
                        "source_type": "scope_review", "source_reference": "synthetic-scope-1"},
    })
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == "pending"
    assert decision["criteria"]["feasibility"]["score"] is None


def test_expired_deadline_cannot_retain_positive_verified_feasibility_score():
    project = _project(
        deadline=(date.today() - timedelta(days=1)).isoformat(),
        verified_qualification_evidence={
            "feasibility": {"verified": True, "score": 95, "evidence": ["synthetic feasibility review"],
                            "source_type": "scope_review", "source_reference": "synthetic-scope-2"},
        },
    )
    decision = evaluate_opportunity(project, _config())
    assert decision["eligibility"]["status"] == "ineligible"
    assert decision["criteria"]["feasibility"]["score"] is None
    assert decision["qualification"]["recommendation"] == "do_not_qualify"


def _manual_evidence(criteria, *, score=70):
    return {
        name: {
            "score": score,
            "rationale": f"Reviewed source evidence supports the synthetic {name.replace('_', ' ')} assessment.",
            "source_type": "manual_analysis",
            "source_reference": f"synthetic-review-{name}",
        }
        for name in criteria
    }


def test_complete_evaluation_uses_verified_manual_evidence_and_returns_a_score():
    project = _project(
        title="Build AI chatbot for customer support",
        description="Develop an AI chatbot for customer support with ticket routing and a documented delivery scope.",
    )
    baseline = evaluate_opportunity(project, _config())
    assert baseline["eligibility"]["status"] == "eligible"
    missing = baseline["qualification"]["missing_evidence"]
    decision = evaluate_opportunity(
        project, _config(), evidence_completion=_manual_evidence(missing), reviewer_id="synthetic-admin",
    )
    assert decision["qualification"]["status"] == "approved"
    assert decision["qualification"]["score"] == 72.5
    assert decision["qualification"]["priority"] == "medium"
    assert decision["qualification"]["missing_evidence"] == []
    assert decision["criteria"]["commercial_potential"]["provenance"]["reviewer_id"] == "synthetic-admin"


def test_fully_reviewed_web_application_can_receive_a_valid_approved_score():
    project = _project(
        title="Build SaaS web application for inventory operations",
        description="Develop a SaaS web application for inventory operations with authenticated roles, reporting and a bounded implementation scope.",
    )
    baseline = evaluate_opportunity(project, _config())
    assert baseline["eligibility"]["status"] == "eligible"
    evidence = _manual_evidence(baseline["qualification"]["missing_evidence"], score=75)
    decision = evaluate_opportunity(project, _config(), evidence_completion=evidence, reviewer_id="synthetic-admin")
    assert decision["qualification"]["status"] == "approved"
    assert decision["qualification"]["score"] >= 65
    assert decision["qualification"]["priority"] in {"medium", "high"}


def test_budget_without_currency_scope_effort_and_approved_commercial_rules_stays_unknown():
    decision = evaluate_opportunity(_project(budget="USD 12,000", currency="USD"), _config())
    assert decision["criteria"]["commercial_potential"]["score"] is None
    assert "expected effort" in decision["criteria"]["commercial_potential"]["reason"]
    assert decision["qualification"]["status"] == "pending"


def test_budget_facts_normalize_shorthand_and_ranges_without_fabricating_a_score():
    decision = evaluate_opportunity(_project(budget="INR 50k–75k", currency="INR"), _config())
    assert decision["evidence_context"]["budget_facts"] == {
        "status": "available", "amount": [50000, 75000], "currency": "INR",
    }
    assert decision["criteria"]["commercial_potential"]["score"] is None


def test_budget_facts_do_not_treat_a_negative_amount_as_positive_evidence():
    decision = evaluate_opportunity(_project(budget="-5,000", currency="INR"), _config())
    assert decision["evidence_context"]["budget_facts"]["status"] == "non_positive"
    assert decision["evidence_context"]["budget_facts"]["amount"] == [-5000]
    assert decision["criteria"]["commercial_potential"]["score"] == 0


def test_commercially_weak_but_relevant_project_can_receive_a_valid_rejection():
    project = _project()
    missing = evaluate_opportunity(project, _config())["qualification"]["missing_evidence"]
    evidence = _manual_evidence(missing, score=40)
    evidence["commercial_potential"]["score"] = 0
    decision = evaluate_opportunity(project, _config(), evidence_completion=evidence, reviewer_id="synthetic-admin")
    assert decision["eligibility"]["status"] == "eligible"
    assert decision["qualification"]["score"] < 65
    assert decision["qualification"]["status"] == "rejected"


@pytest.mark.parametrize("project", [
    _project(title="PhD thesis help for machine learning", description="Write an academic thesis about machine learning methods and experiments."),
    _project(title="IC model testing", description="Test semiconductor integrated circuit models and report hardware engineering results."),
])
def test_academic_and_hardware_scopes_cannot_be_manually_scored_into_eligibility(project):
    baseline = evaluate_opportunity(project, _config())
    with pytest.raises(ValueError, match="cannot override"):
        evaluate_opportunity(project, _config(), evidence_completion=_manual_evidence(["client_quality"]), reviewer_id="synthetic-admin")


def test_manual_evidence_requires_trusted_reviewer_and_cannot_replace_known_score():
    baseline = evaluate_opportunity(_project(), _config())
    evidence = _manual_evidence(["service_fit"])
    with pytest.raises(ValueError, match="trusted reviewer"):
        evaluate_opportunity(_project(), _config(), evidence_completion=evidence)
    with pytest.raises(ValueError, match="currently unknown"):
        evaluate_opportunity(_project(), _config(), evidence_completion=evidence, reviewer_id="synthetic-admin")


def test_verified_source_evidence_is_used_only_with_complete_provenance():
    project = _project(verified_qualification_evidence={
        "technology_fit": {"verified": True, "score": 75, "evidence": ["Company capability record: Python"],
                           "source_type": "approved_knowledge", "source_reference": "kb-version-1"},
        "client_quality": {"verified": True, "score": 90, "evidence": ["rating 4.8"],
                           "source_type": "platform_profile", "source_reference": "profile-snapshot-1"},
        "market_potential": {"verified": True, "score": 75,
                             "evidence": ["Documented demand for inventory software in target sector"],
                             "source_type": "market_research", "source_reference": "synthetic-market-study-1"},
    })
    decision = evaluate_opportunity(project, _config())
    assert decision["criteria"]["technology_fit"]["score"] == 75
    assert decision["criteria"]["client_quality"]["score"] == 90
    assert decision["criteria"]["market_potential"]["score"] == 75
    assert decision["criteria"]["market_potential"]["provenance"]["source_reference"] == "synthetic-market-study-1"
    assert decision["qualification"]["score"] is None
