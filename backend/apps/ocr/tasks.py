from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from apps.accounts.models import RiskLevel
from apps.accounts.services import create_security_alert
from apps.common.audit import record_audit_log
from apps.common.storage import storage_service
from apps.documents.models import (
    DocumentPage,
    DocumentStatus,
    ProcessingJob,
    RecognizedAnswer,
    ReviewStatus,
)
from apps.exams.models import (
    AnswerKeyQuestion,
    AnswerKeyStatus,
    AnswerKeyVersion,
    MarkingScheme,
    MultipleSelectionPolicy,
)
from .processor import process_pdf_pages
from .validator import ALLOWED_IMAGE_EXTENSIONS, PdfValidationError, validate_and_scan_pdf


@shared_task(bind=True, max_retries=2)
def process_answer_key_task(self, answer_key_version_id: str) -> dict:
    key_version = AnswerKeyVersion.objects.select_related(
        "exam_set", "exam_set__exam", "source_document"
    ).get(id=answer_key_version_id)
    doc = key_version.source_document
    if doc is None:
        return {"status": "NO_SOURCE_DOCUMENT"}

    job = ProcessingJob.objects.create(
        document=doc,
        job_type="ANSWER_KEY_PARSE",
        status="RUNNING",
        worker_version=settings.OCR_WORKER_VERSION,
        started_at=timezone.now(),
    )
    try:
        doc.status = DocumentStatus.SECURITY_SCAN
        doc.save(update_fields=["status"])
        pdf_bytes = storage_service.read_bytes(doc.storage_key)
        canonical_name = doc.storage_key if doc.original_filename.lower().endswith(ALLOWED_IMAGE_EXTENSIONS) else doc.original_filename
        val = validate_and_scan_pdf(
            canonical_name,
            pdf_bytes,
            max_pages=int(getattr(settings, "BATCH_MAX_PDF_PAGES", 500)) if doc.page_count > settings.MAX_PDF_PAGES else None,
        )
        doc.page_count = val.page_count
        doc.status = DocumentStatus.OCR_PROCESSING
        doc.save(update_fields=["page_count", "status"])

        pages, items, _ = process_pdf_pages(
            pdf_bytes=pdf_bytes,
            document_type="ANSWER_KEY",
            total_questions=key_version.exam_set.total_questions,
        )
        with transaction.atomic():
            for p in pages:
                img_key = storage_service.generate_key(f"pages/{doc.id}", "png")
                storage_service.write_bytes(img_key, p["png_bytes"])
                DocumentPage.objects.update_or_create(
                    document=doc,
                    page_number=p["page_number"],
                    defaults={
                        "image_storage_key": img_key,
                        "orientation": p["orientation"],
                        "skew_angle": p["skew_angle"],
                        "width": p["width"],
                        "height": p["height"],
                        "processing_status": "COMPLETED",
                    },
                )
            saved_count = 0
            for item in items:
                if item.question_number < 1 or item.question_number > key_version.exam_set.total_questions:
                    continue
                accepted = [item.extracted_options] if item.extracted_options else []
                AnswerKeyQuestion.objects.update_or_create(
                    answer_key_version=key_version,
                    question_number=item.question_number,
                    defaults={
                        "accepted_answer_sets": accepted,
                        "is_verified": False,
                    },
                )
                saved_count += 1

            if saved_count == 0:
                key_version.status = AnswerKeyStatus.DRAFT
                key_version.save(update_fields=["status"])
                doc.status = DocumentStatus.FAILED
                doc.error_code = "NO_QUESTIONS_PARSED"
                doc.error_message = (
                    f"No answer-key questions in Q1..Q{key_version.exam_set.total_questions} "
                    "could be parsed from the uploaded PDF."
                )
                doc.save(update_fields=["status", "error_code", "error_message"])
                job.status = "FAILED"
                job.error_code = "NO_QUESTIONS_PARSED"
                job.completed_at = timezone.now()
                job.save(update_fields=["status", "error_code", "completed_at"])
                return {"status": "FAILED", "error_code": "NO_QUESTIONS_PARSED", "extracted_count": 0}

            key_version.status = AnswerKeyStatus.PARSED
            key_version.save(update_fields=["status"])
            doc.status = DocumentStatus.COMPLETED
            doc.processed_at = timezone.now()
            doc.error_code = ""
            doc.error_message = ""
            doc.save(update_fields=["status", "processed_at", "error_code", "error_message"])
            job.status = "SUCCEEDED"
            job.completed_at = timezone.now()
            job.save(update_fields=["status", "completed_at"])
        return {"status": "PARSED", "extracted_count": saved_count}
    except PdfValidationError as exc:
        doc.status = DocumentStatus.FAILED
        doc.error_code = exc.code
        doc.error_message = exc.message
        doc.save(update_fields=["status", "error_code", "error_message"])
        job.status = "FAILED"
        job.error_code = exc.code
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "error_code", "completed_at"])
        if exc.is_security_threat:
            create_security_alert(
                event_type="SUSPICIOUS_DOCUMENT_UPLOAD",
                severity=RiskLevel.HIGH,
                description=f"Answer-key PDF rejected by security scan: {exc.message}",
                user=doc.owner_user,
            )
        return {"status": "FAILED", "error_code": exc.code}
    except Exception as exc:
        job.status = "FAILED"
        job.error_code = "WORKER_EXCEPTION"
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "error_code", "completed_at"])
        doc.status = DocumentStatus.FAILED
        doc.error_code = "WORKER_EXCEPTION"
        doc.error_message = str(exc)[:300]
        doc.save(update_fields=["status", "error_code", "error_message"])
        return {"status": "FAILED", "error_code": "WORKER_EXCEPTION"}


