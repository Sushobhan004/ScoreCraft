import io
import cv2
import numpy as np
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import RoleName
from apps.accounts.permissions import IsActiveUser, assert_recent_reauth
from apps.common.audit import record_audit_log
from apps.common.exceptions import AppError
from apps.common.rate_limit import check_rate_limit
from apps.common.storage import storage_service
from apps.common.upload import delete_storage_key_quietly, stream_validate_and_store_pdf, validate_template_name
from apps.evaluations.models import GradingRun, GradingStatus
from apps.evaluations.scoring import revise_finalized_grading_run
from apps.exams.models import Exam, ExamSet
from apps.ocr.tasks import process_document_ocr_task
from apps.ocr.templates import list_template_choices
from .models import (
    DetectionStatus,
    DocumentPage,
    DocumentStatus,
    ProcessingJob,
    RecognizedAnswer,
    ReviewRecord,
    ReviewStatus,
    UploadedDocument,
)

ALLOWED_OPTION_CHOICES = {"A", "B", "C", "D", "E"}


def _parse_int_param(raw_val, *, name: str, default: int | None = None, min_value: int | None = None) -> int:
    if raw_val is None or str(raw_val).strip() == "":
        if default is None:
            raise AppError("VALIDATION_ERROR", f"'{name}' must be a valid integer.", 400)
        return default
    try:
        parsed = int(raw_val)
    except (TypeError, ValueError) as exc:
        raise AppError("VALIDATION_ERROR", f"'{name}' must be a valid integer.", 400) from exc
    if min_value is not None and parsed < min_value:
        raise AppError("VALIDATION_ERROR", f"'{name}' must be >= {min_value}.", 400)
    return parsed


def get_authorized_document(user, document_id) -> UploadedDocument:
    doc = (
        UploadedDocument.objects.select_related("owner_user", "exam", "exam_set")
        .filter(id=document_id, deleted_at__isnull=True)
        .first()
    )
    if doc is None:
        raise AppError("DOCUMENT_NOT_FOUND", "Document not found.", 404)
    if doc.owner_user_id != user.id and not user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
        raise AppError("PERMISSION_DENIED", "You do not have permission to access this document.", 403)
    return doc


def _serialize_document(doc: UploadedDocument) -> dict:
    sub = getattr(doc, "student_submission", None)
    return {
        "id": str(doc.id),
        "owner_user_id": str(doc.owner_user_id),
        "owner_username": doc.owner_user.username,
        "exam_id": str(doc.exam_id) if doc.exam_id else None,
        "exam_name": doc.exam.name if doc.exam else None,
        "exam_set_id": str(doc.exam_set_id) if doc.exam_set_id else None,
        "set_code": doc.exam_set.set_code if doc.exam_set else None,
        "document_type": doc.document_type,
        "template_name": doc.template_name,
        "original_filename": doc.original_filename,
        "sha256_hash": doc.sha256_hash,
        "page_count": doc.page_count,
        "file_size": doc.file_size,
        "status": doc.status,
        "error_code": doc.error_code,
        "error_message": doc.error_message,
        "uploaded_at": doc.uploaded_at.isoformat(),
        "processed_at": doc.processed_at.isoformat() if doc.processed_at else None,
        "student_submission_id": str(sub.id) if sub else None,
        "identity_confirmed": sub.identity_confirmed if sub else True,
    }


class DocumentTemplatesListView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request):
        return Response(list_template_choices())


