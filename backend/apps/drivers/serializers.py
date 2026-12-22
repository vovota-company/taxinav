from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.serializers import UserSerializer
from apps.common.geo import LatLngSerializer
from apps.subscriptions.serializers import SubscriptionSerializer

from .geolocation import picture_url
from .models import DriverDocument, DriverProfile, Vehicle

SIGNATURES = {b"%PDF-": "application/pdf", b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}
EXTENSIONS = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}


def sniff(upload, allowed):
    """Trust the file's own bytes, not the name or type the client sent."""
    if upload.size > settings.MAX_UPLOAD_BYTES:
        raise serializers.ValidationError("The file is larger than 8 MB.")
    head = upload.read(16)
    upload.seek(0)
    kind = next((t for sig, t in SIGNATURES.items() if head.startswith(sig)), None)
    if kind not in allowed:
        raise serializers.ValidationError("This file type is not allowed.")
    return kind


class VehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = ["id", "make", "model", "year", "color", "plate_number", "seats", "is_active", "created_at"]
        read_only_fields = ["id", "is_active", "created_at"]

    def validate_plate_number(self, value):
        value = " ".join(value.upper().split())
        # Checked here because the model's own check runs before the value is tidied.
        if Vehicle.objects.filter(plate_number=value).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError("A vehicle with this plate number is already registered.")
        return value

    def validate_year(self, value):
        if not 1980 <= value <= timezone.now().year + 1:
            raise serializers.ValidationError("Enter a valid year.")
        return value

    def validate_seats(self, value):
        if not 1 <= value <= 60:
            raise serializers.ValidationError("Enter a number from 1 to 60.")
        return value


class DriverDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = DriverDocument
        fields = ["id", "type", "vehicle", "content_type", "created_at"]
        read_only_fields = fields


class DocumentUploadSerializer(serializers.ModelSerializer):
    class Meta:
        model = DriverDocument
        fields = ["type", "vehicle", "file"]

    def validate_vehicle(self, value):
        if value and value.driver_id != self.context["driver"].id:
            raise serializers.ValidationError("This is not your vehicle.")
        return value

    def validate_file(self, upload):
        self.content_type = sniff(upload, set(EXTENSIONS))
        return upload


class PictureUploadSerializer(serializers.Serializer):
    picture = serializers.ImageField()

    def validate_picture(self, upload):
        self.content_type = sniff(upload, {"image/jpeg", "image/png"})
        return upload


class AvailabilitySerializer(serializers.Serializer):
    is_available = serializers.BooleanField()


class LocationUpdateSerializer(LatLngSerializer):
    heading = serializers.FloatField(min_value=0, max_value=360, required=False, allow_null=True)
    speed = serializers.FloatField(min_value=0, required=False, allow_null=True, help_text="Metres per second.")


class DriverSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)
    picture_url = serializers.SerializerMethodField()
    vehicles = VehicleSerializer(many=True, read_only=True)
    subscription = SubscriptionSerializer(read_only=True)

    class Meta:
        model = DriverProfile
        fields = [
            "id",
            "user",
            "license_number",
            "picture_url",
            "approval_status",
            "rejection_reason",
            "is_available",
            "rating_average",
            "rating_count",
            "vehicles",
            "subscription",
            "created_at",
        ]
        read_only_fields = [f for f in fields if f != "license_number"]

    @extend_schema_field(str)
    def get_picture_url(self, obj):
        return picture_url(obj)


class EarningsPeriodSerializer(serializers.Serializer):
    trips = serializers.IntegerField()
    earnings = serializers.DecimalField(14, 2)
    distance_km = serializers.DecimalField(12, 2)


class EarningsDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    trips = serializers.IntegerField()
    earnings = serializers.DecimalField(14, 2)


class EarningsSerializer(serializers.Serializer):
    currency = serializers.CharField()
    today = EarningsPeriodSerializer()
    week = EarningsPeriodSerializer(help_text="Last 7 days.")
    month = EarningsPeriodSerializer(help_text="Last 30 days.")
    total = EarningsPeriodSerializer()
    daily = EarningsDaySerializer(many=True, help_text="Last 30 days, days without trips left out.")
