import math
import re
import shutil
from dataclasses import dataclass, field
import cv2
import numpy as np
import pymupdf
from django.conf import settings

from .classifier import calibrate_confidence, classify_bubble_row, confidence_tier_for, evaluate_calibration_metrics
from .preprocessing import enhance_gray_for_omr, preprocess_page_image
from .tam_inference import TamSheetInferenceResult, detect_tam_sheet_from_image, is_tamaulipas_sheet
from .templates import get_template

try:
    import pytesseract  # type: ignore[import-untyped]
except ImportError:
    pytesseract = None

try:
    from paddleocr import PaddleOCR  # type: ignore[import-not-found]
except ImportError:
    PaddleOCR = None


VALID_OPTION_LETTERS = {"A", "B", "C", "D", "E"}

ANSWER_LINE_RE = re.compile(
    r"(?:^|\b)(?:Q\.?\s*)?(\d{1,3})\s*[-–—.):]+\s*([A-Ea-e,\s/&?\[\]\*xX-]+?)(?=\s*(?:\b(?:Q\.?\s*)?\d{1,3}\s*[-–—.):]+|$|\n))"
)

QUESTION_OPTION_SIMPLE_RE = re.compile(
    r"^\s*(?:Q\.?\s*)?(\d{1,3})\s*[-–—.):\s]+\s*(.+?)\s*$",
    re.IGNORECASE,
)

BLANK_DASH_LINE_RE = re.compile(
    r"^\s*(?:Q\.?\s*)?(\d{1,3})\s*[-–—.):]+\s*$"
)

STANDALONE_QNUM_RE = re.compile(
    r"^\s*(?:Q(?:uestion)?\.?\s*)?0*(\d{1,3})\s*[.):]?\s*$",
    re.IGNORECASE,
)

SPACE_PAIR_MULTI_RE = re.compile(
    r"(?:^|\s)Q\.?\s*0*(\d{1,3})\s+([A-E](?:\s*[,/&|]\s*[A-E])*)\b",
    re.IGNORECASE,
)

PAIRABLE_ANSWER_VAL_RE = re.compile(
    r"^\s*(?:[A-E](?:\s*[,/&|]\s*[A-E])*|[A-E]{2,4}|[-]|BLANK|UNATTEMPTED|NA|NONE|\[BLANK\])\s*$",
    re.IGNORECASE,
)


@dataclass
class ExtractedQuestionItem:
    question_number: int
    extracted_options: list[str]
    extracted_text: str
    raw_confidence: float
    calibrated_confidence: float
    recognition_method: str
    source_page: int
    bounding_box: dict
    review_status: str
    detection_status: str = "UNCERTAIN"
    confidence_tier: str = "LOW"
    review_required: bool = True
    is_blank: bool = False
    anomaly_flags: list[str] = field(default_factory=list)
    secondary_pass_used: bool = False


def _run_raster_ocr(img_bgr: np.ndarray) -> tuple[str, float]:
    """
    Attempt OCR using PaddleOCR if available, else Tesseract if binary is present.
    Returns (text, raw_confidence).
    """
    if PaddleOCR is not None:
        try:
            ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            res = ocr.ocr(img_bgr, cls=True)
            lines = []
            confs = []
            for block in res or []:
                for item in block or []:
                    if len(item) >= 2 and isinstance(item[1], (list, tuple)):
                        lines.append(str(item[1][0]))
                        confs.append(float(item[1][1]))
            if lines:
                return "\n".join(lines), sum(confs) / len(confs)
        except Exception:
            pass

    if pytesseract is not None and shutil.which("tesseract"):
        try:
            gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
            data = pytesseract.image_to_data(gray, output_type=pytesseract.Output.DICT)
            words = []
            confs = []
            current_line = None
            line_buf = []
            for i, text in enumerate(data.get("text", [])):
                tok = (text or "").strip()
                conf = float(data["conf"][i]) if str(data["conf"][i]) != "-1" else -1.0
                line_num = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                if current_line is not None and line_num != current_line and line_buf:
                    words.append(" ".join(line_buf))
                    line_buf = []
                current_line = line_num
                if tok:
                    line_buf.append(tok)
                    if conf >= 0:
                        confs.append(conf / 100.0)
            if line_buf:
                words.append(" ".join(line_buf))
            avg_conf = (sum(confs) / len(confs)) if confs else 0.5
            return "\n".join(words), avg_conf
        except Exception:
            pass

    return "", 0.0


