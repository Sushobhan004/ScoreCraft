# Project Audit Report (Phase 1)

**Workspace:** `c:\Users\SUSHABHAN\Pictures\Saved Pictures\cheacker`  
**Audit Date:** 2026-12-04  
**Scope:** Complete recursive inspection of backend, frontend, CV/OCR modules, database schemas/migrations, REST APIs, tests, Docker deployment files, and the newly added real-world dataset `Testing.zip`.

---

## 1. Complete Repository Inventory

### Infrastructure & Configuration
- `.env`, `.env.example`, `.gitignore`, `README.md`, `pyrightconfig.json`, `.vscode/settings.json`
- `docker-compose.yml` — Multi-network stack (`gateway`, `frontend`, `backend`, `worker_ocr`, `worker_scoring`, `postgres`, `redis`) isolating PostgreSQL, Redis, and Celery workers behind internal Docker bridges (`app_net`, `db_net`, `worker_isolated_net`).
- `infra/nginx.conf` — Gateway reverse proxy, TLS/security headers, and API/auth rate limiting.

### Backend (`backend/`, Django 6.1.3 + DRF 3.18.3 + Celery 5.7.0)
- `mcq_platform/`: `settings.py`, `urls.py`, `celery.py`, `wsgi.py`
- `apps/common/`: `audit.py`, `exceptions.py`, `middleware.py`, `notifications.py`, `rate_limit.py`, `renderers.py`, `services_crypto.py`, `storage.py` (Fernet-encrypted storage outside web root + HMAC download tokens), `upload.py` (streaming temp-file PDF upload validator)
- `apps/accounts/`: Custom Argon2id `User`, `UserRole` (`SUPER_ADMIN`, `REVIEWER`, `USER`), `ActivationInvitation`, `TrustedDevice` (WebAuthn/FIDO2), `BlockedIP`, `LoginEvent`, `AuthSession`, `PreAuthChallenge`, `SecurityAlert`, `management/commands/bootstrap_admin.py`
- `apps/documents/`: `UploadedDocument` (with `template_name`), `DocumentPage`, `ProcessingJob`, `RecognizedAnswer` (`detection_status`, `confidence_tier`, `review_required`), `ReviewRecord`, migrations `0001`–`0003`, crop/review APIs (`views.py`, `urls.py`)
- `apps/ocr/`:
  - `validator.py`: Chunked & full-buffer PDF security/structure validator (`pymupdf` + `pypdf`)
  - `templates.py`: Sheet layout template registry (`AUTO`, `SINGLE_COL_OMR_4`, `TWO_COL_OMR_4`, `FIVE_OPT_OMR`, `HANDWRITTEN_LIST`)
  - `preprocessing.py`: Contour perspective warp, orientation normalization (`0°/90°/180°/270°`), projection-variance deskewing, CLAHE + paper-to-ink contrast span
  - `classifier.py`: 6-feature bubble classifier (`SOLID_MARK`, `TICK_MARK`, `CROSSED_OUT`, `PARTIAL_FILL`, `FAINT_MARK`, `BLANK`), logistic calibration, ECE evaluator
  - `processor.py`: Page orchestrator combining OMR contour detection, partial-row reconstruction, text parsing (`parse_answer_lines_text`), optional `PaddleOCR`/`pytesseract` fallback
  - `tasks.py`: Celery tasks `process_answer_key_task` & `process_document_ocr_task`
  - `dataset_generator.py` & `benchmark.py`: 20-category synthetic benchmark toolkit
- `apps/exams/`: `Exam`, `ExamSet`, `AnswerKeyVersion`, `AnswerKeyQuestion`, `MarkingScheme`, `QuestionMarkingOverride`, versioned publishing endpoints
- `apps/evaluations/`: `GradingRun`, `GradingRunRevision`, `GradingItem`, `AuditLog` (with DB-level immutability trigger migration `0002_audit_log_immutability.py`), pure `Decimal` deterministic grading (`scoring.py`)
- `apps/students/`: `Student`, `StudentExamRegistration`, `BatchUpload`, `StudentSubmission`, `StudentResultExport`, sequential batch runner (`tasks.py`)
- `apps/reports/`: `services.py` (17-column `.xlsx` centralized exam register, `.pdf` summary, per-student PDF/Excel reports)
- `tests/`: `conftest.py` (isolated `tmp_path` storage), `helpers.py`, `test_security_and_auth.py`, `test_ocr_and_scoring.py`, `test_students_and_register.py`, `test_pipeline_and_accuracy.py` (17 passing tests)

### Frontend (`frontend/`, React + TypeScript + Vite)
- `src/types/api.ts`, `src/api/client.ts`, `src/components/ReauthModal.tsx`
- Pages: `AuthPages.tsx`, `DashboardPage.tsx`, `ExamsPage.tsx`, `SubmissionsPage.tsx` (template picker + 2s batch polling), `EvaluationWorkspacePage.tsx` (SVG region overlays, confidence badges, revision history), `ResultRegisterPage.tsx`, `AdminSecurityPage.tsx`, `ProfileDevicesPage.tsx`

### Dataset Archive Added to Root
- `Testing.zip` (`6,046,634,130` bytes) — Real-world **Tamaulipas Multiple-Choice-Question Exam Image Dataset** containing `5,721` paired `.jpg` + `.txt` files across `42` schools (`School001`–`School042`) and `3` grades (`Grade10`, `Grade11`, `Grade12`).

---

## 2. Architecture Strengths to Preserve
1. **Strict Separation of Recognition vs Grading**: `apps/ocr/` produces `RecognizedAnswer` rows; `apps/evaluations/scoring.py` uses pure deterministic `Decimal` arithmetic locked behind `PUBLISHED` official answer keys, human review confirmation, and student identity verification.
2. **Security & Audit Controls**: No public signup, WebAuthn device trust, Argon2id hashing, encrypted private file storage, HMAC download links, and immutable `AuditLog` entries capturing `previous_score`, `updated_score`, and correction reasons.
3. **All 17 Existing Regression & Security Tests**: Must remain 100% green throughout model training and integration.

---

## 3. Gaps Identified for Real-World `Testing.zip` Adaptation
1. **Image Sheet Upload Support**: Endpoints and validators currently accept only `.pdf` files (`validate_and_scan_pdf_file`); scanned `.jpg`/`.jpeg`/`.png` answer sheets like those in `Testing.zip` cannot currently be uploaded directly without wrapping into PDFs.
2. **Tamaulipas `HOJA DE RESPUESTAS` Template & Orange Dropout Gap**: Current OMR contour discovery (`processor.py`) assumes dark-bordered black circles on 1- or 2-column grids (`A–D` / `A–E`). Real `Testing.zip` forms use a 3-column (`90` or `100` questions) printed **orange/amber dropout bubble template** enclosed inside an outer thick black rectangular border (sometimes accompanied by a wide white scanner margin at `6793x4395` or downscaled `2550x3300`).
3. **Model Calibration on Real Empirical Data**: Current classifier rules and logistic parameters (`classifier.py`) were tuned/verified on clean synthetic sheets, not empirically trained and validated on the `535,020` labeled real student answers in `Testing.zip`.
