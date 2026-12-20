import pytest
from types import SimpleNamespace

from backend.src.agent.workflows import (
    OutputBinding,
    WorkflowPlanner,
    WorkflowStepSpec,
)


def rank_step():
    return WorkflowStepSpec(
        step_key="prioritize",
        action_id="opportunities.rank",
    )


def draft_step(key, index):
    return WorkflowStepSpec(
        step_key=key,
        action_id="communications.prepare_outreach",
        arguments={"purpose": "Prepare a private introduction."},
        depends_on=("prioritize",),
        input_bindings={
            "opportunity_reference": OutputBinding(
                source_step="prioritize",
                path=f"items[{index}].association_id",
            )
        },
    )


def test_different_bound_opportunities_are_distinct_actions():
    WorkflowPlanner._validate_dag([
        rank_step(),
        draft_step("outreach-1", 0),
        draft_step("outreach-2", 1),
        draft_step("outreach-3", 2),
    ])


def test_identical_bound_action_is_still_rejected():
    with pytest.raises(ValueError, match="duplicate_workflow_action"):
        WorkflowPlanner._validate_dag([
            rank_step(),
            draft_step("outreach-1", 0),
            draft_step("outreach-2", 0),
        ])


def test_qualification_assignment_outreach_template_binds_only_ranked_approved_records():
    planner = SimpleNamespace(intent_router=SimpleNamespace(
        discovery_arguments=lambda _instruction: {},
        _rank_arguments=lambda _instruction: {},
    ))
    template_id, _, raw_steps = WorkflowPlanner._template(
        planner, "Qualify, assign approved opportunities, and prepare outreach drafts",
        selected_template_id="qualification-assignment-outreach",
    )
    assert template_id == "qualification-assignment-outreach"
    assert raw_steps[0][1] == "qualification.evaluate_batch"
    assert raw_steps[1][1] == "opportunities.rank"
    assert raw_steps[1][2]["status"] == "approved"
    assert raw_steps[1][4] == ("qualify",)
    assign = raw_steps[2]
    assert assign[1] == "assignments.auto_assign_qualified"
    assert assign[3]["association_references"] == {
        "source_step": "prioritize", "path": "items[*].association_id",
    }
    assert assign[4] == ("prioritize",)
    drafts = raw_steps[3:]
    assert len(drafts) == 5
    for index, draft in enumerate(drafts):
        assert draft[1] == "communications.prepare_outreach"
        assert draft[2]["purpose"]
        assert draft[3]["opportunity_reference"]["path"] == f"items[{index}].association_id"
        assert draft[4] == ("prioritize", "assign")
        assert draft[5]["operator"] == "exists"
