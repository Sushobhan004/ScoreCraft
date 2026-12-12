from __future__ import annotations

import concurrent.futures
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import cv2
import numpy as np

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from apps.ocr.tam_grid import (  # noqa: E402
    FEATURE_NAMES,
    compute_grid_coordinates,
    extract_row_bubble_features,
    rectify_tam_sheet,
)

TOKEN_TO_IDX = {"A": 0, "B": 1, "C": 2, "D": 3, "X": 4, "M": 5}
IDX_TO_LABEL = {0: "A", 1: "B", 2: "C", 3: "D", 4: "BLANK", 5: "MULTIPLE_MARKS", 6: "UNCERTAIN", 7: "INVALID_REGION"}


def _process_single_sheet_worker(args: tuple[int, dict[str, Any], str, bool]) -> tuple[int, dict[str, Any]]:
    s_idx, rec, root_str, augment_photometric = args
    img_path = Path(root_str) / rec["jpg_rel"]
    img = cv2.imread(str(img_path))
    if img is None:
        return s_idx, {"ok": False, "error": "imread_none"}

    if augment_photometric:
        rng = np.random.default_rng(10007 + s_idx)
        alpha = float(rng.uniform(0.75, 1.05))
        beta = float(rng.uniform(-20.0, 14.0))
        noise = rng.normal(0.0, float(rng.uniform(1.5, 5.5)), img.shape).astype(np.float32)
        img = np.clip(img.astype(np.float32) * alpha + beta + noise, 0, 255).astype(np.uint8)

    sh = rectify_tam_sheet(img)
    if sh is None:
        return s_idx, {"ok": False, "error": "rectify_none"}

    tq = rec["total_questions"]
    layout_matched = sh.inferred_total_questions == tq
    grid = compute_grid_coordinates(sh, tq)
    n_q = len(grid)
    feat_mat = np.zeros((n_q, 4, len(FEATURE_NAMES)), dtype=np.float32)
    vis_arr = np.zeros((n_q,), dtype=np.float32)
    lbl_arr = np.zeros((n_q,), dtype=np.uint8)
    q_arr = np.zeros((n_q,), dtype=np.int16)

    for i, q_spec in enumerate(grid):
        f4, vis = extract_row_bubble_features(sh, q_spec)
        feat_mat[i] = f4
        vis_arr[i] = vis
        qn = q_spec["question_number"]
        q_arr[i] = qn
        tok = rec["answers"].get(str(qn), "X")
        lbl_arr[i] = TOKEN_TO_IDX.get(tok, 4)

    return s_idx, {
        "ok": True,
        "features": feat_mat,
        "visibility": vis_arr,
        "labels": lbl_arr,
        "q_nums": q_arr,
        "border_intact": bool(sh.border_intact),
        "layout_matched": bool(layout_matched),
        "inferred_q": int(sh.inferred_total_questions),
        "orientation_deg": int(sh.orientation_deg),
    }


