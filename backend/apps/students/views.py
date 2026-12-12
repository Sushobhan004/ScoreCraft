import json
import re
from pathlib import Path
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import RoleName
from apps.accounts.permissions import IsActiveUser, IsReviewerOrSuperAdmin
from apps.common.audit import record_audit_log
from apps.common.exceptions import AppError
from apps.common.notifications import send_admin_result_notification
from apps.common.storage import storage_service
from apps.common.upload import (
    PdfUploadResult,
    delete_storage_key_quietly,
    stream_validate_and_store_pdf,
    validate_template_name,
)
from apps.documents.models import DocumentStatus, ProcessingJob, RecognizedAnswer, ReviewStatus, UploadedDocument
from apps.evaluations.models import GradingRun, GradingStatus
from apps.evaluations.scoring import evaluate_document, finalize_grading_run
from apps.exams.models import AnswerKeyStatus, AnswerKeyVersion, Exam, ExamSet, MarkingScheme
from apps.ocr.processor import split_merged_student_pdf
from apps.ocr.tasks import process_document_ocr_task
from apps.reports.services import build_batch_excel_payload, generate_exam_register_export
from .models import (
    BatchUpload,
    Student,
    StudentExamRegistration,
    StudentResultExport,
    StudentSubmission,
    SubmissionStatus,
)
from .tasks import process_batch_sequential_task


FORBIDDEN_SENSITIVE_FIELDS = {"aadhaar", "aadhaar_number", "password", "residential_address", "address"}


def _reject_sensitive_fields(payload: dict) -> None:
    found = [k for k in payload.keys() if k.lower() in FORBIDDEN_SENSITIVE_FIELDS]
    if found:
        raise AppError(
            "DISALLOWED_SENSITIVE_FIELD",
            f"Collection of sensitive fields ({', '.join(found)}) is prohibited.",
            400,
        )


def _upsert_student_and_registration(
    *,
    data: dict,
    exam: Exam,
    exam_set: ExamSet,
    actor_user,
    allow_blank_name: bool = False,
) -> tuple[Student, StudentExamRegistration]:
    _reject_sensitive_fields(data)
    student_id = data.get("student_id")
    if student_id:
        student = Student.objects.filter(id=student_id).first()
        if student is None:
            raise AppError("STUDENT_NOT_FOUND", "Student not found.", 404)
    else:
        full_name = (data.get("full_name") or "").strip()
        roll_number = (data.get("roll_number") or "").strip()
        institution = (data.get("institution") or "").strip()
        if not roll_number or (not full_name and not allow_blank_name):
            raise AppError("VALIDATION_ERROR", "full_name and roll_number are required.", 400)
        student, created = Student.objects.get_or_create(
            roll_number=roll_number,
            institution=institution,
            defaults={
                "full_name": full_name,
                "class_or_semester": (data.get("class_or_semester") or "").strip(),
                "email": (data.get("email") or "").strip(),
                "created_by": actor_user,
            },
        )
        if not created:
            dirty_fields: list[str] = []
            if full_name and student.full_name != full_name:
                student.full_name = full_name
                dirty_fields.append("full_name")
            elif allow_blank_name and not full_name and (
                student.full_name.startswith("Pending Confirm (")
                or bool(re.search(r"\(P\d+(?:-\d+)?\)$", student.full_name or ""))
            ):
                student.full_name = ""
                dirty_fields.append("full_name")
            if data.get("class_or_semester") and student.class_or_semester != data["class_or_semester"].strip():
                student.class_or_semester = data["class_or_semester"].strip()
                dirty_fields.append("class_or_semester")
            if data.get("email") and student.email != data["email"].strip():
                student.email = data["email"].strip()
                dirty_fields.append("email")
            if dirty_fields:
                student.save(update_fields=dirty_fields)

    reg_num = (data.get("registration_number") or student.roll_number).strip()
    reg = StudentExamRegistration.objects.filter(exam=exam, student=student).first()
    if reg is None:
        try:
            reg = StudentExamRegistration.objects.create(
                student=student,
                exam=exam,
                exam_set=exam_set,
                registration_number=reg_num,
            )
        except IntegrityError as exc:
            raise AppError("DUPLICATE_REGISTRATION", "Duplicate registration number for this examination.", 409) from exc
    elif reg.exam_set_id != exam_set.id:
        reg.exam_set = exam_set
        reg.save(update_fields=["exam_set"])
    return student, reg


def _serialize_student(s: Student) -> dict:
    return {
        "id": str(s.id),
        "full_name": s.full_name,
        "roll_number": s.roll_number,
        "institution": s.institution,
        "class_or_semester": s.class_or_semester,
        "email": s.email,
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
    }


