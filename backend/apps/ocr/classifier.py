from dataclasses import dataclass, field
import math
import cv2
import numpy as np
from django.conf import settings


@dataclass
class BubbleFeatures:
    x: int
    y: int
    w: int
    h: int
    inner_fill: float
    core_darkness: float
    quad_variance: float
    outer_overflow: float
    edge_density: float
    dark_stroke_ratio: float = 0.0


@dataclass
class ClassifiedRow:
    question_number: int
    extracted_options: list[str]
    detection_status: str  # A|B|C|D|E|BLANK|MULTIPLE_MARKS|UNCERTAIN|INVALID_REGION
    raw_confidence: float
    calibrated_confidence: float
    confidence_tier: str  # HIGH|MEDIUM|LOW
    review_status: str  # AUTO_ACCEPTED|NEEDS_REVIEW|INVALID_QUESTION
    review_required: bool
    is_blank: bool
    bounding_box: dict
    anomaly_flags: list[str] = field(default_factory=list)
    secondary_pass_used: bool = False


def calibrate_confidence(raw_confidence: float, method: str, is_low_contrast: bool = False) -> float:
    """
    Calibrate raw model/heuristic scores onto empirical reliability probabilities.
    Penalizes degraded/low-contrast scans so raw heuristic ratios are never overstated.
    """
    raw = max(0.0, min(1.0, float(raw_confidence)))
    if is_low_contrast:
        raw = max(0.05, raw - 0.08)
    params = {
        "OMR_BUBBLE": (5.8, 0.48),
        "PRINTED_OCR": (5.5, 0.50),
        "HANDWRITING_OCR": (6.0, 0.55),
    }
    slope, midpoint = params.get(method, (5.2, 0.50))
    prob = 1.0 / (1.0 + math.exp(-slope * (raw - midpoint)))
    return round(min(0.995, max(0.01, prob)), 4)


def confidence_tier_for(calibrated_confidence: float) -> str:
    high_thr = getattr(settings, "OCR_AUTO_ACCEPT_THRESHOLD", 0.85)
    med_thr = getattr(settings, "OCR_MEDIUM_CONFIDENCE_THRESHOLD", 0.62)
    if calibrated_confidence >= high_thr:
        return "HIGH"
    if calibrated_confidence >= med_thr:
        return "MEDIUM"
    return "LOW"


def evaluate_calibration_metrics(predictions: list[tuple[float, bool]], bins: int = 5) -> dict:
    """
    Compute Expected Calibration Error (ECE) on a labelled validation dataset.
    """
    if not predictions:
        return {"ece": 0.0, "count": 0, "accuracy": 0.0}
    total = len(predictions)
    ece = 0.0
    correct_total = sum(1 for _, ok in predictions if ok)
    for b in range(bins):
        low = b / bins
        high = (b + 1) / bins
        bucket = [p for p in predictions if (low <= p[0] < high) or (b == bins - 1 and p[0] == 1.0)]
        if not bucket:
            continue
        avg_conf = sum(p[0] for p in bucket) / len(bucket)
        avg_acc = sum(1 for _, ok in bucket if ok) / len(bucket)
        ece += (len(bucket) / total) * abs(avg_conf - avg_acc)
    return {
        "ece": round(ece, 4),
        "count": total,
        "accuracy": round(correct_total / total, 4),
    }


