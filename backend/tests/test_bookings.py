from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.services import expire_overdue
from apps.common.geo import make_point
from apps.drivers.models import DriverLocation, DriverProfile
from apps.notifications.models import Notification

from .conftest import API, DESTINATION, PICKUP


def step(api, booking_id, name, group="trips"):
    return api.post(f"{API}/{group}/{booking_id}/{name}")


def test_estimate_lists_only_drivers_who_can_drive(make_client, make_driver, pricing):
    good = make_driver(1)
    make_driver(2, subscribed=False)
    make_driver(3, approved=False)
    make_driver(4, available=False)
    stale = make_driver(5)
    DriverLocation.objects.filter(driver=stale.driver).update(recorded_at=timezone.now() - timedelta(hours=1))
    data = make_client().post(f"{API}/pricing/estimate", {"pickup": PICKUP, "destination": DESTINATION}).json()
    assert [d["driverId"] for d in data["drivers"]] == [str(good.driver.id)]
    assert data["distanceKm"] > 0 and data["polyline"]
    assert Decimal(data["drivers"][0]["totalPrice"]) == Decimal(data["fare"]["total"])


def test_a_far_driver_is_offered_with_a_pickup_fee_only_when_nobody_is_near(make_client, make_driver, pricing):
    make_driver(1, lat=-3.30, lng=29.36)  # about 9 km away
    client = make_client()
    body = {"pickup": PICKUP, "destination": DESTINATION}
    far = client.post(f"{API}/pricing/estimate", body).json()
    assert Decimal(far["drivers"][0]["pickupFee"]) > 0
    assert Decimal(far["drivers"][0]["totalPrice"]) > Decimal(far["fare"]["total"])
    near = make_driver(2)
    drivers = client.post(f"{API}/pricing/estimate", body).json()["drivers"]
    assert [d["driverId"] for d in drivers] == [str(near.driver.id)]


def test_drivers_are_sorted_by_road_not_by_straight_line(make_client, make_driver, pricing, monkeypatch):
    from apps.maps.services import EstimateProvider, Route

    close, further = make_driver(1), make_driver(2, lat=-3.39, lng=29.37)
    monkeypatch.setattr(EstimateProvider, "matrix", lambda self, o, d: [Route(9.0, 20), Route(2.0, 5)])
    r = make_client().get(f"{API}/geolocation/nearby-drivers?lat=-3.3822&lng=29.3644").json()
    assert [d["driverId"] for d in r] == [str(further.driver.id), str(close.driver.id)]


def test_full_ride(make_client, make_driver, book, django_capture_on_commit_callbacks):
    client, driver = make_client(), make_driver()
    with django_capture_on_commit_callbacks(execute=True):
        r = book(client, driver)
    assert r.status_code == 201, r.json()
    booking = r.json()
    assert booking["status"] == "PENDING" and booking["driver"]["phone"] == "" and booking["driverPosition"] is None
    bid = booking["id"]
    accepted = step(driver, bid, "accept", "bookings").json()
    assert accepted["status"] == "ACCEPTED" and accepted["driverPosition"]
    assert client.get(f"{API}/bookings/current").json()["driver"]["phone"] == "+25771000000"
    assert step(driver, bid, "start").status_code == 409  # not arrived yet
    assert step(driver, bid, "arrive").json()["status"] == "DRIVER_ARRIVED"
    Booking.objects.filter(pk=bid).update(arrived_at=timezone.now() - timedelta(minutes=10))
    assert step(driver, bid, "start").json()["status"] == "IN_PROGRESS"
    assert client.post(f"{API}/bookings/{bid}/cancel", {}).status_code == 409
    done = step(driver, bid, "complete").json()
    assert done["status"] == "COMPLETED"
    assert Decimal(done["trip"]["fareBreakdown"]["waitingFee"]) == Decimal("1000")  # 5 paid minutes
    assert Decimal(done["finalPrice"]) == Decimal(done["trip"]["fareBreakdown"]["total"])
    assert client.get(f"{API}/bookings/current").status_code == 204
    assert client.get(f"{API}/history/rides").json()["count"] == 1
    events = client.get(f"{API}/history/rides/{bid}/events").json()
    assert [e["toStatus"] for e in events] == ["PENDING", "ACCEPTED", "DRIVER_ARRIVED", "IN_PROGRESS", "COMPLETED"]
    assert driver.get(f"{API}/drivers/me/earnings").json()["today"]["trips"] == 1
    kinds = set(Notification.objects.filter(user=client.user).values_list("type", flat=True))
    assert kinds == {"RIDE_ACCEPTED", "DRIVER_ARRIVED", "TRIP_STARTED", "TRIP_COMPLETED"}
    assert client.post(f"{API}/bookings/{bid}/rate", {"score": 4}).status_code == 201
    assert client.post(f"{API}/bookings/{bid}/rate", {"score": 5}).status_code == 409
    driver.driver.refresh_from_db()
    assert driver.driver.rating_average == 4


def test_prices_sent_by_the_app_are_ignored(make_client, make_driver, book):
    r = book(make_client(), make_driver(), estimatedPrice="1", tripDistanceKm="0.1", pickupFee="0")
    assert Decimal(r.json()["estimatedPrice"]) > 3000


def test_price_above_the_accepted_one_is_refused(make_client, make_driver, book):
    r = book(make_client(), make_driver(), maxPrice="100")
    assert r.status_code == 409 and r.json()["error"]["code"] == "PRICE_CHANGED"
    assert not Booking.objects.exists()


