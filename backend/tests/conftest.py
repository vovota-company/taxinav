from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.accounts.services import ensure_profile
from apps.common.geo import make_point
from apps.drivers.models import ApprovalStatus, DriverLocation, Vehicle
from apps.pricing.models import PricingConfiguration
from apps.subscriptions.models import SubscriptionPlan, SubscriptionStatus

PICKUP = {"latitude": -3.3822, "longitude": 29.3644}
DESTINATION = {"latitude": -3.3400, "longitude": 29.3900}
API = "/api/v1"


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()


@pytest.fixture
def pricing(db):
    return PricingConfiguration.objects.create(
        currency="BIF",
        base_fare=2000,
        price_per_km=1000,
        price_per_minute=100,
        minimum_fare=3000,
        free_pickup_km=1,
        pickup_price_per_km=500,
        free_waiting_minutes=5,
        waiting_price_per_minute=200,
        free_cancellation_minutes=3,
        cancellation_fee=1500,
        rounding_step=100,
    )


@pytest.fixture
def plan(db):
    return SubscriptionPlan.objects.create(name="Monthly", price=50000, currency="BIF")


def as_user(user):
    client = APIClient()
    client.force_authenticate(user)
    client.user = user
    return client


@pytest.fixture
def make_client(db):
    def make(n=1):
        user = User.objects.create_user(email=f"client{n}@example.com", role=Role.CLIENT, full_name=f"Client {n}")
        ensure_profile(user)
        return as_user(user)

    return make


@pytest.fixture
def make_driver(db, plan):
    def make(n=1, lat=-3.3830, lng=29.3650, subscribed=True, approved=True, available=True):
        user = User.objects.create_user(
            email=f"driver{n}@example.com", role=Role.DRIVER, full_name=f"Driver {n}", phone="+25771000000"
        )
        ensure_profile(user)
        driver = user.driver_profile
        driver.approval_status = ApprovalStatus.APPROVED if approved else ApprovalStatus.PENDING
        driver.is_available = available
        driver.save()
        if subscribed:
            sub = driver.subscription
            sub.plan, sub.status = plan, SubscriptionStatus.ACTIVE
            sub.expires_at = timezone.now() + timedelta(days=20)
            sub.save()
        Vehicle.objects.create(
            driver=driver, make="Toyota", model="Vitz", year=2015, color="White", plate_number=f"P{n}", is_active=True
        )
        DriverLocation.objects.create(driver=driver, point=make_point(lat, lng), recorded_at=timezone.now())
        api = as_user(user)
        api.driver = driver
        return api

    return make


@pytest.fixture
def owner(db):
    return as_user(
        User.objects.create_user(email="owner@example.com", role=Role.OWNER, password="a-long-pass-phrase-9")
    )


@pytest.fixture
def book(pricing):
    def do(client, driver, **extra):
        body = {"driverId": str(driver.driver.id), "pickup": PICKUP, "destination": DESTINATION, **extra}
        return client.post(f"{API}/bookings", body)

    return do