class DocumentsListCreateView(APIView):
    permission_classes = [IsActiveUser]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        qs = UploadedDocument.objects.select_related("owner_user", "exam", "exam_set").filter(
            deleted_at__isnull=True
        )
        if not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            qs = qs.filter(owner_user=request.user)
        qs = qs.order_by("-uploaded_at")[:100]
        return Response([_serialize_document(d) for d in qs])

    def post(self, request):
        allowed, retry = check_rate_limit(f"upload:{request.user.id}", limit=30, window_seconds=300)
        if not allowed:
            raise AppError("RATE_LIMIT_EXCEEDED", f"Upload rate limit exceeded. Retry in {retry}s.", 429)

        uploaded_file = request.FILES.get("file")
        if uploaded_file is None:
            raise AppError("FILE_REQUIRED", "A PDF, JPG, or PNG file upload is required.", 400)

        exam_id = request.data.get("exam_id")
        exam_set_id = request.data.get("exam_set_id")
        doc_type = request.data.get("document_type") or "PRINTED_SHEET"
        template_name = validate_template_name(request.data.get("template_name"))

        exam = Exam.objects.filter(id=exam_id).first() if exam_id else None
        exam_set = ExamSet.objects.filter(id=exam_set_id).first() if exam_set_id else None
        if exam_id and exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        if exam_set_id and exam_set is None:
            raise AppError("EXAM_SET_NOT_FOUND", "Paper set not found.", 404)
        if exam and exam_set and exam_set.exam_id != exam.id:
            raise AppError("INVALID_EXAM_SET", "Paper set does not belong to the selected examination.", 400)

        upload_res = stream_validate_and_store_pdf(
            uploaded_file,
            storage_prefix=f"documents/{request.user.id}",
            user=request.user,
            source_ip=getattr(request, "client_ip", None),
            alert_description_prefix=f"Suspicious file upload rejected for {request.user.username}",
        )

        try:
            doc = UploadedDocument.objects.create(
                owner_user=request.user,
                exam=exam or (exam_set.exam if exam_set else None),
                exam_set=exam_set,
                document_type=doc_type,
                template_name=template_name,
                storage_key=upload_res.storage_key,
                original_filename=uploaded_file.name[:255],
                sha256_hash=upload_res.sha256_hash,
                page_count=upload_res.page_count,
                file_size=upload_res.file_size,
                status=DocumentStatus.UPLOADED,
            )
            record_audit_log(
                actor_user=request.user,
                action="DOCUMENT_UPLOADED",
                resource_type="UploadedDocument",
                resource_id=str(doc.id),
                after_state={"filename": doc.original_filename, "page_count": doc.page_count, "template_name": template_name},
            )
        except Exception:
            delete_storage_key_quietly(upload_res.storage_key)
            raise
        return Response(_serialize_document(doc), status=status.HTTP_201_CREATED)


class DocumentDetailView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, document_id):
        doc = get_authorized_document(request.user, document_id)
        data = _serialize_document(doc)
        data["jobs"] = [
            {
                "id": str(j.id),
                "job_type": j.job_type,
                "status": j.status,
                "selected_pages": j.selected_pages,
                "error_code": j.error_code,
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
            }
            for j in doc.processing_jobs.order_by("-created_at")
        ]
        return Response(data)

    def delete(self, request, document_id):
        doc = get_authorized_document(request.user, document_id)
        if GradingRun.objects.filter(document=doc, status=GradingStatus.FINALIZED).exists():
            if not request.user.has_role(RoleName.SUPER_ADMIN):
                raise AppError(
                    "FINALIZED_DOCUMENT_PROTECTED",
                    "Documents with finalized evaluations can only be purged by a Super Admin under retention policy.",
                    403,
                )
            assert_recent_reauth(request)

        storage_service.delete(doc.storage_key)
        for p in doc.pages.all():
            storage_service.delete(p.image_storage_key)
        doc.deleted_at = timezone.now()
        doc.save(update_fields=["deleted_at"])
        record_audit_log(
            actor_user=request.user,
            action="DOCUMENT_DELETED_RETENTION",
            resource_type="UploadedDocument",
            resource_id=str(doc.id),
        )
        return Response({"deleted": True, "document_id": str(doc.id)})


class DocumentProcessView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request, document_id):
        doc = get_authorized_document(request.user, document_id)
        selected_pages = request.data.get("selected_pages")
        if selected_pages is not None:
            if not isinstance(selected_pages, list) or not all(isinstance(p, int) and 1 <= p <= doc.page_count for p in selected_pages):
                raise AppError(
                    "INVALID_PAGE_SELECTION",
                    f"selected_pages must contain integers between 1 and {doc.page_count}.",
                    400,
                )

        multi_as_wrong = str(request.data.get("multiple_marks_as_wrong", "false")).lower() in ("true", "1", "yes")
        job = ProcessingJob.objects.create(
            document=doc,
            job_type="SHEET_OCR",
            status="QUEUED",
            selected_pages=selected_pages or [],
        )
        process_document_ocr_task.delay(
            str(doc.id),
            selected_pages=selected_pages,
            job_id=str(job.id),
            auto_accept_multiple_marks=multi_as_wrong,
        )
        return Response(
            {
                "document_id": str(doc.id),
                "processing_job_id": str(job.id),
                "status": "PROCESSING",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class DocumentPagesView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, document_id):
        doc = get_authorized_document(request.user, document_id)
        pages = doc.pages.order_by("page_number")
        return Response(
            [
                {
                    "id": str(p.id),
                    "page_number": p.page_number,
                    "orientation": p.orientation,
                    "skew_angle": p.skew_angle,
                    "width": p.width,
                    "height": p.height,
                    "processing_status": p.processing_status,
                    "image_url": f"/api/v1/documents/{doc.id}/pages/{p.page_number}/image",
                }
                for p in pages
            ]
        )


class DocumentPageImageView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, document_id, page_num):
        doc = get_authorized_document(request.user, document_id)
        page = DocumentPage.objects.filter(document=doc, page_number=page_num).first()
        if page is None:
            raise AppError("PAGE_NOT_FOUND", "Rendered page image not found.", 404)
        png_bytes = storage_service.read_bytes(page.image_storage_key)
        return HttpResponse(png_bytes, content_type="image/png")


