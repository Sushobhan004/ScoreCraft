# Dataset Structure Report (`Testing.zip`)

## 1. Archive Identity & Integrity
- **Source File**: `Testing.zip` (preserved unmodified at repository root)
- **Archive Size**: `6,046,634,130` bytes (`~5.63 GiB`)
- **CRC Integrity Check (`zipfile.testzip()`)**: Passed (`None` — zero corrupt archive entries)
- **Extracted Location**: `datasets/tamaulipas_omr/` (git-ignored)
- **Total Files**: `11,442` (`5,721` `.jpg` images + `5,721` `.txt` annotation files)
- **Pairing Integrity**: `0` unpaired `.jpg` files, `0` unpaired `.txt` files (`100%` 1:1 filename pairing)
- **Unreadable Images**: `0` out of `5,721` (`100%` valid RGB JPEGs verified with Pillow)

## 2. Directory Hierarchy
```
Testing.zip
└── Tamaulipas Multiple-Choice-Question Exam Image Dat/
    └── imgs_Tam_dataset/
        ├── School001/
        │   ├── Grade10/  (File0001.jpg, File0001.txt, ...)
        │   ├── Grade11/  (...)
        │   └── Grade12/  (...)
        ├── ...
        └── School042/
```
- **Schools**: `42` (`School001`–`School042`); 41 schools contain all 3 grades (`Grade10`, `Grade11`, `Grade12`), while `School036` contains only `Grade10` (`51` sheets) — total `124` leaf directories.
- **Documentation inside Archive**: None (`0` README, CSV, or PDF files; all files are `.jpg` + `.txt` pairs).

## 3. Image Format & Resolution Variants

| Resolution `(Width x Height)` | Image Count | Share | Origin Schools / Notes |
|---|---|---|---|
| `3396 x 4395` RGB JPEG | `4,528` | `79.15%` | Standard high-resolution portrait scan (`90`: 2,967, `100`: 1,558, `Error`: 3) |
| `2550 x 3300` RGB JPEG | `1,085` | `18.97%` | Lower-resolution portrait scan (`School003, 005, 009, 010, 017, 018, 020, 033`; `90`: 701, `100`: 384) |
| `6793 x 4395` RGB JPEG | `108` | `1.89%` | Wide flatbed double-width scan in `School030` where sheet is on left half and right half is blank white (`100`: 107, `Error`: 1) |

## 4. Answer-Sheet Physical Layouts (`HOJA DE RESPUESTAS`)
Visual inspection confirms all images share one canonical institutional form family (`HOJA DE RESPUESTAS`, Spanish fields `Nombre:` and `Fecha:`):
1. **Top ID Box**: Black rectangular border framing 4 horizontal rows of orange bubbles (`0–9`) representing a 4-digit Student ID.
2. **Lower Answer Grid Frame**: Heavy black outer rectangular border enclosing 3 side-by-side columns of orange-printed `(A)(B)(C)(D)` bubbles:
   - **90-Question Variant (`Grade10` + `Grade12`, `3,668` valid sheets)**:
     - Col 1: `Q1–Q30`, Col 2: `Q31–Q60`, Col 3: `Q61–Q90` (uniform 30 rows per column).
   - **100-Question Variant (`Grade11`, `2,049` valid sheets)**:
     - Col 1: `Q1–Q33`, Col 2: `Q34–Q66`, Col 3: `Q67–Q100` (33 + 33 + 34 rows).
   - **Error / Damaged Variant (`4` sheets)**:
     - Sheet bottom corner physically torn off (`School029/Grade11/File0171`) or obscured by a folded white triangle over bottom rows (`School030/Grade10/File0140`, `School030/Grade11/File0053`, `School030/Grade11/File0269`).

## 5. Annotation File Schema (`.txt`)
Each `.txt` file mirrors the 3-column sheet layout in plain tab-separated text (`701` bytes for 90Q, `781` bytes for 100Q, `8` bytes for `'Error\n\n\n'`):
```text
ID: 2240
 1: C 	 31: C 	 61: C
 ...
55: X 	 ...
```
- Notice `ID:` reflects the creator's digitized 4-digit OMR ID grid (so unreadable/multi-marked ID bubbles appear as e.g. `2X4M` or `M3X2`).
- Answer tokens represent **question-level ground truth** (no bubble-pixel bounding boxes exist in the `.txt` files; supervised bubble labels are inferred strictly from question choices `A/B/C/D` and blank `'X'`).
