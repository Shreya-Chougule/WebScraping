"""Mock-only tests for the explicitly configured one-shot Resend adapter."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from src.business_ops.models import CommunicationChannel, DeliveryStatus
from src.business_ops.providers import (
    ProviderUnavailable,
    ResendEmailDeliveryAdapter,
    configured_email_delivery_adapters,
)


def test_provider_resolution_is_opt_in_and_keeps_credentials_in_backend_adapter():
    assert configured_email_delivery_adapters({}) == {}
    assert configured_email_delivery_adapters({"OUTBOUND_EMAIL_PROVIDER": "resend"}) == {}
    adapters = configured_email_delivery_adapters({
        "OUTBOUND_EMAIL_PROVIDER": "resend", "RESEND_API_KEY": "synthetic-key",
        "RESEND_FROM_EMAIL": "team@example.test",
    })
    assert set(adapters) == {CommunicationChannel.EMAIL}
    assert isinstance(adapters[CommunicationChannel.EMAIL], ResendEmailDeliveryAdapter)


def test_successful_mocked_dispatch_uses_stable_idempotency_and_reports_provider_acceptance():
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(status_code=200, json=lambda: {"id": "provider-message-1"})

    adapter = ResendEmailDeliveryAdapter(
        api_key="synthetic-secret", from_email="team@example.test", post=post,
    )
    result = adapter.send(
        recipient="verified@example.test", subject="Synthetic subject", body="Synthetic message",
        metadata={"idempotency_key": "synthetic-idempotency-123"},
    )
    assert len(calls) == 1
    assert calls[0][0] == "https://api.resend.com/emails"
    assert calls[0][1]["headers"]["Idempotency-Key"] == "synthetic-idempotency-123"
    assert result.delivery_status == DeliveryStatus.SENT
    assert result.external_message_id == "provider-message-1"
    assert "inbox delivery is not yet confirmed" in result.detail
    assert result.is_dry_run is False


@pytest.mark.parametrize("recipient", ["", "unverified", "bad@", "bad@example.test\nBcc:evil@example.test"])
def test_invalid_recipient_is_rejected_before_provider_call(recipient):
    calls = []
    adapter = ResendEmailDeliveryAdapter(
        api_key="synthetic-secret", from_email="team@example.test",
        post=lambda *_args, **_kwargs: calls.append(True),
    )
    with pytest.raises(ProviderUnavailable):
        adapter.send(recipient=recipient, subject="Synthetic", body="Test",
                     metadata={"idempotency_key": "synthetic-idempotency-123"})
    assert calls == []


def test_permanent_provider_rejection_is_sanitized_and_not_retried():
    calls = []

    def post(*_args, **_kwargs):
        calls.append(True)
        return SimpleNamespace(status_code=422, json=lambda: {"message": "synthetic-secret rejected"})

    adapter = ResendEmailDeliveryAdapter(api_key="synthetic-secret", from_email="team@example.test", post=post)
    with pytest.raises(ProviderUnavailable) as error:
        adapter.send(recipient="verified@example.test", subject="Synthetic", body="Test",
                     metadata={"idempotency_key": "synthetic-idempotency-123"})
    assert str(error.value) == "The email provider rejected the message."
    assert "synthetic-secret" not in str(error.value)
    assert calls == [True]


def test_transient_provider_failure_retries_once_with_same_idempotency_key():
    calls = []

    def post(_url, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return SimpleNamespace(status_code=503, json=lambda: {})
        return SimpleNamespace(status_code=200, json=lambda: {"id": "provider-message-2"})

    adapter = ResendEmailDeliveryAdapter(
        api_key="synthetic-secret", from_email="team@example.test", max_attempts=2, post=post,
    )
    result = adapter.send(
        recipient="verified@example.test", subject="Synthetic", body="Test",
        metadata={"idempotency_key": "synthetic-stable-key-456"},
    )
    assert result.external_message_id == "provider-message-2"
    assert len(calls) == 2
    assert {call["headers"]["Idempotency-Key"] for call in calls} == {"synthetic-stable-key-456"}


def test_provider_timeout_and_unverified_success_response_remain_fail_closed():
    def timed_out(*_args, **_kwargs):
        raise requests.Timeout("secret response detail")

    adapter = ResendEmailDeliveryAdapter(api_key="synthetic-secret", from_email="team@example.test", post=timed_out)
    with pytest.raises(ProviderUnavailable, match="did not confirm") as error:
        adapter.send(recipient="verified@example.test", subject="Synthetic", body="Test",
                     metadata={"idempotency_key": "synthetic-idempotency-123"})
    assert "secret response detail" not in str(error.value)

    malformed = ResendEmailDeliveryAdapter(
        api_key="synthetic-secret", from_email="team@example.test",
        post=lambda *_args, **_kwargs: SimpleNamespace(status_code=200, json=lambda: {}),
    )
    with pytest.raises(ProviderUnavailable, match="acceptance reference"):
        malformed.send(recipient="verified@example.test", subject="Synthetic", body="Test",
                       metadata={"idempotency_key": "synthetic-idempotency-123"})