def parse_answer_lines_text(
    text: str,
    *,
    source_page: int,
    page_width: int,
    page_height: int,
    total_questions: int,
    method: str = "HANDWRITING_OCR",
    base_confidence: float = 0.90,
) -> list[ExtractedQuestionItem]:
    results: dict[int, ExtractedQuestionItem] = {}
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    line_idx = 0
    while line_idx < len(lines):
        cur_line_idx = line_idx
        line = lines[line_idx]
        lower = line.lower()
        if any(k in lower for k in ("name:", "roll", "institution", "set:", "exam:", "date:")):
            line_idx += 1
            continue

        matches = list(ANSWER_LINE_RE.finditer(line))
        if not matches:
            space_pairs = list(SPACE_PAIR_MULTI_RE.finditer(line))
            if len(space_pairs) > 1:
                matches = space_pairs
            else:
                m = QUESTION_OPTION_SIMPLE_RE.match(line)
                if m:
                    matches = [m]
                else:
                    mb = BLANK_DASH_LINE_RE.match(line)
                    if mb:
                        q_num_b = int(mb.group(1))
                        if 1 <= q_num_b <= total_questions and q_num_b not in results:
                            cal_c = calibrate_confidence(base_confidence, method)
                            results[q_num_b] = ExtractedQuestionItem(
                                question_number=q_num_b,
                                extracted_options=[],
                                extracted_text=line,
                                raw_confidence=base_confidence,
                                calibrated_confidence=cal_c,
                                recognition_method=method,
                                source_page=source_page,
                                bounding_box={
                                    "x": int(page_width * 0.08),
                                    "y": int((line_idx / max(len(lines), 1)) * page_height),
                                    "w": int(page_width * 0.84),
                                    "h": max(32, int(page_height / max(len(lines), 1))),
                                    "page_width": page_width,
                                    "page_height": page_height,
                                },
                                review_status="AUTO_ACCEPTED" if confidence_tier_for(cal_c) == "HIGH" else "NEEDS_REVIEW",
                                detection_status="BLANK",
                                confidence_tier=confidence_tier_for(cal_c),
                                review_required=confidence_tier_for(cal_c) != "HIGH",
                                is_blank=True,
                                anomaly_flags=[],
                            )
                        line_idx += 1
                        continue

                    # Support table-extracted PDFs where Q# and answer option split across adjacent lines (e.g. "Q01\nB")
                    mq = STANDALONE_QNUM_RE.match(line)
                    if mq and line_idx + 1 < len(lines) and PAIRABLE_ANSWER_VAL_RE.match(lines[line_idx + 1]):
                        paired_m = QUESTION_OPTION_SIMPLE_RE.match(f"{mq.group(1)} - {lines[line_idx + 1]}")
                        if paired_m:
                            line = f"{line} {lines[line_idx + 1]}"
                            matches = [paired_m]
                            line_idx += 1

        line_idx += 1

        for m in matches:
            try:
                q_num = int(m.group(1))
            except ValueError:
                continue
            raw_val = m.group(2).strip()
            flags: list[str] = []
            review_status = "AUTO_ACCEPTED"
            detection_status = "UNCERTAIN"
            is_blank = False

            if q_num < 1 or q_num > total_questions:
                flags.append("INVALID_QUESTION_NUMBER")
                review_status = "INVALID_QUESTION"
                detection_status = "INVALID_REGION"

            if any(sym in raw_val for sym in ("/", "?", "*", "~~", "->")):
                flags.append("AMBIGUOUS_OR_OVERWRITTEN")

            upper_clean = raw_val.upper()
            if upper_clean in ("-", "BLANK", "UNATTEMPTED", "NA", "NONE", "[BLANK]"):
                options: list[str] = []
                is_blank = True
                raw_conf = base_confidence
                if detection_status != "INVALID_REGION":
                    detection_status = "BLANK"
            else:
                tokens = re.findall(r"\b([A-E])\b", upper_clean)
                if not tokens and re.fullmatch(r"[A-E]{1,4}", upper_clean.replace(",", "").replace(" ", "")):
                    tokens = list(upper_clean.replace(",", "").replace(" ", ""))
                options = sorted(set(t for t in tokens if t in VALID_OPTION_LETTERS))

                if not options:
                    flags.append("UNRECOGNIZED_RESPONSE")
                    raw_conf = 0.30
                    if detection_status != "INVALID_REGION":
                        detection_status = "UNCERTAIN"
                elif len(options) > 1:
                    flags.append("MULTIPLE_OPTIONS")
                    raw_conf = min(base_confidence, 0.72)
                    if detection_status != "INVALID_REGION":
                        detection_status = "MULTIPLE_MARKS"
                else:
                    raw_conf = base_confidence
                    if detection_status != "INVALID_REGION":
                        detection_status = "UNCERTAIN" if "AMBIGUOUS_OR_OVERWRITTEN" in flags else options[0]

            cal_conf = calibrate_confidence(raw_conf, method)
            tier = confidence_tier_for(cal_conf)
            if flags and "INVALID_QUESTION_NUMBER" not in flags:
                review_status = "NEEDS_REVIEW"
                if "AMBIGUOUS_OR_OVERWRITTEN" in flags:
                    detection_status = "UNCERTAIN"
            elif review_status != "INVALID_QUESTION" and tier != "HIGH":
                review_status = "NEEDS_REVIEW"

            review_req = review_status != "AUTO_ACCEPTED"
            y_norm = int((cur_line_idx / max(len(lines), 1)) * page_height)
            bbox = {
                "x": int(page_width * 0.08),
                "y": y_norm,
                "w": int(page_width * 0.84),
                "h": max(32, int(page_height / max(len(lines), 1))),
                "page_width": page_width,
                "page_height": page_height,
            }

            if q_num in results:
                existing = results[q_num]
                existing.anomaly_flags = sorted(set(existing.anomaly_flags + ["DUPLICATE_QUESTION_NUMBER"]))
                existing.review_status = "NEEDS_REVIEW"
                existing.detection_status = "UNCERTAIN"
                existing.review_required = True
                existing.extracted_text = f"{existing.extracted_text} | {line}"
            else:
                results[q_num] = ExtractedQuestionItem(
                    question_number=q_num,
                    extracted_options=options,
                    extracted_text=line,
                    raw_confidence=raw_conf,
                    calibrated_confidence=cal_conf,
                    recognition_method=method,
                    source_page=source_page,
                    bounding_box=bbox,
                    review_status=review_status,
                    detection_status=detection_status,
                    confidence_tier=tier,
                    review_required=review_req,
                    is_blank=is_blank,
                    anomaly_flags=flags,
                )

    return [results[k] for k in sorted(results.keys())]


def _tam_predictions_to_extracted(res: TamSheetInferenceResult, *, source_page: int) -> list[ExtractedQuestionItem]:
    return [
        ExtractedQuestionItem(
            question_number=pred.question_number,
            extracted_options=pred.extracted_options,
            extracted_text=pred.extracted_text,
            raw_confidence=pred.raw_confidence,
            calibrated_confidence=pred.calibrated_confidence,
            recognition_method="OMR_BUBBLE",
            source_page=source_page,
            bounding_box=pred.bounding_box,
            review_status=pred.review_status,
            detection_status=pred.detection_status,
            confidence_tier=pred.confidence_tier,
            review_required=pred.review_required,
            is_blank=pred.is_blank,
            anomaly_flags=pred.anomaly_flags,
            secondary_pass_used=False,
        )
        for pred in res.predictions
    ]


