from rest_framework import serializers

from apps.accounts.models import User
from apps.accounts.serializers import UserSerializer
from apps.bookings.serializers import BookingHistorySerializer, BookingSerializer
from apps.drivers.serializers import DriverDocumentSerializer, DriverSerializer
from apps.subscriptions.models import DriverSubscription, SubscriptionPlan
from apps.subscriptions.serializers import SubscriptionSerializer

from .models import AdminActionLog, SystemSettings


class AdminUserSerializer(UserSerializer):
    class Meta(UserSerializer.Meta):
        model = User


class AdminDriverSerializer(DriverSerializer):
    documents = DriverDocumentSerializer(many=True, read_only=True)

    class Meta(DriverSerializer.Meta):
        fields = [*DriverSerializer.Meta.fields, "documents"]
        read_only_fields = fields


class AdminBookingDetailSerializer(BookingSerializer):
    history = BookingHistorySerializer(many=True, read_only=True)

    class Meta(BookingSerializer.Meta):
        fields = [*BookingSerializer.Meta.fields, "history"]
        read_only_fields = fields


class AdminSubscriptionSerializer(SubscriptionSerializer):
    driver_id = serializers.UUIDField(read_only=True)
    driver_name = serializers.CharField(source="driver.user.full_name", read_only=True)
    driver_email = serializers.CharField(source="driver.user.email", read_only=True)

    class Meta(SubscriptionSerializer.Meta):
        model = DriverSubscription
        fields = [*SubscriptionSerializer.Meta.fields, "driver_id", "driver_name", "driver_email"]
        read_only_fields = fields


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class GrantSerializer(serializers.Serializer):
    plan_id = serializers.PrimaryKeyRelatedField(queryset=SubscriptionPlan.objects.all())


class SystemSettingsSerializer(serializers.ModelSerializer):
    subscription_reminder_days = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=28), max_length=6
    )

    class Meta:
        model = SystemSettings
        exclude = ["id", "singleton", "created_at"]
        read_only_fields = ["updated_at"]

    def validate(self, attrs):
        near = attrs.get("nearby_radius_km", self.instance.nearby_radius_km)
        far = attrs.get("max_pickup_radius_km", self.instance.max_pickup_radius_km)
        if far < near:
            raise serializers.ValidationError({"max_pickup_radius_km": "Must be at least the nearby radius."})
        return attrs


class AuditLogSerializer(serializers.ModelSerializer):
    admin_email = serializers.CharField(source="admin.email", read_only=True)

    class Meta:
        model = AdminActionLog
        fields = ["id", "admin_email", "action", "target_type", "target_id", "details", "ip_address", "created_at"]
        read_only_fields = fields


class LiveDriverSerializer(serializers.Serializer):
    driver_id = serializers.UUIDField()
    name = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    heading = serializers.FloatField(allow_null=True)
    on_trip = serializers.BooleanField()
    updated_at = serializers.DateTimeField()


class DailyStatSerializer(serializers.Serializer):
    date = serializers.DateField()
    bookings = serializers.IntegerField()
    completed = serializers.IntegerField()
    ride_revenue = serializers.DecimalField(14, 2)
    subscription_revenue = serializers.DecimalField(14, 2)


class DashboardSerializer(serializers.Serializer):
    currency = serializers.CharField()
    total_clients = serializers.IntegerField()
    total_drivers = serializers.IntegerField()
    active_drivers = serializers.IntegerField(help_text="Approved, with an enabled account.")
    pending_drivers = serializers.IntegerField()
    available_drivers = serializers.IntegerField()
    active_subscriptions = serializers.IntegerField()
    expired_subscriptions = serializers.IntegerField()
    total_bookings = serializers.IntegerField()
    active_bookings = serializers.IntegerField()
    completed_bookings = serializers.IntegerField()
    cancelled_bookings = serializers.IntegerField()
    ride_revenue = serializers.DecimalField(14, 2, help_text="Paid by clients to drivers.")
    subscription_revenue = serializers.DecimalField(14, 2, help_text="Paid by drivers to the platform.")
    average_trip_km = serializers.DecimalField(8, 2)
    average_trip_price = serializers.DecimalField(12, 2)
    daily = DailyStatSerializer(many=True)
