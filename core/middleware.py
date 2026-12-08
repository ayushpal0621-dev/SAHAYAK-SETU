import threading
import uuid

_request_local = threading.local()


def get_current_request_id() -> str:
    return getattr(_request_local, "request_id", "")


class RequestIDMiddleware:
    """Attach a unique request_id to every HTTP request and response header."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.request_id = req_id
        _request_local.request_id = req_id
        response = self.get_response(request)
        response["X-Request-ID"] = req_id
        _request_local.request_id = ""
        return response
