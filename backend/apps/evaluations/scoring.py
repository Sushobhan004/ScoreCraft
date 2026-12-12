from decimal import Decimal, ROUND_HALF_UP
from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from apps.common.audit import record_audit_log
from apps.common.exceptions import AppError
from apps.documents.models import DocumentStatus, RecognizedAnswer, ReviewStatus, UploadedDocument
from apps.exams.models import (
    AnswerKeyStatus,
    AnswerKeyVersion,
    DroppedQuestionPolicy,
    Exam,
    MarkingScheme,
    MultipleSelectionPolicy,
    RoundingPolicy,
)
from .models import GradingItem, GradingRun, GradingRunRevision, GradingStatus, ItemResultStatus


def _apply_rounding(value: Decimal, rounding_policy: str) -> Decimal:
    if rounding_policy == RoundingPolicy.HALF_UP_2:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if rounding_policy == RoundingPolicy.HALF_UP_1:
        return value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if rounding_policy == RoundingPolicy.HALF_UP_0:
        return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return value


def _get_question_marks(scheme: MarkingScheme, overrides_map: dict, section_id: str, question_number: int):
    if question_number in overrides_map:
        ov = overrides_map[question_number]
        return ov.correct_marks, ov.incorrect_marks, ov.unanswered_marks
    if section_id and isinstance(scheme.section_rules, dict) and section_id in scheme.section_rules:
        sec = scheme.section_rules[section_id]
        return (
            Decimal(str(sec.get("correct_marks", scheme.correct_marks))),
            Decimal(str(sec.get("incorrect_marks", scheme.incorrect_marks))),
            Decimal(str(sec.get("unanswered_marks", scheme.unanswered_marks))),
        )
    return scheme.correct_marks, scheme.incorrect_marks, scheme.unanswered_marks


def _score_question(
    *,
    submitted_options: list[str],
    accepted_sets: list[list[str]],
    is_dropped: bool,
    dropped_policy: str,
    is_bonus: bool,
    bonus_marks: Decimal,
    correct_marks: Decimal,
    incorrect_marks: Decimal,
    unanswered_marks: Decimal,
    multiple_selection_policy: str,
) -> tuple[str, Decimal, Decimal]:
    """
    Deterministic Decimal-arithmetic MCQ scorer.
    Returns (result_status, awarded_marks, question_max_marks).
    """
    normalized_sub = sorted({str(o).strip().upper() for o in submitted_options if str(o).strip()})
    normalized_accepted = [
        sorted({str(o).strip().upper() for o in s if str(o).strip()})
        for s in (accepted_sets or [])
        if s
    ]

    if is_dropped:
        if dropped_policy == DroppedQuestionPolicy.FULL_MARKS:
            return ItemResultStatus.DROPPED, correct_marks, correct_marks
        return ItemResultStatus.DROPPED, Decimal("0.000"), Decimal("0.000")

    if is_bonus:
        award = bonus_marks if bonus_marks > Decimal("0") else correct_marks
        return ItemResultStatus.BONUS, award, award

    if not normalized_sub:
        return ItemResultStatus.UNATTEMPTED, unanswered_marks, correct_marks

    sub_set = set(normalized_sub)

    for acc in normalized_accepted:
        if sub_set == set(acc):
            return ItemResultStatus.CORRECT, correct_marks, correct_marks

    max_accepted_len = max((len(a) for a in normalized_accepted), default=1)
    if len(sub_set) > 1 or max_accepted_len > 1:
        if max_accepted_len == 1 and multiple_selection_policy == MultipleSelectionPolicy.INCORRECT:
            return ItemResultStatus.MULTIPLE_OPTIONS, incorrect_marks, correct_marks

        if multiple_selection_policy == MultipleSelectionPolicy.ALL_OR_NOTHING:
            return ItemResultStatus.INCORRECT, incorrect_marks, correct_marks

        if multiple_selection_policy == MultipleSelectionPolicy.PARTIAL_CREDIT:
            best_partial = None
            for acc in normalized_accepted:
                acc_set = set(acc)
                if sub_set.issubset(acc_set) and len(acc_set) > 0:
                    ratio = Decimal(len(sub_set)) / Decimal(len(acc_set))
                    score = (correct_marks * ratio).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                    if best_partial is None or score > best_partial:
                        best_partial = score
            if best_partial is not None:
                return ItemResultStatus.CORRECT, best_partial, correct_marks
            return ItemResultStatus.INCORRECT, incorrect_marks, correct_marks

        if multiple_selection_policy == MultipleSelectionPolicy.ANY_CORRECT:
            for acc in normalized_accepted:
                acc_set = set(acc)
                if sub_set.intersection(acc_set) and sub_set.issubset(acc_set):
                    return ItemResultStatus.CORRECT, correct_marks, correct_marks
            return ItemResultStatus.INCORRECT, incorrect_marks, correct_marks

        return ItemResultStatus.MULTIPLE_OPTIONS, incorrect_marks, correct_marks

    return ItemResultStatus.INCORRECT, incorrect_marks, correct_marks


