import uuid
from decimal import Decimal
from django.conf import settings
from django.db import models
from django.db.models import Q


class GradingStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    FINALIZED = "FINALIZED", "Finalized"


class ItemResultStatus(models.TextChoices):
    CORRECT = "CORRECT", "Correct"
    INCORRECT = "INCORRECT", "Incorrect"
    UNATTEMPTED = "UNATTEMPTED", "Unattempted"
    MULTIPLE_OPTIONS = "MULTIPLE_OPTIONS", "Multiple options"
    NEEDS_REVIEW = "NEEDS_REVIEW", "Needs review"
    INVALID_QUESTION = "INVALID_QUESTION", "Invalid question number"
    DROPPED = "DROPPED", "Dropped"
    BONUS = "BONUS", "Bonus"


class GradingRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey("documents.UploadedDocument", on_delete=models.CASCADE, related_name="grading_runs")
    student_submission = models.OneToOneField(
        "students.StudentSubmission",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="grading_run",
    )
    exam = models.ForeignKey("exams.Exam", on_delete=models.CASCADE, related_name="grading_runs")
    answer_key_version = models.ForeignKey("exams.AnswerKeyVersion", on_delete=models.PROTECT, related_name="grading_runs")
    marking_scheme = models.ForeignKey("exams.MarkingScheme", on_delete=models.PROTECT, related_name="grading_runs")
    engine_version = models.CharField(max_length=32, default="1.0.0")
    input_snapshot = models.JSONField(default=dict)
    total_marks = models.DecimalField(max_digits=9, decimal_places=3, default=Decimal("0.000"))
    maximum_marks = models.DecimalField(max_digits=9, decimal_places=3, default=Decimal("0.000"))
    correct_count = models.PositiveIntegerField(default=0)
    incorrect_count = models.PositiveIntegerField(default=0)
    unanswered_count = models.PositiveIntegerField(default=0)
    accuracy_percentage = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    serial_number = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=GradingStatus.choices, default=GradingStatus.DRAFT, db_index=True)
    evaluated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="evaluated_runs",
    )
    evaluated_at = models.DateTimeField(auto_now_add=True)
    finalized_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = "grading_runs"
        constraints = [
            models.UniqueConstraint(
                fields=["exam", "serial_number"],
                condition=Q(serial_number__isnull=False),
                name="uq_exam_grading_serial_number",
            ),
            models.UniqueConstraint(
                fields=["document", "status"],
                condition=Q(status="FINALIZED"),
                name="uq_finalized_document_grading_run",
            ),
        ]
        indexes = [
            models.Index(fields=["exam", "status", "finalized_at"]),
            models.Index(fields=["document", "evaluated_at"]),
        ]


class GradingRunRevision(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    grading_run = models.ForeignKey(GradingRun, on_delete=models.CASCADE, related_name="revisions")
    revision_number = models.PositiveIntegerField()
    previous_snapshot = models.JSONField(default=dict)
    previous_total_marks = models.DecimalField(max_digits=9, decimal_places=3)
    new_total_marks = models.DecimalField(max_digits=9, decimal_places=3)
    correction_reason = models.TextField()
    corrected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="grading_revisions",
    )
    corrected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "grading_run_revisions"
        constraints = [
            models.UniqueConstraint(fields=["grading_run", "revision_number"], name="uq_grading_revision_num"),
        ]


class GradingItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    grading_run = models.ForeignKey(GradingRun, on_delete=models.CASCADE, related_name="items")
    question_number = models.PositiveIntegerField()
    submitted_options = models.JSONField(default=list)
    accepted_answer_sets = models.JSONField(default=list)
    result_status = models.CharField(max_length=32, choices=ItemResultStatus.choices)
    awarded_marks = models.DecimalField(max_digits=7, decimal_places=3)
    maximum_marks = models.DecimalField(max_digits=7, decimal_places=3)
    review_status = models.CharField(max_length=32)

    class Meta:
        db_table = "grading_items"
        constraints = [
            models.UniqueConstraint(fields=["grading_run", "question_number"], name="uq_grading_run_qnum"),
        ]
        indexes = [
            models.Index(fields=["grading_run", "question_number"]),
        ]


class AuditLog(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    action = models.CharField(max_length=128, db_index=True)
    resource_type = models.CharField(max_length=64, db_index=True)
    resource_id = models.CharField(max_length=128, db_index=True)
    before_state = models.JSONField(null=True, blank=True)
    after_state = models.JSONField(null=True, blank=True)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    request_id = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "audit_logs"
        indexes = [
            models.Index(fields=["resource_type", "resource_id", "created_at"]),
            models.Index(fields=["actor_user", "created_at"]),
        ]
