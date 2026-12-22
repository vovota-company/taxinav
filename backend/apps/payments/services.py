import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.common.exceptions import DomainError
from apps.subscriptions.models import SubscriptionStatus
from apps.subscriptions.services import extend

from .models import Payment, PaymentStatus, PaymentWebhookEvent
from .providers import get_provider, refused

logger = logging.getLogger(__name__)


def start_payment(driver, plan):
    if driver.subscription.status == SubscriptionStatus.SUSPENDED:
        raise DomainError("SUBSCRIPTION_SUSPENDED", "Your subscription is suspended. Please contact support.")
    provider = get_provider(settings.PAYMENT_PROVIDER)
    # Pressing "Renew" twice must not leave the driver with two payments to make.
    waiting = (
        Payment.objects.filter(
            driver=driver,
            plan=plan,
            provider=provider.name,
            status=PaymentStatus.PENDING,
            amount=plan.price,
            currency=plan.currency,
        )
        .exclude(provider_reference="")
        .first()
    )
    if waiting:
        return waiting
    payment = Payment.objects.create(
        driver=driver, plan=plan, amount=plan.price, currency=plan.currency, provider=provider.name
    )
    try:
        checkout = provider.create_checkout(payment)
    except DomainError:
        payment.status = PaymentStatus.FAILED
        payment.save(update_fields=["status", "updated_at"])
        raise
    payment.provider_reference = checkout.reference
    payment.checkout_url = checkout.url
    payment.save(update_fields=["provider_reference", "checkout_url", "updated_at"])
    return payment


def _succeed(payment, admin=None):
    payment.status = PaymentStatus.SUCCEEDED
    payment.paid_at = timezone.now()
    payment.confirmed_by = admin
    payment.save(update_fields=["status", "paid_at", "confirmed_by", "updated_at"])
    extend(payment.driver, payment.plan)


@transaction.atomic
def handle_webhook(provider_name, headers, body):
    event = get_provider(provider_name).parse_webhook(headers, body)
    try:
        payment = Payment.objects.select_for_update().filter(pk=event.payment_id, provider=provider_name).first()
    except (ValidationError, ValueError) as exc:
        raise refused("Unknown payment.") from exc
    if payment is None:
        raise refused("Unknown payment.")
    _, new = PaymentWebhookEvent.objects.get_or_create(
        provider=provider_name, event_id=event.event_id, defaults={"payment": payment}
    )
    if not new or payment.status == PaymentStatus.SUCCEEDED:
        return
    if event.status == PaymentStatus.SUCCEEDED:
        if event.amount != payment.amount or event.currency != payment.currency:
            logger.error("Payment %s: the amount paid does not match", payment.id)
            raise refused("The amount does not match.")
        _succeed(payment)
    else:
        payment.status = PaymentStatus.FAILED
        payment.save(update_fields=["status", "updated_at"])


@transaction.atomic
def confirm_manually(payment_id, admin):
    payment = Payment.objects.select_for_update().filter(pk=payment_id).first()
    if payment is None:
        raise DomainError("NOT_FOUND", "Not found.", 404)
    if payment.provider != "manual" or payment.status != PaymentStatus.PENDING:
        raise DomainError("PAYMENT_NOT_CONFIRMABLE", "Only a pending manual payment can be confirmed.")
    _succeed(payment, admin)
    return payment


@transaction.atomic
def reject_manually(payment_id):
    payment = Payment.objects.select_for_update().filter(pk=payment_id).first()
    if payment is None:
        raise DomainError("NOT_FOUND", "Not found.", 404)
    if payment.provider != "manual" or payment.status != PaymentStatus.PENDING:
        raise DomainError("PAYMENT_NOT_CONFIRMABLE", "Only a pending manual payment can be refused.")
    payment.status = PaymentStatus.FAILED
    payment.save(update_fields=["status", "updated_at"])
    return payment