def extract_bubble_features(
    gray: np.ndarray,
    binary_inv: np.ndarray,
    bubble_box: tuple[int, int, int, int],
    row_bg_intensity: float,
) -> BubbleFeatures:
    x, y, bw, bh = bubble_box
    img_h, img_w = gray.shape[:2]
    cx, cy = bw // 2, bh // 2
    inner_r = max(3, int(min(bw, bh) * 0.34))

    roi_bin = binary_inv[y : y + bh, x : x + bw]
    roi_gray = gray[y : y + bh, x : x + bw]

    # 1. Inner circular fill ratio
    inner_mask = np.zeros((bh, bw), dtype=np.uint8)
    cv2.circle(inner_mask, (cx, cy), inner_r, 255, -1)
    inner_px = cv2.countNonZero(inner_mask)
    if inner_px > 0:
        inner_fill = cv2.countNonZero(cv2.bitwise_and(roi_bin, roi_bin, mask=inner_mask)) / float(inner_px)
        inner_gray_vals = roi_gray[inner_mask > 0]
        inner_mean = float(np.mean(inner_gray_vals)) if inner_gray_vals.size else row_bg_intensity
    else:
        inner_fill = 0.0
        inner_mean = row_bg_intensity

    # 2. Background-normalized grayscale darkness (catches faint pencil marks)
    core_darkness = max(0.0, min(1.0, (row_bg_intensity - inner_mean) / max(row_bg_intensity, 1.0)))

    # 3. Quadrant variance (detects half-filled / partially shaded bubbles)
    quad_fills = []
    for qy0, qy1 in ((0, cy), (cy, bh)):
        for qx0, qx1 in ((0, cx), (cx, bw)):
            q_mask = inner_mask[qy0:qy1, qx0:qx1]
            q_px = cv2.countNonZero(q_mask)
            if q_px > 0:
                q_fill = cv2.countNonZero(cv2.bitwise_and(roi_bin[qy0:qy1, qx0:qx1], roi_bin[qy0:qy1, qx0:qx1], mask=q_mask)) / float(q_px)
                quad_fills.append(q_fill)
    quad_variance = (max(quad_fills) - min(quad_fills)) if len(quad_fills) >= 2 else 0.0

    # 4. Outer-ring stroke overflow (detects X cross-outs & strike-through strokes outside bubble rim)
    pad = max(6, int(min(bw, bh) * 0.22))
    ox0 = max(0, x - pad)
    oy0 = max(0, y - pad)
    ox1 = min(img_w, x + bw + pad)
    oy1 = min(img_h, y + bh + pad)
    pad_bin = binary_inv[oy0:oy1, ox0:ox1]
    ph, pw = pad_bin.shape[:2]
    ring_mask = np.zeros((ph, pw), dtype=np.uint8)
    rcx, rcy = x - ox0 + cx, y - oy0 + cy
    cv2.circle(ring_mask, (rcx, rcy), int(max(bw, bh) * 0.56) + pad - 2, 255, -1)
    cv2.circle(ring_mask, (rcx, rcy), int(max(bw, bh) * 0.56) + 2, 0, -1)
    ring_px = cv2.countNonZero(ring_mask)
    if ring_px > 0:
        outer_overflow = cv2.countNonZero(cv2.bitwise_and(pad_bin, pad_bin, mask=ring_mask)) / float(ring_px)
    else:
        outer_overflow = 0.0

    # 5. Interior edge density + sharp dark-ink stroke ratio (distinguishes crisp ticks from faint smudges)
    edges = cv2.Canny(roi_gray, 40, 120)
    edge_density = (
        cv2.countNonZero(cv2.bitwise_and(edges, edges, mask=inner_mask)) / float(inner_px)
        if inner_px > 0
        else 0.0
    )
    if inner_px > 0:
        dark_thr_px = max(35.0, row_bg_intensity * 0.50)
        dark_stroke_px = int(np.sum((roi_gray < dark_thr_px) & (inner_mask > 0)))
        dark_stroke_ratio = dark_stroke_px / float(inner_px)
    else:
        dark_stroke_ratio = 0.0

    return BubbleFeatures(
        x=x,
        y=y,
        w=bw,
        h=bh,
        inner_fill=round(inner_fill, 4),
        core_darkness=round(core_darkness, 4),
        quad_variance=round(quad_variance, 4),
        outer_overflow=round(outer_overflow, 4),
        edge_density=round(edge_density, 4),
        dark_stroke_ratio=round(dark_stroke_ratio, 4),
    )


def _classify_single_bubble(f: BubbleFeatures, is_low_contrast: bool) -> tuple[str, float]:
    """
    Classify individual bubble mark into:
      'SOLID_MARK' | 'TICK_MARK' | 'CROSSED_OUT' | 'PARTIAL_FILL' | 'FAINT_MARK' | 'BLANK'
    Returns (mark_kind, strength_score).
    """
    if f.outer_overflow >= 0.075 and (f.inner_fill >= 0.14 or f.core_darkness >= 0.10):
        return "CROSSED_OUT", max(f.inner_fill, f.core_darkness)

    if f.inner_fill >= 0.58 and f.core_darkness >= 0.35 and f.quad_variance < 0.35:
        return "SOLID_MARK", min(1.0, 0.65 * f.inner_fill + 0.35 * f.core_darkness + 0.12)

    if 0.08 <= f.inner_fill < 0.35 and f.dark_stroke_ratio >= 0.075 and f.outer_overflow < 0.07:
        return "TICK_MARK", max(f.inner_fill + 0.25, f.core_darkness + 0.22)

    if (0.30 <= f.inner_fill < 0.65 or 0.22 <= f.core_darkness < 0.50) and f.quad_variance >= 0.26:
        if f.inner_fill < 0.35 and f.dark_stroke_ratio >= 0.075 and f.outer_overflow < 0.07:
            return "TICK_MARK", max(f.inner_fill + 0.25, f.core_darkness + 0.20)
        return "PARTIAL_FILL", max(f.inner_fill, f.core_darkness)

    dark_thr = 0.075 if is_low_contrast else 0.085
    if f.core_darkness >= dark_thr or f.inner_fill >= 0.16:
        if f.core_darkness >= 0.42 and f.inner_fill >= 0.45 and f.quad_variance < 0.35:
            return "SOLID_MARK", min(1.0, 0.55 * f.inner_fill + 0.45 * f.core_darkness + 0.10)
        return "FAINT_MARK", max(f.inner_fill, f.core_darkness)

    return "BLANK", 0.0


