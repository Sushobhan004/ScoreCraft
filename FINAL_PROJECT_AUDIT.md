# Final Project Audit

## 1. Executive Summary
The Private MCQ Evaluation Platform has been audited and transformed into a modular, deterministic, security-hardened automated MCQ evaluation platform across backend OCR/CV detection, deterministic decimal grading, audit logging, upload streaming/validation, synthetic testing, and reviewer UI workflows.

Every bug identified in Phase 1 ([`BUG_REPORT.md`](BUG_REPORT.md), `BUG-01` through `BUG-16`) has been resolved, and the computer-vision OMR subsystem has been trained, calibrated, and validated on the real-world **5,721-sheet Tamaulipas MCQ dataset (`Testing.zip`)**. The platform passes Django checks, `pyright` (`0 errors`), frontend Vite/TypeScript builds, two synthetic benchmarks (`120` + `100` sheets), and a **19-test automated `pytest` suite** including real end-to-end 90Q/100Q/damaged JPG ingestion.

## 2. Architecture Verification Against Master Prompt Requirements

| Requirement Area | Implementation State | Evidence & Modules |
|---|---|---|
| PDF/Image validation & malware scan | Verified | Chunked SHA-256, bounded size, `.pdf`/`.jpg`/`.jpeg`/`.png` magic signatures, Pillow bomb guard + EXIF transpose + 1-page PDF normalization, active-content threat scan, PyMuPDF + `pypdf` cross-check (`apps/ocr/validator.py`, `apps/common/upload.py`) |
| Page extraction & preprocessing | Verified | Sequential PyMuPDF rendering, 4-point perspective warp (`correct_perspective` + `tam_grid.rectify_tam_sheet`), 0/90/180/270 orientation normalization, projection-variance deskew, CLAHE quality telemetry, orange-ink dropout separation (`apps/ocr/preprocessing.py`, `apps/ocr/tam_grid.py`) |
| Template support | Verified | `AUTO`, `SINGLE_COL_OMR_4`, `TWO_COL_OMR_4`, `FIVE_OPT_OMR`, `TAM_3COL_90`, `TAM_3COL_100`, `HANDWRITTEN_LIST` (`apps/ocr/templates.py`, `GET /api/v1/documents/templates`) |
| Normalized answer classes | Verified | `DetectionStatus`: `A`, `B`, `C`, `D`, `E`, `BLANK`, `MULTIPLE_MARKS`, `UNCERTAIN`, `INVALID_REGION` (`apps/documents/models.py`) |
| Mark discrimination | Verified | Synthetic/monochrome concentric OMR features (`apps/ocr/classifier.py`) + trained 16-feature orange-dropout `HYBRID_ENSEMBLE` ML model (`apps/ocr/tam_trainer.py`, `apps/ocr/tam_inference.py`, `model_weights/tam_omr_hybrid_v1.json`) |
| Confidence & manual review | Verified | Calibrated sigmoid reliability + low-contrast penalty, `HIGH`/`MEDIUM`/`LOW` tiers, secondary enhancement pass, human review gate (`apps/ocr/classifier.py`, `apps/documents/views.py`) |
| Deterministic evaluation | Verified | Pure `Decimal` arithmetic (`apps/evaluations/scoring.py`) strictly decoupled from CV/OCR; LLM/AI never modifies or invents answer keys |
| Immutable audit trail | Verified | PostgreSQL/ORM append-only `AuditLog` capturing `previous_score`, `updated_score`, `detection_status`, and evaluator reason (`apps/evaluations/scoring.py`, `apps/documents/views.py`) |
| Synthetic test suite (100+ PDFs) | Verified | Reproducible 20-category generator with independent pre-render ground-truth manifest (`apps/ocr/dataset_generator.py`) |
| Quantitative benchmark & calibration | Verified | Full accuracy/Precision/Recall/F1/ECE/blank/multi-mark/review-rate measurement harness (`apps/ocr/benchmark.py`) |
| Frontend reviewer & batch UX | Verified | SVG bounding-box region overlays, template picker, batch polling, processing error reporting, revision history (`EvaluationWorkspacePage.tsx`, `SubmissionsPage.tsx`) |

## 3. Resolution Matrix (`BUG-01` to `BUG-16`)

