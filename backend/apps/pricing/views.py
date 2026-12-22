from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsClient
from apps.drivers.geolocation import nearby_drivers
from apps.maps.services import get_route

from .serializers import EstimateRequestSerializer, EstimateSerializer
from .services import active_pricing, calculate_fare


@extend_schema(tags=["Pricing"])
class EstimateView(APIView):
    permission_classes = [IsClient]
    throttle_scope = "maps"

    @extend_schema(
        summary="Estimate a trip and list nearby drivers",
        description="Calculates the road route and fare, then lists the drivers who can take the ride, each with the "
        "pickup fee and the total price.",
        request=EstimateRequestSerializer,
        responses=EstimateSerializer,
    )
    def post(self, request, version):
        s = EstimateRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        pickup = (s.validated_data["pickup"]["latitude"], s.validated_data["pickup"]["longitude"])
        destination = (s.validated_data["destination"]["latitude"], s.validated_data["destination"]["longitude"])
        config = active_pricing()
        route = get_route(pickup, destination)
        data = {
            "distance_km": route.distance_km,
            "duration_minutes": route.duration_minutes,
            "polyline": route.polyline,
            "is_estimate": route.is_estimate,
            "currency": config.currency,
            "fare": calculate_fare(config, route.distance_km, route.duration_minutes),
            "drivers": nearby_drivers(pickup, config, route),
        }
        return Response(EstimateSerializer(data).data)
