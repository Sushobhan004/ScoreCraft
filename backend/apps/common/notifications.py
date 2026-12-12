import logging
from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def send_security_alert_email(alert) -> None:
    """
    Send sanitized security alert email without exposing secrets, passwords, codes, or session tokens.
    """
    affected = alert.user.username if alert.user else "N/A"
    subject = f"[SECURITY ALERT][{alert.severity}] {alert.event_type}"
    body = (
        f"Event ID: {alert.id}\n"
        f"Timestamp: {alert.created_at.isoformat()}\n"
        f"Affected User: {affected}\n"
        f"Risk Classification: {alert.severity}\n"
        f"Event Type: {alert.event_type}\n"
        f"Source IP: {alert.source_ip or 'Unknown'}\n"
        f"Action Taken: {alert.description}\n"
    )
    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=settings.ADMIN_NOTIFICATION_EMAILS,
            fail_silently=True,
        )
    except Exception:
        logger.warning("Failed to dispatch security alert email for alert %s", alert.id)


def send_admin_result_notification(
    *,
    event_label: str,
    exam_name: str,
    evaluated_count: int,
    pending_review_count: int,
    failed_count: int,
    export_version: int | None,
    export_id: str | None,
    exam_id: str,
) -> None:
    """
    Notify administrators with summary metrics and authenticated dashboard links.
    Never attaches confidential student records directly to email.
    """
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    excel_link = f"{base}/api/v1/admin/exams/{exam_id}/export/excel"
    pdf_link = f"{base}/api/v1/admin/exams/{exam_id}/export/pdf"
    export_link = f"{base}/api/v1/admin/exports/{export_id}" if export_id else excel_link
    subject = f"[MCQ Platform] {event_label}: {exam_name}"
    body = (
        f"Event: {event_label}\n"
        f"Examination: {exam_name}\n"
        f"Successfully Evaluated Students: {evaluated_count}\n"
        f"Pending Reviews: {pending_review_count}\n"
        f"Failed Submissions: {failed_count}\n"
        f"Latest Export Version: {export_version if export_version is not None else 'N/A'}\n\n"
        f"Authenticated Dashboard Links (login + authorization required):\n"
        f"- Excel Register: {excel_link}\n"
        f"- PDF Result Summary: {pdf_link}\n"
        f"- Export Record: {export_link}\n"
    )
    try:
        send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=settings.ADMIN_NOTIFICATION_EMAILS,
            fail_silently=True,
        )
    except Exception:
        logger.warning("Failed to send admin result notification for exam %s", exam_id)
