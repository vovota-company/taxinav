"""Every booking status change goes through this module."""

import math
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.utils import timezone

from apps.accounts.models import Role
from apps.backoffice.models import SystemSettings
from apps.common.exceptions import DomainError
from apps.drivers.geolocation import fresh_locations, operational_drivers
from apps.drivers.models import DriverProfile
from apps.drivers.services import check_can_operate, forget_location
from apps.maps.services import get_pickup_routes, get_route
from apps.notifications.models import NotificationType
from apps.notifications.services import notify
from apps.pricing.services import active_pricing, calculate_fare, pickup_fee, waiting_fee
from apps.realtime.events import send_to_user

from .models import CLIENT_BUSY, DRIVER_BUSY, Booking, BookingHistory, BookingStatus, Rating, Trip

S = BookingStatus
# A slow trip can cost more than the estimate, but not without limit.
MAX_DURATION_FACTOR = 2


def _publish(booking):
    from .serializers import BookingSerializer

    booking_id = booking.pk

    def send():
        fresh = Booking.objects.for_display().get(pk=booking_id)
        data = BookingSerializer(fresh).data
        send_to_user(fresh.client.user_id, "booking.updated", data)
        send_to_user(fresh.driver.user_id, "booking.updated", data)

    transaction.on_commit(send, robust=True)


def _move(booking, status, actor=None, note="", **fields):
    previous = booking.status
    booking.status = status
    for name, value in fields.items():
        setattr(booking, name, value)
    booking.save()
    BookingHistory.objects.create(booking=booking, from_status=previous, to_status=status, actor=actor, note=note)
    _publish(booking)
    return booking


def _tell(user, kind, title, body, booking):
    notify(user, kind, title, body, {"booking_id": str(booking.pk)})


def _lock(booking_id):
    booking = Booking.objects.select_for_update(of=("self",)).filter(pk=booking_id).first()
    if booking is None:
        raise DomainError("NOT_FOUND", "Not found.", 404)
    return booking


def _lock_for_driver(booking_id, user):
    booking = _lock(booking_id)
    if booking.driver.user_id != user.id:
        # Same answer as for a booking that does not exist.
        raise DomainError("NOT_FOUND", "Not found.", 404)
    return booking


def _require(booking, *allowed):
    if booking.status not in allowed:
        raise DomainError(
            "INVALID_STATUS", f"This is not possible while the booking is {booking.status}.", details=booking.status
        )


# --- Request -----------------------------------------------------------------


def create_booking(user, driver_id, pickup, destination, pickup_address="", destination_address="", max_price=None):
    """Create a request for one driver. All distances and prices are worked out here, never taken from the app."""
    client = user.client_profile
    conf = SystemSettings.load()
    location = fresh_locations(conf).filter(driver_id=driver_id, driver__in=operational_drivers()).first()
    if location is None:
        raise DomainError("DRIVER_UNAVAILABLE", "This driver is no longer available.")
    config = active_pricing()
    route = get_route(pickup, destination)
    if route.distance_km < 0.1:
        raise DomainError("TRIP_TOO_SHORT", "The destination is too close to the pickup point.", 422)
    pickup_route = get_pickup_routes([(location.point.y, location.point.x)], pickup)[0]
    if pickup_route is None or pickup_route.distance_km > conf.max_pickup_radius_km * 2:
        raise DomainError("DRIVER_TOO_FAR", "This driver cannot reach you.")
    fee = pickup_fee(config, pickup_route.distance_km)
    fare = calculate_fare(config, route.distance_km, route.duration_minutes, fee)
    if max_price is not None and fare.total > max_price:
        raise DomainError(
            "PRICE_CHANGED",
            "The price has changed. Please check it again.",
            details={"estimated_price": str(fare.total), "pickup_fee": str(fee), "currency": config.currency},
        )
    try:
        with transaction.atomic():
            client = type(client).objects.select_for_update().get(pk=client.pk)
            _expire_overdue(Booking.objects.filter(client=client))
            if Booking.objects.filter(client=client, status__in=CLIENT_BUSY).exists():
                raise DomainError("ACTIVE_BOOKING_EXISTS", "You already have a ride in progress.")
            # Checked again under a lock, because the route calls above take time.
            driver = DriverProfile.objects.select_for_update().get(pk=driver_id)
            if not operational_drivers().filter(pk=driver.pk).exists():
                raise DomainError("DRIVER_UNAVAILABLE", "This driver is no longer available.")
            booking = Booking.objects.create(
                client=client,
                driver=driver,
                vehicle=driver.vehicles.filter(is_active=True).first(),
                pricing=config,
                pickup_latitude=pickup[0],
                pickup_longitude=pickup[1],
                pickup_address=pickup_address,
                destination_latitude=destination[0],
                destination_longitude=destination[1],
                destination_address=destination_address,
                trip_distance_km=Decimal(str(route.distance_km)),
                pickup_distance_km=Decimal(str(pickup_route.distance_km)),
                pickup_duration_minutes=pickup_route.duration_minutes,
                estimated_duration_minutes=route.duration_minutes,
                route_polyline=route.polyline,
                estimated_price=fare.total,
                pickup_fee=fee,
                currency=config.currency,
                expires_at=timezone.now() + timedelta(seconds=conf.booking_timeout_seconds),
            )
            BookingHistory.objects.create(booking=booking, to_status=S.PENDING, actor=user)
            _tell(
                driver.user,
                NotificationType.RIDE_REQUESTED,
                "New ride request",
                f"{booking.trip_distance_km} km, {booking.estimated_price:,.0f} {booking.currency}",
                booking,
            )
            _announce_request(booking)
    except IntegrityError as exc:
        raise DomainError("ACTIVE_BOOKING_EXISTS", "You already have a ride in progress.") from exc
    return booking


