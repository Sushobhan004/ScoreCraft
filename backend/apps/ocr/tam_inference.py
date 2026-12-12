from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from django.conf import settings

from .classifier import confidence_tier_for
from .tam_grid import (
    COL_OPTION_XS,
    RectifiedSheet,
    compute_grid_coordinates,
    extract_row_bubble_features,
    rectify_tam_sheet,
)
from .tam_trainer import (
    IDX_TO_LABEL,
    decode_rows_vectorized,
    predict_cv_red_dropout_probs,
    predict_ensemble_probs,
    predict_logistic_probs,
    predict_mlp_probs,
)


DEFAULT_WEIGHTS_PATH = Path(__file__).resolve().parent / "model_weights" / "tam_omr_hybrid_v1.json"
_MODEL_LOCK = threading.Lock()
_CACHED_ARTIFACT: dict[str, Any] | None = None
_CACHED_PATH: Path | None = None


@dataclass
class TamRowPrediction:
    question_number: int
    extracted_options: list[str]
    extracted_text: str
    raw_confidence: float
    calibrated_confidence: float
    confidence_tier: str
    detection_status: str
    review_status: str
    review_required: bool
    is_blank: bool
    bounding_box: dict[str, int]
    anomaly_flags: list[str]
    bubble_probs: list[float]


@dataclass
class TamSheetInferenceResult:
    sheet: RectifiedSheet
    predictions: list[TamRowPrediction]
    inferred_total_questions: int


def load_tam_model_artifact(weights_path: Path | None = None) -> dict[str, Any]:
    global _CACHED_ARTIFACT, _CACHED_PATH
    path = weights_path or DEFAULT_WEIGHTS_PATH
    with _MODEL_LOCK:
        if _CACHED_ARTIFACT is not None and _CACHED_PATH == path:
            return _CACHED_ARTIFACT
        if not path.exists():
            raise FileNotFoundError(f"Trained Tamaulipas OMR model artifact not found: {path}")
        _CACHED_ARTIFACT = json.loads(path.read_text(encoding="utf-8"))
        _CACHED_PATH = path
        return _CACHED_ARTIFACT


def _predict_row_probs(artifact: dict[str, Any], X_q: np.ndarray) -> np.ndarray:
    model_obj = artifact["model"]
    mtype = model_obj.get("model_type", "HYBRID_ENSEMBLE")
    if mtype == "HYBRID_ENSEMBLE":
        return predict_ensemble_probs(model_obj, X_q)
    if mtype == "MLP_2LAYER":
        return predict_mlp_probs(model_obj, X_q)
    if mtype == "LOGISTIC_REGRESSION":
        return predict_logistic_probs(model_obj, X_q)
    return predict_cv_red_dropout_probs(X_q)


def is_tamaulipas_sheet(img_bgr: np.ndarray) -> bool:
    """
    Distinguish authentic Tamaulipas orange-dropout 3-column OMR sheets from
    monochrome/custom OMR or text sheets during AUTO template routing.
    """
    if img_bgr is None or img_bgr.ndim != 3 or img_bgr.shape[2] < 3:
        return False

    h, w = img_bgr.shape[:2]
    if min(h, w) < 300:
        return False

    # Monochrome/grayscale images (R == G == B) cannot carry orange dropout ink
    orange_raw = cv2.subtract(img_bgr[:, :, 2], img_bgr[:, :, 0])
    if float(np.percentile(orange_raw, 99.0)) < 16.0:
        return False

    sh = rectify_tam_sheet(img_bgr)
    if sh is None:
        return False

    # Verify strong orange ink inside the 3 canonical column tracks vs center paper
    col_means = []
    for xs in COL_OPTION_XS:
        x0 = max(20, int(xs[0] - 26))
        x1 = min(1180, int(xs[-1] + 26))
        col_means.append(float(sh.orange_map[35:-35, x0:x1].mean()))
    if min(col_means) < 0.8 or float(np.mean(col_means)) < 1.2:
        return False
    if float(np.percentile(sh.orange_map[35:-35, 35:-35], 98.5)) < 16.0:
        return False
    return True


