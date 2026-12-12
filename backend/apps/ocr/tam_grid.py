from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np


CANONICAL_W = 1200
CANONICAL_H = 1600

# Base X column centers for (A, B, C, D) across the 3 question columns in 1200x1600 rectified space
COL_OPTION_XS: tuple[tuple[float, float, float, float], ...] = (
    (166.1, 224.8, 284.2, 344.7),
    (547.8, 609.6, 667.8, 727.4),
    (925.9, 986.0, 1046.8, 1106.5),
)

ROW_Y_START_90 = 62.1
ROW_Y_END_90 = 1530.4
ROW_Y_START_100 = 52.6
ROW_Y_END_100 = 1543.4


@dataclass
class RectifiedSheet:
    warped_bgr: np.ndarray
    red_ch: np.ndarray
    gray_ch: np.ndarray
    blue_ch: np.ndarray
    orange_map: np.ndarray
    frame_rect: tuple[int, int, int, int]
    orientation_deg: int
    border_intact: bool
    border_sides_coverage: tuple[float, float, float, float]
    occluded_quadrants: list[str]
    inferred_total_questions: int


def _order_rect_corners(pts: np.ndarray) -> np.ndarray:
    s = pts.sum(axis=1)
    diff = np.diff(pts, axis=1).ravel()
    return np.array(
        [
            pts[np.argmin(s)],
            pts[np.argmin(diff)],
            pts[np.argmax(s)],
            pts[np.argmax(diff)],
        ],
        dtype=np.float32,
    )


def _find_large_boxes(gray: np.ndarray) -> list[tuple[np.ndarray, tuple[int, int, int, int], float]]:
    _, th = cv2.threshold(gray, 165, 255, cv2.THRESH_BINARY_INV)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        area = bw * bh
        if area > 120000 and bw > 220 and bh > 220:
            boxes.append((c, (x, y, bw, bh), float(area)))
    boxes.sort(key=lambda t: t[2], reverse=True)
    return boxes


