from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.drivers.views import DriverMixin

from .models import Payment
from .serializers import PaymentSerializer, StartPaymentSerializer, WebhookSerializer
from .services import handle_webhook, start_payment


@extend_schema(tags=["Payments"])
class SubscriptionPaymentView(DriverMixin, APIView):
    throttle_scope = "booking"

    @extend_schema(
        summary="Pay for a subscription",
        description="The amount always comes from the plan. Open `checkoutUrl` when it is not empty; otherwise show "
        "`providerReference` and wait for the owner to confirm.",
        request=StartPaymentSerializer,
        responses={201: PaymentSerializer},
    )
    def post(self, request, version):
        s = StartPaymentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        payment = start_payment(self.driver, s.validated_data["plan_id"])
        return Response(PaymentSerializer(payment).data, status=201)


@extend_schema(tags=["Payments"], summary="My payments")
class MyPaymentsView(DriverMixin, generics.ListAPIView):
    serializer_class = PaymentSerializer
    queryset = Payment.objects.none()
    filterset_fields = ["status"]
    ordering_fields = ["created_at", "amount"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Payment.objects.none()
        return Payment.objects.filter(driver=self.driver).select_related("plan", "driver__user")


@extend_schema(tags=["Payments"])
class WebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    @extend_schema(
        summary="Provider webhook",
        description="Called by the payment provider, not by apps. For `gateway`: `X-Signature: t=<unix>,v1=<hex>`, "
        'where the hex is the HMAC-SHA256 of `"<t>." + body` with the shared secret.',
        request=WebhookSerializer,
        responses={204: None},
        parameters=[OpenApiParameter("X-Signature", str, OpenApiParameter.HEADER)],
    )
    def post(self, request, version, provider):
        handle_webhook(provider, request.headers, request.body)
        return Response(status=204)
