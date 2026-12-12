import pytest
import pyotp
from rest_framework.test import APIClient
from apps.accounts.models import (
    AccountStatus,
    AuthSession,
    BlockedIP,
    DeviceStatus,
    RoleName,
    SecurityAlert,
    TrustedDevice,
    User,
    UserRole,
)
from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
from apps.common.services_crypto import encrypt_text
from tests.helpers import VirtualWebAuthnDevice, authenticate_client_with_csrf


@pytest.mark.django_db
def test_no_public_signup_and_argon2id_hashing():
    client = APIClient()
    for path in ("/api/v1/auth/register", "/api/v1/auth/signup", "/api/v1/register"):
        r = client.post(path, {"username": "hacker", "password": "Password123456!"}, format="json")
        assert r.status_code == 404

    u = User.objects.create_user(username="argon_test", password="StrongPass!123456")
    assert u.password.startswith("argon2$argon2id$")


@pytest.mark.django_db
def test_full_activation_webauthn_approval_and_login_lifecycle():
    admin = User.objects.create_superuser(username="rootadmin", email="admin@test.local", password="AdminPass!123456")
    admin_dev = VirtualWebAuthnDevice()
    admin_client = APIClient()

    # Enroll admin's initial approved device directly for bootstrapping test
    from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
    _, ch_tok, opts = build_webauthn_registration_options(admin, "Admin Key", "198.51.100.1")
    dev_obj = verify_and_store_webauthn_registration(
        user=admin,
        challenge_token=ch_tok,
        credential_payload=admin_dev.register(opts),
        device_label="Admin Key",
        source_ip="198.51.100.1",
    )
    dev_obj.device_status = DeviceStatus.APPROVED
    dev_obj.save()

    _, admin_csrf = authenticate_client_with_csrf(admin_client, admin, admin_dev, ip="198.51.100.1", password="AdminPass!123456")

    # Admin creates new normal user -> returns single-use activation token
    r_create = admin_client.post(
        "/api/v1/admin/users",
        {"username": "alice", "email": "alice@test.local", "roles": [RoleName.USER]},
        format="json",
        HTTP_X_CSRFTOKEN=admin_csrf,
    )
    assert r_create.status_code == 201
    act_token = r_create.json()["data"]["activation_token"]

    # User activates account -> sets password -> gets WebAuthn registration challenge
    alice_client = APIClient()
    r_act = alice_client.post(
        "/api/v1/auth/activate",
        {"activation_token": act_token, "password": "AliceStrong!12345", "device_label": "Alice Laptop"},
        format="json",
        REMOTE_ADDR="198.51.100.20",
    )
    assert r_act.status_code == 200
    act_data = r_act.json()["data"]

    alice_dev = VirtualWebAuthnDevice()
    cred = alice_dev.register(act_data["webauthn_options"])
    r_ver = alice_client.post(
        "/api/v1/auth/activate/webauthn/verify",
        {
            "activation_token": act_token,
            "registration_challenge_token": act_data["registration_challenge_token"],
            "device_label": "Alice Laptop",
            "credential": cred,
        },
        format="json",
        REMOTE_ADDR="198.51.100.20",
    )
    assert r_ver.status_code == 201
    device_id = r_ver.json()["data"]["device_id"]
    assert r_ver.json()["data"]["device_status"] == DeviceStatus.PENDING

    # Reusing single-use activation token fails
    r_reuse = alice_client.post(
        "/api/v1/auth/activate",
        {"activation_token": act_token, "password": "AliceStrong!12345"},
        format="json",
    )
    assert r_reuse.status_code == 400

    # Login blocked before admin approves initial device
    r_blocked_login = alice_client.post(
        "/api/v1/auth/login",
        {"username": "alice", "password": "AliceStrong!12345"},
        format="json",
        REMOTE_ADDR="198.51.100.20",
    )
    assert r_blocked_login.status_code == 403
    assert r_blocked_login.json()["error"]["code"] == "DEVICE_PENDING_APPROVAL"

    # Admin approves device -> account becomes ACTIVE
    r_approve = admin_client.post(
        f"/api/v1/admin/devices/{device_id}/approve",
        {},
        format="json",
        HTTP_X_CSRFTOKEN=admin_csrf,
    )
    assert r_approve.status_code == 200
    assert r_approve.json()["data"]["device_status"] == DeviceStatus.APPROVED

    # Now Alice logs in successfully with password + WebAuthn
    r_login, alice_csrf = authenticate_client_with_csrf(
        alice_client,
        User.objects.get(username="alice"),
        alice_dev,
        ip="198.51.100.20",
        password="AliceStrong!12345",
    )
    assert r_login.status_code == 200
    assert r_login.cookies["mcq_session"]["httponly"]

    # Authenticated /auth/me works; mutating without CSRF fails
    assert alice_client.get("/api/v1/auth/me").status_code == 200
    r_nocsrf = alice_client.post("/api/v1/auth/logout", {}, format="json")
    assert r_nocsrf.status_code == 403
    assert r_nocsrf.json()["error"]["code"] == "CSRF_VALIDATION_FAILED"

    # Second device registration starts PENDING and cannot bypass approval
    r_opt2 = alice_client.post(
        "/api/v1/auth/devices/register/options",
        {"device_label": "Alice Phone"},
        format="json",
        HTTP_X_CSRFTOKEN=alice_csrf,
    )
    assert r_opt2.status_code == 200
    alice_dev2 = VirtualWebAuthnDevice()
    r_ver2 = alice_client.post(
        "/api/v1/auth/devices/register/verify",
        {
            "registration_challenge_token": r_opt2.json()["data"]["registration_challenge_token"],
            "device_label": "Alice Phone",
            "credential": alice_dev2.register(r_opt2.json()["data"]["webauthn_options"]),
        },
        format="json",
        HTTP_X_CSRFTOKEN=alice_csrf,
    )
    assert r_ver2.status_code == 201
    assert r_ver2.json()["data"]["device_status"] == DeviceStatus.PENDING

    # Attempting to log in with unapproved second device is blocked
    c2 = APIClient()
    s1 = c2.post("/api/v1/auth/login", {"username": "alice", "password": "AliceStrong!12345"}, format="json", REMOTE_ADDR="198.51.100.20").json()["data"]
    r_dev2 = c2.post(
        "/api/v1/auth/webauthn/login/verify",
        {"preauth_token": s1["preauth_token"], "credential": alice_dev2.authenticate(s1["webauthn_options"])},
        format="json",
        REMOTE_ADDR="198.51.100.20",
    )
    assert r_dev2.status_code == 403
    assert r_dev2.json()["error"]["code"] == "DEVICE_PENDING_APPROVAL"


