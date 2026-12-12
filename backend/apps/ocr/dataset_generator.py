from __future__ import annotations

import argparse
import io
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


CATEGORIES = (
    "perfect_bubbles",
    "varied_patterns",
    "blank_questions",
    "multiple_marks",
    "faint_marks",
    "partial_fills",
    "crossed_out",
    "tick_marks",
    "multi_resolution",
    "rotated_pages",
    "skewed_pages",
    "noisy_scans",
    "low_contrast",
    "non_standard_dimensions",
    "missing_questions",
    "multipage_sheets",
    "varied_layouts",
    "incorrect_student_id",
    "answer_key_mismatch",
    "damaged_or_corrupt",
)


@dataclass
class QuestionIntent:
    question_number: int
    mark_kind: str  # SOLID | BLANK | MULTIPLE | FAINT | PARTIAL | CROSSED_OUT | TICK | MISSING_REGION
    options: list[str]
    expected_status: str  # A..E | BLANK | MULTIPLE_MARKS | UNCERTAIN | INVALID_REGION


def _compute_expected_grading(
    answer_key: dict[int, str],
    intents: list[QuestionIntent],
    positive: float = 4.0,
    negative: float = -1.0,
) -> dict[str, Any]:
    correct = 0
    incorrect = 0
    blank = 0
    ambiguous = 0
    score = 0.0
    maximum = round(len(answer_key) * positive, 3)

    intent_map = {it.question_number: it for it in intents}
    for q_num, correct_opt in sorted(answer_key.items()):
        it = intent_map.get(q_num)
        if it is None or it.expected_status in ("UNCERTAIN", "INVALID_REGION"):
            ambiguous += 1
            continue
        if it.expected_status == "BLANK":
            blank += 1
            continue
        if it.expected_status == "MULTIPLE_MARKS":
            incorrect += 1
            score += negative
            continue
        if it.options == [correct_opt]:
            correct += 1
            score += positive
        else:
            incorrect += 1
            score += negative

    score = round(score, 3)
    pct = round((correct / len(answer_key)) * 100.0, 2) if answer_key else 0.0
    return {
        "positive_marks": positive,
        "negative_marks": negative,
        "unanswered_marks": 0.0,
        "correct_count": correct,
        "incorrect_count": incorrect,
        "blank_count": blank,
        "ambiguous_count": ambiguous,
        "total_marks": score,
        "maximum_marks": maximum,
        "percentage": pct,
    }