def detect_tam_sheet_from_image(
    img_bgr: np.ndarray,
    *,
    total_questions: int | None = None,
    template_name: str = "AUTO",
    question_offset: int = 0,
    weights_path: Path | None = None,
) -> TamSheetInferenceResult | None:
    """
    Run full Tamaulipas OMR rectification, orange-dropout feature extraction,
    hybrid ML inference, safety gating, and damage/INVALID_REGION detection.
    """
    tname = (template_name or "AUTO").strip().upper()
    expected_q: int | None = None
    if tname == "TAM_3COL_100":
        expected_q = 100
    elif tname == "TAM_3COL_90":
        expected_q = 90

    sheet = rectify_tam_sheet(img_bgr, expected_total_questions=expected_q)
    if sheet is None:
        return None

    artifact = load_tam_model_artifact(weights_path)
    grid = compute_grid_coordinates(sheet, sheet.inferred_total_questions)
    n_q = len(grid)
    if n_q == 0:
        return None

    n_feat = len(artifact.get("feature_names") or range(16))
    X_q = np.zeros((n_q, 4, n_feat), dtype=np.float32)
    vis_arr = np.zeros((n_q,), dtype=np.float32)
    for i, q_spec in enumerate(grid):
        f4, vis = extract_row_bubble_features(sheet, q_spec)
        X_q[i] = f4
        vis_arr[i] = vis

    probs = _predict_row_probs(artifact, X_q)
    thresholds = dict(artifact.get("thresholds") or {})
    preds, confs = decode_rows_vectorized(probs, X_q, vis_arr, **thresholds)

    t_multi = float(thresholds.get("t_multi_2nd", 0.74))
    t_blank = float(thresholds.get("t_blank", 0.32))
    t_erased = float(thresholds.get("t_erased_2nd", 0.35))
    auto_accept_thr = float(getattr(settings, "OCR_AUTO_ACCEPT_THRESHOLD", 0.85))
    letters = ("A", "B", "C", "D")

    contrast_span = float(np.percentile(sheet.gray_ch, 90) - np.percentile(sheet.gray_ch, 0.5))
    is_low_contrast = contrast_span < 110.0

    predictions: list[TamRowPrediction] = []
    max_q = (question_offset + total_questions) if total_questions else None

    for i, q_spec in enumerate(grid):
        q_num = question_offset + int(q_spec["question_number"])
        if max_q is not None and q_num > max_q:
            break

        pred_idx = int(preds[i])
        row_probs = [float(p) for p in probs[i]]
        sorted_p = sorted(row_probs, reverse=True)
        p1, p2 = sorted_p[0], sorted_p[1]
        cal_conf = round(float(max(0.01, min(0.995, float(confs[i])))), 4)
        status = IDX_TO_LABEL[pred_idx]
        flags: list[str] = []
        if is_low_contrast:
            flags.append("LOW_CONTRAST_SCAN")
        if not sheet.border_intact:
            flags.append("BORDER_FRAME_DAMAGED")

        if pred_idx < 4:
            sel = [letters[pred_idx]]
            text = sel[0]
            raw_conf = round(p1, 4)
            is_blank = False
            review_required = cal_conf < auto_accept_thr
            review_status = "NEEDS_REVIEW" if review_required else "AUTO_ACCEPTED"
        elif pred_idx == 4:
            sel = []
            text = "[BLANK]"
            raw_conf = round(max(0.01, 1.0 - p1), 4)
            is_blank = True
            review_required = cal_conf < auto_accept_thr
            review_status = "NEEDS_REVIEW" if review_required else "AUTO_ACCEPTED"
        elif pred_idx == 5:
            sel = [letters[k] for k, pr in enumerate(row_probs) if pr >= t_multi]
            if len(sel) < 2:
                top2 = sorted(range(4), key=lambda k: row_probs[k], reverse=True)[:2]
                sel = [letters[k] for k in sorted(top2)]
            text = ", ".join(sel)
            raw_conf = round(min(p1, p2), 4)
            is_blank = False
            review_required = True
            review_status = "NEEDS_REVIEW"
            flags.append("MULTIPLE_MARKS")
        elif pred_idx == 6:
            involved = [k for k, pr in enumerate(row_probs) if pr >= min(t_blank, 0.25)]
            if not involved:
                involved = [max(range(4), key=lambda k: row_probs[k])]
            sel = [letters[k] for k in sorted(involved)]
            text = ", ".join(sel) if sel else "[UNCERTAIN]"
            raw_conf = round(p1, 4)
            is_blank = False
            review_required = True
            review_status = "NEEDS_REVIEW"
            if p2 >= t_erased:
                flags.append("SUSPECTED_ERASURE_OR_SECONDARY_MARK")
            else:
                flags.append("FAINT_OR_BORDERLINE_MARK")
        else:
            sel = []
            text = "[INVALID_REGION]"
            raw_conf = 0.05
            is_blank = False
            review_required = True
            review_status = "INVALID_QUESTION"
            flags.append("OCCLUDED_OR_DAMAGED_REGION")

        predictions.append(
            TamRowPrediction(
                question_number=q_num,
                extracted_options=sel,
                extracted_text=text,
                raw_confidence=raw_conf,
                calibrated_confidence=cal_conf,
                confidence_tier=confidence_tier_for(cal_conf),
                detection_status=status,
                review_status=review_status,
                review_required=review_required,
                is_blank=is_blank,
                bounding_box=dict(q_spec["bbox"]),
                anomaly_flags=sorted(set(flags)),
                bubble_probs=[round(p, 4) for p in row_probs],
            )
        )

    return TamSheetInferenceResult(
        sheet=sheet,
        predictions=predictions,
        inferred_total_questions=sheet.inferred_total_questions,
    )
