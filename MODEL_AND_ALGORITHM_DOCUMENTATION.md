# Model & Algorithm Documentation

## 1. End-to-End Document & Answer Processing Pipeline

```
PDF/Image Upload -> Validation & Image-to-PDF Normalization -> Page Render -> Perspective Warp
-> Orientation (0/90/180/270) -> Deskew/Rectification -> Template Dispatch
-> Bubble/ML/Text Detection -> 3-Tier Confidence + Safety Gate -> Human Review -> Deterministic Evaluator
```

### Stage 1: Streaming Security & Structural Validation (`apps/common/upload.py`, `apps/ocr/validator.py`)
1. Extension (`.pdf`, `.jpg`, `.jpeg`, `.png`) and `declared_size <= MAX_UPLOAD_SIZE_BYTES` (`20 MB`) are checked prior to spooling chunks.
2. Incoming multipart chunks stream into a bounded `tempfile.NamedTemporaryFile` (always unlinked in `finally:`) while incrementally computing `SHA-256` and verifying magic bytes (`%PDF-` for PDFs, `\xff\xd8\xff` for JPEG, `\x89PNG\r\n\x1a\n` for PNG).
3. Uploaded JPEG/PNG scans are validated by Pillow under `MAX_IMAGE_PIXELS = 80,000,000` (decompression-bomb guard), EXIF-transposed to upright RGB, wrapped into a canonical 1-page PDF at `OCR_RENDER_DPI`, and structurally checked by PyMuPDF + `pypdf`.
4. `.pdf` files are scanned across 64KB windows for active threats (`/JavaScript`, `/JS`, `/Launch`, `/EmbeddedFile`, `/OpenAction`, `/SubmitForm`, `/RichMedia`, `/AA`), triggering `SecurityAlert` entries on rejection, and independently verified via `pymupdf.open` and `pypdf.PdfReader(..., strict=False)` against `1 <= page_count <= MAX_PDF_PAGES` (`10`).

### Stage 2: Page Rendering & Geometric Preprocessing (`apps/ocr/preprocessing.py`)
Each page is rendered once at `OCR_RENDER_DPI` (`200 DPI`) and released immediately after BGR conversion:
1. **`correct_perspective`**: Finds largest quadrilateral Canny/dilated contours spanning `35%..96%` of page area; if noticeably tilted (`top_tilt >= 6px` or `left_tilt >= 6px` or trapezoid width diff `>= 10px`), applies `cv2.getPerspectiveTransform` + `cv2.warpPerspective` and crops a `1.6%` outer frame margin so outer border ink never coalesces with page bubbles.
2. **`detect_and_fix_orientation`**:
   - Uses Tesseract OSD if available on the host; otherwise runs `_extract_bubble_and_text_stats`.
   - Masks out circular candidate contours and measures horizontal vs vertical morphological text-run anisotropy (`dilate(2,14)` vs `dilate(14,2)`). If vertical runs dominate (`v_score > 1.25 * h_score`), evaluates both `90° CW` and `90° CCW` rotations and picks the orientation maximizing `(top_ink - bot_ink) + 0.6 * (left_ink - right_ink)`.
   - Detects `180°` upside-down scans via bottom-vs-top and right-vs-left non-bubble ink asymmetry.
3. **`deskew_image`**: Downsamples to `<= 520px`, binarizes with Otsu, and searches rotations `[-8.0°, +8.0°]` (`0.8°` coarse, `0.2°` fine) maximizing horizontal projection-profile variance $\text{Var}(\sum_x I_{y,x})$, applying `cv2.warpAffine` when peak variance exceeds `0°` by `> 4%` and `|angle| >= 0.45°`.
4. **`enhance_gray_for_omr`**: Computes background-to-ink contrast span using $\text{percentile}(90) - \text{percentile}(0.5)$ (`< 110.0` sets `is_low_contrast = True`) and produces a denoised CLAHE-enhanced grayscale image for secondary passes.

### Stage 3: Template-Aware Grid & Text Extraction (`apps/ocr/templates.py`, `apps/ocr/processor.py`, `apps/ocr/tam_grid.py`)
- Supported templates: `AUTO`, `SINGLE_COL_OMR_4`, `TWO_COL_OMR_4`, `FIVE_OPT_OMR`, `TAM_3COL_90`, `TAM_3COL_100`, `HANDWRITTEN_LIST`.
- **Tamaulipas Real-World OMR Pipeline (`tam_grid.py`, `tam_inference.py`, `tam_omr_hybrid_v1.json`)**:
  - Activated when `TAM_3COL_90` or `TAM_3COL_100` is selected, or automatically under `AUTO` when `is_tamaulipas_sheet` detects orange-dropout ink tracks `(R - B) > 16` across the 3 canonical column bands.
  - `rectify_tam_sheet` locates the lower black rectangular Answer Frame (splitting ID-header-to-frame handwriting fusions when `bh/bw > 1.92` via full-width horizontal border bar detection), repairs broken corner quads, auto-rotates `0/90/180/270`, warps into canonical `1200 x 1600` coordinates, and classifies `90` (`30x3`) vs `100` (`33+33+34`) via comb periodicity and row-34 ink checks.
  - Extracts `16` per-bubble features per `(A, B, C, D)` slot (`red_core_darkness` dropping out amber/orange bubble ink, `red_inner_fill`, `gray_core_darkness`, `blue_inner_fill`, `rim_to_core_ratio`, strict/mid/faint pixel ratios, `quad_variance`, `orange_suppression`, within-row Z-scores/differences/ratios, and `row_blank_signal`) plus structural cell visibility for corner tear detection.
  - Infers bubble mark probabilities using the trained `HYBRID_ENSEMBLE` (`0.65 * MLP_2LAYER + 0.35 * LOGISTIC_REGRESSION`) and decodes each row with safety gating (`t_blank=0.32`, `t_single_hi=0.72`, `t_margin=0.16`, `t_multi_2nd=0.74`, `t_erased_2nd=0.35`, and `visibility < 0.025 -> INVALID_REGION`).
