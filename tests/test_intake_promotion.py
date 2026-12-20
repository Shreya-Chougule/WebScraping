from types import SimpleNamespace
import uuid

import pytest
from fastapi import HTTPException

from backend.src.platforms.router import (
    IntakePromotionRequest,
    promote_discovered_intake,
)
from backend.src.platforms.opportunity_repository import (
    TrustedSupabaseOpportunityRepository,
)


def actor(role="admin"):
    return SimpleNamespace(
        id=str(uuid.uuid4()),
        organization_id=str(uuid.uuid4()),
        membership_id=str(uuid.uuid4()),
        role=role,
    )


def test_promotion_disabled(monkeypatch):
    monkeypatch.delenv("INTAKE_PROMOTION_ENABLED", raising=False)

    with pytest.raises(HTTPException) as exc:
        promote_discovered_intake(
            str(uuid.uuid4()),
            IntakePromotionRequest(idempotency_key="test-key-1"),
            actor(),
            object(),
        )

    assert exc.value.status_code == 503


def test_employee_denied(monkeypatch):
    monkeypatch.setenv("INTAKE_PROMOTION_ENABLED", "true")

    with pytest.raises(HTTPException) as exc:
        promote_discovered_intake(
            str(uuid.uuid4()),
            IntakePromotionRequest(idempotency_key="test-key-1"),
            actor("employee"),
            object(),
        )

    assert exc.value.status_code == 403


def test_promotion_contract(monkeypatch):
    monkeypatch.setenv("INTAKE_PROMOTION_ENABLED", "true")

    admin = actor()
    intake_id = str(uuid.uuid4())
    association = {
        "id": str(uuid.uuid4()),
        "organization_id": admin.organization_id,
    }

    def promote(**kwargs):
        assert kwargs == {
            "intake_id": intake_id,
            "idempotency_key": "test-key-1",
        }
        return association

    result = promote_discovered_intake(
        intake_id,
        IntakePromotionRequest(idempotency_key="test-key-1"),
        admin,
        SimpleNamespace(
            promote_automated_truelancer_intake=promote
        ),
    )

    assert result["association"] == association


def test_reject_supplied_identity():
    with pytest.raises(ValueError):
        IntakePromotionRequest(
            idempotency_key="test-key-1",
            actor_id=str(uuid.uuid4()),
        )


def test_repository_trusted_identity():
    admin = actor()
    intake_id = str(uuid.uuid4())

    repo = object.__new__(
        TrustedSupabaseOpportunityRepository
    )

    repo.context = SimpleNamespace(
        role="admin",
        user_id=admin.id,
        organization_id=admin.organization_id,
    )

    def rpc(name, params):
        assert name == "promote_automated_truelancer_intake"
        assert params == {
            "p_organization_id": admin.organization_id,
            "p_actor_id": admin.id,
            "p_intake_id": intake_id,
            "p_idempotency_key": "test-key-1",
        }
        return {"organization_id": admin.organization_id}

    repo._rpc = rpc

    result = repo.promote_automated_truelancer_intake(
        intake_id=intake_id,
        idempotency_key="test-key-1",
    )

    assert result["organization_id"] == admin.organization_id


def test_initial_qualification_repository_uses_trusted_actor_and_tenant():
    admin = actor()
    association_id = str(uuid.uuid4())
    decision = {"eligibility": {"status": "eligible"}, "qualification": {"status": "approved", "score": 84}}
    repo = object.__new__(TrustedSupabaseOpportunityRepository)
    repo.context = SimpleNamespace(role="admin", user_id=admin.id, organization_id=admin.organization_id)

    def rpc(name, params):
        assert name == "record_initial_opportunity_evaluation"
        assert params == {
            "p_organization_id": admin.organization_id,
            "p_actor_id": admin.id,
            "p_association_id": association_id,
            "p_expected_config_version": 2,
            "p_eligibility_status": "eligible",
            "p_score": 84,
            "p_decision": decision,
            "p_idempotency_key": "automatic-eval-001",
        }
        return {"organization_id": admin.organization_id, "association_id": association_id, "evaluation_applied": True}

    repo._rpc = rpc
    result = repo.record_initial_qualification_evaluation(
        association_id=association_id,
        expected_config_version=2,
        eligibility_status="eligible",
        score=84,
        decision=decision,
        idempotency_key="automatic-eval-001",
    )
    assert result["evaluation_applied"] is True


def test_initial_qualification_repository_rejects_non_admin_and_invalid_association():
    employee = actor("employee")
    repo = object.__new__(TrustedSupabaseOpportunityRepository)
    repo.context = SimpleNamespace(role="employee", user_id=employee.id, organization_id=employee.organization_id)
    repo._rpc = lambda *_args, **_kwargs: pytest.fail("RPC must not be called for a non-Admin")
    with pytest.raises(PermissionError):
        repo.record_initial_qualification_evaluation(
            association_id=str(uuid.uuid4()), expected_config_version=2,
            eligibility_status="eligible", score=84, decision={}, idempotency_key="automatic-eval-001",
        )

    admin = actor()
    repo.context = SimpleNamespace(role="admin", user_id=admin.id, organization_id=admin.organization_id)
    with pytest.raises(ValueError, match="association ID"):
        repo.record_initial_qualification_evaluation(
            association_id="not-a-uuid", expected_config_version=2,
            eligibility_status="eligible", score=84, decision={}, idempotency_key="automatic-eval-001",
        )
