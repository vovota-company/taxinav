from datetime import timedelta

from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.bookings.models import CLIENT_BUSY, Booking, BookingStatus
from apps.drivers.models import ApprovalStatus, DriverProfile
from apps.payments.models import Payment, PaymentStatus
from apps.pricing.services import active_pricing
from apps.subscriptions.models import DriverSubscription, SubscriptionStatus


def dashboard(days):
    now = timezone.now()
    first = timezone.localdate() - timedelta(days=days - 1)
    drivers = DriverProfile.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(approval_status=ApprovalStatus.APPROVED, user__is_active=True)),
        pending=Count("id", filter=Q(approval_status=ApprovalStatus.PENDING)),
        available=Count("id", filter=Q(is_available=True)),
    )
    usable = Q(status=SubscriptionStatus.ACTIVE, expires_at__gt=now)
    subs = DriverSubscription.objects.aggregate(
        active=Count("id", filter=usable),
        expired=Count(
            "id", filter=Q(status=SubscriptionStatus.EXPIRED) | Q(status=SubscriptionStatus.ACTIVE, expires_at__lte=now)
        ),
    )
    done = Q(status=BookingStatus.COMPLETED)
    rides = Booking.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status__in=CLIENT_BUSY)),
        completed=Count("id", filter=done),
        cancelled=Count("id", filter=Q(status=BookingStatus.CANCELLED)),
        revenue=Sum("final_price", filter=done),
        km=Avg("trip_distance_km", filter=done),
        price=Avg("final_price", filter=done),
    )
    paid = Payment.objects.filter(status=PaymentStatus.SUCCEEDED)
    by_day = {
        r["day"]: r
        for r in Booking.objects.annotate(day=TruncDate("requested_at"))
        .filter(day__gte=first)
        .values("day")
        .annotate(bookings=Count("id"), completed=Count("id", filter=done), revenue=Sum("final_price", filter=done))
        .order_by()
    }
    subs_by_day = {
        r["day"]: r["amount"]
        for r in paid.annotate(day=TruncDate("paid_at"))
        .filter(day__gte=first)
        .values("day")
        .annotate(amount=Sum("amount"))
        .order_by()
    }
    daily = []
    for i in range(days):
        day = first + timedelta(days=i)
        row = by_day.get(day, {})
        daily.append(
            {
                "date": day,
                "bookings": row.get("bookings", 0),
                "completed": row.get("completed", 0),
                "ride_revenue": row.get("revenue") or 0,
                "subscription_revenue": subs_by_day.get(day, 0),
            }
        )
    return {
        "currency": active_pricing().currency,
        "total_clients": User.objects.filter(role=Role.CLIENT).count(),
        "total_drivers": drivers["total"],
        "active_drivers": drivers["active"],
        "pending_drivers": drivers["pending"],
        "available_drivers": drivers["available"],
        "active_subscriptions": subs["active"],
        "expired_subscriptions": subs["expired"],
        "total_bookings": rides["total"],
        "active_bookings": rides["active"],
        "completed_bookings": rides["completed"],
        "cancelled_bookings": rides["cancelled"],
        "ride_revenue": rides["revenue"] or 0,
        "subscription_revenue": paid.aggregate(t=Sum("amount"))["t"] or 0,
        "average_trip_km": round(rides["km"] or 0, 2),
        "average_trip_price": round(rides["price"] or 0, 2),
        "daily": daily,
    }
