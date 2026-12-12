# Dataset Analysis Report (`Testing.zip`)

## 1. Quantitative Distribution Across Labels, Grades & Schools
- **Total Sheets**: `5,721` (`.jpg` + `.txt` pairs), representing **`5,597` unique images** and `124` exact byte-identical duplicate images.
- **Schools**: `42` institutions (`School001`–`School042`), ranging from `19` sheets (`School010`) to `762` sheets (`School030`).
- **Grades**:
  - `Grade10`: `2,083` sheets (all 90-question 3-column layout, except 1 `'Error'` sheet in `School030`)
  - `Grade11`: `2,052` sheets (100-question 3-column layout, except 3 `'Error'` sheets in `School029`/`School030`)
  - `Grade12`: `1,586` sheets (all 90-question 3-column layout)

### Ground-Truth Question Label Distribution (`535,020` labeled questions across `5,717` non-Error sheets)
| Annotation Token | Count | Share | Verified Pixel Semantics | Mapped Target Class |
|---|---|---|---|---|
| `A` | `138,366` | `25.86%` | Only option `A` bubble shaded | `A` |
| `B` | `142,754` | `26.68%` | Only option `B` bubble shaded | `B` |
| `C` | `136,008` | `25.42%` | Only option `C` bubble shaded | `C` |
| `D` | `113,629` | `21.24%` | Only option `D` bubble shaded | `D` |
| `X` | `3,865` | `0.72%` | All 4 bubbles unmarked (empty/unattempted) | `BLANK` |
| `M` | `398` | `0.07%` | 2 or more bubbles shaded in the same row | `MULTIPLE_MARKS` |
| `Error` (sheet-level) | `4` sheets (`~390` Qs) | — | Physically torn or corner-folded page occluding questions | `INVALID_REGION` / Manual Review |

> Notice severe natural class imbalance at the row level: clean single-choice answers account for `99.20%` of questions, blanks (`X`) account for `0.72%`, and multiple marks (`M`) account for only `0.07%` (`398` examples across all 5,717 valid sheets).

## 2. Photometric & Scanning Characteristics
Sampling 200 stratified sheets across schools shows:
- **Mean Grayscale Intensity**: `244.9 .. 250.6` (mean `246.5`) — bright white paper background with dark foreground borders and student markings.
- **Grayscale Contrast Span (`p90 - p0.5`)**: `195.0 .. 226.0` (mean `203.4`).
- **Red-Channel Dynamic Span (`p90 - p1`)**: `188.0 .. 208.0` (mean `196.3`). Visually, printed empty circles `(A)(B)(C)(D)` use amber/orange dropout ink that nearly disappears in the **Red channel** while pencil and ballpoint pen marks remain strongly absorbent.
- **Resolution & Scan Aspect Variations**:
  - `79.15%` (`4,528`) at `3396 x 4395` (`w/h ≈ 0.773`)
  - `18.97%` (`1,085`) at `2550 x 3300` (`w/h ≈ 0.773`, 300 DPI letter portrait)
  - `1.89%` (`108`) at `6793 x 4395` (`School030` wide flatbed scan with white blank right half)

## 3. Suitability for Supervised Model Training
1. **Does `Testing.zip` provide bubble-level bounding box coordinates?** No. Annotations are question-level discrete labels (`A`, `B`, `C`, `D`, `X`, `M`) paired with whole-sheet JPGs.
2. **Does it still support rigorous supervised ML training?** **Yes**, once deterministic CV grid localization registers the thick black outer answer rectangle cleanly across `(3396x4395)`, `(2550x3300)`, and `(6793x4395)` scans:
   - Every clean single-choice (`A/B/C/D`) and blank (`X`) question on non-duplicate `Train` sheets unambiguously implies all 4 bubble cell labels (`1` for the annotated option letter, `0` for empty letters; `[0,0,0,0]` for `X`). That yields **~1.5+ million labeled bubble regions** in the 70% training split!
   - Multiple-mark rows (`M`, 398 rows) have $\ge 2$ marked bubbles without specifying *which* 2 bubbles, so they are **excluded** from binary bubble-level supervision (never guessing sub-labels!) and used intact for **row-level validation/test evaluation** of `MULTIPLE_MARKS` detection!
   - This makes **Hybrid CV Grid Localization + Trained Multi-Feature ML Classification** strictly superior to blind end-to-end classification or an unnecessary heavy CNN.
