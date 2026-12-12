# File-by-File Change Log

## Backend — New Modules & Migrations

1. **`backend/apps/ocr/templates.py`**
   - Defines immutable `SheetTemplate` configuration and the `TEMPLATES` registry (`AUTO`, `SINGLE_COL_OMR_4`, `TWO_COL_OMR_4`, `FIVE_OPT_OMR`, `TAM_3COL_90`, `TAM_3COL_100`, `HANDWRITTEN_LIST`) plus `get_template()` and `list_template_choices()`.

2. **`backend/apps/ocr/tam_dataset.py`, `tam_grid.py`, `tam_trainer.py`, `tam_evaluate.py`, `tam_inference.py`** *(Added for `Testing.zip`)*
   - `tam_dataset.py`: Parses and validates all `5,721` `.jpg`/`.txt` pairs from `Testing.zip` into `datasets/tamaulipas_omr/`, deduplicates `124` exact SHA-256 duplicates, isolates the `4` `'Error'` damaged holdouts, and builds leak-free ID-grouped `train` (`3,918`), `val` (`838`), and `test` (`837`) splits in `datasets/processed/split_manifest.json`.
   - `tam_grid.py`: Perspective-rectifies Tamaulipas sheets to `1200x1600` (splitting ID-header fusions cleanly), normalizes `0/90/180/270` rotations, classifies `90` vs `100` question layouts, performs orange-dropout symmetric peak registration (`R - B > 16`), and extracts `16` engineered bubble + row-contrast features plus `visibility` cell integrity checks.
   - `tam_trainer.py`: Applies train-only photometric jitter augmentations (`+240` sheets / `+89,712` bubbles), trains `LOGISTIC_REGRESSION` and `MLP_2LAYER`, selects `HYBRID_ENSEMBLE` (`0.65 * MLP + 0.35 * LR`), calibrates safety thresholds (`t_blank=0.32`, `t_single_hi=0.72`, `t_margin=0.16`, `t_multi_2nd=0.74`, `t_erased_2nd=0.35`), and persists [tam_omr_hybrid_v1.json](backend/apps/ocr/model_weights/tam_omr_hybrid_v1.json).
   - `tam_evaluate.py`: Single-pass untouched Test evaluator rendering [CONFUSION_MATRIX.png](CONFUSION_MATRIX.png), `final_test_results.json`, cropped error inspection images (`test_errors/`), deterministic `+4/-1` scoring checks, and damaged holdout verification.
   - `tam_inference.py`: Thread-safe production inference singleton exposing `is_tamaulipas_sheet` (orange-ink gate for `AUTO` routing) and `detect_tam_sheet_from_image` for `processor.py`.

2. **`backend/apps/ocr/preprocessing.py`**
   - `order_quad_points` & `correct_perspective`: Detects outer rectangular page/frame contours and applies 4-point homography (`cv2.warpPerspective`) with `1.6%` outer-stroke border trimming.
   - `_extract_bubble_and_text_stats` & `detect_and_fix_orientation`: Computes non-bubble horizontal vs vertical text-run anisotropy (`h_score` vs `v_score`) and header/label ink distribution to detect and normalize `0°`, `90°`, `180°`, and `270°` rotations (with optional Tesseract OSD).
   - `deskew_image`: Uses downsampled horizontal projection-profile variance maximization across `[-8°, +8°]` with fine `0.2°` refinement to correct scanner tilt without `minAreaRect` axis ambiguity.
   - `enhance_gray_for_omr` & `preprocess_page_image`: Measures paper-to-ink contrast span (`p90 - p0.5`) so clean white sparse sheets are not misclassified as low-contrast, and returns `(processed_bgr, skew_angle, orientation_degrees, meta)`.