def _compute_grading_metrics(
    *,
    document: UploadedDocument,
    answer_key_version: AnswerKeyVersion,
    marking_scheme: MarkingScheme,
) -> dict:
    """
    Compute deterministic question-level and aggregate grading outputs for a document.
    Refuses evaluation if unresolved recognition errors or missing question rows exist.
    """
    unresolved = RecognizedAnswer.objects.filter(
        document=document,
        review_status__in=[ReviewStatus.NEEDS_REVIEW, ReviewStatus.INVALID_QUESTION],
    ).exists()
    if unresolved:
        raise AppError(
            "UNRESOLVED_RECOGNITION_ERRORS",
            "Cannot evaluate while unresolved answer recognition items or invalid question numbers remain.",
            400,
        )

    key_questions = list(answer_key_version.questions.order_by("question_number"))
    if not key_questions:
        raise AppError("EMPTY_ANSWER_KEY", "Published answer key contains no questions.", 400)

    recognized_map = {
        ra.question_number: ra
        for ra in RecognizedAnswer.objects.filter(document=document).order_by("question_number")
    }
    overrides_map = {ov.question_number: ov for ov in marking_scheme.overrides.all()}

    items_payload = []
    total_marks = Decimal("0.000")
    maximum_marks = Decimal("0.000")
    correct_count = 0
    incorrect_count = 0
    unanswered_count = 0
    snapshot_questions = []

    for kq in key_questions:
        ra = recognized_map.get(kq.question_number)
        if ra is None:
            raise AppError(
                "MISSING_RECOGNIZED_ANSWER",
                f"Question {kq.question_number} has not been extracted or verified on the answer sheet.",
                400,
            )

        c_marks, w_marks, u_marks = _get_question_marks(
            marking_scheme, overrides_map, kq.section_id, kq.question_number
        )
        res_status, awarded, q_max = _score_question(
            submitted_options=ra.extracted_options,
            accepted_sets=kq.accepted_answer_sets,
            is_dropped=kq.is_dropped,
            dropped_policy=kq.dropped_policy,
            is_bonus=kq.is_bonus,
            bonus_marks=kq.bonus_marks,
            correct_marks=c_marks,
            incorrect_marks=w_marks,
            unanswered_marks=u_marks,
            multiple_selection_policy=marking_scheme.multiple_selection_policy,
        )

        total_marks += awarded
        maximum_marks += q_max
        if res_status in (ItemResultStatus.CORRECT, ItemResultStatus.BONUS):
            correct_count += 1
        elif res_status in (ItemResultStatus.INCORRECT, ItemResultStatus.MULTIPLE_OPTIONS):
            incorrect_count += 1
        elif res_status == ItemResultStatus.UNATTEMPTED:
            unanswered_count += 1

        items_payload.append(
            {
                "question_number": kq.question_number,
                "submitted_options": ra.extracted_options,
                "accepted_answer_sets": kq.accepted_answer_sets,
                "result_status": res_status,
                "awarded_marks": awarded,
                "maximum_marks": q_max,
                "review_status": ra.review_status,
            }
        )
        snapshot_questions.append(
            {
                "q": kq.question_number,
                "submitted": ra.extracted_options,
                "accepted": kq.accepted_answer_sets,
                "status": res_status,
                "awarded": str(awarded),
                "max": str(q_max),
                "review_status": ra.review_status,
            }
        )

    total_marks = _apply_rounding(total_marks, marking_scheme.rounding_policy)
    accuracy_pct = (
        (Decimal(correct_count) / Decimal(len(key_questions)) * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if key_questions
        else Decimal("0.00")
    )

    input_snapshot = {
        "answer_key_version_id": str(answer_key_version.id),
        "answer_key_version_number": answer_key_version.version_number,
        "marking_scheme_id": str(marking_scheme.id),
        "marking_scheme_version": marking_scheme.version,
        "engine_version": settings.SCORING_ENGINE_VERSION,
        "attempted_count": correct_count + incorrect_count,
        "questions": snapshot_questions,
    }
    return {
        "items_payload": items_payload,
        "total_marks": total_marks,
        "maximum_marks": maximum_marks,
        "correct_count": correct_count,
        "incorrect_count": incorrect_count,
        "unanswered_count": unanswered_count,
        "accuracy_percentage": accuracy_pct,
        "input_snapshot": input_snapshot,
    }


def evaluate_document(
    *,
    document: UploadedDocument,
    actor_user,
    answer_key_version: AnswerKeyVersion | None = None,
    marking_scheme: MarkingScheme | None = None,
) -> GradingRun:
    """
    Create or refresh a deterministic DRAFT GradingRun after verifying that zero unresolved
    recognition errors or unconfirmed student identity remain.
    """
    if document.exam is None or document.exam_set is None:
        raise AppError("EXAM_AND_SET_REQUIRED", "Document must be linked to an examination and paper set.", 400)

    if answer_key_version is None:
        answer_key_version = (
            AnswerKeyVersion.objects.filter(
                exam_set=document.exam_set,
                status=AnswerKeyStatus.PUBLISHED,
            )
            .order_by("-version_number")
            .first()
        )
    if answer_key_version is None or answer_key_version.status != AnswerKeyStatus.PUBLISHED:
        raise AppError("PUBLISHED_KEY_REQUIRED", "A published official answer key is required for evaluation.", 400)
    if answer_key_version.exam_set_id != document.exam_set_id:
        raise AppError(
            "ANSWER_KEY_EXAM_MISMATCH",
            "Selected answer key version does not belong to the document's examination set.",
            400,
        )

    if marking_scheme is None:
        marking_scheme = (
            MarkingScheme.objects.filter(exam=document.exam, is_active=True)
            .order_by("-version")
            .first()
        )
    if marking_scheme is None:
        raise AppError("MARKING_SCHEME_REQUIRED", "An active marking scheme is required for this examination.", 400)
    if marking_scheme.exam_id != document.exam_id:
        raise AppError(
            "MARKING_SCHEME_EXAM_MISMATCH",
            "Selected marking scheme does not belong to the document's examination.",
            400,
        )

    submission = getattr(document, "student_submission", None)
    if submission is not None and not submission.identity_confirmed:
        raise AppError(
            "STUDENT_IDENTITY_UNCONFIRMED",
            "Student information must be confirmed before running evaluation.",
            400,
        )

    metrics = _compute_grading_metrics(
        document=document,
        answer_key_version=answer_key_version,
        marking_scheme=marking_scheme,
    )

    with transaction.atomic():
        existing_final = GradingRun.objects.filter(document=document, status=GradingStatus.FINALIZED).first()
        if existing_final is not None:
            raise AppError(
                "ALREADY_FINALIZED",
                "This document already has a finalized evaluation. Use authorized correction workflow to revise.",
                409,
            )

        draft = GradingRun.objects.filter(document=document, status=GradingStatus.DRAFT).first()
        if draft is None:
            draft = GradingRun.objects.create(
                document=document,
                student_submission=submission,
                exam=document.exam,
                answer_key_version=answer_key_version,
                marking_scheme=marking_scheme,
                engine_version=settings.SCORING_ENGINE_VERSION,
                input_snapshot=metrics["input_snapshot"],
                total_marks=metrics["total_marks"],
                maximum_marks=metrics["maximum_marks"],
                correct_count=metrics["correct_count"],
                incorrect_count=metrics["incorrect_count"],
                unanswered_count=metrics["unanswered_count"],
                accuracy_percentage=metrics["accuracy_percentage"],
                status=GradingStatus.DRAFT,
                evaluated_by=actor_user,
            )
        else:
            draft.student_submission = submission
            draft.answer_key_version = answer_key_version
            draft.marking_scheme = marking_scheme
            draft.engine_version = settings.SCORING_ENGINE_VERSION
            draft.input_snapshot = metrics["input_snapshot"]
            draft.total_marks = metrics["total_marks"]
            draft.maximum_marks = metrics["maximum_marks"]
            draft.correct_count = metrics["correct_count"]
            draft.incorrect_count = metrics["incorrect_count"]
            draft.unanswered_count = metrics["unanswered_count"]
            draft.accuracy_percentage = metrics["accuracy_percentage"]
            draft.evaluated_by = actor_user
            draft.save()
            draft.items.all().delete()

        GradingItem.objects.bulk_create(
            [GradingItem(grading_run=draft, **item) for item in metrics["items_payload"]]
        )

        document.status = DocumentStatus.EVALUATION
        document.save(update_fields=["status"])

    record_audit_log(
        actor_user=actor_user,
        action="EVALUATION_DRAFT_COMPUTED",
        resource_type="GradingRun",
        resource_id=str(draft.id),
        after_state={"total_marks": str(metrics["total_marks"]), "maximum_marks": str(metrics["maximum_marks"])},
    )
    return draft


def finalize_grading_run(*, grading_run: GradingRun, actor_user) -> GradingRun:
    """
    Finalize a validated DRAFT evaluation inside a locked database transaction:
    - Assigns unique sequential serial_number per exam
    - Locks document & submission state as FINALIZED / COMPLETED
    - Triggers examination-wise Excel & PDF register export + admin notification
    """
    with transaction.atomic():
        exam = Exam.objects.select_for_update().get(id=grading_run.exam_id)
        run = (
            GradingRun.objects.select_for_update()
            .select_related("document", "student_submission", "answer_key_version", "marking_scheme")
            .get(id=grading_run.id)
        )

        if run.status == GradingStatus.FINALIZED:
            return run

        unresolved = RecognizedAnswer.objects.filter(
            document=run.document,
            review_status__in=[ReviewStatus.NEEDS_REVIEW, ReviewStatus.INVALID_QUESTION],
        ).exists()
        if unresolved:
            raise AppError(
                "UNRESOLVED_RECOGNITION_ERRORS",
                "Cannot finalize evaluation while unresolved recognition errors remain.",
                400,
            )
        if run.student_submission is not None and not run.student_submission.identity_confirmed:
            raise AppError(
                "STUDENT_IDENTITY_UNCONFIRMED",
                "Student details must be confirmed before finalization.",
                400,
            )

        max_serial = (
            GradingRun.objects.filter(exam=exam, status=GradingStatus.FINALIZED, serial_number__isnull=False)
            .aggregate(m=Max("serial_number"))
            .get("m")
            or 0
        )
        run.serial_number = max_serial + 1
        run.status = GradingStatus.FINALIZED
        run.finalized_at = timezone.now()
        run.save(update_fields=["serial_number", "status", "finalized_at"])

        run.document.status = DocumentStatus.COMPLETED
        run.document.save(update_fields=["status"])

        if run.student_submission is not None:
            sub = run.student_submission
            sub.submission_status = "FINALIZED"
            sub.save(update_fields=["submission_status"])

        record_audit_log(
            actor_user=actor_user,
            action="EVALUATION_FINALIZED",
            resource_type="GradingRun",
            resource_id=str(run.id),
            after_state={
                "serial_number": run.serial_number,
                "total_marks": str(run.total_marks),
                "student_submission_id": str(run.student_submission_id) if run.student_submission_id else None,
            },
        )

    from apps.reports.services import generate_exam_register_export
    from apps.common.notifications import send_admin_result_notification
    from apps.students.models import StudentSubmission

    export = generate_exam_register_export(exam=exam, generated_by=actor_user)
    evaluated_count = GradingRun.objects.filter(exam=exam, status=GradingStatus.FINALIZED).count()
    pending_count = StudentSubmission.objects.filter(
        exam=exam, submission_status__in=["MANUAL_REVIEW", "IDENTITY_CONFIRMATION_REQUIRED", "PROCESSING"]
    ).count()
    failed_count = StudentSubmission.objects.filter(exam=exam, submission_status="FAILED").count()
    send_admin_result_notification(
        event_label="Student Result Finalized",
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
    return run


def revise_finalized_grading_run(
    *,
    grading_run: GradingRun,
    actor_user,
    correction_reason: str,
) -> GradingRun:
    """
    Recalculate a finalized evaluation after an authorized manual answer correction,
    preserving the previous version in GradingRunRevision and updating the single
    logical GradingRun record (keeping serial_number) rather than duplicating entries.
    """
    if grading_run.status != GradingStatus.FINALIZED:
        raise AppError("NOT_FINALIZED", "Only finalized evaluations require revision.", 400)
    if not correction_reason.strip():
        raise AppError("CORRECTION_REASON_REQUIRED", "A correction reason is required.", 400)

    metrics = _compute_grading_metrics(
        document=grading_run.document,
        answer_key_version=grading_run.answer_key_version,
        marking_scheme=grading_run.marking_scheme,
    )

    with transaction.atomic():
        run = GradingRun.objects.select_for_update().get(id=grading_run.id)
        prev_rev = run.revisions.aggregate(m=Max("revision_number")).get("m") or 0
        previous_total_marks = run.total_marks
        GradingRunRevision.objects.create(
            grading_run=run,
            revision_number=prev_rev + 1,
            previous_snapshot=run.input_snapshot,
            previous_total_marks=previous_total_marks,
            new_total_marks=metrics["total_marks"],
            correction_reason=correction_reason,
            corrected_by=actor_user,
        )
        run.input_snapshot = metrics["input_snapshot"]
        run.total_marks = metrics["total_marks"]
        run.maximum_marks = metrics["maximum_marks"]
        run.correct_count = metrics["correct_count"]
        run.incorrect_count = metrics["incorrect_count"]
        run.unanswered_count = metrics["unanswered_count"]
        run.accuracy_percentage = metrics["accuracy_percentage"]
        run.save()
        run.items.all().delete()
        GradingItem.objects.bulk_create([GradingItem(grading_run=run, **it) for it in metrics["items_payload"]])

        record_audit_log(
            actor_user=actor_user,
            action="FINALIZED_EVALUATION_REVISED",
            resource_type="GradingRun",
            resource_id=str(run.id),
            before_state={
                "revision_number": prev_rev,
                "previous_total_marks": str(previous_total_marks),
            },
            after_state={
                "revision_number": prev_rev + 1,
                "new_total_marks": str(metrics["total_marks"]),
                "correction_reason": correction_reason,
            },
        )

    from apps.reports.services import generate_exam_register_export

    generate_exam_register_export(exam=run.exam, generated_by=actor_user)
    return run
