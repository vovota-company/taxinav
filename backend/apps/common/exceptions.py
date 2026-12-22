import logging

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler

logger = logging.getLogger(__name__)


class DomainError(exceptions.APIException):
    """A broken business rule. `code` is stable and safe for clients to switch on."""

    status_code = status.HTTP_409_CONFLICT

    def __init__(self, code, message, http_status=None, details=None):
        super().__init__(detail=message, code=code)
        self.error_code = code
        self.details = details
        if http_status:
            self.status_code = http_status


CODES = {
    400: "VALIDATION_ERROR",
    401: "NOT_AUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    415: "UNSUPPORTED_MEDIA_TYPE",
    429: "RATE_LIMITED",
}


def exception_handler(exc, context):
    if isinstance(exc, IntegrityError):
        # Two requests raced and a database constraint stopped the second one.
        logger.warning("Integrity error: %s", type(exc.__cause__).__name__)
        exc = DomainError("CONFLICT", "This conflicts with another change. Please try again.")
    response = drf_handler(exc, context)
    if response is None:
        logger.exception("Unhandled error", exc_info=exc)
        return Response(
            {"error": {"code": "INTERNAL_ERROR", "message": "Something went wrong on our side.", "details": None}},
            status=500,
        )
    details = None
    if isinstance(exc, DomainError):
        code, message, details = exc.error_code, str(exc.detail), exc.details
    elif isinstance(exc, exceptions.ValidationError):
        code, message, details = "VALIDATION_ERROR", "Some fields are invalid.", exc.detail
    else:
        code = CODES.get(response.status_code, "ERROR")
        if isinstance(exc, Http404):
            message = "Not found."
        elif isinstance(exc, PermissionDenied):
            message = "You do not have permission to do this."
        else:
            message = str(getattr(exc, "detail", exc))
            if isinstance(getattr(exc, "detail", None), dict):
                message = str(exc.detail.get("detail", "Request refused."))
    response.data = {"error": {"code": code, "message": message, "details": details}}
    return response