| ID | Summary | Status | Resolution Summary |
|---|---|---|---|
| `BUG-01` | No 90/180/270 orientation normalization | Fixed | Added `_extract_bubble_and_text_stats` + `detect_and_fix_orientation` comparing horizontal vs vertical text runs and header/label ink bands |
| `BUG-02` | No perspective quad warping | Fixed | Added `correct_perspective` using 4-corner border contour warp with outer frame trimming (`1.6%`) so inner contours remain isolated |
| `BUG-03` | No configurable template registry | Fixed | Added `apps/ocr/templates.py`, `UploadedDocument.template_name`, `/api/v1/documents/templates`, and partial-row slot reconstruction |
| `BUG-04` | Weak faint/partial/tick/crossed-out detection | Fixed | Added multi-feature `BubbleFeatures` (`inner_fill`, `core_darkness`, `quad_variance`, `outer_overflow`, `dark_stroke_ratio`) |
| `BUG-05` | Missing normalized `DetectionStatus` & medium pass | Fixed | Added `DetectionStatus`, `confidence_tier`, `review_required`, and secondary CLAHE enhancement pass in `classify_bubble_row` |
| `BUG-06` | Uncalibrated / static confidence assumptions | Verified | Added low-contrast span correction (`p90 - p0.5`), ECE benchmark evaluator (`evaluate_calibration_metrics`), measured `ECE = 0.0821` |
| `BUG-07` | Full PDF buffered in RAM before checks | Fixed | Added chunked streaming into `tempfile.NamedTemporaryFile` with header, size, and SHA-256 verification before reading (`apps/common/upload.py`) |
| `BUG-08` | Duplicated upload/alert code in 4 views | Fixed | Extracted `stream_validate_and_store_pdf` & `delete_storage_key_quietly` shared across all 4 upload endpoints |
| `BUG-09` | Unhandled `ValueError` / empty crop crash | Fixed | Added `_parse_int_param` (`400 VALIDATION_ERROR`) and clamped crop slicing in `DocumentPageCropView` |
| `BUG-10` | Unvalidated options & Q# conflict in correction | Fixed | Restricted options to `A-E`, positive integer check, `409 QUESTION_NUMBER_CONFLICT`, synced `detection_status`/`review_required` |
| `BUG-11` | Cross-exam key/scheme mismatch accepted | Fixed | Added 404 lookups in `EvaluationsListCreateView` and `ANSWER_KEY_EXAM_MISMATCH` / `MARKING_SCHEME_EXAM_MISMATCH` guards in `scoring.py` |
| `BUG-12` | Incomplete revision score audit metadata | Fixed | Enriched `AuditLog` in `revise_finalized_grading_run` and `DocumentAnswerCorrectView` with `previous_total_marks` / `previous_score` and `updated_score` |
| `BUG-13` | Pytest polluting workspace `private_storage/` | Fixed | Added `autouse` `PRIVATE_STORAGE_ROOT` `tmp_path` isolation fixture in `backend/tests/conftest.py` |
| `BUG-14` | No visual region overlays in workspace | Fixed | Added interactive color-coded SVG bounding-box overlays and toggle control on the page viewer (`EvaluationWorkspacePage.tsx`) |
| `BUG-15` | No template selector, batch poll, or error display | Fixed | Added template dropdown, 2s live polling for `QUEUED`/`PROCESSING` batches, and batch/document error boxes |
| `BUG-16` | No 100+ sheet synthetic benchmark or calibration | Fixed | Added `dataset_generator.py`, `benchmark.py`, and `test_pipeline_and_accuracy.py` |

## 4. Security & Operational Posture
- **Authentication & Authorization Preserved**: Argon2id hashing, admin-provisioned invitations, WebAuthn device registration/approval, TOTP recovery, CSRF checks, IP policy step-up, and RBAC boundaries remain intact and tested (`test_security_and_auth.py` — 4/4 passing).
- **Remaining Operational Caveats**:
  1. Neither the native `tesseract` binary nor `paddleocr` is installed in the current Windows host runtime (`pytesseract` Python wrapper is installed). Consequently, handwritten or non-selectable raster text sheets without computer-vision OMR bubbles are safely marked `INVALID_REGION` (`MISSING_QUESTION_OCR_FAILURE`, `review_required=True`) rather than guessed.
  2. On real-world Tamaulipas OMR scans (`FINAL_TEST_REPORT.md`, `n = 837` untouched Test sheets / `78,300` Qs), safety-gated `HYBRID_ENSEMBLE` achieves `99.905%` auto-accepted accuracy and `0.00567` ECE (`0` silent `MULTIPLE_MARKS` errors; `4/4` corner tears caught as `INVALID_REGION`), while routing ambiguous erased/faint rows (`0.197%`) to human review. Remaining mismatches primarily reflect uncleaned pencil-erasure label discrepancies in `Testing.zip` `.txt` ground truth or ultra-sparse (<30% fill) hairline marks.
