"""Policy-gated email templates using the shared server-side provider adapter.

The service never chooses recipients from untrusted model output. Callers must
provide an organization-authorized, verified address. Provider 2xx responses
mean accepted for delivery, not confirmed delivered to an inbox.
"""

from __future__ import annotations

import os
import re
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.parse import urlsplit

from .models import CommunicationChannel, DeliveryResult
from .providers import ProviderUnavailable, configured_email_delivery_adapters


_EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")


@dataclass(frozen=True)
class EmailDeliveryOutcome:
    status: str  # accepted | unavailable | failed
    provider_reference: str | None = None
    detail: str | None = None


def _valid_public_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return bool(parsed.netloc and parsed.scheme in {"https", "http"}
                    and (parsed.scheme == "https" or parsed.hostname in {"localhost", "127.0.0.1", "::1"})
                    and not parsed.username and not parsed.password)
    except (TypeError, ValueError):
        return False


class EmailDeliveryService:
    """One server-side email service for invitation, internal and client mail."""

    def __init__(self, adapter: Any, *, public_frontend_url: str) -> None:
        if adapter is None or not callable(getattr(adapter, "send", None)):
            raise ValueError("An email delivery adapter is required.")
        base_url = public_frontend_url.strip().rstrip("/")
        if not _valid_public_url(base_url):
            raise ValueError("A valid public frontend URL is required for email links.")
        self._adapter = adapter
        self._base_url = base_url

    @classmethod
    def configured(cls, environ: Mapping[str, str] | None = None, *, gate: str) -> "EmailDeliveryService | None":
        values = environ if environ is not None else os.environ
        if str(values.get(gate, "false")).strip().casefold() != "true":
            return None
        if str(values.get("EXTERNAL_EMAIL_DISPATCH_ENABLED", "false")).strip().casefold() != "true":
            return None
        base_url = str(values.get("FRONTEND_PUBLIC_URL", "")).strip()
        if not _valid_public_url(base_url):
            return None
        adapters = configured_email_delivery_adapters(values)
        adapter = adapters.get(CommunicationChannel.EMAIL)
        if adapter is None:
            return None
        return cls(adapter, public_frontend_url=base_url)

    def send(self, *, recipient: str, subject: str, body: str, idempotency_key: str) -> EmailDeliveryOutcome:
        if not _EMAIL.fullmatch(recipient.strip() if isinstance(recipient, str) else ""):
            return EmailDeliveryOutcome("failed", detail="The verified recipient address is unavailable.")
        try:
            result: DeliveryResult = self._adapter.send(
                recipient=recipient.strip(), subject=subject, body=body,
                metadata={"idempotency_key": idempotency_key},
            )
        except ProviderUnavailable:
            return EmailDeliveryOutcome("failed", detail="The email provider did not confirm acceptance.")
        if result.delivery_status.value not in {"sent", "delivered"} or not result.external_message_id:
            return EmailDeliveryOutcome("failed", detail="The provider did not confirm message acceptance.")
        return EmailDeliveryOutcome(
            "accepted", provider_reference=result.external_message_id,
            detail="The provider accepted the message; inbox delivery is not yet confirmed.",
        )

    def send_invitation(self, *, recipient: str, organization_name: str, role: str,
                        expires_at: datetime, token: str, invitation_id: str,
                        organization_id: str) -> EmailDeliveryOutcome:
        if not organization_name.strip() or not token or not invitation_id or not organization_id:
            return EmailDeliveryOutcome("failed", detail="Invitation email details are incomplete.")
        link = f"{self._base_url}/#invite={token}"
        subject = f"Invitation to join {organization_name} on ScrapeScout"
        body = (
            f"You have been invited to join {organization_name} on ScrapeScout as {role.replace('_', ' ')}.\n\n"
            f"Accept the invitation using this secure, single-use link: {link}\n\n"
            f"This invitation expires at {expires_at.astimezone(timezone.utc).isoformat()}. If you were not expecting this invitation, you can ignore this email."
        )
        token_version = hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
        return self.send(recipient=recipient, subject=subject, body=body,
                         idempotency_key=f"scrapescout-invitation-{organization_id}-{invitation_id}-{token_version}")

    def send_internal_notification(self, *, recipient: str, title: str, message: str,
                                   event_key: str) -> EmailDeliveryOutcome:
        if not title.strip() or not message.strip():
            return EmailDeliveryOutcome("failed", detail="Notification details are incomplete.")
        return self.send(recipient=recipient, subject=f"ScrapeScout update: {title}",
                         body=message, idempotency_key=f"scrapescout-notification-{event_key}")