def _serialize_submission(sub: StudentSubmission) -> dict:
    run = getattr(sub, "grading_run", None)
    return {
        "id": str(sub.id),
        "student_id": str(sub.student_id),
        "student_name": sub.student.full_name,
        "roll_number": sub.student.roll_number,
        "institution": sub.student.institution,
        "class_or_semester": sub.student.class_or_semester,
        "student_email": sub.student.email,
        "exam_id": str(sub.exam_id),
        "exam_name": sub.exam.name,
        "exam_date": sub.exam.exam_date.isoformat(),
        "exam_set_id": str(sub.exam_set_id),
        "set_code": sub.exam_set.set_code,
        "uploaded_document_id": str(sub.uploaded_document_id),
        "document_status": sub.uploaded_document.status,
        "batch_id": str(sub.batch_id) if sub.batch_id else None,
        "submission_status": sub.submission_status,
        "identity_confirmed": sub.identity_confirmed,
        "ocr_extracted_metadata": sub.ocr_extracted_metadata,
        "submitted_at": sub.submitted_at.isoformat(),
        "error_message": sub.error_message,
        "evaluation_id": str(run.id) if run else None,
        "evaluation_status": run.status if run else None,
        "total_marks": str(run.total_marks) if run else None,
        "maximum_marks": str(run.maximum_marks) if run else None,
    }


class StudentsListCreateView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request):
        search = (request.query_params.get("q") or "").strip()
        qs = Student.objects.all()
        if not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            qs = qs.filter(submissions__submitted_by=request.user).distinct()
        if search:
            qs = qs.filter(Q(full_name__icontains=search) | Q(roll_number__icontains=search) | Q(institution__icontains=search))
        return Response([_serialize_student(s) for s in qs.order_by("full_name")[:200]])

    def post(self, request):
        _reject_sensitive_fields(request.data)
        full_name = (request.data.get("full_name") or "").strip()
        roll_number = (request.data.get("roll_number") or "").strip()
        institution = (request.data.get("institution") or "").strip()
        if not full_name or not roll_number:
            raise AppError("VALIDATION_ERROR", "full_name and roll_number are required.", 400)

        student, created = Student.objects.get_or_create(
            roll_number=roll_number,
            institution=institution,
            defaults={
                "full_name": full_name,
                "class_or_semester": (request.data.get("class_or_semester") or "").strip(),
                "email": (request.data.get("email") or "").strip(),
                "created_by": request.user,
            },
        )
        if not created:
            student.full_name = full_name
            if "class_or_semester" in request.data:
                student.class_or_semester = (request.data.get("class_or_semester") or "").strip()
            if "email" in request.data:
                student.email = (request.data.get("email") or "").strip()
            student.save()

        record_audit_log(
            actor_user=request.user,
            action="STUDENT_CREATED" if created else "STUDENT_UPDATED",
            resource_type="Student",
            resource_id=str(student.id),
        )
        return Response(_serialize_student(student), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class StudentDetailView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, student_id):
        student = Student.objects.filter(id=student_id).first()
        if student is None:
            raise AppError("STUDENT_NOT_FOUND", "Student not found.", 404)
        is_priv = request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER)
        if not is_priv:
            owns = student.submissions.filter(submitted_by=request.user).exists() or student.created_by_id == request.user.id
            if not owns:
                raise AppError("PERMISSION_DENIED", "You are not authorized to access this student's records.", 403)

        data = _serialize_student(student)
        subs = student.submissions.select_related("exam", "exam_set", "uploaded_document", "grading_run")
        if not is_priv:
            subs = subs.filter(submitted_by=request.user)
        data["submissions"] = [_serialize_submission(s) for s in subs.order_by("-submitted_at")]
        return Response(data)


