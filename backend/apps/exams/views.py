from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import RoleName
from apps.accounts.permissions import IsActiveUser, IsReviewerOrSuperAdmin, assert_recent_reauth
from apps.common.audit import record_audit_log
from apps.common.exceptions import AppError
from apps.common.storage import storage_service
from apps.common.upload import (
    PdfUploadResult,
    delete_storage_key_quietly,
    stream_validate_and_store_pdf,
    validate_template_name,
)
from apps.documents.models import DocumentPage, DocumentStatus, DocumentType, UploadedDocument
from apps.evaluations.models import GradingRun, GradingStatus
from apps.ocr.processor import split_merged_answer_key_pdf
from apps.ocr.tasks import process_answer_key_task
from apps.students.models import (
    BatchUpload,
    StudentExamRegistration,
    StudentResultExport,
    StudentSubmission,
)
from .models import (
    AnswerKeyQuestion,
    AnswerKeyStatus,
    AnswerKeyVersion,
    Exam,
    ExamSet,
    MarkingScheme,
    QuestionMarkingOverride,
)


class ExamSerializer(serializers.ModelSerializer):
    sets = serializers.SerializerMethodField()
    active_marking_scheme = serializers.SerializerMethodField()

    class Meta:
        model = Exam
        fields = [
            "id",
            "name",
            "description",
            "exam_date",
            "organization",
            "subject",
            "duration_minutes",
            "total_questions",
            "status",
            "sets",
            "active_marking_scheme",
            "created_at",
            "updated_at",
        ]

    def get_sets(self, obj: Exam):
        return [
            {
                "id": str(s.id),
                "set_code": s.set_code,
                "total_questions": s.total_questions,
                "question_order_mapping": s.question_order_mapping,
            }
            for s in obj.sets.order_by("set_code")
        ]

    def get_active_marking_scheme(self, obj: Exam):
        ms = obj.marking_schemes.filter(is_active=True).order_by("-version").first()
        if not ms:
            return None
        return {
            "id": str(ms.id),
            "scheme_name": ms.scheme_name,
            "correct_marks": str(ms.correct_marks),
            "incorrect_marks": str(ms.incorrect_marks),
            "unanswered_marks": str(ms.unanswered_marks),
            "multiple_selection_policy": ms.multiple_selection_policy,
            "rounding_policy": ms.rounding_policy,
            "section_rules": ms.section_rules,
            "version": ms.version,
        }


class AdminCreateExamView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def post(self, request):
        name = (request.data.get("name") or "").strip()
        exam_date = request.data.get("exam_date")
        if not name or not exam_date:
            raise AppError("VALIDATION_ERROR", "name and exam_date are required.", 400)

        with transaction.atomic():
            exam = Exam.objects.create(
                name=name,
                description=request.data.get("description", ""),
                exam_date=exam_date,
                organization=request.data.get("organization", ""),
                subject=request.data.get("subject", ""),
                duration_minutes=request.data.get("duration_minutes") or None,
                total_questions=int(request.data.get("total_questions") or 100),
                status=request.data.get("status") or "ACTIVE",
                created_by=request.user,
            )
            set_codes = request.data.get("available_sets") or ["A", "B", "C", "D"]
            for sc in set_codes:
                ExamSet.objects.create(
                    exam=exam,
                    set_code=str(sc).strip().upper(),
                    total_questions=exam.total_questions,
                )

            mc = request.data.get("marking_config") or {}
            ms = MarkingScheme.objects.create(
                exam=exam,
                scheme_name=mc.get("scheme_name", "Default Marking Scheme"),
                correct_marks=mc.get("correct_marks", "4.000"),
                incorrect_marks=mc.get("incorrect_marks", "-1.000"),
                unanswered_marks=mc.get("unanswered_marks", "0.000"),
                multiple_selection_policy=mc.get("multiple_selection_policy", "INCORRECT"),
                rounding_policy=mc.get("rounding_policy", "NONE"),
                section_rules=mc.get("section_rules", {}),
                version=1,
                is_active=True,
                created_by=request.user,
            )
            for ov in mc.get("overrides", []):
                QuestionMarkingOverride.objects.create(
                    marking_scheme=ms,
                    question_number=int(ov["question_number"]),
                    correct_marks=ov["correct_marks"],
                    incorrect_marks=ov["incorrect_marks"],
                    unanswered_marks=ov["unanswered_marks"],
                    override_reason=ov.get("override_reason", ""),
                )

            record_audit_log(
                actor_user=request.user,
                action="EXAM_CREATED",
                resource_type="Exam",
                resource_id=str(exam.id),
                after_state={"name": exam.name, "sets": set_codes},
            )
        return Response(ExamSerializer(exam).data, status=status.HTTP_201_CREATED)