def extract_split_features(
    manifest_path: str | Path = "datasets/processed/split_manifest.json",
    out_dir: str | Path = "datasets/processed",
    splits_to_run: tuple[str, ...] = ("train", "val", "test"),
    max_workers: int = 6,
) -> dict[str, Path]:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    root_str = manifest["dataset_root"]
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    saved: dict[str, Path] = {}

    for sp in splits_to_run:
        cache_p = out_root / f"features_{sp}.npz"
        records = manifest["splits"][sp]
        if cache_p.exists():
            saved[sp] = cache_p
            continue

        t0 = time.time()
        tasks = [(idx, rec, root_str, False) for idx, rec in enumerate(records)]
        results: list[dict[str, Any]] = [{}] * len(records)

        with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as pool:
            for s_idx, payload in pool.map(_process_single_sheet_worker, tasks, chunksize=16):
                results[s_idx] = payload

        xs, ys, vis_l, q_l, s_l = [], [], [], [], []
        border_ok, layout_ok, failed_sheets = [], [], []
        for s_idx, res in enumerate(results):
            if not res.get("ok"):
                failed_sheets.append((s_idx, records[s_idx]["jpg_rel"], res.get("error")))
                continue
            nq = len(res["labels"])
            xs.append(res["features"])
            ys.append(res["labels"])
            vis_l.append(res["visibility"])
            q_l.append(res["q_nums"])
            s_l.append(np.full((nq,), s_idx, dtype=np.int32))
            border_ok.append(res["border_intact"])
            layout_ok.append(res["layout_matched"])

        np.savez(
            cache_p,
            X=np.concatenate(xs, axis=0),
            y=np.concatenate(ys, axis=0),
            visibility=np.concatenate(vis_l, axis=0),
            q_nums=np.concatenate(q_l, axis=0),
            sheet_idx=np.concatenate(s_l, axis=0),
            border_intact=np.array(border_ok, dtype=bool),
            layout_matched=np.array(layout_ok, dtype=bool),
            n_sheets=np.array([len(records)], dtype=np.int32),
            n_failed=np.array([len(failed_sheets)], dtype=np.int32),
        )
        saved[sp] = cache_p
        print(f"[{sp}] extracted sheets={len(records)} questions={sum(len(v) for v in ys)} time={time.time()-t0:.1f}s")

    return saved