def _normalize_sheet_orientation(img_bgr: np.ndarray) -> tuple[np.ndarray, int]:
    """
    Detect 0/90/180/270 orientation using the relative geometry of the tall Answer Box
    and the narrower ID Header Box sitting directly above it in upright orientation.
    """
    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    boxes = _find_large_boxes(gray)
    if not boxes:
        return img_bgr, 0

    _, main_rect, _ = boxes[0]
    mx, my, mw, mh = main_rect
    # If largest box itself is wider than tall, the sheet is sideways (90 or 270)
    if mw > mh * 1.10:
        cand_ccw = cv2.rotate(img_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
        cand_cw = cv2.rotate(img_bgr, cv2.ROTATE_90_CLOCKWISE)
        # Check which candidate places the ID header box cleanly above the answer box
        for cand, deg in ((cand_ccw, 90), (cand_cw, 270)):
            cg = cv2.cvtColor(cand, cv2.COLOR_BGR2GRAY)
            cboxes = _find_large_boxes(cg)
            if len(cboxes) >= 2:
                _, r0, _ = cboxes[0]
                _, r1, _ = cboxes[1]
                if r1[1] + r1[3] < r0[1] + 20:
                    return cand, deg
        return cand_ccw, 90

    # Upright vs 180° inverted check: look for ID box above or below main box
    if len(boxes) >= 2:
        for _, r_other, _ in boxes[1:4]:
            ox, oy, ow, oh = r_other
            if ow > oh * 2.2 and abs((ox + ow / 2.0) - (mx + mw / 2.0)) < mw * 0.25:
                if oy > my + mh * 0.7:
                    return cv2.rotate(img_bgr, cv2.ROTATE_180), 180
                break
    return img_bgr, 0


def _fit_quad_from_broken_contour(cnt: np.ndarray, rect: tuple[int, int, int, int]) -> tuple[np.ndarray, bool]:
    """
    Fit 4 rectangular corners robustly. If a sheet corner is torn/folded (breaking
    parallelogram symmetry), infer the missing 4th corner from the 3 intact vertices
    so intact rows do not warp diagonally.
    """
    x, y, bw, bh = rect
    pts = cnt.reshape(-1, 2).astype(np.float32)
    peri = cv2.arcLength(cnt, True)
    approx = cv2.approxPolyDP(cnt, 0.015 * peri, True)
    raw_pts = approx.reshape(-1, 2).astype(np.float32) if len(approx) >= 4 else pts
    ordered = _order_rect_corners(raw_pts)
    tl, tr, br, bl = ordered

    # Ideal distances to bounding box corners
    box_corners = np.array([[x, y], [x + bw, y], [x + bw, y + bh], [x, y + bh]], dtype=np.float32)
    corner_dists = [float(np.linalg.norm(ordered[i] - box_corners[i])) for i in range(4)]
    diag = math.hypot(bw, bh)
    # Parallelogram residual
    para_err = float(np.linalg.norm((tl + br) - (tr + bl))) / max(diag, 1.0)
    intact_quad = para_err < 0.035 and max(corner_dists) < diag * 0.08
    if intact_quad:
        return ordered, True

    # Repair the single worst missing corner if the other 3 corners are reasonably clean
    worst_i = int(np.argmax(corner_dists))
    repaired = ordered.copy()
    if worst_i == 0:
        repaired[0] = tr + bl - br
    elif worst_i == 1:
        repaired[1] = tl + br - bl
    elif worst_i == 2:
        repaired[2] = tr + bl - tl
    else:
        repaired[3] = tl + br - tr
    return repaired, False


def detect_layout_question_count(red_ch: np.ndarray, orange_map: np.ndarray) -> int:
    """
    Distinguish 90-question vs 100-question layout inside the rectified (1200x1600) frame
    using matched horizontal row projection comb correlation + row-34 asymmetry (Q100).
    """
    # Combined foreground energy across option bubble bands (suppressing printed row numbers)
    sig = np.maximum(0, 235 - red_ch.astype(np.int16)) + np.clip(orange_map.astype(np.int16) - 18, 0, 180)
    # Measure energy over rows [35..1565] in the 3 bubble column regions
    c1 = sig[:, 140:370].mean(axis=1)
    c2 = sig[:, 520:750].mean(axis=1)
    c3 = sig[:, 900:1130].mean(axis=1)
    row_energy = (c1 + c2 + c3) / 3.0

    def _comb_score(n_rows: int, y0: float, y1: float) -> float:
        ys = np.linspace(y0, y1, n_rows)
        val = 0.0
        half_step = (y1 - y0) / (2.0 * max(n_rows - 1, 1))
        for y in ys:
            yi = int(round(y))
            ymid = int(round(y + half_step))
            peak = float(row_energy[max(0, yi - 8) : min(CANONICAL_H, yi + 9)].mean())
            gap = float(row_energy[max(0, ymid - 5) : min(CANONICAL_H, ymid + 6)].mean()) if ymid + 5 < CANONICAL_H else peak
            val += peak - gap
        return val / n_rows

    score_90 = _comb_score(30, ROW_Y_START_90, ROW_Y_END_90)
    score_100 = _comb_score(33, ROW_Y_START_100, ROW_Y_END_100 - 45.2)

    # Strong structural indicator: in 100Q sheets, row 34 (~1543) has bubble in Col 3 (Q100)
    # while Col 1 and Col 2 are completely blank white!
    q100_c3 = float(c3[1525:1562].mean())
    q100_c12 = float((c1[1525:1562].mean() + c2[1525:1562].mean()) / 2.0)
    if q100_c3 > q100_c12 + 4.0 and score_100 > score_90 * 0.65:
        return 100
    return 100 if score_100 > score_90 * 1.05 else 90


def rectify_tam_sheet(img_bgr: np.ndarray, expected_total_questions: int | None = None) -> RectifiedSheet | None:
    """
    Locate and perspective-rectify the HOJA DE RESPUESTAS answer grid box into
    canonical 1200x1600 BGR coordinates, returning normalized photometric channels
    and border integrity diagnostics.
    """
    oriented_bgr, orientation_deg = _normalize_sheet_orientation(img_bgr)
    gray = cv2.cvtColor(oriented_bgr, cv2.COLOR_BGR2GRAY)
    boxes = _find_large_boxes(gray)
    if not boxes:
        return None

    best_c, best_rect, _ = boxes[0]
    for cnt, r_cand, _ in boxes:
        # Prefer the tall answer grid box over a wide shallow box
        if r_cand[3] > r_cand[2]:
            best_c, best_rect = cnt, r_cand
            break

    # If handwriting/hatching fused the top ID box onto the lower Answer Frame, aspect bh/bw > 1.92
    bx, by, bw, bh = best_rect
    if bh / max(bw, 1) > 1.92:
        _, dark_all = cv2.threshold(gray, 165, 255, cv2.THRESH_BINARY_INV)
        y_lo = by + int(bh * 0.07)
        y_hi = by + int(bh * 0.22)
        row_cov = (dark_all[y_lo:y_hi, bx + 20 : bx + bw - 20] > 0).mean(axis=1)
        # Find the lowest solid horizontal border line (>70% row coverage) — the Answer Frame's top bar
        bar_indices = np.where(row_cov >= 0.70)[0]
        if bar_indices.size > 0:
            # Take the top edge of the last full-width dark bar in [y_lo..y_hi]
            split_y = y_lo + int(bar_indices[-1]) - 18
            # Walk back up through the contiguous thick black bar (~18-25px) to find its top edge
            idx_last = int(bar_indices[-1])
            while idx_last > 0 and row_cov[idx_last - 1] >= 0.55:
                idx_last -= 1
            split_y = max(by + 10, y_lo + idx_last - 2)
        else:
            split_y = y_lo + int(np.argmin(row_cov))
        masked_gray = gray.copy()
        masked_gray[:split_y, :] = 255
        sub_boxes = _find_large_boxes(masked_gray)
        for cnt, r_cand, _ in sub_boxes:
            if r_cand[3] > r_cand[2]:
                best_c, best_rect = cnt, r_cand
                break

    ordered_pts, intact_quad = _fit_quad_from_broken_contour(best_c, best_rect)
    dst = np.array([[0, 0], [CANONICAL_W - 1, 0], [CANONICAL_W - 1, CANONICAL_H - 1], [0, CANONICAL_H - 1]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(ordered_pts, dst)
    warped = cv2.warpPerspective(oriented_bgr, m, (CANONICAL_W, CANONICAL_H), flags=cv2.INTER_AREA)

    gray_w = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
    blue_ch = warped[:, :, 0]
    red_ch = warped[:, :, 2]
    # Orange dropout signature: orange ink has R >> B while black ink/white paper have R ~ B
    orange_map = np.clip(red_ch.astype(np.int16) - blue_ch.astype(np.int16), 0, 255).astype(np.uint8)

    # Verify outer border continuity along all 4 perimeter edges (catches torn/folded corner occlusions)
    _, border_dark = cv2.threshold(gray_w, 160, 255, cv2.THRESH_BINARY_INV)
    top_cov = float(np.mean(border_dark[:22, 20:-20].max(axis=0) > 0))
    bot_cov = float(np.mean(border_dark[-22:, 20:-20].max(axis=0) > 0))
    left_cov = float(np.mean(border_dark[20:-20, :22].max(axis=1) > 0))
    right_cov = float(np.mean(border_dark[20:-20, -22:].max(axis=1) > 0))
    border_intact = intact_quad and min(top_cov, bot_cov, left_cov, right_cov) >= 0.88

    occluded_quads: list[str] = []
    if not border_intact:
        if float(np.mean(border_dark[-22:, :350].max(axis=0) > 0)) < 0.70 or float(np.mean(border_dark[1200:, :22].max(axis=1) > 0)) < 0.70:
            occluded_quads.append("BOTTOM_LEFT")
        if float(np.mean(border_dark[-22:, -350:].max(axis=0) > 0)) < 0.70 or float(np.mean(border_dark[1200:, -22:].max(axis=1) > 0)) < 0.70:
            occluded_quads.append("BOTTOM_RIGHT")

    total_q = expected_total_questions or detect_layout_question_count(red_ch, orange_map)

    return RectifiedSheet(
        warped_bgr=warped,
        red_ch=red_ch,
        gray_ch=gray_w,
        blue_ch=blue_ch,
        orange_map=orange_map,
        frame_rect=best_rect,
        orientation_deg=orientation_deg,
        border_intact=border_intact,
        border_sides_coverage=(round(top_cov, 3), round(right_cov, 3), round(bot_cov, 3), round(left_cov, 3)),
        occluded_quadrants=occluded_quads,
        inferred_total_questions=total_q,
    )


def _fit_column_peaks(
    sheet: RectifiedSheet,
    nom_xs: tuple[float, float, float, float],
    nom_ys: np.ndarray,
    radius: int,
) -> tuple[list[tuple[float, float, float, float]], np.ndarray]:
    """
    Refine per-row (A, B, C, D) X centers (linear top-to-bottom drift compensation)
    and uniform Y endpoints for one question column using symmetric orange-circle
    presence so dense student marks in A or D never pull grid alignment sideways.
    """
    # Use symmetric orange ink (empty bubbles) clipped cleanly, ignoring dark pencil fill weight
    sym_org = (sheet.orange_map > 16).astype(np.float32)
    org_f = np.clip(sheet.orange_map.astype(np.float32) - 14.0, 0.0, 80.0)
    dark_f = np.clip(235.0 - sheet.red_ch.astype(np.float32), 0.0, 90.0) * 0.25
    loc = org_f + dark_f

    n_rows = len(nom_ys)

    def _fit_xs_band(y_lo: int, y_hi: int) -> list[float]:
        band = sym_org[y_lo:y_hi, :].mean(axis=0)
        best_s = -1.0
        best_res = list(nom_xs)
        for dx in range(-14, 15, 2):
            for sx in (-8, -4, 0, 4, 8, 12):
                cand = [
                    nom_xs[0] + dx - sx * 0.5,
                    nom_xs[1] + dx - sx * 0.16,
                    nom_xs[2] + dx + sx * 0.16,
                    nom_xs[3] + dx + sx * 0.5,
                ]
                sc = sum(
                    float(band[max(0, int(round(cx)) - 5) : min(CANONICAL_W, int(round(cx)) + 6)].mean())
                    for cx in cand
                )
                if sc > best_s:
                    best_s = sc
                    best_res = cand
        return best_res

    xs_top = _fit_xs_band(60, 720)
    xs_bot = _fit_xs_band(860, CANONICAL_H - 80)

    # Fit smooth linear Y start & end across the column (avoids single-row jump from smudges like Q17)
    x_min = max(25, int(round(min(xs_top[0], xs_bot[0]) - radius)))
    x_max = min(CANONICAL_W - 25, int(round(max(xs_top[-1], xs_bot[-1]) + radius)))
    row_prof = loc[:, x_min:x_max].mean(axis=1)
    row_prof = cv2.GaussianBlur(row_prof.reshape(-1, 1), (1, 7), 0).ravel()

    y0_nom = float(nom_ys[0])
    y1_nom = float(nom_ys[-1])
    best_y_score = -1.0
    best_y0, best_y1 = y0_nom, y1_nom
    for dy0 in range(-14, 15, 2):
        for dy1 in range(-14, 15, 2):
            cand_ys = np.linspace(y0_nom + dy0, y1_nom + dy1, n_rows)
            score = sum(
                float(row_prof[max(22, int(round(cy)) - 3) : min(CANONICAL_H - 22, int(round(cy)) + 4)].mean())
                for cy in cand_ys
            )
            if score > best_y_score:
                best_y_score = score
                best_y0 = y0_nom + dy0
                best_y1 = y1_nom + dy1

    fitted_ys = np.linspace(best_y0, best_y1, n_rows, dtype=np.float32)
    per_row_xs: list[tuple[float, float, float, float]] = []
    denom = max(n_rows - 1, 1)
    for r in range(n_rows):
        t = r / denom
        per_row_xs.append(
            (
                xs_top[0] * (1.0 - t) + xs_bot[0] * t,
                xs_top[1] * (1.0 - t) + xs_bot[1] * t,
                xs_top[2] * (1.0 - t) + xs_bot[2] * t,
                xs_top[3] * (1.0 - t) + xs_bot[3] * t,
            )
        )
    return per_row_xs, fitted_ys


def compute_grid_coordinates(sheet: RectifiedSheet, total_questions: int | None = None) -> list[dict[str, Any]]:
    """
    Compute canonical (x, y, r) bubble centers for every question 1..90 or 1..100,
    with per-column orange-dropout linear top/bottom drift compensation.
    """
    tq = total_questions or sheet.inferred_total_questions
    if tq >= 95:
        row_counts = (33, 33, 34)
        ys_grid_full = np.linspace(ROW_Y_START_100, ROW_Y_END_100, 34)
        radius = 12
    else:
        row_counts = (30, 30, 30)
        ys_grid_full = np.linspace(ROW_Y_START_90, ROW_Y_END_90, 30)
        radius = 13

    questions: list[dict[str, Any]] = []
    q_num = 1
    for col_idx, n_rows in enumerate(row_counts):
        nom_ys_col = ys_grid_full[:n_rows]
        per_row_xs, col_ys = _fit_column_peaks(sheet, COL_OPTION_XS[col_idx], nom_ys_col, radius)
        for r_idx in range(n_rows):
            cy = float(col_ys[r_idx])
            opt_xs = per_row_xs[r_idx]
            boxes = [(int(round(cx)), int(round(cy)), radius) for cx in opt_xs]
            questions.append(
                {
                    "question_number": q_num,
                    "column_index": col_idx,
                    "row_index": r_idx,
                    "bubbles": boxes,
                    "bbox": {
                        "x": max(0, int(round(opt_xs[0] - radius - 8))),
                        "y": max(0, int(round(cy - radius - 4))),
                        "w": int(round((opt_xs[-1] - opt_xs[0]) + 2 * radius + 16)),
                        "h": int(round(2 * radius + 8)),
                        "page_width": CANONICAL_W,
                        "page_height": CANONICAL_H,
                    },
                }
            )
            q_num += 1
    return questions


FEATURE_NAMES: tuple[str, ...] = (
    "red_core_darkness",      # Normalized darkness in Red channel inside inner circle (drops out orange ink!)
    "red_inner_fill",         # Adaptive/Otsu dark pixel fraction in Red channel inner circle
    "gray_core_darkness",     # Normalized darkness in Luminance Gray inside inner circle
    "blue_inner_fill",        # Dark pixel fraction in Blue channel (sensitive to lighter ink/orange boundary)
    "rim_to_core_ratio",      # Core darkness vs ring darkness (filled center vs hollow ring)
    "dark_px_ratio_strict",   # Fraction of inner pixels < row_bg * 0.58 in Red channel
    "dark_px_ratio_mid",      # Fraction of inner pixels < row_bg * 0.78 in Red channel
    "dark_px_ratio_faint",    # Fraction of inner pixels < row_bg * 0.88 in Red channel
    "quad_variance",          # Max-min fill variance across 4 quadrants (detects partial fills/ticks)
    "orange_suppression",     # Orange intensity remaining inside inner core vs blank paper
    "rel_row_z_red",          # Z-score of red_core_darkness relative to the 4 options in same question row
    "rel_row_diff_max",       # Current option red_core_darkness minus highest OTHER option in row
    "rel_row_diff_min",       # Current option red_core_darkness minus lowest option (row baseline) in row
    "rel_row_ratio_sum",      # Share of total row darkness concentrated in this option
    "rel_row_z_mid",          # Z-score of dark_px_ratio_mid within the 4 options of this row
    "row_blank_signal",       # Whether max orange/gray activity in cell suggests missing/occluded region
)


def extract_row_bubble_features(sheet: RectifiedSheet, q_spec: dict[str, Any]) -> tuple[np.ndarray, float]:
    """
    Extract a (4, 16) float32 feature matrix for options A, B, C, D of a single question,
    plus a `cell_visibility` score (checks whether the cell is torn/occluded white void).
    """
    bubbles = q_spec["bubbles"]
    rx0 = max(0, q_spec["bbox"]["x"] - 18)
    ry0 = max(0, q_spec["bbox"]["y"] - 8)
    rx1 = min(CANONICAL_W, q_spec["bbox"]["x"] + q_spec["bbox"]["w"] + 18)
    ry1 = min(CANONICAL_H, q_spec["bbox"]["y"] + q_spec["bbox"]["h"] + 8)

    red_band = sheet.red_ch[ry0:ry1, rx0:rx1]
    gray_band = sheet.gray_ch[ry0:ry1, rx0:rx1]
    blue_band = sheet.blue_ch[ry0:ry1, rx0:rx1]
    org_band = sheet.orange_map[ry0:ry1, rx0:rx1]

    row_bg_red = float(np.percentile(red_band, 85)) if red_band.size else 245.0
    row_bg_gray = float(np.percentile(gray_band, 85)) if gray_band.size else 242.0
    # Cell visibility measures minimum per-option orange/ink energy so partial torn corners are caught cleanly
    opt_vis_list = []
    for cx, cy, rad in bubbles:
        vx0 = max(0, cx - rad - 4)
        vy0 = max(0, cy - rad - 4)
        vx1 = min(CANONICAL_W, cx + rad + 5)
        vy1 = min(CANONICAL_H, cy + rad + 5)
        ob = sheet.orange_map[vy0:vy1, vx0:vx1]
        gb = sheet.gray_ch[vy0:vy1, vx0:vx1]
        opt_vis_list.append(float(np.mean(ob > 15) + np.mean(gb < 210)))
    cell_visibility = min(opt_vis_list) if opt_vis_list else 0.0

    raw_rows: list[list[float]] = []
    for cx, cy, rad in bubbles:
        r_in = max(4, int(round(rad * 0.72)))
        r_rim_in = max(r_in + 1, int(round(rad * 0.85)))
        r_rim_out = int(round(rad * 1.18))

        x0 = max(0, cx - r_rim_out)
        y0 = max(0, cy - r_rim_out)
        x1 = min(CANONICAL_W, cx + r_rim_out + 1)
        y1 = min(CANONICAL_H, cy + r_rim_out + 1)
        patch_w = x1 - x0
        patch_h = y1 - y0
        lcx = cx - x0
        lcy = cy - y0

        yy, xx = np.ogrid[:patch_h, :patch_w]
        dist2 = (xx - lcx) ** 2 + (yy - lcy) ** 2
        inner_mask = dist2 <= (r_in * r_in)
        rim_mask = (dist2 >= (r_rim_in * r_rim_in)) & (dist2 <= (r_rim_out * r_rim_out))

        p_red = sheet.red_ch[y0:y1, x0:x1]
        p_gray = sheet.gray_ch[y0:y1, x0:x1]
        p_blue = sheet.blue_ch[y0:y1, x0:x1]
        p_org = sheet.orange_map[y0:y1, x0:x1]

        in_red = p_red[inner_mask]
        in_gray = p_gray[inner_mask]
        in_blue = p_blue[inner_mask]
        in_org = p_org[inner_mask]
        rim_red = p_red[rim_mask]

        denom_r = max(row_bg_red, 1.0)
        denom_g = max(row_bg_gray, 1.0)

        red_core_dark = max(0.0, min(1.0, (row_bg_red - float(in_red.mean())) / denom_r))
        gray_core_dark = max(0.0, min(1.0, (row_bg_gray - float(in_gray.mean())) / denom_g))
        red_inner_fill = float(np.mean(in_red < max(30.0, row_bg_red * 0.82)))
        blue_inner_fill = float(np.mean(in_blue < max(30.0, denom_g * 0.78)))

        rim_dark = max(0.0, (row_bg_red - float(rim_red.mean())) / denom_r) if rim_red.size else 0.0
        rim_to_core = red_core_dark / max(rim_dark + 0.04, 0.04)

        dark_strict = float(np.mean(in_red < max(25.0, row_bg_red * 0.58)))
        dark_mid = float(np.mean(in_red < max(35.0, row_bg_red * 0.78)))
        dark_faint = float(np.mean(in_red < max(45.0, row_bg_red * 0.88)))

        # Quadrant variance across 4 sectors inside inner mask
        q_vals = []
        for q_cond in (
            (xx <= lcx) & (yy <= lcy),
            (xx > lcx) & (yy <= lcy),
            (xx <= lcx) & (yy > lcy),
            (xx > lcx) & (yy > lcy),
        ):
            qm = inner_mask & q_cond
            if np.any(qm):
                q_vals.append(float(np.mean(p_red[qm] < max(35.0, row_bg_red * 0.82))))
        quad_var = (max(q_vals) - min(q_vals)) if len(q_vals) >= 2 else 0.0
        org_sup = float(np.mean(in_org)) / 64.0

        raw_rows.append(
            [
                red_core_dark,
                red_inner_fill,
                gray_core_dark,
                blue_inner_fill,
                min(4.0, rim_to_core),
                dark_strict,
                dark_mid,
                dark_faint,
                quad_var,
                min(2.0, org_sup),
            ]
        )

    mat = np.zeros((len(bubbles), len(FEATURE_NAMES)), dtype=np.float32)
    base = np.array(raw_rows, dtype=np.float32)
    mat[:, :10] = base

    rc = base[:, 0]
    dm = base[:, 6]
    rc_mean = float(rc.mean())
    rc_std = max(float(rc.std()), 0.025)
    dm_mean = float(dm.mean())
    dm_std = max(float(dm.std()), 0.04)
    rc_sum = max(float(rc.sum()), 0.04)
    rc_min = float(rc.min())

    for i in range(len(bubbles)):
        other_max = max((float(rc[j]) for j in range(len(bubbles)) if j != i), default=0.0)
        mat[i, 10] = (float(rc[i]) - rc_mean) / rc_std
        mat[i, 11] = float(rc[i]) - other_max
        mat[i, 12] = float(rc[i]) - rc_min
        mat[i, 13] = float(rc[i]) / rc_sum
        mat[i, 14] = (float(dm[i]) - dm_mean) / dm_std
        mat[i, 15] = min(2.0, cell_visibility * 10.0)

    return mat, cell_visibility