class ExamsListView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request):
        qs = Exam.objects.prefetch_related("sets", "marking_schemes").order_by("-exam_date", "-created_at")
        if not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            qs = qs.filter(status="ACTIVE")
        return Response(ExamSerializer(qs, many=True).data)


class ExamDetailView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, exam_id):
        exam = Exam.objects.prefetch_related("sets", "marking_schemes").filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        return Response(ExamSerializer(exam).data)


class AdminEditExamView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def patch(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        for field in ("name", "description", "exam_date", "organization", "subject", "duration_minutes", "total_questions", "status"):
            if field in request.data:
                setattr(exam, field, request.data[field])
        exam.save()
        record_audit_log(
            actor_user=request.user,
            action="EXAM_UPDATED",
            resource_type="Exam",
            resource_id=str(exam.id),
        )
        return Response(ExamSerializer(exam).data)

    def delete(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)

        has_finalized = (
            GradingRun.objects.filter(exam=exam, status=GradingStatus.FINALIZED).exists()
            or StudentSubmission.objects.filter(exam=exam, submission_status="FINALIZED").exists()
        )
        if has_finalized:
            if not request.user.has_role(RoleName.SUPER_ADMIN):
                raise AppError(
                    "FINALIZED_EXAM_PROTECTED",
                    "Examinations with finalized results can only be deleted by a Super Admin.",
                    403,
                )
            assert_recent_reauth(request)

        with transaction.atomic():
            docs_qs = UploadedDocument.objects.filter(
                Q(exam=exam)
                | Q(exam_set__exam=exam)
                | Q(answer_key_versions__exam_set__exam=exam)
                | Q(student_submission__exam=exam)
                | Q(student_submission__exam_set__exam=exam)
            ).distinct()
            doc_ids = list(docs_qs.values_list("id", flat=True))

            raw_keys: list[str] = []
            raw_keys.extend(docs_qs.exclude(storage_key="").values_list("storage_key", flat=True))
            raw_keys.extend(
                DocumentPage.objects.filter(document_id__in=doc_ids)
                .exclude(image_storage_key="")
                .values_list("image_storage_key", flat=True)
            )
            raw_keys.extend(
                BatchUpload.objects.filter(Q(exam=exam) | Q(exam_set__exam=exam))
                .exclude(excel_storage_key="")
                .values_list("excel_storage_key", flat=True)
            )
            exports_qs = StudentResultExport.objects.filter(exam=exam)
            raw_keys.extend(exports_qs.exclude(storage_key="").values_list("storage_key", flat=True))
            raw_keys.extend(exports_qs.exclude(pdf_storage_key="").values_list("pdf_storage_key", flat=True))
            storage_keys = list(dict.fromkeys(k for k in raw_keys if k))

            before_state = {
                "exam_id": str(exam.id),
                "name": exam.name,
                "exam_date": str(exam.exam_date),
                "submission_count": StudentSubmission.objects.filter(exam=exam).count(),
                "batch_count": BatchUpload.objects.filter(exam=exam).count(),
                "answer_key_count": AnswerKeyVersion.objects.filter(exam_set__exam=exam).count(),
            }

            # Remove models with PROTECT foreign keys to ExamSet/AnswerKeyVersion/MarkingScheme first.
            GradingRun.objects.filter(Q(exam=exam) | Q(document_id__in=doc_ids)).delete()
            StudentSubmission.objects.filter(Q(exam=exam) | Q(exam_set__exam=exam)).delete()
            BatchUpload.objects.filter(Q(exam=exam) | Q(exam_set__exam=exam)).delete()
            StudentExamRegistration.objects.filter(Q(exam=exam) | Q(exam_set__exam=exam)).delete()
            exports_qs.delete()
            UploadedDocument.objects.filter(id__in=doc_ids).delete()
            AnswerKeyVersion.objects.filter(exam_set__exam=exam).delete()
            MarkingScheme.objects.filter(exam=exam).delete()
            ExamSet.objects.filter(exam=exam).delete()
            exam_id_str = str(exam.id)
            exam_name = exam.name
            exam.delete()

            record_audit_log(
                actor_user=request.user,
                action="EXAM_DELETED",
                resource_type="Exam",
                resource_id=exam_id_str,
                before_state=before_state,
            )

        for key in storage_keys:
            delete_storage_key_quietly(key)

        return Response({"deleted": True, "exam_id": exam_id_str, "name": exam_name})


class AdminCreateMarkingSchemeView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def post(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        with transaction.atomic():
            max_ver = exam.marking_schemes.aggregate(m=Max("version")).get("m") or 0
            exam.marking_schemes.filter(is_active=True).update(is_active=False)
            ms = MarkingScheme.objects.create(
                exam=exam,
                scheme_name=request.data.get("scheme_name", f"Scheme v{max_ver + 1}"),
                correct_marks=request.data.get("correct_marks", "4.000"),
                incorrect_marks=request.data.get("incorrect_marks", "-1.000"),
                unanswered_marks=request.data.get("unanswered_marks", "0.000"),
                multiple_selection_policy=request.data.get("multiple_selection_policy", "INCORRECT"),
                rounding_policy=request.data.get("rounding_policy", "NONE"),
                section_rules=request.data.get("section_rules", {}),
                version=max_ver + 1,
                is_active=True,
                created_by=request.user,
            )
            for ov in request.data.get("overrides", []):
                QuestionMarkingOverride.objects.create(
                    marking_scheme=ms,
                    question_number=int(ov["question_number"]),
                    correct_marks=ov["correct_marks"],
                    incorrect_marks=ov["incorrect_marks"],
                    unanswered_marks=ov["unanswered_marks"],
                    override_reason=ov.get("override_reason", ""),
                )
        return Response({"id": str(ms.id), "version": ms.version}, status=status.HTTP_201_CREATED)


class ExamSetsView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [IsReviewerOrSuperAdmin()]
        return [IsActiveUser()]

    def get(self, request, exam_id):
        sets = ExamSet.objects.filter(exam_id=exam_id).order_by("set_code")
        return Response(
            [
                {
                    "id": str(s.id),
                    "exam_id": str(s.exam_id),
                    "set_code": s.set_code,
                    "total_questions": s.total_questions,
                    "question_order_mapping": s.question_order_mapping,
                }
                for s in sets
            ]
        )

    def post(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)
        set_code = (request.data.get("set_code") or "").strip().upper()
        if not set_code:
            raise AppError("VALIDATION_ERROR", "set_code is required.", 400)
        if ExamSet.objects.filter(exam=exam, set_code=set_code).exists():
            raise AppError("DUPLICATE_SET", f"Set {set_code} already exists for this exam.", 409)
        exam_set = ExamSet.objects.create(
            exam=exam,
            set_code=set_code,
            total_questions=int(request.data.get("total_questions") or exam.total_questions),
            question_order_mapping=request.data.get("question_order_mapping") or {},
        )
        return Response(
            {
                "id": str(exam_set.id),
                "exam_id": str(exam.id),
                "set_code": exam_set.set_code,
                "total_questions": exam_set.total_questions,
                "question_order_mapping": exam_set.question_order_mapping,
            },
            status=status.HTTP_201_CREATED,
        )


def _serialize_answer_key(kv: AnswerKeyVersion) -> dict:
    return {
        "id": str(kv.id),
        "exam_id": str(kv.exam_set.exam_id),
        "exam_set_id": str(kv.exam_set_id),
        "set_code": kv.exam_set.set_code,
        "version_number": kv.version_number,
        "status": kv.status,
        "source_document_id": str(kv.source_document_id) if kv.source_document_id else None,
        "approved_by": kv.approved_by.username if kv.approved_by else None,
        "published_at": kv.published_at.isoformat() if kv.published_at else None,
        "created_at": kv.created_at.isoformat(),
        "questions": [
            {
                "question_number": q.question_number,
                "accepted_answer_sets": q.accepted_answer_sets,
                "section_id": q.section_id,
                "is_dropped": q.is_dropped,
                "dropped_policy": q.dropped_policy,
                "is_bonus": q.is_bonus,
                "bonus_marks": str(q.bonus_marks),
                "is_verified": q.is_verified,
            }
            for q in kv.questions.order_by("question_number")
        ],
    }


class AdminAnswerKeysUploadCreateView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, exam_id):
        versions = (
            AnswerKeyVersion.objects.select_related("exam_set", "approved_by")
            .prefetch_related("questions")
            .filter(exam_set__exam_id=exam_id)
            .order_by("exam_set__set_code", "-version_number")
        )
        return Response([_serialize_answer_key(kv) for kv in versions])

    def post(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)

        exam_set_id = request.data.get("exam_set_id")
        set_code = (request.data.get("set_code") or "").strip().upper()
        exam_set = (
            ExamSet.objects.filter(exam=exam, id=exam_set_id).first()
            if exam_set_id
            else ExamSet.objects.filter(exam=exam, set_code=set_code or "A").first()
        )
        if exam_set is None:
            raise AppError("EXAM_SET_NOT_FOUND", "Paper set not found for this exam.", 404)

        uploaded_file = request.FILES.get("file")
        template_name = validate_template_name(request.data.get("template_name"))
        doc = None
        upload_res = None
        if uploaded_file is not None:
            upload_res = stream_validate_and_store_pdf(
                uploaded_file,
                storage_prefix=f"answer_keys/{exam.id}",
                user=request.user,
                source_ip=getattr(request, "client_ip", None),
                alert_description_prefix="Suspicious answer-key PDF rejected",
            )

        try:
            with transaction.atomic():
                if upload_res is not None:
                    doc = UploadedDocument.objects.create(
                        owner_user=request.user,
                        exam=exam,
                        exam_set=exam_set,
                        document_type=DocumentType.ANSWER_KEY,
                        template_name=template_name,
                        storage_key=upload_res.storage_key,
                        original_filename=uploaded_file.name[:255],
                        sha256_hash=upload_res.sha256_hash,
                        page_count=upload_res.page_count,
                        file_size=upload_res.file_size,
                        status=DocumentStatus.UPLOADED,
                    )
                ExamSet.objects.select_for_update().get(id=exam_set.id)
                max_ver = (
                    AnswerKeyVersion.objects.filter(exam_set=exam_set)
                    .aggregate(m=Max("version_number"))
                    .get("m")
                    or 0
                )
                kv = AnswerKeyVersion.objects.create(
                    exam_set=exam_set,
                    version_number=max_ver + 1,
                    source_document=doc,
                    status=AnswerKeyStatus.DRAFT,
                    created_by=request.user,
                )
                questions_json = request.data.get("questions")
                if isinstance(questions_json, list):
                    for item in questions_json:
                        AnswerKeyQuestion.objects.create(
                            answer_key_version=kv,
                            question_number=int(item["question_number"]),
                            accepted_answer_sets=[
                                list(s) if isinstance(s, list) else [str(s)]
                                for s in item.get("accepted_answers", [])
                            ]
                            if "accepted_answers" in item and all(isinstance(x, str) for x in item.get("accepted_answers", []))
                            else item.get("accepted_answer_sets", []),
                            section_id=item.get("section_id", ""),
                            is_dropped=bool(item.get("is_dropped", False)),
                            dropped_policy=item.get("dropped_policy", "EXCLUDE"),
                            is_bonus=bool(item.get("is_bonus", False)),
                            bonus_marks=item.get("bonus_marks", "0.000"),
                            is_verified=bool(item.get("is_verified", False)),
                        )
                    if questions_json:
                        kv.status = AnswerKeyStatus.PARSED
                        kv.save(update_fields=["status"])

                record_audit_log(
                    actor_user=request.user,
                    action="ANSWER_KEY_VERSION_CREATED",
                    resource_type="AnswerKeyVersion",
                    resource_id=str(kv.id),
                    after_state={"version_number": kv.version_number, "set_code": exam_set.set_code},
                )
        except Exception:
            if upload_res is not None:
                delete_storage_key_quietly(upload_res.storage_key)
            raise

        return Response(_serialize_answer_key(kv), status=status.HTTP_201_CREATED)


class AdminAnswerKeyBatchUploadView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, exam_id):
        exam = Exam.objects.filter(id=exam_id).first()
        if exam is None:
            raise AppError("EXAM_NOT_FOUND", "Examination not found.", 404)

        files = request.FILES.getlist("files")
        if not files and request.FILES.get("file") is not None:
            files = [request.FILES["file"]]
        if not files:
            raise AppError("FILES_REQUIRED", "At least one answer-key PDF or image file is required in 'files'.", 400)

        exam_set_id = request.data.get("exam_set_id")
        set_code_arg = (request.data.get("set_code") or "").strip().upper()
        fallback_set = (
            ExamSet.objects.filter(exam=exam, id=exam_set_id).first()
            if exam_set_id
            else ExamSet.objects.filter(exam=exam, set_code=set_code_arg or "A").first()
        )
        if fallback_set is None:
            fallback_set = ExamSet.objects.filter(exam=exam).first()
        if fallback_set is None:
            raise AppError("EXAM_SET_NOT_FOUND", "Paper set not found for this exam.", 404)

        auto_detect_set = str(request.data.get("auto_detect_set", "true")).lower() in ("true", "1", "yes")
        auto_split_merged = str(request.data.get("auto_split_merged", "true")).lower() in ("true", "1", "yes")
        auto_parse = str(request.data.get("auto_parse", "true")).lower() in ("true", "1", "yes")
        template_name = validate_template_name(request.data.get("template_name"))
        sets_by_code = {s.set_code.upper(): s for s in ExamSet.objects.filter(exam=exam)}

        created_versions: list[AnswerKeyVersion] = []
        errors: list[dict] = []

        key_max_pages = int(getattr(settings, "BATCH_MAX_PDF_PAGES", 500)) if auto_split_merged else None
        for f in files:
            fname = (getattr(f, "name", "") or "answer_key.pdf")[:255]
            upload_res = stream_validate_and_store_pdf(
                f,
                storage_prefix=f"answer_keys/{exam.id}",
                user=request.user,
                source_ip=getattr(request, "client_ip", None),
                alert_description_prefix=f"Suspicious answer-key PDF '{fname}' rejected",
                max_pages=key_max_pages,
                raise_on_error=False,
            )
            if not upload_res.is_valid:
                errors.append(
                    {
                        "filename": fname,
                        "set_code": fallback_set.set_code,
                        "error_code": upload_res.error_code,
                        "error_message": upload_res.error_message,
                    }
                )
                continue

            segments_to_store: list[tuple[PdfUploadResult, str, str]] = []
            used_split = False
            try:
                if (auto_split_merged and upload_res.page_count > 1) or auto_detect_set:
                    raw_bytes = storage_service.read_bytes(upload_res.storage_key)
                    segments = split_merged_answer_key_pdf(
                        raw_bytes,
                        default_set_code=fallback_set.set_code,
                        filename=fname,
                    )
                    if len(segments) > 1 and auto_split_merged:
                        used_split = True
                        base_name = fname[:-4] if fname.lower().endswith(".pdf") else fname
                        for seg in segments:
                            pg_tag = "-".join(str(p) for p in seg["page_numbers"])
                            seg_name = f"{base_name}_Set_{seg['set_code']}_p{pg_tag}.pdf"[:255]
                            sub_file = SimpleUploadedFile(seg_name, seg["pdf_bytes"], content_type="application/pdf")
                            seg_res = stream_validate_and_store_pdf(
                                sub_file,
                                storage_prefix=f"answer_keys/{exam.id}",
                                user=request.user,
                                source_ip=getattr(request, "client_ip", None),
                                alert_description_prefix=f"Suspicious split answer-key '{seg_name}' rejected",
                                raise_on_error=False,
                            )
                            if not seg_res.is_valid:
                                errors.append(
                                    {
                                        "filename": seg_name,
                                        "set_code": seg["set_code"],
                                        "error_code": seg_res.error_code,
                                        "error_message": seg_res.error_message,
                                    }
                                )
                                continue
                            segments_to_store.append((seg_res, seg["set_code"], seg_name))
                        delete_storage_key_quietly(upload_res.storage_key)
                    else:
                        detected_code = segments[0]["set_code"] if (segments and auto_detect_set) else fallback_set.set_code
                        segments_to_store.append((upload_res, detected_code, fname))
                else:
                    segments_to_store.append((upload_res, fallback_set.set_code, fname))
            except Exception as exc:
                delete_storage_key_quietly(upload_res.storage_key)
                errors.append(
                    {
                        "filename": fname,
                        "set_code": fallback_set.set_code,
                        "error_code": "SPLIT_ERROR",
                        "error_message": str(exc),
                    }
                )
                continue

            for seg_res, seg_set_code, seg_name in segments_to_store:
                resolved_code = (seg_set_code if (auto_detect_set or used_split) else fallback_set.set_code).upper()
                target_set = sets_by_code.get(resolved_code)
                if target_set is None:
                    delete_storage_key_quietly(seg_res.storage_key)
                    errors.append(
                        {
                            "filename": seg_name,
                            "set_code": resolved_code,
                            "error_code": "EXAM_SET_NOT_FOUND",
                            "error_message": f"Paper Set '{resolved_code}' is not configured on this exam.",
                        }
                    )
                    continue

                try:
                    with transaction.atomic():
                        doc = UploadedDocument.objects.create(
                            owner_user=request.user,
                            exam=exam,
                            exam_set=target_set,
                            document_type=DocumentType.ANSWER_KEY,
                            template_name=template_name,
                            storage_key=seg_res.storage_key,
                            original_filename=seg_name,
                            sha256_hash=seg_res.sha256_hash,
                            page_count=seg_res.page_count,
                            file_size=seg_res.file_size,
                            status=DocumentStatus.UPLOADED,
                        )
                        ExamSet.objects.select_for_update().get(id=target_set.id)
                        max_ver = (
                            AnswerKeyVersion.objects.filter(exam_set=target_set)
                            .aggregate(m=Max("version_number"))
                            .get("m")
                            or 0
                        )
                        kv = AnswerKeyVersion.objects.create(
                            exam_set=target_set,
                            version_number=max_ver + 1,
                            source_document=doc,
                            status=AnswerKeyStatus.DRAFT,
                            created_by=request.user,
                        )
                        record_audit_log(
                            actor_user=request.user,
                            action="ANSWER_KEY_VERSION_CREATED",
                            resource_type="AnswerKeyVersion",
                            resource_id=str(kv.id),
                            after_state={
                                "version_number": kv.version_number,
                                "set_code": target_set.set_code,
                                "filename": seg_name,
                            },
                        )
                        created_versions.append(kv)
                except Exception as exc:
                    delete_storage_key_quietly(seg_res.storage_key)
                    errors.append(
                        {
                            "filename": seg_name,
                            "set_code": resolved_code,
                            "error_code": "ANSWER_KEY_CREATE_FAILED",
                            "error_message": str(exc),
                        }
                    )

        if not created_versions and errors:
            first = errors[0]
            raise AppError(
                first.get("error_code") or "ANSWER_KEY_UPLOAD_FAILED",
                first.get("error_message") or "Answer-key upload failed.",
                400,
            )

        if auto_parse:
            for kv in created_versions:
                process_answer_key_task.delay(str(kv.id))
                kv.refresh_from_db()
                if kv.source_document:
                    kv.source_document.refresh_from_db()
                    if kv.source_document.status == DocumentStatus.FAILED:
                        errors.append(
                            {
                                "filename": kv.source_document.original_filename,
                                "set_code": kv.exam_set.set_code,
                                "version_id": str(kv.id),
                                "error_code": kv.source_document.error_code or "PARSE_FAILED",
                                "error_message": kv.source_document.error_message
                                or f"No questions parsed for Set {kv.exam_set.set_code}.",
                            }
                        )

        return Response(
            {
                "versions": [_serialize_answer_key(kv) for kv in created_versions],
                "errors": errors,
                "created_count": len(created_versions),
                "parsed_count": sum(1 for kv in created_versions if kv.status == AnswerKeyStatus.PARSED),
            },
            status=status.HTTP_201_CREATED,
        )


