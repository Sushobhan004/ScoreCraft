# Phased Improvement Plan (Training, Optimization & Integration)

## Objectives
Transform the existing OMR engine using the real **Tamaulipas MCQ Dataset (`Testing.zip`)** while preserving 100% of existing application features, security controls, synthetic benchmark tests, and deterministic grading guarantees.

---

## Phase-by-Phase Execution Plan

### Phase 1 & 2 — Audit & Dataset Verification
- Complete repository and model inspection ([`PROJECT_AUDIT.md`](PROJECT_AUDIT.md), [`CURRENT_MODEL_ANALYSIS.md`](CURRENT_MODEL_ANALYSIS.md)).
- Audit `Testing.zip` without modifying the original archive; verify CRC integrity, paired `.jpg`/`.txt` integrity, label taxonomy (`A/B/C/D`, `X`=blank, `M`=multiple, `'Error'`=occluded), resolutions, and duplicate groups.
- Extract cleanly into git-ignored `datasets/tamaulipas_omr/`.
- Produce `DATASET_STRUCTURE.md`, `DATASET_ANALYSIS.md`, and `DATASET_QUALITY_REPORT.md`.

### Phase 3 — Deterministic Preprocessing Pipeline
- Build a dedicated real-sheet preprocessing & grid normalization module (`apps/ocr/tam_grid.py` / extending `preprocessing.py`):
  1. Locate the lower thick black rectangular answer-grid frame (`w > 0.30*W`, `h > 0.45*H`, ignoring the upper shorter `ID:` box and wide `6793x4395` white flatbed margin).
  2. Apply 4-point contour homography warp (`cv2.warpPerspective`) to canonical rectified `(W_rect=1200, H_rect=1600)` grid space (`INTER_AREA` / `INTER_LINEAR`), normalizing `(3396x4395)`, `(2550x3300)`, and `(6793x4395)` scans uniformly!
  3. Extract **multi-channel representations**: Luminance (`Gray`), **Red channel** (`R` — orange dropout suppressing printed `A/B/C/D` rings), Green/Blue channels, local row background normalization, and adaptive/Otsu masks.
  4. Detect torn/occluded answer regions (`INVALID_REGION` / `'Error'` sheets where lower black frame fails aspect/completeness or row local bubble regions drop to white edge occlusion).
  5. Detect `90`-question vs `100`-question geometry (and support explicit `TAM_3COL_90` / `TAM_3COL_100` / `AUTO` selection) with local peak snapping to handle minor printer/scanner stretch.
- Extract compact preprocessed feature datasets (preserving original raw JPEGs completely untouched).

### Phase 4 — Leak-Free Dataset Splitting
- Deduplicate exact byte-identical image groups (`123` groups across `School001`/`024`, `School002`/`026`, `School005`/`033`) and handle the `3` label-conflicting duplicate pairs explicitly.
- Group by deduplicated image cluster + School/ID relationship so no identical sheet or same-student sheet spans Train, Validation, and Test splits:
  - **70% Train / 15% Validation / 15% Untouched Independent Test** (recording exact SHA-256 checksums, splits, and class balance in a reproducible `datasets/processed/split_manifest.json`).
- Hold out the 4 occluded `'Error'` sheets explicitly for damaged-region validation checks (ensuring they are evaluated cleanly as `INVALID_REGION` without contaminating clean split counts).

### Phase 5 & 6 — Model Selection, Training & Robust Answer Detection
Compare 4 candidate classifiers strictly on **Validation** (never touching Test during model selection/tuning):
1. **Baseline General OMR Detector** (existing `processor.py` prior to `Testing.zip` integration)
2. **Traditional CV Threshold Classifier** (Rectified Grid + Red-channel dropout `core_darkness` + `inner_fill` threshold tuned on Train)
3. **Trained L2-Regularized Logistic Regression (`Hybrid CV + Linear ML`)** on rich per-bubble spatial, multi-channel dropout, relative row-contrast (`z-score` / `rank margin`), core/annulus fill, quadrant variance, and stroke features (`~16–20` features)
4. **Trained Multi-Layer Perceptron (`Hybrid CV + Compact 2-Layer Neural Net`, e.g. 20->32->1 ReLU+Sigmoid trained in vectorized NumPy with L2 & cosine/early stopping on Val + row-level softmax/threshold tuning)**
- **Row-Level Decision Policy (`A`, `B`, `C`, `D`, `BLANK`, `MULTIPLE_MARKS`, `UNCERTAIN`, `INVALID_REGION`)**:
  - Use calibrated per-bubble probabilities $(p_A, p_B, p_C, p_D)$ + margin/sum features trained on clean `(A,B,C,D,X)` Train cells, then tune decision thresholds (`T_marked`, `T_blank`, `T_uncertain_low`, `T_uncertain_high`, `T_margin`, occlusion checks) exclusively on **Validation** (including `'M'` multiple-mark & light-pencil rows!) to classify every question safely without guessing on ambiguous/occluded cases.
  - Export best validated model artifact (`backend/apps/ocr/model_weights/tam_omr_hybrid_v1.json`) with exact config & version metadata.

### Phase 7 — Generalization Stress Testing (Augmentation on Train Only)
- Apply realistic photometric/geometric augmentations (contrast reduction, shadows/illumination gradient, Gaussian noise, slight tilt/blur) **only during optional robustness augmentation / training checks**, never mutating Validation or Final Test images.
- Evaluate robustness across `(3396x4395)`, `(2550x3300)`, `(6793x4395)` flatbed scans, light pencil vs pen sheets, and both `90`-question and `100`-question layouts.

### Phase 8 & 9 — Independent Evaluation & Diagnostics
- Freeze model weights & thresholds, then run **one-shot evaluation on the untouched 15% Test Set**.
- Measure all 12 required metrics (Question Accuracy, Exact-Sheet Accuracy, Macro/Micro Precision, Recall, F1, Blank Detection, Multiple-Mark Detection, FPR, FNR, Confidence Calibration ECE, Final Score Calculation Accuracy, Manual Review Rate).
- Render `CONFUSION_MATRIX.png`, extract visual failure crops for error analysis, and write `TRAINING_REPORT.md`, `VALIDATION_REPORT.md`, `FINAL_TEST_REPORT.md`, and `ERROR_ANALYSIS.md`.
- Note: If Validation reveals clear systematic failures before locking Test, iterate ONLY on Train/Validation before final single-pass Test evaluation.

### Phase 10 & 11 — Application Integration & Verification
- Add templates `TAM_3COL_90` and `TAM_3COL_100` (and automatic frame detection inside `AUTO`!) into `apps/ocr/templates.py`, `processor.py`, and `SubmissionsPage.tsx`.
- Safely support **both PDF uploads AND direct `.jpg`/`.jpeg`/`.png` answer-sheet image uploads** in `apps/ocr/validator.py`, `apps/common/upload.py`, `DocumentsListCreateView`, `SubmissionsListCreateView`, and `SubmissionBatchCreateView` (wrapping validated images cleanly into canonical PDFs in-stream so existing `pymupdf` storage/rendering works seamlessly while STILL rejecting fake `.pdf` uploads!).
- Re-run all 17 existing tests + new regression/integration tests for `Testing.zip` template recognition, image upload, scoring accuracy, and audit trails; verify `manage.py check`, `pyright`, and `vite build`.
