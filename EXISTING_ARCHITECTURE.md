# EXISTING ARCHITECTURE (PHASE 1)

## 1. End-to-End Request & Processing Flow

```text
React SPA (Vite / Nginx Gateway)
   │  HTTPS + HttpOnly Cookie (mcq_session) + X-CSRFToken
   ▼
Django REST API (/api/v1/)
   ├── apps.accounts    ──► Auth, WebAuthn, TOTP, TrustedDevice, BlockedIP, SecurityAlert
   ├── apps.exams       ──► Exam, ExamSet, AnswerKeyVersion (immutable when PUBLISHED), MarkingScheme
   ├── apps.students    ──► Student, StudentExamRegistration, BatchUpload, StudentSubmission
   ├── apps.documents   ──► UploadedDocument, DocumentPage, ProcessingJob, RecognizedAnswer, ReviewRecord
   ├── apps.evaluations ──► GradingRun, GradingRunRevision, GradingItem, AuditLog (append-only)
   └── apps.reports     ──► PostgreSQL -> Excel (.xlsx) & PDF Generators + Signed Tokens
         │
         ├──► Encrypted Private Storage (Fernet at rest, outside web root)
         ├──► PostgreSQL / SQLite (Source of truth)
         └──► Celery + Redis Queues ('ocr', 'scoring')
                  │
                  └──► apps.ocr (validate_and_scan_pdf -> PyMuPDF render -> OpenCV/OCR -> RecognizedAnswer)
```

## 2. Database Entity Overview
- **Auth/Security**: `users`, `user_roles`, `activation_invitations`, `trusted_devices`, `blocked_ips`, `login_events`, `auth_sessions`, `preauth_challenges`, `security_alerts`.
- **Examinations**: `exams`, `exam_sets`, `answer_key_versions`, `answer_key_questions`, `marking_schemes`, `question_marking_overrides`.
- **Documents & Recognition**: `uploaded_documents`, `document_pages`, `processing_jobs`, `recognized_answers`, `review_records`.
- **Students & Exports**: `students`, `student_exam_registrations`, `batch_uploads`, `student_submissions`, `student_result_exports`.
- **Evaluations & Audit**: `grading_runs`, `grading_run_revisions`, `grading_items`, `audit_logs`.

## 3. Security & Isolation Design
- **Network**: `docker-compose.yml` separates `gateway_net`, `app_net` (`internal: true`), `db_net` (`internal: true`), and `worker_isolated_net` (`internal: true`), exposing only the Nginx gateway port `8080`.
- **Storage**: `PrivateStorageService` encrypts PDFs, rendered PNG pages, and generated `.xlsx`/`.pdf` exports using Fernet before writing under `PRIVATE_STORAGE_ROOT`, preventing direct static serving.
- **Auditing**: `AuditLog` captures state mutations; migration `0002_audit_log_immutability` installs a PostgreSQL `BEFORE UPDATE OR DELETE` trigger on `audit_logs`.
