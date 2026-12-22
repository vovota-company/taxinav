from drf_spectacular.openapi import AutoSchema as Base
from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from rest_framework import serializers


class ErrorBodySerializer(serializers.Serializer):
    code = serializers.CharField(help_text="Stable, machine-readable code.")
    message = serializers.CharField()
    details = serializers.JSONField(allow_null=True, help_text="Field errors, or extra data for the code.")


class ErrorSerializer(serializers.Serializer):
    error = ErrorBodySerializer()


def _error(description, code, message):
    return OpenApiResponse(
        ErrorSerializer,
        description=description,
        examples=[OpenApiExample(code, value={"error": {"code": code, "message": message, "details": None}})],
    )


ERRORS = {
    "400": _error("The request is invalid.", "VALIDATION_ERROR", "Some fields are invalid."),
    "401": _error("The access token is missing, expired or invalid.", "NOT_AUTHENTICATED", "Token is invalid."),
    "403": _error("The user's role does not allow this.", "PERMISSION_DENIED", "You do not have permission."),
    "404": _error("Not found, or not visible to this user.", "NOT_FOUND", "Not found."),
    "409": _error("A business rule refused the action.", "DRIVER_UNAVAILABLE", "This driver is no longer available."),
    "429": _error("Rate limit reached.", "RATE_LIMITED", "Request was throttled."),
}


class AutoSchema(Base):
    """Adds the shared error responses to every operation."""

    def _get_response_bodies(self, *args, **kwargs):
        responses = super()._get_response_bodies(*args, **kwargs)
        codes = ["429"]
        if self.get_auth():
            codes += ["401", "403"]
        if self.method != "GET":
            codes += ["400", "409"]
        if "{" in self.path.replace("{version}", ""):
            codes.append("404")
        for code in codes:
            if code not in responses:
                responses[code] = self._get_response_for_code(ERRORS[code], code)
        return dict(sorted(responses.items()))
