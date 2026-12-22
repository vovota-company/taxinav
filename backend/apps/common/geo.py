from django.contrib.gis.geos import Point
from rest_framework import serializers


def make_point(lat, lng):
    return Point(float(lng), float(lat), srid=4326)


class LatLngSerializer(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-90, max_value=90)
    longitude = serializers.FloatField(min_value=-180, max_value=180)