def _draw_mark_in_bubble(
    img: np.ndarray,
    cx: int,
    cy: int,
    radius: int,
    mark_kind: str,
    dark_val: int = 18,
) -> None:
    if mark_kind == "EMPTY":
        cv2.circle(img, (cx, cy), radius, (dark_val + 10, dark_val + 10, dark_val + 10), max(2, radius // 8))
        return

    if mark_kind == "SOLID":
        cv2.circle(img, (cx, cy), radius, (dark_val, dark_val, dark_val), -1)
        return

    if mark_kind == "FAINT":
        cv2.circle(img, (cx, cy), radius, (45, 45, 45), max(2, radius // 8))
        cv2.circle(img, (cx, cy), max(4, int(radius * 0.78)), (178, 178, 178), -1)
        return

    if mark_kind == "PARTIAL":
        cv2.circle(img, (cx, cy), radius, (dark_val + 8, dark_val + 8, dark_val + 8), max(2, radius // 8))
        cv2.ellipse(img, (cx, cy), (radius - 2, radius - 2), 0, -90, 90, (dark_val, dark_val, dark_val), -1)
        return

    if mark_kind == "CROSSED_OUT":
        cv2.circle(img, (cx, cy), radius, (dark_val, dark_val, dark_val), -1)
        ext = int(radius * 1.45)
        cv2.line(img, (cx - ext, cy - ext), (cx + ext, cy + ext), (dark_val, dark_val, dark_val), max(3, radius // 4))
        cv2.line(img, (cx - ext, cy + ext), (cx + ext, cy - ext), (dark_val, dark_val, dark_val), max(3, radius // 4))
        return

    if mark_kind == "TICK":
        cv2.circle(img, (cx, cy), radius, (dark_val + 8, dark_val + 8, dark_val + 8), max(2, radius // 8))
        p1 = (cx - int(radius * 0.55), cy)
        p2 = (cx - int(radius * 0.12), cy + int(radius * 0.45))
        p3 = (cx + int(radius * 0.62), cy - int(radius * 0.52))
        thick = max(3, radius // 5)
        cv2.line(img, p1, p2, (dark_val, dark_val, dark_val), thick)
        cv2.line(img, p2, p3, (dark_val, dark_val, dark_val), thick)
        return

    cv2.circle(img, (cx, cy), radius, (dark_val + 10, dark_val + 10, dark_val + 10), max(2, radius // 8))


def _render_omr_page_images(
    intents: list[QuestionIntent],
    *,
    template_name: str,
    width: int,
    height: int,
    student_id: str,
    multipage: bool = False,
) -> list[np.ndarray]:
    if template_name == "FIVE_OPT_OMR":
        letters = ["A", "B", "C", "D", "E"]
    else:
        letters = ["A", "B", "C", "D"]

    visible_intents = [it for it in intents if it.mark_kind != "MISSING_REGION"]
    if multipage and len(visible_intents) > 4:
        mid = len(visible_intents) // 2
        chunks = [visible_intents[:mid], visible_intents[mid:]]
    else:
        chunks = [visible_intents]

    pages: list[np.ndarray] = []
    for p_idx, page_intents in enumerate(chunks):
        img = np.full((height, width, 3), 255, dtype=np.uint8)
        scale_x = width / 1000.0
        scale_y = height / 1200.0

        # Header banner (helps orientation detector distinguish top vs bottom)
        cv2.putText(
            img,
            f"EXAM SHEET  ID:{student_id}  P{p_idx + 1}",
            (int(70 * scale_x), int(65 * scale_y)),
            cv2.FONT_HERSHEY_SIMPLEX,
            max(0.55, 0.8 * min(scale_x, scale_y)),
            (15, 15, 15),
            2,
        )
        cv2.line(
            img,
            (int(60 * scale_x), int(85 * scale_y)),
            (int((width - 60 * scale_x)), int(85 * scale_y)),
            (30, 30, 30),
            2,
        )

        if template_name == "TWO_COL_OMR_4":
            col_split = math.ceil(len(page_intents) / 2)
            radius = max(12, int(18 * min(scale_x, scale_y)))
            step_y = max(radius * 3 + 8, int(92 * scale_y))
            for idx, it in enumerate(page_intents):
                col = 0 if idx < col_split else 1
                row_in_col = idx if col == 0 else idx - col_split
                base_x = int((65 + col * 475) * scale_x)
                cy = int(160 * scale_y) + row_in_col * step_y
                cv2.putText(
                    img,
                    f"Q{it.question_number}",
                    (base_x, cy + int(7 * scale_y)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    max(0.45, 0.68 * min(scale_x, scale_y)),
                    (10, 10, 10),
                    2,
                )
                chosen = set(it.options)
                for opt_idx, opt in enumerate(letters):
                    cx = base_x + int((115 + opt_idx * 78) * scale_x)
                    kind = (
                        "SOLID"
                        if (opt in chosen and it.mark_kind in ("SOLID", "MULTIPLE"))
                        else (it.mark_kind if opt in chosen else "EMPTY")
                    )
                    _draw_mark_in_bubble(img, cx, cy, radius, kind)
        else:
            n_rows = max(1, len(page_intents))
            avail_h = max(300, int((height - 200 * scale_y)))
            step_y = min(int(115 * scale_y), max(52, avail_h // n_rows))
            radius = max(14, min(int(24 * min(scale_x, scale_y)), int(step_y * 0.34)))
            opt_step = int((145 if len(letters) == 4 else 118) * scale_x)
            start_x = int(260 * scale_x)
            for idx, it in enumerate(page_intents):
                cy = int(155 * scale_y) + idx * step_y
                cv2.putText(
                    img,
                    f"Q{it.question_number}",
                    (int(75 * scale_x), cy + int(8 * scale_y)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    max(0.5, 0.85 * min(scale_x, scale_y)),
                    (10, 10, 10),
                    2,
                )
                chosen = set(it.options)
                for opt_idx, opt in enumerate(letters):
                    cx = start_x + opt_idx * opt_step
                    kind = (
                        "SOLID"
                        if (opt in chosen and it.mark_kind in ("SOLID", "MULTIPLE"))
                        else (it.mark_kind if opt in chosen else "EMPTY")
                    )
                    _draw_mark_in_bubble(img, cx, cy, radius, kind)

        pages.append(img)
    return pages


def _apply_geometric_or_photometric_distortion(
    img: np.ndarray,
    *,
    category: str,
    rng: random.Random,
) -> np.ndarray:
    h, w = img.shape[:2]
    out = img.copy()

    if category == "rotated_pages":
        rot_choice = rng.choice([cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE])
        return cv2.rotate(out, rot_choice)

    if category == "skewed_pages":
        angle = rng.choice([-4.8, -3.5, 3.6, 5.1])
        mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 0.96)
        return cv2.warpAffine(out, mat, (w, h), borderValue=(255, 255, 255))

    if category == "non_standard_dimensions":
        # Draw outer frame and apply slight trapezoidal perspective warp on white canvas
        framed = out.copy()
        cv2.rectangle(framed, (18, 18), (w - 18, h - 18), (25, 25, 25), 5)
        src = np.array([[18, 18], [w - 18, 18], [w - 18, h - 18], [18, h - 18]], dtype="float32")
        dst = np.array(
            [
                [36, 28],
                [w - 48, 42],
                [w - 26, h - 32],
                [46, h - 46],
            ],
            dtype="float32",
        )
        m = cv2.getPerspectiveTransform(src, dst)
        return cv2.warpPerspective(framed, m, (w, h), borderValue=(245, 245, 245))

    if category == "noisy_scans":
        np_rng = np.random.default_rng(rng.randint(1, 1_000_000))
        gauss = np_rng.normal(0.0, 9.0, out.shape).astype(np.float32)
        noisy = np.clip(out.astype(np.float32) + gauss, 0, 255).astype(np.uint8)
        # Light speckle dots avoiding dense block destruction
        sp_mask = np_rng.random((h, w)) < 0.004
        noisy[sp_mask] = 40
        return noisy

    if category == "low_contrast":
        # Compress contrast into [112..192] washed-out scanner appearance
        f_img = out.astype(np.float32) / 255.0
        washed = 112.0 + f_img * 80.0
        return np.clip(washed, 0, 255).astype(np.uint8)

    if category == "damaged_or_corrupt":
        # Corner tear / tape shadow that leaves answer region readable
        cv2.fillPoly(
            out,
            [np.array([[w - 120, 0], [w, 0], [w, 120]], dtype=np.int32)],
            (215, 215, 215),
        )
        return out

    return out


def _images_to_pdf_bytes(images: list[np.ndarray]) -> bytes:
    doc = pymupdf.open()
    for img in images:
        h, w = img.shape[:2]
        ok, png = cv2.imencode(".png", img)
        if not ok:
            raise RuntimeError("Failed to encode synthetic sheet image to PNG.")
        page = doc.new_page(width=w, height=h)
        page.insert_image(pymupdf.Rect(0, 0, w, h), stream=png.tobytes())
    raw = doc.tobytes()
    doc.close()
    return raw


def _make_handwritten_list_pdf(intents: list[QuestionIntent], student_id: str) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(54, 752, f"STUDENT ANSWER SCRIPT  ID: {student_id}")
    c.setFont("Helvetica", 12)
    y = 715
    for it in intents:
        if it.mark_kind == "MISSING_REGION":
            continue
        if it.expected_status == "BLANK":
            line = f"{it.question_number} -"
        else:
            line = f"{it.question_number} - {', '.join(it.options)}"
        c.drawString(64, y, line)
        y -= 26
        if y < 72:
            c.showPage()
            c.setFont("Helvetica", 12)
            y = 740
    c.showPage()
    c.save()
    return buf.getvalue()


def generate_synthetic_dataset(
    output_dir: str | Path,
    count: int = 120,
    seed: int = 2026,
) -> Path:
    """
    Generate `count` (>= 100) synthetic MCQ answer-sheet PDFs spanning all 20
    master-prompt test categories alongside an independent ground-truth manifest.json.
    """
    out_root = Path(output_dir)
    pdfs_dir = out_root / "pdfs"
    pdfs_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    records: list[dict[str, Any]] = []
    for idx in range(count):
        category = CATEGORIES[idx % len(CATEGORIES)]
        sheet_num = idx + 1
        student_id = f"SYN-2026-{sheet_num:04d}"
        filename = f"sheet_{sheet_num:03d}_{category}.pdf"
        pdf_path = pdfs_dir / filename

        # Determine template & question count independently
        template_name = "SINGLE_COL_OMR_4"
        total_questions = 8
        width, height = 1000, 1200
        multipage = False

        if category == "varied_layouts":
            choice_idx = (idx // len(CATEGORIES)) % 4
            template_name = (
                "SINGLE_COL_OMR_4",
                "TWO_COL_OMR_4",
                "FIVE_OPT_OMR",
                "HANDWRITTEN_LIST",
            )[choice_idx]
            total_questions = 10 if template_name == "TWO_COL_OMR_4" else 8
        elif category == "multipage_sheets":
            total_questions = 10
            multipage = True
        elif category == "multi_resolution":
            width, height = [(850, 1020), (1000, 1200), (1400, 1680), (1700, 2040)][(idx // len(CATEGORIES)) % 4]
        elif category == "non_standard_dimensions":
            width, height = [(920, 1300), (1100, 1250), (960, 1220)][(idx // len(CATEGORIES)) % 3]

        letters = ["A", "B", "C", "D", "E"] if template_name == "FIVE_OPT_OMR" else ["A", "B", "C", "D"]
        answer_key = {q: rng.choice(letters) for q in range(1, total_questions + 1)}

        # Build independent intended student responses BEFORE rendering pixels
        intents: list[QuestionIntent] = []
        valid_pdf = True
        expected_validation_error = ""
        answer_key_mismatch = False
        expected_identity_valid = True
        printed_student_id = student_id

        if category == "varied_patterns":
            pattern_mode = (idx // len(CATEGORIES)) % 3
            for q in range(1, total_questions + 1):
                if pattern_mode == 0:
                    opt = letters[(q - 1) % len(letters)]
                elif pattern_mode == 1:
                    opt = letters[idx % len(letters)]
                else:
                    opt = answer_key[q] if q % 2 == 1 else letters[(letters.index(answer_key[q]) + 1) % len(letters)]
                intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "blank_questions":
            blank_qs = {2, 5, total_questions}
            for q in range(1, total_questions + 1):
                if q in blank_qs:
                    intents.append(QuestionIntent(q, "BLANK", [], "BLANK"))
                else:
                    opt = answer_key[q]
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "multiple_marks":
            multi_qs = {2, 6}
            for q in range(1, total_questions + 1):
                if q in multi_qs:
                    first = letters[0]
                    second = letters[2]
                    intents.append(QuestionIntent(q, "MULTIPLE", [first, second], "MULTIPLE_MARKS"))
                else:
                    opt = answer_key[q]
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "faint_marks":
            faint_qs = {3, 6}
            for q in range(1, total_questions + 1):
                if q in faint_qs:
                    intents.append(QuestionIntent(q, "FAINT", [answer_key[q]], "UNCERTAIN"))
                else:
                    opt = answer_key[q]
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "partial_fills":
            partial_qs = {2, 5}
            for q in range(1, total_questions + 1):
                if q in partial_qs:
                    intents.append(QuestionIntent(q, "PARTIAL", [answer_key[q]], "UNCERTAIN"))
                else:
                    opt = answer_key[q]
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "crossed_out":
            cross_qs = {4, 7}
            for q in range(1, total_questions + 1):
                if q in cross_qs:
                    intents.append(QuestionIntent(q, "CROSSED_OUT", [letters[1]], "UNCERTAIN"))
                else:
                    opt = answer_key[q]
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "tick_marks":
            tick_qs = {1, 3, 5}
            for q in range(1, total_questions + 1):
                opt = answer_key[q]
                if q in tick_qs:
                    intents.append(QuestionIntent(q, "TICK", [opt], opt))
                else:
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "missing_questions":
            missing_q = total_questions
            for q in range(1, total_questions + 1):
                if q == missing_q:
                    intents.append(QuestionIntent(q, "MISSING_REGION", [], "INVALID_REGION"))
                else:
                    opt = answer_key[q]
                    intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "incorrect_student_id":
            expected_identity_valid = False
            printed_student_id = f"INVALID-ID-{sheet_num:04d}"
            for q in range(1, total_questions + 1):
                opt = answer_key[q]
                intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        elif category == "answer_key_mismatch":
            answer_key_mismatch = True
            for q in range(1, total_questions + 1):
                wrong_opt = letters[(letters.index(answer_key[q]) + 1) % len(letters)]
                intents.append(QuestionIntent(q, "SOLID", [wrong_opt], wrong_opt))

        elif category == "damaged_or_corrupt":
            corrupt_sub = (idx // len(CATEGORIES)) % 2
            for q in range(1, total_questions + 1):
                opt = answer_key[q]
                intents.append(QuestionIntent(q, "SOLID", [opt], opt))
            if corrupt_sub == 0:
                valid_pdf = False
                expected_validation_error = "CORRUPT_PDF"

        else:
            for q in range(1, total_questions + 1):
                if rng.random() < 0.85:
                    opt = answer_key[q]
                else:
                    opt = rng.choice(letters)
                intents.append(QuestionIntent(q, "SOLID", [opt], opt))

        display_id = printed_student_id if category == "incorrect_student_id" else student_id

        if not valid_pdf:
            pdf_bytes = b"%PDF-1.4\n% damaged truncated stream without xref or trailer\n"
        elif template_name == "HANDWRITTEN_LIST":
            pdf_bytes = _make_handwritten_list_pdf(intents, display_id)
        else:
            page_imgs = _render_omr_page_images(
                intents,
                template_name=template_name,
                width=width,
                height=height,
                student_id=display_id,
                multipage=multipage,
            )
            distorted_imgs = [
                _apply_geometric_or_photometric_distortion(im, category=category, rng=rng)
                for im in page_imgs
            ]
            pdf_bytes = _images_to_pdf_bytes(distorted_imgs)

        pdf_path.write_bytes(pdf_bytes)

        grading = _compute_expected_grading(answer_key, intents)
        records.append(
            {
                "sheet_id": f"SHEET-{sheet_num:04d}",
                "filename": filename,
                "relative_path": f"pdfs/{filename}",
                "student_id": student_id,
                "printed_student_id": display_id,
                "expected_identity_valid": expected_identity_valid,
                "category": category,
                "template_name": template_name,
                "total_questions": total_questions,
                "page_dimensions": {"width": width, "height": height},
                "multipage": multipage,
                "valid_pdf": valid_pdf,
                "expected_validation_error": expected_validation_error,
                "answer_key_mismatch": answer_key_mismatch,
                "answer_key": {str(q): [opt] for q, opt in answer_key.items()},
                "expected_answers": {str(it.question_number): it.options for it in intents},
                "expected_mark_kinds": {str(it.question_number): it.mark_kind for it in intents},
                "expected_detection_statuses": {str(it.question_number): it.expected_status for it in intents},
                "expected_blank_questions": [it.question_number for it in intents if it.expected_status == "BLANK"],
                "expected_multiple_mark_questions": [
                    it.question_number for it in intents if it.expected_status == "MULTIPLE_MARKS"
                ],
                "expected_uncertain_questions": [
                    it.question_number for it in intents if it.expected_status == "UNCERTAIN"
                ],
                "expected_invalid_region_questions": [
                    it.question_number for it in intents if it.expected_status == "INVALID_REGION"
                ],
                "expected_review_required": any(
                    it.expected_status in ("MULTIPLE_MARKS", "UNCERTAIN", "INVALID_REGION")
                    for it in intents
                ),
                "expected_grading": grading,
            }
        )

    manifest = {
        "dataset_version": "1.0.0",
        "seed": seed,
        "total_sheets": len(records),
        "categories": list(CATEGORIES),
        "sheets": records,
    }
    manifest_path = out_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic MCQ answer-sheet dataset and ground-truth manifest.")
    parser.add_argument("--output-dir", default="synthetic_dataset", help="Directory for generated PDFs and manifest.json")
    parser.add_argument("--count", type=int, default=120, help="Total synthetic PDFs to generate (minimum 100 recommended)")
    parser.add_argument("--seed", type=int, default=2026, help="Deterministic RNG seed")
    args = parser.parse_args()
    manifest_path = generate_synthetic_dataset(args.output_dir, count=args.count, seed=args.seed)
    print(f"Generated {args.count} synthetic sheets with manifest at: {manifest_path}")


if __name__ == "__main__":
    main()
