# Testing Report

## 1. Test Scope & Environment
All tests and benchmarks were executed after the final code edit on the Windows development workspace using `backend\.venv\Scripts\python.exe` (Python `3.12.9`, Django `6.1.3`, OpenCV, PyMuPDF, `pypdf`, ReportLab, `openpyxl`) and Node.js TypeScript/Vite toolchain.
- Private storage during all `pytest` runs is automatically isolated via `tmp_path` (`backend/tests/conftest.py`) so the workspace storage directory is never polluted.
- Note: Host environment does not have external `tesseract` or `paddleocr` binaries installed; tests cover digital text PDFs, OpenCV OMR recognition across 4 template layouts, synthetic distortion robustness, deterministic scoring, API/RBAC security, and streaming upload validation.

## 2. Automated Verification Command Results

| Check | Command | Latest Outcome | Details |
|---|---|---|---|
| Django system check | `backend\.venv\Scripts\python.exe backend\manage.py check` | **PASS** (0 issues) | Verified settings, URLs, and all installed apps after final edits |
| Migrations | `makemigrations documents` + `migrate --noinput` | **PASS** | Applied `documents.0003_recognizedanswer_confidence_tier_and_more` |
| Full pytest suite | `backend\.venv\Scripts\pytest.exe backend\tests -v` | **19 passed, 0 failed, 0 skipped** (`127.14s`) | Covers auth/RBAC, OCR/scoring, registers, bugfixes, 4 rotations, CV edge cases, calibration, `.jpg`/`.png` upload checks, real 90Q/100Q/`Error` Tamaulipas E2E, and 120-sheet benchmark |
| Pyright static type check | `npx --yes pyright backend\apps\ocr\tam_*.py ...` | **0 errors, 0 warnings, 0 informations** | Verified across all 11 modified/added Python backend modules |
| Frontend TypeScript + Vite build | `npm --prefix frontend run build` | **PASS** (`10.78s`) | `tsc -b && vite build`; produced `dist/assets/index-BBgYcY42.css` (`5.68 kB`) and `dist/assets/index-DPOR9fv6.js` (`252.76 kB`) |
| Real-World Test Evaluation | `backend\.venv\Scripts\python.exe backend\apps\ocr\tam_evaluate.py` | **PASS** (`n=837` sheets, `78,300` Qs) | Layout Match `1.00000`, Auto-Accepted Acc `0.99905`, Question Acc `0.99771`, Macro F1 `0.97302`, ECE `0.00567`, Damaged Holdout `4/4` |

## 3. Pytest Suite Coverage Breakdown (`19 passed`)

1. **`tests/test_security_and_auth.py` (4 tests)**
   - Disallowed public signup & Argon2id password hashing verification
   - Admin invitation activation, Virtual FIDO2/WebAuthn key registration/approval, login lifecycle
   - Unfamiliar IP step-up TOTP verification, blocked IP enforcement, header spoof rejection
   - Session revocation, disabled account lockouts, upload/auth rate limits, RBAC boundaries

2. **`tests/test_ocr_and_scoring.py` (3 tests)**
   - Corrupt, extension-spoofed, >10-page, and `/JavaScript` active-content PDF upload rejections & `SecurityAlert` creation
   - End-to-end OMR bubble recognition, manual review/correction, and immutable published answer-key lock
   - Handwritten/digital list parsing (`1 - A`, multi-select, bonus/dropped/section overrides, decimal rounding policies)

3. **`tests/test_students_and_register.py` (1 test)**
   - Student upsert, individual & sequential batch uploads, PostgreSQL serial assignment, Excel (17 columns) & PDF exports, and finalized score revision history

4. **`tests/test_pipeline_and_accuracy.py` (11 tests)**
   - `test_orientation_normalization_all_four_rotations[None|0|1|2]` (4 parametrized rotation tests: `0°`, `90°`, `180°`, `270°`)
   - `test_cv_classifier_handles_faint_partial_crossed_out_tick_blank_multi_and_two_col` (`TWO_COL_OMR_4`, `FIVE_OPT_OMR` E-option, faint pencil marks, half-filled bubbles, `X` crossed-out marks, tick marks, `-4.2°` skew)
   - `test_confidence_calibration_and_missing_question_invalid_region` (missing question flagging `INVALID_REGION` / `INVALID_QUESTION`, monotonic calibration, ECE assertion)
   - `test_streaming_validator_file_checks` (chunked `validate_and_scan_pdf_file` valid + embedded `/JavaScript` rejection)
   - `test_api_bugfixes_crop_validation_cross_exam_and_audit_trail` (`GET /documents/templates`, chunked upload size limit rejection `400 FILE_TOO_LARGE` leaving 0 DB records, `400 VALIDATION_ERROR` on non-integer `/crop` query & invalid option `'Z'`, `400 MARKING_SCHEME_EXAM_MISMATCH`, finalized revision updating `3.000 -> 8.000` with complete `AuditLog` before/after states)
   - `test_image_upload_validation_and_rejection` (`.jpg` spoof rejection `INVALID_FILE_SIGNATURE`, `.txt` extension rejection `INVALID_FILE_EXTENSION`, valid `.png` auto-wrapped to 1-page canonical PDF)
   - `test_tamaulipas_end_to_end_real_test_and_damaged_sheets` (end-to-end API upload & processing of real untouched Test JPGs `File0058.jpg` [`90/90` exact], `File0055.jpg` rotated `90°` via `AUTO` [`100/100` exact including `MULTIPLE_MARKS` `['A', 'D']`], safety gate blocking scoring until manual review confirmation + `+4/-1` finalization, and physical damage holdout `File0171.jpg` flagging `[26..33]` as `INVALID_REGION`)
   - `test_synthetic_120_sheet_dataset_generator_and_accuracy_benchmark` (generates and validates 120 synthetic sheets + independent manifest across all 20 required test categories)
