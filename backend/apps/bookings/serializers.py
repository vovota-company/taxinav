from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.common.geo import LatLngSerializer
from apps.drivers.geolocation import picture_url

from .models import DRIVER_BUSY, Booking, BookingHistory, Rating, Trip


class CreateBookingSerializer(serializers.Serializer):
    driver_id = serializers.UUIDField()
    pickup = LatLngSerializer()
    destination = LatLngSerializer()
    pickup_address = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    destination_address = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    max_price = serializers.DecimalField(
        12, 2, required=False, help_text="The price shown to the client. A higher price now answers 409 PRICE_CHANGED."
    )


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class RatingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Rating
        fields = ["score", "comment", "created_at"]
        read_only_fields = ["created_at"]


class TripSerializer(serializers.ModelSerializer):
    class Meta:
        model = Trip
        fields = ["distance_km", "waiting_minutes", "duration_minutes", "fare_breakdown", "started_at", "completed_at"]
        read_only_fields = fields


class BookingClientSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(source="user.full_name")
    phone = serializers.SerializerMethodField(help_text="Only once the ride is accepted.")
    picture_url = serializers.CharField(source="user.avatar_url")

    @extend_schema_field(str)
    def get_phone(self, obj):
        return obj.user.phone if self.context.get("contact") else ""


class BookingDriverSerializer(BookingClientSerializer):
    picture_url = serializers.SerializerMethodField()
    rating_average = serializers.DecimalField(3, 2)
    rating_count = serializers.IntegerField()

    @extend_schema_field(str)
    def get_picture_url(self, obj):
        return picture_url(obj)


class DriverPositionSerializer(LatLngSerializer):
    heading = serializers.FloatField(allow_null=True)
    updated_at = serializers.DateTimeField()


class BookingSerializer(serializers.ModelSerializer):
    client = serializers.SerializerMethodField()
    driver = serializers.SerializerMethodField()
    vehicle = serializers.SerializerMethodField()
    driver_position = serializers.SerializerMethodField(help_text="Only between acceptance and completion.")
    trip = TripSerializer(read_only=True, allow_null=True)
    rating = RatingSerializer(read_only=True, allow_null=True)

    class Meta:
        model = Booking
        fields = [
            "id",
            "client_id",
            "driver_id",
            "client",
            "driver",
            "vehicle",
            "status",
            "pickup_latitude",
            "pickup_longitude",
            "pickup_address",
            "destination_latitude",
            "destination_longitude",
            "destination_address",
            "trip_distance_km",
            "pickup_distance_km",
            "pickup_duration_minutes",
            "estimated_duration_minutes",
            "route_polyline",
            "estimated_price",
            "final_price",
            "pickup_fee",
            "currency",
            "cancellation_reason",
            "cancellation_fee",
            "driver_position",
            "trip",
            "rating",
            "expires_at",
            "requested_at",
            "accepted_at",
            "arrived_at",
            "started_at",
            "completed_at",
            "cancelled_at",
        ]
        read_only_fields = fields

    @extend_schema_field(BookingClientSerializer)
    def get_client(self, obj):
        return BookingClientSerializer(obj.client, context={"contact": obj.status in DRIVER_BUSY}).data

    @extend_schema_field(BookingDriverSerializer)
    def get_driver(self, obj):
        return BookingDriverSerializer(obj.driver, context={"contact": obj.status in DRIVER_BUSY}).data

    @extend_schema_field(str)
    def get_vehicle(self, obj):
        v = obj.vehicle
        return f"{v.color} {v.make} {v.model}, {v.plate_number}" if v else ""

    @extend_schema_field(DriverPositionSerializer(allow_null=True))
    def get_driver_position(self, obj):
        location = getattr(obj.driver, "location", None)
        if location is None or obj.status not in DRIVER_BUSY:
            return None
        return DriverPositionSerializer(
            {
                "latitude": location.point.y,
                "longitude": location.point.x,
                "heading": location.heading,
                "updated_at": location.recorded_at,
            }
        ).data


class BookingHistorySerializer(serializers.ModelSerializer):
    actor_name = serializers.CharField(source="actor.full_name", default="", read_only=True)

    class Meta:
        model = BookingHistory
        fields = ["id", "from_status", "to_status", "actor_name", "note", "created_at"]
        read_only_fields = fields


class CancellationPreviewSerializer(serializers.Serializer):
    fee = serializers.DecimalField(12, 2)
    currency = serializers.CharField()