class AdminAnswerKeyDetailView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def get(self, request, key_id):
        kv = (
            AnswerKeyVersion.objects.select_related("exam_set", "approved_by")
            .prefetch_related("questions")
            .filter(id=key_id)
            .first()
        )
        if kv is None:
            raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
        return Response(_serialize_answer_key(kv))


class AdminAnswerKeyParseView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def post(self, request, key_id):
        kv = AnswerKeyVersion.objects.filter(id=key_id).first()
        if kv is None:
            raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
        if kv.status in (AnswerKeyStatus.PUBLISHED, AnswerKeyStatus.SUPERSEDED):
            raise AppError("PUBLISHED_KEY_IMMUTABLE", "Cannot re-parse an immutable published answer key.", 409)
        if kv.source_document is None:
            raise AppError("NO_SOURCE_PDF", "No source PDF is attached to this answer key version.", 400)

        res = process_answer_key_task.delay(str(kv.id))
        return Response(
            {"answer_key_id": str(kv.id), "task_id": str(res.id), "status": "PROCESSING"},
            status=status.HTTP_202_ACCEPTED,
        )


class AdminAnswerKeyPreviewView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def get(self, request, key_id):
        kv = (
            AnswerKeyVersion.objects.select_related("exam_set")
            .prefetch_related("questions")
            .filter(id=key_id)
            .first()
        )
        if kv is None:
            raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
        return Response(_serialize_answer_key(kv))


