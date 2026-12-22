from rest_framework import serializers

from .models import DriverSubscription, SubscriptionPlan


class PlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPlan
        fields = ["id", "name", "description", "price", "currency", "duration_months", "is_active"]
        read_only_fields = ["id"]

    def validate_currency(self, value):
        return value.upper()


class SubscriptionSerializer(serializers.ModelSerializer):
    plan = PlanSerializer(read_only=True)
    is_usable = serializers.BooleanField(read_only=True, help_text="Active and not past its expiry date.")

    class Meta:
        model = DriverSubscription
        fields = ["id", "status", "is_usable", "plan", "started_at", "expires_at"]
        read_only_fields = fields