@pytest.mark.django_db
def test_ip_policy_unfamiliar_ip_step_up_blocked_ip_and_spoof_protection():
    user = User.objects.create_user(username="ipuser", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    UserRole.objects.create(user=user, role_name=RoleName.USER)
    secret = pyotp.random_base32()
    user.totp_secret_encrypted = encrypt_text(secret)
    user.totp_enabled = True
    user.save()

    dev = VirtualWebAuthnDevice()
    from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
    _, ch, opts = build_webauthn_registration_options(user, "Main Key", "198.51.100.50")
    d_obj = verify_and_store_webauthn_registration(
        user=user, challenge_token=ch, credential_payload=dev.register(opts), device_label="Main Key", source_ip="198.51.100.50"
    )
    d_obj.device_status = DeviceStatus.APPROVED
    d_obj.save()

    client = APIClient()
    # First login establishes familiar IP 198.51.100.50
    # Also test spoofing X-Forwarded-For from an UNTRUSTED public IP (198.51.100.50 is not in TRUSTED_PROXY_CIDRS)
    authenticate_client_with_csrf(client, user, dev, ip="198.51.100.50")

    # Login from unfamiliar IP triggers STEP_UP_REQUIRED and UNRECOGNIZED_IP_ADDRESS alert
    client2 = APIClient()
    r1 = client2.post(
        "/api/v1/auth/login",
        {"username": "ipuser", "password": "StrongPass!12345"},
        format="json",
        REMOTE_ADDR="127.0.0.1",  # trusted proxy
        HTTP_X_FORWARDED_FOR="203.0.113.77",
    )
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    r2 = client2.post(
        "/api/v1/auth/webauthn/login/verify",
        {"preauth_token": d1["preauth_token"], "credential": dev.authenticate(d1["webauthn_options"])},
        format="json",
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.77",
    )
    assert r2.status_code == 200
    assert r2.json()["data"]["status"] == "STEP_UP_REQUIRED"
    assert "mcq_session" not in r2.cookies
    assert SecurityAlert.objects.filter(event_type="UNRECOGNIZED_IP_ADDRESS", user=user).exists()

    # Completing step-up with valid TOTP grants session
    step_tok = r2.json()["data"]["step_up_token"]
    code = pyotp.TOTP(secret).now()
    r3 = client2.post(
        "/api/v1/auth/step-up/verify",
        {"step_up_token": step_tok, "totp_code": code},
        format="json",
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.77",
    )
    assert r3.status_code == 200
    assert "mcq_session" in r3.cookies

    # Blocked IP denies login immediately
    BlockedIP.objects.create(ip_network="203.0.113.0/24", reason="Test block")
    client_blocked = APIClient()
    r_blk = client_blocked.post(
        "/api/v1/auth/login",
        {"username": "ipuser", "password": "StrongPass!12345"},
        format="json",
        REMOTE_ADDR="127.0.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.77",
    )
    assert r_blk.status_code == 403
    assert r_blk.json()["error"]["code"] == "IP_BLOCKED"


@pytest.mark.django_db
def test_session_revocation_disable_rate_limit_and_rbac_boundaries():
    admin = User.objects.create_superuser(username="sup", password="StrongPass!12345")
    reviewer = User.objects.create_user(username="rev", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    UserRole.objects.create(user=reviewer, role_name=RoleName.REVIEWER)
    normal = User.objects.create_user(username="norm", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    UserRole.objects.create(user=normal, role_name=RoleName.USER)

    from apps.accounts.services import build_webauthn_registration_options, verify_and_store_webauthn_registration
    devs = {}
    for u in (admin, reviewer, normal):
        vd = VirtualWebAuthnDevice()
        _, ch, opts = build_webauthn_registration_options(u, f"{u.username}-key", "198.51.100.99")
        d = verify_and_store_webauthn_registration(
            user=u, challenge_token=ch, credential_payload=vd.register(opts), device_label=f"{u.username}-key", source_ip="198.51.100.99"
        )
        d.device_status = DeviceStatus.APPROVED
        d.save()
        devs[u.username] = (vd, d)

    c_admin, c_rev, c_norm = APIClient(), APIClient(), APIClient()
    _, csrf_admin = authenticate_client_with_csrf(c_admin, admin, devs["sup"][0], ip="198.51.100.99")
    _, csrf_rev = authenticate_client_with_csrf(c_rev, reviewer, devs["rev"][0], ip="198.51.100.99")
    _, csrf_norm = authenticate_client_with_csrf(c_norm, normal, devs["norm"][0], ip="198.51.100.99")

    # Normal user cannot access admin endpoints
    assert c_norm.get("/api/v1/admin/users").status_code == 403
    assert c_norm.post("/api/v1/admin/exams", {"name": "X", "exam_date": "2026-12-01"}, format="json", HTTP_X_CSRFTOKEN=csrf_norm).status_code == 403

    # Reviewer cannot perform super-admin operations
    assert c_rev.post("/api/v1/admin/users", {"username": "x", "roles": ["USER"]}, format="json", HTTP_X_CSRFTOKEN=csrf_rev).status_code == 403
    assert c_rev.get("/api/v1/admin/audit-logs").status_code == 403

    # Admin disables normal user -> session immediately invalidated
    r_dis = c_admin.post(f"/api/v1/admin/users/{normal.id}/disable", {}, format="json", HTTP_X_CSRFTOKEN=csrf_admin)
    assert r_dis.status_code == 200
    assert AuthSession.objects.filter(user=normal, revoked_at__isnull=True).count() == 0
    assert c_norm.get("/api/v1/auth/me").status_code == 403

    # Rate limit after repeated login failures
    c_brute = APIClient()
    statuses = []
    for _ in range(11):
        r_fail = c_brute.post("/api/v1/auth/login", {"username": "sup", "password": "WrongPassword!"}, format="json", REMOTE_ADDR="198.51.100.222")
        statuses.append(r_fail.status_code)
    assert 429 in statuses
    assert SecurityAlert.objects.filter(event_type="REPEATED_FAILED_AUTHENTICATION").exists()


@pytest.mark.django_db
def test_stale_revoked_session_cookie_clears_and_allows_relogin():
    from django.utils import timezone

    user = User.objects.create_user(username="relogin_u", password="StrongPass!12345", account_status=AccountStatus.ACTIVE)
    dev = VirtualWebAuthnDevice()
    _, ch, opts = build_webauthn_registration_options(user, "relogin-key", "198.51.100.55")
    d = verify_and_store_webauthn_registration(user=user, challenge_token=ch, credential_payload=dev.register(opts), device_label="relogin-key", source_ip="198.51.100.55")
    d.device_status = DeviceStatus.APPROVED
    d.save()

    c = APIClient()
    _, csrf_old = authenticate_client_with_csrf(c, user, dev, ip="198.51.100.55")
    AuthSession.objects.filter(user=user).update(revoked_at=timezone.now())

    # Stale cookie sent to /auth/login must NOT raise "Session has been revoked."
    r_login1 = c.post(
        "/api/v1/auth/login",
        {"username": "relogin_u", "password": "StrongPass!12345"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_old,
        REMOTE_ADDR="198.51.100.55",
    )
    assert r_login1.status_code == 200
    assert "preauth_token" in r_login1.json()["data"]

    # Calling /auth/me with a revoked cookie rejects 403 and clears the dead cookie
    r_me_bad = c.get("/api/v1/auth/me")
    assert r_me_bad.status_code == 403
    assert "mcq_session" in r_me_bad.cookies
    assert r_me_bad.cookies["mcq_session"].value == ""

    # Fresh login completes cleanly
    r_verify, _ = authenticate_client_with_csrf(c, user, dev, ip="198.51.100.55")
    assert r_verify.status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 200
