import uuid
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models
from django.utils import timezone


class AccountStatus(models.TextChoices):
    PENDING_ACTIVATION = "PENDING_ACTIVATION", "Pending Activation"
    ACTIVE = "ACTIVE", "Active"
    DISABLED = "DISABLED", "Disabled"


class RoleName(models.TextChoices):
    SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
    REVIEWER = "REVIEWER", "Reviewer"
    USER = "USER", "User"


class DeviceStatus(models.TextChoices):
    PENDING = "PENDING", "Pending Approval"
    APPROVED = "APPROVED", "Approved"
    BLOCKED = "BLOCKED", "Blocked"
    REVOKED = "REVOKED", "Revoked"


class RiskLevel(models.TextChoices):
    LOW = "LOW", "Low"
    MEDIUM = "MEDIUM", "Medium"
    HIGH = "HIGH", "High"
    CRITICAL = "CRITICAL", "Critical"


class AlertStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    RESOLVED = "RESOLVED", "Resolved"


class UserManager(BaseUserManager):
    def create_user(self, username: str, email: str = "", password: str | None = None, **extra_fields):
        if not username:
            raise ValueError("Username is required")
        email = self.normalize_email(email) if email else ""
        user = self.model(username=username.strip(), email=email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, username: str, email: str = "", password: str | None = None, **extra_fields):
        extra_fields.setdefault("account_status", AccountStatus.ACTIVE)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        user = self.create_user(username=username, email=email, password=password, **extra_fields)
        UserRole.objects.get_or_create(user=user, role_name=RoleName.SUPER_ADMIN)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=150, unique=True, db_index=True)
    email = models.EmailField(blank=True)
    account_status = models.CharField(
        max_length=32,
        choices=AccountStatus.choices,
        default=AccountStatus.PENDING_ACTIVATION,
        db_index=True,
    )
    totp_secret_encrypted = models.TextField(blank=True, default="")
    totp_enabled = models.BooleanField(default=False)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_login_at = models.DateTimeField(null=True, blank=True)

    objects = UserManager()

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]

    class Meta:
        db_table = "users"
        indexes = [
            models.Index(fields=["account_status", "created_at"]),
        ]

    @property
    def is_active(self) -> bool:
        return self.account_status == AccountStatus.ACTIVE

    @is_active.setter
    def is_active(self, value: bool) -> None:
        self.account_status = AccountStatus.ACTIVE if value else AccountStatus.DISABLED

    def get_roles(self) -> list[str]:
        return list(self.roles.values_list("role_name", flat=True))

    def has_role(self, *allowed_roles: str) -> bool:
        if self.is_superuser:
            return True
        user_roles = set(self.get_roles())
        return bool(user_roles.intersection(allowed_roles))

    def __str__(self) -> str:
        return self.username


class UserRole(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="roles")
    role_name = models.CharField(max_length=32, choices=RoleName.choices)
    assigned_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_roles",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "user_roles"
        constraints = [
            models.UniqueConstraint(fields=["user", "role_name"], name="uq_user_role"),
        ]
        indexes = [
            models.Index(fields=["user", "role_name"]),
        ]


class ActivationInvitation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="activation_invitations")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_invitations",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "activation_invitations"
        indexes = [
            models.Index(fields=["user", "expires_at"]),
        ]

    @property
    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now()


class TrustedDevice(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="trusted_devices")
    device_label = models.CharField(max_length=150)
    credential_id = models.TextField(unique=True)
    public_key = models.TextField()
    sign_count = models.BigIntegerField(default=0)
    aaguid = models.CharField(max_length=64, blank=True, default="")
    transports = models.JSONField(default=list, blank=True)
    device_status = models.CharField(
        max_length=24,
        choices=DeviceStatus.choices,
        default=DeviceStatus.PENDING,
        db_index=True,
    )
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_devices",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "trusted_devices"
        indexes = [
            models.Index(fields=["user", "device_status"]),
        ]


class BlockedIP(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ip_network = models.CharField(max_length=64, unique=True)
    reason = models.TextField(blank=True, default="")
    blocked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="blocked_ips",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "blocked_ips"


class LoginEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="login_events",
    )
    username_attempted = models.CharField(max_length=150, blank=True, default="")
    device = models.ForeignKey(
        TrustedDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="login_events",
    )
    source_ip = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    user_agent = models.TextField(blank=True, default="")
    risk_level = models.CharField(max_length=16, choices=RiskLevel.choices, default=RiskLevel.LOW)
    decision = models.CharField(max_length=32)
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "login_events"
        indexes = [
            models.Index(fields=["user", "created_at"]),
            models.Index(fields=["source_ip", "created_at"]),
        ]


class AuthSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="auth_sessions")
    device = models.ForeignKey(
        TrustedDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="auth_sessions",
    )
    session_token_hash = models.CharField(max_length=64, unique=True)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    idle_expires_at = models.DateTimeField(db_index=True)
    last_activity_at = models.DateTimeField(auto_now_add=True)
    last_reauthenticated_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = "auth_sessions"
        indexes = [
            models.Index(fields=["user", "revoked_at", "expires_at"]),
        ]

    @property
    def is_valid(self) -> bool:
        now = timezone.now()
        return (
            self.revoked_at is None
            and self.expires_at > now
            and self.idle_expires_at > now
            and self.user.account_status == AccountStatus.ACTIVE
            and (self.device is None or self.device.device_status == DeviceStatus.APPROVED)
        )


class PreAuthChallenge(models.Model):
    CHALLENGE_WEBAUTHN_LOGIN = "WEBAUTHN_LOGIN"
    CHALLENGE_WEBAUTHN_REGISTER = "WEBAUTHN_REGISTER"
    CHALLENGE_STEP_UP = "STEP_UP_RISK"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="preauth_challenges")
    challenge_type = models.CharField(max_length=32)
    token_hash = models.CharField(max_length=64, unique=True)
    challenge_b64 = models.TextField()
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    device_label = models.CharField(max_length=150, blank=True, default="")
    risk_level = models.CharField(max_length=16, choices=RiskLevel.choices, default=RiskLevel.LOW)
    requires_step_up = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "preauth_challenges"
        indexes = [
            models.Index(fields=["user", "challenge_type", "expires_at"]),
        ]

    @property
    def is_active(self) -> bool:
        return self.consumed_at is None and self.expires_at > timezone.now()


class SecurityAlert(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=64, db_index=True)
    severity = models.CharField(max_length=16, choices=RiskLevel.choices, default=RiskLevel.MEDIUM)
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="security_alerts",
    )
    device = models.ForeignKey(
        TrustedDevice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="security_alerts",
    )
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    description = models.TextField()
    status = models.CharField(max_length=16, choices=AlertStatus.choices, default=AlertStatus.OPEN, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_alerts",
    )

    class Meta:
        db_table = "security_alerts"
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["event_type", "created_at"]),
        ]
