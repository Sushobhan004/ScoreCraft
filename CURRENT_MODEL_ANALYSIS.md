# Current Model & OMR Pipeline Analysis (Phase 1)

## 1. Current Computer Vision & AI/ML Architecture
The current recognition system in `backend/apps/ocr/` does **not** use an uncalibrated black-box LLM or heavy deep network. Instead, it consists of:
1. **Preprocessing (`apps/ocr/preprocessing.py`)**:
   - `correct_perspective`: Canny edge detection (`50, 150`) + `findContours` for outer page quadrilaterals (`0.35..0.96 * page_area`), applying `cv2.warpPerspective` with a `1.6%` inset crop.
   - `detect_and_fix_orientation`: Removes candidate circular contours, measures horizontal vs vertical text-run anisotropy via morphological dilation (`(2,14)` vs `(14,2)`), checks 90°/270° candidates by top/left header ink balance, and flips 180° when bottom/right ink dominates.
   - `deskew_image`: Downsamples page (`<= 520px`), searches `[-8°, +8°]` maximizing Otsu horizontal projection-profile variance.
   - `enhance_gray_for_omr`: Computes `p90 - p0.5` contrast span (`< 110.0` flags `is_low_contrast`) and applies CLAHE (`clipLimit=1.5` or `2.8`).
2. **Bubble Discovery (`apps/ocr/processor.py`)**:
   - `detect_omr_bubbles_from_image`: Uses global grayscale Otsu binary inversion (`THRESH_BINARY_INV | THRESH_OTSU`) with `3x3` morphological opening to discover circular contours (`aspect 0.72..1.38`, `circularity >= 0.68`).
   - Clusters bubbles into rows of `4` or `5` (or 2/3 columns) and uses `_reconstruct_partial_row` to restore missing slots in partially broken rows.
3. **Bubble Classifier & Confidence (`apps/ocr/classifier.py`)**:
   - Computes 6 scalar geometric/photometric features against `row_bg_intensity` (`p85` grayscale): `inner_fill`, `core_darkness`, `quad_variance`, `outer_overflow`, `edge_density`, `dark_stroke_ratio`.
   - Rule-based heuristic classifies bubbles into `SOLID_MARK`, `TICK_MARK`, `CROSSED_OUT`, `PARTIAL_FILL`, `FAINT_MARK`, or `BLANK`, followed by sigmoid confidence calibration (`calibrate_confidence`).
   - Runs a secondary CLAHE enhancement pass whenever `0.62 <= calibrated_confidence < 0.85` (`MEDIUM` tier).

## 2. Diagnostic Failure Analysis on Real `Testing.zip` Sheets
Visual and statistical inspection of `Testing.zip` reveals five concrete reasons why the current contour-only detector cannot achieve high accuracy on `HOJA DE RESPUESTAS` scans as-is:

| Failure Mode | Root Cause in Current Model | Observed Evidence in `Testing.zip` |
|---|---|---|
| **1. Blank bubbles invisible to Otsu contour discovery** | Blank bubbles `(A)(B)(C)(D)` are printed in light **orange/amber ink**; global grayscale Otsu sets threshold between black frame text (`~25`) and orange (`~185`), turning blank rings mostly white (`0` foreground contour). | Sample inspection (`School001/Grade10/File0001`, `School003/Grade10/File0001`): blank circles disappear under global Otsu, while filled bubbles appear solid dark, collapsing row bubble counts below `4`. |
| **2. Two nested thick rectangular borders (`ID:` + Answer Grid)** | Lower answer grid (`90` or `100` questions across 3 columns) and upper `ID:` grid are each enclosed in heavy black borders; `6793x4395` flatbed scans have half the frame blank white (`School030`). | Without isolating and rectifying the lower answer-grid rectangle directly, contour/column indices shift on wide scans and on sheets missing dark blank rings. |
| **3. Color channel interference** | Grayscale luminance blends ink and printed orange/gold letters uniformly (`mean_gray = 246.5`), reducing contrast between light pencil shading and printed letter `A/B/C/D`. | Extracting the **Red channel** suppresses orange form markings (~210–245) while keeping dark graphite/pen marks crisp, while the **Blue/Green/Lab-a*** channels preserve printed circle anchors for template alignment. |
| **4. Printed question labels (`1..100`) & 3-column staggered grids** | `90`-question sheets (`Grade10`/`Grade12`) have `30` rows/col, whereas `100`-question sheets (`Grade11`) have `33 + 33 + 34` rows across the exact same box height. | Fixed pixel heuristics misalign rows unless grid normalization distinguishes 30-row vs 34-row column densities cleanly or uses template detection. |
| **5. Unlearned thresholds vs calibrated multi-feature ML** | Current bubble classifier uses static scalar thresholds (`inner_fill >= 0.58`, `core_darkness >= 0.085`), untested on real pencil smudges, eraser ghosts, diagonal ticks, or varying scan darkness. | Training & calibrating a lightweight multi-feature ML classifier on ~1.5M+ real labeled bubble cells from Train split will adapt cleanly without deep-learning bloat. |

## 3. Dependency & Runtime Constraints
- Available ML/CV packages in `backend/.venv`: `numpy 2.5.5`, `opencv-python-headless 5.1.0.95` (including `cv2.ml`), `pillow 13.0.0`, `onnxruntime 1.32.0`.
- `scikit-learn` and `torch` are **not** installed, and Docker `worker_ocr` enforces read-only rootfs and `2 GB` RAM (`docker-compose.yml`).
- Therefore, **Hybrid Computer Vision Grid/Channel Localization + Calibrated ML Classifier** (pure NumPy/OpenCV inference with versioned JSON model artifact) is the ideal architecture: fast (`< 25 ms/sheet`), interpretable, memory-safe, zero heavy dependencies, and strictly compatible with existing synthetic/text PDF support.
