import contextvars
import hmac
import ipaddress
import secrets
import uuid
from typing import Optional
from django.conf import settings
from django.http import JsonResponse

_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
_client_ip_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("client_ip", default=None)


def get_current_request_id() -> str:
    return _request_id_var.get()


def get_current_client_ip() -> Optional[str]:
    return _client_ip_var.get()


def _is_trusted_proxy(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    for cidr in getattr(settings, "TRUSTED_PROXY_CIDRS", []):
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(meta: dict) -> Optional[str]:
    """
    Resolve client IP strictly from trusted proxy configuration.
    Never trusts an arbitrary X-Forwarded-For sent directly by an untrusted client.
    """
    remote_addr = (meta.get("REMOTE_ADDR") or "").strip()
    if not remote_addr:
        return None
    try:
        ipaddress.ip_address(remote_addr)
    except ValueError:
        return None

    if not _is_trusted_proxy(remote_addr):
        return remote_addr

    xff = meta.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        for candidate in reversed(parts):
            try:
                ipaddress.ip_address(candidate)
            except ValueError:
                continue
            if not _is_trusted_proxy(candidate):
                return candidate
        if parts:
            try:
                ipaddress.ip_address(parts[0])
                return parts[0]
            except ValueError:
                pass
    return remote_addr


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        req_id = str(uuid.uuid4())
        client_ip = resolve_client_ip(request.META)
        request.request_id = req_id
        request.client_ip = client_ip
        t1 = _request_id_var.set(req_id)
        t2 = _client_ip_var.set(client_ip)
        try:
            response = self.get_response(request)
            response["X-Request-ID"] = req_id
            return response
        finally:
            _request_id_var.reset(t1)
            _client_ip_var.reset(t2)


class ApiCsrfProtectionMiddleware:
    """
    Double-submit CSRF protection for cookie-authenticated API endpoints.
    Sets a non-HttpOnly CSRF cookie and verifies X-CSRFToken on mutating requests
    whenever an authenticated session cookie is present.
    """

    SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        csrf_cookie = request.COOKIES.get(settings.CSRF_COOKIE_NAME)
        if request.method not in self.SAFE_METHODS and settings.SESSION_COOKIE_NAME in request.COOKIES:
            header_token = request.META.get("HTTP_X_CSRFTOKEN", "")
            if not csrf_cookie or not header_token or not hmac.compare_digest(csrf_cookie, header_token):
                return JsonResponse(
                    {
                        "success": False,
                        "error": {
                            "code": "CSRF_VALIDATION_FAILED",
                            "message": "CSRF token missing or invalid.",
                            "request_id": getattr(request, "request_id", str(uuid.uuid4())),
                        },
                    },
                    status=403,
                )

        response = self.get_response(request)
        if not csrf_cookie and request.path.startswith("/api/"):
            token = secrets.token_urlsafe(32)
            response.set_cookie(
                settings.CSRF_COOKIE_NAME,
                token,
                httponly=False,
                secure=settings.CSRF_COOKIE_SECURE,
                samesite=settings.CSRF_COOKIE_SAMESITE,
                path="/",
            )
        return response


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response["X-Content-Type-Options"] = "nosniff"
        response["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.path.startswith("/api/"):
            response.setdefault("Cache-Control", "no-store")
        return response
