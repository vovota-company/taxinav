"""Payment providers. To add one, subclass PaymentProvider and list it in PROVIDERS."""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import httpx
from django.conf import settings

from apps.common.exceptions import DomainError

from .models import PaymentStatus


@dataclass(frozen=True)
class Checkout:
    reference: str
    url: str = ""


@dataclass(frozen=True)
class WebhookEvent:
    event_id: str
    payment_id: str
    status: str
    amount: Decimal
    currency: str
    reference: str = ""


def refused(message="The webhook could not be verified."):
    return DomainError("INVALID_WEBHOOK", message, 400)


class PaymentProvider:
    name = ""

    def create_checkout(self, payment) -> Checkout:
        raise NotImplementedError

    def parse_webhook(self, headers, body: bytes) -> WebhookEvent:
        """Check the signature, then return the event. Raise when anything is wrong."""
        raise refused()


class ManualProvider(PaymentProvider):
    """The driver pays in cash or by mobile money, and the owner confirms it in the dashboard."""

    name = "manual"

    def create_checkout(self, payment):
        return Checkout(reference=f"TX-{str(payment.id)[:8].upper()}")


class GatewayProvider(PaymentProvider):
    """A hosted checkout with signed webhooks.

    Signature: `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<body>">`. Old signatures are refused, so
    a captured webhook cannot be replayed later.
    """

    name = "gateway"
    tolerance = 300

    def create_checkout(self, payment):
        if not settings.PAYMENT_GATEWAY_URL:
            raise DomainError("PAYMENTS_NOT_CONFIGURED", "Online payment is not set up.", 503)
        try:
            response = httpx.post(
                f"{settings.PAYMENT_GATEWAY_URL.rstrip('/')}/checkouts",
                headers={
                    "Authorization": f"Bearer {settings.PAYMENT_GATEWAY_API_KEY}",
                    "Idempotency-Key": str(payment.id),
                },
                json={
                    "paymentId": str(payment.id),
                    "amount": str(payment.amount),
                    "currency": payment.currency,
                    "webhookUrl": f"{settings.PUBLIC_BASE_URL}/api/v1/payments/webhooks/{self.name}",
                },
                timeout=15,
            )
            response.raise_for_status()
            data = response.json()
            return Checkout(str(data["reference"]), str(data["checkoutUrl"]))
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise DomainError("PAYMENT_PROVIDER_ERROR", "The payment could not be started. Try again.", 502) from exc

    def parse_webhook(self, headers, body):
        secret = settings.PAYMENT_WEBHOOK_SECRET
        if not secret:
            raise refused()
        try:
            parts = dict(p.split("=", 1) for p in headers.get("X-Signature", "").split(","))
            timestamp, signature = int(parts["t"]), parts["v1"]
        except (KeyError, ValueError) as exc:
            raise refused() from exc
        expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise refused()
        if abs(time.time() - timestamp) > self.tolerance:
            raise refused("The webhook is too old.")
        try:
            data = json.loads(body)
            status = PaymentStatus(data["status"])
            if status == PaymentStatus.PENDING:
                raise ValueError("not a final status")
            return WebhookEvent(
                event_id=str(data["eventId"]),
                payment_id=str(data["paymentId"]),
                status=status,
                amount=Decimal(str(data["amount"])),
                currency=str(data["currency"]).upper(),
                reference=str(data.get("reference", "")),
            )
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise refused("The webhook content is invalid.") from exc


PROVIDERS = {p.name: p for p in (ManualProvider(), GatewayProvider())}


def get_provider(name):
    if name not in PROVIDERS:
        raise DomainError("UNKNOWN_PROVIDER", "Unknown payment provider.", 404)
    return PROVIDERS[name]