3. **`backend/apps/ocr/classifier.py`**
   - Defines `BubbleFeatures` (`inner_fill`, `core_darkness`, `quad_variance`, `outer_overflow`, `edge_density`, `dark_stroke_ratio`) and `ClassifiedRow`.
   - `_classify_single_bubble`: Classifies each candidate bubble into `SOLID_MARK`, `TICK_MARK`, `CROSSED_OUT`, `PARTIAL_FILL`, `FAINT_MARK`, or `BLANK`.
   - `classify_bubble_row`: Produces normalized `detection_status`, anomaly flags, 3-tier `confidence_tier` (`HIGH`, `MEDIUM`, `LOW`), and runs a secondary CLAHE+Otsu enhancement pass for borderline `MEDIUM`-tier detections.
   - `calibrate_confidence`, `confidence_tier_for`, `evaluate_calibration_metrics`: Sigmoid calibration with low-contrast penalty and binned Expected Calibration Error (ECE).

4. **`backend/apps/common/upload.py`**
   - Centralizes `validate_template_name`, `delete_storage_key_quietly`, and `stream_validate_and_store_pdf` supporting `.pdf`, `.jpg`, `.jpeg`, and `.png` via chunked SHA-256 hashing, magic-byte validation, Pillow/EXIF image verification, canonical 1-page PDF normalization, and bounded temporary file cleanup prior to encrypted storage.

5. **`backend/apps/documents/migrations/0003_recognizedanswer_confidence_tier_and_more.py`**
   - Django migration adding `UploadedDocument.template_name` and `RecognizedAnswer.{detection_status, confidence_tier, review_required}`.

6. **`backend/apps/ocr/dataset_generator.py`**
   - Standalone & library synthetic generator (`generate_synthetic_dataset`) creating `>= 100` (default `120`) PDFs spanning all 20 required scenarios plus an independently derived `manifest.json`.

7. **`backend/apps/ocr/benchmark.py`**
   - Automated benchmark runner (`run_benchmark`) evaluating `process_pdf_pages` and `validate_and_scan_pdf` against `manifest.json`, computing question accuracy, precision, recall, F1, blank accuracy, multiple-mark accuracy, exact-sheet accuracy, clean score accuracy, uncertainty detection performance, manual review rate, secondary-pass invocations, and ECE.

8. **`backend/tests/conftest.py` & `backend/tests/test_pipeline_and_accuracy.py`**
   - Isolates `PRIVATE_STORAGE_ROOT` to `tmp_path` for all tests (`conftest.py`).
   - Covers all 4 rotations (`0/90/180/270`), CV mark edge cases, 2-column & 5-option layouts, confidence calibration/ECE, missing questions (`INVALID_REGION`), streaming file validation, API bugfixes (crop validation, invalid options, cross-exam mismatch, enriched `AuditLog`), direct `.jpg`/`.png` upload validation & canonical conversion, end-to-end 90Q/100Q Tamaulipas real Test sheets + manual review gate + deterministic scoring + `Error` corner-tear `INVALID_REGION` checks, and the 120-sheet synthetic benchmark.

## Backend — Modified Modules

1. **`backend/apps/documents/models.py`**
   - Added `DetectionStatus` (`A`, `B`, `C`, `D`, `E`, `BLANK`, `MULTIPLE_MARKS`, `UNCERTAIN`, `INVALID_REGION`), `UploadedDocument.template_name`, and `RecognizedAnswer.{detection_status, confidence_tier, review_required}`.

2. **`backend/apps/ocr/processor.py`**
   - Integrated `preprocessing.py`, `templates.py`, `classifier.py`, and `tam_inference.py`.
   - Routes `TAM_3COL_90`, `TAM_3COL_100`, and `AUTO`-detected Tamaulipas orange-dropout sheets directly to `detect_tam_sheet_from_image` using canonical `1200x1600` warped pages so bounding boxes and crops align 1:1.
   - Added `BLANK_DASH_LINE_RE` support (`"2 -"` in text lists), outer page-border contour suppression, morphological speckle filtering (`MORPH_OPEN`), partial-row missing bubble slot reconstruction (`_reconstruct_partial_row`) for crossed-out bubbles, `secondary_pass_used` telemetry, and `INVALID_REGION` synthesis for missing question rows.

