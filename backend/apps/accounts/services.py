import base64
import ipaddress
import json
import secrets
from datetime import timedelta
import pyotp
import webauthn
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from apps.common.audit import record_audit_log
from apps.common.exceptions import AppError
from apps.common.notifications import send_security_alert_email
from apps.common.services_crypto import decrypt_text, encrypt_text, hash_token
from .models import (
    AccountStatus,
    ActivationInvitation,
    AlertStatus,
    AuthSession,
    BlockedIP,
    DeviceStatus,
    LoginEvent,
    PreAuthChallenge,
    RiskLevel,
    SecurityAlert,
    TrustedDevice,
    User,
)


def create_security_alert(
    *,
    event_type: str,
    severity: str,
    description: str,
    user=None,
    device=None,
    source_ip: str | None = None,
) -> SecurityAlert:
    alert = SecurityAlert.objects.create(
        event_type=event_type,
        severity=severity,
        user=user,
        device=device,
        source_ip=source_ip,
        description=description,
    )
    send_security_alert_email(alert)
    return alert


def is_ip_blocked(source_ip: str | None) -> bool:
    if not source_ip:
        return False
    try:
        addr = ipaddress.ip_address(source_ip)
    except ValueError:
        return False
    now = timezone.now()
    for blocked in BlockedIP.objects.all():
        if blocked.expires_at and blocked.expires_at <= now:
            continue
        try:
            if addr in ipaddress.ip_network(blocked.ip_network, strict=False):
                return True
        except ValueError:
            continue
    return False


def is_familiar_ip(user: User, source_ip: str | None) -> tuple[bool, bool]:
    """
    Returns (has_prior_history, is_familiar).
    """
    prior_ips = list(
        LoginEvent.objects.filter(user=user, decision="PERMITTED")
        .exclude(source_ip__isnull=True)
        .values_list("source_ip", flat=True)
        .distinct()
    )
    if not prior_ips:
        return False, True
    if not source_ip:
        return True, False
    return True, source_ip in prior_ips


def count_recent_failures(username: str, source_ip: str | None, minutes: int = 15) -> int:
    cutoff = timezone.now() - timedelta(minutes=minutes)
    qs = LoginEvent.objects.filter(created_at__gte=cutoff, decision__in=["FAILED", "BLOCKED"])
    if source_ip:
        return qs.filter(source_ip=source_ip).count()
    return qs.filter(username_attempted=username).count()


def issue_activation_invitation(user: User, created_by: User | None) -> tuple[ActivationInvitation, str]:
    raw_token = secrets.token_urlsafe(32)
    invitation = ActivationInvitation.objects.create(
        user=user,
        token_hash=hash_token(raw_token),
        expires_at=timezone.now() + timedelta(seconds=settings.ACTIVATION_TOKEN_TTL_SECONDS),
        created_by=created_by,
    )
    return invitation, raw_token


def issue_preauth_challenge(
    *,
    user: User,
    challenge_type: str,
    challenge_bytes: bytes,
    source_ip: str | None,
    device_label: str = "",
    risk_level: str = RiskLevel.LOW,
    requires_step_up: bool = False,
) -> tuple[PreAuthChallenge, str]:
    raw_token = secrets.token_urlsafe(32)
    challenge = PreAuthChallenge.objects.create(
        user=user,
        challenge_type=challenge_type,
        token_hash=hash_token(raw_token),
        challenge_b64=base64.urlsafe_b64encode(challenge_bytes).decode("ascii"),
        source_ip=source_ip,
        device_label=device_label,
        risk_level=risk_level,
        requires_step_up=requires_step_up,
        expires_at=timezone.now() + timedelta(seconds=settings.PREAUTH_CHALLENGE_TTL_SECONDS),
    )
    return challenge, raw_token


def create_auth_session(
    *,
    user: User,
    device: TrustedDevice | None,
    source_ip: str | None,
    user_agent: str = "",
) -> tuple[AuthSession, str]:
    now = timezone.now()
    raw_token = secrets.token_urlsafe(48)
    session = AuthSession.objects.create(
        user=user,
        device=device,
        session_token_hash=hash_token(raw_token),
        source_ip=source_ip,
        user_agent=user_agent[:500],
        expires_at=now + timedelta(seconds=settings.SESSION_ABSOLUTE_TIMEOUT_SECONDS),
        idle_expires_at=now + timedelta(seconds=settings.SESSION_IDLE_TIMEOUT_SECONDS),
        last_activity_at=now,
        last_reauthenticated_at=now,
    )
    user.last_login_at = now
    user.save(update_fields=["last_login_at", "updated_at"])
    return session, raw_token


def revoke_all_user_sessions(user: User) -> int:
    now = timezone.now()
    return AuthSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)


