from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.geo import LatLngSerializer

from . import services


class RouteRequestSerializer(serializers.Serializer):
    origin = LatLngSerializer()
    destination = LatLngSerializer()


class RouteSerializer(serializers.Serializer):
    distance_km = serializers.FloatField()
    duration_minutes = serializers.IntegerField()
    polyline = serializers.CharField(help_text="Google encoded polyline.")
    is_estimate = serializers.BooleanField(help_text="True when no Google key is set and the distance is a guess.")


class PlaceSuggestionSerializer(serializers.Serializer):
    place_id = serializers.CharField()
    title = serializers.CharField()
    subtitle = serializers.CharField()


class PlaceSerializer(serializers.Serializer):
    place_id = serializers.CharField()
    name = serializers.CharField()
    address = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()


class AddressSerializer(serializers.Serializer):
    address = serializers.CharField()


def _pair(p):
    return p["latitude"], p["longitude"]


SESSION = OpenApiParameter("session_token", str, description="Groups one search for billing. A UUID.")


class MapsView(APIView):
    throttle_scope = "maps"


@extend_schema(tags=["Maps"])
class RouteView(MapsView):
    @extend_schema(summary="Road route between two points", request=RouteRequestSerializer, responses=RouteSerializer)
    def post(self, request, version):
        s = RouteRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        route = services.get_route(_pair(s.validated_data["origin"]), _pair(s.validated_data["destination"]))
        return Response(RouteSerializer(route).data)


@extend_schema(tags=["Maps"])
class PlaceSearchView(MapsView):
    @extend_schema(
        summary="Search places by text",
        parameters=[
            OpenApiParameter("q", str, required=True),
            OpenApiParameter("lat", float),
            OpenApiParameter("lng", float),
            SESSION,
        ],
        responses=PlaceSuggestionSerializer(many=True),
        filters=False,
    )
    def get(self, request, version):
        text = request.query_params.get("q", "").strip()[:200]
        if len(text) < 2:
            return Response([])
        near = None
        if "lat" in request.query_params and "lng" in request.query_params:
            s = LatLngSerializer(
                data={"latitude": request.query_params["lat"], "longitude": request.query_params["lng"]}
            )
            s.is_valid(raise_exception=True)
            near = _pair(s.validated_data)
        token = request.query_params.get("session_token")
        return Response(services.provider().autocomplete(text, near, token))


@extend_schema(tags=["Maps"])
class PlaceDetailView(MapsView):
    @extend_schema(summary="Coordinates of a place", parameters=[SESSION], responses=PlaceSerializer)
    def get(self, request, version, place_id):
        return Response(services.provider().place(place_id, request.query_params.get("session_token")))


@extend_schema(tags=["Maps"])
class ReverseGeocodeView(MapsView):
    @extend_schema(summary="Address of a point", request=LatLngSerializer, responses=AddressSerializer)
    def post(self, request, version):
        s = LatLngSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response({"address": services.provider().reverse_geocode(_pair(s.validated_data))})
