from celery import shared_task
from django.utils import timezone
from apps.common.notifications import send_admin_result_notification
from apps.documents.models import DocumentStatus
from apps.evaluations.scoring import evaluate_document, finalize_grading_run
from apps.exams.models import AnswerKeyStatus, AnswerKeyVersion, MarkingScheme
from apps.ocr.tasks import process_document_ocr_task
from apps.reports.services import generate_batch_excel_export, generate_exam_register_export
from .models import BatchStatus, BatchUpload, StudentSubmission, SubmissionStatus


@shared_task(bind=True)
def process_batch_sequential_task(
    self,
    batch_id: str,
    auto_finalize: bool = True,
    auto_accept_multiple_marks: bool = True,
) -> dict:
    """
    Sequentially process each student submission in a batch in a controlled queue.
    A single student's validation or OCR failure NEVER aborts the remaining batch.
    """
    batch = BatchUpload.objects.select_related("exam", "uploaded_by").get(id=batch_id)
    batch.status = BatchStatus.PROCESSING
    batch.save(update_fields=["status"])

    submissions = list(
        StudentSubmission.objects.select_related("uploaded_document", "exam", "exam_set", "student")
        .filter(batch=batch)
        .order_by("submitted_at", "id")
    )

    completed = 0
    pending_review = 0
    failed = len(batch.batch_errors or [])

    for sub in submissions:
        if sub.submission_status == SubmissionStatus.FAILED:
            failed += 1
            continue
        try:
            sub.submission_status = SubmissionStatus.PROCESSING
            sub.save(update_fields=["submission_status"])

            ocr_res = process_document_ocr_task.run(
                str(sub.uploaded_document_id),
                auto_accept_multiple_marks=auto_accept_multiple_marks,
            )
            sub.refresh_from_db()
            sub.uploaded_document.refresh_from_db()

            if ocr_res.get("status") == "FAILED" or sub.uploaded_document.status == DocumentStatus.FAILED:
                sub.submission_status = SubmissionStatus.FAILED
                sub.error_message = sub.uploaded_document.error_message or "Document OCR failed"
                sub.save(update_fields=["submission_status", "error_message"])
                failed += 1
                continue

            if not sub.identity_confirmed:
                sub.submission_status = SubmissionStatus.IDENTITY_CONFIRMATION_REQUIRED
                sub.save(update_fields=["submission_status"])
                pending_review += 1
                continue

            if sub.uploaded_document.status == DocumentStatus.MANUAL_REVIEW:
                sub.submission_status = SubmissionStatus.MANUAL_REVIEW
                sub.save(update_fields=["submission_status"])
                pending_review += 1
                continue

            if auto_finalize:
                has_key = AnswerKeyVersion.objects.filter(
                    exam_set=sub.exam_set, status=AnswerKeyStatus.PUBLISHED
                ).exists()
                has_scheme = MarkingScheme.objects.filter(exam=sub.exam, is_active=True).exists()
                if has_key and has_scheme:
                    run = evaluate_document(document=sub.uploaded_document, actor_user=batch.uploaded_by)
                    finalize_grading_run(grading_run=run, actor_user=batch.uploaded_by)
                    completed += 1
                    continue

            sub.submission_status = SubmissionStatus.READY_FOR_SCORING
            sub.save(update_fields=["submission_status"])
            completed += 1
        except Exception as exc:
            sub.submission_status = SubmissionStatus.FAILED
            sub.error_message = str(exc)[:300]
            sub.save(update_fields=["submission_status", "error_message"])
            failed += 1

    batch.completed_count = completed
    batch.pending_review_count = pending_review
    batch.failed_count = failed
    if failed > 0:
        batch.status = BatchStatus.COMPLETED_WITH_ERRORS
    elif pending_review > 0:
        batch.status = BatchStatus.PENDING_REVIEW
    else:
        batch.status = BatchStatus.COMPLETED
    batch.completed_at = timezone.now()
    batch.save(
        update_fields=[
            "completed_count",
            "pending_review_count",
            "failed_count",
            "status",
            "completed_at",
        ]
    )

    generate_batch_excel_export(batch)

    latest_export = batch.exam.result_exports.order_by("-export_version").first()
    if (latest_export is None or completed > 0) and completed > 0:
        latest_export = generate_exam_register_export(exam=batch.exam, generated_by=batch.uploaded_by)

    send_admin_result_notification(
        event_label="Batch Answer-Sheet Processing Complete",
        exam_name=batch.exam.name,
        evaluated_count=completed,
        pending_review_count=pending_review,
        failed_count=failed,
        export_version=latest_export.export_version if latest_export else None,
        export_id=str(latest_export.id) if latest_export else None,
        exam_id=str(batch.exam_id),
    )
    return {
        "batch_id": str(batch.id),
        "status": batch.status,
        "completed_count": completed,
        "pending_review_count": pending_review,
        "failed_count": failed,
    }
