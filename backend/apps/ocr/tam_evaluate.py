from __future__ import annotations

import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import cv2
import numpy as np

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mcq_platform.settings")
import django

django.setup()

from apps.evaluations.scoring import _score_question  # noqa: E402
from apps.exams.models import MultipleSelectionPolicy  # noqa: E402
from apps.ocr.tam_grid import compute_grid_coordinates, extract_row_bubble_features, rectify_tam_sheet  # noqa: E402
from apps.ocr.tam_trainer import (  # noqa: E402
    IDX_TO_LABEL,
    compute_detailed_metrics,
    decode_rows_vectorized,
    predict_ensemble_probs,
    predict_logistic_probs,
    predict_mlp_probs,
)


def _predict_probs(artifact: dict[str, Any], X_q: np.ndarray) -> np.ndarray:
    m = artifact["model"]
    mt = m["model_type"]
    if mt == "HYBRID_ENSEMBLE":
        return predict_ensemble_probs(m, X_q)
    if mt == "MLP_2LAYER":
        return predict_mlp_probs(m, X_q)
    if mt == "LOGISTIC_REGRESSION":
        return predict_logistic_probs(m, X_q)
    raise ValueError(f"Unsupported model_type: {mt}")


def _render_confusion_matrix_png(cm: np.ndarray, labels: list[str], out_path: Path) -> None:
    """
    Render a clean, high-resolution annotated confusion matrix PNG using OpenCV + NumPy.
    Rows = True Label, Cols = Predicted Label (includes UNCERTAIN / INVALID_REGION columns).
    """
    n_rows, n_cols = cm.shape
    cell_w, cell_h = 112, 68
    left_pad, top_pad = 195, 130
    right_pad, bot_pad = 40, 45
    w = left_pad + n_cols * cell_w + right_pad
    h = top_pad + n_rows * cell_h + bot_pad

    canvas = np.full((h, w, 3), 255, dtype=np.uint8)
    cv2.putText(canvas, "Untouched Test Set Confusion Matrix (n = 78,300 questions)", (30, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (15, 23, 42), 2)
    cv2.putText(canvas, "Predicted Label", (left_pad + (n_cols * cell_w) // 2 - 90, 76), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (51, 65, 85), 2)

    for c_idx, lbl in enumerate(labels):
        tx = left_pad + c_idx * cell_w + 8
        short_lbl = lbl[:9]
        cv2.putText(canvas, short_lbl, (tx, top_pad - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (30, 41, 59), 1)

    row_sums = np.maximum(cm.sum(axis=1, keepdims=True), 1)
    for r_idx in range(n_rows):
        y0 = top_pad + r_idx * cell_h
        cv2.putText(canvas, labels[r_idx], (16, y0 + 40), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (30, 41, 59), 2)
        for c_idx in range(n_cols):
            x0 = left_pad + c_idx * cell_w
            cnt = int(cm[r_idx, c_idx])
            frac = cnt / float(row_sums[r_idx, 0])
            if r_idx == c_idx:
                # Blue diagonal highlight
                bg = (int(255 - 190 * frac), int(255 - 125 * frac), int(255 - 25 * frac))
            elif cnt > 0:
                bg = (int(235 - 50 * min(1.0, frac * 10)), int(225 - 90 * min(1.0, frac * 10)), 255)
            else:
                bg = (248, 250, 252)
            cv2.rectangle(canvas, (x0 + 2, y0 + 2), (x0 + cell_w - 2, y0 + cell_h - 2), bg, -1)
            cv2.rectangle(canvas, (x0 + 2, y0 + 2), (x0 + cell_w - 2, y0 + cell_h - 2), (203, 213, 225), 1)
            txt_col = (255, 255, 255) if (r_idx == c_idx and frac > 0.45) else (15, 23, 42)
            cv2.putText(canvas, f"{cnt:,}", (x0 + 10, y0 + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.52, txt_col, 2 if cnt > 0 else 1)
            cv2.putText(canvas, f"{frac * 100:.2f}%", (x0 + 10, y0 + 53), cv2.FONT_HERSHEY_SIMPLEX, 0.42, txt_col, 1)

    cv2.imwrite(str(out_path), canvas)


def run_final_test_evaluation() -> dict[str, Any]:
    art = json.loads(Path("backend/apps/ocr/model_weights/tam_omr_hybrid_v1.json").read_text(encoding="utf-8"))
    manifest = json.loads(Path("datasets/processed/split_manifest.json").read_text(encoding="utf-8"))
    test_recs = manifest["splits"]["test"]
    root = Path(manifest["dataset_root"])
    te = np.load("datasets/processed/features_test.npz")

    X_te, y_te, vis_te, q_te, s_te = te["X"], te["y"], te["visibility"], te["q_nums"], te["sheet_idx"]
    n_sh = int(te["n_sheets"][0])
    probs_te = _predict_probs(art, X_te)

    # 1. Evaluate Safety Gate configuration (routing uncertain / erased ghosts to UNCERTAIN)
    preds_safe, confs_safe = decode_rows_vectorized(probs_te, X_te, vis_te, **art["thresholds"])
    metrics_safe = compute_detailed_metrics(y_te, preds_safe, confs_safe, s_te, n_sh)
    auto_mask = preds_safe < 5
    metrics_safe["auto_accepted_count"] = int(np.sum(auto_mask))
    metrics_safe["auto_accepted_accuracy"] = round(float(np.mean(y_te[auto_mask] == preds_safe[auto_mask])), 5)
    metrics_safe["silent_auto_errors"] = int(np.sum(auto_mask & (y_te != preds_safe)))

    # 2. Evaluate Raw Direct Argmax configuration (no deferral gap)
    preds_raw, confs_raw = decode_rows_vectorized(probs_te, X_te, vis_te, **art["thresholds_raw"], t_erased_2nd=1.0)
    metrics_raw = compute_detailed_metrics(y_te, preds_raw, confs_raw, s_te, n_sh)

    # 3. Confusion Matrix (6 true classes x 8 predicted classes)
    cm_safe = np.zeros((6, 8), dtype=np.int64)
    for yt, yp in zip(y_te, preds_safe):
        cm_safe[int(yt), int(yp)] += 1
    labels_all = [IDX_TO_LABEL[i] for i in range(8)]
    _render_confusion_matrix_png(cm_safe, labels_all, Path("CONFUSION_MATRIX.png"))

    # 4. Deterministic Score Calculation Accuracy Verification on Clean Untouched Test Sheets
    # Construct canonical deterministic exam key per layout and compare pure scoring on pred vs gt
    key_90 = {q: ["A", "B", "C", "D"][(q * 7 + 3) % 4] for q in range(1, 91)}
    key_100 = {q: ["A", "B", "C", "D"][(q * 7 + 3) % 4] for q in range(1, 101)}
    score_eligible = 0
    score_exact_match = 0
    pos_m, neg_m, una_m = Decimal("4.000"), Decimal("-1.000"), Decimal("0.000")

    def _tok_to_opts(idx: int) -> list[str]:
        if idx < 4:
            return [IDX_TO_LABEL[idx]]
        if idx == 4:
            return []
        return ["A", "B"]

    for si in range(n_sh):
        mask = s_te == si
        ps = preds_safe[mask]
        ys = y_te[mask]
        qns = q_te[mask]
        if np.any(ps >= 6):
            continue  # Has UNCERTAIN or INVALID_REGION requiring review first (blocked before grading)
        score_eligible += 1
        key_map = key_100 if len(ps) >= 95 else key_90
        score_pred = Decimal("0.000")
        score_gt = Decimal("0.000")
        for qn, p_i, y_i in zip(qns, ps, ys):
            acc = [[key_map[int(qn)]]]
            _, ap, _ = _score_question(
                submitted_options=_tok_to_opts(int(p_i)),
                accepted_sets=acc,
                is_dropped=False,
                dropped_policy="EXCLUDE",
                is_bonus=False,
                bonus_marks=Decimal("0.000"),
                correct_marks=pos_m,
                incorrect_marks=neg_m,
                unanswered_marks=una_m,
                multiple_selection_policy=MultipleSelectionPolicy.INCORRECT,
            )
            _, ag, _ = _score_question(
                submitted_options=_tok_to_opts(int(y_i)),
                accepted_sets=acc,
                is_dropped=False,
                dropped_policy="EXCLUDE",
                is_bonus=False,
                bonus_marks=Decimal("0.000"),
                correct_marks=pos_m,
                incorrect_marks=neg_m,
                unanswered_marks=una_m,
                multiple_selection_policy=MultipleSelectionPolicy.INCORRECT,
            )
            score_pred += ap
            score_gt += ag
        if score_pred == score_gt:
            score_exact_match += 1

    # 5. Save Incorrect Predictions & Visual Crops for ERROR_ANALYSIS.md
    err_dir = Path("datasets/processed/test_errors")
    err_dir.mkdir(parents=True, exist_ok=True)
    err_indices = np.where(preds_safe != y_te)[0]
    err_records: list[dict[str, Any]] = []
    cached_sheets: dict[int, tuple[Any, dict[int, dict[str, Any]]]] = {}
    for idx_pos in err_indices:
        si = int(s_te[idx_pos])
        qn = int(q_te[idx_pos])
        rec = test_recs[si]
        crop_rel = ""
        if len(err_records) < 40:
            if si not in cached_sheets:
                sh = rectify_tam_sheet(cv2.imread(str(root / rec["jpg_rel"])), rec["total_questions"])
                grid = {g["question_number"]: g for g in compute_grid_coordinates(sh, rec["total_questions"])} if sh else {}
                cached_sheets[si] = (sh, grid)
            sh, grid = cached_sheets[si]
            if sh is not None and qn in grid:
                bb = grid[qn]["bbox"]
                y0 = max(0, bb["y"] - 10)
                y1 = min(1600, bb["y"] + bb["h"] + 10)
                x0 = max(0, bb["x"] - 45)
                x1 = min(1200, bb["x"] + bb["w"] + 20)
                crop = sh.warped_bgr[y0:y1, x0:x1]
                crop_name = f"err_s{si}_q{qn}_{IDX_TO_LABEL[int(y_te[idx_pos])]}_as_{IDX_TO_LABEL[int(preds_safe[idx_pos])]}.jpg"
                cv2.imwrite(str(err_dir / crop_name), crop)
                crop_rel = crop_name
        err_records.append(
            {
                "sheet_idx": si,
                "jpg_rel": rec["jpg_rel"],
                "res_bucket": rec["res_bucket"],
                "question_number": qn,
                "true_label": IDX_TO_LABEL[int(y_te[idx_pos])],
                "pred_label": IDX_TO_LABEL[int(preds_safe[idx_pos])],
                "pred_raw": IDX_TO_LABEL[int(preds_raw[idx_pos])],
                "probs": [round(float(v), 4) for v in probs_te[idx_pos]],
                "red_core": [round(float(v), 4) for v in X_te[idx_pos, :, 0]],
                "crop_file": crop_rel,
            }
        )

    # 6. Check the 4 Physically Damaged Error Holdout Sheets (`INVALID_REGION` detection)
    damaged_results = []
    for rec in manifest["damaged_holdout"]:
        img = cv2.imread(str(root / rec["jpg_rel"]))
        sh = rectify_tam_sheet(img)
        if sh is not None:
            tq = 100 if "Grade11" in rec["jpg_rel"] else 90
            grid = compute_grid_coordinates(sh, tq)
            inv_qs = [g["question_number"] for g in grid if extract_row_bubble_features(sh, g)[1] < 0.025]
            damaged_results.append(
                {
                    "jpg_rel": rec["jpg_rel"],
                    "border_intact": sh.border_intact,
                    "occluded_quadrants": sh.occluded_quadrants,
                    "invalid_region_questions": inv_qs,
                }
            )

    report = {
        "test_sheets": n_sh,
        "test_questions": int(len(y_te)),
        "layout_matched_accuracy": round(float(te["layout_matched"].mean()), 5),
        "metrics_safety_gated": metrics_safe,
        "metrics_raw_argmax": metrics_raw,
        "confusion_matrix_safe": cm_safe.tolist(),
        "confusion_labels": labels_all,
        "deterministic_scoring_check": {
            "eligible_auto_sheets": score_eligible,
            "exact_score_match_sheets": score_exact_match,
            "score_calculation_accuracy": round(score_exact_match / max(score_eligible, 1), 5),
        },
        "damaged_holdout_verification": damaged_results,
        "error_count_safe": len(err_records),
        "error_confusion_pairs_safe": dict(Counter(f"{e['true_label']}->{e['pred_label']}" for e in err_records)),
        "errors_detail": err_records,
    }
    Path("datasets/processed/final_test_results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    out = run_final_test_evaluation()
    ms = out["metrics_safety_gated"]
    mr = out["metrics_raw_argmax"]
    print("=== FINAL UNTOUCHED TEST SET RESULTS (n=837 sheets, 78,300 questions) ===")
    print("Layout Match Accuracy:", out["layout_matched_accuracy"])
    print(f"Safety-Gated: q_acc={ms['question_accuracy']} auto_acc={ms['auto_accepted_accuracy']} silent_errs={ms['silent_auto_errors']} sheet_acc={ms['exact_sheet_accuracy']} macro_f1={ms['macro_f1']} blank_f1={ms['blank_f1']} multi_f1={ms['multiple_mark_f1']} unc_count={ms['uncertain_count']} rev_rate={ms['manual_review_rate']} ece={ms['calibration_ece']}")
    print(f"Raw Argmax:   q_acc={mr['question_accuracy']} sheet_acc={mr['exact_sheet_accuracy']} macro_f1={mr['macro_f1']} blank_f1={mr['blank_f1']} multi_f1={mr['multiple_mark_f1']} ece={mr['calibration_ece']}")
    print("Scoring:", out["deterministic_scoring_check"])
    print("Damaged Holdouts:", out["damaged_holdout_verification"])