class SubmissionsListCreateView(APIView):
    permission_classes = [IsActiveUser]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request):
        qs = StudentSubmission.objects.select_related(
            "student", "exam", "exam_set", "uploaded_document", "grading_run"
        )
        if not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            qs = qs.filter(submitted_by=request.user)
        exam_id = request.query_params.get("exam_id")
        if exam_id:
            qs = qs.filter(exam_id=exam_id)
        return Response([_serialize_submission(s) for s in qs.order_by("-submitted_at")[:200]])

    def post(self, request):
        _reject_sensitive_fields(request.data)
        idempotency_key = (request.data.get("idempotency_key") or "").strip() or None
        if idempotency_key:
            existing = (
                StudentSubmission.objects.select_related(
                    "student", "exam", "exam_set", "uploaded_document", "grading_run"
                )
                .filter(idempotency_key=idempotency_key, submitted_by=request.user)
                .first()
            )
            if existing:
                return Response(_serialize_submission(existing), status=status.HTTP_200_OK)

        uploaded_file = request.FILES.get("file")
        if uploaded_file is None:
            raise AppError("FILE_REQUIRED", "An answer-sheet PDF file is required.", 400)

        exam_id = request.data.get("exam_id")
        exam_set_id = request.data.get("exam_set_id")
        set_code = (request.data.get("set_code") or "").strip().upper()
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        exam_set = (
            ExamSet.objects.filter(id=exam_set_id, exam=exam).first()
            if exam_set_id
            else ExamSet.objects.filter(exam=exam, set_code=set_code).first()
        )
        if exam_set is None:
            raise AppError("EXAM_SET_NOT_FOUND", "Paper set not found for the selected examination.", 404)

        identity_confirmed = str(request.data.get("identity_confirmed", "true")).lower() in ("true", "1", "yes")
        multi_as_wrong = str(request.data.get("multiple_marks_as_wrong", "true")).lower() in ("true", "1", "yes")
        doc_type = request.data.get("document_type") or "PRINTED_SHEET"
        template_name = validate_template_name(request.data.get("template_name"))

        upload_res = stream_validate_and_store_pdf(
            uploaded_file,
            storage_prefix=f"submissions/{exam.id}",
            user=request.user,
            source_ip=getattr(request, "client_ip", None),
            alert_description_prefix=f"Suspicious submission rejected for {request.user.username}",
        )

        try:
            with transaction.atomic():
                student, registration = _upsert_student_and_registration(
                    data=request.data, exam=exam, exam_set=exam_set, actor_user=request.user
                )
                if StudentSubmission.objects.filter(student=student, exam=exam).exclude(submission_status=SubmissionStatus.FAILED).exists():
                    raise AppError(
                        "DUPLICATE_SUBMISSION",
                        "An active or finalized submission already exists for this student in this examination.",
                        409,
                    )

                doc = UploadedDocument.objects.create(
                    owner_user=request.user,
                    exam=exam,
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
                submission = StudentSubmission.objects.create(
                    student=student,
                    exam_registration=registration,
                    uploaded_document=doc,
                    exam=exam,
                    exam_set=exam_set,
                    idempotency_key=idempotency_key,
                    identity_confirmed=identity_confirmed,
                    identity_confirmed_by=request.user if identity_confirmed else None,
                    identity_confirmed_at=timezone.now() if identity_confirmed else None,
                    submission_status=SubmissionStatus.UPLOADED,
                    submitted_by=request.user,
                )
                job = ProcessingJob.objects.create(
                    document=doc,
                    job_type="SHEET_OCR",
                    status="QUEUED",
                )
        except Exception:
            delete_storage_key_quietly(upload_res.storage_key)
            raise

        auto_finalize = str(request.data.get("auto_finalize", "true")).lower() in ("true", "1", "yes")
        process_document_ocr_task.delay(
            str(doc.id),
            job_id=str(job.id),
            auto_accept_multiple_marks=multi_as_wrong,
        )
        submission.refresh_from_db()
        doc.refresh_from_db()
        if auto_finalize and submission.identity_confirmed and doc.status == DocumentStatus.READY_FOR_SCORING:
            has_key = AnswerKeyVersion.objects.filter(exam_set=exam_set, status=AnswerKeyStatus.PUBLISHED).exists()
            has_scheme = MarkingScheme.objects.filter(exam=exam, is_active=True).exists()
            if has_key and has_scheme:
                run = evaluate_document(document=doc, actor_user=request.user)
                finalize_grading_run(grading_run=run, actor_user=request.user)
                submission.refresh_from_db()

        resp = _serialize_submission(submission)
        resp["processing_job_id"] = str(job.id)
        return Response(resp, status=status.HTTP_202_ACCEPTED)


class SubmissionConfirmIdentityView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request, submission_id):
        _reject_sensitive_fields(request.data)
        sub = (
            StudentSubmission.objects.select_related("student", "uploaded_document", "exam", "exam_set")
            .filter(id=submission_id)
            .first()
        )
        if sub is None:
            raise AppError("SUBMISSION_NOT_FOUND", "Submission not found.", 404)
        if sub.submitted_by_id != request.user.id and not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            raise AppError("PERMISSION_DENIED", "You are not authorized to confirm this submission.", 403)

        student = sub.student
        before = {"full_name": student.full_name, "roll_number": student.roll_number, "set_code": sub.exam_set.set_code}

        with transaction.atomic():
            if request.data.get("full_name"):
                student.full_name = request.data["full_name"].strip()
            if request.data.get("roll_number"):
                student.roll_number = request.data["roll_number"].strip()
            if "institution" in request.data:
                student.institution = (request.data.get("institution") or "").strip()
            if "class_or_semester" in request.data:
                student.class_or_semester = (request.data.get("class_or_semester") or "").strip()
            if "email" in request.data:
                student.email = (request.data.get("email") or "").strip()
            student.save()

            if request.data.get("exam_set_id"):
                new_set = ExamSet.objects.filter(id=request.data["exam_set_id"], exam=sub.exam).first()
                if new_set is None:
                    raise AppError("EXAM_SET_NOT_FOUND", "Selected paper set not found for this exam.", 404)
                sub.exam_set = new_set
                sub.uploaded_document.exam_set = new_set
                sub.uploaded_document.save(update_fields=["exam_set"])

            sub.identity_confirmed = True
            sub.identity_confirmed_by = request.user
            sub.identity_confirmed_at = timezone.now()

            if sub.uploaded_document.status == DocumentStatus.COMPLETED:
                sub.submission_status = SubmissionStatus.FINALIZED
            elif sub.uploaded_document.status == DocumentStatus.FAILED:
                sub.submission_status = SubmissionStatus.FAILED
            else:
                unresolved = RecognizedAnswer.objects.filter(
                    document=sub.uploaded_document,
                    review_status__in=[ReviewStatus.NEEDS_REVIEW, ReviewStatus.INVALID_QUESTION],
                ).exists()
                sub.submission_status = SubmissionStatus.MANUAL_REVIEW if unresolved else SubmissionStatus.READY_FOR_SCORING
            sub.save()

            record_audit_log(
                actor_user=request.user,
                action="STUDENT_IDENTITY_CONFIRMED",
                resource_type="StudentSubmission",
                resource_id=str(sub.id),
                before_state=before,
                after_state={"full_name": student.full_name, "roll_number": student.roll_number, "set_code": sub.exam_set.set_code},
            )
        return Response(_serialize_submission(sub))


