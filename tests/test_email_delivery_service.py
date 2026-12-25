from datetime import datetime, timezone
import hashlib
from types import SimpleNamespace

from backend.src.business_ops.email_delivery import EmailDeliveryService
from backend.src.business_ops.models import DeliveryStatus


class RecordingAdapter:
    def __init__(self):
        self.calls = []

    def send(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            delivery_status=DeliveryStatus.SENT,
            external_message_id="provider-accepted-1",
        )


def test_email_service_is_disabled_without_both_dispatch_and_feature_gates():
    values = {
        "OUTBOUND_EMAIL_PROVIDER": "resend", "RESEND_API_KEY": "synthetic-secret",
        "RESEND_FROM_EMAIL": "team@example.test", "FRONTEND_PUBLIC_URL": "https://app.example.test",
    }
    assert EmailDeliveryService.configured(values, gate="INVITATION_EMAIL_DELIVERY_ENABLED") is None
    values["INVITATION_EMAIL_DELIVERY_ENABLED"] = "true"
    assert EmailDeliveryService.configured(values, gate="INVITATION_EMAIL_DELIVERY_ENABLED") is None
    values["EXTERNAL_EMAIL_DISPATCH_ENABLED"] = "true"
    service = EmailDeliveryService.configured(values, gate="INVITATION_EMAIL_DELIVERY_ENABLED")
    assert service is not None


def test_internal_notification_service_requires_its_gate_and_global_dispatch_gate():
    values = {
        "OUTBOUND_EMAIL_PROVIDER": "resend",
        "RESEND_API_KEY": "synthetic-secret",
        "RESEND_FROM_EMAIL": "onboarding@resend.dev",
        "FRONTEND_PUBLIC_URL": "https://app.example.test",
        "INTERNAL_NOTIFICATION_EMAIL_ENABLED": "false",
        "EXTERNAL_EMAIL_DISPATCH_ENABLED": "true",
    }
    assert EmailDeliveryService.configured(values, gate="INTERNAL_NOTIFICATION_EMAIL_ENABLED") is None

    values["INTERNAL_NOTIFICATION_EMAIL_ENABLED"] = "true"
    values["EXTERNAL_EMAIL_DISPATCH_ENABLED"] = "false"
    assert EmailDeliveryService.configured(values, gate="INTERNAL_NOTIFICATION_EMAIL_ENABLED") is None

    values["EXTERNAL_EMAIL_DISPATCH_ENABLED"] = "true"
    assert EmailDeliveryService.configured(values, gate="INTERNAL_NOTIFICATION_EMAIL_ENABLED") is not None


def test_invitation_template_contains_verified_scope_expiry_and_single_use_link():
    adapter = RecordingAdapter()
    service = EmailDeliveryService(adapter, public_frontend_url="https://app.example.test")
    outcome = service.send_invitation(
        recipient="member@example.test", organization_name="Trident Techserv",
        role="employee", expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
        token="synthetic-token", invitation_id="invite-1", organization_id="org-1",
    )
    assert outcome.status == "accepted"
    assert outcome.provider_reference == "provider-accepted-1"
    request = adapter.calls[0]
    assert request["recipient"] == "member@example.test"
    assert "Trident Techserv" in request["body"]
    assert "employee" in request["body"]
    assert "https://app.example.test/#invite=synthetic-token" in request["body"]
    assert "2030-01-01" in request["body"]
    assert request["metadata"]["idempotency_key"] == f"scrapescout-invitation-org-1-invite-1-{hashlib.sha256(b'synthetic-token').hexdigest()[:24]}"


def test_service_rejects_invalid_recipient_and_does_not_claim_provider_acceptance():
    adapter = RecordingAdapter()
    service = EmailDeliveryService(adapter, public_frontend_url="https://app.example.test")
    outcome = service.send(recipient="not-an-address", subject="Subject", body="Body", idempotency_key="stable-key")
    assert outcome.status == "failed"
    assert adapter.calls == []


def test_public_link_must_be_https_except_loopback_development():
    adapter = RecordingAdapter()
    try:
        EmailDeliveryService(adapter, public_frontend_url="http://example.test")
        assert False, "non-local plain HTTP should be refused"
    except ValueError:
        pass
    assert EmailDeliveryService(adapter, public_frontend_url="http://127.0.0.1:3012")


def test_malformed_public_url_fails_closed_without_startup_exception():
    values = {
        "INVITATION_EMAIL_DELIVERY_ENABLED": "true",
        "EXTERNAL_EMAIL_DISPATCH_ENABLED": "true",
        "OUTBOUND_EMAIL_PROVIDER": "resend",
        "RESEND_API_KEY": "synthetic-secret",
        "RESEND_FROM_EMAIL": "team@example.test",
        "FRONTEND_PUBLIC_URL": "https://[invalid",
    }
    assert EmailDeliveryService.configured(values, gate="INVITATION_EMAIL_DELIVERY_ENABLED") is None
