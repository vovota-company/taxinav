from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from apps.accounts.services import ensure_profile
from apps.common.permissions import IsClient, IsDriver

from . import services
from .filters import BookingFilter
from .models import CLIENT_BUSY, DRIVER_BUSY, Booking
from .serializers import (
    BookingHistorySerializer,
    BookingSerializer,
    CancellationPreviewSerializer,
    CancelSerializer,
    CreateBookingSerializer,
    RatingSerializer,
)


class IsRider(BasePermission):
    """A client or a driver. Owners use the admin endpoints."""

    def has_permission(self, request, view):
        return bool(request.user.is_authenticated and request.user.role in ("CLIENT", "DRIVER"))


class MyBookingsMixin:
    serializer_class = BookingSerializer
    queryset = Booking.objects.none()
    permission_classes = [IsRider]
    filterset_class = BookingFilter
    ordering_fields = ["requested_at", "estimated_price", "trip_distance_km"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Booking.objects.none()
        user = self.request.user
        return Booking.objects.for_display().filter(Q(client__user=user) | Q(driver__user=user))

    def show(self, booking, status=200):
        fresh = Booking.objects.for_display().get(pk=booking.pk)
        return Response(BookingSerializer(fresh).data, status=status)


@extend_schema(tags=["Bookings"])
@extend_schema_view(
    list=extend_schema(summary="My bookings"),
    retrieve=extend_schema(summary="One of my bookings"),
)
class BookingViewSet(MyBookingsMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    def get_permissions(self):
        roles = {
            "create": IsClient,
            "cancel": IsClient,
            "cancellation_fee": IsClient,
            "rate": IsClient,
            "accept": IsDriver,
            "refuse": IsDriver,
        }
        return [roles.get(self.action, IsRider)()]

    def get_throttles(self):
        if self.action == "create":
            self.throttle_scope = "booking"
        return super().get_throttles()

    @extend_schema(
        summary="Request a ride",
        description="The server recalculates the route, the pickup fee and the price. The driver has a limited time to "
        "answer.",
        request=CreateBookingSerializer,
        responses={201: BookingSerializer},
    )
    def create(self, request, version):
        s = CreateBookingSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        ensure_profile(request.user)
        booking = services.create_booking(
            request.user,
            d["driver_id"],
            (d["pickup"]["latitude"], d["pickup"]["longitude"]),
            (d["destination"]["latitude"], d["destination"]["longitude"]),
            d["pickup_address"],
            d["destination_address"],
            d.get("max_price"),
        )
        return self.show(booking, 201)

    @extend_schema(
        summary="My current ride",
        description="The unfinished booking, or 204 when there is none. Apps call it on start and after reconnecting.",
        responses={200: BookingSerializer, 204: None},
        filters=False,
    )
    @action(detail=False, pagination_class=None, filter_backends=[])
    def current(self, request, version):
        statuses = CLIENT_BUSY if request.user.role == "CLIENT" else DRIVER_BUSY
        booking = self.get_queryset().filter(status__in=statuses).first()
        return Response(BookingSerializer(booking).data) if booking else Response(status=204)

    @extend_schema(summary="Accept a request (driver)", request=None, responses=BookingSerializer)
    @action(detail=True, methods=["post"])
    def accept(self, request, version, pk=None):
        return self.show(services.accept(pk, request.user))

    @extend_schema(summary="Refuse a request (driver)", request=None, responses=BookingSerializer)
    @action(detail=True, methods=["post"])
    def refuse(self, request, version, pk=None):
        return self.show(services.refuse(pk, request.user))

    @extend_schema(
        summary="Cancel my ride (client)",
        description="Free while pending and during the free period. Later, `cancellationFee` is recorded.",
        request=CancelSerializer,
        responses=BookingSerializer,
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, version, pk=None):
        s = CancelSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self.show(services.cancel(pk, request.user, s.validated_data["reason"]))

    @extend_schema(summary="What cancelling would cost now", responses=CancellationPreviewSerializer)
    @action(detail=True, url_path="cancellation-fee")
    def cancellation_fee(self, request, version, pk=None):
        booking = self.get_object()
        return Response({"fee": str(services.cancellation_fee(booking)), "currency": booking.currency})

    @extend_schema(summary="Rate the driver (client)", request=RatingSerializer, responses={201: RatingSerializer})
    @action(detail=True, methods=["post"])
    def rate(self, request, version, pk=None):
        s = RatingSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        rating = services.rate(pk, request.user, s.validated_data["score"], s.validated_data.get("comment", ""))
        return Response(RatingSerializer(rating).data, status=201)


@extend_schema(tags=["Trips"])
class TripViewSet(MyBookingsMixin, viewsets.GenericViewSet):
    """Only the assigned driver can use these."""

    permission_classes = [IsDriver]
    filter_backends = []

    @extend_schema(summary="I am at the pickup point", request=None, responses=BookingSerializer)
    @action(detail=True, methods=["post"])
    def arrive(self, request, version, pk=None):
        return self.show(services.arrive(pk, request.user))

    @extend_schema(summary="Start the trip", request=None, responses=BookingSerializer)
    @action(detail=True, methods=["post"])
    def start(self, request, version, pk=None):
        return self.show(services.start(pk, request.user))

    @extend_schema(
        summary="Complete the trip",
        description="Works out the final price from the route distance, real duration (twice the estimate at most), "
        "the pickup fee and the waiting fee.",
        request=None,
        responses=BookingSerializer,
    )
    @action(detail=True, methods=["post"])
    def complete(self, request, version, pk=None):
        return self.show(services.complete(pk, request.user))


@extend_schema(tags=["History"])
@extend_schema_view(list=extend_schema(summary="My finished rides"))
class HistoryViewSet(MyBookingsMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    def get_queryset(self):
        return super().get_queryset().exclude(status__in=CLIENT_BUSY)

    @extend_schema(summary="Status changes of a ride", responses=BookingHistorySerializer(many=True), filters=False)
    @action(detail=True, pagination_class=None, filter_backends=[])
    def events(self, request, version, pk=None):
        booking = get_object_or_404(MyBookingsMixin.get_queryset(self), pk=pk)
        return Response(BookingHistorySerializer(booking.history.select_related("actor"), many=True).data)
