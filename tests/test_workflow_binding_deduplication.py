import pytest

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