def _announce_request(booking):
    from .serializers import BookingSerializer

    def send():
        fresh = Booking.objects.for_display().get(pk=booking.pk)
        send_to_user(fresh.driver.user_id, "booking.requested", BookingSerializer(fresh).data)

    transaction.on_commit(send, robust=True)


# --- Driver's answer ---------------------------------------------------------


def accept(booking_id, user):
    expired = False
    try:
        with transaction.atomic():
            # The driver row is always locked before the booking row, here and in create_booking.
            driver = DriverProfile.objects.select_for_update().filter(user=user).first()
            booking = _lock_for_driver(booking_id, user)
            _require(booking, S.PENDING)
            if booking.expires_at <= timezone.now():
                _expire(booking)
                expired = True
            else:
                check_can_operate(driver)
                if Booking.objects.filter(driver=driver, status__in=DRIVER_BUSY).exists():
                    raise DomainError("DRIVER_BUSY", "Finish your current ride first.")
                _move(booking, S.ACCEPTED, user, accepted_at=timezone.now())
                _tell(
                    booking.client.user,
                    NotificationType.RIDE_ACCEPTED,
                    "Ride accepted",
                    f"{user.full_name} is on the way, about {booking.pickup_duration_minutes} min.",
                    booking,
                )
                others = Booking.objects.select_for_update(of=("self",)).filter(driver=driver, status=S.PENDING)
                for other in others:
                    _refuse(other, None, "The driver took another ride")
    except IntegrityError as exc:
        raise DomainError("DRIVER_BUSY", "Finish your current ride first.") from exc
    if expired:
        raise DomainError("BOOKING_EXPIRED", "This request has expired.")
    return booking


def _refuse(booking, actor, note=""):
    _move(booking, S.REJECTED, actor, note)
    _tell(
        booking.client.user,
        NotificationType.RIDE_REFUSED,
        "Ride refused",
        "This driver cannot take your ride. Please choose another one.",
        booking,
    )


@transaction.atomic
def refuse(booking_id, user):
    booking = _lock_for_driver(booking_id, user)
    _require(booking, S.PENDING)
    _refuse(booking, user)
    return booking


# --- Trip --------------------------------------------------------------------


@transaction.atomic
def arrive(booking_id, user):
    booking = _lock_for_driver(booking_id, user)
    _require(booking, S.ACCEPTED)
    _move(booking, S.DRIVER_ARRIVED, user, arrived_at=timezone.now())
    _tell(
        booking.client.user,
        NotificationType.DRIVER_ARRIVED,
        "Your driver is here",
        "Your driver is waiting at the pickup point.",
        booking,
    )
    return booking


def _minutes(start, end):
    return max(0, math.floor((end - start).total_seconds() / 60))


@transaction.atomic
def start(booking_id, user):
    booking = _lock_for_driver(booking_id, user)
    _require(booking, S.DRIVER_ARRIVED)
    now = timezone.now()
    _move(booking, S.IN_PROGRESS, user, started_at=now)
    Trip.objects.create(
        booking=booking,
        distance_km=booking.trip_distance_km,
        waiting_minutes=_minutes(booking.arrived_at, now),
        started_at=now,
    )
    _tell(booking.client.user, NotificationType.TRIP_STARTED, "Trip started", "Have a good trip.", booking)
    return booking