def detect_omr_bubbles_from_image(
    img_bgr: np.ndarray,
    *,
    source_page: int,
    total_questions: int,
    options_per_question: int = 4,
    template_name: str = "AUTO",
    question_offset: int = 0,
    quality: dict | None = None,
) -> list[ExtractedQuestionItem]:
    """
    Configurable OpenCV bubble/mark detector with multi-feature classification,
    adaptive + Otsu dual-thresholding, and secondary medium-confidence pass.
    Routes Tamaulipas 3-column sheets directly through the calibrated orange-dropout
    ML ensemble when selected or auto-detected.
    """
    tname_upper = (template_name or "AUTO").strip().upper()
    if tname_upper in ("TAM_3COL_90", "TAM_3COL_100") or (
        tname_upper == "AUTO" and is_tamaulipas_sheet(img_bgr)
    ):
        tam_res = detect_tam_sheet_from_image(
            img_bgr,
            total_questions=total_questions,
            template_name=tname_upper,
            question_offset=question_offset,
        )
        if tam_res is not None:
            return _tam_predictions_to_extracted(tam_res, source_page=source_page)
        if tname_upper in ("TAM_3COL_90", "TAM_3COL_100"):
            return []

    tmpl = get_template(template_name)
    opt_count = tmpl.options_per_question if template_name != "AUTO" else options_per_question
    opt_letters = tmpl.option_letters[:opt_count] if template_name != "AUTO" else ("A", "B", "C", "D", "E")[:opt_count]

    h, w = img_bgr.shape[:2]
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    _, otsu_inv = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)

    # Secondary enhanced pass image (CLAHE + Otsu)
    enhanced_gray, q_info = enhance_gray_for_omr(img_bgr)
    scan_quality = quality or q_info
    _, enhanced_bin = cv2.threshold(enhanced_gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)

    # Extract circular bubble candidates across raw (blur 3x3), morph-opened, and CLAHE-enhanced masks,
    # picking whichever preserves the most intact multi-option rows (protects 1-2px thin hollow circles
    # from MORPH_OPEN erosion while still handling noisy scans).
    blur3 = cv2.GaussianBlur(gray, (3, 3), 0)
    _, raw_otsu_inv = cv2.threshold(blur3, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    morph_otsu_inv = cv2.morphologyEx(otsu_inv, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))

    min_dim = max(10, int(min(w, h) * 0.011))
    max_dim = int(min(w, h) * 0.09)

    def _discover_rows_from_mask(mask_bin: np.ndarray) -> tuple[tuple[int, int], float, list[list[tuple[int, int, int, int]]]]:
        work = mask_bin.copy()
        ext_cnts, _ = cv2.findContours(work, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in ext_cnts:
            _, _, bw, bh = cv2.boundingRect(c)
            if bw > w * 0.72 and bh > h * 0.72:
                cv2.drawContours(work, [c], -1, 0, thickness=max(10, int(min(w, h) * 0.015)))

        cnts, _ = cv2.findContours(work, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        raw_cands: list[tuple[int, int, int, int]] = []
        for cnt in cnts:
            x, y, bw, bh = cv2.boundingRect(cnt)
            if not (min_dim <= bw <= max_dim and min_dim <= bh <= max_dim):
                continue
            aspect = bw / float(bh)
            if not (0.72 <= aspect <= 1.38):
                continue
            perimeter = cv2.arcLength(cnt, True)
            area = cv2.contourArea(cnt)
            if perimeter <= 0 or area <= 0:
                continue
            circularity = (4.0 * math.pi * area) / (perimeter * perimeter)
            if circularity < 0.68:
                continue
            raw_cands.append((x, y, bw, bh))

        if len(raw_cands) < opt_count:
            return (0, 0), 0.0, []

        widths = sorted(b[2] for b in raw_cands)
        ref_w = float(widths[int(len(widths) * 0.75)])
        cands = [b for b in raw_cands if 0.62 * ref_w <= b[2] <= 1.48 * ref_w]
        if len(cands) < opt_count:
            return (0, 0), ref_w, []

        cands.sort(key=lambda b: b[1])
        grouped_rows: list[list[tuple[int, int, int, int]]] = []
        r_tol = max(10, int(sum(b[3] for b in cands) / len(cands) * 0.62))
        for b in cands:
            cy = b[1] + b[3] / 2.0
            placed = False
            for r in grouped_rows:
                avg_cy = sum(it[1] + it[3] / 2.0 for it in r) / len(r)
                if abs(cy - avg_cy) <= r_tol:
                    r.append(b)
                    placed = True
                    break
            if not placed:
                grouped_rows.append([b])

        valid_row_cnt = sum(
            1 for r in grouped_rows if len(r) in (opt_count, opt_count * 2, opt_count * 3)
        )
        return (valid_row_cnt, len(cands)), ref_w, grouped_rows

    best_score = (-1, -1)
    ref_width = 0.0
    rows: list[list[tuple[int, int, int, int]]] = []
    for mask_cand in (raw_otsu_inv, morph_otsu_inv, enhanced_bin):
        sc, rw, grp_rows = _discover_rows_from_mask(mask_cand)
        if sc > best_score:
            best_score = sc
            ref_width = rw
            rows = grp_rows

    if best_score[0] == 0:
        closed_inv = cv2.morphologyEx(raw_otsu_inv, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
        sc, rw, grp_rows = _discover_rows_from_mask(closed_inv)
        if sc > best_score:
            best_score = sc
            ref_width = rw
            rows = grp_rows

    if not rows:
        return []

    def _is_plausible_grid_partial(
        bkt: list[tuple[int, int, int, int]],
        samples: list[list[tuple[int, int, int, int]]],
        med_w: int,
        med_h: int,
    ) -> bool:
        if not samples:
            return False
        if not all(0.72 * med_w <= b[2] <= 1.38 * med_w and 0.72 * med_h <= b[3] <= 1.38 * med_h for b in bkt):
            return False
        if len(samples) >= 2:
            ys = sorted(float(np.median([it[1] for it in s])) for s in samples)
            diffs = np.diff(ys)
            step = float(np.median(diffs)) if diffs.size > 0 and float(np.median(diffs)) > 0 else med_h * 2.0
            row_y = float(np.median([it[1] for it in bkt]))
            if row_y < ys[0] - 1.35 * step or row_y > ys[-1] + 1.35 * step:
                return False
        return True

    def _reconstruct_partial_row(
        sr: list[tuple[int, int, int, int]],
        slot_xs: list[float],
        med_w: int,
        med_h: int,
    ) -> list[tuple[int, int, int, int]]:
        if len(sr) == len(slot_xs):
            return sr
        if len(sr) < max(2, len(slot_xs) - 2) or len(sr) > len(slot_xs):
            return []
        row_y = int(round(sum(b[1] for b in sr) / len(sr)))
        matched: dict[int, tuple[int, int, int, int]] = {}
        tol_x = max(med_w * 0.85, (slot_xs[-1] - slot_xs[0]) / max(len(slot_xs) * 2.0, 1.0))
        for b in sr:
            best_k = min(range(len(slot_xs)), key=lambda k: abs(b[0] - slot_xs[k]))
            if best_k not in matched and abs(b[0] - slot_xs[best_k]) <= tol_x:
                matched[best_k] = b
        if len(matched) < len(sr) or len(matched) < max(2, len(slot_xs) - 2):
            return []
        reconstructed: list[tuple[int, int, int, int]] = []
        for k in range(len(slot_xs)):
            if k in matched:
                reconstructed.append(matched[k])
            else:
                sx = max(0, min(w - med_w, int(round(slot_xs[k]))))
                sy = max(0, min(h - med_h, row_y))
                reconstructed.append((sx, sy, med_w, med_h))
        return reconstructed

    # Support 1, 2, or 3 column layouts automatically (or explicit template)
    ordered_groups: list[list[tuple[int, int, int, int]]] = []
    col_count = 1
    if template_name == "TWO_COL_OMR_4":
        col_count = 2
    elif template_name == "AUTO":
        multi2 = sum(1 for r in rows if len(r) == opt_count * 2)
        multi3 = sum(1 for r in rows if len(r) == opt_count * 3)
        single = sum(1 for r in rows if len(r) == opt_count)
        if multi3 > single and multi3 >= multi2:
            col_count = 3
        elif multi2 > single:
            col_count = 2

    if col_count > 1:
        cols: list[list[list[tuple[int, int, int, int]]]] = [[] for _ in range(col_count)]
        full_col_samples: list[list[list[tuple[int, int, int, int]]]] = [[] for _ in range(col_count)]
        sorted_rows = [sorted(r, key=lambda item: item[0]) for r in rows]
        for sr in sorted_rows:
            if len(sr) == opt_count * col_count:
                for c_idx in range(col_count):
                    full_col_samples[c_idx].append(sr[c_idx * opt_count : (c_idx + 1) * opt_count])
            elif len(sr) == opt_count:
                avg_x = sum(b[0] for b in sr) / len(sr)
                c_idx = min(col_count - 1, max(0, int((avg_x / max(w, 1)) * col_count)))
                full_col_samples[c_idx].append(sr)

        col_slot_xs: list[list[float] | None] = []
        col_med_sizes: list[tuple[int, int]] = []
        for c_idx in range(col_count):
            samples = full_col_samples[c_idx]
            if samples:
                col_slot_xs.append(
                    [float(np.median([s[k][0] for s in samples])) for k in range(opt_count)]
                )
                mw = int(round(float(np.median([b[2] for s in samples for b in s]))))
                mh = int(round(float(np.median([b[3] for s in samples for b in s]))))
                col_med_sizes.append((mw, mh))
            else:
                col_slot_xs.append(None)
                col_med_sizes.append((int(ref_width), int(ref_width)))

        for sr in sorted_rows:
            if len(sr) == opt_count * col_count:
                for c_idx in range(col_count):
                    cols[c_idx].append(sr[c_idx * opt_count : (c_idx + 1) * opt_count])
            elif len(sr) == opt_count:
                avg_x = sum(b[0] for b in sr) / len(sr)
                c_idx = min(col_count - 1, max(0, int((avg_x / max(w, 1)) * col_count)))
                cols[c_idx].append(sr)
            elif len(sr) >= 2:
                # Split by column regions and reconstruct missing slot if intact rows established slots
                buckets: list[list[tuple[int, int, int, int]]] = [[] for _ in range(col_count)]
                for b in sr:
                    c_idx = min(col_count - 1, max(0, int((b[0] / max(w, 1)) * col_count)))
                    buckets[c_idx].append(b)
                for c_idx, bkt in enumerate(buckets):
                    s_xs = col_slot_xs[c_idx]
                    if (
                        bkt
                        and s_xs is not None
                        and _is_plausible_grid_partial(bkt, full_col_samples[c_idx], col_med_sizes[c_idx][0], col_med_sizes[c_idx][1])
                    ):
                        rec = _reconstruct_partial_row(bkt, s_xs, col_med_sizes[c_idx][0], col_med_sizes[c_idx][1])
                        if rec:
                            cols[c_idx].append(rec)
        for col_rows in cols:
            ordered_groups.extend(col_rows)
    else:
        sorted_rows = [sorted(r, key=lambda item: item[0]) for r in rows]
        full_single = [sr for sr in sorted_rows if len(sr) == opt_count]
        slot_xs_1 = (
            [float(np.median([s[k][0] for s in full_single])) for k in range(opt_count)]
            if full_single
            else None
        )
        med_w1 = int(round(float(np.median([b[2] for s in full_single for b in s])))) if full_single else int(ref_width)
        med_h1 = int(round(float(np.median([b[3] for s in full_single for b in s])))) if full_single else int(ref_width)

        for sr in sorted_rows:
            if len(sr) == opt_count:
                ordered_groups.append(sr)
            elif len(sr) == opt_count * 2:
                ordered_groups.append(sr[:opt_count])
                ordered_groups.append(sr[opt_count:])
            elif (
                slot_xs_1 is not None
                and max(2, opt_count - 2) <= len(sr) < opt_count
                and _is_plausible_grid_partial(sr, full_single, med_w1, med_h1)
            ):
                rec = _reconstruct_partial_row(sr, slot_xs_1, med_w1, med_h1)
                if rec:
                    ordered_groups.append(rec)

    if not ordered_groups:
        return []

    extracted: list[ExtractedQuestionItem] = []
    for idx, row_boxes in enumerate(ordered_groups, start=1):
        q_num = question_offset + idx
        if q_num > total_questions:
            break
        res = classify_bubble_row(
            question_number=q_num,
            row_boxes=row_boxes,
            option_letters=opt_letters,
            gray=gray,
            binary_inv=otsu_inv,
            enhanced_gray=enhanced_gray,
            enhanced_bin=enhanced_bin,
            source_page=source_page,
            quality=scan_quality,
        )
        extracted.append(
            ExtractedQuestionItem(
                question_number=res.question_number,
                extracted_options=res.extracted_options,
                extracted_text=", ".join(res.extracted_options) if res.extracted_options else f"[{res.detection_status}]",
                raw_confidence=res.raw_confidence,
                calibrated_confidence=res.calibrated_confidence,
                recognition_method="OMR_BUBBLE",
                source_page=source_page,
                bounding_box=res.bounding_box,
                review_status=res.review_status,
                detection_status=res.detection_status,
                confidence_tier=res.confidence_tier,
                review_required=res.review_required,
                is_blank=res.is_blank,
                anomaly_flags=res.anomaly_flags,
                secondary_pass_used=res.secondary_pass_used,
            )
        )

    return extracted


PAGE_SET_MARKER_RE = re.compile(
    r"(?:OFFICIAL\s+ANSWER\s*KEY|ANSWER\s*KEY|PAPER\s*SET|QUESTION\s*PAPER|BOOKLET(?:\s*CODE)?|SET)\s*[:\-—]?\s*(?:SET\s+)?([A-D])\b",
    re.IGNORECASE,
)

_META_INLINE_NAME_RE = re.compile(
    r"(?:Student\s*Name|Candidate\s*Name|Full\s*Name|Name\s*of\s*Student|Name)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)
_META_INLINE_ROLL_RE = re.compile(
    r"(?:Roll\s*(?:No\.?|Number)|Reg(?:istration)?\s*(?:ID|No\.?)|Student\s*ID|Candidate\s*ID)\s*[:\-]\s*([A-Za-z0-9\-_/]+)",
    re.IGNORECASE,
)
_META_INLINE_INST_RE = re.compile(
    r"(?:Institution|College|School|Institute|Center|Centre|Department)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)
_META_INLINE_CLASS_RE = re.compile(
    r"(?:Class(?:\s*/\s*(?:Semester|Sem|Sec|Section))?|Semester|Course|Grade|Standard)\s*[:\-]\s*(.+)",
    re.IGNORECASE,
)
_META_INLINE_SUBJECT_RE = re.compile(r"(?:Subject|Topic)\s*[:\-]\s*(.+)", re.IGNORECASE)
_META_INLINE_EXAM_RE = re.compile(r"(?:Examination|Exam\s*Name)\s*[:\-]\s*(.+)", re.IGNORECASE)
_META_INLINE_EMAIL_RE = re.compile(r"(?:E-?mail)\s*[:\-]\s*([^\s,;]+@[^\s,;]+)", re.IGNORECASE)
_META_INLINE_SET_RE = re.compile(
    r"(?:Paper\s*Set|Question\s*Paper|Booklet(?:\s*Code)?|Set(?:\s*Code)?)\s*[:\-—]?\s*(?:SET\s+)?([A-D])\b",
    re.IGNORECASE,
)
_META_STANDALONE_SET_RE = re.compile(r"^\s*(?:SET|PAPER\s*SET)\s*[:\-—]?\s*([A-D])\s*$", re.IGNORECASE)

_SECTION_HEADING_SKIP_RE = re.compile(
    r"^(?:STUDENT\s+DETAILS|CANDIDATE\s+DETAILS|INSTRUCTIONS?|MCQ\s+(?:STUDENT\s+)?ANSWER\s+SHEET.*)$",
    re.IGNORECASE,
)

_LABEL_LINE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("full_name", re.compile(r"^(?:Student\s*Name|Candidate\s*Name|Full\s*Name|Name\s*of\s*Student|Name)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("roll_number", re.compile(r"^(?:Roll\s*(?:No\.?|Number)|Reg(?:istration)?\s*(?:ID|No\.?)|Student\s*ID|Candidate\s*ID)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("institution", re.compile(r"^(?:Institution|College|School|Institute|Center|Centre|Department)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("class_or_semester", re.compile(r"^(?:Class(?:\s*/\s*(?:Semester|Sem|Grade|Section))?|Semester|Course|Grade|Standard)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("subject", re.compile(r"^(?:Subject|Topic)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("examination", re.compile(r"^(?:Examination|Exam\s*Name)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("email", re.compile(r"^(?:E-?mail)\s*[:\-]?\s*$", re.IGNORECASE)),
    ("set_code", re.compile(r"^(?:Paper\s*Set|Question\s*Paper|Booklet(?:\s*Code)?|Set(?:\s*Code)?)\s*[:\-]?\s*$", re.IGNORECASE)),
]

_KNOWN_META_KEY_WORDS = {
    "student name", "candidate name", "full name", "name of student", "name",
    "roll no", "roll no.", "roll number", "reg id", "reg no", "reg no.",
    "registration id", "registration no", "registration no.", "student id", "candidate id",
    "institution", "college", "school", "institute", "center", "centre", "department",
    "class", "semester", "course", "grade", "standard", "class / semester", "class/semester",
    "subject", "topic", "examination", "exam name", "email", "e-mail",
    "paper set", "question paper", "booklet", "booklet code", "set", "set code",
}
_NOISE_META_KEY_WORDS = {
    "instruction", "instructions", "note", "notes", "total questions", "question paper",
    "synthetic", "sample", "watermark",
}
_INLINE_EXTRA_KV_RE = re.compile(r"^([A-Za-z][A-Za-z0-9\s/.-]{1,24})\s*[:\-]\s*(.{1,60})$")


def _clean_inline_value(val: str) -> str:
    # Stop before adjacent horizontal table headers if multiple fields sit on one line
    cleaned = re.split(
        r"(?:\s{2,}|\s*\|\s*|\s+(?:Roll\s*(?:No\.?|Number)|Reg(?:istration)?\s*(?:ID|No\.?)|Student\s*ID|Candidate\s*ID|Institution|College|School|Class|Semester|Subject|Examination|Paper\s*Set|Set(?:\s*Code)?|E-?mail)\s*[:\-])",
        val.strip(),
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return cleaned.strip()[:120]


def extract_student_metadata_from_text(text: str) -> dict:
    meta: dict = {
        "full_name": "",
        "roll_number": "",
        "institution": "",
        "class_or_semester": "",
        "subject": "",
        "examination": "",
        "email": "",
        "set_code": "",
        "extra_details": {},
        "confidence": 0.0,
    }
    if not text:
        return meta

    m_name = _META_INLINE_NAME_RE.search(text)
    if m_name:
        meta["full_name"] = _clean_inline_value(m_name.group(1))
    m_roll = _META_INLINE_ROLL_RE.search(text)
    if m_roll:
        meta["roll_number"] = m_roll.group(1).strip()[:120]
    m_inst = _META_INLINE_INST_RE.search(text)
    if m_inst:
        meta["institution"] = _clean_inline_value(m_inst.group(1))
    m_cls = _META_INLINE_CLASS_RE.search(text)
    if m_cls:
        meta["class_or_semester"] = _clean_inline_value(m_cls.group(1))
    m_subj = _META_INLINE_SUBJECT_RE.search(text)
    if m_subj:
        meta["subject"] = _clean_inline_value(m_subj.group(1))
    m_exam = _META_INLINE_EXAM_RE.search(text)
    if m_exam:
        meta["examination"] = _clean_inline_value(m_exam.group(1))
    m_email = _META_INLINE_EMAIL_RE.search(text)
    if m_email:
        meta["email"] = m_email.group(1).strip()[:120]
    m_set = _META_INLINE_SET_RE.search(text)
    if m_set:
        meta["set_code"] = m_set.group(1).upper()

    # Multi-line tabular label->value fallback (supports stacked and 2-column table headers)
    pending_fields: list[str] = []
    seen_questions = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if STANDALONE_QNUM_RE.match(line) or ANSWER_LINE_RE.match(line):
            seen_questions = True
        if _SECTION_HEADING_SKIP_RE.match(line):
            continue

        matched_label = False
        for field_name, pat in _LABEL_LINE_PATTERNS:
            if pat.match(line):
                pending_fields.append(field_name)
                matched_label = True
                break
        if matched_label:
            continue

        if not meta["set_code"]:
            m_ss = _META_STANDALONE_SET_RE.match(line)
            if m_ss:
                meta["set_code"] = m_ss.group(1).upper()
                if "set_code" in pending_fields:
                    pending_fields.remove("set_code")
                continue

        if pending_fields:
            if STANDALONE_QNUM_RE.match(line) or ANSWER_LINE_RE.match(line):
                if pending_fields[0] != "roll_number":
                    pending_fields.clear()
                    continue
            field = pending_fields.pop(0)
            if not meta[field]:
                if field == "set_code":
                    m_sv = re.search(r"\b([A-D])\b", line, re.IGNORECASE)
                    if m_sv:
                        meta["set_code"] = m_sv.group(1).upper()
                elif field == "roll_number":
                    m_rv = re.search(r"[A-Za-z0-9][A-Za-z0-9\-_/]*", line)
                    if m_rv:
                        meta["roll_number"] = m_rv.group(0)[:120]
                else:
                    meta[field] = line[:120]
            continue

        if not seen_questions:
            m_kv = _INLINE_EXTRA_KV_RE.match(line)
            if m_kv:
                raw_key = m_kv.group(1).strip()
                norm_key = raw_key.lower()
                raw_val = _clean_inline_value(m_kv.group(2))
                if (
                    raw_val
                    and norm_key not in _KNOWN_META_KEY_WORDS
                    and not any(nw in norm_key for nw in _NOISE_META_KEY_WORDS)
                    and not re.match(r"^q\.?\s*\d+$", norm_key)
                ):
                    meta["extra_details"][raw_key.title()] = raw_val

    found = sum(1 for k in ("full_name", "roll_number", "institution", "class_or_semester", "subject", "set_code") if meta[k])
    meta["confidence"] = round(min(0.95, found * 0.24), 2)
    return meta


def detect_set_code_from_text_or_filename(text: str, filename: str = "") -> str:
    if text:
        m = PAGE_SET_MARKER_RE.search(text)
        if m:
            return m.group(1).upper()
        for raw_line in text.splitlines():
            m_s = _META_STANDALONE_SET_RE.match(raw_line.strip())
            if m_s:
                return m_s.group(1).upper()
    if filename:
        m_fn = re.search(r"(?:^|[_\-\s])SET[_\-\s]*([A-D])(?:[_\-\s.]|$)", filename, re.IGNORECASE)
        if m_fn:
            return m_fn.group(1).upper()
    return ""


def _extract_page_text_or_header_ocr(page: pymupdf.Page) -> str:
    txt = (page.get_text("text") or "").strip()
    if txt:
        return txt
    try:
        mat = pymupdf.Matrix(150.0 / 72.0, 150.0 / 72.0)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img_rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
        del pix
        img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)
        h = img_bgr.shape[0]
        header_crop = img_bgr[: max(1, int(h * 0.40)), :]
        ocr_txt, _ = _run_raster_ocr(header_crop)
        return (ocr_txt or "").strip()
    except Exception:
        return ""


def _build_subpdf_bytes(src_doc: pymupdf.Document, page_indices: list[int]) -> bytes:
    sub_doc = pymupdf.open()
    try:
        for p_idx in page_indices:
            sub_doc.insert_pdf(src_doc, from_page=p_idx, to_page=p_idx)
        return sub_doc.tobytes(deflate=True)
    finally:
        sub_doc.close()


def split_merged_answer_key_pdf(
    pdf_bytes: bytes,
    default_set_code: str = "A",
    filename: str = "",
) -> list[dict]:
    """
    Split a merged multi-set Answer-Key PDF into separate per-set PDF segments.
    Single-set multi-page keys are preserved intact as one document.
    """
    fallback_set = (default_set_code or "A").strip().upper()
    src_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        total = src_doc.page_count
        if total <= 1:
            txt = _extract_page_text_or_header_ocr(src_doc.load_page(0)) if total == 1 else ""
            detected = detect_set_code_from_text_or_filename(txt, filename) or fallback_set
            return [{"set_code": detected, "page_numbers": [1] if total == 1 else [], "pdf_bytes": pdf_bytes}]

        groups: list[dict] = []
        current: dict | None = None
        for p_idx in range(total):
            txt = _extract_page_text_or_header_ocr(src_doc.load_page(p_idx))
            explicit_set = detect_set_code_from_text_or_filename(txt, "")
            parsed_q = (
                parse_answer_lines_text(
                    txt,
                    source_page=p_idx + 1,
                    page_width=1000,
                    page_height=1400,
                    total_questions=500,
                    method="PRINTED_OCR",
                )
                if txt
                else []
            )
            q_nums = [x.question_number for x in parsed_q]
            min_q = min(q_nums) if q_nums else None
            max_q = max(q_nums) if q_nums else None

            if explicit_set:
                starts_new = (
                    current is None
                    or explicit_set != current["set_code"]
                    or (
                        min_q is not None
                        and current["max_q"] is not None
                        and min_q <= 2
                        and current["max_q"] >= 4
                    )
                )
            else:
                starts_new = current is None

            if starts_new or current is None:
                resolved_set = explicit_set or (
                    detect_set_code_from_text_or_filename("", filename) if current is None else current["set_code"]
                ) or fallback_set
                current = {"set_code": resolved_set, "pages": [p_idx], "max_q": max_q}
                groups.append(current)
            else:
                current["pages"].append(p_idx)
                if max_q is not None:
                    current["max_q"] = max(current["max_q"], max_q) if current["max_q"] is not None else max_q

        if len(groups) <= 1:
            sc = groups[0]["set_code"] if groups else fallback_set
            return [{"set_code": sc, "page_numbers": list(range(1, total + 1)), "pdf_bytes": pdf_bytes}]

        return [
            {
                "set_code": grp["set_code"],
                "page_numbers": [p + 1 for p in grp["pages"]],
                "pdf_bytes": _build_subpdf_bytes(src_doc, grp["pages"]),
            }
            for grp in groups
        ]
    finally:
        src_doc.close()


def split_merged_student_pdf(pdf_bytes: bytes, mode: str = "auto") -> list[dict]:
    """
    Split a merged multi-student answer-sheet PDF into per-student PDF documents.
    - mode == 'per_page': 1 student submission per PDF page.
    - mode == 'auto': groups multi-page sheets belonging to the same student and
      splits whenever a new student roll/name/header appears.
    """
    src_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        total = src_doc.page_count
        if total <= 1:
            txt = _extract_page_text_or_header_ocr(src_doc.load_page(0)) if total == 1 else ""
            meta = extract_student_metadata_from_text(txt)
            return [{"page_numbers": [1] if total == 1 else [], "pdf_bytes": pdf_bytes, "meta": meta}]

        page_records: list[dict] = []
        for p_idx in range(total):
            txt = _extract_page_text_or_header_ocr(src_doc.load_page(p_idx))
            meta = extract_student_metadata_from_text(txt)
            has_header = bool(
                meta["roll_number"]
                or meta["full_name"]
                or re.search(
                    r"\b(?:Student\s*Name|Roll\s*(?:No\.?|Number)|Student\s*ID|MCQ\s+STUDENT\s+ANSWER\s+SHEET)\b",
                    txt,
                    re.IGNORECASE,
                )
            )
            parsed_q = (
                parse_answer_lines_text(
                    txt,
                    source_page=p_idx + 1,
                    page_width=1000,
                    page_height=1400,
                    total_questions=500,
                    method="PRINTED_OCR",
                )
                if txt
                else []
            )
            q_nums = [x.question_number for x in parsed_q]
            page_records.append(
                {
                    "idx": p_idx,
                    "meta": meta,
                    "has_header": has_header,
                    "min_q": min(q_nums) if q_nums else None,
                    "max_q": max(q_nums) if q_nums else None,
                }
            )

        if mode == "per_page":
            return [
                {
                    "page_numbers": [rec["idx"] + 1],
                    "pdf_bytes": _build_subpdf_bytes(src_doc, [rec["idx"]]),
                    "meta": rec["meta"],
                }
                for rec in page_records
            ]

        # Automatic grouping per student boundary
        groups: list[dict] = []
        first = page_records[0]
        cur_grp = {
            "pages": [0],
            "meta": dict(first["meta"]),
            "max_q": first["max_q"],
        }
        groups.append(cur_grp)

        for rec in page_records[1:]:
            prev_roll = (cur_grp["meta"].get("roll_number") or "").lower()
            cur_roll = (rec["meta"].get("roll_number") or "").lower()
            prev_name = (cur_grp["meta"].get("full_name") or "").lower()
            cur_name = (rec["meta"].get("full_name") or "").lower()

            starts_new = False
            if cur_roll and prev_roll and cur_roll != prev_roll:
                starts_new = True
            elif cur_roll and not prev_roll:
                starts_new = True
            elif rec["has_header"]:
                if cur_name and prev_name and cur_name != prev_name:
                    starts_new = True
                elif not (
                    rec["min_q"] is not None
                    and cur_grp["max_q"] is not None
                    and rec["min_q"] > cur_grp["max_q"]
                ):
                    starts_new = True

            if starts_new:
                cur_grp = {
                    "pages": [rec["idx"]],
                    "meta": dict(rec["meta"]),
                    "max_q": rec["max_q"],
                }
                groups.append(cur_grp)
            else:
                cur_grp["pages"].append(rec["idx"])
                if rec["max_q"] is not None:
                    cur_grp["max_q"] = (
                        max(cur_grp["max_q"], rec["max_q"]) if cur_grp["max_q"] is not None else rec["max_q"]
                    )
                for k in ("full_name", "roll_number", "institution", "class_or_semester", "subject", "examination", "email", "set_code"):
                    if not cur_grp["meta"].get(k) and rec["meta"].get(k):
                        cur_grp["meta"][k] = rec["meta"][k]
                if isinstance(rec["meta"].get("extra_details"), dict):
                    merged_extra = dict(cur_grp["meta"].get("extra_details") or {})
                    for ek, ev in rec["meta"]["extra_details"].items():
                        merged_extra.setdefault(ek, ev)
                    cur_grp["meta"]["extra_details"] = merged_extra

        if len(groups) <= 1:
            return [
                {
                    "page_numbers": list(range(1, total + 1)),
                    "pdf_bytes": pdf_bytes,
                    "meta": groups[0]["meta"],
                }
            ]

        return [
            {
                "page_numbers": [p + 1 for p in grp["pages"]],
                "pdf_bytes": _build_subpdf_bytes(src_doc, grp["pages"]),
                "meta": grp["meta"],
            }
            for grp in groups
        ]
    finally:
        src_doc.close()


def process_pdf_pages(
    *,
    pdf_bytes: bytes,
    document_type: str,
    total_questions: int,
    selected_pages: list[int] | None = None,
    template_name: str = "AUTO",
) -> tuple[list[dict], list[ExtractedQuestionItem], dict]:
    """
    Render PDF pages sequentially (releasing each pixmap immediately), apply perspective
    and orientation normalization, detect OMR marks or text/handwriting responses, and flag
    missing or ambiguous items cleanly.
    """
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    total_pages = doc.page_count
    pages_to_run = (
        [p for p in selected_pages if 1 <= p <= total_pages]
        if selected_pages
        else list(range(1, total_pages + 1))
    )

    rendered_pages = []
    all_items: dict[int, ExtractedQuestionItem] = {}
    combined_text = []

    dpi = settings.OCR_RENDER_DPI
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)

    q_offset = 0
    for page_num in pages_to_run:
        page = doc.load_page(page_num - 1)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img_rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
        del pix
        img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)

        tname_upper = (template_name or "AUTO").strip().upper()
        tam_res: TamSheetInferenceResult | None = None
        if document_type in ("PRINTED_SHEET", "MIXED_SHEET") and (
            tname_upper in ("TAM_3COL_90", "TAM_3COL_100")
            or (tname_upper == "AUTO" and is_tamaulipas_sheet(img_bgr))
        ):
            tam_res = detect_tam_sheet_from_image(
                img_bgr,
                total_questions=total_questions,
                template_name=tname_upper,
                question_offset=q_offset,
            )

        if tam_res is not None:
            deskewed = tam_res.sheet.warped_bgr
            skew_angle = 0.0
            orientation = tam_res.sheet.orientation_deg
            _, q_info = enhance_gray_for_omr(deskewed)
            quality_meta = {
                **q_info,
                "perspective_corrected": True,
                "border_intact": tam_res.sheet.border_intact,
                "occluded_quadrants": tam_res.sheet.occluded_quadrants,
            }
        else:
            deskewed, skew_angle, orientation, quality_meta = preprocess_page_image(img_bgr)

        ok, png_buf = cv2.imencode(".png", deskewed)
        png_bytes = png_buf.tobytes() if ok else b""

        rendered_pages.append(
            {
                "page_number": page_num,
                "png_bytes": png_bytes,
                "orientation": orientation,
                "skew_angle": skew_angle,
                "width": int(deskewed.shape[1]),
                "height": int(deskewed.shape[0]),
                "quality": quality_meta,
            }
        )

        page_text = (page.get_text("text") or "").strip()
        if page_text:
            combined_text.append(page_text)

        page_items: list[ExtractedQuestionItem] = []

        if tam_res is not None:
            page_items = _tam_predictions_to_extracted(tam_res, source_page=page_num)
            q_offset += len(page_items)
        elif document_type == "PRINTED_SHEET":
            omr_items = detect_omr_bubbles_from_image(
                deskewed,
                source_page=page_num,
                total_questions=total_questions,
                template_name=template_name,
                question_offset=q_offset,
                quality=quality_meta,
            )
            if omr_items:
                page_items = omr_items
                q_offset += len(omr_items)
            elif page_text:
                page_items = parse_answer_lines_text(
                    page_text,
                    source_page=page_num,
                    page_width=int(deskewed.shape[1]),
                    page_height=int(deskewed.shape[0]),
                    total_questions=total_questions,
                    method="PRINTED_OCR",
                    base_confidence=0.93,
                )
            else:
                ocr_text, ocr_conf = _run_raster_ocr(deskewed)
                if ocr_text:
                    combined_text.append(ocr_text)
                    page_items = parse_answer_lines_text(
                        ocr_text,
                        source_page=page_num,
                        page_width=int(deskewed.shape[1]),
                        page_height=int(deskewed.shape[0]),
                        total_questions=total_questions,
                        method="PRINTED_OCR",
                        base_confidence=ocr_conf,
                    )
        else:
            method = "PRINTED_OCR" if document_type == "ANSWER_KEY" else "HANDWRITING_OCR"
            if page_text:
                page_items = parse_answer_lines_text(
                    page_text,
                    source_page=page_num,
                    page_width=int(deskewed.shape[1]),
                    page_height=int(deskewed.shape[0]),
                    total_questions=total_questions,
                    method=method,
                    base_confidence=0.92 if document_type == "ANSWER_KEY" else 0.90,
                )
            if not page_items:
                ocr_text, ocr_conf = _run_raster_ocr(deskewed)
                if ocr_text:
                    combined_text.append(ocr_text)
                    page_items = parse_answer_lines_text(
                        ocr_text,
                        source_page=page_num,
                        page_width=int(deskewed.shape[1]),
                        page_height=int(deskewed.shape[0]),
                        total_questions=total_questions,
                        method=method,
                        base_confidence=ocr_conf,
                    )
                if not page_items and document_type in ("ANSWER_KEY", "MIXED_SHEET"):
                    omr_items = detect_omr_bubbles_from_image(
                        deskewed,
                        source_page=page_num,
                        total_questions=total_questions,
                        template_name=template_name,
                        question_offset=q_offset,
                        quality=quality_meta,
                    )
                    if omr_items:
                        page_items = omr_items
                        q_offset += len(page_items)

        for item in page_items:
            if item.question_number in all_items:
                existing = all_items[item.question_number]
                existing.anomaly_flags = sorted(set(existing.anomaly_flags + ["DUPLICATE_ACROSS_PAGES"]))
                existing.review_status = "NEEDS_REVIEW"
                existing.detection_status = "UNCERTAIN"
                existing.review_required = True
            else:
                all_items[item.question_number] = item

    doc.close()

    if not selected_pages or len(pages_to_run) == total_pages:
        for q_num in range(1, total_questions + 1):
            if q_num not in all_items and document_type != "ANSWER_KEY":
                all_items[q_num] = ExtractedQuestionItem(
                    question_number=q_num,
                    extracted_options=[],
                    extracted_text="",
                    raw_confidence=0.0,
                    calibrated_confidence=0.01,
                    recognition_method="HANDWRITING_OCR" if document_type == "HANDWRITTEN_SHEET" else "PRINTED_OCR",
                    source_page=pages_to_run[0] if pages_to_run else 1,
                    bounding_box={"x": 0, "y": 0, "w": 100, "h": 40, "page_width": 1000, "page_height": 1400},
                    review_status="INVALID_QUESTION",
                    detection_status="INVALID_REGION",
                    confidence_tier="LOW",
                    review_required=True,
                    is_blank=False,
                    anomaly_flags=["MISSING_QUESTION_OCR_FAILURE"],
                )

    student_meta = extract_student_metadata_from_text("\n".join(combined_text))
    return rendered_pages, [all_items[k] for k in sorted(all_items.keys())], student_meta