class DocumentPageCropView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, document_id, page_num):
        doc = get_authorized_document(request.user, document_id)
        page = DocumentPage.objects.filter(document=doc, page_number=page_num).first()
        if page is None:
            raise AppError("PAGE_NOT_FOUND", "Rendered page image not found.", 404)

        png_bytes = storage_service.read_bytes(page.image_storage_key)
        arr = np.frombuffer(png_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise AppError("IMAGE_DECODE_FAILED", "Could not decode page image.", 500)

        h, w = img.shape[:2]
        q_num_raw = request.query_params.get("question_number")
        if q_num_raw is not None and str(q_num_raw).strip() != "":
            q_num = _parse_int_param(q_num_raw, name="question_number", min_value=1)
            ra = RecognizedAnswer.objects.filter(document=doc, question_number=q_num).first()
            bbox = ra.bounding_box if ra and isinstance(ra.bounding_box, dict) else {}
        else:
            bbox = {
                "x": _parse_int_param(request.query_params.get("x"), name="x", default=0, min_value=0),
                "y": _parse_int_param(request.query_params.get("y"), name="y", default=0, min_value=0),
                "w": _parse_int_param(request.query_params.get("w"), name="w", default=w, min_value=1),
                "h": _parse_int_param(request.query_params.get("h"), name="h", default=min(200, h), min_value=1),
            }

        raw_x = int(bbox.get("x", 0))
        raw_y = int(bbox.get("y", 0))
        raw_w = int(bbox.get("w", w))
        raw_h = int(bbox.get("h", min(200, h)))
        x1 = min(max(0, w - 1), max(0, raw_x - 24))
        y1 = min(max(0, h - 1), max(0, raw_y - 24))
        bw = max(80, raw_w + 48)
        bh = max(50, raw_h + 48)
        x2 = min(w, max(x1 + 1, x1 + bw))
        y2 = min(h, max(y1 + 1, y1 + bh))
        crop = img[y1:y2, x1:x2]
        ok, out_buf = cv2.imencode(".png", crop)
        if not ok:
            raise AppError("CROP_FAILED", "Failed to generate image crop.", 500)
        return HttpResponse(out_buf.tobytes(), content_type="image/png")


class DocumentAnswersView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, document_id):
        doc = get_authorized_document(request.user, document_id)
        answers = (
            RecognizedAnswer.objects.prefetch_related("review_records__reviewed_by")
            .filter(document=doc)
            .order_by("question_number")
        )
        return Response(
            [
                {
                    "id": str(ra.id),
                    "question_number": ra.question_number,
                    "extracted_options": ra.extracted_options,
                    "extracted_text": ra.extracted_text,
                    "confidence": ra.confidence,
                    "calibrated_confidence": ra.calibrated_confidence,
                    "recognition_method": ra.recognition_method,
                    "source_page": ra.source_page,
                    "bounding_box": ra.bounding_box,
                    "review_status": ra.review_status,
                    "detection_status": ra.detection_status,
                    "confidence_tier": ra.confidence_tier,
                    "review_required": ra.review_required,
                    "is_blank": ra.is_blank,
                    "anomaly_flags": ra.anomaly_flags,
                    "crop_url": f"/api/v1/documents/{doc.id}/pages/{ra.source_page}/crop?question_number={ra.question_number}",
                    "review_history": [
                        {
                            "id": str(rr.id),
                            "previous_answer": rr.previous_answer,
                            "corrected_answer": rr.corrected_answer,
                            "correction_reason": rr.correction_reason,
                            "reviewed_by": rr.reviewed_by.username if rr.reviewed_by else None,
                            "reviewed_at": rr.reviewed_at.isoformat(),
                        }
                        for rr in ra.review_records.order_by("-reviewed_at")
                    ],
                }
                for ra in answers
            ]
        )


