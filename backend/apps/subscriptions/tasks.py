from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from apps.backoffice.models import SystemSettings
from apps.drivers.services import take_offline
from apps.notifications.models import NotificationType
from apps.notifications.services import notify

from .models import DriverSubscription, SubscriptionStatus


@shared_task
def expire_subscriptions():
    now = timezone.now()
    due = DriverSubscription.objects.filter(status=SubscriptionStatus.ACTIVE, expires_at__lte=now)
    for pk in list(due.values_list("pk", flat=True)):
        with transaction.atomic():
            sub = due.select_for_update(skip_locked=True).filter(pk=pk).first()
            if sub is None:
                continue
            sub.status = SubscriptionStatus.EXPIRED
            sub.save(update_fields=["status", "updated_at"])
            take_offline(sub.driver)
            notify(
                sub.driver.user,
                NotificationType.SUBSCRIPTION_EXPIRED,
                "Subscription expired",
                "Renew your subscription to receive rides again.",
            )


@shared_task
def send_expiry_reminders():
    now = timezone.now()
    for days in sorted(SystemSettings.load().subscription_reminder_days):
        due = DriverSubscription.objects.filter(
            status=SubscriptionStatus.ACTIVE, expires_at__gt=now, expires_at__lte=now + timedelta(days=days)
        ).select_related("driver__user")
        for sub in due:
            with transaction.atomic():
                # Claim the reminder first, so that two workers cannot both send it.
                fresh = DriverSubscription.objects.filter(pk=sub.pk).exclude(last_reminder_days__lte=days)
                if not fresh.update(last_reminder_days=days):
                    continue
                notify(
                    sub.driver.user,
                    NotificationType.SUBSCRIPTION_EXPIRING,
                    "Subscription ending soon",
                    f"Your subscription ends on {timezone.localtime(sub.expires_at):%d/%m/%Y}. Renew to keep driving.",
                )
