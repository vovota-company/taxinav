import uuid
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.http import FileResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, mixins, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.services import ensure_profile
from apps.common.exceptions import DomainError
from apps.common.geo import LatLngSerializer
from apps.common.permissions import IsClient, IsDriver
from apps.pricing.serializers import DriverOptionSerializer
from apps.pricing.services import active_pricing

from .geolocation import nearby_drivers, update_location
from .models import ApprovalStatus, DriverDocument, Vehicle
from .serializers import (
    EXTENSIONS,
    AvailabilitySerializer,
    DocumentUploadSerializer,
    DriverDocumentSerializer,
    DriverSerializer,
    EarningsSerializer,
    LocationUpdateSerializer,
    PictureUploadSerializer,
    VehicleSerializer,
)
from .services import set_availability, take_offline


class DriverMixin:
    permission_classes = [IsDriver]

    @property
    def driver(self):
        ensure_profile(self.request.user)
        return self.request.user.driver_profile


@extend_schema(tags=["Drivers"], summary="My driver profile")
class DriverMeView(DriverMixin, generics.RetrieveUpdateAPIView):
    serializer_class = DriverSerializer
    http_method_names = ["get", "patch"]

    def get_object(self):
        return self.driver


@extend_schema(tags=["Drivers"])
class DriverPictureView(DriverMixin, APIView):
    parser_classes = [MultiPartParser]

    @extend_schema(summary="Upload my profile picture", request=PictureUploadSerializer, responses=DriverSerializer)
    def post(self, request, version):
        s = PictureUploadSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        driver = self.driver
        old = driver.picture.name
        driver.picture.save(f"{uuid.uuid4().hex}.{EXTENSIONS[s.content_type]}", s.validated_data["picture"])
        if old:
            driver.picture.storage.delete(old)
        return Response(DriverSerializer(driver).data)


@extend_schema(tags=["Drivers"])
class AvailabilityView(DriverMixin, APIView):
    @extend_schema(
        summary="Go online or offline",
        description="Going online needs an approved account, an active subscription and an active vehicle. "
        "Answers 402 `SUBSCRIPTION_REQUIRED` without a subscription.",
        request=AvailabilitySerializer,
        responses=DriverSerializer,
    )
    def post(self, request, version):
        s = AvailabilitySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        ensure_profile(request.user)
        driver = set_availability(request.user, s.validated_data["is_available"])
        return Response(DriverSerializer(driver).data)


@extend_schema(tags=["Drivers"])
class EarningsView(DriverMixin, APIView):
    @extend_schema(summary="My earnings and trip statistics", responses=EarningsSerializer)
    def get(self, request, version):
        done = self.driver.bookings.filter(status="COMPLETED")
        today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)

        def period(since=None):
            qs = done.filter(completed_at__gte=since) if since else done
            r = qs.aggregate(trips=Count("id"), earnings=Sum("final_price"), distance_km=Sum("trip_distance_km"))
            return {k: v or 0 for k, v in r.items()}

        daily = (
            done.filter(completed_at__gte=today - timedelta(days=29))
            .annotate(date=TruncDate("completed_at"))
            .values("date")
            .annotate(trips=Count("id"), earnings=Sum("final_price"))
            .order_by("date")
        )
        data = {
            "currency": active_pricing().currency,
            "today": period(today),
            "week": period(today - timedelta(days=6)),
            "month": period(today - timedelta(days=29)),
            "total": period(),
            "daily": list(daily),
        }
        return Response(EarningsSerializer(data).data)


@extend_schema(tags=["Vehicles"])
@extend_schema_view(
    list=extend_schema(summary="My vehicles"),
    retrieve=extend_schema(summary="One vehicle"),
    create=extend_schema(summary="Add a vehicle", description="The first vehicle becomes the active one."),
    partial_update=extend_schema(summary="Change a vehicle"),
    destroy=extend_schema(summary="Remove a vehicle"),
)
class VehicleViewSet(DriverMixin, viewsets.ModelViewSet):
    serializer_class = VehicleSerializer
    queryset = Vehicle.objects.none()
    http_method_names = ["get", "post", "patch", "delete"]
    filter_backends = []

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Vehicle.objects.none()
        return Vehicle.objects.filter(driver=self.driver)

    @transaction.atomic
    def perform_create(self, serializer):
        driver = type(self.driver).objects.select_for_update().get(pk=self.driver.pk)
        serializer.save(driver=driver, is_active=not driver.vehicles.filter(is_active=True).exists())

    def perform_destroy(self, vehicle):
        if vehicle.is_active and self.driver.is_available:
            raise DomainError("VEHICLE_IN_USE", "Go offline before removing the vehicle in use.")
        vehicle.delete()

    @extend_schema(summary="Use this vehicle", request=None, responses=VehicleSerializer)
    @action(detail=True, methods=["post"])
    def activate(self, request, version, pk=None):
        vehicle = self.get_object()
        with transaction.atomic():
            type(self.driver).objects.select_for_update().get(pk=self.driver.pk)
            self.get_queryset().filter(is_active=True).update(is_active=False)
            vehicle.is_active = True
            vehicle.save(update_fields=["is_active", "updated_at"])
        return Response(VehicleSerializer(vehicle).data)


