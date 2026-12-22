import os

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Role, User
from apps.backoffice.models import SystemSettings
from apps.pricing.models import PricingConfiguration
from apps.subscriptions.models import SubscriptionPlan


class Command(BaseCommand):
    help = "Create what an empty installation needs: settings, first prices, a plan and the owner. Safe to run again."

    def handle(self, *args, **options):
        SystemSettings.load()
        if not PricingConfiguration.objects.exists():
            PricingConfiguration.objects.create(
                currency=settings.DEFAULT_CURRENCY,
                base_fare=2000,
                price_per_km=1500,
                price_per_minute=100,
                minimum_fare=4000,
                free_pickup_km=3,
                pickup_price_per_km=700,
                free_waiting_minutes=5,
                waiting_price_per_minute=100,
                free_cancellation_minutes=3,
                cancellation_fee=2000,
                rounding_step=100,
            )
            self.stdout.write("Created starter prices. Review them in the dashboard.")
        if not SubscriptionPlan.objects.exists():
            SubscriptionPlan.objects.create(
                name="Monthly", description="Full access for one month", price=50000, currency=settings.DEFAULT_CURRENCY
            )
            self.stdout.write("Created a starter monthly plan. Review its price in the dashboard.")
        for email in settings.OWNER_EMAILS:
            user = User.objects.filter(email=email).first()
            if user is None:
                user = User.objects.create_user(email=email, role=Role.OWNER, full_name="Owner")
                self.stdout.write(f"Created the owner {email}")
            elif user.role != Role.OWNER:
                raise CommandError(f"{email} is already a {user.role} account")
        # Read from the environment so the password is not left in the shell history or the process list.
        password = os.environ.get("OWNER_INITIAL_PASSWORD")
        if password and settings.OWNER_EMAILS:
            owner = User.objects.get(email=settings.OWNER_EMAILS[0])
            if not owner.has_usable_password():
                try:
                    validate_password(password, owner)
                except ValidationError as exc:
                    raise CommandError("; ".join(exc.messages)) from exc
                owner.set_password(password)
                owner.save()
                self.stdout.write("Set the owner's first password.")