class SubmissionBatchCreateView(APIView):
    permission_classes = [IsActiveUser]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        exam_id = request.data.get("exam_id")
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)

        default_set_id = request.data.get("exam_set_id")
        default_set = ExamSet.objects.filter(id=default_set_id, exam=exam).first() if default_set_id else None

        files = request.FILES.getlist("files")
        if not files:
            raise AppError("FILES_REQUIRED", "At least one PDF file is required in 'files'.", 400)

        manifest_raw = request.data.get("manifest", "[]")
        if isinstance(manifest_raw, str):
            try:
                manifest = json.loads(manifest_raw)
            except json.JSONDecodeError as exc:
                raise AppError("INVALID_MANIFEST", f"Invalid JSON manifest: {exc}", 400)
        else:
            manifest = manifest_raw

        doc_type = request.data.get("document_type") or "PRINTED_SHEET"
        template_name = validate_template_name(request.data.get("template_name"))
        auto_finalize = str(request.data.get("auto_finalize", "true")).lower() in ("true", "1", "yes")
        multi_as_wrong = str(request.data.get("multiple_marks_as_wrong", "true")).lower() in ("true", "1", "yes")
        replace_existing = str(request.data.get("replace_existing", "false")).lower() in ("true", "1", "yes")
        split_mode = (request.data.get("split_merged_pdf") or "off").strip().lower()
        if split_mode not in ("off", "auto", "per_page"):
            raise AppError("INVALID_SPLIT_MODE", "split_merged_pdf must be 'off', 'auto', or 'per_page'.", 400)

        batch_max_pages = int(getattr(settings, "BATCH_MAX_PDF_PAGES", 500))
        batch = BatchUpload.objects.create(
            uploaded_by=request.user,
            exam=exam,
            exam_set=default_set,
            status="QUEUED",
            total_count=len(files),
        )

        created_submissions = []
        batch_errors: list[dict] = []
        seq_counter = 0

        for idx, f in enumerate(files):
            meta = manifest[idx] if idx < len(manifest) and isinstance(manifest[idx], dict) else {}
            _reject_sensitive_fields(meta)
            item_set_id = meta.get("exam_set_id") or (str(default_set.id) if default_set else None)
            item_set_code = (meta.get("set_code") or "").strip().upper()
            exam_set = (
                ExamSet.objects.filter(id=item_set_id, exam=exam).first()
                if item_set_id
                else ExamSet.objects.filter(exam=exam, set_code=item_set_code or "A").first()
            )
            if exam_set is None:
                exam_set = ExamSet.objects.filter(exam=exam).first()

            item_template = validate_template_name(meta.get("template_name") or template_name)
            upload_res = stream_validate_and_store_pdf(
                f,
                storage_prefix=f"batches/{batch.id}",
                user=request.user,
                source_ip=getattr(request, "client_ip", None),
                alert_description_prefix=f"Batch file '{f.name}' rejected by security scan",
                max_pages=batch_max_pages,
                raise_on_error=False,
            )

            parts_to_create: list[tuple[PdfUploadResult, dict, str, ExamSet | None]] = []
            if upload_res.is_valid and split_mode in ("auto", "per_page"):
                raw_pdf_bytes = storage_service.read_bytes(upload_res.storage_key)
                split_entries = split_merged_student_pdf(raw_pdf_bytes, mode=split_mode)
                base_stem = Path(f.name or "sheet").stem[:40]
                if len(split_entries) > 1:
                    for p_idx, seg in enumerate(split_entries, start=1):
                        seq_counter += 1
                        seg_meta = dict(seg.get("meta") or {})
                        pg_list = seg.get("page_numbers") or [p_idx]
                        pg_tag = "-".join(str(p) for p in pg_list)
                        seg_filename = f"{base_stem}_p{pg_tag}.pdf"[:255]
                        seg_file = SimpleUploadedFile(seg_filename, seg["pdf_bytes"], content_type="application/pdf")
                        seg_res = stream_validate_and_store_pdf(
                            seg_file,
                            storage_prefix=f"batches/{batch.id}",
                            user=request.user,
                            source_ip=getattr(request, "client_ip", None),
                            alert_description_prefix=f"Batch split part '{seg_filename}' rejected by security scan",
                            max_pages=batch_max_pages,
                            raise_on_error=False,
                        )
                        seg_set = exam_set
                        seg_set_code = (seg_meta.get("set_code") or "").strip().upper()
                        if seg_set_code:
                            matched_set = ExamSet.objects.filter(exam=exam, set_code=seg_set_code).first()
                            if matched_set is not None:
                                seg_set = matched_set

                        manual_name = (meta.get("full_name") or "").strip()
                        manual_roll = (meta.get("roll_number") or "").strip()
                        ext_name = (seg_meta.get("full_name") or "").strip()
                        ext_roll = (seg_meta.get("roll_number") or "").strip()
                        has_printed_name = bool(ext_name or manual_name)
                        has_printed_roll = bool(ext_roll or manual_roll)

                        part_name = (ext_name or manual_name)[:120]
                        part_roll = (
                            ext_roll
                            or (f"{manual_roll}-P{p_idx}" if manual_roll else "")
                            or f"BATCH-{str(batch.id)[:6]}-P{seq_counter}"
                        )[:120]
                        enriched_meta = {
                            **seg_meta,
                            "page_numbers": pg_list,
                            "page_label": pg_tag,
                            "batch_seq": seq_counter,
                            "source_filename": (f.name or "")[:255],
                            "has_printed_name": has_printed_name,
                            "has_printed_roll": has_printed_roll,
                        }
                        seg_payload = {
                            "full_name": part_name,
                            "roll_number": part_roll,
                            "institution": (seg_meta.get("institution") or meta.get("institution", "")).strip()[:150],
                            "class_or_semester": (seg_meta.get("class_or_semester") or meta.get("class_or_semester", "")).strip()[:120],
                            "email": (seg_meta.get("email") or meta.get("email", "")).strip()[:120],
                            "identity_confirmed": bool(meta.get("identity_confirmed", True)),
                            "_initial_ocr_meta": enriched_meta,
                        }
                        parts_to_create.append((seg_res, seg_payload, seg_filename, seg_set))
                    delete_storage_key_quietly(upload_res.storage_key)
                else:
                    seq_counter += 1
                    seg_entry = split_entries[0] if split_entries else {}
                    seg_meta = dict(seg_entry.get("meta") or {})
                    pg_list = seg_entry.get("page_numbers") or list(range(1, max(1, upload_res.page_count) + 1))
                    pg_tag = f"{pg_list[0]}-{pg_list[-1]}" if len(pg_list) > 1 else str(pg_list[0])
                    seg_set = exam_set
                    seg_set_code = (seg_meta.get("set_code") or "").strip().upper()
                    if seg_set_code:
                        matched_set = ExamSet.objects.filter(exam=exam, set_code=seg_set_code).first()
                        if matched_set is not None:
                            seg_set = matched_set

                    manual_name = (meta.get("full_name") or "").strip()
                    manual_roll = (meta.get("roll_number") or "").strip()
                    ext_name = (seg_meta.get("full_name") or "").strip()
                    ext_roll = (seg_meta.get("roll_number") or "").strip()
                    has_printed_name = bool(ext_name or manual_name)
                    has_printed_roll = bool(ext_roll or manual_roll)

                    enriched_meta = {
                        **seg_meta,
                        "page_numbers": pg_list,
                        "page_label": pg_tag,
                        "batch_seq": seq_counter,
                        "source_filename": (f.name or "")[:255],
                        "has_printed_name": has_printed_name,
                        "has_printed_roll": has_printed_roll,
                    }
                    parts_to_create.append(
                        (
                            upload_res,
                            {
                                "full_name": (manual_name or ext_name)[:120],
                                "roll_number": (manual_roll or ext_roll or f"BATCH-{str(batch.id)[:6]}-{idx + 1}")[:120],
                                "institution": (meta.get("institution") or seg_meta.get("institution", "")).strip()[:150],
                                "class_or_semester": (meta.get("class_or_semester") or seg_meta.get("class_or_semester", "")).strip()[:120],
                                "email": (meta.get("email") or seg_meta.get("email", "")).strip()[:120],
                                "identity_confirmed": bool(meta.get("identity_confirmed", True)),
                                "_initial_ocr_meta": enriched_meta,
                            },
                            f.name[:255],
                            seg_set,
                        )
                    )
            else:
                seq_counter += 1
                manual_name = (meta.get("full_name") or "").strip()
                manual_roll = (meta.get("roll_number") or "").strip()
                pg_list = list(range(1, max(1, upload_res.page_count) + 1))
                pg_tag = f"{pg_list[0]}-{pg_list[-1]}" if len(pg_list) > 1 else str(pg_list[0])
                enriched_meta = {
                    "page_numbers": pg_list,
                    "page_label": pg_tag if upload_res.is_valid else "-",
                    "batch_seq": seq_counter,
                    "source_filename": (f.name or "")[:255],
                    "has_printed_name": bool(manual_name),
                    "has_printed_roll": bool(manual_roll),
                }
                parts_to_create.append(
                    (
                        upload_res,
                        {
                            "full_name": manual_name[:120],
                            "roll_number": (manual_roll or f"BATCH-{str(batch.id)[:6]}-{idx + 1}")[:120],
                            "institution": (meta.get("institution", "") or "").strip()[:150],
                            "class_or_semester": (meta.get("class_or_semester", "") or "").strip()[:120],
                            "email": (meta.get("email", "") or "").strip()[:120],
                            "identity_confirmed": bool(
                                meta.get("identity_confirmed", bool(manual_name and manual_roll) or split_mode != "off")
                            ),
                            "_initial_ocr_meta": enriched_meta,
                        },
                        f.name[:255],
                        exam_set,
                    )
                )

            for part_res, part_payload, part_filename, part_set in parts_to_create:
                identity_confirmed = bool(part_payload.pop("identity_confirmed", False))
                initial_ocr_meta = dict(part_payload.pop("_initial_ocr_meta", {}) or {})
                try:
                    with transaction.atomic():
                        assert part_set is not None
                        student, reg = _upsert_student_and_registration(
                            data=part_payload,
                            exam=exam,
                            exam_set=part_set,
                            actor_user=request.user,
                            allow_blank_name=True,
                        )
                        existing_subs = StudentSubmission.objects.select_related("uploaded_document").filter(
                            student=student, exam=exam
                        ).exclude(submission_status=SubmissionStatus.FAILED)
                        if existing_subs.exists():
                            if not replace_existing:
                                raise AppError("DUPLICATE_SUBMISSION", f"Duplicate submission for roll {student.roll_number}.")
                            for old_sub in list(existing_subs):
                                old_doc = old_sub.uploaded_document
                                old_key = old_doc.storage_key if old_doc else ""
                                old_page_keys = [p.image_storage_key for p in old_doc.pages.all()] if old_doc else []
                                old_sub.delete()
                                if old_doc:
                                    old_doc.delete()
                                if old_key:
                                    delete_storage_key_quietly(old_key)
                                for opk in old_page_keys:
                                    delete_storage_key_quietly(opk)
                            record_audit_log(
                                actor_user=request.user,
                                action="SUBMISSION_REPLACED_IN_BATCH",
                                resource_type="Exam",
                                resource_id=str(exam.id),
                                after_state={"roll_number": student.roll_number, "batch_id": str(batch.id)},
                            )

                        doc = UploadedDocument.objects.create(
                            owner_user=request.user,
                            exam=exam,
                            exam_set=part_set,
                            document_type=doc_type,
                            template_name=item_template,
                            storage_key=part_res.storage_key,
                            original_filename=part_filename,
                            sha256_hash=part_res.sha256_hash,
                            page_count=part_res.page_count,
                            file_size=part_res.file_size,
                            status=DocumentStatus.UPLOADED if part_res.is_valid else DocumentStatus.FAILED,
                            error_code=part_res.error_code,
                            error_message=part_res.error_message,
                        )
                        sub = StudentSubmission.objects.create(
                            student=student,
                            exam_registration=reg,
                            uploaded_document=doc,
                            batch=batch,
                            exam=exam,
                            exam_set=part_set,
                            ocr_extracted_metadata=initial_ocr_meta,
                            identity_confirmed=identity_confirmed,
                            identity_confirmed_by=request.user if identity_confirmed else None,
                            identity_confirmed_at=timezone.now() if identity_confirmed else None,
                            submission_status=SubmissionStatus.UPLOADED if part_res.is_valid else SubmissionStatus.FAILED,
                            submitted_by=request.user,
                            error_message=part_res.error_message,
                        )
                        created_submissions.append(sub)
                except AppError as item_err:
                    if part_res.is_valid:
                        delete_storage_key_quietly(part_res.storage_key)
                    err_rec = {
                        "filename": part_filename,
                        "full_name": part_payload.get("full_name", "") if initial_ocr_meta.get("has_printed_name", True) else "",
                        "roll_number": part_payload.get("roll_number", "") if initial_ocr_meta.get("has_printed_roll", True) else "",
                        "set_code": part_set.set_code if part_set else "",
                        "page_label": initial_ocr_meta.get("page_label", "-"),
                        "batch_seq": initial_ocr_meta.get("batch_seq", seq_counter),
                        "meta": initial_ocr_meta,
                        "submission_status": "FAILED",
                        "error_message": str(item_err.detail),
                    }
                    batch_errors.append(err_rec)
                    created_submissions.append(err_rec)
                except Exception:
                    if part_res.is_valid:
                        delete_storage_key_quietly(part_res.storage_key)
                    raise

        update_batch_fields = []
        if batch.total_count != len(created_submissions):
            batch.total_count = len(created_submissions)
            update_batch_fields.append("total_count")
        if batch_errors:
            batch.batch_errors = batch_errors
            update_batch_fields.append("batch_errors")
        if update_batch_fields:
            batch.save(update_fields=update_batch_fields)

        process_batch_sequential_task.delay(
            str(batch.id),
            auto_finalize=auto_finalize,
            auto_accept_multiple_marks=multi_as_wrong,
        )
        batch.refresh_from_db()
        return Response(_serialize_batch_payload(batch), status=status.HTTP_202_ACCEPTED)


