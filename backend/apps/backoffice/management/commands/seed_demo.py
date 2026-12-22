import random
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.services import ensure_profile
from apps.bookings.models import Booking, BookingHistory, BookingStatus, Trip
from apps.common.geo import make_point
from apps.drivers.models import ApprovalStatus, DriverLocation, Vehicle
from apps.maps.services import EstimateProvider
from apps.payments.models import Payment, PaymentStatus
from apps.pricing.services import active_pricing, calculate_fare
from apps.subscriptions.models import SubscriptionPlan
from apps.subscriptions.services import extend

CENTRE = (-3.3822, 29.3644)
DRIVERS = ["Jean Ndayizeye", "Aline Irakoze", "Eric Niyonkuru", "Diane Uwimana", "Patrick Hakizimana"]
CLIENTS = ["Grace Kaneza", "Yves Nkurunziza", "Sandrine Iteka"]
CARS = [("Toyota", "Corolla"), ("Toyota", "Vitz"), ("Suzuki", "Swift"), ("Nissan", "Note"), ("Toyota", "Probox")]


class Command(BaseCommand):
    help = "Fill a development database with made-up users and rides. Refuses to run unless DEBUG is on."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo data is only for development (DEBUG=true).")
        call_command("setup_platform", stdout=self.stdout)
        if User.objects.filter(email="driver1@example.com").exists():
            self.stdout.write("Demo data is already there.")
            return
        rnd = random.Random(7)
        now = timezone.now()
        plan, config = SubscriptionPlan.objects.first(), active_pricing()
        User.objects.get_or_create(
            email="owner@example.com", defaults={"role": Role.OWNER, "full_name": "Demo Owner", "password": "!"}
        )
        clients, drivers = [], []
        for i, name in enumerate(CLIENTS, 1):
            user = User.objects.create_user(
                email=f"client{i}@example.com", role=Role.CLIENT, full_name=name, phone=f"+2577900000{i}"
            )
            ensure_profile(user)
            clients.append(user.client_profile)
        for i, name in enumerate(DRIVERS, 1):
            user = User.objects.create_user(
                email=f"driver{i}@example.com", role=Role.DRIVER, full_name=name, phone=f"+2577100000{i}"
            )
            ensure_profile(user)
            driver = user.driver_profile
            make, model = CARS[i - 1]
            Vehicle.objects.create(
                driver=driver,
                make=make,
                model=model,
                year=2012 + i,
                color="White",
                plate_number=f"DEMO {i}",
                is_active=True,
            )
            drivers.append(driver)
            if i == 5:
                continue  # stays unapproved, to show the review
            driver.approval_status = ApprovalStatus.APPROVED
            driver.license_number = f"DL-{1000 + i}"
            if i <= 3:
                Payment.objects.create(
                    driver=driver,
                    plan=plan,
                    amount=plan.price,
                    currency=plan.currency,
                    provider="manual",
                    provider_reference=f"DEMO-{i}",
                    status=PaymentStatus.SUCCEEDED,
                    paid_at=now - timedelta(days=i),
                )
                extend(driver, plan)
                driver.is_available = True
                DriverLocation.objects.create(
                    driver=driver,
                    point=make_point(CENTRE[0] + rnd.uniform(-0.02, 0.02), CENTRE[1] + rnd.uniform(-0.015, 0.02)),
                    recorded_at=now,
                )
            driver.save()
        maps = EstimateProvider()
        for n in range(40):
            at = now - timedelta(days=rnd.randint(0, 28), hours=rnd.randint(1, 12))
            a = (CENTRE[0] + rnd.uniform(-0.03, 0.03), CENTRE[1] + rnd.uniform(-0.01, 0.03))
            b = (CENTRE[0] + rnd.uniform(-0.05, 0.05), CENTRE[1] + rnd.uniform(-0.01, 0.05))
            route = maps.route(a, b)
            fare = calculate_fare(config, route.distance_km, route.duration_minutes)
            done = n % 5 != 0
            end = at + timedelta(minutes=8 + route.duration_minutes)
            booking = Booking.objects.create(
                client=rnd.choice(clients),
                driver=rnd.choice(drivers[:3]),
                pricing=config,
                pickup_latitude=a[0],
                pickup_longitude=a[1],
                pickup_address="Demo pickup",
                destination_latitude=b[0],
                destination_longitude=b[1],
                destination_address="Demo destination",
                trip_distance_km=Decimal(str(route.distance_km)),
                pickup_distance_km=Decimal("1.2"),
                estimated_duration_minutes=route.duration_minutes,
                route_polyline=route.polyline,
                estimated_price=fare.total,
                final_price=fare.total if done else None,
                currency=config.currency,
                status=BookingStatus.COMPLETED if done else BookingStatus.CANCELLED,
                expires_at=at + timedelta(seconds=90),
                accepted_at=at + timedelta(minutes=1),
                arrived_at=at + timedelta(minutes=7) if done else None,
                started_at=at + timedelta(minutes=8) if done else None,
                completed_at=end if done else None,
                cancelled_at=None if done else at + timedelta(minutes=2),
            )
            Booking.objects.filter(pk=booking.pk).update(requested_at=at)
            BookingHistory.objects.create(booking=booking, to_status=booking.status, note="Demo data")
            if done:
                Trip.objects.create(
                    booking=booking,
                    distance_km=booking.trip_distance_km,
                    duration_minutes=route.duration_minutes,
                    fare_breakdown=fare.as_strings(),
                    started_at=booking.started_at,
                    completed_at=end,
                )
        self.stdout.write("Demo data created.")
