from rest_framework import serializers

from apps.common.geo import LatLngSerializer

from .models import PricingConfiguration


class PricingConfigurationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PricingConfiguration
        exclude = ["updated_at", "created_by"]
        read_only_fields = ["id", "is_active", "created_at"]

    def validate_currency(self, value):
        value = value.upper()
        if len(value) != 3 or not value.isalpha():
            raise serializers.ValidationError("Use a three-letter currency code.")
        return value

    def validate_rounding_step(self, value):
        if value <= 0:
            raise serializers.ValidationError("Must be more than zero.")
        return value


class FareSerializer(serializers.Serializer):
    base_fare = serializers.DecimalField(12, 2)
    distance_fare = serializers.DecimalField(12, 2)
    time_fare = serializers.DecimalField(12, 2)
    minimum_fare_adjustment = serializers.DecimalField(12, 2)
    pickup_fee = serializers.DecimalField(12, 2)
    waiting_fee = serializers.DecimalField(12, 2)
    total = serializers.DecimalField(12, 2)


class EstimateRequestSerializer(serializers.Serializer):
    pickup = LatLngSerializer()
    destination = LatLngSerializer()


class DriverOptionSerializer(serializers.Serializer):
    driver_id = serializers.UUIDField()
    name = serializers.CharField()
    picture_url = serializers.CharField(allow_blank=True)
    vehicle = serializers.CharField()
    plate_number = serializers.CharField()
    rating_average = serializers.DecimalField(3, 2)
    rating_count = serializers.IntegerField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    pickup_distance_km = serializers.FloatField(help_text="By road.")
    pickup_duration_minutes = serializers.IntegerField()
    pickup_fee = serializers.DecimalField(12, 2)
    total_price = serializers.DecimalField(12, 2, allow_null=True, help_text="Trip price with this driver's fee.")


class EstimateSerializer(serializers.Serializer):
    distance_km = serializers.FloatField()
    duration_minutes = serializers.IntegerField()
    polyline = serializers.CharField()
    is_estimate = serializers.BooleanField()
    currency = serializers.CharField()
    fare = FareSerializer(help_text="Before any pickup fee.")
    drivers = DriverOptionSerializer(many=True, help_text="Nearest by road first.")
