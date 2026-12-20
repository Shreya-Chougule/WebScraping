from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from backend.src.business_ops.context import TrustedBusinessContext
from backend.src.business_ops.models import FollowUpConfigUpdate
from backend.src.business_ops.router import (
    get_follow_up_configuration,
    update_follow_up_configuration,
)


def _context(role: str = "admin") -> TrustedBusinessContext:
    return TrustedBusinessContext(
        user_id="user-1", organization_id="org-1", membership_id="membership-1",
        role=role, team_ids=frozenset(),
    )


class _Service:
    def __init__(self):
        self.calls = []
        self.configuration = {
            "project_id": "project-1", "enabled": True, "mode": "manual",
            "interval_hours": [48, 96], "max_retries": 2,
            "updated_by": "user-1", "updated_at": datetime.now(timezone.utc),
        }

    def get_config(self, project_id):
        self.calls.append(("get", project_id))
        return self.configuration

    def update_config(self, project_id, payload, *, actor_user_id):
        self.calls.append(("update", project_id, payload.model_dump(exclude_unset=True), actor_user_id))
        return self.configuration


def test_admin_follow_up_configuration_reads_only_the_requested_opportunity():
    service = _Service()
    result = get_follow_up_configuration("project-1", _context(), service)
    assert result["configuration"]["project_id"] == "project-1"
    assert result["external_execution_enabled"] is False
    assert "opted out" in result["stop_conditions"][2]
    assert service.calls == [("get", "project-1")]


def test_follow_up_configuration_rejects_non_admin_and_empty_updates():
    service = _Service()
    with pytest.raises(HTTPException) as denied:
        get_follow_up_configuration("project-1", _context("employee"), service)
    assert denied.value.status_code == 403

    with pytest.raises(HTTPException) as empty:
        update_follow_up_configuration("project-1", FollowUpConfigUpdate(), _context(), service)
    assert empty.value.status_code == 422
    assert service.calls == []


def test_admin_follow_up_configuration_updates_existing_persistent_service_contract():
    service = _Service()
    result = update_follow_up_configuration(
        "project-1", FollowUpConfigUpdate(interval_hours=[48, 96], max_retries=2), _context(), service,
    )
    assert result["configuration"]["project_id"] == "project-1"
    assert result["external_execution_enabled"] is False
    assert service.calls == [("update", "project-1", {"interval_hours": [48, 96], "max_retries": 2}, "user-1")]
