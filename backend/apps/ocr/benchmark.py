from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

# Allow standalone execution without pre-set DJANGO_SETTINGS_MODULE
BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mcq_platform.settings")

import django

django.setup()

from apps.ocr.classifier import evaluate_calibration_metrics  # noqa: E402
from apps.ocr.dataset_generator import generate_synthetic_dataset  # noqa: E402
from apps.ocr.processor import process_pdf_pages  # noqa: E402
from apps.ocr.validator import PdfValidationError, validate_and_scan_pdf  # noqa: E402


def _compute_prf1(y_true: list[str], y_pred: list[str]) -> dict[str, Any]:
    labels = sorted(set(y_true) | set(y_pred))
    tp = Counter()
    fp = Counter()
    fn = Counter()
    support = Counter(y_true)

    for yt, yp in zip(y_true, y_pred):
        if yt == yp:
            tp[yt] += 1
        else:
            fp[yp] += 1
            fn[yt] += 1

    per_label: dict[str, dict[str, Any]] = {}
    precisions = []
    recalls = []
    f1s = []
    weighted_f1_sum = 0.0
    total_n = len(y_true) or 1

    for lbl in labels:
        p = tp[lbl] / (tp[lbl] + fp[lbl]) if (tp[lbl] + fp[lbl]) > 0 else 0.0
        r = tp[lbl] / (tp[lbl] + fn[lbl]) if (tp[lbl] + fn[lbl]) > 0 else 0.0
        f1 = (2 * p * r) / (p + r) if (p + r) > 0 else 0.0
        per_label[lbl] = {
            "support": support[lbl],
            "tp": tp[lbl],
            "fp": fp[lbl],
            "fn": fn[lbl],
            "precision": round(p, 4),
            "recall": round(r, 4),
            "f1": round(f1, 4),
        }
        if support[lbl] > 0:
            precisions.append(p)
            recalls.append(r)
            f1s.append(f1)
            weighted_f1_sum += f1 * support[lbl]

    macro_p = sum(precisions) / len(precisions) if precisions else 0.0
    macro_r = sum(recalls) / len(recalls) if recalls else 0.0
    macro_f1 = sum(f1s) / len(f1s) if f1s else 0.0
    return {
        "macro_precision": round(macro_p, 4),
        "macro_recall": round(macro_r, 4),
        "macro_f1": round(macro_f1, 4),
        "weighted_f1": round(weighted_f1_sum / total_n, 4),
        "per_label": per_label,
    }


def _score_from_statuses(
    answer_key: dict[str, list[str]],
    pred_map: dict[int, Any],
    positive: float = 4.0,
    negative: float = -1.0,
) -> float | None:
    score = 0.0
    for q_str, accepted in answer_key.items():
        q_num = int(q_str)
        pred = pred_map.get(q_num)
        if pred is None:
            return None
        status = pred.detection_status
        if status in ("UNCERTAIN", "INVALID_REGION"):
            return None
        if status == "BLANK":
            continue
        if status == "MULTIPLE_MARKS":
            score += negative
        elif pred.extracted_options == accepted:
            score += positive
        else:
            score += negative
    return round(score, 3)


