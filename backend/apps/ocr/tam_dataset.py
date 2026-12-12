from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from PIL import Image


PAIR_RE = re.compile(r"(\d+)\s*:\s*([^\s\t]+)")
HEADER_ID_RE = re.compile(r"^ID:\s*(\S+)")

# Prefer reviewed duplicate schools over redundant duplicate copies
PREFER_SCHOOL_PRIORITY = {"School024": 0, "School001": 1, "School026": 0, "School002": 1, "School033": 0, "School005": 1}


def parse_tam_annotation(txt_path: Path) -> dict[str, Any]:
    raw = txt_path.read_text(encoding="utf-8", errors="replace")
    stripped = raw.strip()
    if stripped == "Error" or not stripped:
        return {
            "is_error": True,
            "student_id": "",
            "total_questions": 0,
            "answers": {},
            "has_multiple": False,
            "blank_count": 0,
            "multi_count": 0,
        }

    first_line = raw.splitlines()[0].strip() if raw.splitlines() else ""
    m_id = HEADER_ID_RE.match(first_line)
    student_id = m_id.group(1) if m_id else ""
    pairs = {int(q): tok.strip().upper() for q, tok in PAIR_RE.findall(raw)}
    blank_count = sum(1 for v in pairs.values() if v == "X")
    multi_count = sum(1 for v in pairs.values() if v == "M")
    return {
        "is_error": False,
        "student_id": student_id,
        "total_questions": len(pairs),
        "answers": {str(q): v for q, v in sorted(pairs.items())},
        "has_multiple": multi_count > 0,
        "blank_count": blank_count,
        "multi_count": multi_count,
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def build_split_manifest(
    dataset_root: str | Path = "datasets/tamaulipas_omr",
    output_manifest: str | Path = "datasets/processed/split_manifest.json",
    seed: int = 42,
) -> dict[str, Any]:
    """
    Deduplicate exact images, group sheets sharing identical student IDs to eliminate
    cross-split leakage, and stratify into deterministic 70% train / 15% val / 15% test splits.
    """
    root = Path(dataset_root)
    jpg_paths = sorted(root.rglob("*.jpg"))
    if not jpg_paths:
        raise FileNotFoundError(f"No extracted JPG files found under {root}")

    by_sha: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for jpg_p in jpg_paths:
        txt_p = jpg_p.with_suffix(".txt")
        if not txt_p.exists():
            continue
        rel_jpg = jpg_p.relative_to(root).as_posix()
        rel_txt = txt_p.relative_to(root).as_posix()
        parts = jpg_p.parts
        school = next((p for p in parts if p.startswith("School")), "Unknown")
        grade = next((p for p in parts if p.startswith("Grade")), "Unknown")
        with Image.open(jpg_p) as im:
            width, height = im.size
        sha = _sha256_file(jpg_p)
        ann = parse_tam_annotation(txt_p)
        by_sha[sha].append(
            {
                "jpg_rel": rel_jpg,
                "txt_rel": rel_txt,
                "school": school,
                "grade": grade,
                "width": width,
                "height": height,
                "sha256": sha,
                "priority": PREFER_SCHOOL_PRIORITY.get(school, 5),
                "ann": ann,
            }
        )

    unique_records: list[dict[str, Any]] = []
    damaged_holdout: list[dict[str, Any]] = []
    duplicate_drop_count = 0
    conflict_dup_count = 0

    for sha, entries in sorted(by_sha.items()):
        entries_sorted = sorted(entries, key=lambda e: (e["priority"], e["jpg_rel"]))
        canonical = entries_sorted[0]
        dup_paths = [e["jpg_rel"] for e in entries_sorted[1:]]
        duplicate_drop_count += len(dup_paths)

        ans_hashes = {
            hashlib.md5(json.dumps(e["ann"]["answers"], sort_keys=True).encode("utf-8")).hexdigest()
            for e in entries_sorted
        }
        has_conflict = len(ans_hashes) > 1
        if has_conflict:
            conflict_dup_count += 1

        rec = {
            "sheet_uid": sha[:16],
            "sha256": sha,
            "jpg_rel": canonical["jpg_rel"],
            "txt_rel": canonical["txt_rel"],
            "school": canonical["school"],
            "grade": canonical["grade"],
            "width": canonical["width"],
            "height": canonical["height"],
            "res_bucket": f"{canonical['width']}x{canonical['height']}",
            "duplicate_paths": dup_paths,
            "conflict_resolved_dup": has_conflict,
            **canonical["ann"],
        }
        if rec["is_error"]:
            damaged_holdout.append({**rec, "split": "damaged_holdout"})
        else:
            unique_records.append(rec)

    # Group by valid numeric student ID so same student never crosses splits
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in unique_records:
        sid = rec["student_id"]
        if sid and sid.isdigit():
            gkey = f"ID_{sid}"
        else:
            gkey = f"SHA_{rec['sheet_uid']}"
        groups[gkey].append(rec)

    # Stratify groups by dominant (total_questions, res_bucket, has_multiple)
    buckets: dict[tuple[int, str, bool], list[str]] = defaultdict(list)
    for gkey, items in sorted(groups.items()):
        dom_q = items[0]["total_questions"]
        dom_res = items[0]["res_bucket"]
        any_m = any(it["has_multiple"] for it in items)
        buckets[(dom_q, dom_res, any_m)].append(gkey)

    rng = random.Random(seed)
    split_for_group: dict[str, str] = {}
    for _, gkeys in sorted(buckets.items()):
        shuffled = list(gkeys)
        rng.shuffle(shuffled)
        n = len(shuffled)
        n_train = max(1, int(round(n * 0.70))) if n >= 3 else n
        n_val = max(0, int(round(n * 0.15))) if n >= 3 else 0
        if n_train + n_val >= n and n >= 3:
            n_train = max(1, n - 2)
            n_val = 1
        for gk in shuffled[:n_train]:
            split_for_group[gk] = "train"
        for gk in shuffled[n_train : n_train + n_val]:
            split_for_group[gk] = "val"
        for gk in shuffled[n_train + n_val :]:
            split_for_group[gk] = "test"

    splits: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "test": []}
    for gkey, items in sorted(groups.items()):
        sp = split_for_group[gkey]
        for it in items:
            splits[sp].append({**it, "group_key": gkey, "split": sp})

    summary = {}
    for sp, items in splits.items():
        q_dist = Counter(it["total_questions"] for it in items)
        r_dist = Counter(it["res_bucket"] for it in items)
        tok_dist: Counter[str] = Counter()
        for it in items:
            tok_dist.update(it["answers"].values())
        summary[sp] = {
            "sheets": len(items),
            "unique_groups": len({it["group_key"] for it in items}),
            "questions": sum(it["total_questions"] for it in items),
            "question_layouts": dict(q_dist),
            "resolutions": dict(r_dist),
            "token_counts": dict(tok_dist),
        }

    # Sanity check: zero SHA or numeric ID overlap across splits
    split_shas = {sp: {it["sha256"] for it in items} for sp, items in splits.items()}
    split_ids = {sp: {it["student_id"] for it in items if it["student_id"].isdigit()} for sp, items in splits.items()}
    assert not (split_shas["train"] & split_shas["val"])
    assert not (split_shas["train"] & split_shas["test"])
    assert not (split_shas["val"] & split_shas["test"])
    assert not (split_ids["train"] & split_ids["val"])
    assert not (split_ids["train"] & split_ids["test"])
    assert not (split_ids["val"] & split_ids["test"])

    manifest_obj = {
        "dataset_root": str(root.as_posix()),
        "seed": seed,
        "raw_total_jpgs": len(jpg_paths),
        "unique_valid_sheets": len(unique_records),
        "duplicate_images_removed": duplicate_drop_count,
        "conflicting_duplicate_groups_resolved": conflict_dup_count,
        "damaged_error_sheets_count": len(damaged_holdout),
        "summary": summary,
        "splits": splits,
        "damaged_holdout": damaged_holdout,
    }

    out_p = Path(output_manifest)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(manifest_obj, indent=2), encoding="utf-8")
    return manifest_obj


if __name__ == "__main__":
    res = build_split_manifest()
    print(json.dumps({k: v for k, v in res.items() if k not in ("splits", "damaged_holdout")}, indent=2))
