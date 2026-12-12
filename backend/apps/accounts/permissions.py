from django.conf import settings
from django.utils import timezone
from rest_framework.permissions import BasePermission
from apps.common.exceptions import AppError
from .models import AccountStatus, RoleName


class IsActiveUser(BasePermission):
    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and user.account_status == AccountStatus.ACTIVE)


class IsSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(
            user
            and user.is_authenticated
            and user.account_status == AccountStatus.ACTIVE
            and user.has_role(RoleName.SUPER_ADMIN)
        )


class IsReviewerOrSuperAdmin(BasePermission):
    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(
            user
            and user.is_authenticated
            and user.account_status == AccountStatus.ACTIVE
            and user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER)
        )


def assert_recent_reauth(request) -> None:
    session = getattr(request, "auth_session", None)
    if session is None:
        raise AppError("REAUTHENTICATION_REQUIRED", "Active session required.", 403)
    ts = session.last_reauthenticated_at or session.created_at
    age = (timezone.now() - ts).total_seconds()
    if age > settings.REAUTH_WINDOW_SECONDS:
        raise AppError(
            "REAUTHENTICATION_REQUIRED",
            "Please reauthenticate before performing this sensitive operation.",
            403,
        )