class SubmissionStatusView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, submission_id):
        sub = (
            StudentSubmission.objects.select_related(
                "student", "exam", "exam_set", "uploaded_document", "grading_run"
            )
            .filter(id=submission_id)
            .first()
        )
        if sub is None:
            raise AppError("SUBMISSION_NOT_FOUND", "Submission not found.", 404)
        if sub.submitted_by_id != request.user.id and not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            raise AppError("PERMISSION_DENIED", "You are not authorized to view this submission.", 403)
        return Response(_serialize_submission(sub))


def _serialize_batch_payload(batch: BatchUpload) -> dict:
    subs = batch.submissions.select_related(
        "student", "exam", "exam_set", "uploaded_document", "grading_run"
    ).order_by("submitted_at", "id")
    headers, rows, _ = build_batch_excel_payload(batch)
    return {
        "batch_id": str(batch.id),
        "exam_id": str(batch.exam_id),
        "exam_name": batch.exam.name,
        "status": batch.status,
        "total_count": batch.total_count,
        "completed_count": batch.completed_count,
        "pending_review_count": batch.pending_review_count,
        "failed_count": batch.failed_count,
        "created_at": batch.created_at.isoformat(),
        "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
        "excel_filename": batch.excel_filename or f"batch_{str(batch.id)[:8]}_results.xlsx",
        "excel_download_url": f"/api/v1/admin/batches/{batch.id}/export/excel" if (subs.exists() or batch.batch_errors) else None,
        "excel_headers": headers,
        "excel_rows": rows,
        "batch_errors": batch.batch_errors or [],
        "submissions": [_serialize_submission(s) for s in subs],
    }