def classify_bubble_row(
    *,
    question_number: int,
    row_boxes: list[tuple[int, int, int, int]],
    option_letters: tuple[str, ...],
    gray: np.ndarray,
    binary_inv: np.ndarray,
    enhanced_gray: np.ndarray | None,
    enhanced_bin: np.ndarray | None,
    source_page: int,
    quality: dict,
) -> ClassifiedRow:
    """
    Classify a single question row with 3-tier confidence logic and optional
    secondary image-enhancement pass on medium-confidence/borderline detections.
    """
    img_h, img_w = gray.shape[:2]
    is_low_contrast = bool(quality.get("is_low_contrast", False))

    rx = min(b[0] for b in row_boxes)
    ry = min(b[1] for b in row_boxes)
    rx2 = max(b[0] + b[2] for b in row_boxes)
    ry2 = max(b[1] + b[3] for b in row_boxes)
    bbox = {
        "x": max(0, rx - 20),
        "y": max(0, ry - 10),
        "w": min(img_w - max(0, rx - 20), rx2 - rx + 40),
        "h": min(img_h - max(0, ry - 10), ry2 - ry + 20),
        "page_width": img_w,
        "page_height": img_h,
    }

    band = gray[max(0, ry - 8) : min(img_h, ry2 + 8), max(0, rx - 15) : min(img_w, rx2 + 15)]
    row_bg = float(np.percentile(band, 85)) if band.size else 245.0

    def _evaluate_pass(g_img: np.ndarray, b_img: np.ndarray) -> tuple[list[BubbleFeatures], list[tuple[str, float]]]:
        feats = [extract_bubble_features(g_img, b_img, box, row_bg) for box in row_boxes]
        kinds = [_classify_single_bubble(ft, is_low_contrast) for ft in feats]
        return feats, kinds

    feats, kinds = _evaluate_pass(gray, binary_inv)

    def _summarize(pass_feats: list[BubbleFeatures], pass_kinds: list[tuple[str, float]], used_sec: bool) -> ClassifiedRow:
        active_solid = [i for i, (k, _) in enumerate(pass_kinds) if k == "SOLID_MARK"]
        active_tick = [i for i, (k, _) in enumerate(pass_kinds) if k == "TICK_MARK"]
        crossed = [i for i, (k, _) in enumerate(pass_kinds) if k == "CROSSED_OUT"]
        partial = [i for i, (k, _) in enumerate(pass_kinds) if k == "PARTIAL_FILL"]
        faint = [i for i, (k, _) in enumerate(pass_kinds) if k == "FAINT_MARK"]

        flags: list[str] = []
        if crossed:
            flags.append("CROSSED_OUT")
        if partial:
            flags.append("PARTIAL_FILL")
        if faint:
            flags.append("FAINT_MARK")
        if active_tick:
            flags.append("TICK_MARK")
        if is_low_contrast:
            flags.append("LOW_CONTRAST_SCAN")

        # 1. Crossed out / partial / faint without clean unambiguous dominant mark -> UNCERTAIN
        if crossed or partial or faint:
            involved = sorted(set(active_solid + active_tick + crossed + partial + faint))
            sel = [option_letters[i] for i in involved if i < len(option_letters)]
            raw_conf = 0.44 if (crossed or partial) else 0.48
            cal_conf = calibrate_confidence(raw_conf, "OMR_BUBBLE", is_low_contrast=is_low_contrast)
            return ClassifiedRow(
                question_number=question_number,
                extracted_options=sel,
                detection_status="UNCERTAIN",
                raw_confidence=raw_conf,
                calibrated_confidence=cal_conf,
                confidence_tier=confidence_tier_for(cal_conf),
                review_status="NEEDS_REVIEW",
                review_required=True,
                is_blank=False,
                bounding_box=bbox,
                anomaly_flags=sorted(set(flags)),
                secondary_pass_used=used_sec,
            )

        marked_all = sorted(set(active_solid + active_tick))

        # 2. Multiple marks
        if len(marked_all) > 1:
            sel = [option_letters[i] for i in marked_all if i < len(option_letters)]
            flags.append("MULTIPLE_MARKS")
            raw_conf = 0.62
            cal_conf = calibrate_confidence(raw_conf, "OMR_BUBBLE", is_low_contrast=is_low_contrast)
            return ClassifiedRow(
                question_number=question_number,
                extracted_options=sel,
                detection_status="MULTIPLE_MARKS",
                raw_confidence=raw_conf,
                calibrated_confidence=cal_conf,
                confidence_tier=confidence_tier_for(cal_conf),
                review_status="NEEDS_REVIEW",
                review_required=True,
                is_blank=False,
                bounding_box=bbox,
                anomaly_flags=sorted(set(flags)),
                secondary_pass_used=used_sec,
            )

        # 3. Single unambiguous mark (solid or clean tick)
        if len(marked_all) == 1:
            idx = marked_all[0]
            letter = option_letters[idx]
            strengths = [s for _, s in pass_kinds]
            best_s = strengths[idx]
            second_s = max((s for j, s in enumerate(strengths) if j != idx), default=0.0)
            margin = max(0.0, best_s - second_s)

            if idx in active_tick:
                raw_conf = min(0.83, 0.56 + margin * 0.35)
                cal_conf = calibrate_confidence(raw_conf, "OMR_BUBBLE", is_low_contrast=is_low_contrast)
                tier = confidence_tier_for(cal_conf)
                return ClassifiedRow(
                    question_number=question_number,
                    extracted_options=[letter],
                    detection_status=letter,
                    raw_confidence=round(raw_conf, 4),
                    calibrated_confidence=cal_conf,
                    confidence_tier=tier,
                    review_status="NEEDS_REVIEW" if tier != "HIGH" else "AUTO_ACCEPTED",
                    review_required=(tier != "HIGH"),
                    is_blank=False,
                    bounding_box=bbox,
                    anomaly_flags=sorted(set(flags)),
                    secondary_pass_used=used_sec,
                )

            raw_conf = min(0.99, 0.72 + margin * 0.40)
            cal_conf = calibrate_confidence(raw_conf, "OMR_BUBBLE", is_low_contrast=is_low_contrast)
            tier = confidence_tier_for(cal_conf)
            return ClassifiedRow(
                question_number=question_number,
                extracted_options=[letter],
                detection_status=letter,
                raw_confidence=round(raw_conf, 4),
                calibrated_confidence=cal_conf,
                confidence_tier=tier,
                review_status="AUTO_ACCEPTED" if tier == "HIGH" else "NEEDS_REVIEW",
                review_required=(tier != "HIGH"),
                is_blank=False,
                bounding_box=bbox,
                anomaly_flags=sorted(set(flags)),
                secondary_pass_used=used_sec,
            )

        # 4. Completely blank row
        max_dark = max(ft.core_darkness for ft in pass_feats)
        raw_conf = max(0.75, 0.94 - max_dark * 2.0)
        cal_conf = calibrate_confidence(raw_conf, "OMR_BUBBLE", is_low_contrast=is_low_contrast)
        tier = confidence_tier_for(cal_conf)
        return ClassifiedRow(
            question_number=question_number,
            extracted_options=[],
            detection_status="BLANK",
            raw_confidence=round(raw_conf, 4),
            calibrated_confidence=cal_conf,
            confidence_tier=tier,
            review_status="AUTO_ACCEPTED" if tier == "HIGH" else "NEEDS_REVIEW",
            review_required=(tier != "HIGH"),
            is_blank=True,
            bounding_box=bbox,
            anomaly_flags=sorted(set(flags)),
            secondary_pass_used=used_sec,
        )

    primary_result = _summarize(feats, kinds, used_sec=False)

    # Medium-confidence secondary image-processing pass
    if primary_result.confidence_tier == "MEDIUM" and enhanced_gray is not None and enhanced_bin is not None:
        sec_feats, sec_kinds = _evaluate_pass(enhanced_gray, enhanced_bin)
        sec_result = _summarize(sec_feats, sec_kinds, used_sec=True)
        if sec_result.calibrated_confidence > primary_result.calibrated_confidence and not sec_result.anomaly_flags:
            return sec_result
        primary_result.secondary_pass_used = True

    return primary_result