def build_webauthn_registration_options(user: User, device_label: str, source_ip: str | None):
    exclude = []
    for dev in user.trusted_devices.exclude(device_status=DeviceStatus.REVOKED):
        try:
            exclude.append(PublicKeyCredentialDescriptor(id=webauthn.base64url_to_bytes(dev.credential_id)))
        except Exception:
            continue

    options = webauthn.generate_registration_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        rp_name=settings.WEBAUTHN_RP_NAME,
        user_id=user.id.bytes,
        user_name=user.username,
        user_display_name=user.username,
        exclude_credentials=exclude,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    challenge, challenge_token = issue_preauth_challenge(
        user=user,
        challenge_type=PreAuthChallenge.CHALLENGE_WEBAUTHN_REGISTER,
        challenge_bytes=options.challenge,
        source_ip=source_ip,
        device_label=device_label,
    )
    return challenge, challenge_token, json.loads(webauthn.options_to_json(options))


def verify_and_store_webauthn_registration(
    *,
    user: User,
    challenge_token: str,
    credential_payload: dict | str,
    device_label: str,
    source_ip: str | None,
) -> TrustedDevice:
    with transaction.atomic():
        challenge = (
            PreAuthChallenge.objects.select_for_update()
            .filter(
                token_hash=hash_token(challenge_token),
                user=user,
                challenge_type=PreAuthChallenge.CHALLENGE_WEBAUTHN_REGISTER,
            )
            .first()
        )
        if challenge is None or not challenge.is_active:
            raise AppError("INVALID_CHALLENGE", "Registration challenge is invalid or expired.", 400)

        expected_challenge = base64.urlsafe_b64decode(challenge.challenge_b64.encode("ascii"))
        try:
            verified = webauthn.verify_registration_response(
                credential=credential_payload,
                expected_challenge=expected_challenge,
                expected_rp_id=settings.WEBAUTHN_RP_ID,
                expected_origin=settings.WEBAUTHN_ALLOWED_ORIGINS,
                require_user_presence=True,
                require_user_verification=False,
            )
        except Exception as exc:
            raise AppError("WEBAUTHN_REGISTRATION_FAILED", f"WebAuthn registration verification failed: {exc}", 400)

        cred_id_b64 = webauthn.helpers.bytes_to_base64url(verified.credential_id)
        pub_key_b64 = base64.b64encode(verified.credential_public_key).decode("ascii")

        if TrustedDevice.objects.filter(credential_id=cred_id_b64).exists():
            raise AppError("DUPLICATE_CREDENTIAL", "This authenticator credential is already registered.", 409)

        challenge.consumed_at = timezone.now()
        challenge.save(update_fields=["consumed_at"])

        device = TrustedDevice.objects.create(
            user=user,
            device_label=device_label or challenge.device_label or "Passkey Device",
            credential_id=cred_id_b64,
            public_key=pub_key_b64,
            sign_count=verified.sign_count,
            aaguid=str(verified.aaguid or ""),
            transports=credential_payload.get("response", {}).get("transports", [])
            if isinstance(credential_payload, dict)
            else [],
            device_status=DeviceStatus.PENDING,
        )

    create_security_alert(
        event_type="NEW_DEVICE_REGISTRATION",
        severity=RiskLevel.MEDIUM,
        description=f"User {user.username} registered new device '{device.device_label}' pending administrator approval.",
        user=user,
        device=device,
        source_ip=source_ip,
    )
    record_audit_log(
        actor_user=user,
        action="DEVICE_REGISTERED_PENDING_APPROVAL",
        resource_type="TrustedDevice",
        resource_id=str(device.id),
        after_state={"device_label": device.device_label, "device_status": device.device_status},
        source_ip=source_ip,
    )
    return device


def build_webauthn_login_options(user: User, source_ip: str | None) -> tuple[PreAuthChallenge, str, dict]:
    allow_creds = []
    for dev in user.trusted_devices.exclude(device_status=DeviceStatus.REVOKED):
        try:
            allow_creds.append(PublicKeyCredentialDescriptor(id=webauthn.base64url_to_bytes(dev.credential_id)))
        except Exception:
            continue

    options = webauthn.generate_authentication_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        allow_credentials=allow_creds or None,
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    challenge, challenge_token = issue_preauth_challenge(
        user=user,
        challenge_type=PreAuthChallenge.CHALLENGE_WEBAUTHN_LOGIN,
        challenge_bytes=options.challenge,
        source_ip=source_ip,
    )
    return challenge, challenge_token, json.loads(webauthn.options_to_json(options))


