import django_filters as filters
from django.db import transaction
from django.db.models import Exists, OuterRef, ProtectedError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import generics, mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.accounts.models import Role, User
from apps.bookings import services as booking_services
from apps.bookings.filters import AdminBookingFilter
from apps.bookings.models import DRIVER_BUSY, Booking
from apps.bookings.serializers import BookingSerializer, CancelSerializer
from apps.common.exceptions import DomainError
from apps.common.permissions import IsOwner
from apps.drivers.geolocation import fresh_locations
from apps.drivers.models import ApprovalStatus, DriverProfile
from apps.drivers.services import take_offline
from apps.drivers.views import FILE_RESPONSE, BinaryRenderer, document_response
from apps.notifications.models import NotificationType
from apps.notifications.services import notify
from apps.payments import services as payment_services
from apps.payments.models import Payment
from apps.payments.serializers import PaymentSerializer
from apps.pricing.models import PricingConfiguration
from apps.pricing.serializers import PricingConfigurationSerializer
from apps.subscriptions import services as subscription_services
from apps.subscriptions.models import DriverSubscription, SubscriptionPlan, SubscriptionStatus
from apps.subscriptions.serializers import PlanSerializer

from .models import AdminActionLog, SystemSettings
from .serializers import (
    AdminBookingDetailSerializer,
    AdminDriverSerializer,
    AdminSubscriptionSerializer,
    AdminUserSerializer,
    AuditLogSerializer,
    DashboardSerializer,
    GrantSerializer,
    LiveDriverSerializer,
    ReasonSerializer,
    SystemSettingsSerializer,
)
from .services import log_action
from .stats import dashboard


class OwnerMixin:
    permission_classes = [IsOwner]


def set_account_active(user, active):
    """Disabling an account signs it out everywhere and takes a driver offline."""
    if user.role == Role.OWNER:
        raise DomainError("OWNER_PROTECTED", "An owner account cannot be disabled here.")
    user.is_active = active
    user.save(update_fields=["is_active", "updated_at"])
    if not active:
        tokens = OutstandingToken.objects.filter(user=user, blacklistedtoken=None)
        BlacklistedToken.objects.bulk_create([BlacklistedToken(token=t) for t in tokens], ignore_conflicts=True)
        driver = DriverProfile.objects.filter(user=user).first()
        if driver:
            take_offline(driver)


@extend_schema(tags=["Dashboard"])
class DashboardView(OwnerMixin, APIView):
    @extend_schema(
        summary="Platform statistics",
        parameters=[OpenApiParameter("days", int, description="Days in `daily`, 1 to 365. Default 30.")],
        responses=DashboardSerializer,
        filters=False,
    )
    def get(self, request, version):
        try:
            days = min(365, max(1, int(request.query_params.get("days", 30))))
        except ValueError:
            days = 30
        return Response(DashboardSerializer(dashboard(days)).data)


@extend_schema(tags=["Dashboard"])
class LiveMapView(OwnerMixin, APIView):
    @extend_schema(summary="Drivers on the map now", responses=LiveDriverSerializer(many=True), filters=False)
    def get(self, request, version):
        busy = Booking.objects.filter(driver=OuterRef("driver"), status__in=DRIVER_BUSY)
        locations = fresh_locations(SystemSettings.load()).select_related("driver__user").annotate(on_trip=Exists(busy))
        data = [
            {
                "driver_id": loc.driver_id,
                "name": loc.driver.user.full_name,
                "latitude": loc.point.y,
                "longitude": loc.point.x,
                "heading": loc.heading,
                "on_trip": loc.on_trip,
                "updated_at": loc.recorded_at,
            }
            for loc in locations
        ]
        return Response(LiveDriverSerializer(data, many=True).data)