@shared_task(bind=True, max_retries=2)
def process_document_ocr_task(
    self,
    document_id: str,
    selected_pages: list[int] | None = None,
    job_id: str | None = None,
    auto_accept_multiple_marks: bool = False,
) -> dict:
    doc = (
        UploadedDocument.objects.select_related("exam", "exam_set", "owner_user")
        .filter(id=document_id)
        .first()
    )
    if doc is None:
        return {"status": "NOT_FOUND"}

    if job_id:
        job = ProcessingJob.objects.filter(id=job_id).first()
    else:
        job = None
    if job is None:
        job = ProcessingJob.objects.create(
            document=doc,
            job_type="SHEET_OCR",
            status="RUNNING",
            selected_pages=selected_pages or [],
            worker_version=settings.OCR_WORKER_VERSION,
            started_at=timezone.now(),
        )
    else:
        job.status = "RUNNING"
        job.started_at = timezone.now()
        job.save(update_fields=["status", "started_at"])

    try:
        doc.status = DocumentStatus.SECURITY_SCAN
        doc.save(update_fields=["status"])

        pdf_bytes = storage_service.read_bytes(doc.storage_key)
        canonical_name = doc.storage_key if doc.original_filename.lower().endswith(ALLOWED_IMAGE_EXTENSIONS) else doc.original_filename
        is_batch_doc = hasattr(doc, "student_submission") and doc.student_submission.batch_id is not None
        val = validate_and_scan_pdf(
            canonical_name,
            pdf_bytes,
            max_pages=int(getattr(settings, "BATCH_MAX_PDF_PAGES", 500)) if is_batch_doc else None,
        )
        doc.page_count = val.page_count
        doc.status = DocumentStatus.OCR_PROCESSING
        doc.save(update_fields=["page_count", "status"])

        total_q = doc.exam_set.total_questions if doc.exam_set else (doc.exam.total_questions if doc.exam else 20)
        pages, items, student_meta = process_pdf_pages(
            pdf_bytes=pdf_bytes,
            document_type=doc.document_type,
            total_questions=total_q,
            selected_pages=selected_pages,
            template_name=getattr(doc, "template_name", "AUTO"),
        )

        doc.status = DocumentStatus.ANSWER_EXTRACTION
        doc.save(update_fields=["status"])

        with transaction.atomic():
            for p in pages:
                img_key = storage_service.generate_key(f"pages/{doc.id}", "png")
                storage_service.write_bytes(img_key, p["png_bytes"])
                DocumentPage.objects.update_or_create(
                    document=doc,
                    page_number=p["page_number"],
                    defaults={
                        "image_storage_key": img_key,
                        "orientation": p["orientation"],
                        "skew_angle": p["skew_angle"],
                        "width": p["width"],
                        "height": p["height"],
                        "processing_status": "COMPLETED",
                    },
                )

            effective_auto_multi = bool(auto_accept_multiple_marks)
            if effective_auto_multi and doc.exam_id:
                active_scheme = (
                    MarkingScheme.objects.filter(exam_id=doc.exam_id, is_active=True)
                    .only("multiple_selection_policy")
                    .first()
                )
                if active_scheme is not None and active_scheme.multiple_selection_policy in (
                    MultipleSelectionPolicy.PARTIAL_CREDIT,
                    MultipleSelectionPolicy.ANY_CORRECT,
                ):
                    effective_auto_multi = False

            needs_review = False
            for item in items:
                is_auto_multi = effective_auto_multi and item.detection_status == "MULTIPLE_MARKS"
                row_review_status = ReviewStatus.AUTO_ACCEPTED if is_auto_multi else item.review_status
                row_review_required = False if is_auto_multi else item.review_required
                row_flags = (
                    sorted(set(list(item.anomaly_flags) + ["AUTO_PENALIZED_MULTIPLE_MARKS"]))
                    if is_auto_multi
                    else item.anomaly_flags
                )
                if row_review_status in ("NEEDS_REVIEW", "INVALID_QUESTION"):
                    needs_review = True
                RecognizedAnswer.objects.update_or_create(
                    document=doc,
                    question_number=item.question_number,
                    defaults={
                        "extracted_options": item.extracted_options,
                        "extracted_text": item.extracted_text,
                        "confidence": item.raw_confidence,
                        "calibrated_confidence": item.calibrated_confidence,
                        "recognition_method": item.recognition_method,
                        "source_page": item.source_page,
                        "bounding_box": item.bounding_box,
                        "review_status": row_review_status,
                        "detection_status": item.detection_status,
                        "confidence_tier": item.confidence_tier,
                        "review_required": row_review_required,
                        "is_blank": item.is_blank,
                        "anomaly_flags": row_flags,
                    },
                )

            doc.status = DocumentStatus.MANUAL_REVIEW if needs_review else DocumentStatus.READY_FOR_SCORING
            doc.processed_at = timezone.now()
            doc.error_code = ""
            doc.error_message = ""
            doc.save(update_fields=["status", "processed_at", "error_code", "error_message"])

            # Update linked student submission if present
            if hasattr(doc, "student_submission"):
                sub = doc.student_submission
                existing_meta = dict(sub.ocr_extracted_metadata or {})
                merged_meta = dict(existing_meta)
                for mk, mv in (student_meta or {}).items():
                    if mk == "extra_details" and isinstance(mv, dict):
                        prev_ex = dict(existing_meta.get("extra_details") or {})
                        merged_meta["extra_details"] = {**prev_ex, **mv}
                    elif mv:
                        merged_meta[mk] = mv
                sub.ocr_extracted_metadata = merged_meta

                student_obj = sub.student
                student_dirty: list[str] = []
                if not student_obj.full_name and merged_meta.get("full_name"):
                    student_obj.full_name = str(merged_meta["full_name"])[:255]
                    student_dirty.append("full_name")
                if not student_obj.class_or_semester and merged_meta.get("class_or_semester"):
                    student_obj.class_or_semester = str(merged_meta["class_or_semester"])[:128]
                    student_dirty.append("class_or_semester")
                if not student_obj.email and merged_meta.get("email"):
                    student_obj.email = str(merged_meta["email"])[:254]
                    student_dirty.append("email")
                if student_dirty:
                    student_obj.save(update_fields=student_dirty)

                sub.error_message = ""
                if not sub.identity_confirmed:
                    sub.submission_status = "IDENTITY_CONFIRMATION_REQUIRED"
                elif needs_review:
                    sub.submission_status = "MANUAL_REVIEW"
                else:
                    sub.submission_status = "READY_FOR_SCORING"
                sub.save(update_fields=["ocr_extracted_metadata", "submission_status", "error_message"])

            job.status = "SUCCEEDED"
            job.completed_at = timezone.now()
            job.save(update_fields=["status", "completed_at"])

        record_audit_log(
            actor_user=doc.owner_user,
            action="DOCUMENT_OCR_COMPLETED",
            resource_type="UploadedDocument",
            resource_id=str(doc.id),
            after_state={"status": doc.status, "recognized_count": len(items), "needs_review": needs_review},
        )
        return {"status": doc.status, "recognized_count": len(items), "needs_review": needs_review}

    except PdfValidationError as exc:
        doc.status = DocumentStatus.FAILED
        doc.error_code = exc.code
        doc.error_message = exc.message
        doc.save(update_fields=["status", "error_code", "error_message"])
        if hasattr(doc, "student_submission"):
            sub = doc.student_submission
            sub.submission_status = "FAILED"
            sub.error_message = exc.message
            sub.save(update_fields=["submission_status", "error_message"])
        job.status = "FAILED"
        job.error_code = exc.code
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "error_code", "completed_at"])
        if exc.is_security_threat:
            create_security_alert(
                event_type="SUSPICIOUS_DOCUMENT_UPLOAD",
                severity=RiskLevel.HIGH,
                description=f"Suspicious PDF upload rejected: {exc.message}",
                user=doc.owner_user,
            )
        return {"status": "FAILED", "error_code": exc.code}
    except Exception as exc:
        doc.status = DocumentStatus.FAILED
        doc.error_code = "OCR_PROCESSING_ERROR"
        doc.error_message = str(exc)[:300]
        doc.save(update_fields=["status", "error_code", "error_message"])
        if hasattr(doc, "student_submission"):
            sub = doc.student_submission
            sub.submission_status = "FAILED"
            sub.error_message = str(exc)[:300]
            sub.save(update_fields=["submission_status", "error_message"])
        job.status = "FAILED"
        job.error_code = "OCR_PROCESSING_ERROR"
        job.completed_at = timezone.now()
        job.save(update_fields=["status", "error_code", "completed_at"])
        return {"status": "FAILED", "error_code": "OCR_PROCESSING_ERROR"}


from apps.documents.models import UploadedDocument  # noqa: E402
