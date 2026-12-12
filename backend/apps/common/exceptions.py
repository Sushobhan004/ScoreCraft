import logging
import uuid
from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import APIException, AuthenticationFailed, NotAuthenticated, PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)


class AppError(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "BAD_REQUEST"
    default_detail = "The request could not be processed."

    def __init__(self, code: str, message: str, status_code: int = status.HTTP_400_BAD_REQUEST):
        self.status_code = status_code
        self.error_code = code
        super().__init__(detail=message, code=code)


def _map_code(exc: Exception, response_status: int) -> str:
    if isinstance(exc, AppError):
        return exc.error_code
    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)):
        return "AUTHENTICATION_REQUIRED"
    if isinstance(exc, PermissionDenied):
        return "PERMISSION_DENIED"
    if isinstance(exc, Throttled):
        return "RATE_LIMIT_EXCEEDED"
    if isinstance(exc, ValidationError):
        return "VALIDATION_ERROR"
    if response_status == 404:
        return "RESOURCE_NOT_FOUND"
    if response_status == 405:
        return "METHOD_NOT_ALLOWED"
    if response_status >= 500:
        return "INTERNAL_SERVER_ERROR"
    return "REQUEST_FAILED"


def custom_exception_handler(exc, context):
    request = context.get("request")
    request_id = getattr(request, "request_id", str(uuid.uuid4()))

    response = exception_handler(exc, context)
    if response is None:
        logger.exception("Unhandled exception [request_id=%s]", request_id, exc_info=exc)
        return Response(
            {
                "success": False,
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "An unexpected error occurred.",
                    "request_id": request_id,
                },
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    code = _map_code(exc, response.status_code)
    message = "The request could not be processed."
    if isinstance(exc, AppError):
        message = str(exc.detail)
    elif isinstance(exc, ValidationError):
        if isinstance(response.data, dict):
            first_key = next(iter(response.data), None)
            val = response.data.get(first_key) if first_key else None
            if isinstance(val, list) and val:
                message = f"{first_key}: {val[0]}" if first_key != "non_field_errors" else str(val[0])
            elif val:
                message = str(val)
            else:
                message = "Validation failed."
        elif isinstance(response.data, list) and response.data:
            message = str(response.data[0])
    elif isinstance(response.data, dict) and "detail" in response.data:
        message = str(response.data["detail"])

    resp = Response(
        {
            "success": False,
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
            },
        },
        status=response.status_code,
    )
    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)) and request is not None:
        if settings.SESSION_COOKIE_NAME in getattr(request, "COOKIES", {}):
            resp.delete_cookie(settings.SESSION_COOKIE_NAME, path="/")
    return resp
