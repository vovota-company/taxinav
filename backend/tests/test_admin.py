from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.backoffice.models import AdminActionLog
from apps.payments.models import Payment
from apps.pricing.models import PricingConfiguration

from .conftest import API


def test_approve_and_reject(make_driver, owner):
    driver = make_driver(approved=False, available=False)
    url = f"{API}/admin/drivers/{driver.driver.id}"
    assert owner.post(f"{url}/reject", {}).status_code == 400
    assert owner.post(f"{url}/approve").json()["approvalStatus"] == "APPROVED"
    driver.post(f"{API}/drivers/me/availability", {"isAvailable": True})
    r = owner.post(f"{url}/reject", {"reason": "Licence expired"}).json()
    assert r["approvalStatus"] == "REJECTED" and not r["isAvailable"]
    assert set(AdminActionLog.objects.values_list("action", flat=True)) == {"driver.approve", "driver.reject"}


def test_new_prices_do_not_touch_existing_bookings(make_client, make_driver, book, owner, pricing):
    driver = make_driver()
    bid = book(make_client(), driver).json()["id"]
    new = owner.get(f"{API}/admin/pricing").json() | {"pricePerKm": "9000.00"}
    assert owner.put(f"{API}/admin/pricing", new).status_code == 200
    assert PricingConfiguration.objects.count() == 2
    for group, name in (("bookings", "accept"), ("trips", "arrive"), ("trips", "start"), ("trips", "complete")):
        r = driver.post(f"{API}/{group}/{bid}/{name}")
        assert r.status_code == 200
    assert Decimal(r.json()["finalPrice"]) < 15000
    assert owner.put(f"{API}/admin/pricing", new | {"baseFare": "-1"}).status_code == 400


def test_manual_payment(make_driver, plan, owner, settings):
    settings.PAYMENT_PROVIDER = "manual"
    driver = make_driver(subscribed=False)
    pid = driver.post(f"{API}/payments/subscription", {"planId": str(plan.id)}).json()["id"]
    assert driver.post(f"{API}/admin/payments/{pid}/confirm").status_code == 403
    assert owner.post(f"{API}/admin/payments/{pid}/confirm").json()["status"] == "SUCCEEDED"
    assert owner.post(f"{API}/admin/payments/{pid}/confirm").status_code == 409
    driver.user.refresh_from_db()
    assert driver.get(f"{API}/subscriptions/me").json()["isUsable"]
    assert Payment.objects.get().confirmed_by == owner.user


def test_dashboard_and_lists(make_client, make_driver, book, owner):
    driver = make_driver()
    bid = book(make_client(), driver).json()["id"]
    d = owner.get(f"{API}/admin/dashboard?days=7").json()
    assert (d["totalClients"], d["totalDrivers"], d["availableDrivers"], d["activeBookings"]) == (1, 1, 1, 1)
    assert len(d["daily"]) == 7 and d["daily"][-1]["bookings"] == 1
    assert len(owner.get(f"{API}/admin/live-map").json()) == 1
    q = f"{API}/admin/bookings?driver={driver.driver.id}"
    assert owner.get(f"{q}&status=PENDING").json()["count"] == 1
    assert owner.get(f"{q}&status=COMPLETED").json()["count"] == 0
    assert owner.get(f"{q}&date_to=2020-01-01").json()["count"] == 0
    assert len(owner.get(f"{API}/admin/bookings/{bid}").json()["history"]) == 1
    assert owner.post(f"{API}/admin/bookings/{bid}/cancel", {"reason": "Test"}).json()["status"] == "CANCELLED"
    for path in ("users", "drivers", "subscriptions", "payments", "pricing/history", "audit-logs", "settings", "plans"):
        assert owner.get(f"{API}/admin/{path}").status_code == 200, path


def test_disabling_a_driver(make_driver, owner):
    driver = make_driver()
    assert owner.post(f"{API}/admin/users/{driver.user.id}/deactivate").json()["isActive"] is False
    driver.driver.refresh_from_db()
    assert not driver.driver.is_available
    assert owner.post(f"{API}/admin/users/{owner.user.id}/deactivate").status_code == 409


def test_settings_validation(owner):
    assert owner.patch(f"{API}/admin/settings", {"nearbyRadiusKm": 50}).status_code == 400
    assert owner.patch(f"{API}/admin/settings", {"bookingTimeoutSeconds": 60}).json()["bookingTimeoutSeconds"] == 60


@pytest.fixture
def private_files(tmp_path, monkeypatch):
    from apps.drivers.models import DriverDocument

    storage = DriverDocument._meta.get_field("file").storage
    monkeypatch.setattr(storage, "_location", str(tmp_path), raising=False)
    for name in ("base_location", "location"):
        storage.__dict__[name] = str(tmp_path)
    yield
    for name in ("base_location", "location"):
        storage.__dict__.pop(name, None)


def test_documents_are_private_and_checked(make_driver, make_client, owner, private_files):
    driver, other = make_driver(1, approved=False), make_driver(2)
    url = f"{API}/drivers/me/documents"

    def upload(content, name="x.pdf"):
        file = SimpleUploadedFile(name, content, "application/pdf")
        return driver.post(url, {"type": "DRIVING_LICENSE", "file": file}, format="multipart")

    assert upload(b"<html><script>alert(1)</script>").status_code == 400
    r = upload(b"%PDF-1.4 test")
    assert r.status_code == 201, r.content
    doc = r.json()["id"]
    assert "file" not in r.json()
    assert b"".join(driver.get(f"{url}/{doc}/file").streaming_content) == b"%PDF-1.4 test"
    assert other.get(f"{url}/{doc}/file").status_code == 404
    assert owner.get(f"{API}/admin/drivers/{driver.driver.id}/documents/{doc}").status_code == 200
    assert owner.get(f"{API}/admin/drivers/{other.driver.id}/documents/{doc}").status_code == 404


def test_vehicles(make_driver):
    a, b = make_driver(1, available=False), make_driver(2)
    body = {"make": "Suzuki", "model": "Swift", "year": 2018, "color": "Red", "plateNumber": "ab 1", "seats": 4}
    second = a.post(f"{API}/vehicles", body).json()
    assert second["plateNumber"] == "AB 1" and not second["isActive"]
    assert b.post(f"{API}/vehicles", body).status_code == 400  # plate already used
    assert b.post(f"{API}/vehicles/{second['id']}/activate").status_code == 404
    assert a.post(f"{API}/vehicles/{second['id']}/activate").json()["isActive"]
    assert [v["isActive"] for v in a.get(f"{API}/vehicles").json()["results"]] == [True, False]


def test_schema_is_valid_and_docs_open(client, db):
    from drf_spectacular.generators import SchemaGenerator
    from drf_spectacular.validation import validate_schema

    schema = SchemaGenerator(api_version="v1").get_schema(request=None, public=True)
    validate_schema(schema)
    for path, methods in schema["paths"].items():
        for method, op in methods.items():
            assert op.get("summary") and op.get("tags"), f"{method} {path} is not documented"
    assert client.get("/api/docs").status_code == 200