class BinaryRenderer(BaseRenderer):
    media_type = "*/*"
    format = "file"

    def render(self, data, *args, **kwargs):
        return data


def document_response(document):
    response = FileResponse(document.file.open("rb"), content_type=document.content_type)
    response["Content-Disposition"] = f'inline; filename="{document.type.lower()}"'
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "sandbox"
    return response


FILE_RESPONSE = {(200, "application/octet-stream"): OpenApiResponse(OpenApiTypes.BINARY, "The file.")}


@extend_schema(tags=["Drivers"])
@extend_schema_view(
    list=extend_schema(summary="My documents"),
    destroy=extend_schema(summary="Delete a document"),
)
class DocumentViewSet(DriverMixin, mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    serializer_class = DriverDocumentSerializer
    queryset = DriverDocument.objects.none()
    filter_backends = []

    def get_parsers(self):
        return [MultiPartParser()] if self.request and self.request.method == "POST" else super().get_parsers()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return DriverDocument.objects.none()
        return self.driver.documents.all()

    @extend_schema(
        summary="Upload a document",
        description="PDF, JPEG or PNG, up to 8 MB. An account that was rejected goes back to review.",
        request={"multipart/form-data": DocumentUploadSerializer},
        responses={201: DriverDocumentSerializer},
    )
    def create(self, request, version):
        driver = self.driver
        s = DocumentUploadSerializer(data=request.data, context={"driver": driver})
        s.is_valid(raise_exception=True)
        upload = s.validated_data["file"]
        upload.name = f"{uuid.uuid4().hex}.{EXTENSIONS[s.content_type]}"
        document = s.save(driver=driver, content_type=s.content_type)
        if driver.approval_status == ApprovalStatus.REJECTED:
            driver.approval_status = ApprovalStatus.PENDING
            driver.save(update_fields=["approval_status", "updated_at"])
        return Response(DriverDocumentSerializer(document).data, status=201)

    def perform_destroy(self, document):
        if self.driver.approval_status == ApprovalStatus.APPROVED:
            raise DomainError("DOCUMENT_LOCKED", "Documents of an approved account cannot be deleted.")
        document.file.delete(save=False)
        document.delete()

    @extend_schema(summary="Open a document", responses=FILE_RESPONSE)
    @action(detail=True, renderer_classes=[BinaryRenderer])
    def file(self, request, version, pk=None):
        return document_response(self.get_object())


@extend_schema(tags=["Geolocation"])
class LocationView(DriverMixin, APIView):
    @extend_schema(
        summary="Send my position",
        description="Same as the `location.update` socket message, for when the socket is down.",
        request=LocationUpdateSerializer,
        responses={204: None},
    )
    def post(self, request, version):
        s = LocationUpdateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        update_location(request.user, **s.validated_data)
        return Response(status=204)

    @extend_schema(summary="Go offline and forget my position", responses={204: None})
    def delete(self, request, version):
        take_offline(self.driver)
        return Response(status=204)


@extend_schema(tags=["Geolocation"])
class NearbyDriversView(APIView):
    permission_classes = [IsClient]
    throttle_scope = "maps"

    @extend_schema(
        summary="Available drivers near a point",
        description="Sorted by road distance. Only approved, available drivers with an active subscription, a recent "
        "position and no current ride. Looks further out only when nobody is close.",
        parameters=[OpenApiParameter("lat", float, required=True), OpenApiParameter("lng", float, required=True)],
        responses=DriverOptionSerializer(many=True),
        filters=False,
    )
    def get(self, request, version):
        s = LatLngSerializer(
            data={"latitude": request.query_params.get("lat"), "longitude": request.query_params.get("lng")}
        )
        s.is_valid(raise_exception=True)
        point = (s.validated_data["latitude"], s.validated_data["longitude"])
        return Response(DriverOptionSerializer(nearby_drivers(point, active_pricing()), many=True).data)
