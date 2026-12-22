from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from apps.common.models import BaseModel


def money(**kw):
    return models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)], **kw)


class PricingConfiguration(BaseModel):
    """Versions are never edited: a change creates a new active row, so old bookings keep their own prices."""

    currency = models.CharField(max_length=3)
    base_fare = money()
    price_per_km = money()
    price_per_minute = money(default=0)
    minimum_fare = money(default=0)
    free_pickup_km = money(default=0, help_text="Pickup distance that costs nothing.")
    pickup_price_per_km = money(default=0)
    free_waiting_minutes = models.PositiveIntegerField(default=5)
    waiting_price_per_minute = money(default=0)
    free_cancellation_minutes = models.PositiveIntegerField(default=3)
    cancellation_fee = money(default=0)
    rounding_step = money(default=1, help_text="Totals are rounded to the nearest multiple.")
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["is_active"], condition=Q(is_active=True), name="one_active_pricing")
        ]
