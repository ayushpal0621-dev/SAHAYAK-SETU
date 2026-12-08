from rest_framework.views import exception_handler
from rest_framework.response import Response
from rest_framework import status
from core.middleware import get_current_request_id


class DomainError(Exception):
    """Base domain exception mapped to structured API error envelope."""

    def __init__(self, message: str, code: str = "domain_error", http_status: int = status.HTTP_400_BAD_REQUEST, field_errors=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.field_errors = field_errors or {}


class ConflictError(DomainError):
    def __init__(self, message: str, code: str = "conflict", field_errors=None):
        super().__init__(message, code=code, http_status=status.HTTP_409_CONFLICT, field_errors=field_errors)


def custom_exception_handler(exc, context):
    """Return consistent SRS error envelope: {code, message, field_errors, request_id}."""
    request = context.get("request")
    request_id = getattr(request, "request_id", "") or get_current_request_id()

    if isinstance(exc, DomainError):
        return Response(
            {
                "code": exc.code,
                "message": exc.message,
                "field_errors": exc.field_errors,
                "request_id": request_id,
            },
            status=exc.http_status,
        )

    response = exception_handler(exc, context)
    if response is None:
        return None

    field_errors = {}
    message = "Request failed."
    code = getattr(exc, "default_code", "error")

    data = response.data
    if isinstance(data, dict):
        if "detail" in data:
            message = str(data["detail"])
        else:
            field_errors = data
            message = "Validation failed. Please check highlighted fields."
    elif isinstance(data, list):
        message = "; ".join(str(item) for item in data)

    response.data = {
        "code": str(code),
        "message": message,
        "field_errors": field_errors,
        "request_id": request_id,
    }
    return response
