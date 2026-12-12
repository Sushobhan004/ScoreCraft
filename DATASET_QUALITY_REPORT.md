# Dataset Quality Report (`Testing.zip`)

## 1. File Integrity & Pairing Audit
- **Archive Integrity**: Zero CRC errors across all `11,442` members (`zipfile.testzip() == None`).
- **Image Readability**: `5,721 / 5,721` JPEGs decode cleanly in RGB (`0` corrupt/truncated images).
- **Text Pairing**: `5,721 / 5,721` `.txt` annotation files pair cleanly 1:1 with `.jpg` files.

## 2. Exact Duplicate & Cross-School Leakage Findings
Checking exact `(CRC32, file_size)` signatures across all `5,721` images uncovered **`123` duplicate clusters comprising `124` redundant duplicate files** (leaving **`5,597` unique physical images**):

| Duplicate Cluster Origin | Count | Pattern Observed |
|---|---|---|
| `School001` vs `School024` | `55` pairs | Every file in `School001` (`20 Grade10 + 16 Grade11 + 19 Grade12`) is byte-for-byte identical to `School024`. |
| `School002` vs `School026` | `49` pairs | Every file in `School002` (`15 Grade10 + 22 Grade11 + 12 Grade12`) is byte-for-byte identical to `School026`. |
| `School005` vs `School033` (+ intra-school `School033`) | `19` groups (`20` extra files) | Includes 1 triple-duplicate (`School005/Grade11/File0001`, `School033/Grade11/File0064`, `School033/Grade11/File0065`). |

**Leakage Prevention Policy**: Splitting naively by filename or even by `School` alone would leak identical images across splits! Therefore, deduplication (`5,597` unique image groups) AND grouping by valid numeric student `ID:` (`61` non-duplicate numeric ID collisions where a student ID appears on >1 sheet) is mandatory before assigning `70% Train / 15% Validation / 15% Test`.

## 3. Annotation Noise & Ambiguity Audit
1. **Conflicting Labels Among Exact Byte-Identical Duplicates (`3` pairs)**:
   - `School002/Grade10/File0014` vs `School026/Grade10/File0014` (`ID: 2308`): Disagree on 3 questions — `Q24` (`D` vs `M`), `Q70` (`B` vs `X`), `Q72` (`B` vs `X`). Visual inspection confirms `Q24` has dark `A` + erased/partial `D` (`M`), `Q70` has light shading in `B`, and `Q72` has light marks.
   - `School002/Grade11/File0003` vs `School026/Grade11/File0003` (`ID: 2312`): Disagree on `Q87` (`C` vs `B`). Visual pixel inspection confirms **`B` is filled** (`School026` correct, `School002` mislabeled).
   - `School005/Grade11/File0011` vs `School033/Grade11/File0075` (`ID: 0058`): Disagree on `Q39` (`A` vs `C`). Visual pixel inspection confirms **`C` is lightly filled** (`School033` correct, `School005` mislabeled).
   - Notice that across these 3 conflicting exact duplicates, `School026` / `School033` reflect the corrected annotations; we record these 3 explicitly and keep one canonical deduplicated record (`School026`/`School033` priority, flagged as `conflict_resolved_dup` in the manifest — never selectively filtered on Test!).
2. **Digitized ID Read Errors**: `191` ID strings appear multiple times (`74` with differing sheet contents), mostly due to unreadable/blank ID bubbles encoded as e.g. `'2X4M'` or `'M3X2'`.
3. **Human Labeling Error Ceiling**: Because real scanned datasets contain light erased marks (`Q24`), faint pencil shading (`School005`, `School001/Grade11`), and isolated annotation noise (`Q87`, `Q39` in duplicate audit), minor human-annotation discrepancies (~`0.05%` of individual questions in the audited subset) represent a real-world ground-truth noise floor rather than synthetic perfection.

## 4. Damaged / Incomplete Sheet Inventory (`4` Sheets)
All 4 `'Error'` `.txt` files correspond directly to genuine physical page damage verified visually:
- `School029/Grade11/File0171` (`3396x4395`): Bottom-left corner torn/missing across `Q25–Q33`.
- `School030/Grade10/File0140` (`3396x4395`): Bottom-right corner obscured by folded paper covering `Q82–Q90`.
- `School030/Grade11/File0053` (`3396x4395`): Bottom-right corner obscured covering `Q94–Q100`.
- `School030/Grade11/File0269` (`6793x4395`): Wide scan with bottom-right folded corner over `Q97–Q100`.
These 4 sheets are explicitly quarantined into a dedicated `damaged_error_sheets` validation subset to verify `INVALID_REGION` / incomplete-document flagging cleanly.
