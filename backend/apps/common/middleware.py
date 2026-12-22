import logging
import time
import uuid

logger = logging.getLogger("taxinav.request")


class RequestLogMiddleware:
    """One line per request. Query strings are left out because they can hold coordinates."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = uuid.uuid4().hex[:12]
        start = time.monotonic()
        response = self.get_response(request)
        response["X-Request-ID"] = request_id
        logger.info(
            "%s %s %s %dms id=%s",
            request.method,
            request.path,
            response.status_code,
            (time.monotonic() - start) * 1000,
            request_id,
        )
        return response