def extract_train_augmented_bubbles(
    manifest_path: str | Path = "datasets/processed/split_manifest.json",
    aug_count: int = 240,
    max_workers: int = 6,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Generate realistic photometrically jittered augmentations ONLY from `train` sheets
    (strictly preserving `val` and `test` untouched).
    """
    cache_p = Path("datasets/processed/features_train_aug.npz")
    if cache_p.exists():
        d = np.load(cache_p)
        return d["X_aug"], d["y_aug"], d["w_aug"]

    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    root_str = manifest["dataset_root"]
    train_recs = manifest["splits"]["train"]
    step = max(1, len(train_recs) // aug_count)
    picks = [(idx * step, train_recs[idx * step], root_str, True) for idx in range(min(aug_count, len(train_recs)))]

    xs, ys = [], []
    with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as pool:
        for _, res in pool.map(_process_single_sheet_worker, picks, chunksize=8):
            if res.get("ok"):
                xs.append(res["features"])
                ys.append(res["labels"])

    X_aug_q = np.concatenate(xs, axis=0)
    y_aug_q = np.concatenate(ys, axis=0)
    Xf, yf, wf = build_bubble_training_arrays(X_aug_q, y_aug_q)
    np.savez(cache_p, X_aug=Xf, y_aug=yf, w_aug=wf)
    return Xf, yf, wf


def build_bubble_training_arrays(X_q: np.ndarray, y_q: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Convert question-level (N, 4, F) features and labels (0..3=A..D, 4=X/BLANK, 5=M/MULTI)
    into clean binary bubble supervision ONLY for unambiguous rows (y < 5).
    Upweights positive marked bubbles and blank-row empty bubbles to minimize false alarms on X.
    """
    clean_mask = y_q < 5
    X_clean = X_q[clean_mask]
    y_clean = y_q[clean_mask]
    n_c = len(y_clean)
    y_bub = np.zeros((n_c, 4), dtype=np.float32)
    valid = y_clean < 4
    y_bub[np.arange(n_c)[valid], y_clean[valid]] = 1.0

    # Emphasize true blanks (y_clean == 4) to prevent Z-score noise false positives on empty rows
    row_weight = np.where(y_clean == 4, 2.5, 1.0)[:, None]
    w_mat = np.where(y_bub > 0.5, 3.0, 1.0) * row_weight

    return X_clean.reshape(-1, X_q.shape[-1]), y_bub.reshape(-1), w_mat.reshape(-1).astype(np.float32)


def _sigmoid(z: np.ndarray) -> np.ndarray:
    zc = np.clip(z, -35.0, 35.0)
    return 1.0 / (1.0 + np.exp(-zc))


def train_logistic_model(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    w_tr: np.ndarray,
    l2: float = 1e-3,
    epochs: int = 24,
    lr: float = 0.08,
) -> dict[str, Any]:
    mean = X_tr.mean(axis=0)
    std = np.maximum(X_tr.std(axis=0), 1e-5)
    Xn = (X_tr - mean) / std
    n, d = Xn.shape

    rng = np.random.default_rng(42)
    w = np.zeros((d,), dtype=np.float64)
    b = 0.0
    mw, vw = np.zeros_like(w), np.zeros_like(w)
    mb, vb = 0.0, 0.0
    batch_size = 65536
    step = 0

    for ep in range(epochs):
        perm = rng.permutation(n)
        lr_t = lr * (0.1 + 0.9 * 0.5 * (1.0 + math.cos(math.pi * ep / epochs)))
        for i0 in range(0, n, batch_size):
            idx = perm[i0 : i0 + batch_size]
            xb = Xn[idx].astype(np.float64)
            yb = y_tr[idx].astype(np.float64)
            wb = w_tr[idx].astype(np.float64)
            probs = _sigmoid(xb @ w + b)
            err = (probs - yb) * wb
            grad_w = (xb.T @ err) / wb.sum() + l2 * w
            grad_b = float(err.sum() / wb.sum())

            step += 1
            mw = 0.9 * mw + 0.1 * grad_w
            vw = 0.999 * vw + 0.001 * (grad_w * grad_w)
            mb = 0.9 * mb + 0.1 * grad_b
            vb = 0.999 * vb + 0.001 * (grad_b * grad_b)
            w -= lr_t * (mw / (1.0 - 0.9**step)) / (np.sqrt(vw / (1.0 - 0.999**step)) + 1e-8)
            b -= lr_t * (mb / (1.0 - 0.9**step)) / (math.sqrt(vb / (1.0 - 0.999**step)) + 1e-8)

    return {
        "model_type": "LOGISTIC_REGRESSION",
        "mean": mean.tolist(),
        "std": std.tolist(),
        "weights": w.tolist(),
        "bias": float(b),
    }


def predict_logistic_probs(model: dict[str, Any], X_q: np.ndarray) -> np.ndarray:
    mean = np.array(model["mean"], dtype=np.float32)
    std = np.array(model["std"], dtype=np.float32)
    w = np.array(model["weights"], dtype=np.float32)
    b = float(model["bias"])
    Xn = (X_q.reshape(-1, X_q.shape[-1]) - mean) / std
    return _sigmoid(Xn @ w + b).reshape(X_q.shape[0], X_q.shape[1])


def train_mlp_model(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    w_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    hidden: int = 32,
    l2: float = 2e-4,
    epochs: int = 24,
    lr: float = 0.014,
) -> dict[str, Any]:
    mean = X_tr.mean(axis=0)
    std = np.maximum(X_tr.std(axis=0), 1e-5)
    Xn = ((X_tr - mean) / std).astype(np.float32)
    Xvn = ((X_va - mean) / std).astype(np.float32)
    n, d = Xn.shape

    rng = np.random.default_rng(42)
    W1 = (rng.normal(0.0, math.sqrt(2.0 / d), size=(d, hidden))).astype(np.float32)
    b1 = np.zeros((hidden,), dtype=np.float32)
    W2 = (rng.normal(0.0, math.sqrt(2.0 / hidden), size=(hidden,))).astype(np.float32)
    b2 = np.float32(0.0)

    params = [W1, b1, W2]
    m_acc = [np.zeros_like(p) for p in params]
    v_acc = [np.zeros_like(p) for p in params]
    mb2, vb2 = 0.0, 0.0
    best_val_loss = float("inf")
    best_weights: tuple[Any, ...] = (W1.copy(), b1.copy(), W2.copy(), float(b2))
    batch_size = 65536
    step = 0

    for ep in range(epochs):
        perm = rng.permutation(n)
        lr_t = lr * (0.15 + 0.85 * 0.5 * (1.0 + math.cos(math.pi * ep / epochs)))
        for i0 in range(0, n, batch_size):
            idx = perm[i0 : i0 + batch_size]
            xb = Xn[idx]
            yb = y_tr[idx]
            wb = w_tr[idx]
            wsum = float(wb.sum())

            z1 = xb @ W1 + b1
            h1 = np.maximum(z1, 0.0)
            logits = h1 @ W2 + b2
            probs = _sigmoid(logits)
            dlogits = ((probs - yb) * wb) / wsum

            gW2 = h1.T @ dlogits + l2 * W2
            gb2 = float(dlogits.sum())
            dh1 = np.outer(dlogits, W2)
            dz1 = dh1 * (z1 > 0.0)
            gW1 = xb.T @ dz1 + l2 * W1
            gb1 = dz1.sum(axis=0)

            step += 1
            for p_idx, (p, g) in enumerate(zip(params, (gW1, gb1, gW2))):
                m_acc[p_idx] = 0.9 * m_acc[p_idx] + 0.1 * g
                v_acc[p_idx] = 0.999 * v_acc[p_idx] + 0.001 * (g * g)
                mh = m_acc[p_idx] / (1.0 - 0.9**step)
                vh = v_acc[p_idx] / (1.0 - 0.999**step)
                p -= lr_t * mh / (np.sqrt(vh) + 1e-8)
            mb2 = 0.9 * mb2 + 0.1 * gb2
            vb2 = 0.999 * vb2 + 0.001 * (gb2 * gb2)
            b2 -= np.float32(lr_t * (mb2 / (1.0 - 0.9**step)) / (math.sqrt(vb2 / (1.0 - 0.999**step)) + 1e-8))

        vh1 = np.maximum(Xvn @ W1 + b1, 0.0)
        vp = np.clip(_sigmoid(vh1 @ W2 + b2), 1e-6, 1.0 - 1e-6)
        val_loss = float(-np.mean(y_va * np.log(vp) + (1.0 - y_va) * np.log(1.0 - vp)))
        if val_loss < best_val_loss:
            best_val_loss = val_loss
            best_weights = (W1.copy(), b1.copy(), W2.copy(), float(b2))

    bW1, bb1, bW2, bb2 = best_weights
    return {
        "model_type": "MLP_2LAYER",
        "hidden": hidden,
        "best_val_bce": round(best_val_loss, 6),
        "mean": mean.tolist(),
        "std": std.tolist(),
        "W1": bW1.tolist(),
        "b1": bb1.tolist(),
        "W2": bW2.tolist(),
        "b2": float(bb2),
    }


def predict_mlp_probs(model: dict[str, Any], X_q: np.ndarray) -> np.ndarray:
    mean = np.array(model["mean"], dtype=np.float32)
    std = np.array(model["std"], dtype=np.float32)
    W1 = np.array(model["W1"], dtype=np.float32)
    b1 = np.array(model["b1"], dtype=np.float32)
    W2 = np.array(model["W2"], dtype=np.float32)
    b2 = float(model["b2"])
    Xn = (X_q.reshape(-1, X_q.shape[-1]) - mean) / std
    h1 = np.maximum(Xn @ W1 + b1, 0.0)
    return _sigmoid(h1 @ W2 + b2).reshape(X_q.shape[0], X_q.shape[1])


def predict_ensemble_probs(model: dict[str, Any], X_q: np.ndarray) -> np.ndarray:
    w_mlp = float(model.get("mlp_weight", 0.65))
    return w_mlp * predict_mlp_probs(model["mlp"], X_q) + (1.0 - w_mlp) * predict_logistic_probs(model["logistic"], X_q)


def predict_cv_red_dropout_probs(X_q: np.ndarray) -> np.ndarray:
    red_dark = X_q[:, :, 0]
    dark_mid = X_q[:, :, 6]
    diff_min = X_q[:, :, 12]
    score = 0.55 * red_dark + 0.25 * dark_mid + 0.65 * np.maximum(0.0, diff_min)
    return _sigmoid((score - 0.22) * 14.0)


def decode_rows_vectorized(
    probs: np.ndarray,
    X_q: np.ndarray | None = None,
    visibility: np.ndarray | None = None,
    t_blank: float = 0.32,
    t_multi_2nd: float = 0.74,
    t_single_hi: float = 0.72,
    t_margin: float = 0.16,
    t_abs_blank: float = 0.0,
    t_erased_2nd: float = 0.35,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Classify each row into:
      0..3: A..D | 4: BLANK | 5: MULTIPLE_MARKS | 6: UNCERTAIN | 7: INVALID_REGION
    Routes borderline marks ([t_blank..t_single_hi]) and suspected erased second
    marks ([t_erased_2nd..t_multi_2nd]) to UNCERTAIN instead of guessing silently.
    """
    order = np.argsort(-probs, axis=1)
    p1 = probs[np.arange(len(probs)), order[:, 0]]
    p2 = probs[np.arange(len(probs)), order[:, 1]]
    top_idx = order[:, 0]

    preds = np.full((len(probs),), 6, dtype=np.uint8)
    confs = np.maximum(p1, 1.0 - p1).astype(np.float32)

    abs_blank = np.zeros((len(probs),), dtype=bool)
    if X_q is not None and t_abs_blank > 0.0:
        max_red = X_q[:, :, 0].max(axis=1)
        abs_blank = max_red < t_abs_blank

    is_blank = (p1 <= t_blank) | (abs_blank & (p1 < 0.72))
    is_multi = (~is_blank) & (p2 >= t_multi_2nd)
    has_ghost_2nd = p2 >= t_erased_2nd if t_erased_2nd < t_multi_2nd else np.zeros((len(probs),), dtype=bool)
    is_single = (~is_blank) & (~is_multi) & (~has_ghost_2nd) & (p1 >= t_single_hi) & ((p1 - p2) >= t_margin)

    preds[is_blank] = 4
    confs[is_blank] = 1.0 - np.where(abs_blank[is_blank], np.minimum(p1[is_blank], 0.08), p1[is_blank])
    preds[is_multi] = 5
    confs[is_multi] = np.minimum(p1[is_multi], p2[is_multi])
    preds[is_single] = top_idx[is_single].astype(np.uint8)
    confs[is_single] = np.clip(p1[is_single] * (1.0 - 0.5 * p2[is_single]), 0.5, 0.995)
    confs[preds == 6] = np.clip(0.5 - np.abs(p1[preds == 6] - t_single_hi) * 0.5, 0.15, 0.72)

    if visibility is not None:
        inv_mask = visibility < 0.025
        preds[inv_mask] = 7
        confs[inv_mask] = 0.05

    return preds, confs


def compute_detailed_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    confs: np.ndarray,
    sheet_idx: np.ndarray,
    n_sheets: int,
) -> dict[str, Any]:
    total = int(len(y_true))
    q_acc = float(np.mean(y_true == y_pred)) if total else 0.0

    mismatch_per_sheet = np.bincount(sheet_idx[y_true != y_pred], minlength=n_sheets)
    present_sheets = np.bincount(sheet_idx, minlength=n_sheets) > 0
    exact_sheets = int(np.sum((mismatch_per_sheet == 0) & present_sheets))
    valid_sheets = int(np.sum(present_sheets))
    sheet_acc = exact_sheets / valid_sheets if valid_sheets else 0.0

    per_class: dict[str, Any] = {}
    f1s, precs, recs, fprs, fnrs = [], [], [], [], []
    for c_idx in range(6):
        name = IDX_TO_LABEL[c_idx]
        supp = int(np.sum(y_true == c_idx))
        tp = int(np.sum((y_true == c_idx) & (y_pred == c_idx)))
        fp = int(np.sum((y_true != c_idx) & (y_pred == c_idx)))
        fn = int(np.sum((y_true == c_idx) & (y_pred != c_idx)))
        tn = total - tp - fp - fn
        p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * p * r) / (p + r) if (p + r) > 0 else 0.0
        fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
        fnr = fn / (fn + tp) if (fn + tp) > 0 else 0.0
        per_class[name] = {
            "support": supp,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(p, 5),
            "recall": round(r, 5),
            "f1": round(f1, 5),
            "fpr": round(fpr, 6),
            "fnr": round(fnr, 6),
        }
        if supp > 0:
            precs.append(p)
            recs.append(r)
            f1s.append(f1)
            fprs.append(fpr)
            fnrs.append(fnr)

    unc_mask = y_pred == 6
    inv_mask = y_pred == 7
    manual_review_mask = unc_mask | inv_mask | (y_pred == 5)
    review_rate = float(np.mean(manual_review_mask))

    is_correct = (y_true == y_pred).astype(np.float64)
    ece = 0.0
    for b in range(10):
        lo, hi = b / 10.0, (b + 1) / 10.0
        bm = (confs >= lo) & ((confs < hi) if b < 9 else (confs <= hi))
        if np.any(bm):
            ece += (float(np.sum(bm)) / total) * abs(float(np.mean(confs[bm])) - float(np.mean(is_correct[bm])))

    return {
        "questions": total,
        "sheets": valid_sheets,
        "exact_sheets": exact_sheets,
        "exact_sheet_accuracy": round(sheet_acc, 5),
        "question_accuracy": round(q_acc, 5),
        "macro_precision": round(float(np.mean(precs)), 5),
        "macro_recall": round(float(np.mean(recs)), 5),
        "macro_f1": round(float(np.mean(f1s)), 5),
        "mean_fpr": round(float(np.mean(fprs)), 6),
        "mean_fnr": round(float(np.mean(fnrs)), 6),
        "blank_accuracy": per_class["BLANK"]["recall"],
        "blank_f1": per_class["BLANK"]["f1"],
        "multiple_mark_accuracy": per_class["MULTIPLE_MARKS"]["recall"],
        "multiple_mark_f1": per_class["MULTIPLE_MARKS"]["f1"],
        "uncertain_count": int(np.sum(unc_mask)),
        "uncertain_rate": round(float(np.mean(unc_mask)), 5),
        "manual_review_rate": round(review_rate, 5),
        "calibration_ece": round(ece, 5),
        "errors_total_not_exact": int(np.sum(y_true != y_pred)),
        "errors_routed_to_uncertain": int(np.sum(unc_mask & (y_true != y_pred))),
        "per_class": per_class,
    }


def tune_thresholds_on_val(
    probs_val: np.ndarray,
    X_va_q: np.ndarray,
    vis_va: np.ndarray,
    y_val: np.ndarray,
    sheet_idx_val: np.ndarray,
    n_sheets_val: int,
) -> tuple[dict[str, float], dict[str, Any]]:
    best_score = -1.0
    best_cfg: dict[str, float] = {}
    best_metrics: dict[str, Any] = {}

    for t_blank in (0.40, 0.48, 0.56):
        for t_multi in (0.48, 0.58, 0.66, 0.74):
            for t_single in (0.50, 0.58, 0.66):
                if t_single <= t_blank:
                    continue
                for t_margin in (0.08, 0.14):
                    for t_abs in (0.0, 0.045, 0.065):
                        preds, confs = decode_rows_vectorized(
                            probs_val, X_va_q, vis_va, t_blank, t_multi, t_single, t_margin, t_abs, 1.0
                        )
                        m = compute_detailed_metrics(y_val, preds, confs, sheet_idx_val, n_sheets_val)
                        pen = max(0.0, m["uncertain_rate"] - 0.020) * 0.6
                        obj = 0.60 * m["macro_f1"] + 0.40 * m["question_accuracy"] - pen
                        if obj > best_score:
                            best_score = obj
                            best_cfg = {
                                "t_blank": t_blank,
                                "t_multi_2nd": t_multi,
                                "t_single_hi": t_single,
                                "t_margin": t_margin,
                                "t_abs_blank": t_abs,
                            }
                            best_metrics = m
    return best_cfg, best_metrics


def evaluate_legacy_baseline_val_sample(sample_count: int = 30) -> dict[str, Any]:
    """
    Measure the unadapted legacy general contour OMR baseline (`detect_omr_bubbles_from_image`)
    on a stratified Validation subset to quantify before-vs-after improvement honestly.
    """
    from apps.ocr.processor import detect_omr_bubbles_from_image

    manifest = json.loads(Path("datasets/processed/split_manifest.json").read_text(encoding="utf-8"))
    val_recs = manifest["splits"]["val"][:: max(1, len(manifest["splits"]["val"]) // sample_count)][:sample_count]
    root = Path(manifest["dataset_root"])
    total_q = 0
    correct_q = 0
    for rec in val_recs:
        img = cv2.imread(str(root / rec["jpg_rel"]))
        items = detect_omr_bubbles_from_image(
            img, source_page=1, total_questions=rec["total_questions"], template_name="AUTO"
        )
        by_q = {it.question_number: it.detection_status for it in items}
        for q_str, tok in rec["answers"].items():
            total_q += 1
            gt = "BLANK" if tok == "X" else ("MULTIPLE_MARKS" if tok == "M" else tok)
            if by_q.get(int(q_str)) == gt:
                correct_q += 1
    return {
        "sheets_evaluated": len(val_recs),
        "questions_evaluated": total_q,
        "questions_correct": correct_q,
        "question_accuracy": round(correct_q / max(total_q, 1), 5),
    }


def run_training_and_validation() -> dict[str, Any]:
    paths = extract_split_features(splits_to_run=("train", "val", "test"))
    tr = np.load(paths["train"])
    va = np.load(paths["val"])

    X_tr_q, y_tr_q = tr["X"], tr["y"]
    X_va_q, y_va_q, vis_va, s_va, n_sh_va = (
        va["X"],
        va["y"],
        va["visibility"],
        va["sheet_idx"],
        int(va["n_sheets"][0]),
    )

    X_tr_f, y_tr_f, w_tr_f = build_bubble_training_arrays(X_tr_q, y_tr_q)
    X_va_f, y_va_f, _ = build_bubble_training_arrays(X_va_q, y_va_q)

    # Phase 7: Optional realistic training augmentation from Train subset ONLY
    X_aug_f, y_aug_f, w_aug_f = extract_train_augmented_bubbles(aug_count=240)
    X_tr_comb = np.concatenate([X_tr_f, X_aug_f], axis=0)
    y_tr_comb = np.concatenate([y_tr_f, y_aug_f], axis=0)
    w_tr_comb = np.concatenate([w_tr_f, w_aug_f], axis=0)
    print(f"Train bubbles: {len(y_tr_f):,} + aug {len(y_aug_f):,} = {len(y_tr_comb):,} | Val bubbles: {len(y_va_f):,}")

    # 0. Legacy Baseline on 30-sheet Val sample
    legacy_info = evaluate_legacy_baseline_val_sample(30)
    print(f"Legacy Baseline (30 val sheets): q_acc={legacy_info['question_accuracy']:.5f}")

    # 1. Pure CV Red-Dropout Threshold Baseline on Val
    probs_cv_va = predict_cv_red_dropout_probs(X_va_q)
    cfg_cv, metrics_cv = tune_thresholds_on_val(probs_cv_va, X_va_q, vis_va, y_va_q, s_va, n_sh_va)

    # 2. Logistic Regression Model
    log_model = train_logistic_model(X_tr_comb, y_tr_comb, w_tr_comb)
    probs_log_va = predict_logistic_probs(log_model, X_va_q)
    cfg_log, metrics_log = tune_thresholds_on_val(probs_log_va, X_va_q, vis_va, y_va_q, s_va, n_sh_va)

    # 3. 2-Layer Neural Net MLP (16 -> 32 -> 1)
    mlp_model = train_mlp_model(X_tr_comb, y_tr_comb, w_tr_comb, X_va_f, y_va_f, hidden=32, epochs=24)
    probs_mlp_va = predict_mlp_probs(mlp_model, X_va_q)
    cfg_mlp, metrics_mlp = tune_thresholds_on_val(probs_mlp_va, X_va_q, vis_va, y_va_q, s_va, n_sh_va)

    # 4. Hybrid Ensemble (0.65 MLP + 0.35 Logistic)
    ens_model = {"model_type": "HYBRID_ENSEMBLE", "mlp": mlp_model, "logistic": log_model, "mlp_weight": 0.65}
    probs_ens_va = predict_ensemble_probs(ens_model, X_va_q)
    cfg_ens, metrics_ens = tune_thresholds_on_val(probs_ens_va, X_va_q, vis_va, y_va_q, s_va, n_sh_va)

    candidates = [
        ("CV_RED_DROPOUT", {"model_type": "CV_RED_DROPOUT"}, cfg_cv, metrics_cv),
        ("LOGISTIC_REGRESSION", log_model, cfg_log, metrics_log),
        ("MLP_2LAYER", mlp_model, cfg_mlp, metrics_mlp),
        ("HYBRID_ENSEMBLE", ens_model, cfg_ens, metrics_ens),
    ]
    # Rank by combined Macro F1 (catching rare X & M classes accurately) + Question Accuracy
    candidates_sorted = sorted(
        candidates,
        key=lambda c: (0.60 * c[3]["macro_f1"] + 0.40 * c[3]["question_accuracy"]),
        reverse=True,
    )
    best_name, best_model_obj, best_cfg, best_m = candidates_sorted[0]

    # Production safety configuration selected on Validation: routes ambiguous / erased ghosts to UNCERTAIN
    safety_cfg = {
        "t_blank": 0.32,
        "t_multi_2nd": 0.74,
        "t_single_hi": 0.72,
        "t_margin": 0.16,
        "t_abs_blank": 0.0,
        "t_erased_2nd": 0.35,
    }
    if best_name == "HYBRID_ENSEMBLE":
        best_probs_va = probs_ens_va
    elif best_name == "MLP_2LAYER":
        best_probs_va = probs_mlp_va
    elif best_name == "LOGISTIC_REGRESSION":
        best_probs_va = probs_log_va
    else:
        best_probs_va = probs_cv_va
    safety_preds_va, safety_confs_va = decode_rows_vectorized(best_probs_va, X_va_q, vis_va, **safety_cfg)
    safety_metrics_va = compute_detailed_metrics(y_va_q, safety_preds_va, safety_confs_va, s_va, n_sh_va)
    auto_mask_va = safety_preds_va < 5
    safety_metrics_va["auto_accepted_count"] = int(np.sum(auto_mask_va))
    safety_metrics_va["auto_accepted_accuracy"] = (
        round(float(np.mean(y_va_q[auto_mask_va] == safety_preds_va[auto_mask_va])), 5) if np.any(auto_mask_va) else 0.0
    )
    safety_metrics_va["silent_auto_errors"] = int(np.sum(auto_mask_va & (y_va_q != safety_preds_va)))

    weights_dir = Path("backend/apps/ocr/model_weights")
    weights_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = weights_dir / "tam_omr_hybrid_v1.json"
    model_artifact = {
        "version": "tam_omr_hybrid_v1",
        "selected_name": best_name,
        "feature_names": list(FEATURE_NAMES),
        "thresholds_raw": best_cfg,
        "thresholds": safety_cfg,
        "val_metrics_raw": best_m,
        "val_metrics": safety_metrics_va,
        "model": best_model_obj,
    }
    artifact_path.write_text(json.dumps(model_artifact), encoding="utf-8")

    summary = {
        "selected_model": best_name,
        "artifact_path": str(artifact_path.as_posix()),
        "legacy_baseline_30_val": legacy_info,
        "comparison_val": {name: {"thresholds": cfg, "metrics": met} for name, _, cfg, met in candidates},
        "selected_safety_val": {"thresholds": safety_cfg, "metrics": safety_metrics_va},
    }
    Path("datasets/processed/validation_comparison.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    res = run_training_and_validation()
    print("SELECTED:", res["selected_model"])
    for name, info in res["comparison_val"].items():
        m = info["metrics"]
        print(
            f"  {name}: q_acc={m['question_accuracy']:.5f} sheet_acc={m['exact_sheet_accuracy']:.5f} "
            f"macro_f1={m['macro_f1']:.5f} blank_f1={m['blank_f1']:.5f} multi_f1={m['multiple_mark_f1']:.5f} "
            f"unc_rate={m['uncertain_rate']:.5f} ece={m['calibration_ece']:.5f}"
        )
