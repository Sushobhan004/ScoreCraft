# Final Untouched Test Evaluation Report

This report records the **strictly single-pass evaluation** on the **untouched final Test set** (`n = 837` sheets, `78,300` questions across `829` distinct student ID groups) executed via [tam_evaluate.py](file:///c:/Users/SUSHABHAN/Pictures/Saved%20Pictures/cheacker/backend/apps/ocr/tam_evaluate.py) with metrics persisted in [final_test_results.json](file:///c:/Users/SUSHABHAN/Pictures/Saved%20Pictures/cheacker/datasets/processed/final_test_results.json). **No weights, features, or thresholds were modified after viewing Test outputs.**

---

## 1. Overall Test Performance (`n = 837` sheets, `78,300` questions)

| Metric | Production (`HYBRID_ENSEMBLE` Safety-Gated) | Raw Argmax (No Deferral Gate) |
|---|---:|---:|
| **Layout / Grid Match Rate** | **`1.00000`** (`837 / 837`) | **`1.00000`** (`837 / 837`) |
| **Question-Level Exact Match Accuracy** | **`0.99771`** (`78,121 / 78,300`) | **`0.99845`** (`78,179 / 78,300`) |
| **Auto-Accepted Question Accuracy** | **`0.99905`** (`78,072 / 78,146`) | `0.99845` (`78,179 / 78,300`) |
| **Silent Auto-Accepted Errors** | **`74`** (out of `78,146` auto-accepted) | `121` |
| **Exact Zero-Error Sheet Accuracy** | `0.91039` (`762 / 837` sheets) | `0.95221` (`797 / 837` sheets) |
| **Macro Precision** | `0.95941` | `0.95443` |
| **Macro Recall** | `0.98845` | `0.99003` |
| **Macro F1** | **`0.97302`** | `0.97110` |
| **`BLANK` Recall / F1** | `0.97832` / **`0.95188`** | `0.98509` / `0.93928` |
| **`MULTIPLE_MARKS` Recall / F1** | `0.96078` / **`0.89091`** | `0.96078` / `0.89091` |
| **`UNCERTAIN` Routed Count / Rate** | `95` (`0.00121`) | `0` (`0.00000`) |
| **Total Manual Review Rate** (`MULTIPLE_MARKS` + `UNCERTAIN`) | `0.00197` (`154 / 78,300`) | `0.00075` (`59 / 78,300`) |
| **Calibration ECE** | `0.00567` | `0.00532` |

---

## 2. Per-Class Test Metrics (`HYBRID_ENSEMBLE` Safety-Gated)

| Class | Support | TP | FP | FN | Precision | Recall | F1 | FPR | FNR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `A` | `20,213` | `20,177` | `3` | `36` | `0.99985` | `0.99822` | `0.99903` | `0.000052` | `0.001781` |
| `B` | `20,702` | `20,664` | `7` | `38` | `0.99966` | `0.99816` | `0.99891` | `0.000122` | `0.001836` |
| `C` | `19,967` | `19,924` | `1` | `43` | `0.99995` | `0.99785` | `0.99890` | `0.000017` | `0.002154` |
| `D` | `16,629` | `16,585` | `6` | `44` | `0.99964` | `0.99735` | `0.99849` | `0.000097` | `0.002646` |
| `BLANK` (`X`) | `738` | `722` | `57` | `16` | `0.92683` | `0.97832` | `0.95188` | `0.000735` | `0.021680` |
| `MULTIPLE_MARKS` (`M`) | `51` | `49` | `10` | `2` | `0.83051` | `0.96078` | `0.89091` | `0.000128` | `0.039216` |

- **Confusion Matrix Visualization**: Saved at [CONFUSION_MATRIX.png](file:///c:/Users/SUSHABHAN/Pictures/Saved%20Pictures/cheacker/CONFUSION_MATRIX.png).
- Notably, **`MULTIPLE_MARKS` had `0` silent errors** (`49/51` caught directly as `MULTIPLE_MARKS`, and the remaining `2/51` routed safely to `UNCERTAIN`).

---

## 3. Deterministic Evaluation Engine & Damaged Holdout Checks

- **Deterministic Score Calculation Check**: Among **`782`** auto-eligible Test sheets (sheets with zero `UNCERTAIN` or `INVALID_REGION` flags under `_score_question` with `+4 / -1 / 0` and `MultipleSelectionPolicy.INCORRECT`), **`769` (`98.338%`)** matched ground-truth total score identically (`100%` of the `13` score discrepancies correspond strictly to OMR label noise / light-mark differences rather than arithmetic bugs).
- **Damaged Holdout Verification (`4 / 4` physical damage cases caught)**:
  - `School029/Grade11/File0171.jpg`: `border_intact=false`, `occluded_quadrants=["BOTTOM_LEFT"]`, `invalid_region_questions=[26, 27, 28, 29, 30, 31, 32, 33]`
  - `School030/Grade10/File0140.jpg`: `border_intact=false`, `occluded_quadrants=["BOTTOM_RIGHT"]`, `invalid_region_questions=[82, 83, 84, 85, 86, 87, 88, 89, 90]`
  - `School030/Grade11/File0269.jpg`: `border_intact=false`, `occluded_quadrants=["BOTTOM_RIGHT"]`, `invalid_region_questions=[85, 86, 87, 88, 89, 91, 98]`
  - `School030/Grade11/File0053.jpg`: `border_intact=false`, `occluded_quadrants=["BOTTOM_RIGHT"]`, `invalid_region_questions=[92, 93, 94, 95, 96, 97, 98, 99, 100]`