def run_benchmark(dataset_dir: str | Path, regenerate: bool = False, count: int = 120) -> dict[str, Any]:
    ds_root = Path(dataset_dir)
    manifest_path = ds_root / "manifest.json"
    if regenerate or not manifest_path.exists():
        manifest_path = generate_synthetic_dataset(ds_root, count=count)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sheets = manifest["sheets"]

    y_true: list[str] = []
    y_pred: list[str] = []
    calibration_pairs: list[tuple[float, bool]] = []

    blank_total = 0
    blank_correct = 0
    multi_total = 0
    multi_correct = 0
    uncertain_total = 0
    uncertain_detected = 0
    uncertain_flagged_review = 0

    review_required_q = 0
    total_q = 0
    sheet_exact = 0
    valid_sheets = 0
    corrupt_total = 0
    corrupt_rejected = 0
    score_eval_total = 0
    score_eval_exact = 0
    secondary_pass_count = 0

    category_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"sheets": 0, "valid_sheets": 0, "exact_sheets": 0, "q_total": 0, "q_correct": 0, "q_review": 0}
    )
    failures_sample: list[dict[str, Any]] = []

    for rec in sheets:
        cat = rec["category"]
        category_stats[cat]["sheets"] += 1
        pdf_bytes = (ds_root / rec["relative_path"]).read_bytes()

        if not rec["valid_pdf"]:
            corrupt_total += 1
            try:
                validate_and_scan_pdf(rec["filename"], pdf_bytes)
            except PdfValidationError as exc:
                corrupt_rejected += 1
                category_stats[cat]["exact_sheets"] += 1
                _ = exc
            continue

        validate_and_scan_pdf(rec["filename"], pdf_bytes)
        valid_sheets += 1
        category_stats[cat]["valid_sheets"] += 1

        doc_type = "HANDWRITTEN_SHEET" if rec["template_name"] == "HANDWRITTEN_LIST" else "PRINTED_SHEET"
        pages_meta, answers, anomalies = process_pdf_pages(
            pdf_bytes=pdf_bytes,
            document_type=doc_type,
            total_questions=rec["total_questions"],
            template_name=rec["template_name"],
        )
        _ = (pages_meta, anomalies)

        pred_by_q = {ans.question_number: ans for ans in answers}
        expected_statuses: dict[str, str] = rec["expected_detection_statuses"]
        sheet_ok = True

        for q_num in range(1, rec["total_questions"] + 1):
            gt_status = expected_statuses[str(q_num)]
            pred = pred_by_q.get(q_num)
            pred_status = pred.detection_status if pred else "INVALID_REGION"
            conf = float(pred.calibrated_confidence) if pred else 0.0
            rev_req = bool(pred.review_required) if pred else True
            if pred and getattr(pred, "secondary_pass_used", False):
                secondary_pass_count += 1

            y_true.append(gt_status)
            y_pred.append(pred_status)
            is_match = pred_status == gt_status
            calibration_pairs.append((conf, is_match))

            total_q += 1
            category_stats[cat]["q_total"] += 1
            if is_match:
                category_stats[cat]["q_correct"] += 1
            else:
                sheet_ok = False
                if len(failures_sample) < 30:
                    failures_sample.append(
                        {
                            "sheet_id": rec["sheet_id"],
                            "category": cat,
                            "template": rec["template_name"],
                            "q": q_num,
                            "expected": gt_status,
                            "predicted": pred_status,
                            "confidence": conf,
                            "flags": list(pred.anomaly_flags) if pred else [],
                        }
                    )

            if rev_req:
                review_required_q += 1
                category_stats[cat]["q_review"] += 1

            if gt_status == "BLANK":
                blank_total += 1
                if pred_status == "BLANK":
                    blank_correct += 1
            elif gt_status == "MULTIPLE_MARKS":
                multi_total += 1
                if pred_status == "MULTIPLE_MARKS":
                    multi_correct += 1
            elif gt_status in ("UNCERTAIN", "INVALID_REGION"):
                uncertain_total += 1
                if pred_status == gt_status:
                    uncertain_detected += 1
                if rev_req:
                    uncertain_flagged_review += 1

        if sheet_ok:
            sheet_exact += 1
            category_stats[cat]["exact_sheets"] += 1

        if not rec["expected_uncertain_questions"] and not rec["expected_invalid_region_questions"]:
            score_eval_total += 1
            pred_score = _score_from_statuses(rec["answer_key"], pred_by_q)
            if pred_score is not None and abs(pred_score - rec["expected_grading"]["total_marks"]) < 1e-6:
                score_eval_exact += 1

    prf = _compute_prf1(y_true, y_pred)
    cal = evaluate_calibration_metrics(calibration_pairs)

    q_correct_total = sum(1 for yt, yp in zip(y_true, y_pred) if yt == yp)
    cat_summary = {}
    for cat, st in sorted(category_stats.items()):
        qt = st["q_total"] or 1
        total_cat_sheets = st["sheets"] or 1
        cat_summary[cat] = {
            **st,
            "question_accuracy": round(st["q_correct"] / qt, 4) if st["q_total"] else None,
            "exact_sheet_accuracy": round(st["exact_sheets"] / total_cat_sheets, 4),
            "manual_review_rate": round(st["q_review"] / qt, 4) if st["q_total"] else None,
        }

    return {
        "total_sheets_in_manifest": len(sheets),
        "valid_sheets_processed": valid_sheets,
        "corrupt_pdfs_tested": corrupt_total,
        "corrupt_pdfs_rejected": corrupt_rejected,
        "total_questions_evaluated": total_q,
        "question_classification_accuracy": round(q_correct_total / total_q, 4) if total_q else 0.0,
        "macro_precision": prf["macro_precision"],
        "macro_recall": prf["macro_recall"],
        "macro_f1": prf["macro_f1"],
        "weighted_f1": prf["weighted_f1"],
        "blank_detection_accuracy": round(blank_correct / blank_total, 4) if blank_total else 0.0,
        "blank_counts": {"correct": blank_correct, "total": blank_total},
        "multiple_mark_detection_accuracy": round(multi_correct / multi_total, 4) if multi_total else 0.0,
        "multiple_mark_counts": {"correct": multi_correct, "total": multi_total},
        "exact_sheet_accuracy": round(sheet_exact / valid_sheets, 4) if valid_sheets else 0.0,
        "exact_sheet_counts": {"exact": sheet_exact, "valid_sheets": valid_sheets},
        "score_calculation_accuracy_on_clean_sheets": round(score_eval_exact / score_eval_total, 4)
        if score_eval_total
        else 0.0,
        "score_calculation_counts": {"exact": score_eval_exact, "eligible_sheets": score_eval_total},
        "uncertainty_detection_exact_rate": round(uncertain_detected / uncertain_total, 4)
        if uncertain_total
        else 0.0,
        "uncertainty_flagged_for_review_rate": round(uncertain_flagged_review / uncertain_total, 4)
        if uncertain_total
        else 0.0,
        "uncertainty_counts": {
            "exact_status": uncertain_detected,
            "flagged_review": uncertain_flagged_review,
            "total": uncertain_total,
        },
        "manual_review_rate_questions": round(review_required_q / total_q, 4) if total_q else 0.0,
        "secondary_pass_invocations": secondary_pass_count,
        "calibration_ece": cal["ece"],
        "per_label_metrics": prf["per_label"],
        "by_category": cat_summary,
        "failures_sample": failures_sample,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end synthetic OCR/CV evaluation benchmark.")
    parser.add_argument("--dataset-dir", default="synthetic_dataset", help="Path containing generated dataset or target output")
    parser.add_argument("--count", type=int, default=120, help="Sheet count if generating")
    parser.add_argument("--regenerate", action="store_true", help="Regenerate synthetic dataset before benchmarking")
    parser.add_argument("--output-json", default="", help="Optional path to save full JSON metrics report")
    args = parser.parse_args()

    results = run_benchmark(args.dataset_dir, regenerate=args.regenerate, count=args.count)
    if args.output_json:
        out_p = Path(args.output_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
