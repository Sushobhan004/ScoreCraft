import math
import shutil
import cv2
import numpy as np

try:
    import pytesseract  # type: ignore[import-untyped]
except ImportError:
    pytesseract = None


def order_quad_points(pts: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]  # top-left
    rect[2] = pts[np.argmax(s)]  # bottom-right
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]  # top-right
    rect[3] = pts[np.argmax(diff)]  # bottom-left
    return rect


def correct_perspective(img_bgr: np.ndarray) -> tuple[np.ndarray, bool]:
    """
    Detect an outer rectangular answer-sheet border (or 4 corner fiducial contour)
    and apply 4-point perspective warp when trapezoidal distortion is present.
    """
    h, w = img_bgr.shape[:2]
    page_area = float(h * w)
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    edges = cv2.dilate(edges, np.ones((3, 3), dtype=np.uint8), iterations=1)

    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]

    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < 0.35 * page_area or area > 0.96 * page_area:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        if len(approx) != 4:
            continue

        pts = approx.reshape(4, 2).astype("float32")
        ordered = order_quad_points(pts)
        (tl, tr, br, bl) = ordered

        top_tilt = abs(tl[1] - tr[1])
        left_tilt = abs(tl[0] - bl[0])
        width_top = np.linalg.norm(tr - tl)
        width_bot = np.linalg.norm(br - bl)
        height_left = np.linalg.norm(bl - tl)
        height_right = np.linalg.norm(br - tr)
        if max(width_top, width_bot) < w * 0.35 or max(height_left, height_right) < h * 0.35:
            continue
        if top_tilt < 6.0 and left_tilt < 6.0 and abs(width_top - width_bot) < 10.0:
            continue

        max_w = int(max(width_top, width_bot))
        max_h = int(max(height_left, height_right))
        dst = np.array(
            [[0, 0], [max_w - 1, 0], [max_w - 1, max_h - 1], [0, max_h - 1]],
            dtype="float32",
        )
        matrix = cv2.getPerspectiveTransform(ordered, dst)
        warped = cv2.warpPerspective(
            img_bgr, matrix, (max_w, max_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        # Trim the warped outer frame line (~1.6%) so edge border strokes don't fuse into a single page-wide contour
        mx = max(8, int(max_w * 0.016))
        my = max(8, int(max_h * 0.016))
        if max_w > mx * 4 and max_h > my * 4:
            warped = warped[my : max_h - my, mx : max_w - mx]
        return warped, True

    return img_bgr, False


def _extract_bubble_and_text_stats(gray: np.ndarray) -> dict:
    """
    Analyze non-bubble text line orientation (horizontal vs vertical runs) and
    header/label ink placement relative to circular bubbles to distinguish 0/90/180/270 deg.
    """
    h, w = gray.shape[:2]
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _, thresh = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_dim = max(10, int(min(w, h) * 0.011))
    max_dim = int(min(w, h) * 0.09)
    raw_bubbles = []
    for cnt in contours:
        x, y, bw, bh = cv2.boundingRect(cnt)
        if not (min_dim <= bw <= max_dim and min_dim <= bh <= max_dim):
            continue
        if not (0.72 <= bw / float(bh) <= 1.38):
            continue
        peri = cv2.arcLength(cnt, True)
        area = cv2.contourArea(cnt)
        if peri > 0 and (4.0 * math.pi * area) / (peri * peri) >= 0.72:
            raw_bubbles.append((x, y, bw, bh))

    text_mask = thresh.copy()
    xs, ys = [], []
    ref = 20.0
    if raw_bubbles:
        widths = sorted(b[2] for b in raw_bubbles)
        ref = widths[int(len(widths) * 0.75)]
        kept = [b for b in raw_bubbles if 0.6 * ref <= b[2] <= 1.5 * ref]
        for x, y, bw, bh in kept:
            cv2.rectangle(text_mask, (max(0, x - 3), max(0, y - 3)), (min(w, x + bw + 3), min(h, y + bh + 3)), 0, -1)
            xs.append(x + bw / 2.0)
            ys.append(y + bh / 2.0)

    # Downsample text_mask to measure text-run anisotropy efficiently
    scale = min(1.0, 900.0 / max(w, h))
    small_w = max(32, int(w * scale))
    small_h = max(32, int(h * scale))
    small_text = cv2.resize(text_mask, (small_w, small_h), interpolation=cv2.INTER_NEAREST)

    h_dil = cv2.dilate(small_text, np.ones((2, 14), dtype=np.uint8))
    v_dil = cv2.dilate(small_text, np.ones((14, 2), dtype=np.uint8))

    h_cnts, _ = cv2.findContours(h_dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    v_cnts, _ = cv2.findContours(v_dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    h_score = sum(
        bw * bh for cnt in h_cnts for _, _, bw, bh in [cv2.boundingRect(cnt)] if bw >= bh * 1.55 and bw >= 12
    )
    v_score = sum(
        bw * bh for cnt in v_cnts for _, _, bw, bh in [cv2.boundingRect(cnt)] if bh >= bw * 1.55 and bh >= 12
    )

    if ys and xs:
        top_cut = max(1, int(min(ys) - ref * 0.7))
        bot_cut = min(h - 1, int(max(ys) + ref * 0.7))
        left_cut = max(1, int(min(xs) - ref * 0.4))
        right_cut = min(w - 1, int(max(xs) + ref * 0.4))
        top_ink = cv2.countNonZero(text_mask[:top_cut, :])
        bot_ink = cv2.countNonZero(text_mask[bot_cut:, :])
        left_ink = cv2.countNonZero(text_mask[:, :left_cut])
        right_ink = cv2.countNonZero(text_mask[:, right_cut:])
    else:
        top_ink = cv2.countNonZero(text_mask[: max(1, h // 6), :])
        bot_ink = cv2.countNonZero(text_mask[min(h - 1, (h * 5) // 6) :, :])
        left_ink = cv2.countNonZero(text_mask[:, : max(1, w // 6)])
        right_ink = cv2.countNonZero(text_mask[:, min(w - 1, (w * 5) // 6) :])

    return {
        "bubble_count": len(xs),
        "h_score": h_score,
        "v_score": v_score,
        "top_ink": top_ink,
        "bot_ink": bot_ink,
        "left_ink": left_ink,
        "right_ink": right_ink,
        "upright_score": (top_ink - bot_ink) + 0.6 * (left_ink - right_ink),
    }


def detect_and_fix_orientation(img_bgr: np.ndarray) -> tuple[np.ndarray, int]:
    """
    Detect 0/90/180/270 degree page rotation and normalize page upright.
    Returns (rotated_bgr, detected_orientation_degrees).
    """
    if pytesseract is not None and shutil.which("tesseract"):
        try:
            osd = pytesseract.image_to_osd(img_bgr, output_type=pytesseract.Output.DICT)
            rot = int(osd.get("rotate", 0))
            conf = float(osd.get("orientation_conf", 0.0))
            if rot in (90, 180, 270) and conf >= 2.5:
                code_map = {
                    90: cv2.ROTATE_90_CLOCKWISE,
                    180: cv2.ROTATE_180,
                    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
                }
                return cv2.rotate(img_bgr, code_map[rot]), rot
        except Exception:
            pass

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    stats = _extract_bubble_and_text_stats(gray)

    # Sideways orientation: vertical text lines strongly dominate horizontal text lines
    if stats["v_score"] > stats["h_score"] * 1.25:
        cand_ccw = cv2.rotate(img_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
        cand_cw = cv2.rotate(img_bgr, cv2.ROTATE_90_CLOCKWISE)
        s_ccw = _extract_bubble_and_text_stats(cv2.cvtColor(cand_ccw, cv2.COLOR_BGR2GRAY))
        s_cw = _extract_bubble_and_text_stats(cv2.cvtColor(cand_cw, cv2.COLOR_BGR2GRAY))
        if s_ccw["upright_score"] >= s_cw["upright_score"]:
            return cand_ccw, 90
        return cand_cw, 270

    # Upside-down (180 deg): header banner / question labels appear below/right of bubbles
    if stats["bot_ink"] > max(50, stats["top_ink"] * 1.4) and stats["upright_score"] < -150:
        return cv2.rotate(img_bgr, cv2.ROTATE_180), 180

    if stats["right_ink"] > max(200, stats["left_ink"] * 1.6) and stats["bot_ink"] >= stats["top_ink"]:
        return cv2.rotate(img_bgr, cv2.ROTATE_180), 180

    return img_bgr, 0


def deskew_image(img_bgr: np.ndarray) -> tuple[np.ndarray, float]:
    """
    Correct fine rotational skew (0.5..10 deg) using horizontal projection-profile variance
    so discrete OMR bubble rows snap horizontally without minAreaRect quadrant drift.
    """
    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    scale = min(1.0, 520.0 / max(w, h))
    small = cv2.resize(gray, (max(40, int(w * scale)), max(40, int(h * scale))), interpolation=cv2.INTER_AREA)
    _, inv_bin = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    sh, sw = inv_bin.shape[:2]
    if cv2.countNonZero(inv_bin) < 60:
        return img_bgr, 0.0

    def _proj_var(ang: float) -> float:
        if abs(ang) < 1e-6:
            rot = inv_bin
        else:
            m = cv2.getRotationMatrix2D((sw / 2.0, sh / 2.0), ang, 1.0)
            rot = cv2.warpAffine(inv_bin, m, (sw, sh), flags=cv2.INTER_NEAREST, borderValue=0)
        return float(np.var(rot.sum(axis=1)))

    base_var = _proj_var(0.0)
    best_ang = 0.0
    best_var = base_var
    for cand in np.arange(-8.0, 8.25, 0.8):
        v = _proj_var(float(cand))
        if v > best_var:
            best_var = v
            best_ang = float(cand)

    if abs(best_ang) >= 0.4 and best_var > base_var * 1.04:
        # Fine search around peak
        lo = best_ang - 0.8
        hi = best_ang + 0.8
        for cand in np.arange(lo, hi + 0.05, 0.2):
            v = _proj_var(float(cand))
            if v > best_var:
                best_var = v
                best_ang = float(cand)

        if abs(best_ang) >= 0.45:
            matrix = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), best_ang, 1.0)
            deskewed = cv2.warpAffine(
                img_bgr,
                matrix,
                (w, h),
                flags=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REPLICATE,
            )
            return deskewed, round(best_ang, 3)

    return img_bgr, 0.0


def enhance_gray_for_omr(img_bgr: np.ndarray) -> tuple[np.ndarray, dict]:
    """
    Normalize contrast and reduce scan noise while preserving faint pencil strokes.
    Measures paper-vs-ink span (p90 - p0.5) so sparse white sheets are not misflagged.
    """
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    bg_val = float(np.percentile(gray, 90))
    ink_val = float(np.percentile(gray, 0.5))
    contrast_span = max(0.0, bg_val - ink_val)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    denoised = cv2.GaussianBlur(gray, (3, 3), 0)
    if contrast_span < 115.0:
        clahe = cv2.createCLAHE(clipLimit=2.8, tileGridSize=(8, 8))
        enhanced = clahe.apply(denoised)
    else:
        clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
        enhanced = clahe.apply(denoised)

    quality = {
        "contrast_span": round(contrast_span, 2),
        "is_low_contrast": contrast_span < 110.0,
        "sharpness": round(lap_var, 2),
    }
    return enhanced, quality


def preprocess_page_image(img_bgr: np.ndarray) -> tuple[np.ndarray, float, int, dict]:
    """
    Full page preprocessing:
    1. 4-point perspective correction
    2. 0/90/180/270 orientation normalization
    3. Fine rotational deskew
    4. Image quality telemetry
    Returns (processed_bgr, skew_angle, orientation_degrees, metadata).
    """
    persp_img, perspective_applied = correct_perspective(img_bgr)
    oriented_img, orientation = detect_and_fix_orientation(persp_img)
    deskewed, skew_angle = deskew_image(oriented_img)
    _, quality = enhance_gray_for_omr(deskewed)
    meta = {**quality, "perspective_corrected": perspective_applied}
    return deskewed, skew_angle, orientation, meta
