"""Road distances from Google. Prices are only ever built from what this module returns."""

import logging
import math
from dataclasses import asdict, dataclass

import httpx
from django.conf import settings
from django.core.cache import cache

from apps.common.exceptions import DomainError

logger = logging.getLogger(__name__)

ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
MATRIX_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
PLACES_URL = "https://places.googleapis.com/v1/places"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
ROUTE_TTL = 600
MATRIX_TTL = 60


@dataclass(frozen=True)
class Route:
    distance_km: float
    duration_minutes: int
    polyline: str = ""
    is_estimate: bool = False


def _unavailable():
    return DomainError("MAPS_UNAVAILABLE", "Routes cannot be calculated right now. Please try again.", 503)


def haversine_km(a, b):
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def encode_polyline(points):
    out, prev = [], (0, 0)
    for lat, lng in points:
        cur = (round(lat * 1e5), round(lng * 1e5))
        for delta in (cur[0] - prev[0], cur[1] - prev[1]):
            v = ~(delta << 1) if delta < 0 else delta << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev = cur
    return "".join(out)


class EstimateProvider:
    """Straight line x 1.3 at 30 km/h. For development, until a Google key is configured."""

    def route(self, origin, destination):
        km = haversine_km(origin, destination) * 1.3
        return Route(round(km, 2), max(1, round(km * 2)), encode_polyline([origin, destination]), True)

    def matrix(self, origins, destination):
        return [self.route(o, destination) for o in origins]

    def _needs_key(self):
        raise DomainError("MAPS_NOT_CONFIGURED", "Place search needs a Google Maps key on the server.", 503)

    def autocomplete(self, text, near, session_token):
        self._needs_key()

    def place(self, place_id, session_token):
        self._needs_key()

    def reverse_geocode(self, point):
        return f"{point[0]:.5f}, {point[1]:.5f}"


class GoogleProvider:
    def _request(self, method, url, field_mask=None, **kw):
        headers = {"X-Goog-Api-Key": settings.GOOGLE_MAPS_API_KEY}
        if field_mask:
            headers["X-Goog-FieldMask"] = field_mask
        try:
            response = httpx.request(method, url, headers=headers, timeout=8, **kw)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            logger.error("Google Maps answered %s for %s", exc.response.status_code, url)
        except (httpx.HTTPError, ValueError) as exc:
            logger.error("Google Maps request failed: %s", type(exc).__name__)
        raise _unavailable()

    @staticmethod
    def _waypoint(p):
        return {"location": {"latLng": {"latitude": p[0], "longitude": p[1]}}}

    @staticmethod
    def _to_route(item):
        seconds = float(item.get("duration", "0s").rstrip("s"))
        polyline = item.get("polyline", {}).get("encodedPolyline", "")
        return Route(round(item.get("distanceMeters", 0) / 1000, 2), max(1, math.ceil(seconds / 60)), polyline)

    def route(self, origin, destination):
        data = self._request(
            "POST",
            ROUTES_URL,
            "routes.distanceMeters,routes.duration,routes.polyline.encodedPolyline",
            json={
                "origin": self._waypoint(origin),
                "destination": self._waypoint(destination),
                "travelMode": "DRIVE",
                "routingPreference": "TRAFFIC_AWARE",
            },
        )
        if not data.get("routes"):
            raise DomainError("NO_ROUTE", "There is no road between these two places.", 422)
        return self._to_route(data["routes"][0])

    def matrix(self, origins, destination):
        data = self._request(
            "POST",
            MATRIX_URL,
            "originIndex,distanceMeters,duration,condition",
            json={
                "origins": [{"waypoint": self._waypoint(o)} for o in origins],
                "destinations": [{"waypoint": self._waypoint(destination)}],
                "travelMode": "DRIVE",
                "routingPreference": "TRAFFIC_AWARE",
            },
        )
        result = [None] * len(origins)
        for item in data:
            if item.get("condition") == "ROUTE_EXISTS":
                result[item.get("originIndex", 0)] = self._to_route(item)
        return result

    def autocomplete(self, text, near, session_token):
        body = {"input": text}
        if session_token:
            body["sessionToken"] = session_token
        if near:
            body["locationBias"] = {
                "circle": {"center": {"latitude": near[0], "longitude": near[1]}, "radius": 50000.0}
            }
        data = self._request("POST", f"{PLACES_URL}:autocomplete", json=body)
        out = []
        for s in data.get("suggestions", []):
            p = s.get("placePrediction")
            if p:
                fmt = p.get("structuredFormat", {})
                out.append(
                    {
                        "place_id": p["placeId"],
                        "title": fmt.get("mainText", {}).get("text") or p.get("text", {}).get("text", ""),
                        "subtitle": fmt.get("secondaryText", {}).get("text", ""),
                    }
                )
        return out

    def place(self, place_id, session_token):
        params = {"sessionToken": session_token} if session_token else None
        data = self._request(
            "GET", f"{PLACES_URL}/{place_id}", "id,displayName,formattedAddress,location", params=params
        )
        return {
            "place_id": data["id"],
            "name": data.get("displayName", {}).get("text", ""),
            "address": data.get("formattedAddress", ""),
            **data["location"],
        }

    def reverse_geocode(self, point):
        data = self._request("GET", GEOCODE_URL, params={"latlng": f"{point[0]},{point[1]}"})
        results = data.get("results") or []
        return results[0]["formatted_address"] if results else ""


def provider():
    return GoogleProvider() if settings.MAPS_PROVIDER == "google" else EstimateProvider()


def _key(kind, *points):
    # 4 decimals is about 11 metres.
    return f"{kind}:{settings.MAPS_PROVIDER}:" + ":".join(f"{p[0]:.4f},{p[1]:.4f}" for p in points)


def get_route(origin, destination):
    key = _key("route", origin, destination)
    cached = cache.get(key)
    if cached:
        return Route(**cached)
    route = provider().route(origin, destination)
    cache.set(key, asdict(route), ROUTE_TTL)
    return route


def get_pickup_routes(origins, destination):
    """Road routes from many drivers to one pickup point, in order. None means there is no road."""
    keys = [_key("matrix", o, destination) for o in origins]
    cached = cache.get_many(keys)
    missing = [i for i, k in enumerate(keys) if k not in cached]
    if missing:
        fresh = provider().matrix([origins[i] for i in missing], destination)
        for i, route in zip(missing, fresh, strict=True):
            cached[keys[i]] = asdict(route) if route else None
        cache.set_many({keys[i]: cached[keys[i]] for i in missing}, MATRIX_TTL)
    return [Route(**cached[k]) if cached.get(k) else None for k in keys]