class DocumentAnswerCorrectView(APIView):
    permission_classes = [IsActiveUser]

    def patch(self, request, document_id, q_num):
        doc = get_authorized_document(request.user, document_id)
        finalized_run = GradingRun.objects.filter(document=doc, status=GradingStatus.FINALIZED).first()
        if finalized_run is not None:
            if not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
                raise AppError("FINALIZED_LOCKED", "Only reviewers or administrators can amend finalized answers.", 403)
            assert_recent_reauth(request)

        correction_reason = (request.data.get("correction_reason") or "").strip()
        if not correction_reason:
            raise AppError("CORRECTION_REASON_REQUIRED", "correction_reason is required for audit trail.", 400)

        new_options = request.data.get("corrected_options")
        if new_options is None:
            new_options = request.data.get("extracted_options")
        if new_options is None or not isinstance(new_options, list):
            raise AppError("VALIDATION_ERROR", "corrected_options must be a list of option letters.", 400)

        if q_num < 1:
            raise AppError("VALIDATION_ERROR", "question_number must be a positive integer.", 400)

        normalized = sorted({str(x).strip().upper() for x in new_options if str(x).strip()})
        invalid_opts = [opt for opt in normalized if opt not in ALLOWED_OPTION_CHOICES]
        if invalid_opts:
            raise AppError(
                "VALIDATION_ERROR",
                f"Invalid option choices: {', '.join(invalid_opts)}. Allowed options: A-E.",
                400,
            )

        new_q_raw = request.data.get("new_question_number")
        new_q_number = _parse_int_param(new_q_raw, name="new_question_number", default=q_num, min_value=1)

        if len(normalized) == 0:
            det_status = DetectionStatus.BLANK
        elif len(normalized) == 1:
            det_status = normalized[0]
        else:
            det_status = DetectionStatus.MULTIPLE_MARKS

        if new_q_number != q_num and RecognizedAnswer.objects.filter(document=doc, question_number=new_q_number).exists():
            raise AppError(
                "QUESTION_NUMBER_CONFLICT",
                f"Question {new_q_number} already exists on this answer sheet.",
                409,
            )

        previous_score = str(finalized_run.total_marks) if finalized_run is not None else None

        ra = RecognizedAnswer.objects.filter(document=doc, question_number=q_num).first()
        if ra is None:
            previous_det_status = None
            ra = RecognizedAnswer.objects.create(
                document=doc,
                question_number=new_q_number,
                extracted_options=normalized,
                extracted_text=", ".join(normalized) if normalized else "[BLANK]",
                confidence=1.0,
                calibrated_confidence=1.0,
                recognition_method="MANUAL_ENTRY",
                source_page=1,
                bounding_box={},
                review_status=ReviewStatus.CORRECTED,
                detection_status=det_status,
                confidence_tier="HIGH",
                review_required=False,
                is_blank=(len(normalized) == 0),
            )
            previous_answer = []
        else:
            previous_answer = list(ra.extracted_options)
            previous_det_status = ra.detection_status
            if new_q_number != q_num:
                ra.question_number = new_q_number
            ra.extracted_options = normalized
            ra.extracted_text = ", ".join(normalized) if normalized else "[BLANK]"
            ra.is_blank = len(normalized) == 0
            ra.review_status = ReviewStatus.CONFIRMED if normalized == previous_answer else ReviewStatus.CORRECTED
            ra.detection_status = det_status
            ra.confidence_tier = "HIGH"
            ra.review_required = False
            ra.anomaly_flags = []
            ra.save()

        ReviewRecord.objects.create(
            recognized_answer=ra,
            previous_answer=previous_answer,
            corrected_answer=normalized,
            correction_reason=correction_reason,
            reviewed_by=request.user,
        )

        unresolved = RecognizedAnswer.objects.filter(
            document=doc,
            review_status__in=[ReviewStatus.NEEDS_REVIEW, ReviewStatus.INVALID_QUESTION],
        ).exists()

        updated_score = previous_score
        if finalized_run is not None:
            revised_run = revise_finalized_grading_run(
                grading_run=finalized_run,
                actor_user=request.user,
                correction_reason=correction_reason,
            )
            updated_score = str(revised_run.total_marks)
        else:
            doc.status = DocumentStatus.MANUAL_REVIEW if unresolved else DocumentStatus.READY_FOR_SCORING
            doc.save(update_fields=["status"])
            if hasattr(doc, "student_submission"):
                sub = doc.student_submission
                if not sub.identity_confirmed:
                    sub.submission_status = "IDENTITY_CONFIRMATION_REQUIRED"
                elif unresolved:
                    sub.submission_status = "MANUAL_REVIEW"
                else:
                    sub.submission_status = "READY_FOR_SCORING"
                sub.save(update_fields=["submission_status"])

        record_audit_log(
            actor_user=request.user,
            action="ANSWER_MANUALLY_REVIEWED",
            resource_type="RecognizedAnswer",
            resource_id=str(ra.id),
            before_state={
                "options": previous_answer,
                "detection_status": previous_det_status,
                "previous_score": previous_score,
            },
            after_state={
                "options": normalized,
                "detection_status": ra.detection_status,
                "updated_score": updated_score,
                "evaluator_action": ra.review_status,
                "reason": correction_reason,
            },
        )
        return Response(
            {
                "id": str(ra.id),
                "question_number": ra.question_number,
                "extracted_options": ra.extracted_options,
                "review_status": ra.review_status,
                "detection_status": ra.detection_status,
                "confidence_tier": ra.confidence_tier,
                "review_required": ra.review_required,
                "document_status": doc.status,
            }
        )
