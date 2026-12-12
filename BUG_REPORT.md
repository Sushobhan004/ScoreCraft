# BUG REPORT & TECHNICAL GAPS (PHASE 1)

## A. Computer Vision & Answer Detection Gaps
1. **BUG-01 — No 90°/180°/270° Orientation Detection (`apps/ocr/processor.py:91-127`)**
   - `preprocess_page_image` returns `orientation = 0` hardcoded and only deskews angles within `[-15°, +15°]`. Rotated scans (90°, 180°, 270°) produce scrambled or completely undetected question rows.
2. **BUG-02 — No Perspective / Quad Warping (`apps/ocr/processor.py:91-127`)**
   - Perspective-distorted or tilted page scans (missing `getPerspectiveTransform` / `warpPerspective` on page boundary or fiducial markers) cause bubble row alignment to fail.
3. **BUG-03 — No Configurable Template Engine (`apps/ocr/processor.py:292-452`)**
   - `detect_omr_bubbles_from_image` relies purely on heuristic contour clustering for 4-option rows (1 or 2 columns) and breaks on 5-option sheets, 3-column layouts, multi-page grids, missing/partial rows, or non-uniform margin text.
4. **BUG-04 — Weak Detection of Faint Marks, Partial Fills, Tick Marks, and Crossed-Out Answers (`apps/ocr/processor.py:391-435`)**
   - Single binary Otsu fill threshold (`>= 0.48`) misses faint marks (`0.22..0.38`), treats light tick marks as blank, fails to distinguish crossed-out marks (high stroke variance/extension outside the bubble perimeter), and marks everything `< 0.30` blindly as `BLANK`.
5. **BUG-05 — Missing Explicit Normalized Classification Status & Medium-Confidence Fallback (`apps/documents/models.py`, `apps/ocr/processor.py`)**
   - Outputs lack explicit normalized classification labels (`A/B/C/D`, `BLANK`, `MULTIPLE_MARKS`, `UNCERTAIN`, `INVALID_REGION`) and do not execute a secondary image-enhancement / alternative-threshold pass for medium-confidence detections.
6. **BUG-06 — Uncalibrated Confidence Parameters (`apps/ocr/processor.py:50-63`)**
   - Logistic slope/midpoint constants are hand-picked estimates, not calibrated against an empirical benchmark dataset.

## B. Backend API, Input Validation & Memory Safety Bugs
7. **BUG-07 — Full File Loaded into Memory Before Streaming/Temp Handling (`apps/documents/views.py:99`, `apps/students/views.py:258,443`, `apps/exams/views.py:325`)**
   - `uploaded_file.read()` loads entire uploaded payloads into RAM across 4 separate duplicated code paths instead of checking `uploaded_file.size` first and streaming via a secure temporary file with guaranteed cleanup.
8. **BUG-08 — Duplicated PDF Upload & Security Alert Logic**
   - `DocumentsListCreateView`, `AdminAnswerKeysUploadCreateView`, `SubmissionsListCreateView`, and `SubmissionBatchCreateView` duplicate PDF upload validation, alert creation, and storage key generation.
9. **BUG-09 — Unhandled `ValueError` & Empty-Crop Crash in `DocumentPageCropView` (`apps/documents/views.py:265-285`)**
   - Non-integer `question_number` / `x` / `y` / `w` / `h` query parameters raise unhandled `ValueError` (HTTP 500 instead of 400), and out-of-bounds bounding boxes produce an empty `crop` array crashing `cv2.imencode`.
10. **BUG-10 — Unvalidated Option Letters & Question-Number Collision in `DocumentAnswerCorrectView` (`apps/documents/views.py:352-375`)**
    - Arbitrary strings are accepted in `corrected_options` (not restricted to `A-E`), `new_question_number` isn't validated as positive integer, and reassigning `question_number` to an existing row raises unhandled `IntegrityError`.
11. **BUG-11 — Missing Cross-Exam Validation in `EvaluationsListCreateView.post` (`apps/evaluations/views.py:103-107`)**
    - Explicitly passed `answer_key_version_id` or `marking_scheme_id` is not verified to belong to `document.exam_set` / `document.exam`.
12. **BUG-12 — Incomplete Score Audit Metadata on Revision (`apps/evaluations/scoring.py:492-498`)**
    - `AuditLog` for `FINALIZED_EVALUATION_REVISED` omits `before_state={"previous_total_marks": ...}` and evaluator correction summary.
13. **BUG-13 — Tests Write Artifacts to Workspace `private_storage/` (`backend/tests/`)**
    - Pytest runs store generated PDFs/PNGs/XLSX inside `backend/private_storage/` instead of an isolated `tmp_path` directory.

## C. Frontend & UX Gaps
14. **BUG-14 — No Visual Bubble/Region Overlay Highlighting in Evaluation Workspace (`frontend/src/pages/EvaluationWorkspacePage.tsx`)**
    - Reviewers see a static page image and crop, but uncertain/multi-marked/invalid bounding boxes are not highlighted directly on the page preview.
15. **BUG-15 — Missing Processing Error Report Tab, Template Selection, and Live Batch Polling (`frontend/src/pages/SubmissionsPage.tsx`)**
    - Batch upload fetches status only once immediately after submission without auto-refresh/polling for async worker execution; users cannot choose sheet template (`STANDARD_4OPT`, `TWO_COL_OMR`, `HANDWRITTEN_LIST`, etc.) or inspect structured per-document processing error reports.

## D. Testing & Benchmark Gaps
16. **BUG-16 — No 100+ Sheet Synthetic Dataset or Quantitative Accuracy/Calibration Suite**
    - Current test suite has 8 functional tests and no multi-category 100+ PDF benchmark measuring precision, recall, F1, blank accuracy, multiple-mark accuracy, exact-sheet accuracy, ECE, or manual review rate.
