from datetime import timedelta

from django.conf import settings
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.measure import D as Dist
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from apps.backoffice.models import SystemSettings
from apps.bookings.models import DRIVER_BUSY, Booking
from apps.common.exceptions import DomainError
from apps.common.geo import make_point
from apps.maps.services import get_pickup_routes
from apps.pricing.services import calculate_fare, pickup_fee
from apps.realtime.events import send_to_owners, send_to_user
from apps.subscriptions.models import SubscriptionStatus

from .models import ApprovalStatus, DriverLocation, DriverProfile

MAX_CANDIDATES = 15


def operational_drivers():
    """Drivers who may receive a ride now: approved, paid up, available and not on a trip."""
    now = timezone.now()
    busy = Booking.objects.filter(driver=OuterRef("pk"), status__in=DRIVER_BUSY)
    return DriverProfile.objects.filter(
        ~Exists(busy),
        user__is_active=True,
        approval_status=ApprovalStatus.APPROVED,
        is_available=True,
        subscription__status=SubscriptionStatus.ACTIVE,
        subscription__expires_at__gt=now,
        vehicles__is_active=True,
    )


def fresh_locations(conf):
    cutoff = timezone.now() - timedelta(seconds=conf.location_stale_seconds)
    return DriverLocation.objects.filter(recorded_at__gte=cutoff)


def picture_url(driver):
    if driver.picture:
        return f"{settings.PUBLIC_BASE_URL}{driver.picture.url}"
    return driver.user.avatar_url


def nearby_drivers(pickup, config, route=None):
    """Nearest drivers by road. Looks further out only when nobody is close."""
    conf = SystemSettings.load()
    point = make_point(*pickup)
    base = (
        fresh_locations(conf)
        .filter(driver__in=operational_drivers())
        .annotate(distance=Distance("point", point))
        .select_related("driver__user")
        .prefetch_related("driver__vehicles")
        .order_by("distance")
    )
    locations = []
    for radius in (conf.nearby_radius_km, conf.max_pickup_radius_km):
        locations = list(base.filter(point__dwithin=(point, Dist(km=radius)))[:MAX_CANDIDATES])
        if locations:
            break
    if not locations:
        return []
    routes = get_pickup_routes([(loc.point.y, loc.point.x) for loc in locations], pickup)
    out = []
    for loc, pickup_route in zip(locations, routes, strict=True):
        if pickup_route is None:
            continue
        driver = loc.driver
        vehicle = next((v for v in driver.vehicles.all() if v.is_active), None)
        if vehicle is None:
            continue
        fee = pickup_fee(config, pickup_route.distance_km)
        total = calculate_fare(config, route.distance_km, route.duration_minutes, fee).total if route else None
        out.append(
            {
                "driver_id": driver.id,
                "name": driver.user.full_name,
                "picture_url": picture_url(driver),
                "vehicle": f"{vehicle.color} {vehicle.make} {vehicle.model}",
                "plate_number": vehicle.plate_number,
                "rating_average": driver.rating_average,
                "rating_count": driver.rating_count,
                "latitude": loc.point.y,
                "longitude": loc.point.x,
                "pickup_distance_km": pickup_route.distance_km,
                "pickup_duration_minutes": pickup_route.duration_minutes,
                "pickup_fee": fee,
                "total_price": total,
            }
        )
    return sorted(out, key=lambda d: (d["pickup_distance_km"], d["pickup_duration_minutes"]))


def update_location(user, latitude, longitude, heading=None, speed=None):
    """Store a position and pass it on, only while the driver is available or on a ride."""
    driver = DriverProfile.objects.filter(user=user).first()
    if driver is None:
        raise DomainError("PERMISSION_DENIED", "Only drivers can share a location.", 403)
    booking = (
        Booking.objects.filter(driver=driver, status__in=DRIVER_BUSY)
        .select_related("client")
        .only("id", "client__user_id")
        .first()
    )
    if not driver.is_available and booking is None:
        raise DomainError("LOCATION_NOT_NEEDED", "Turn on availability before sharing your location.")
    now = timezone.now()
    DriverLocation.objects.update_or_create(
        driver=driver,
        defaults={
            "point": make_point(latitude, longitude),
            "heading": heading,
            "speed": speed,
            "recorded_at": now,
        },
    )
    data = {
        "driver_id": driver.id,
        "booking_id": booking.id if booking else None,
        "latitude": latitude,
        "longitude": longitude,
        "heading": heading,
        "updated_at": now,
    }

    def publish():
        if booking:
            send_to_user(booking.client.user_id, "driver.location", data)
        send_to_owners("driver.location", data)

    transaction.on_commit(publish)
    return data
