import hashlib
import hmac
import json
import time
from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APIClient

from apps.notifications.models import Notification
from apps.payments.models import Payment
from apps.payments.providers import Checkout, GatewayProvider
from apps.subscriptions.models import DriverSubscription
from apps.subscriptions.tasks import expire_subscriptions, send_expiry_reminders

from .conftest import API


def start(driver, plan, monkeypatch):
    monkeypatch.setattr(GatewayProvider, "create_checkout", lambda self, p: Checkout("ref-1", "https://pay.example/1"))
    r = driver.post(f"{API}/payments/subscription", {"planId": str(plan.id), "amount": "1"})
    assert r.status_code == 201, r.json()
    return r.json()


def webhook(payment, secret="test-webhook-secret", at=None, **changes):
    body = json.dumps(
        {"eventId": "e1", "paymentId": payment["id"], "status": "SUCCEEDED", "amount": "50000.00", "currency": "BIF"}
        | changes
    ).encode()
    t = int(at or time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return APIClient().post(
        f"{API}/payments/webhooks/gateway", body, content_type="application/json", HTTP_X_SIGNATURE=f"t={t},v1={sig}"
    )


def test_payment_activates_once(make_driver, plan, monkeypatch):
    driver = make_driver(subscribed=False, available=False)
    go = lambda: driver.post(f"{API}/drivers/me/availability", {"isAvailable": True})  # noqa: E731
    assert go().status_code == 402
    payment = start(driver, plan, monkeypatch)
    assert payment["amount"] == "50000.00"  # from the plan, not from the app
    assert start(driver, plan, monkeypatch)["id"] == payment["id"]
    assert webhook(payment).status_code == 204
    first = DriverSubscription.objects.get().expires_at
    assert first > timezone.now() + timedelta(days=27)
    assert webhook(payment).status_code == 204
    assert webhook(payment, eventId="e2").status_code == 204
    assert DriverSubscription.objects.get().expires_at == first
    driver.user.refresh_from_db()
    assert go().status_code == 200


def test_bad_webhooks_change_nothing(make_driver, plan, monkeypatch):
    payment = start(make_driver(subscribed=False), plan, monkeypatch)
    assert webhook(payment, secret="wrong").status_code == 400
    assert webhook(payment, at=time.time() - 3600).status_code == 400
    assert webhook(payment, amount="5").status_code == 400
    assert webhook(payment, currency="USD").status_code == 400
    assert webhook({"id": "not-a-uuid"}).status_code == 400
    assert APIClient().post(f"{API}/payments/webhooks/gateway", {}).status_code == 400
    assert APIClient().post(f"{API}/payments/webhooks/manual", {}).status_code == 400
    assert Payment.objects.get().status == "PENDING"
    assert webhook(payment).status_code == 204  # the refused amount did not use up the event


def test_renewal_keeps_remaining_time(make_driver, plan, owner):
    driver = make_driver()
    before = driver.driver.subscription.expires_at
    r = owner.post(f"{API}/admin/drivers/{driver.driver.id}/subscription/renew", {"planId": str(plan.id)})
    assert r.status_code == 200
    assert DriverSubscription.objects.get().expires_at >= before + timedelta(days=28)


def test_payment_does_not_lift_a_suspension(make_driver, plan, owner, monkeypatch):
    driver = make_driver(subscribed=False)
    payment = start(driver, plan, monkeypatch)
    owner.post(f"{API}/admin/drivers/{driver.driver.id}/subscription/suspend")
    webhook(payment)
    assert DriverSubscription.objects.get().status == "SUSPENDED"
    r = owner.post(f"{API}/admin/drivers/{driver.driver.id}/subscription/resume")
    assert r.json()["subscription"]["status"] == "ACTIVE"


def test_expiry_takes_the_driver_offline(make_driver):
    driver = make_driver()
    DriverSubscription.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    expire_subscriptions()
    driver.driver.refresh_from_db()
    assert not driver.driver.is_available
    assert DriverSubscription.objects.get().status == "EXPIRED"
    assert Notification.objects.filter(type="SUBSCRIPTION_EXPIRED").count() == 1


def test_each_reminder_is_sent_once(make_driver):
    make_driver()
    sent = lambda: Notification.objects.filter(type="SUBSCRIPTION_EXPIRING").count()  # noqa: E731
    send_expiry_reminders()
    assert sent() == 0
    for days, expected in ((6, 1), (6, 1), (2, 2), (0.5, 3), (0.5, 3)):
        DriverSubscription.objects.update(expires_at=timezone.now() + timedelta(days=days))
        send_expiry_reminders()
        assert sent() == expected
