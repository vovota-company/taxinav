from rest_framework import serializers

from apps.subscriptions.models import SubscriptionPlan

from .models import Payment


class PaymentSerializer(serializers.ModelSerializer):
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    driver_name = serializers.CharField(source="driver.user.full_name", read_only=True)

    class Meta:
        model = Payment
        fields = [
            "id",
            "driver",
            "driver_name",
            "plan",
            "plan_name",
            "amount",
            "currency",
            "provider",
            "provider_reference",
            "checkout_url",
            "status",
            "paid_at",
            "created_at",
        ]
        read_only_fields = fields


class StartPaymentSerializer(serializers.Serializer):
    plan_id = serializers.PrimaryKeyRelatedField(queryset=SubscriptionPlan.objects.filter(is_active=True))


class WebhookSerializer(serializers.Serializer):
    event_id = serializers.CharField()
    payment_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=["SUCCEEDED", "FAILED"])
    amount = serializers.DecimalField(12, 2)
    currency = serializers.CharField()
    reference = serializers.CharField(required=False)
