from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from apps.common.services_crypto import hash_token
from .models import AccountStatus, AuthSession, DeviceStatus


class OpaqueSessionAuthentication(BaseAuthentication):
    """
    Server-side opaque HttpOnly cookie session authentication.
    Validates active user status, approved device status, idle timeout, and absolute expiration.
    """

    def authenticate(self, request):
        raw_token = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
        if not raw_token:
            return None

        token_hash = hash_token(raw_token)
        session = (
            AuthSession.objects.select_related("user", "device")
            .filter(session_token_hash=token_hash)
            .first()
        )
        if session is None:
            raise AuthenticationFailed("Invalid or expired session.")

        now = timezone.now()
        if session.revoked_at is not None:
            raise AuthenticationFailed("Session has been revoked.")
        if session.expires_at <= now or session.idle_expires_at <= now:
            session.revoked_at = now
            session.save(update_fields=["revoked_at"])
            raise AuthenticationFailed("Session expired.")
        if session.user.account_status != AccountStatus.ACTIVE:
            session.revoked_at = now
            session.save(update_fields=["revoked_at"])
            raise AuthenticationFailed("Account is not active.")
        if session.device is not None and session.device.device_status != DeviceStatus.APPROVED:
            session.revoked_at = now
            session.save(update_fields=["revoked_at"])
            raise AuthenticationFailed("Device is no longer approved.")

        # Slide idle timeout window when at least 60 seconds elapsed since last recorded activity
        if (now - session.last_activity_at).total_seconds() >= 60 or request.method not in ("GET", "HEAD", "OPTIONS"):
            session.last_activity_at = now
            session.idle_expires_at = now + timedelta(seconds=settings.SESSION_IDLE_TIMEOUT_SECONDS)
            session.save(update_fields=["last_activity_at", "idle_expires_at"])

        request.auth_session = session
        return (session.user, session)
