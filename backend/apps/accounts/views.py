import secrets
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.audit import record_audit_log
from apps.common.exceptions import AppError
from apps.common.rate_limit import check_rate_limit
from apps.common.services_crypto import hash_token
from apps.evaluations.models import AuditLog
from .models import (
    AccountStatus,
    ActivationInvitation,
    AlertStatus,
    BlockedIP,
    DeviceStatus,
    LoginEvent,
    PreAuthChallenge,
    RiskLevel,
    RoleName,
    SecurityAlert,
    TrustedDevice,
    User,
    UserRole,
)
from .permissions import IsActiveUser, IsSuperAdmin, assert_recent_reauth
from .serializers import (
    AdminCreateUserSerializer,
    AdminUpdateUserSerializer,
    LoginEventSerializer,
    SecurityAlertSerializer,
    TrustedDeviceSerializer,
    UserSerializer,
)
from .services import (
    build_webauthn_login_options,
    build_webauthn_registration_options,
    count_recent_failures,
    create_auth_session,
    create_security_alert,
    is_familiar_ip,
    is_ip_blocked,
    issue_activation_invitation,
    issue_preauth_challenge,
    revoke_all_user_sessions,
    setup_totp_for_user,
    verify_and_store_webauthn_registration,
    verify_totp_code,
    verify_webauthn_assertion_for_user,
)


def _set_session_cookies(response: Response, raw_session_token: str) -> Response:
    response.set_cookie(
        settings.SESSION_COOKIE_NAME,
        raw_session_token,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite=settings.SESSION_COOKIE_SAMESITE,
        max_age=settings.SESSION_ABSOLUTE_TIMEOUT_SECONDS,
        path="/",
    )
    response.set_cookie(
        settings.CSRF_COOKIE_NAME,
        secrets.token_urlsafe(32),
        httponly=False,
        secure=settings.CSRF_COOKIE_SECURE,
        samesite=settings.CSRF_COOKIE_SAMESITE,
        path="/",
    )
    return response


class CsrfInitView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        resp = Response({"csrf_ready": True})
        if settings.CSRF_COOKIE_NAME not in request.COOKIES:
            resp.set_cookie(
                settings.CSRF_COOKIE_NAME,
                secrets.token_urlsafe(32),
                httponly=False,
                secure=settings.CSRF_COOKIE_SECURE,
                samesite=settings.CSRF_COOKIE_SAMESITE,
                path="/",
            )
        return resp


class ActivateAccountView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        token = (request.data.get("activation_token") or "").strip()
        password = request.data.get("password") or ""
        device_label = (request.data.get("device_label") or "Primary Passkey").strip()
        if not token or not password:
            raise AppError("VALIDATION_ERROR", "activation_token and password are required.", 400)

        with transaction.atomic():
            invitation = (
                ActivationInvitation.objects.select_for_update()
                .select_related("user")
                .filter(token_hash=hash_token(token))
                .first()
            )
            if invitation is None or not invitation.is_valid:
                raise AppError("INVALID_INVITATION", "Activation invitation is invalid or expired.", 400)

            user = invitation.user
            if user.account_status == AccountStatus.DISABLED:
                raise AppError("ACCOUNT_DISABLED", "Account is disabled.", 403)

            try:
                validate_password(password, user=user)
            except DjangoValidationError as exc:
                raise AppError("WEAK_PASSWORD", "; ".join(str(m) for m in exc.messages), 400)

            user.set_password(password)
            user.save(update_fields=["password", "updated_at"])

            _, challenge_token, options = build_webauthn_registration_options(
                user=user,
                device_label=device_label,
                source_ip=getattr(request, "client_ip", None),
            )
            record_audit_log(
                actor_user=user,
                action="ACCOUNT_PASSWORD_SET_AWAITING_WEBAUTHN",
                resource_type="User",
                resource_id=str(user.id),
                source_ip=getattr(request, "client_ip", None),
            )

        return Response(
            {
                "username": user.username,
                "registration_challenge_token": challenge_token,
                "activation_token": token,
                "webauthn_options": options,
                "next_step": "COMPLETE_WEBAUTHN_ENROLLMENT",
            }
        )


class ActivateWebAuthnVerifyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        activation_token = (request.data.get("activation_token") or "").strip()
        challenge_token = (request.data.get("registration_challenge_token") or "").strip()
        credential = request.data.get("credential")
        device_label = (request.data.get("device_label") or "Primary Passkey").strip()

        if not activation_token or not challenge_token or not credential:
            raise AppError(
                "VALIDATION_ERROR",
                "activation_token, registration_challenge_token, and credential are required.",
                400,
            )

        with transaction.atomic():
            invitation = (
                ActivationInvitation.objects.select_for_update()
                .select_related("user")
                .filter(token_hash=hash_token(activation_token))
                .first()
            )
            if invitation is None or not invitation.is_valid:
                raise AppError("INVALID_INVITATION", "Activation invitation is invalid or expired.", 400)

            user = invitation.user
            device = verify_and_store_webauthn_registration(
                user=user,
                challenge_token=challenge_token,
                credential_payload=credential,
                device_label=device_label,
                source_ip=getattr(request, "client_ip", None),
            )
            invitation.used_at = timezone.now()
            invitation.save(update_fields=["used_at"])

        return Response(
            {
                "username": user.username,
                "account_status": user.account_status,
                "device_id": str(device.id),
                "device_status": device.device_status,
                "message": "Passkey enrolled. An administrator must approve your device before login.",
            },
            status=status.HTTP_201_CREATED,
        )


