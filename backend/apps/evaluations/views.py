from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import RoleName
from apps.accounts.permissions import IsActiveUser
from apps.common.exceptions import AppError
from apps.documents.views import get_authorized_document
from apps.exams.models import AnswerKeyVersion, MarkingScheme
from apps.reports.services import build_evaluation_pdf, build_evaluation_xlsx
from .models import GradingRun
from .scoring import evaluate_document, finalize_grading_run


def _get_authorized_evaluation(user, eval_id) -> GradingRun:
    run = (
        GradingRun.objects.select_related(
            "document",
            "document__owner_user",
            "document__exam_set",
            "exam",
            "answer_key_version",
            "marking_scheme",
            "student_submission",
            "student_submission__student",
        )
        .filter(id=eval_id)
        .first()
    )
    if run is None:
        raise AppError("EVALUATION_NOT_FOUND", "Evaluation not found.", 404)
    if run.document.owner_user_id != user.id and not user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
        raise AppError("PERMISSION_DENIED", "You do not have permission to access this evaluation.", 403)
    return run


def _serialize_evaluation(run: GradingRun) -> dict:
    sub = run.student_submission
    student = sub.student if sub else None
    return {
        "id": str(run.id),
        "document_id": str(run.document_id),
        "student_submission_id": str(sub.id) if sub else None,
        "student_name": student.full_name if student else run.document.owner_user.username,
        "roll_number": student.roll_number if student else None,
        "exam_id": str(run.exam_id),
        "exam_name": run.exam.name,
        "set_code": run.document.exam_set.set_code if run.document.exam_set else None,
        "answer_key_version_id": str(run.answer_key_version_id),
        "answer_key_version_number": run.answer_key_version.version_number,
        "marking_scheme_id": str(run.marking_scheme_id),
        "marking_scheme_version": run.marking_scheme.version,
        "engine_version": run.engine_version,
        "total_marks": str(run.total_marks),
        "maximum_marks": str(run.maximum_marks),
        "correct_count": run.correct_count,
        "incorrect_count": run.incorrect_count,
        "unanswered_count": run.unanswered_count,
        "accuracy_percentage": str(run.accuracy_percentage),
        "serial_number": run.serial_number,
        "status": run.status,
        "evaluated_at": run.evaluated_at.isoformat(),
        "finalized_at": run.finalized_at.isoformat() if run.finalized_at else None,
        "revisions": [
            {
                "revision_number": rev.revision_number,
                "previous_total_marks": str(rev.previous_total_marks),
                "new_total_marks": str(rev.new_total_marks),
                "correction_reason": rev.correction_reason,
                "corrected_by": rev.corrected_by.username if rev.corrected_by else None,
                "corrected_at": rev.corrected_at.isoformat(),
            }
            for rev in run.revisions.select_related("corrected_by").order_by("revision_number")
        ],
    }


class EvaluationsListCreateView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request):
        qs = GradingRun.objects.select_related(
            "document",
            "document__owner_user",
            "document__exam_set",
            "exam",
            "answer_key_version",
            "marking_scheme",
            "student_submission",
            "student_submission__student",
        )
        if not request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER):
            qs = qs.filter(document__owner_user=request.user)
        return Response([_serialize_evaluation(r) for r in qs.order_by("-evaluated_at")[:200]])

    def post(self, request):
        doc_id = request.data.get("document_id")
        if not doc_id:
            raise AppError("VALIDATION_ERROR", "document_id is required.", 400)
        doc = get_authorized_document(request.user, doc_id)

        key_id = request.data.get("answer_key_version_id")
        scheme_id = request.data.get("marking_scheme_id")
        key_ver = None
        if key_id:
            key_ver = AnswerKeyVersion.objects.filter(id=key_id).first()
            if key_ver is None:
                raise AppError("ANSWER_KEY_NOT_FOUND", "Answer key version not found.", 404)
        scheme = None
        if scheme_id:
            scheme = MarkingScheme.objects.filter(id=scheme_id).first()
            if scheme is None:
                raise AppError("MARKING_SCHEME_NOT_FOUND", "Marking scheme not found.", 404)

        run = evaluate_document(
            document=doc,
            actor_user=request.user,
            answer_key_version=key_ver,
            marking_scheme=scheme,
        )
        return Response(_serialize_evaluation(run), status=status.HTTP_201_CREATED)


class EvaluationDetailView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, eval_id):
        run = _get_authorized_evaluation(request.user, eval_id)
        return Response(_serialize_evaluation(run))


class EvaluationItemsView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, eval_id):
        run = _get_authorized_evaluation(request.user, eval_id)
        items = run.items.order_by("question_number")
        return Response(
            [
                {
                    "id": str(it.id),
                    "question_number": it.question_number,
                    "submitted_options": it.submitted_options,
                    "accepted_answer_sets": it.accepted_answer_sets,
                    "result_status": it.result_status,
                    "awarded_marks": str(it.awarded_marks),
                    "maximum_marks": str(it.maximum_marks),
                    "review_status": it.review_status,
                }
                for it in items
            ]
        )


class EvaluationFinalizeView(APIView):
    permission_classes = [IsActiveUser]

    def post(self, request, eval_id):
        run = _get_authorized_evaluation(request.user, eval_id)
        finalized = finalize_grading_run(grading_run=run, actor_user=request.user)
        return Response(_serialize_evaluation(finalized))


class EvaluationReportPdfView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, eval_id):
        run = _get_authorized_evaluation(request.user, eval_id)
        is_admin = request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER)
        pdf_bytes = build_evaluation_pdf(run, include_admin_details=is_admin)
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="evaluation_{run.id}.pdf"'
        return resp


class EvaluationReportXlsxView(APIView):
    permission_classes = [IsActiveUser]

    def get(self, request, eval_id):
        run = _get_authorized_evaluation(request.user, eval_id)
        is_admin = request.user.has_role(RoleName.SUPER_ADMIN, RoleName.REVIEWER)
        xlsx_bytes = build_evaluation_xlsx(run, include_admin_details=is_admin)
        resp = HttpResponse(
            xlsx_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="evaluation_{run.id}.xlsx"'
        return resp
