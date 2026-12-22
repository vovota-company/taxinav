from django.db import transaction

from apps.common.exceptions import DomainError

from .models import ApprovalStatus, DriverLocation, DriverProfile


def check_can_operate(driver):
    """Raise unless this driver is allowed to receive and accept rides."""
    if not driver.user.is_active:
        raise DomainError("ACCOUNT_DISABLED", "This driver account is disabled.", 403)
    if driver.approval_status != ApprovalStatus.APPROVED:
        raise DomainError("DRIVER_NOT_APPROVED", "The driver account is not approved yet.", 403)
    subscription = getattr(driver, "subscription", None)
    if subscription is None or not subscription.is_usable:
        raise DomainError("SUBSCRIPTION_REQUIRED", "An active subscription is needed.", 402)
    if not driver.vehicles.filter(is_active=True).exists():
        raise DomainError("VEHICLE_REQUIRED", "Add a vehicle and set it as active first.")


@transaction.atomic
def set_availability(user, available):
    driver = DriverProfile.objects.select_for_update().get(user=user)
    if available:
        check_can_operate(driver)
    driver.is_available = available
    driver.save(update_fields=["is_available", "updated_at"])
    if not available:
        forget_location(driver)
    return driver


def forget_location(driver):
    from apps.bookings.models import DRIVER_BUSY

    if not driver.bookings.filter(status__in=DRIVER_BUSY).exists():
        DriverLocation.objects.filter(driver=driver).delete()


def take_offline(driver):
    DriverProfile.objects.filter(pk=driver.pk).update(is_available=False)
    forget_location(driver)
