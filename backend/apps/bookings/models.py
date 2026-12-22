from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.common.models import BaseModel


class BookingStatus(models.TextChoices):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    DRIVER_ARRIVED = "DRIVER_ARRIVED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


DRIVER_BUSY = [BookingStatus.ACCEPTED, BookingStatus.DRIVER_ARRIVED, BookingStatus.IN_PROGRESS]
CLIENT_BUSY = [BookingStatus.PENDING, *DRIVER_BUSY]


def price(**kw):
    return models.DecimalField(max_digits=12, decimal_places=2, **kw)


class BookingQuerySet(models.QuerySet):
    def for_display(self):
        return self.select_related("client__user", "driver__user", "driver__location", "vehicle", "rating", "trip")


class Booking(BaseModel):
    client = models.ForeignKey("accounts.ClientProfile", on_delete=models.PROTECT, related_name="bookings")
    driver = models.ForeignKey("drivers.DriverProfile", on_delete=models.PROTECT, related_name="bookings")
    vehicle = models.ForeignKey("drivers.Vehicle", on_delete=models.SET_NULL, null=True, blank=True)
    pricing = models.ForeignKey("pricing.PricingConfiguration", on_delete=models.PROTECT)
    pickup_latitude = models.FloatField()
    pickup_longitude = models.FloatField()
    pickup_address = models.CharField(max_length=300, blank=True)
    destination_latitude = models.FloatField()
    destination_longitude = models.FloatField()
    destination_address = models.CharField(max_length=300, blank=True)
    trip_distance_km = models.DecimalField(max_digits=8, decimal_places=2)
    pickup_distance_km = models.DecimalField(max_digits=8, decimal_places=2)
    pickup_duration_minutes = models.PositiveIntegerField(default=0)
    estimated_duration_minutes = models.PositiveIntegerField()
    route_polyline = models.TextField(blank=True)
    estimated_price = price()
    final_price = price(null=True, blank=True)
    pickup_fee = price(default=0)
    currency = models.CharField(max_length=3)
    status = models.CharField(
        max_length=16, choices=BookingStatus.choices, default=BookingStatus.PENDING, db_index=True
    )
    cancellation_reason = models.CharField(max_length=300, blank=True)
    cancellation_fee = price(default=0)
    expires_at = models.DateTimeField(db_index=True)
    requested_at = models.DateTimeField(auto_now_add=True, db_index=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    objects = BookingQuerySet.as_manager()

    class Meta:
        ordering = ["-requested_at"]
        # The database itself refuses double bookings, whatever the application does.
        constraints = [
            models.UniqueConstraint(fields=["driver"], condition=Q(status__in=DRIVER_BUSY), name="one_ride_per_driver"),
            models.UniqueConstraint(fields=["client"], condition=Q(status__in=CLIENT_BUSY), name="one_ride_per_client"),
        ]


class Trip(BaseModel):
    """What happened on the road, created when the trip starts."""

    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="trip")
    distance_km = models.DecimalField(max_digits=8, decimal_places=2)
    waiting_minutes = models.PositiveIntegerField(default=0)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    fare_breakdown = models.JSONField(default=dict)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)


class BookingHistory(BaseModel):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=16, choices=BookingStatus.choices, blank=True)
    to_status = models.CharField(max_length=16, choices=BookingStatus.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created_at"]


class Rating(BaseModel):
    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="rating")
    score = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.CharField(max_length=500, blank=True)