def verify_webauthn_assertion_for_user(
    *,
    user: User,
    challenge_token: str,
    credential_payload: dict | str,
    source_ip: str | None,
) -> TrustedDevice:
    with transaction.atomic():
        challenge = (
            PreAuthChallenge.objects.select_for_update()
            .filter(
                token_hash=hash_token(challenge_token),
                user=user,
                challenge_type=PreAuthChallenge.CHALLENGE_WEBAUTHN_LOGIN,
            )
            .first()
        )
        if challenge is None or not challenge.is_active:
            raise AppError("INVALID_CHALLENGE", "Authentication challenge is invalid or expired.", 400)

        cred_id = credential_payload.get("id") if isinstance(credential_payload, dict) else None
        if not cred_id and isinstance(credential_payload, str):
            try:
                cred_id = json.loads(credential_payload).get("id")
            except Exception:
                cred_id = None

        device = TrustedDevice.objects.filter(user=user, credential_id=cred_id).first()
        if device is None:
            LoginEvent.objects.create(
                user=user,
                username_attempted=user.username,
                source_ip=source_ip,
                risk_level=RiskLevel.HIGH,
                decision="BLOCKED",
                failure_reason="Unregistered WebAuthn credential",
            )
            create_security_alert(
                event_type="UNREGISTERED_DEVICE_LOGIN",
                severity=RiskLevel.HIGH,
                description=f"Login attempted with unregistered device credential for user {user.username}.",
                user=user,
                source_ip=source_ip,
            )
            raise AppError("UNAPPROVED_DEVICE", "Authenticator device is not recognized.", 403)

        expected_challenge = base64.urlsafe_b64decode(challenge.challenge_b64.encode("ascii"))
        pub_key_bytes = base64.b64decode(device.public_key.encode("ascii"))
        try:
            verified = webauthn.verify_authentication_response(
                credential=credential_payload,
                expected_challenge=expected_challenge,
                expected_rp_id=settings.WEBAUTHN_RP_ID,
                expected_origin=settings.WEBAUTHN_ALLOWED_ORIGINS,
                credential_public_key=pub_key_bytes,
                credential_current_sign_count=device.sign_count,
                require_user_verification=False,
            )
        except Exception as exc:
            LoginEvent.objects.create(
                user=user,
                username_attempted=user.username,
                device=device,
                source_ip=source_ip,
                risk_level=RiskLevel.HIGH,
                decision="FAILED",
                failure_reason="WebAuthn assertion failed",
            )
            raise AppError("WEBAUTHN_AUTH_FAILED", f"WebAuthn authentication failed: {exc}", 401)

        challenge.consumed_at = timezone.now()
        challenge.save(update_fields=["consumed_at"])
        device.sign_count = verified.new_sign_count
        device.last_used_at = timezone.now()
        device.save(update_fields=["sign_count", "last_used_at"])

        if device.device_status == DeviceStatus.PENDING:
            LoginEvent.objects.create(
                user=user,
                username_attempted=user.username,
                device=device,
                source_ip=source_ip,
                risk_level=RiskLevel.MEDIUM,
                decision="BLOCKED",
                failure_reason="Device pending admin approval",
            )
            create_security_alert(
                event_type="UNAPPROVED_DEVICE_ACCESS",
                severity=RiskLevel.MEDIUM,
                description=f"Blocked login on unapproved device '{device.device_label}' for {user.username}.",
                user=user,
                device=device,
                source_ip=source_ip,
            )
            raise AppError("DEVICE_PENDING_APPROVAL", "Device is awaiting administrator approval.", 403)

        if device.device_status in (DeviceStatus.BLOCKED, DeviceStatus.REVOKED):
            LoginEvent.objects.create(
                user=user,
                username_attempted=user.username,
                device=device,
                source_ip=source_ip,
                risk_level=RiskLevel.HIGH,
                decision="BLOCKED",
                failure_reason=f"Device is {device.device_status.lower()}",
            )
            create_security_alert(
                event_type="REVOKED_OR_BLOCKED_DEVICE_ACCESS",
                severity=RiskLevel.HIGH,
                description=f"Blocked login attempt on {device.device_status.lower()} device '{device.device_label}'.",
                user=user,
                device=device,
                source_ip=source_ip,
            )
            raise AppError("DEVICE_REVOKED_OR_BLOCKED", "This device has been revoked or blocked.", 403)

        if user.account_status != AccountStatus.ACTIVE:
            raise AppError("ACCOUNT_DISABLED", "Account is disabled or inactive.", 403)

        return device


def setup_totp_for_user(user: User) -> tuple[str, str]:
    secret = pyotp.random_base32()
    user.totp_secret_encrypted = encrypt_text(secret)
    user.totp_enabled = False
    user.save(update_fields=["totp_secret_encrypted", "totp_enabled", "updated_at"])
    uri = pyotp.totp.TOTP(secret).provisioning_uri(name=user.username, issuer_name=settings.WEBAUTHN_RP_NAME)
    return secret, uri


def verify_totp_code(user: User, code: str) -> bool:
    if not user.totp_secret_encrypted:
        return False
    secret = decrypt_text(user.totp_secret_encrypted)
    totp = pyotp.TOTP(secret)
    return bool(totp.verify(code.strip(), valid_window=1))