class LoginStep1View(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        source_ip = getattr(request, "client_ip", None)
        user_agent = request.META.get("HTTP_USER_AGENT", "")

        if is_ip_blocked(source_ip):
            LoginEvent.objects.create(
                username_attempted=username,
                source_ip=source_ip,
                user_agent=user_agent[:500],
                risk_level=RiskLevel.CRITICAL,
                decision="BLOCKED",
                failure_reason="Blocked IP address",
            )
            create_security_alert(
                event_type="BLOCKED_ACCESS_ATTEMPT",
                severity=RiskLevel.CRITICAL,
                description=f"Denied login attempt from blocked IP {source_ip}.",
                source_ip=source_ip,
            )
            raise AppError("IP_BLOCKED", "Access denied from this network address.", 403)

        allowed_ip, retry_after = check_rate_limit(f"login_ip:{source_ip or 'unknown'}", limit=10, window_seconds=300)
        allowed_user, retry_user = check_rate_limit(f"login_user:{username.lower()}", limit=8, window_seconds=300)
        if not allowed_ip or not allowed_user:
            create_security_alert(
                event_type="REPEATED_FAILED_AUTHENTICATION",
                severity=RiskLevel.HIGH,
                description=f"Rate limit triggered on login for username '{username}' from {source_ip}.",
                source_ip=source_ip,
            )
            raise AppError(
                "RATE_LIMIT_EXCEEDED",
                f"Too many login attempts. Try again in {max(retry_after, retry_user)} seconds.",
                429,
            )

        user = User.objects.filter(username=username).first()
        if user is None or not user.has_usable_password() or not user.check_password(password):
            LoginEvent.objects.create(
                user=user,
                username_attempted=username,
                source_ip=source_ip,
                user_agent=user_agent[:500],
                risk_level=RiskLevel.MEDIUM,
                decision="FAILED",
                failure_reason="Invalid credentials",
            )
            if count_recent_failures(username, source_ip) >= 3:
                create_security_alert(
                    event_type="REPEATED_FAILED_AUTHENTICATION",
                    severity=RiskLevel.HIGH,
                    description=f"Repeated failed login attempts detected for '{username}'.",
                    user=user,
                    source_ip=source_ip,
                )
            raise AppError("INVALID_CREDENTIALS", "Invalid username or password.", 401)

        if user.account_status == AccountStatus.DISABLED:
            LoginEvent.objects.create(
                user=user,
                username_attempted=username,
                source_ip=source_ip,
                user_agent=user_agent[:500],
                risk_level=RiskLevel.HIGH,
                decision="BLOCKED",
                failure_reason="Disabled account",
            )
            create_security_alert(
                event_type="DISABLED_ACCOUNT_LOGIN_ATTEMPT",
                severity=RiskLevel.HIGH,
                description=f"Disabled account '{user.username}' attempted login.",
                user=user,
                source_ip=source_ip,
            )
            raise AppError("ACCOUNT_DISABLED", "This account has been disabled.", 403)

        if user.account_status == AccountStatus.PENDING_ACTIVATION:
            pending_dev = user.trusted_devices.filter(device_status=DeviceStatus.PENDING).exists()
            if pending_dev:
                raise AppError("DEVICE_PENDING_APPROVAL", "Initial device is pending administrator approval.", 403)
            raise AppError("ACCOUNT_NOT_ACTIVATED", "Account activation is incomplete.", 403)

        if not user.trusted_devices.exclude(device_status=DeviceStatus.REVOKED).exists():
            raise AppError("NO_AUTHENTICATOR_REGISTERED", "No registered authenticator device found.", 403)

        _, challenge_token, options = build_webauthn_login_options(user=user, source_ip=source_ip)
        return Response(
            {
                "preauth_token": challenge_token,
                "username": user.username,
                "webauthn_options": options,
                "totp_available": user.totp_enabled,
            }
        )


class WebAuthnLoginOptionsView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        preauth_token = (request.data.get("preauth_token") or "").strip()
        if not preauth_token:
            raise AppError("VALIDATION_ERROR", "preauth_token is required.", 400)

        challenge = (
            PreAuthChallenge.objects.select_related("user")
            .filter(
                token_hash=hash_token(preauth_token),
                challenge_type=PreAuthChallenge.CHALLENGE_WEBAUTHN_LOGIN,
            )
            .first()
        )
        if challenge is None or not challenge.is_active:
            raise AppError("INVALID_CHALLENGE", "Pre-authentication challenge is invalid or expired.", 400)

        _, new_token, options = build_webauthn_login_options(
            user=challenge.user,
            source_ip=getattr(request, "client_ip", None),
        )
        challenge.consumed_at = timezone.now()
        challenge.save(update_fields=["consumed_at"])
        return Response({"preauth_token": new_token, "webauthn_options": options})


class WebAuthnLoginVerifyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        preauth_token = (request.data.get("preauth_token") or "").strip()
        credential = request.data.get("credential")
        source_ip = getattr(request, "client_ip", None)
        user_agent = request.META.get("HTTP_USER_AGENT", "")

        if not preauth_token or not credential:
            raise AppError("VALIDATION_ERROR", "preauth_token and credential are required.", 400)

        if is_ip_blocked(source_ip):
            raise AppError("IP_BLOCKED", "Access denied from this network address.", 403)

        challenge = (
            PreAuthChallenge.objects.select_related("user")
            .filter(
                token_hash=hash_token(preauth_token),
                challenge_type=PreAuthChallenge.CHALLENGE_WEBAUTHN_LOGIN,
            )
            .first()
        )
        if challenge is None or not challenge.is_active:
            raise AppError("INVALID_CHALLENGE", "Pre-authentication challenge is invalid or expired.", 400)

        user = challenge.user
        device = verify_webauthn_assertion_for_user(
            user=user,
            challenge_token=preauth_token,
            credential_payload=credential,
            source_ip=source_ip,
        )

        has_history, familiar = is_familiar_ip(user, source_ip)
        if has_history and not familiar:
            create_security_alert(
                event_type="UNRECOGNIZED_IP_ADDRESS",
                severity=RiskLevel.HIGH,
                description=f"User {user.username} authenticated from unfamiliar IP {source_ip}; additional verification required.",
                user=user,
                device=device,
                source_ip=source_ip,
            )
            _, step_up_token = issue_preauth_challenge(
                user=user,
                challenge_type=PreAuthChallenge.CHALLENGE_STEP_UP,
                challenge_bytes=secrets.token_bytes(32),
                source_ip=source_ip,
                device_label=str(device.id),
                risk_level=RiskLevel.HIGH,
                requires_step_up=True,
            )
            LoginEvent.objects.create(
                user=user,
                username_attempted=user.username,
                device=device,
                source_ip=source_ip,
                user_agent=user_agent[:500],
                risk_level=RiskLevel.HIGH,
                decision="CHALLENGE_REQUIRED",
                failure_reason="Unfamiliar IP requires additional risk verification",
            )
            return Response(
                {
                    "status": "STEP_UP_REQUIRED",
                    "step_up_token": step_up_token,
                    "reason": "UNRECOGNIZED_IP",
                    "totp_required": user.totp_enabled,
                }
            )

        _, raw_session = create_auth_session(
            user=user,
            device=device,
            source_ip=source_ip,
            user_agent=user_agent,
        )
        LoginEvent.objects.create(
            user=user,
            username_attempted=user.username,
            device=device,
            source_ip=source_ip,
            user_agent=user_agent[:500],
            risk_level=RiskLevel.LOW,
            decision="PERMITTED",
        )
        resp = Response(
            {
                "status": "AUTHENTICATED",
                "user": UserSerializer(user).data,
                "device_id": str(device.id),
            }
        )
        return _set_session_cookies(resp, raw_session)


class StepUpRiskVerifyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        step_up_token = (request.data.get("step_up_token") or "").strip()
        totp_code = (request.data.get("totp_code") or "").strip()
        password = request.data.get("password") or ""
        source_ip = getattr(request, "client_ip", None)
        user_agent = request.META.get("HTTP_USER_AGENT", "")

        if not step_up_token:
            raise AppError("VALIDATION_ERROR", "step_up_token is required.", 400)

        with transaction.atomic():
            challenge = (
                PreAuthChallenge.objects.select_for_update()
                .select_related("user")
                .filter(
                    token_hash=hash_token(step_up_token),
                    challenge_type=PreAuthChallenge.CHALLENGE_STEP_UP,
                )
                .first()
            )
            if challenge is None or not challenge.is_active:
                raise AppError("INVALID_CHALLENGE", "Step-up verification challenge is invalid or expired.", 400)

            user = challenge.user
            if user.totp_enabled:
                if not totp_code or not verify_totp_code(user, totp_code):
                    raise AppError("INVALID_TOTP", "Invalid TOTP verification code.", 401)
            else:
                if not password or not user.check_password(password):
                    raise AppError("STEP_UP_FAILED", "Password re-verification failed for unfamiliar IP.", 401)

            challenge.consumed_at = timezone.now()
            challenge.save(update_fields=["consumed_at"])

            device = TrustedDevice.objects.filter(id=challenge.device_label, user=user).first() if challenge.device_label else None
            if device and device.device_status != DeviceStatus.APPROVED:
                raise AppError("DEVICE_NOT_APPROVED", "Device is not approved.", 403)

            _, raw_session = create_auth_session(
                user=user,
                device=device,
                source_ip=source_ip,
                user_agent=user_agent,
            )
            LoginEvent.objects.create(
                user=user,
                username_attempted=user.username,
                device=device,
                source_ip=source_ip,
                user_agent=user_agent[:500],
                risk_level=RiskLevel.MEDIUM,
                decision="PERMITTED",
            )
        resp = Response({"status": "AUTHENTICATED", "user": UserSerializer(user).data})
        return _set_session_cookies(resp, raw_session)


class TotpRecoveryLoginView(APIView):
    """Controlled TOTP fallback / recovery authentication endpoint."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        totp_code = (request.data.get("totp_code") or "").strip()
        source_ip = getattr(request, "client_ip", None)
        user_agent = request.META.get("HTTP_USER_AGENT", "")

        if is_ip_blocked(source_ip):
            raise AppError("IP_BLOCKED", "Access denied from this network address.", 403)

        user = User.objects.filter(username=username).first()
        if user is None or user.account_status != AccountStatus.ACTIVE or not user.totp_enabled:
            raise AppError("TOTP_RECOVERY_UNAVAILABLE", "Controlled TOTP fallback is not enabled for this account.", 403)
        if not user.check_password(password) or not verify_totp_code(user, totp_code):
            LoginEvent.objects.create(
                user=user,
                username_attempted=username,
                source_ip=source_ip,
                risk_level=RiskLevel.HIGH,
                decision="FAILED",
                failure_reason="Invalid TOTP fallback credentials",
            )
            raise AppError("INVALID_CREDENTIALS", "Invalid password or TOTP code.", 401)

        approved_device = user.trusted_devices.filter(device_status=DeviceStatus.APPROVED).first()
        if approved_device is None:
            raise AppError("DEVICE_PENDING_APPROVAL", "No approved device exists on this account.", 403)

        _, raw_session = create_auth_session(
            user=user,
            device=approved_device,
            source_ip=source_ip,
            user_agent=user_agent,
        )
        LoginEvent.objects.create(
            user=user,
            username_attempted=username,
            device=approved_device,
            source_ip=source_ip,
            risk_level=RiskLevel.MEDIUM,
            decision="PERMITTED",
            failure_reason="Controlled TOTP recovery login",
        )
        create_security_alert(
            event_type="TOTP_FALLBACK_LOGIN",
            severity=RiskLevel.MEDIUM,
            description=f"User {user.username} logged in using controlled TOTP fallback.",
            user=user,
            source_ip=source_ip,
        )
        resp = Response({"status": "AUTHENTICATED", "user": UserSerializer(user).data})
        return _set_session_cookies(resp, raw_session)


class TotpSetupView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request):
        assert_recent_reauth(request)
        secret, uri = setup_totp_for_user(request.user)
        return Response({"totp_secret": secret, "provisioning_uri": uri})


class TotpConfirmView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request):
        code = (request.data.get("totp_code") or "").strip()
        if not verify_totp_code(request.user, code):
            raise AppError("INVALID_TOTP", "Invalid TOTP verification code.", 400)
        request.user.totp_enabled = True
        request.user.save(update_fields=["totp_enabled", "updated_at"])
        record_audit_log(
            actor_user=request.user,
            action="TOTP_ENABLED",
            resource_type="User",
            resource_id=str(request.user.id),
        )
        return Response({"totp_enabled": True})


class ReauthenticateView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request):
        password = request.data.get("password") or ""
        if not password or not request.user.check_password(password):
            raise AppError("REAUTH_FAILED", "Password verification failed.", 401)
        session = request.auth_session
        session.last_reauthenticated_at = timezone.now()
        session.save(update_fields=["last_reauthenticated_at"])
        return Response({"reauthenticated_at": session.last_reauthenticated_at.isoformat()})


class LogoutView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request):
        session = getattr(request, "auth_session", None)
        if session is not None:
            session.revoked_at = timezone.now()
            session.save(update_fields=["revoked_at"])
        resp = Response({"logged_out": True})
        resp.delete_cookie(settings.SESSION_COOKIE_NAME, path="/")
        return resp


class MeView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class DeviceRegisterOptionsView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request):
        device_label = (request.data.get("device_label") or "Additional Device").strip()
        _, challenge_token, options = build_webauthn_registration_options(
            user=request.user,
            device_label=device_label,
            source_ip=getattr(request, "client_ip", None),
        )
        return Response({"registration_challenge_token": challenge_token, "webauthn_options": options})


class DeviceRegisterVerifyView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request):
        challenge_token = (request.data.get("registration_challenge_token") or "").strip()
        credential = request.data.get("credential")
        device_label = (request.data.get("device_label") or "Additional Device").strip()
        if not challenge_token or not credential:
            raise AppError("VALIDATION_ERROR", "registration_challenge_token and credential are required.", 400)
        device = verify_and_store_webauthn_registration(
            user=request.user,
            challenge_token=challenge_token,
            credential_payload=credential,
            device_label=device_label,
            source_ip=getattr(request, "client_ip", None),
        )
        return Response(TrustedDeviceSerializer(device).data, status=status.HTTP_201_CREATED)


class UserDevicesListView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request):
        devices = request.user.trusted_devices.order_by("-created_at")
        return Response(TrustedDeviceSerializer(devices, many=True).data)


class UserDeviceDeleteView(APIView):
    permission_classes = [IsActiveUser]

    def delete(self, request, device_id):
        device = request.user.trusted_devices.filter(id=device_id).first()
        if device is None:
            raise AppError("DEVICE_NOT_FOUND", "Device not found.", 404)
        device.device_status = DeviceStatus.REVOKED
        device.revoked_at = timezone.now()
        device.save(update_fields=["device_status", "revoked_at"])
        device.auth_sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        record_audit_log(
            actor_user=request.user,
            action="DEVICE_REVOKED_BY_USER",
            resource_type="TrustedDevice",
            resource_id=str(device.id),
        )
        return Response({"revoked": True, "device_id": str(device.id)})


class AdminUsersListCreateView(APIView):
    def get_permissions(self):
        return [IsSuperAdmin()]

    def get(self, request):
        users = User.objects.prefetch_related("roles").order_by("-created_at")
        return Response(UserSerializer(users, many=True).data)

    def post(self, request):
        assert_recent_reauth(request)
        serializer = AdminCreateUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if User.objects.filter(username=data["username"].strip()).exists():
            raise AppError("DUPLICATE_USERNAME", "A user with this username already exists.", 409)

        with transaction.atomic():
            user = User.objects.create_user(
                username=data["username"].strip(),
                email=data.get("email", ""),
                password=None,
                account_status=AccountStatus.PENDING_ACTIVATION,
            )
            for role in data["roles"]:
                UserRole.objects.create(user=user, role_name=role, assigned_by=request.user)
            invitation, raw_token = issue_activation_invitation(user=user, created_by=request.user)
            record_audit_log(
                actor_user=request.user,
                action="ADMIN_CREATED_USER",
                resource_type="User",
                resource_id=str(user.id),
                after_state={"username": user.username, "roles": data["roles"]},
                source_ip=getattr(request, "client_ip", None),
            )
        return Response(
            {
                "user": UserSerializer(user).data,
                "activation_token": raw_token,
                "activation_expires_at": invitation.expires_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


class AdminUserDetailView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request, user_id):
        user = User.objects.prefetch_related("roles").filter(id=user_id).first()
        if user is None:
            raise AppError("USER_NOT_FOUND", "User not found.", 404)
        return Response(UserSerializer(user).data)

    def patch(self, request, user_id):
        assert_recent_reauth(request)
        user = User.objects.filter(id=user_id).first()
        if user is None:
            raise AppError("USER_NOT_FOUND", "User not found.", 404)
        serializer = AdminUpdateUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        before = {"email": user.email, "roles": user.get_roles()}
        with transaction.atomic():
            if "email" in data:
                user.email = data["email"]
                user.save(update_fields=["email", "updated_at"])
            if "roles" in data:
                UserRole.objects.filter(user=user).delete()
                for role in data["roles"]:
                    UserRole.objects.create(user=user, role_name=role, assigned_by=request.user)
                create_security_alert(
                    event_type="ADMIN_PERMISSION_CHANGE",
                    severity=RiskLevel.HIGH,
                    description=f"Roles updated for user {user.username} to {data['roles']} by {request.user.username}.",
                    user=user,
                    source_ip=getattr(request, "client_ip", None),
                )
            record_audit_log(
                actor_user=request.user,
                action="ADMIN_UPDATED_USER",
                resource_type="User",
                resource_id=str(user.id),
                before_state=before,
                after_state={"email": user.email, "roles": user.get_roles()},
                source_ip=getattr(request, "client_ip", None),
            )
        return Response(UserSerializer(user).data)


class AdminUserDisableView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, user_id):
        assert_recent_reauth(request)
        user = User.objects.filter(id=user_id).first()
        if user is None:
            raise AppError("USER_NOT_FOUND", "User not found.", 404)
        if user.id == request.user.id:
            raise AppError("SELF_DISABLE_FORBIDDEN", "Administrators cannot disable their own active account.", 400)

        prev_status = user.account_status
        user.account_status = AccountStatus.DISABLED
        user.save(update_fields=["account_status", "updated_at"])
        revoked_count = revoke_all_user_sessions(user)
        create_security_alert(
            event_type="ACCOUNT_STATUS_CHANGE",
            severity=RiskLevel.MEDIUM,
            description=f"Account {user.username} disabled by {request.user.username}; {revoked_count} sessions revoked.",
            user=user,
            source_ip=getattr(request, "client_ip", None),
        )
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_DISABLED_USER",
            resource_type="User",
            resource_id=str(user.id),
            before_state={"account_status": prev_status},
            after_state={"account_status": AccountStatus.DISABLED, "revoked_sessions": revoked_count},
            source_ip=getattr(request, "client_ip", None),
        )
        return Response({"user": UserSerializer(user).data, "revoked_sessions": revoked_count})


class AdminUserEnableView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, user_id):
        assert_recent_reauth(request)
        user = User.objects.filter(id=user_id).first()
        if user is None:
            raise AppError("USER_NOT_FOUND", "User not found.", 404)
        prev_status = user.account_status
        user.account_status = AccountStatus.ACTIVE
        user.save(update_fields=["account_status", "updated_at"])
        create_security_alert(
            event_type="ACCOUNT_STATUS_CHANGE",
            severity=RiskLevel.LOW,
            description=f"Account {user.username} re-enabled by {request.user.username}.",
            user=user,
            source_ip=getattr(request, "client_ip", None),
        )
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_ENABLED_USER",
            resource_type="User",
            resource_id=str(user.id),
            before_state={"account_status": prev_status},
            after_state={"account_status": AccountStatus.ACTIVE},
            source_ip=getattr(request, "client_ip", None),
        )
        return Response({"user": UserSerializer(user).data})


class AdminUserRevokeSessionsView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, user_id):
        assert_recent_reauth(request)
        user = User.objects.filter(id=user_id).first()
        if user is None:
            raise AppError("USER_NOT_FOUND", "User not found.", 404)
        count = revoke_all_user_sessions(user)
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_REVOKED_USER_SESSIONS",
            resource_type="User",
            resource_id=str(user.id),
            after_state={"revoked_sessions": count},
            source_ip=getattr(request, "client_ip", None),
        )
        return Response({"user_id": str(user.id), "revoked_sessions": count})


class AdminDevicesListView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        status_filter = request.query_params.get("status")
        qs = TrustedDevice.objects.select_related("user").order_by("-created_at")
        if status_filter:
            qs = qs.filter(device_status=status_filter)
        return Response(TrustedDeviceSerializer(qs, many=True).data)


class AdminDeviceApproveView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, device_id):
        assert_recent_reauth(request)
        device = TrustedDevice.objects.select_related("user").filter(id=device_id).first()
        if device is None:
            raise AppError("DEVICE_NOT_FOUND", "Device not found.", 404)

        with transaction.atomic():
            prev_status = device.device_status
            device.device_status = DeviceStatus.APPROVED
            device.approved_by = request.user
            device.approved_at = timezone.now()
            device.revoked_at = None
            device.save(update_fields=["device_status", "approved_by", "approved_at", "revoked_at"])

            user = device.user
            if user.account_status == AccountStatus.PENDING_ACTIVATION and user.has_usable_password():
                user.account_status = AccountStatus.ACTIVE
                user.save(update_fields=["account_status", "updated_at"])

            record_audit_log(
                actor_user=request.user,
                action="ADMIN_APPROVED_DEVICE",
                resource_type="TrustedDevice",
                resource_id=str(device.id),
                before_state={"device_status": prev_status},
                after_state={"device_status": DeviceStatus.APPROVED, "user_status": user.account_status},
                source_ip=getattr(request, "client_ip", None),
            )
        return Response(TrustedDeviceSerializer(device).data)


class AdminDeviceBlockView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, device_id):
        assert_recent_reauth(request)
        device = TrustedDevice.objects.select_related("user").filter(id=device_id).first()
        if device is None:
            raise AppError("DEVICE_NOT_FOUND", "Device not found.", 404)
        prev_status = device.device_status
        device.device_status = DeviceStatus.BLOCKED
        device.revoked_at = timezone.now()
        device.save(update_fields=["device_status", "revoked_at"])
        device.auth_sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_BLOCKED_DEVICE",
            resource_type="TrustedDevice",
            resource_id=str(device.id),
            before_state={"device_status": prev_status},
            after_state={"device_status": DeviceStatus.BLOCKED},
            source_ip=getattr(request, "client_ip", None),
        )
        return Response(TrustedDeviceSerializer(device).data)


class AdminSecurityEventsView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        events = LoginEvent.objects.select_related("user").order_by("-created_at")[:200]
        return Response(LoginEventSerializer(events, many=True).data)


class AdminSecurityAlertsView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        alert_status = request.query_params.get("status", AlertStatus.OPEN)
        qs = SecurityAlert.objects.select_related("user").order_by("-created_at")
        if alert_status != "ALL":
            qs = qs.filter(status=alert_status)
        return Response(SecurityAlertSerializer(qs[:200], many=True).data)


class AdminResolveAlertView(APIView):
    permission_classes = [IsSuperAdmin]

    def post(self, request, alert_id):
        alert = SecurityAlert.objects.filter(id=alert_id).first()
        if alert is None:
            raise AppError("ALERT_NOT_FOUND", "Security alert not found.", 404)
        alert.status = AlertStatus.RESOLVED
        alert.resolved_at = timezone.now()
        alert.resolved_by = request.user
        alert.save(update_fields=["status", "resolved_at", "resolved_by"])
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_RESOLVED_SECURITY_ALERT",
            resource_type="SecurityAlert",
            resource_id=str(alert.id),
            source_ip=getattr(request, "client_ip", None),
        )
        return Response(SecurityAlertSerializer(alert).data)


class AdminBlockedIPsView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        rows = BlockedIP.objects.order_by("-created_at")
        return Response(
            [
                {
                    "id": str(b.id),
                    "ip_network": b.ip_network,
                    "reason": b.reason,
                    "created_at": b.created_at.isoformat(),
                    "expires_at": b.expires_at.isoformat() if b.expires_at else None,
                }
                for b in rows
            ]
        )

    def post(self, request):
        ip_network = (request.data.get("ip_network") or "").strip()
        reason = (request.data.get("reason") or "Blocked by administrator").strip()
        if not ip_network:
            raise AppError("VALIDATION_ERROR", "ip_network is required.", 400)
        obj, _ = BlockedIP.objects.update_or_create(
            ip_network=ip_network,
            defaults={"reason": reason, "blocked_by": request.user},
        )
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_BLOCKED_IP",
            resource_type="BlockedIP",
            resource_id=str(obj.id),
            after_state={"ip_network": ip_network, "reason": reason},
        )
        return Response({"id": str(obj.id), "ip_network": obj.ip_network, "reason": obj.reason}, status=status.HTTP_201_CREATED)


class AdminAuditLogsView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        logs = AuditLog.objects.select_related("actor_user").order_by("-created_at")[:300]
        return Response(
            [
                {
                    "id": str(log.id),
                    "actor_username": log.actor_user.username if log.actor_user else None,
                    "action": log.action,
                    "resource_type": log.resource_type,
                    "resource_id": log.resource_id,
                    "before_state": log.before_state,
                    "after_state": log.after_state,
                    "source_ip": log.source_ip,
                    "request_id": str(log.request_id) if log.request_id else None,
                    "created_at": log.created_at.isoformat(),
                }
                for log in logs
            ]
        )


class AdminSystemHealthView(APIView):
    permission_classes = [IsSuperAdmin]

    def get(self, request):
        db_ok = True
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception:
            db_ok = False
        return Response(
            {
                "status": "HEALTHY" if db_ok else "DEGRADED",
                "database": "OK" if db_ok else "ERROR",
                "db_vendor": connection.vendor,
                "timestamp": timezone.now().isoformat(),
            }
        )
