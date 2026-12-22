from drf_spectacular.utils import extend_schema
from rest_framework import generics

from apps.common.permissions import IsDriver
from apps.drivers.views import DriverMixin

from .models import SubscriptionPlan
from .serializers import PlanSerializer, SubscriptionSerializer


@extend_schema(tags=["Subscriptions"], summary="Plans on sale")
class PlanListView(generics.ListAPIView):
    serializer_class = PlanSerializer
    queryset = SubscriptionPlan.objects.filter(is_active=True)
    pagination_class = None
    filter_backends = []


@extend_schema(tags=["Subscriptions"], summary="My subscription")
class MySubscriptionView(DriverMixin, generics.RetrieveAPIView):
    permission_classes = [IsDriver]
    serializer_class = SubscriptionSerializer

    def get_object(self):
        return self.driver.subscription
