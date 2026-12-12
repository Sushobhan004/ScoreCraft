import uuid
from decimal import Decimal
from django.conf import settings
from django.db import models


class ExamStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    ARCHIVED = "ARCHIVED", "Archived"


class AnswerKeyStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PARSED = "PARSED", "Parsed"
    PUBLISHED = "PUBLISHED", "Published"
    SUPERSEDED = "SUPERSEDED", "Superseded"


class MultipleSelectionPolicy(models.TextChoices):
    INCORRECT = "INCORRECT", "Any multiple selection is incorrect"
    ALL_OR_NOTHING = "ALL_OR_NOTHING", "Exact match required"
    PARTIAL_CREDIT = "PARTIAL_CREDIT", "Proportional partial credit if no wrong option"
    ANY_CORRECT = "ANY_CORRECT", "At least one accepted option"


class RoundingPolicy(models.TextChoices):
    NONE = "NONE", "Exact decimal arithmetic"
    HALF_UP_2 = "HALF_UP_2", "Round half up to 2 decimals"
    HALF_UP_1 = "HALF_UP_1", "Round half up to 1 decimal"
    HALF_UP_0 = "HALF_UP_0", "Round half up to integer"


class DroppedQuestionPolicy(models.TextChoices):
    EXCLUDE = "EXCLUDE", "Exclude from maximum marks"
    FULL_MARKS = "FULL_MARKS", "Award full marks to all"
    ZERO_MARKS = "ZERO_MARKS", "Award zero marks to all"


class Exam(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    exam_date = models.DateField(db_index=True)
    organization = models.CharField(max_length=255, blank=True, default="")
    subject = models.CharField(max_length=255, blank=True, default="")
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    total_questions = models.PositiveIntegerField(default=100)
    status = models.CharField(max_length=24, choices=ExamStatus.choices, default=ExamStatus.ACTIVE, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_exams",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "exams"
        indexes = [
            models.Index(fields=["exam_date", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.exam_date})"


class ExamSet(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="sets")
    set_code = models.CharField(max_length=16)
    total_questions = models.PositiveIntegerField()
    question_order_mapping = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "exam_sets"
        constraints = [
            models.UniqueConstraint(fields=["exam", "set_code"], name="uq_exam_set_code"),
        ]
        indexes = [
            models.Index(fields=["exam", "set_code"]),
        ]

    def __str__(self) -> str:
        return f"{self.exam.name} - Set {self.set_code}"


class AnswerKeyVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam_set = models.ForeignKey(ExamSet, on_delete=models.CASCADE, related_name="answer_key_versions")
    version_number = models.PositiveIntegerField(default=1)
    source_document = models.ForeignKey(
        "documents.UploadedDocument",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="answer_key_versions",
    )
    status = models.CharField(max_length=24, choices=AnswerKeyStatus.choices, default=AnswerKeyStatus.DRAFT, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_answer_keys",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_answer_keys",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "answer_key_versions"
        constraints = [
            models.UniqueConstraint(fields=["exam_set", "version_number"], name="uq_exam_set_key_version"),
        ]
        indexes = [
            models.Index(fields=["exam_set", "status"]),
        ]


class AnswerKeyQuestion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    answer_key_version = models.ForeignKey(AnswerKeyVersion, on_delete=models.CASCADE, related_name="questions")
    question_number = models.PositiveIntegerField()
    accepted_answer_sets = models.JSONField(default=list)
    section_id = models.CharField(max_length=64, blank=True, default="")
    is_dropped = models.BooleanField(default=False)
    dropped_policy = models.CharField(
        max_length=24,
        choices=DroppedQuestionPolicy.choices,
        default=DroppedQuestionPolicy.EXCLUDE,
    )
    is_bonus = models.BooleanField(default=False)
    bonus_marks = models.DecimalField(max_digits=7, decimal_places=3, default=Decimal("0.000"))
    is_verified = models.BooleanField(default=False)

    class Meta:
        db_table = "answer_key_questions"
        constraints = [
            models.UniqueConstraint(fields=["answer_key_version", "question_number"], name="uq_key_version_qnum"),
        ]
        indexes = [
            models.Index(fields=["answer_key_version", "question_number"]),
        ]


class MarkingScheme(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="marking_schemes")
    scheme_name = models.CharField(max_length=150)
    correct_marks = models.DecimalField(max_digits=7, decimal_places=3, default=Decimal("4.000"))
    incorrect_marks = models.DecimalField(max_digits=7, decimal_places=3, default=Decimal("-1.000"))
    unanswered_marks = models.DecimalField(max_digits=7, decimal_places=3, default=Decimal("0.000"))
    multiple_selection_policy = models.CharField(
        max_length=32,
        choices=MultipleSelectionPolicy.choices,
        default=MultipleSelectionPolicy.INCORRECT,
    )
    rounding_policy = models.CharField(
        max_length=32,
        choices=RoundingPolicy.choices,
        default=RoundingPolicy.NONE,
    )
    section_rules = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_marking_schemes",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "marking_schemes"
        constraints = [
            models.UniqueConstraint(fields=["exam", "version"], name="uq_exam_marking_version"),
        ]


class QuestionMarkingOverride(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    marking_scheme = models.ForeignKey(MarkingScheme, on_delete=models.CASCADE, related_name="overrides")
    question_number = models.PositiveIntegerField()
    correct_marks = models.DecimalField(max_digits=7, decimal_places=3)
    incorrect_marks = models.DecimalField(max_digits=7, decimal_places=3)
    unanswered_marks = models.DecimalField(max_digits=7, decimal_places=3)
    override_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "question_marking_overrides"
        constraints = [
            models.UniqueConstraint(fields=["marking_scheme", "question_number"], name="uq_scheme_override_qnum"),
        ]