- For standard monochrome OMR sheets, page-wide border contours (`w > 0.72*W, h > 0.72*H`) and `3x3` speckle noise are cleared on a contour-discovery mask (`otsu_inv` opened with `3x3`), circular contours (`0.72 <= aspect <= 1.38`, circularity $\ge 0.68$) are clustered by dominant diameter and horizontal rows.
- For partially obscured rows (e.g., where an oversized `X` cross-out distorts one bubble outside circularity bounds), `_reconstruct_partial_row` uses median X column coordinates and bubble dimensions from intact rows to restore the missing slot bounding box cleanly without shifting subsequent question numbers.
- For text/digital scripts, `parse_answer_lines_text` extracts `Q# - Opt` patterns, blank dash patterns (`Q# -`), multi-select tokens, and ambiguity markers (`/`, `?`, `*`, `~~`, `->`), flagging out-of-range or duplicate question numbers. If `tesseract` and `paddleocr` are unavailable and PDF text extraction is empty, unmapped questions are explicitly recorded as `INVALID_REGION` / `INVALID_QUESTION`.

### Stage 4: Multi-Feature Bubble Classification (`apps/ocr/classifier.py`)
Each bubble `(x, y, bw, bh)` yields 6 quantitative features against `row_bg_intensity` (row 85th percentile):
1. **`inner_fill`**: Binary foreground ratio inside concentric `0.34 * min(bw, bh)` inner circle mask.
2. **`core_darkness`**: Background-normalized darkness `(row_bg - inner_mean) / row_bg` (critical for faint gray marks missed by global Otsu).
3. **`quad_variance`**: Max minus min quadrant fill inside `inner_mask` (detects half-filled/partial bubbles).
4. **`outer_overflow`**: Foreground ratio in an annulus outside the bubble rim (detects `X` cross-outs & strike-throughs).
5. **`edge_density`**: Interior Canny edge density.
6. **`dark_stroke_ratio`**: Ratio of inner pixels darker than `max(35, 0.50 * row_bg)` (distinguishes crisp dark pen tick strokes from washed light gray pencil smudges).

Decision mapping (`_classify_single_bubble` & `classify_bubble_row`):
- **Crossed-out / Partial / Faint marks** -> `detection_status = "UNCERTAIN"`, `review_status = "NEEDS_REVIEW"`, `review_required = True`.
- **Multiple dark/tick marks in one row** -> `detection_status = "MULTIPLE_MARKS"`, `extracted_options = [...]`, `review_status = "NEEDS_REVIEW"`, `review_required = True`.
- **Single clear solid or tick mark** -> `detection_status = "A".."E"`, with `TICK_MARK` flagged and routed through `MEDIUM`-tier confidence & secondary pass when below auto-accept threshold (`0.85`).
- **Unmarked row** -> `detection_status = "BLANK"`, `extracted_options = []`, `is_blank = True`.
- **Medium-confidence tier (`0.62 <= calibrated_confidence < 0.85`)**: Runs a secondary evaluation pass on the CLAHE-enhanced image (`enhanced_gray`, `enhanced_bin`) before finalizing row telemetry.

### Stage 5: Confidence Calibration
Raw classification strength $r \in [0, 1]$ (with `-0.08` penalty when `is_low_contrast=True`) maps via method-specific logistic calibration:
$$P_{\text{cal}} = \frac{1}{1 + \exp(-k \cdot (r - m))}$$
bounded to `[0.01, 0.995]`, with $(k=5.8, m=0.48)$ for `OMR_BUBBLE`, $(5.5, 0.50)$ for `PRINTED_OCR`, and $(6.0, 0.55)$ for `HANDWRITING_OCR`. Empirical calibration error is measured via 5-bin `evaluate_calibration_metrics`.

## 2. Deterministic Grading Engine (`apps/evaluations/scoring.py`)
Evaluation never invokes any AI or probabilistic model:
- Enforces `document.exam == marking_scheme.exam`, `document.exam_set == answer_key_version.exam_set`, `answer_key_version.status == PUBLISHED`, student identity confirmation, and zero remaining `NEEDS_REVIEW` or `INVALID_QUESTION` rows.
- Computes marks per question using Python `Decimal` precision supporting per-section/per-question `QuestionMarkingOverride`, multiple valid answer sets, dropped question policies (`EXCLUDE`, `FULL_MARKS_ALL`, `FULL_MARKS_ATTEMPTED`), bonus questions, and `MultipleSelectionPolicy` (`INCORRECT`, `ALL_OR_NOTHING`, `PARTIAL_CREDIT`, `ANY_CORRECT`).
- Recomputes and archives previous snapshots cleanly in `GradingRunRevision` and append-only `AuditLog` entries whenever authorized reviewers amend finalized answers.
