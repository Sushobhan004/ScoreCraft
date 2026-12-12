# Evaluator & Administrator User Guide

## 1. Access & Authentication
This is an administrator-provisioned private system with no public self-registration.
- **First-Time Activation**: Use the single-use invitation link/token provided by your administrator on the **Activate Invitation** screen to set a minimum 12-character password and enroll your FIDO2/WebAuthn passkey. An administrator must approve the device in **Trusted Devices** before login.
- **Standard Sign-In**: Enter username and password on the login screen, then complete **WebAuthn Passkey Verification**.
- **Unfamiliar IP / Recovery Sign-In**: Logging in from a new IP may prompt for step-up TOTP verification (available via **TOTP Recovery** when configured on an approved account).
- **Reauthentication**: Modifying answers on a **Finalized** evaluation requires recent session reauthentication via the inline Reauth prompt.

## 2. Setting Up Examinations & Official Answer Keys (Admin / Reviewer)
1. Navigate to **Exams & Answer Keys**.
2. Create an examination specifying name, date, total questions, paper sets (e.g., `A`, `B`), and marking scheme (`correct_marks`, `incorrect_marks`, `unanswered_marks`, multi-selection policy, and rounding policy).
3. Upload an answer-key PDF or supply structured questions per paper set (`A`, `B`, etc.).
4. Verify each question in **Answer Key Preview** and click **Publish**. Published answer keys are immutable and never modified automatically during student sheet OCR.

## 3. Submitting Student Answer Sheets (`Submissions & Batch`)
1. Choose **Individual Upload** or **Batch Upload**.
2. Select the target **Examination**, **Paper Set**, **Answer Sheet Type** (`Printed / OMR`, `Handwritten List`, or `Mixed`), and **Sheet Layout Template**:
   - `AUTO` — Automatically detects 1/2/3-column OMR layouts or embedded text.
   - `SINGLE_COL_OMR_4` — Single-column 4-option bubbles (`A–D`).
   - `TWO_COL_OMR_4` — Two-column 4-option bubbles (`A–D`).
   - `FIVE_OPT_OMR` — Single-column 5-option bubbles (`A–E`).
   - `TAM_3COL_90` — Tamaulipas 3-column 90-question orange-dropout OMR (`A–D`, calibrated ML ensemble).
   - `TAM_3COL_100` — Tamaulipas 3-column 100-question orange-dropout OMR (`A–D`, calibrated ML ensemble).
   - `HANDWRITTEN_LIST` — Printed/handwritten `1 - A` question list format.
3. Upload valid `.pdf`, `.jpg`, `.jpeg`, or `.png` files (`<= 20 MB`, `<= 10 pages`, magic-header/EXIF/malware/structure verified automatically).
4. **Batch Monitoring**: After submitting a batch, live status updates poll every 2 seconds while status is `QUEUED` or `PROCESSING`, showing completed counts, pending-review counts, and any per-file validation/processing errors cleanly.
5. **Identity Confirmation**: If a student record was uploaded with unconfirmed metadata, click **Confirm Identity** before running scoring.

## 4. Reviewing Detections & Correcting Answers (`Three-Panel Evaluation Workspace`)
Open any submitted document to launch the three-panel workspace:
- **Left Panel**: Displays the published official answer key (including Dropped/Bonus indicators).
- **Middle Panel (`Answer Sheet Viewer`)**:
  - Use **Zoom** controls, **Page (`P1`, `P2`, ...)** buttons, and the **Regions** toggle to inspect detected answer bounding boxes overlaid directly on the page image:
    - **Red**: `INVALID_REGION` / `INVALID_QUESTION` (missing or unparsed question)
    - **Amber**: `UNCERTAIN`, `MULTIPLE_MARKS`, or `NEEDS_REVIEW` (faint mark, half fill, `X` crossed-out mark, tick mark, or multi-mark)
    - **Slate**: `BLANK`
    - **Green**: Accepted / Confirmed
    - **Blue**: Currently selected question (click any region box on the page or row in the right panel to jump directly to its crop!)
  - Failed documents display structured `Processing Error` codes and messages at the top of the workspace.
- **Right Panel (`Detected Answers & Review`)**:
  - Displays `detection_status`, `confidence_tier` (`HIGH`, `MEDIUM`, `LOW`), calibrated confidence percentage, recognition method, and anomaly flags (`FAINT_MARK`, `PARTIAL_FILL`, `CROSSED_OUT`, `TICK_MARK`, `MULTIPLE_MARKS`, `LOW_CONTRAST_SCAN`).
  - Select option letters (`A–E`) or **Blank**, enter a mandatory **Audit Correction Reason**, and click **Save / Confirm**.

## 5. Computing & Finalizing Results (`Evaluations & Result Register`)
1. Once all `NEEDS_REVIEW` / `INVALID_QUESTION` items are resolved and student identity is confirmed, click **Evaluate** to generate a deterministic `DRAFT` score showing total marks, percentage, correct/wrong/blank counts, and question breakdown.
2. Click **Finalize Result** to assign a sequential register serial number, lock the initial run, and update the examination's centralized register exports.
3. If an authorized reviewer subsequently amends a finalized answer, the platform records a new `GradingRunRevision`, logs `previous_score` and `updated_score` in the immutable `AuditLog`, displays the **Revision Audit History** inside the workspace, and regenerates the exam register exports.
4. Download individual **PDF / Excel Reports** from the workspace or full exam registers (`17-column .xlsx` & summary `.pdf`) from **Result Register**.
