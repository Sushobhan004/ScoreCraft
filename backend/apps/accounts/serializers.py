from rest_framework import serializers
from .models import LoginEvent, RoleName, SecurityAlert, TrustedDevice, User


class UserSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "account_status",
            "totp_enabled",
            "roles",
            "created_at",
            "updated_at",
            "last_login_at",
        ]

    def get_roles(self, obj: User) -> list[str]:
        return obj.get_roles()


class AdminCreateUserSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=RoleName.choices),
        min_length=1,
    )


class AdminUpdateUserSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False, allow_blank=True)
    roles = serializers.ListField(
        child=serializers.ChoiceField(choices=RoleName.choices),
        required=False,
        min_length=1,
    )


class TrustedDeviceSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = TrustedDevice
        fields = [
            "id",
            "user_id",
            "username",
            "device_label",
            "credential_id",
            "device_status",
            "approved_by_id",
            "approved_at",
            "created_at",
            "last_used_at",
            "revoked_at",
        ]


class LoginEventSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True, default=None)

    class Meta:
        model = LoginEvent
        fields = [
            "id",
            "user_id",
            "username",
            "username_attempted",
            "device_id",
            "source_ip",
            "user_agent",
            "risk_level",
            "decision",
            "failure_reason",
            "created_at",
        ]


class SecurityAlertSerializer(serializers.ModelSerializer):
    affected_username = serializers.CharField(source="user.username", read_only=True, default=None)

    class Meta:
        model = SecurityAlert
        fields = [
            "id",
            "event_type",
            "severity",
            "user_id",
            "affected_username",
            "device_id",
            "source_ip",
            "description",
            "status",
            "created_at",
            "resolved_at",
            "resolved_by_id",
        ]