@pytest.mark.parametrize("state", [{"subscribed": False}, {"approved": False}, {"available": False}])
def test_cannot_book_a_driver_who_may_not_drive(make_client, make_driver, book, state):
    assert book(make_client(), make_driver(**state)).json()["error"]["code"] == "DRIVER_UNAVAILABLE"


def test_client_cannot_have_two_rides(make_client, make_driver, book):
    client = make_client()
    assert book(client, make_driver(1)).status_code == 201
    assert book(client, make_driver(2)).json()["error"]["code"] == "ACTIVE_BOOKING_EXISTS"


def test_accepting_one_request_refuses_the_others(make_client, make_driver, book):
    driver = make_driver()
    a, b = book(make_client(1), driver).json(), book(make_client(2), driver).json()
    assert step(driver, a["id"], "accept", "bookings").status_code == 200
    assert Booking.objects.get(pk=b["id"]).status == "REJECTED"
    assert book(make_client(3), driver).json()["error"]["code"] == "DRIVER_UNAVAILABLE"


def test_database_refuses_two_active_rides_for_one_driver(make_client, make_driver, book):
    driver = make_driver()
    a, b = book(make_client(1), driver).json(), book(make_client(2), driver).json()
    Booking.objects.filter(pk=a["id"]).update(status="ACCEPTED")
    with pytest.raises(IntegrityError), transaction.atomic():
        Booking.objects.filter(pk=b["id"]).update(status="ACCEPTED")


def test_driver_whose_subscription_ended_cannot_accept(make_client, make_driver, book):
    driver = make_driver()
    bid = book(make_client(), driver).json()["id"]
    sub = driver.driver.subscription
    sub.expires_at = timezone.now() - timedelta(seconds=1)
    sub.save()
    driver.user.refresh_from_db()
    r = step(driver, bid, "accept", "bookings")
    assert r.status_code == 402 and r.json()["error"]["code"] == "SUBSCRIPTION_REQUIRED"


def test_strangers_cannot_see_or_change_a_ride(make_client, make_driver, book):
    driver, other = make_driver(1), make_driver(2)
    bid = book(make_client(1), driver).json()["id"]
    stranger = make_client(2)
    assert stranger.get(f"{API}/bookings/{bid}").status_code == 404
    assert stranger.post(f"{API}/bookings/{bid}/cancel", {}).status_code == 404
    assert step(other, bid, "accept", "bookings").status_code == 404
    step(driver, bid, "accept", "bookings")
    assert step(other, bid, "arrive").status_code == 404
    assert driver.post(f"{API}/bookings/{bid}/cancel", {}).status_code == 403


def test_refusal(make_client, make_driver, book):
    client, driver = make_client(), make_driver()
    bid = book(client, driver).json()["id"]
    assert step(driver, bid, "refuse", "bookings").json()["status"] == "REJECTED"
    assert book(client, driver).status_code == 201


def test_requests_expire(make_client, make_driver, book):
    client, driver = make_client(), make_driver()
    bid = book(client, driver).json()["id"]
    Booking.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert step(driver, bid, "accept", "bookings").json()["error"]["code"] == "BOOKING_EXPIRED"
    assert Booking.objects.get(pk=bid).status == "EXPIRED"
    book(client, driver)
    Booking.objects.filter(status="PENDING").update(expires_at=timezone.now() - timedelta(seconds=1))
    assert expire_overdue() == 1


def test_cancellation_fee_after_the_free_period(make_client, make_driver, book):
    client, driver = make_client(), make_driver()
    bid = book(client, driver).json()["id"]
    step(driver, bid, "accept", "bookings")
    assert Decimal(client.get(f"{API}/bookings/{bid}/cancellation-fee").json()["fee"]) == 0
    Booking.objects.filter(pk=bid).update(accepted_at=timezone.now() - timedelta(minutes=4))
    assert Decimal(client.post(f"{API}/bookings/{bid}/cancel", {}).json()["cancellationFee"]) == 1500


def test_location_is_refused_unless_needed(make_client, make_driver, book):
    driver = make_driver(available=False)
    url = f"{API}/geolocation/location"
    r = driver.post(url, {"latitude": -3.38, "longitude": 29.36})
    assert r.json()["error"]["code"] == "LOCATION_NOT_NEEDED"
    assert driver.post(url, {"latitude": 95, "longitude": 29}).status_code == 400
    assert driver.post(f"{API}/drivers/me/availability", {"isAvailable": True}).status_code == 200
    assert driver.post(url, {"latitude": -3.38, "longitude": 29.36}).status_code == 204
    driver.post(f"{API}/drivers/me/availability", {"isAvailable": False})
    assert not DriverLocation.objects.filter(driver=driver.driver).exists()


def test_location_is_kept_during_a_ride_and_dropped_after(make_client, make_driver, book):
    driver = make_driver()
    bid = book(make_client(), driver).json()["id"]
    step(driver, bid, "accept", "bookings")
    driver.post(f"{API}/drivers/me/availability", {"isAvailable": False})
    assert DriverLocation.objects.filter(driver=driver.driver).exists()
    for name in ("arrive", "start", "complete"):
        assert step(driver, bid, name).status_code == 200
    assert not DriverLocation.objects.filter(driver=driver.driver).exists()
    assert not DriverProfile.objects.get().is_available


def test_point_order():
    p = make_point(-3.38, 29.36)
    assert (p.y, p.x) == (-3.38, 29.36)
