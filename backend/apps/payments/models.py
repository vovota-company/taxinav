from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class PaymentStatus(models.TextChoices):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class Payment(BaseModel):
    driver = models.ForeignKey("drivers.DriverProfile", on_delete=models.PROTECT, related_name="payments")
    plan = models.ForeignKey("subscriptions.SubscriptionPlan", on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    provider = models.CharField(max_length=30)
    provider_reference = models.CharField(max_length=120, blank=True, db_index=True)
    checkout_url = models.URLField(max_length=1000, blank=True)
    status = models.CharField(
        max_length=10, choices=PaymentStatus.choices, default=PaymentStatus.PENDING, db_index=True
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]


class PaymentWebhookEvent(BaseModel):
    """Makes webhook handling idempotent. Raw provider bodies are not stored."""

    provider = models.CharField(max_length=30)
    event_id = models.CharField(max_length=120)
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="webhook_events")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "event_id"], name="webhook_event_once")]
