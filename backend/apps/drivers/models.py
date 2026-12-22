from django.conf import settings
from django.contrib.gis.db.models import PointField
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import Q
from django.utils.deconstruct import deconstructible

from apps.common.models import BaseModel


@deconstructible
class PrivateStorage(FileSystemStorage):
    """Files that must never have a public URL."""

    def __init__(self):
        super().__init__(location=settings.PRIVATE_MEDIA_ROOT, base_url=None)


class ApprovalStatus(models.TextChoices):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class DriverProfile(BaseModel):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="driver_profile")
    license_number = models.CharField(max_length=64, blank=True)
    picture = models.ImageField(upload_to="drivers/", blank=True)
    approval_status = models.CharField(
        max_length=10, choices=ApprovalStatus.choices, default=ApprovalStatus.PENDING, db_index=True
    )
    rejection_reason = models.CharField(max_length=500, blank=True)
    is_available = models.BooleanField(default=False, db_index=True)
    rating_average = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    rating_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return str(self.user)


class Vehicle(BaseModel):
    driver = models.ForeignKey(DriverProfile, on_delete=models.CASCADE, related_name="vehicles")
    make = models.CharField(max_length=60)
    model = models.CharField(max_length=60)
    year = models.PositiveSmallIntegerField()
    color = models.CharField(max_length=40)
    plate_number = models.CharField(max_length=20, unique=True)
    seats = models.PositiveSmallIntegerField(default=4)
    is_active = models.BooleanField(default=False, help_text="The vehicle in use. One per driver.")

    class Meta:
        ordering = ["-is_active", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["driver"], condition=Q(is_active=True), name="one_active_vehicle_per_driver"
            )
        ]

    def __str__(self):
        return self.plate_number


class DocumentType(models.TextChoices):
    DRIVING_LICENSE = "DRIVING_LICENSE"
    VEHICLE_REGISTRATION = "VEHICLE_REGISTRATION"
    INSURANCE = "INSURANCE"
    IDENTITY = "IDENTITY"
    OTHER = "OTHER"


class DriverDocument(BaseModel):
    driver = models.ForeignKey(DriverProfile, on_delete=models.CASCADE, related_name="documents")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.SET_NULL, null=True, blank=True, related_name="documents")
    type = models.CharField(max_length=24, choices=DocumentType.choices)
    file = models.FileField(upload_to="documents/", storage=PrivateStorage())
    content_type = models.CharField(max_length=40)

    class Meta:
        ordering = ["-created_at"]


class DriverLocation(BaseModel):
    """The latest position only. Past positions are not kept."""

    driver = models.OneToOneField(DriverProfile, on_delete=models.CASCADE, related_name="location")
    point = PointField(geography=True, srid=4326)
    heading = models.FloatField(null=True, blank=True)
    speed = models.FloatField(null=True, blank=True)
    recorded_at = models.DateTimeField(db_index=True)