class AdminAnswerKeyQuestionEditView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def patch(self, request, key_id, q_num):
        kv = AnswerKeyVersion.objects.select_related("exam_set").filter(id=key_id).first()
        if kv is None:
            raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
        if kv.status in (AnswerKeyStatus.PUBLISHED, AnswerKeyStatus.SUPERSEDED):
            raise AppError(
                "PUBLISHED_KEY_IMMUTABLE",
                "Published answer keys are immutable. Create a new answer-key version for corrections.",
                409,
            )

        accepted_sets = request.data.get("accepted_answer_sets")
        if accepted_sets is None and "accepted_answers" in request.data:
            raw = request.data.get("accepted_answers") or []
            accepted_sets = [[str(x).strip().upper()] for x in raw] if raw and isinstance(raw[0], str) else raw

        q_obj, _ = AnswerKeyQuestion.objects.get_or_create(
            answer_key_version=kv,
            question_number=q_num,
            defaults={"accepted_answer_sets": accepted_sets or []},
        )
        before = {
            "accepted_answer_sets": q_obj.accepted_answer_sets,
            "is_dropped": q_obj.is_dropped,
            "is_verified": q_obj.is_verified,
        }
        if accepted_sets is not None:
            q_obj.accepted_answer_sets = accepted_sets
        for field in ("section_id", "is_dropped", "dropped_policy", "is_bonus", "bonus_marks"):
            if field in request.data:
                setattr(q_obj, field, request.data[field])
        q_obj.is_verified = bool(request.data.get("is_verified", True))
        q_obj.save()

        record_audit_log(
            actor_user=request.user,
            action="ANSWER_KEY_QUESTION_EDITED",
            resource_type="AnswerKeyQuestion",
            resource_id=str(q_obj.id),
            before_state=before,
            after_state={"accepted_answer_sets": q_obj.accepted_answer_sets, "is_verified": q_obj.is_verified},
        )
        return Response(
            {
                "question_number": q_obj.question_number,
                "accepted_answer_sets": q_obj.accepted_answer_sets,
                "section_id": q_obj.section_id,
                "is_dropped": q_obj.is_dropped,
                "is_bonus": q_obj.is_bonus,
                "is_verified": q_obj.is_verified,
            }
        )