class AdminBatchStatusView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, batch_id):
        batch = BatchUpload.objects.select_related("exam", "uploaded_by").filter(id=batch_id).first()
        if batch is None:
            raise AppError("BATCH_NOT_FOUND", "Batch job not found.", 404)
        if batch.uploaded_by_id != request.user.id and not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            raise AppError("PERMISSION_DENIED", "You are not authorized to view this batch status.", 403)
        return Response(_serialize_batch_payload(batch))


class AdminBatchExcelExportView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, batch_id):
        batch = BatchUpload.objects.select_related("exam", "uploaded_by").filter(id=batch_id).first()
        if batch is None:
            raise AppError("BATCH_NOT_FOUND", "Batch job not found.", 404)
        if batch.uploaded_by_id != request.user.id and not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            raise AppError("PERMISSION_DENIED", "You are not authorized to download this batch Excel export.", 403)
        _, _, xlsx_bytes = build_batch_excel_payload(batch)
        fname = batch.excel_filename or f"batch_{str(batch.id)[:8]}_results.xlsx"
        resp = HttpResponse(
            xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="{fname}"'
        return resp


class AdminExamStudentResultsView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def get(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)

        qs = GradingRun.objects.select_related(
            "exam",
            "document",
            "document__exam_set",
            "document__owner_user",
            "student_submission",
            "student_submission__student",
        ).filter(exam=exam, status=GradingStatus.FINALIZED)

        name_filter = (request.query_params.get("name") or "").strip()
        roll_filter = (request.query_params.get("roll_number") or "").strip()
        date_filter = (request.query_params.get("date") or "").strip()
        set_filter = (request.query_params.get("set_code") or "").strip().upper()

        if name_filter:
            qs = qs.filter(student_submission__student__full_name__icontains=name_filter)
        if roll_filter:
            qs = qs.filter(student_submission__student__roll_number__icontains=roll_filter)
        if date_filter:
            qs = qs.filter(exam__exam_date=date_filter)
        if set_filter:
            qs = qs.filter(document__exam_set__set_code=set_filter)

        sort_map = {
            "serial_number": "serial_number",
            "name": "student_submission__student__full_name",
            "roll_number": "student_submission__student__roll_number",
            "total_marks": "total_marks",
            "evaluated_at": "finalized_at",
            "date": "exam__exam_date",
        }
        sort_by = sort_map.get(request.query_params.get("sort_by", "serial_number"), "serial_number")
        if request.query_params.get("sort_dir", "asc").lower() == "desc":
            sort_by = f"-{sort_by}"
        qs = qs.order_by(sort_by)

        results = []
        for run in qs:
            sub = run.student_submission
            st = sub.student if sub else None
            results.append(
                {
                    "serial_number": run.serial_number,
                    "evaluation_id": str(run.id),
                    "submission_id": str(sub.id) if sub else None,
                    "student_id": str(st.id) if st else None,
                    "student_name": st.full_name if st else run.document.owner_user.username,
                    "roll_number": st.roll_number if st else "N/A",
                    "institution": st.institution if st else "",
                    "examination": exam.name,
                    "exam_date": exam.exam_date.isoformat(),
                    "paper_set": run.document.exam_set.set_code if run.document.exam_set else "",
                    "total_questions": run.correct_count + run.incorrect_count + run.unanswered_count,
                    "correct_answers": run.correct_count,
                    "incorrect_answers": run.incorrect_count,
                    "unattempted": run.unanswered_count,
                    "total_marks": str(run.total_marks),
                    "maximum_marks": str(run.maximum_marks),
                    "accuracy": str(run.accuracy_percentage),
                    "evaluation_status": "Finalized",
                    "evaluated_at": (run.finalized_at or run.evaluated_at).isoformat(),
                    "revision_count": run.revisions.count(),
                }
            )

        latest_export = exam.result_exports.order_by("-export_version").first()
        return Response(
            {
                "exam_id": str(exam.id),
                "exam_name": exam.name,
                "exam_date": exam.exam_date.isoformat(),
                "record_count": len(results),
                "latest_export": {
                    "id": str(latest_export.id),
                    "export_version": latest_export.export_version,
                    "generated_at": latest_export.generated_at.isoformat(),
                }
                if latest_export
                else None,
                "results": results,
            }
        )


class AdminExamExportExcelView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def get(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        export = exam.result_exports.order_by("-export_version").first()
        if export is None or request.query_params.get("refresh") == "1":
            export = generate_exam_register_export(exam=exam, generated_by=request.user)

        xlsx_bytes = storage_service.read_bytes(export.storage_key)
        resp = HttpResponse(
            xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="exam_{exam.id}_register_v{export.export_version}.xlsx"'
        return resp


class AdminExamExportPdfView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def get(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        export = exam.result_exports.order_by("-export_version").first()
        if export is None or not export.pdf_storage_key or request.query_params.get("refresh") == "1":
            export = generate_exam_register_export(exam=exam, generated_by=request.user)

        pdf_bytes = storage_service.read_bytes(export.pdf_storage_key)
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="exam_{exam.id}_summary_v{export.export_version}.pdf"'
        return resp


class AdminExportDetailView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def get(self, request, export_id):
        export = StudentResultExport.objects.select_related("exam", "generated_by").filter(id=export_id).first()
        if export is None:
            raise AppError("EXPORT_NOT_FOUND", "Export record not found.", 404)

        fmt = request.query_params.get("format")
        token = request.query_params.get("token")
        if fmt in ("xlsx", "pdf"):
            if token and not storage_service.verify_download_token(token, "export", str(export.id), str(request.user.id)):
                raise AppError("INVALID_DOWNLOAD_TOKEN", "Short-lived download token is invalid or expired.", 403)
            if fmt == "xlsx":
                data = storage_service.read_bytes(export.storage_key)
                resp = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                resp["Content-Disposition"] = f'attachment; filename="register_v{export.export_version}.xlsx"'
                return resp
            data = storage_service.read_bytes(export.pdf_storage_key)
            resp = HttpResponse(data, content_type="application/pdf")
            resp["Content-Disposition"] = f'attachment; filename="summary_v{export.export_version}.pdf"'
            return resp

        dl_token = storage_service.generate_download_token("export", str(export.id), str(request.user.id))
        return Response(
            {
                "id": str(export.id),
                "exam_id": str(export.exam_id),
                "exam_name": export.exam.name,
                "export_version": export.export_version,
                "record_count": export.record_count,
                "checksum_sha256": export.checksum_sha256,
                "generated_at": export.generated_at.isoformat(),
                "generated_by": export.generated_by.username if export.generated_by else None,
                "notified_at": export.notified_at.isoformat() if export.notified_at else None,
                "excel_download_url": f"/api/v1/admin/exports/{export.id}?format=xlsx&token={dl_token}",
                "pdf_download_url": f"/api/v1/admin/exports/{export.id}?format=pdf&token={dl_token}",
            }
        )


class AdminExportNotifyView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def post(self, request, export_id):
        export = StudentResultExport.objects.select_related("exam").filter(id=export_id).first()
        if export is None:
            raise AppError("EXPORT_NOT_FOUND", "Export record not found.", 404)
        exam = export.exam
        evaluated_count = GradingRun.objects.filter(exam=exam, status=GradingStatus.FINALIZED).count()
        pending_count = StudentSubmission.objects.filter(
            exam=exam, submission_status__in=["MANUAL_REVIEW", "IDENTITY_CONFIRMATION_REQUIRED", "PROCESSING"]
        ).count()
        failed_count = StudentSubmission.objects.filter(exam=exam, submission_status="FAILED").count()
        send_admin_result_notification(
            event_label="Examination Result Register Available",
            exam_name=exam.name,
            evaluated_count=evaluated_count,
            pending_review_count=pending_count,
            failed_count=failed_count,
            export_version=export.export_version,
            export_id=str(export.id),
            exam_id=str(exam.id),
        )
        export.notified_at = timezone.now()
        export.save(update_fields=["notified_at"])
        record_audit_log(
            actor_user=request.user,
            action="ADMIN_EXPORT_NOTIFIED",
            resource_type="StudentResultExport",
            resource_id=str(export.id),
        )
        return Response({"notified": True, "export_id": str(export.id), "notified_at": export.notified_at.isoformat()})