@extend_schema(tags=["Admin"])
@extend_schema_view(list=extend_schema(summary="All users"), retrieve=extend_schema(summary="One user"))
class AdminUserViewSet(OwnerMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = AdminUserSerializer
    queryset = User.objects.all()
    filterset_fields = ["role", "is_active"]
    search_fields = ["email", "full_name", "phone"]
    ordering_fields = ["created_at", "email", "full_name"]

    def _set(self, request, active):
        user = self.get_object()
        with transaction.atomic():
            set_account_active(user, active)
            log_action(request, "user.activate" if active else "user.deactivate", user, email=user.email)
        return Response(self.get_serializer(user).data)

    @extend_schema(summary="Enable an account", request=None, responses=AdminUserSerializer)
    @action(detail=True, methods=["post"])
    def activate(self, request, version, pk=None):
        return self._set(request, True)

    @extend_schema(summary="Disable an account", request=None, responses=AdminUserSerializer)
    @action(detail=True, methods=["post"])
    def deactivate(self, request, version, pk=None):
        return self._set(request, False)


class DriverFilter(filters.FilterSet):
    subscription = filters.ChoiceFilter(field_name="subscription__status", choices=SubscriptionStatus.choices)
    is_active = filters.BooleanFilter(field_name="user__is_active")

    class Meta:
        model = DriverProfile
        fields = ["approval_status", "is_available", "subscription", "is_active"]


@extend_schema(tags=["Admin"])
@extend_schema_view(list=extend_schema(summary="All drivers"), retrieve=extend_schema(summary="One driver"))
class AdminDriverViewSet(OwnerMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = AdminDriverSerializer
    queryset = DriverProfile.objects.select_related("user", "subscription__plan").prefetch_related(
        "vehicles", "documents"
    )
    filterset_class = DriverFilter
    search_fields = ["user__email", "user__full_name", "user__phone", "license_number", "vehicles__plate_number"]
    ordering_fields = ["created_at", "rating_average"]

    def show(self, driver):
        return Response(self.get_serializer(self.get_queryset().get(pk=driver.pk)).data)

    def _review(self, request, status, reason=""):
        driver = self.get_object()
        approved = status == ApprovalStatus.APPROVED
        with transaction.atomic():
            driver.approval_status = status
            driver.rejection_reason = reason
            driver.save(update_fields=["approval_status", "rejection_reason", "updated_at"])
            if not approved:
                take_offline(driver)
            log_action(request, "driver.approve" if approved else "driver.reject", driver, reason=reason)
            notify(
                driver.user,
                NotificationType.ACCOUNT_APPROVED if approved else NotificationType.ACCOUNT_REJECTED,
                "Account approved" if approved else "Account not approved",
                "You can now choose a subscription and start driving." if approved else reason[:300],
            )
        return self.show(driver)

    @extend_schema(summary="Approve a driver", request=None, responses=AdminDriverSerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, version, pk=None):
        return self._review(request, ApprovalStatus.APPROVED)

    @extend_schema(summary="Reject a driver", request=ReasonSerializer, responses=AdminDriverSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, version, pk=None):
        s = ReasonSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return self._review(request, ApprovalStatus.REJECTED, s.validated_data["reason"])

    @extend_schema(
        summary="Activate or renew the subscription",
        description="Adds one plan period without a payment, and lifts a suspension.",
        request=GrantSerializer,
        responses=AdminDriverSerializer,
    )
    @action(detail=True, methods=["post"], url_path="subscription/renew")
    def renew_subscription(self, request, version, pk=None):
        driver = self.get_object()
        s = GrantSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        plan = s.validated_data["plan_id"]
        with transaction.atomic():
            sub = subscription_services.extend(driver, plan, lift_suspension=True)
            log_action(request, "subscription.renew", driver, plan=plan.name, expires_at=sub.expires_at.isoformat())
        return self.show(driver)

    @extend_schema(summary="Suspend the subscription", request=None, responses=AdminDriverSerializer)
    @action(detail=True, methods=["post"], url_path="subscription/suspend")
    def suspend_subscription(self, request, version, pk=None):
        driver = self.get_object()
        with transaction.atomic():
            subscription_services.suspend(driver)
            log_action(request, "subscription.suspend", driver)
        return self.show(driver)

    @extend_schema(summary="Lift a suspension without adding time", request=None, responses=AdminDriverSerializer)
    @action(detail=True, methods=["post"], url_path="subscription/resume")
    def resume_subscription(self, request, version, pk=None):
        driver = self.get_object()
        with transaction.atomic():
            subscription_services.resume(driver)
            log_action(request, "subscription.resume", driver)
        return self.show(driver)

    @extend_schema(
        summary="Open a driver document",
        parameters=[OpenApiParameter("document_id", str, OpenApiParameter.PATH)],
        responses=FILE_RESPONSE,
    )
    @action(detail=True, url_path=r"documents/(?P<document_id>[0-9a-f-]{36})", renderer_classes=[BinaryRenderer])
    def document(self, request, version, pk=None, document_id=None):
        document = get_object_or_404(self.get_object().documents, pk=document_id)
        log_action(request, "document.view", document, driver=str(document.driver_id))
        return document_response(document)


@extend_schema(tags=["Admin"])
@extend_schema_view(list=extend_schema(summary="All bookings"), retrieve=extend_schema(summary="One booking"))
class AdminBookingViewSet(OwnerMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = BookingSerializer
    queryset = Booking.objects.for_display()
    filterset_class = AdminBookingFilter
    search_fields = ["client__user__full_name", "driver__user__full_name", "pickup_address", "destination_address"]
    ordering_fields = ["requested_at", "estimated_price", "final_price", "trip_distance_km"]

    def get_serializer_class(self):
        return AdminBookingDetailSerializer if self.action == "retrieve" else BookingSerializer

    @extend_schema(summary="Cancel a booking", request=CancelSerializer, responses=BookingSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, version, pk=None):
        s = CancelSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        with transaction.atomic():
            booking = booking_services.cancel(pk, request.user, s.validated_data["reason"])
            log_action(request, "booking.cancel", booking, reason=s.validated_data["reason"])
        return Response(BookingSerializer(self.get_queryset().get(pk=booking.pk)).data)


@extend_schema(tags=["Admin"], summary="All driver subscriptions")
class AdminSubscriptionListView(OwnerMixin, generics.ListAPIView):
    serializer_class = AdminSubscriptionSerializer
    queryset = DriverSubscription.objects.select_related("driver__user", "plan")
    filterset_fields = ["status", "plan"]
    search_fields = ["driver__user__full_name", "driver__user__email"]
    ordering_fields = ["expires_at", "created_at"]


@extend_schema(tags=["Admin"])
@extend_schema_view(
    list=extend_schema(summary="All plans"),
    retrieve=extend_schema(summary="One plan"),
    create=extend_schema(summary="Add a plan"),
    partial_update=extend_schema(summary="Change a plan"),
    destroy=extend_schema(summary="Delete an unused plan"),
)
class AdminPlanViewSet(OwnerMixin, viewsets.ModelViewSet):
    serializer_class = PlanSerializer
    queryset = SubscriptionPlan.objects.all()
    pagination_class = None
    filter_backends = []
    http_method_names = ["get", "post", "patch", "delete"]

    @transaction.atomic
    def perform_create(self, serializer):
        plan = serializer.save()
        log_action(self.request, "plan.create", plan, name=plan.name, price=str(plan.price))

    @transaction.atomic
    def perform_update(self, serializer):
        plan = serializer.save()
        log_action(self.request, "plan.update", plan, name=plan.name, price=str(plan.price))

    @transaction.atomic
    def perform_destroy(self, plan):
        log_action(self.request, "plan.delete", plan, name=plan.name)
        try:
            plan.delete()
        except ProtectedError as exc:
            raise DomainError("PLAN_IN_USE", "This plan has been used. Turn it off instead.") from exc


class PaymentFilter(filters.FilterSet):
    date_from = filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = Payment
        fields = ["status", "provider", "driver", "date_from", "date_to"]


@extend_schema(tags=["Admin"])
@extend_schema_view(list=extend_schema(summary="All payments"))
class AdminPaymentViewSet(OwnerMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = PaymentSerializer
    queryset = Payment.objects.select_related("plan", "driver__user")
    filterset_class = PaymentFilter
    search_fields = ["driver__user__full_name", "driver__user__email", "provider_reference"]
    ordering_fields = ["created_at", "amount", "paid_at"]

    @extend_schema(
        summary="Confirm a manual payment",
        description="Say that the money was received. Activates or extends the subscription.",
        request=None,
        responses=PaymentSerializer,
    )
    @action(detail=True, methods=["post"])
    def confirm(self, request, version, pk=None):
        with transaction.atomic():
            payment = payment_services.confirm_manually(self.get_object().pk, request.user)
            log_action(request, "payment.confirm", payment, amount=str(payment.amount), currency=payment.currency)
        return Response(PaymentSerializer(payment).data)

    @extend_schema(summary="Refuse a manual payment", request=None, responses=PaymentSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, version, pk=None):
        with transaction.atomic():
            payment = payment_services.reject_manually(self.get_object().pk)
            log_action(request, "payment.reject", payment)
        return Response(PaymentSerializer(payment).data)


@extend_schema(tags=["Admin"])
class AdminPricingView(OwnerMixin, APIView):
    @extend_schema(summary="Current prices", responses=PricingConfigurationSerializer)
    def get(self, request, version):
        return Response(PricingConfigurationSerializer(get_object_or_404(PricingConfiguration, is_active=True)).data)

    @extend_schema(
        summary="Set new prices",
        description="Creates a new version for new bookings. Existing bookings keep their prices.",
        request=PricingConfigurationSerializer,
        responses=PricingConfigurationSerializer,
    )
    def put(self, request, version):
        s = PricingConfigurationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        with transaction.atomic():
            list(PricingConfiguration.objects.select_for_update().filter(is_active=True))
            PricingConfiguration.objects.filter(is_active=True).update(is_active=False)
            config = s.save(created_by=request.user)
            log_action(request, "pricing.update", config, **{k: str(v) for k, v in s.data.items() if k != "id"})
        return Response(PricingConfigurationSerializer(config).data)


@extend_schema(tags=["Admin"], summary="Past prices")
class AdminPricingHistoryView(OwnerMixin, generics.ListAPIView):
    serializer_class = PricingConfigurationSerializer
    queryset = PricingConfiguration.objects.all()
    filter_backends = []


@extend_schema(tags=["Admin"], summary="System settings")
class AdminSettingsView(OwnerMixin, generics.RetrieveUpdateAPIView):
    serializer_class = SystemSettingsSerializer
    http_method_names = ["get", "patch"]

    def get_object(self):
        return SystemSettings.load()

    @transaction.atomic
    def perform_update(self, serializer):
        obj = serializer.save()
        log_action(self.request, "settings.update", obj, **{k: str(v) for k, v in self.request.data.items()})


@extend_schema(tags=["Admin"], summary="Owner actions")
class AuditLogView(OwnerMixin, generics.ListAPIView):
    serializer_class = AuditLogSerializer
    queryset = AdminActionLog.objects.select_related("admin")
    filterset_fields = ["action", "target_type", "target_id"]
    ordering_fields = ["created_at"]
