import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q


class BatchStatus(models.TextChoices):
    QUEUED = "QUEUED", "Queued"
    PROCESSING = "PROCESSING", "Processing"
    COMPLETED = "COMPLETED", "Completed"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS", "Completed With Errors"
    PENDING_REVIEW = "PENDING_REVIEW", "Pending Review"


class SubmissionStatus(models.TextChoices):
    UPLOADED = "UPLOADED", "Uploaded"
    PROCESSING = "PROCESSING", "Processing"
    IDENTITY_CONFIRMATION_REQUIRED = "IDENTITY_CONFIRMATION_REQUIRED", "Identity Confirmation Required"
    MANUAL_REVIEW = "MANUAL_REVIEW", "Manual Review"
    READY_FOR_SCORING = "READY_FOR_SCORING", "Ready for Scoring"
    FINALIZED = "FINALIZED", "Finalized"
    FAILED = "FAILED", "Failed"


class Student(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    full_name = models.CharField(max_length=255, blank=True, default="", db_index=True)
    roll_number = models.CharField(max_length=128, db_index=True)
    institution = models.CharField(max_length=255, blank=True, default="")
    class_or_semester = models.CharField(max_length=128, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_students",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "students"
        constraints = [
            models.UniqueConstraint(
                fields=["roll_number", "institution"],
                name="uq_student_roll_institution",
            ),
        ]
        indexes = [
            models.Index(fields=["full_name", "roll_number"]),
        ]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.roll_number})"


class StudentExamRegistration(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="exam_registrations")
    exam = models.ForeignKey("exams.Exam", on_delete=models.CASCADE, related_name="student_registrations")
    exam_set = models.ForeignKey("exams.ExamSet", on_delete=models.PROTECT, related_name="student_registrations")
    registration_number = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "student_exam_registrations"
        constraints = [
            models.UniqueConstraint(fields=["exam", "student"], name="uq_reg_exam_student"),
            models.UniqueConstraint(fields=["exam", "registration_number"], name="uq_reg_exam_number"),
        ]
        indexes = [
            models.Index(fields=["exam", "registration_number"]),
        ]


class BatchUpload(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="batch_uploads",
    )
    exam = models.ForeignKey("exams.Exam", on_delete=models.CASCADE, related_name="batch_uploads")
    exam_set = models.ForeignKey(
        "exams.ExamSet",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="batch_uploads",
    )
    status = models.CharField(max_length=32, choices=BatchStatus.choices, default=BatchStatus.QUEUED, db_index=True)
    total_count = models.PositiveIntegerField(default=0)
    completed_count = models.PositiveIntegerField(default=0)
    pending_review_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    excel_storage_key = models.CharField(max_length=255, blank=True, default="")
    excel_filename = models.CharField(max_length=255, blank=True, default="")
    batch_errors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "batch_uploads"
        indexes = [
            models.Index(fields=["uploaded_by", "created_at"]),
            models.Index(fields=["exam", "status"]),
        ]


class StudentSubmission(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="submissions")
    exam_registration = models.ForeignKey(
        StudentExamRegistration,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submissions",
    )
    uploaded_document = models.OneToOneField(
        "documents.UploadedDocument",
        on_delete=models.CASCADE,
        related_name="student_submission",
    )
    batch = models.ForeignKey(
        BatchUpload,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submissions",
    )
    exam = models.ForeignKey("exams.Exam", on_delete=models.CASCADE, related_name="student_submissions")
    exam_set = models.ForeignKey("exams.ExamSet", on_delete=models.PROTECT, related_name="student_submissions")
    idempotency_key = models.CharField(max_length=128, null=True, blank=True, unique=True)
    ocr_extracted_metadata = models.JSONField(default=dict, blank=True)
    identity_confirmed = models.BooleanField(default=False)
    identity_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_student_identities",
    )
    identity_confirmed_at = models.DateTimeField(null=True, blank=True)
    submission_status = models.CharField(
        max_length=36,
        choices=SubmissionStatus.choices,
        default=SubmissionStatus.UPLOADED,
        db_index=True,
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="submitted_papers",
    )
    submitted_at = models.DateTimeField(auto_now_add=True, db_index=True)
    error_message = models.TextField(blank=True, default="")

    class Meta:
        db_table = "student_submissions"
        constraints = [
            models.UniqueConstraint(
                fields=["student", "exam"],
                condition=~Q(submission_status="FAILED"),
                name="uq_active_student_exam_submission",
            ),
        ]
        indexes = [
            models.Index(fields=["exam", "submission_status"]),
            models.Index(fields=["submitted_by", "submitted_at"]),
        ]


class StudentResultExport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey("exams.Exam", on_delete=models.CASCADE, related_name="result_exports")
    export_version = models.PositiveIntegerField()
    storage_key = models.CharField(max_length=255)
    pdf_storage_key = models.CharField(max_length=255, blank=True, default="")
    record_count = models.PositiveIntegerField(default=0)
    checksum_sha256 = models.CharField(max_length=64, blank=True, default="")
    generated_at = models.DateTimeField(auto_now_add=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="generated_exports",
    )
    notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "student_result_exports"
        constraints = [
            models.UniqueConstraint(fields=["exam", "export_version"], name="uq_exam_export_version"),
        ]
        indexes = [
            models.Index(fields=["exam", "generated_at"]),
        ]