@transaction.atomic
def complete(booking_id, user):
    booking = _lock_for_driver(booking_id, user)
    _require(booking, S.IN_PROGRESS)
    now = timezone.now()
    trip = booking.trip
    trip.duration_minutes = max(1, math.ceil((now - trip.started_at).total_seconds() / 60))
    trip.completed_at = now
    billed = min(trip.duration_minutes, booking.estimated_duration_minutes * MAX_DURATION_FACTOR)
    config = booking.pricing
    fare = calculate_fare(
        config, trip.distance_km, billed, booking.pickup_fee, waiting_fee(config, trip.waiting_minutes)
    )
    trip.fare_breakdown = fare.as_strings()
    trip.save()
    _move(booking, S.COMPLETED, user, completed_at=now, final_price=fare.total)
    _tell(
        booking.client.user,
        NotificationType.TRIP_COMPLETED,
        "Trip completed",
        f"Total: {fare.total:,.0f} {booking.currency}",
        booking,
    )
    _release(booking)
    return booking


def _release(booking):
    """After a ride, drop the position of a driver who is not available."""
    driver = DriverProfile.objects.get(pk=booking.driver_id)
    if not driver.is_available:
        forget_location(driver)


# --- Cancel and expire -------------------------------------------------------


def cancellation_fee(booking, now=None):
    """Free while pending and for the first minutes after acceptance."""
    if booking.status not in (S.ACCEPTED, S.DRIVER_ARRIVED):
        return Decimal("0")
    free_until = booking.accepted_at + timedelta(minutes=booking.pricing.free_cancellation_minutes)
    if booking.status == S.ACCEPTED and (now or timezone.now()) <= free_until:
        return Decimal("0")
    return booking.pricing.cancellation_fee


@transaction.atomic
def cancel(booking_id, user, reason=""):
    booking = _lock(booking_id)
    is_owner = user.role == Role.OWNER
    if not is_owner and booking.client.user_id != user.id:
        raise DomainError("NOT_FOUND", "Not found.", 404)
    _require(booking, S.PENDING, S.ACCEPTED, S.DRIVER_ARRIVED, *([S.IN_PROGRESS] if is_owner else []))
    fee = Decimal("0") if is_owner else cancellation_fee(booking)
    _move(
        booking,
        S.CANCELLED,
        user,
        reason,
        cancelled_at=timezone.now(),
        cancellation_reason=reason,
        cancellation_fee=fee,
    )
    text = "The ride was cancelled by support." if is_owner else "The client cancelled the ride."
    _tell(booking.driver.user, NotificationType.RIDE_CANCELLED, "Ride cancelled", text, booking)
    if is_owner:
        _tell(booking.client.user, NotificationType.RIDE_CANCELLED, "Ride cancelled", text, booking)
    _release(booking)
    return booking


def _expire(booking):
    _move(booking, S.EXPIRED, note="No answer in time")
    _tell(
        booking.client.user,
        NotificationType.RIDE_EXPIRED,
        "No answer",
        "The driver did not answer in time. Please choose another one.",
        booking,
    )


def _expire_overdue(queryset):
    overdue = queryset.filter(status=S.PENDING, expires_at__lte=timezone.now())
    count = 0
    for booking in overdue.select_for_update(of=("self",), skip_locked=True):
        _expire(booking)
        count += 1
    return count


@transaction.atomic
def expire_overdue():
    return _expire_overdue(Booking.objects.all())


# --- Rating ------------------------------------------------------------------


@transaction.atomic
def rate(booking_id, user, score, comment=""):
    booking = _lock(booking_id)
    if booking.client.user_id != user.id:
        raise DomainError("NOT_FOUND", "Not found.", 404)
    _require(booking, S.COMPLETED)
    if Rating.objects.filter(booking=booking).exists():
        raise DomainError("ALREADY_RATED", "You have already rated this ride.")
    rating = Rating.objects.create(booking=booking, score=score, comment=comment)
    driver = DriverProfile.objects.select_for_update().get(pk=booking.driver_id)
    totals = Rating.objects.filter(booking__driver=driver).aggregate(average=Avg("score"), count=Count("id"))
    driver.rating_average, driver.rating_count = round(totals["average"], 2), totals["count"]
    driver.save(update_fields=["rating_average", "rating_count", "updated_at"])
    return rating
