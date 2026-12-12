# IMPLEMENTATION PLAN (PHASE 1)

This plan executes Phases 2 through 10 incrementally, preserving all existing authentication, RBAC, PostgreSQL-first Student Register, and API contracts while fixing every issue in `BUG_REPORT.md`.

## Step 1 — Phase 2 & 3: Modular Answer Detection Engine & Classification (`apps/ocr/`)
- Split `apps/ocr/` cleanly into modular components:
  - `templates.py`: Configurable `SheetTemplate` registry (`AUTO_DETECT`, `SINGLE_COL_OMR_4`, `TWO_COL_OMR_4`, `FIVE_OPT_OMR`, `HANDWRITTEN_LIST`, `PRINTED_KEY`) + fiducial/grid template matching.
  - `preprocessing.py`: Orientation detection (`0°`, `90°`, `180°`, `270°` via projection profile + Hough/header anchor asymmetry + optional Tesseract OSD), perspective correction (4-point contour/corner quad detection & `warpPerspective`), fine deskew, CLAHE contrast normalization, and adaptive noise reduction.
  - `classifier.py`: Multi-feature bubble/mark analyzer extracting:
    - Inner circular fill density,
    - Outer-vs-inner concentric ring contrast (detecting faint pencil vs blank vs smudged),
    - Stroke/edge density & connected-component morphology (detecting tick marks `✓` and crossed-out scribble patterns),
    - Normalized classification status (`A/B/C/D/E`, `BLANK`, `MULTIPLE_MARKS`, `UNCERTAIN`, `INVALID_REGION`) + `review_required` boolean.
  - `processor.py`: Orchestrates page extraction, primary detection, **medium-confidence secondary enhancement pass** (CLAHE + bilateral denoise + morphological closing), confidence calibration, and page-by-page cleanup.
- Add `detection_status`, `review_required`, and `template_name` support on `RecognizedAnswer` / `UploadedDocument` (additive non-breaking migration).

## Step 2 — Phase 4 & 5: Deterministic Evaluation, Calibration & Audit Hardening
- Harden `apps/evaluations/scoring.py`:
  - Validate `answer_key_version` belongs to `document.exam_set` and `marking_scheme` belongs to `document.exam`.
  - Ensure `AuditLog` records `before_state` (`previous_total_marks`, original detection) and `after_state` (`new_total_marks`, corrected answer, action) on corrections and revisions.
  - Provide independent reference verification helper and unit tests for every marking policy.
- Enhance `apps/common/upload.py` (shared streaming PDF upload handler):
  - Check size before buffering, stream `chunks()` to a secure `tempfile.NamedTemporaryFile` (always deleted in `finally`), validate `%PDF-`, scan streams, enforce 10-page limit, and eliminate upload duplication across `documents`, `exams`, and `students`.
- Fix `BUG-09` and `BUG-10` in `apps/documents/views.py`.

## Step 3 — Phase 6 & 7: Synthetic 100+ PDF Dataset Generator & Automated Evaluation Suite
- Build `backend/apps/ocr/dataset_generator.py` (and CLI runner):
  - Generates **120+ deterministic synthetic PDFs** spanning all 20 required categories (perfect fills, varied patterns, blanks, multiple marks, faint marks, partial fills, crossed-out marks, tick marks, multi-DPI resolutions, 90/180/270 rotations, skew, noise, low contrast, non-standard dimensions, missing questions, multi-page sheets, different layouts, wrong student IDs, key mismatch, damaged/corrupt PDFs) + `manifest.json` ground truth recorded independently at generation time.
- Build `backend/apps/ocr/benchmark.py` and comprehensive `pytest` suites:
  - Unit, integration, API, PDF validation, CV pipeline, scoring, security, and end-to-end tests.
  - Measure real precision, recall, F1, question accuracy, blank accuracy, multiple-mark accuracy, exact-sheet accuracy, score accuracy, ECE calibration, and manual review rate.

## Step 4 — Phase 8: Frontend Enhancements (`frontend/src/`)
- Preserve existing clean institutional layout while adding:
  - Visual SVG/CSS bounding-box overlays on `EvaluationWorkspacePage` highlighting `UNCERTAIN`, `MULTIPLE_MARKS`, and `INVALID_REGION` detections directly on the answer sheet preview.
  - Explicit detection status badges, confidence tier indicators (`High` / `Medium` / `Low`), and evaluation percentage display.
  - Sheet template selector (`AUTO`, single-column, two-column, handwritten) in `SubmissionsPage` + automatic batch status polling + structured processing error report drawer/tab.

## Step 5 — Phase 9 & 10: Final Verification & Documentation
- Isolate test `PRIVATE_STORAGE_ROOT` to `tmp_path` so workspace stays clean.
- Run complete `pytest` suite, 120+ synthetic dataset benchmark, `pyright`, `manage.py check`, and `vite build`.
- Generate all 7 required final delivery documents (`FINAL_PROJECT_AUDIT.md`, `FILE_BY_FILE_CHANGES.md`, `MODEL_AND_ALGORITHM_DOCUMENTATION.md`, `TESTING_REPORT.md`, `ACCURACY_REPORT.md`, `DEPLOYMENT_GUIDE.md`, `USER_GUIDE.md`).
