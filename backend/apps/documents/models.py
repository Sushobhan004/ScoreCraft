import uuid
from django.conf import settings
from django.db import models


class DocumentType(models.TextChoices):
    ANSWER_KEY = "ANSWER_KEY", "Official Answer Key"
    PRINTED_SHEET = "PRINTED_SHEET", "Printed Answer Sheet"
    HANDWRITTEN_SHEET = "HANDWRITTEN_SHEET", "Handwritten Answer Sheet"
    MIXED_SHEET = "MIXED_SHEET", "Mixed Answer Sheet"


class DocumentStatus(models.TextChoices):
    UPLOADED = "UPLOADED", "Uploaded"
    SECURITY_SCAN = "SECURITY_SCAN", "Security Scan"
    VALIDATION = "VALIDATION", "Validation"
    OCR_PROCESSING = "OCR_PROCESSING", "OCR Processing"
    ANSWER_EXTRACTION = "ANSWER_EXTRACTION", "Answer Extraction"
    MANUAL_REVIEW = "MANUAL_REVIEW", "Manual Review"
    READY_FOR_SCORING = "READY_FOR_SCORING", "Ready for Scoring"
    EVALUATION = "EVALUATION", "Evaluation"
    COMPLETED = "COMPLETED", "Completed"
    FAILED = "FAILED", "Failed"


class RecognitionMethod(models.TextChoices):
    OMR_BUBBLE = "OMR_BUBBLE", "OMR Bubble / Mark"
    PRINTED_OCR = "PRINTED_OCR", "Printed OCR"
    HANDWRITING_OCR = "HANDWRITING_OCR", "Handwriting OCR"
    MANUAL_ENTRY = "MANUAL_ENTRY", "Manual Entry"


class ReviewStatus(models.TextChoices):
    AUTO_ACCEPTED = "AUTO_ACCEPTED", "Auto Accepted"
    NEEDS_REVIEW = "NEEDS_REVIEW", "Needs Review"
    CONFIRMED = "CONFIRMED", "Confirmed"
    CORRECTED = "CORRECTED", "Corrected"
    INVALID_QUESTION = "INVALID_QUESTION", "Invalid Question Number"


class DetectionStatus(models.TextChoices):
    OPTION_A = "A", "A"
    OPTION_B = "B", "B"
    OPTION_C = "C", "C"
    OPTION_D = "D", "D"
    OPTION_E = "E", "E"
    BLANK = "BLANK", "Blank"
    MULTIPLE_MARKS = "MULTIPLE_MARKS", "Multiple Marks"
    UNCERTAIN = "UNCERTAIN", "Uncertain"
    INVALID_REGION = "INVALID_REGION", "Invalid Region"


class UploadedDocument(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="uploaded_documents",
    )
    exam = models.ForeignKey(
        "exams.Exam",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documents",
    )
    exam_set = models.ForeignKey(
        "exams.ExamSet",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documents",
    )
    document_type = models.CharField(max_length=32, choices=DocumentType.choices, default=DocumentType.PRINTED_SHEET)
    template_name = models.CharField(max_length=64, default="AUTO")
    storage_key = models.CharField(max_length=255, unique=True)
    original_filename = models.CharField(max_length=255)
    sha256_hash = models.CharField(max_length=64, db_index=True)
    page_count = models.PositiveIntegerField(default=0)
    file_size = models.BigIntegerField(default=0)
    mime_type = models.CharField(max_length=100, default="application/pdf")
    status = models.CharField(max_length=32, choices=DocumentStatus.choices, default=DocumentStatus.UPLOADED, db_index=True)
    error_code = models.CharField(max_length=64, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "uploaded_documents"
        indexes = [
            models.Index(fields=["owner_user", "uploaded_at"]),
            models.Index(fields=["exam", "status"]),
        ]


class DocumentPage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(UploadedDocument, on_delete=models.CASCADE, related_name="pages")
    page_number = models.PositiveIntegerField()
    image_storage_key = models.CharField(max_length=255)
    orientation = models.IntegerField(default=0)
    skew_angle = models.FloatField(default=0.0)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    processing_status = models.CharField(max_length=32, default="PENDING")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "document_pages"
        constraints = [
            models.UniqueConstraint(fields=["document", "page_number"], name="uq_doc_page_num"),
        ]


class ProcessingJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(UploadedDocument, on_delete=models.CASCADE, related_name="processing_jobs")
    job_type = models.CharField(max_length=32)
    status = models.CharField(max_length=32, default="QUEUED", db_index=True)
    selected_pages = models.JSONField(default=list, blank=True)
    worker_version = models.CharField(max_length=32, default="1.0.0")
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=64, blank=True, default="")
    retry_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "processing_jobs"
        indexes = [
            models.Index(fields=["document", "created_at"]),
        ]


class RecognizedAnswer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(UploadedDocument, on_delete=models.CASCADE, related_name="recognized_answers")
    question_number = models.PositiveIntegerField()
    extracted_options = models.JSONField(default=list)
    extracted_text = models.TextField(blank=True, default="")
    confidence = models.FloatField(default=0.0)
    calibrated_confidence = models.FloatField(default=0.0)
    recognition_method = models.CharField(max_length=32, choices=RecognitionMethod.choices)
    source_page = models.PositiveIntegerField(default=1)
    bounding_box = models.JSONField(default=dict)
    review_status = models.CharField(
        max_length=32,
        choices=ReviewStatus.choices,
        default=ReviewStatus.NEEDS_REVIEW,
        db_index=True,
    )
    detection_status = models.CharField(
        max_length=32,
        choices=DetectionStatus.choices,
        default=DetectionStatus.UNCERTAIN,
        db_index=True,
    )
    confidence_tier = models.CharField(max_length=16, default="LOW")
    review_required = models.BooleanField(default=True)
    is_blank = models.BooleanField(default=False)
    anomaly_flags = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recognized_answers"
        constraints = [
            models.UniqueConstraint(fields=["document", "question_number"], name="uq_doc_question_num"),
        ]
        indexes = [
            models.Index(fields=["document", "review_status"]),
        ]


class ReviewRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recognized_answer = models.ForeignKey(RecognizedAnswer, on_delete=models.CASCADE, related_name="review_records")
    previous_answer = models.JSONField(default=list)
    corrected_answer = models.JSONField(default=list)
    correction_reason = models.TextField()
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="answer_reviews",
    )
    reviewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "review_records"
