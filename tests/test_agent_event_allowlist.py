from backend.src.agent.automation import AutomationJobInput
from backend.src.agent.router import _normalized_automation_job


def test_api_event_job_allowlist_matches_batch_g_domain_outbox_vocabulary():
    supported = {
        "opportunity.intake_created", "opportunity.intake_linked",
        "discovery.completed", "discovery.failed",
        "opportunity.qualified", "opportunity.qualification_changed",
        "opportunity.assigned", "opportunity.reassigned",
        "communication.reply_recorded", "follow_up.created", "follow_up.due",
        "follow_up.status_changed", "proposal.created", "proposal.review_requested",
        "proposal.review_decided", "deal.updated", "workflow.completed",
    }
    for index, event_type in enumerate(sorted(supported)):
        payload = AutomationJobInput(
            job_key=f"event-{index:02d}", name="Synthetic event test",
            trigger_type="event", event_type=event_type,
            workflow_template="business-report",
            workflow_instruction="Prepare a daily business development activity report.",
            delegated_user_id="trusted-test-member", enabled=False,
            idempotency_key=f"event-allowlist-{index:02d}",
        )
        assert _normalized_automation_job(payload, None).event_type == event_type


def test_api_event_job_allowlist_rejects_unknown_event():
    payload = AutomationJobInput(
        job_key="event-unknown", name="Synthetic event test",
        trigger_type="event", event_type="arbitrary.external_action",
        workflow_template="business-report",
        workflow_instruction="Prepare a daily business development activity report.",
        delegated_user_id="trusted-test-member", enabled=False,
        idempotency_key="event-unknown-01",
    )
    try:
        _normalized_automation_job(payload, None)
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 422
    else:  # pragma: no cover - assertion branch
        raise AssertionError("unknown workflow event should be rejected")
