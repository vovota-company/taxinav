from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.models import BaseModel


def default_reminder_days():
    return [7, 3, 1]


class SystemSettings(BaseModel):
    singleton = models.BooleanField(default=True, unique=True, editable=False)
    booking_timeout_seconds = models.PositiveIntegerField(
        default=90, validators=[MinValueValidator(20), MaxValueValidator(900)]
    )
    nearby_radius_km = models.FloatField(default=5, validators=[MinValueValidator(0.5), MaxValueValidator(100)])
    max_pickup_radius_km = models.FloatField(default=30, validators=[MinValueValidator(1), MaxValueValidator(200)])
    location_stale_seconds = models.PositiveIntegerField(default=120, validators=[MinValueValidator(20)])
    subscription_reminder_days = ArrayField(models.PositiveSmallIntegerField(), default=default_reminder_days)
    support_phone = models.CharField(max_length=32, blank=True)
    support_email = models.EmailField(blank=True)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(singleton=True)[0]


class AdminActionLog(BaseModel):
    admin = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="admin_actions")
    action = models.CharField(max_length=60, db_index=True)
    target_type = models.CharField(max_length=40)
    target_id = models.CharField(max_length=40)
    details = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
