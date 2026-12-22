from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import DeviceToken, Notification
from .serializers import DeviceTokenSerializer, NotificationSerializer, UnreadCountSerializer


@extend_schema(tags=["Notifications"])
@extend_schema_view(list=extend_schema(summary="My notifications"))
class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = NotificationSerializer
    queryset = Notification.objects.none()
    filterset_fields = ["type"]
    ordering_fields = ["created_at"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Notification.objects.none()
        return Notification.objects.filter(user=self.request.user)

    @extend_schema(summary="Number of unread notifications", responses=UnreadCountSerializer, filters=False)
    @action(detail=False, pagination_class=None, filter_backends=[])
    def unread(self, request, version):
        return Response({"unread": self.get_queryset().filter(read_at=None).count()})

    @extend_schema(summary="Mark all as read", request=None, responses={204: None})
    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request, version):
        self.get_queryset().filter(read_at=None).update(read_at=timezone.now())
        return Response(status=204)


@extend_schema(tags=["Notifications"])
class DeviceView(APIView):
    @extend_schema(summary="Register this device for push", request=DeviceTokenSerializer, responses={204: None})
    def post(self, request, version):
        s = DeviceTokenSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        DeviceToken.objects.update_or_create(
            token=s.validated_data["token"],
            defaults={"user": request.user, "platform": s.validated_data["platform"]},
        )
        return Response(status=204)

    @extend_schema(summary="Stop push on this device", request=DeviceTokenSerializer, responses={204: None})
    def delete(self, request, version):
        DeviceToken.objects.filter(user=request.user, token=request.data.get("token", "")).delete()
        return Response(status=204)
