from types import SimpleNamespace

from backend.src.business_ops.deal_service import DealService
from backend.src.business_ops.models import DealStage
from backend.src.business_ops.router import list_deal_pipeline_stages
from backend.src.chat import router as chat_router_module
from backend.src.chat.router import chat_status


def test_deal_pipeline_stages_are_derived_from_backend_lifecycle():
    user = SimpleNamespace(id="user-1", role="admin", organization_id="org-1", membership_id="membership-1")
    result = list_deal_pipeline_stages(current_user=user)
    assert result["open_stage_order"] == [stage.value for stage in DealService.STAGE_ORDER]
    assert {row["stage"] for row in result["stages"]} == {stage.value for stage in DealStage}


def test_chat_status_reports_provider_and_viewer_capability_without_configuration_values(monkeypatch):
    monkeypatch.setattr(chat_router_module, "get_provider", lambda: SimpleNamespace(is_available=True))
    member = SimpleNamespace(id="user-1", role="employee", organization_id="org-1", membership_id="membership-1")
    viewer = SimpleNamespace(id="user-2", role="viewer", organization_id="org-1", membership_id="membership-2")
    assert chat_status(member) == {
        "can_send": True, "generation_available": True,
        "generation_reason_code": "configured_unverified",
        "generation_status_message": "External answer generation is configured; availability is confirmed only when a request succeeds.",
        "external_processing_consent_required": False,
    }
    assert chat_status(viewer) == {
        "can_send": False, "generation_available": True,
        "generation_reason_code": "configured_unverified",
        "generation_status_message": "External answer generation is configured; availability is confirmed only when a request succeeds.",
        "external_processing_consent_required": False,
    }