class AdminAnswerKeyVerifyAllView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def post(self, request, key_id):
        with transaction.atomic():
            kv = (
                AnswerKeyVersion.objects.select_for_update()
                .select_related("exam_set", "approved_by")
                .filter(id=key_id)
                .first()
            )
            if kv is None:
                raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
            if kv.status in (AnswerKeyStatus.PUBLISHED, AnswerKeyStatus.SUPERSEDED):
                raise AppError(
                    "PUBLISHED_KEY_IMMUTABLE",
                    "Published or superseded answer keys are immutable.",
                    409,
                )

            total_count = kv.questions.count()
            if total_count == 0:
                raise AppError("EMPTY_ANSWER_KEY", "Cannot verify an answer key with zero questions.", 400)

            updated_count = kv.questions.filter(is_verified=False).update(is_verified=True)
            record_audit_log(
                actor_user=request.user,
                action="ANSWER_KEY_VERIFIED_ALL",
                resource_type="AnswerKeyVersion",
                resource_id=str(kv.id),
                after_state={
                    "verified_now": updated_count,
                    "total_questions": total_count,
                    "set_code": kv.exam_set.set_code,
                },
            )
        return Response(_serialize_answer_key(kv))


class AdminAnswerKeyPublishView(APIView):
    permission_classes = [IsReviewerOrSuperAdmin]

    def post(self, request, key_id):
        assert_recent_reauth(request)
        with transaction.atomic():
            kv = (
                AnswerKeyVersion.objects.select_for_update()
                .select_related("exam_set")
                .filter(id=key_id)
                .first()
            )
            if kv is None:
                raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
            if kv.status == AnswerKeyStatus.PUBLISHED:
                return Response(_serialize_answer_key(kv))
            if kv.status == AnswerKeyStatus.SUPERSEDED:
                raise AppError("KEY_SUPERSEDED", "Superseded answer-key versions cannot be republished.", 409)

            questions = list(kv.questions.all())
            if not questions:
                raise AppError("EMPTY_ANSWER_KEY", "Cannot publish an answer key with zero questions.", 400)
            unverified = [q.question_number for q in questions if not q.is_verified]
            if unverified and not request.data.get("confirm_all_verified", False):
                raise AppError(
                    "MANUAL_VERIFICATION_REQUIRED",
                    f"Questions {unverified[:5]} have not been manually verified before publication.",
                    400,
                )
            if request.data.get("confirm_all_verified"):
                kv.questions.filter(is_verified=False).update(is_verified=True)

            AnswerKeyVersion.objects.filter(
                exam_set=kv.exam_set, status=AnswerKeyStatus.PUBLISHED
            ).update(status=AnswerKeyStatus.SUPERSEDED)

            kv.status = AnswerKeyStatus.PUBLISHED
            kv.approved_by = request.user
            kv.published_at = timezone.now()
            kv.save(update_fields=["status", "approved_by", "published_at"])

            record_audit_log(
                actor_user=request.user,
                action="ANSWER_KEY_PUBLISHED",
                resource_type="AnswerKeyVersion",
                resource_id=str(kv.id),
                after_state={"version_number": kv.version_number, "set_code": kv.exam_set.set_code},
            )
        return Response(_serialize_answer_key(kv))


class PublishedAnswerKeyView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, exam_id):
        set_code = (request.query_params.get("set_code") or "").strip().upper()
        is_privileged = request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER)
        if not is_privileged:
            has_finalized = GradingRun.objects.filter(
                exam_id=exam_id,
                document__owner_user=request.user,
                status=GradingStatus.FINALIZED,
            ).exists()
            if not has_finalized:
                raise AppError(
                    "PERMISSION_DENIED",
                    "You are not authorized to view the official answer key for this examination.",
                    403,
                )

        qs = (
            AnswerKeyVersion.objects.select_related("exam_set", "approved_by")
            .prefetch_related("questions")
            .filter(exam_set__exam_id=exam_id, status=AnswerKeyStatus.PUBLISHED)
        )
        if set_code:
            qs = qs.filter(exam_set__set_code=set_code)
        keys = [_serialize_answer_key(kv) for kv in qs.order_by("exam_set__set_code")]
        if not keys:
            raise AppError("PUBLISHED_KEY_NOT_FOUND", "No published answer key found.", 404)
        return Response(keys[0] if set_code else keys)