3. **`backend/apps/ocr/tasks.py`**
   - Passes `template_name` into `process_pdf_pages`, validates stored canonical PDFs cleanly for both `.pdf` and converted `.jpg`/`.jpeg`/`.png` uploads, and stores `detection_status`, `confidence_tier`, and `review_required` on persisted `RecognizedAnswer` rows.

4. **`backend/apps/ocr/validator.py`**
   - Refactored shared validation primitives (`_validate_filename_and_size`, `_scan_chunk_for_threats`, `_validate_structural_pdf`) and added chunked `validate_and_scan_pdf_file`, `validate_image_signature`, and `convert_validated_image_file_to_pdf` (`MAX_IMAGE_PIXELS = 80_000_000`, EXIF orientation normalization, canonical 1-page PDF embedding) alongside backwards-compatible `validate_and_scan_pdf`.

5. **`backend/apps/documents/views.py` & `backend/apps/documents/urls.py`**
   - Added `DocumentTemplatesListView` (`GET /api/v1/documents/templates`).
   - Refactored `DocumentsListCreateView.post` onto `stream_validate_and_store_pdf` with `template_name` validation and orphan blob cleanup on DB error.
   - Fixed `DocumentPageCropView.get` query parameter validation (`_parse_int_param` -> HTTP `400 VALIDATION_ERROR`) and clamped non-empty image crops.
   - Enhanced `DocumentAnswersView.get` and `DocumentAnswerCorrectView.patch` to validate options (`A-E`), prevent question number collisions (`409`), synchronize `detection_status`/`confidence_tier`/`review_required`, and record `previous_score` & `updated_score` in `AuditLog`.

6. **`backend/apps/exams/views.py` & `backend/apps/students/views.py`**
   - Refactored `AdminAnswerKeysUploadCreateView.post`, `SubmissionsListCreateView.post`, and `SubmissionBatchCreateView.post` to use `stream_validate_and_store_pdf`, `validate_template_name`, and transactional `delete_storage_key_quietly` rollback cleanup.

7. **`backend/apps/evaluations/views.py` & `backend/apps/evaluations/scoring.py`**
   - Added explicit 404 checks for supplied `answer_key_version_id` / `marking_scheme_id` in `EvaluationsListCreateView.post`.
   - Enforced `answer_key_version.exam_set_id == document.exam_set_id` (`ANSWER_KEY_EXAM_MISMATCH`) and `marking_scheme.exam_id == document.exam_id` (`MARKING_SCHEME_EXAM_MISMATCH`) in `evaluate_document`.
   - Enriched `AuditLog` (`FINALIZED_EVALUATION_REVISED`) in `revise_finalized_grading_run` with `before_state={"revision_number": ..., "previous_total_marks": ...}` and `correction_reason`.

## Frontend — Modified Files

1. **`frontend/src/types/api.ts`**
   - Added `SheetTemplateOption` and extended `RecognizedAnswer` with optional `detection_status`, `confidence_tier`, and `review_required`.

2. **`frontend/src/pages/SubmissionsPage.tsx`**
   - Added live `/documents/templates` fetch and `Sheet Layout Template` selectors (`AUTO`, `TAM_3COL_90`, `TAM_3COL_100`, etc.) plus `.pdf,.jpg,.jpeg,.png` acceptance in both individual and batch forms.
   - Added 2-second automatic polling while active batches remain in `QUEUED` or `PROCESSING` state, plus structured per-submission error lists.

3. **`frontend/src/pages/EvaluationWorkspacePage.tsx`**
   - Added interactive click-to-select SVG bounding-box region overlays color-coded by detection/review status (`INVALID_REGION` red, `UNCERTAIN`/`MULTIPLE_MARKS`/`NEEDS_REVIEW` amber, `BLANK` slate, accepted emerald, active blue) with a `Regions` visibility toggle.
   - Displayed processing error banners (`docInfo.error_code` / `error_message`), template name, score percentage, `detection_status`, `confidence_tier` badge, and finalized score revision audit history.
