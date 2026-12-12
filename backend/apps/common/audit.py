from typing import Any
from django.apps import apps
from .middleware import get_current_client_ip, get_current_request_id


def record_audit_log(
    *,
    actor_user=None,
    action: str,
    resource_type: str,
    resource_id: str,
    before_state: Any = None,
    after_state: Any = None,
    source_ip: str | None = None,
    request_id: str | None = None,
):
    AuditLog = apps.get_model("evaluations", "AuditLog")
    return AuditLog.objects.create(
        actor_user=actor_user,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        before_state=before_state,
        after_state=after_state,
        source_ip=source_ip if source_ip is not None else get_current_client_ip(),
        request_id=request_id or get_current_request_id() or None,
    )
