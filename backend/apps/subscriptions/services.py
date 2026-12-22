from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.utils import timezone

from apps.common.exceptions import DomainError
from apps.notifications.models import NotificationType
from apps.notifications.services import notify

from .models import DriverSubscription, SubscriptionStatus


def _lock(driver):
    DriverSubscription.objects.get_or_create(driver=driver)
    return DriverSubscription.objects.select_for_update().get(driver=driver)


@transaction.atomic
def extend(driver, plan, lift_suspension=False):
    """Add one plan period. Time left on the current period is kept."""
    sub = _lock(driver)
    now = timezone.now()
    running = sub.expires_at and sub.expires_at > now
    if not running:
        sub.started_at = now
    sub.expires_at = (sub.expires_at if running else now) + relativedelta(months=plan.duration_months)
    sub.plan = plan
    sub.last_reminder_days = None
    # A payment never lifts a suspension: only the owner does.
    if sub.status != SubscriptionStatus.SUSPENDED or lift_suspension:
        sub.status = SubscriptionStatus.ACTIVE
    sub.save()
    if sub.status == SubscriptionStatus.ACTIVE:
        notify(
            driver.user,
            NotificationType.SUBSCRIPTION_ACTIVATED,
            "Subscription active",
            f"Your subscription is active until {timezone.localtime(sub.expires_at):%d/%m/%Y}.",
        )
    return sub


@transaction.atomic
def suspend(driver):
    from apps.drivers.services import take_offline

    sub = _lock(driver)
    sub.status = SubscriptionStatus.SUSPENDED
    sub.save(update_fields=["status", "updated_at"])
    take_offline(driver)
    notify(
        driver.user,
        NotificationType.SUBSCRIPTION_SUSPENDED,
        "Subscription suspended",
        "You cannot receive rides. Please contact support.",
    )
    return sub


@transaction.atomic
def resume(driver):
    """Lift a suspension without adding time."""
    sub = _lock(driver)
    if sub.status != SubscriptionStatus.SUSPENDED:
        raise DomainError("NOT_SUSPENDED", "This subscription is not suspended.")
    usable = sub.expires_at and sub.expires_at > timezone.now()
    sub.status = SubscriptionStatus.ACTIVE if usable else SubscriptionStatus.EXPIRED
    sub.save(update_fields=["status", "updated_at"])
    return sub
