<div align="center">

<h1>ScoreCraft</h1>
<p><strong>AI-Powered MCQ &amp; OMR Examination Evaluation Platform</strong></p>
<p>
  An API-first, security-hardened examination evaluation SaaS platform built for schools, coaching institutes, and university exam cells — combining <strong>automated OpenCV OMR bubble checking</strong>, <strong>handwritten answer recognition</strong>, <strong>merged multi-student batch Excel generation</strong>, and <strong>confidence-gated human verification</strong>.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Django-REST_Framework-092E20?style=for-the-badge&logo=django&logoColor=white" alt="Django REST Framework" />
  <img src="https://img.shields.io/badge/React_18-TypeScript-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React 18 TypeScript" />
  <img src="https://img.shields.io/badge/OpenCV-OMR_Engine-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white" alt="OpenCV OMR Engine" />
</p>

**[Tech Stack](#tech-stack)** &nbsp;·&nbsp; **[Key Features](#key-features)** &nbsp;·&nbsp; **[Quick Setup](#quick-local-setup-windows-powershell)** &nbsp;·&nbsp; **[Working Procedures](#complete-working-procedures-step-by-step)** &nbsp;·&nbsp; **[Every Button Guide](#complete-guide-to-every-button-easy-language)**

</div>

---

<a id="tech-stack"></a>

## 💻 Tech Stack

### Backend & API
![Python 3.12](https://img.shields.io/badge/PYTHON_3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Django 5.1+](https://img.shields.io/badge/DJANGO_5.1+-092E20?style=for-the-badge&logo=django&logoColor=white)
![Django REST Framework](https://img.shields.io/badge/DJANGO_REST_FRAMEWORK-A30000?style=for-the-badge&logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/CELERY-37814A?style=for-the-badge&logo=celery&logoColor=white)
![Redis](https://img.shields.io/badge/REDIS-DC382D?style=for-the-badge&logo=redis&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/POSTGRESQL-316192?style=for-the-badge&logo=postgresql&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLITE-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Pytest](https://img.shields.io/badge/PYTEST-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white)

### Computer Vision, OCR & Document Exports
![OpenCV](https://img.shields.io/badge/OPENCV-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white)
![PyMuPDF](https://img.shields.io/badge/PYMUPDF-EA580C?style=for-the-badge)
![PyPDF](https://img.shields.io/badge/PYPDF-B91C1C?style=for-the-badge)
![Tesseract OCR](https://img.shields.io/badge/TESSERACT_OCR-0D9488?style=for-the-badge)
![NumPy](https://img.shields.io/badge/NUMPY-013243?style=for-the-badge&logo=numpy&logoColor=4DABCF)
![OpenPyXL Excel](https://img.shields.io/badge/OPENPYXL_.XLSX-217346?style=for-the-badge)
![ReportLab PDF](https://img.shields.io/badge/REPORTLAB_.PDF-E11D48?style=for-the-badge)

### Frontend & Responsive Web
![React 18](https://img.shields.io/badge/REACT_18-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TYPESCRIPT-3178C6?style=for-the-badge&logo=typescript&logoColor=white)
![Vite 5](https://img.shields.io/badge/VITE_5-646CFF?style=for-the-badge&logo=vite&logoColor=white)
![React Router](https://img.shields.io/badge/REACT_ROUTER-CA4245?style=for-the-badge&logo=reactrouter&logoColor=white)
![CSS Design System](https://img.shields.io/badge/CSS3_DESIGN_SYSTEM-1572B6?style=for-the-badge&logo=css3&logoColor=white)
![HTML5](https://img.shields.io/badge/HTML5-E34F26?style=for-the-badge&logo=html5&logoColor=white)
![Vitest](https://img.shields.io/badge/VITEST-6E9F18?style=for-the-badge&logo=vitest&logoColor=white)

### Security, Authentication & DevOps
![WebAuthn FIDO2](https://img.shields.io/badge/WEBAUTHN_FIDO2-4F46E5?style=for-the-badge)
![Argon2id](https://img.shields.io/badge/ARGON2ID-7C3AED?style=for-the-badge)
![Fernet Crypto](https://img.shields.io/badge/FERNET_ENCRYPTION-9333EA?style=for-the-badge)
![Docker](https://img.shields.io/badge/DOCKER-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![Nginx](https://img.shields.io/badge/NGINX-009639?style=for-the-badge&logo=nginx&logoColor=white)
![Git](https://img.shields.io/badge/GIT-F05032?style=for-the-badge&logo=git&logoColor=white)
![GitHub](https://img.shields.io/badge/GITHUB-181717?style=for-the-badge&logo=github&logoColor=white)

---

<a id="key-features"></a>

## ✨ Key Features

- **Multi-Format Input & Security-First Validation**: Accepts digital PDFs, rotated/skewed scanned PDFs, merged multi-student packets, and `.jpg` / `.jpeg` / `.png` images — enforcing strict file header inspection, page limits (`MAX_PDF_PAGES=10`, `BATCH_MAX_PDF_PAGES=500`), upload caps (`20 MB`), and active script/launch blocking while safely permitting passive `C2PA` (`Content Credentials`) badges.
- **High-Precision OpenCV + Tesseract OMR Engine**: Aligns sheets via deskew/perspective normalization, measures bubble fill-intensity ratios, detects Paper Sets (`A`–`D`), and classifies every question cleanly (`A`–`E`, `BLANK`, `MULTIPLE_MARKS`, `UNCERTAIN`, `INVALID_REGION`) using distinct semantic status colors (`Green`, `Red`, `Amber`, `Orange`, `Neutral Grey`).
- **Deterministic `Decimal` Grading Engine**: Strictly separated from OCR/computer vision so no language model or classifier modifies grading logic — calculates exact `Decimal` marks across configurable positive marks, negative penalties, unattempted marks, multi-answer keys, dropped/bonus questions, and optional `Multi-mark = Wrong` auto-penalties.
- **Zero-Manual Batch Upload & Class `.xlsx` Generation**: Upload one merged PDF packet containing an entire classroom, automatically split and grade each student page in one batch execution, extract roll number/name metadata directly from sheets, and download one ready-to-use `OpenPyXL` Excel register alongside individual `ReportLab` PDF scorecards.
- **Confidence-Gated Human Review & Audit Trail**: Sends high-confidence pages straight through grading while flagging `MULTIPLE_MARKS` or `UNCERTAIN` responses in the side-by-side **OMR Evaluation Workspace** with zoomable sheet previews — logging `original detection`, `corrected answer`, `previous score`, `updated score`, and evaluator reason on every manual override.
- **Invite-Only WebAuthn, `Argon2id` & Trusted Device Auth**: Zero public registration — protected by single-use invite activation tokens, `Argon2id` password hashing, `HttpOnly` cookie sessions, FIDO2/WebAuthn passkeys, `TOTP` MFA, Trusted Device approvals, step-up reauthentication prompts, and Fernet at-rest encryption.
- **Responsive SaaS Dashboard (`320px–1920px+`)**: Built with a collapsible `#151B32` deep navy desktop sidebar, slide-out mobile drawer, touch-friendly mobile card tables, persisted `Light / Dark` modes, one-click `Verify All` on parsed official answer keys, and a complete plain-language reference for every single button.

---

<a id="navigation"></a>

## 🧭 Navigation & Workflow

| Section | Covers | Jump |
| :--- | :--- | :--- |
| **Tech Stack & Project Layout** | Full categorized stack badges and repository directory layout | [Tech Stack](#tech-stack) · [Project Structure](#project-structure) |
| **Local Development Setup** | Windows PowerShell setup for Django API and React Vite frontend | [Quick Local Setup](#quick-local-setup-windows-powershell) |
| **Production & Configuration** | Docker Compose stack and every `.env` configuration option | [Docker](#docker-production-deployment) · [Env Variables](#environment-variables-reference) |
| **Working Procedures** | 7 end-to-end guides from first login to batch class Excel generation | [Complete Working Procedures](#complete-working-procedures-step-by-step) |
| **UI Button Reference** | Easy-language explanation for every button across all 10 screens | [Complete Guide to Every Button](#complete-guide-to-every-button-easy-language) |
| **Testing & Audit Reports** | Pytest, Vitest, Pyright verification & engineering reports | [Automated Testing](#automated-testing--verification) · [Project Reports](#additional-project-reports) |

<details>
<summary><strong>📑 Expand Full Index — All 7 Procedures &amp; 10 Screen Button Guides</strong></summary>

<br>

| Step-by-Step Working Procedures | UI Screen &amp; Button Reference |
| :--- | :--- |
| [1. First-Time Onboarding, Login & Security](#procedure-1-first-time-onboarding-login--security) | [1. Sidebar & Top Header Controls](#1-sidebar--top-header-controls) |
| [2. Creating an Exam & Publishing Answer Keys](#procedure-2-creating-an-exam--publishing-official-answer-keys) | [2. Login & Account Activation Pages](#2-login--account-activation-pages) |
| [3. Checking an Individual Student Answer Sheet](#procedure-3-checking-an-individual-student-answer-sheet) | [3. Dashboard Page](#3-dashboard-page) |
| [4. Batch Upload & Class Excel Generation](#procedure-4-batch-upload--automatic-class-excel-generation) | [4. Examinations & Official Answer Keys Page](#4-examinations--official-answer-keys-page) |
| [5. Manual Review, Correction & Finalization](#procedure-5-manual-review-correction--result-finalization) | [5. Submissions & Batch Upload Page](#5-submissions--batch-upload-page) |
| [6. PDF, OMR & Deterministic Scoring Pipeline](#procedure-6-under-the-hood-pdf-omr--deterministic-scoring-pipeline) | [6. OMR Evaluation Workspace Page](#6-omr-evaluation-workspace-page) |
| [7. Result Register Exports & Admin Maintenance](#procedure-7-result-register-exports--admin-security-maintenance) | [7. Centralized Result Register Page](#7-centralized-result-register-page) |
| | [8. Trusted Devices & Recovery Page](#8-trusted-devices--recovery-page) |
| | [9. Security & User Administration Page](#9-security--user-administration-page) |
| | [10. Security Reauthentication Popup](#10-security-reauthentication-popup) |

</details>

```mermaid
flowchart LR
    A["PDF / Image Upload"] --> B["PDF Security & C2PA Validator"]
    B --> C["OpenCV Bubble & OCR Engine"]
    C --> D{"Confidence Gate"}
    D -- "High Confidence" --> E["Deterministic Scorer"]
    D -- "Uncertain / Multi-Mark" --> F["Manual Review Workspace"]
    F --> E
    E --> G["Finalized Score · Excel & PDF Register"]

    style A fill:#4F46E5,stroke:#312E81,color:#FFFFFF
    style B fill:#0EA5E9,stroke:#0369A1,color:#FFFFFF
    style C fill:#7C3AED,stroke:#4C1D95,color:#FFFFFF
    style D fill:#D97706,stroke:#92400E,color:#FFFFFF
    style E fill:#2563EB,stroke:#1E40AF,color:#FFFFFF
    style F fill:#EA580C,stroke:#9A3412,color:#FFFFFF
    style G fill:#16A34A,stroke:#166534,color:#FFFFFF
```

---

<a id="project-structure"></a>

## 📁 Project Structure

```text
cheacker/
├── backend/
│   ├── apps/
│   │   ├── accounts/       # Invite-only Auth, WebAuthn, TOTP, Trusted Devices, Audit Security
│   │   ├── common/         # Storage encryption, streaming PDF validation, audit logging
│   │   ├── documents/      # Uploaded PDFs, rendered pages, crops, OCR recognized answers
│   │   ├── evaluations/    # Deterministic Decimal grading runs, revisions, audit logs
│   │   ├── exams/          # Examinations, Paper Sets (A-D), Marking Schemes, Answer Keys
│   │   ├── ocr/            # OpenCV bubble classifier, deskewing, merged PDF splitters
│   │   ├── reports/        # Excel (.xlsx) & PDF report generators
│   │   └── students/       # Student records, Individual & Batch submissions, Result Register
│   ├── mcq_platform/       # Django settings & root /api/v1/ URL routing
│   ├── tests/              # pytest automated unit, security, pipeline & benchmark tests
│   └── manage.py
├── frontend/
│   ├── src/
│   │   ├── api/            # Fetch client, CSRF helper, XHR upload progress helper
│   │   ├── components/     # StatusBadge, FileDropZone, ReauthModal
│   │   ├── pages/          # AuthPages, Dashboard, Exams, Submissions, Workspace, Register, Security, Devices
│   │   ├── App.tsx         # Collapsible desktop sidebar, mobile drawer, topbar & routes
│   │   └── index.css       # Light/Dark SaaS theme variables & responsive breakpoints
│   └── package.json
├── infra/nginx.conf        # Reverse proxy gateway for Docker deployment
├── docker-compose.yml      # Multi-network container stack (Gateway, Frontend, Backend, Workers, Postgres, Redis)
└── .env.example            # Production environment template
```

---

## Quick Local Setup (Windows PowerShell)

### 1. Backend Setup
From the project root (`cheacker/`):
```powershell
python -m venv backend\.venv
backend\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
backend\.venv\Scripts\python.exe backend\manage.py migrate
```

### 2. Create Your First Admin Account
The platform does **not** allow public signups. Create a `SUPER_ADMIN` using `bootstrap_admin`:
```powershell
backend\.venv\Scripts\python.exe backend\manage.py bootstrap_admin --username admin --email admin@example.com
```
- The command prints a **Single-use activation token**. Open the app, click **Activate Invitation**, enter the token, choose a password (min 12 characters), and enroll your WebAuthn passkey.
- Optionally add `--password YourStrongPass123!` during local setup if you want an active password immediately (you can approve your own initial device or approve devices via **Security & Users**).

### 3. Run the Backend & Frontend Servers
Open two terminals in `cheacker/`:

**Terminal 1 (Django API at `http://127.0.0.1:8000`)**:
```powershell
backend\.venv\Scripts\python.exe backend\manage.py runserver 127.0.0.1:8000
```

**Terminal 2 (React Vite UI at `http://localhost:5173`)**:
```powershell
npm --prefix frontend install
npm --prefix frontend run dev
```
Open **`http://localhost:5173`** in your browser (`vite.config.ts` proxies `/api` requests automatically to `127.0.0.1:8000`).

---

## Docker Production Deployment

```powershell
cp .env.example .env
# Edit .env with strong random secrets (DJANGO_SECRET_KEY, FIELD_ENCRYPTION_KEY, Postgres & Redis passwords)
docker compose up --build
```
Access the production gateway via Nginx at **`http://localhost:8080`**. PostgreSQL, Redis, and Celery OCR/scoring workers run on isolated internal networks with zero public ports exposed.

---

## Environment Variables Reference

Variables read from `.env` in `backend/mcq_platform/settings.py`:

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `DEBUG` | Enable Django debug mode (`False` in production) | `False` |
| `DJANGO_SECRET_KEY` | Cryptographic secret key (min 32+ chars in prod) | Dev fallback key |
| `FIELD_ENCRYPTION_KEY` | Fernet Base64 32-byte key for encrypted file storage | Optional in dev |
| `DOWNLOAD_SIGNING_SECRET` | HMAC secret for short-lived download tokens | Falls back to `DJANGO_SECRET_KEY` |
| `ALLOWED_HOSTS` | Comma-separated allowed hostnames | `localhost,127.0.0.1` |
| `DATABASE_URL` | PostgreSQL DSN (uses local SQLite if omitted) | SQLite `backend/db.sqlite3` |
| `REDIS_URL` | Redis connection URL for cache & Celery | In-memory cache if omitted |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | Celery Redis queues (`ocr` and `scoring`) | `memory://` (`ALWAYS_EAGER=True`) |
| `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` | Require HTTPS cookies (`False` only on local HTTP) | `not DEBUG` |
| `WEBAUTHN_RP_ID` / `WEBAUTHN_RP_NAME` | WebAuthn passkey relying party domain & label | `localhost` |
| `WEBAUTHN_ALLOWED_ORIGINS` | Allowed WebAuthn frontend origins | `http://localhost:5173,https://localhost` |
| `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS` | Allowed SPA frontend URLs | `http://localhost:5173,https://localhost` |
| `PRIVATE_STORAGE_ROOT` | Encrypted storage path outside web root | `backend/private_storage` |
| `MAX_PDF_PAGES` | Page limit for individual sheet upload | `10` |
| `BATCH_MAX_PDF_PAGES` | Page limit for merged batch PDF upload | `500` |
| `MAX_UPLOAD_SIZE_BYTES` | Maximum upload file size in bytes | `20971520` (`20 MB`) |
| `OCR_AUTO_ACCEPT_THRESHOLD` | Confidence threshold to auto-accept answers | `0.85` |
| `OCR_RENDER_DPI` | DPI used to render PDF pages for OMR/OCR | `200` |

---

## Complete Working Procedures (Step-by-Step)

Below is the exact step-by-step working procedure for both **operators using the website** and **what the backend does automatically behind the scenes**.

---

### Procedure 1: First-Time Onboarding, Login & Security

1. **Create User Account (Admin Only)**:
   - Public registration is disabled. A Super Admin creates accounts either via `manage.py bootstrap_admin` or inside **Security & Users** → **Create User & Issue Activation Token**.
   - The system generates a single-use **Activation Token** (`ACTIVATION_TOKEN_TTL_SECONDS = 86400`, 24 hours).
2. **Activate Account & Enroll Passkey**:
   - On the login screen, click **Activate Invitation**.
   - Enter your token, set a password (`>= 12` characters, hashed with **Argon2id**), name your device, and click **Set Password & Continue**.
   - Click **Register WebAuthn Passkey** to bind your Windows Hello, Touch ID, or USB security key.
3. **Device Approval**:
   - New devices start in `PENDING` state. A Super Admin goes to **Security & Users** → **Device Approvals & Revocations** and clicks **Approve**.
4. **Two-Step Sign-In**:
   - **Step 1**: Enter username + password → **Continue to Passkey Verification**.
   - **Step 2**: Complete WebAuthn passkey verification (**Authenticate with Passkey**).
   - **Unfamiliar IP Check**: Signing in from a new/unrecognized IP prompts a quick password or 6-digit TOTP check (**Complete Risk Verification**).
   - **Backup Login**: If your passkey prompt is unavailable on an approved account with 2FA enabled, click **TOTP Recovery** to log in using your 6-digit authenticator app code.
   - **High-Privilege Reauthentication**: Publishing answer keys, deleting finalized exams, approving/blocking devices, and creating/disabling users require password confirmation inside the **Reauth Modal** if more than `10` minutes (`REAUTH_WINDOW_SECONDS = 600`) have elapsed.

---

### Procedure 2: Creating an Exam & Publishing Official Answer Keys

1. Open **Exams & Answer Keys**.
2. Fill in **Examination Name**, **Date**, **Subject**, **Department / Org**, **Total Questions**, **Correct Marks**, **Incorrect Penalty**, and **Unattempted Marks**, then click **Create Exam & Paper Sets** (automatically generates Sets `A`, `B`, `C`, and `D`).
   - Need changes later? Click **Edit** on any exam row/card to update its name, date, total questions, or status (`ACTIVE` / `DRAFT` / `ARCHIVED`), or **Delete → Confirm Delete** to remove an unused exam and its stored files.
3. Select the target exam in **Configured Examinations** so **Official Answer-Key Management** opens below.
4. **Upload Official Keys**:
   - Select **Default Paper Set** (or leave **Auto-detect Paper Set & split merged multi-set Answer-Key PDFs** checked when uploading a merged PDF packet containing Set A, Set B, etc.).
   - Drag and drop one or multiple key PDFs/images into the box and click **Upload & Parse Key PDFs**.
   - The backend validates each file (`validator.py`), splits multi-set PDFs if enabled (`split_merged_answer_key_pdf`), extracts digital text or runs OMR bubble detection on scanned keys, and stores a numbered draft version (`Set A v1`, etc.).
5. **Verify & Publish**:
   - Filter questions using **All**, **Unverified**, or **Dropped** tabs.
   - To fix an option (`A`, `A,B`, or `A|C`) or drop a question, edit the row's input / **Drop** checkbox and click **Verify**.
   - Click **Verify All** in the **Quick Edit** header to mark all questions verified at once.
   - Click **Approve & Publish Key** → key status becomes **`PUBLISHED`** (permanently locked so no AI or user can silently alter it while grading).

---

### Procedure 3: Checking an Individual Student Answer Sheet

1. Open **Submissions & Batch** (ensure **Individual Upload** tab is selected).
2. Choose **Examination**, **Paper Set**, **Answer Sheet Type** (`Printed / OMR`, `Handwritten`, or `Mixed`), and **Sheet Layout Template** (`Auto-Detect` or a specific layout like `TWO_COL_OMR_4` / `TAM_3COL_90`).
3. Enter **Student Full Name**, **Roll Number / Registration ID**, and optional institution/semester/email.
4. Drag & drop or pick one `.pdf`, `.jpg`, `.jpeg`, or `.png` file (`<= 10` pages, backend limit `20 MB`), check/uncheck identity confirmation & **Multi-mark = Wrong**, and click **Upload Answer Sheet**.
5. **Automatic Processing**:
   - File streams through PDF security scanning (`validate_and_scan_pdf`) and is saved encrypted at rest.
   - OMR/OCR extracts all student answers (`1..N`).
   - If **Confirm student information is verified** was unchecked, status pauses at `IDENTITY_CONFIRMATION_REQUIRED`—click **Confirm Details → Confirm Identity** to proceed.
   - If any question is uncertain (`NEEDS_REVIEW` / `INVALID_QUESTION`), status becomes `MANUAL_REVIEW`.
   - When all questions are clean and a `PUBLISHED` answer key exists, it evaluates and finalizes automatically and shows the score in **Submitted Answer Sheets**.

---

### Procedure 4: Batch Upload & Automatic Class Excel Generation

Use this workflow when checking multiple student files or one merged PDF packet containing up to **`500` pages** (`BATCH_MAX_PDF_PAGES = 500`):

1. Open **Submissions & Batch** and switch to **Batch Upload**.
2. Select **Examination**, **Default Paper Set**, **Sheet Layout Template**, and **Merged Multi-Page PDF Handling**:
   - `Auto-split multi-student merged PDF`: Automatically separates different students inside one multi-page PDF.
   - `Split 1 student per page`: Treats every page as a separate student sheet.
   - `Keep each PDF as 1 student`: Treats each uploaded file as one student.
3. Drag & drop your PDF(s) or scanned image files (no manual row typing needed—optional overrides sit collapsed below if ever needed).
4. Choose **If more than 1 answer is selected on a question, mark it WRONG automatically** (recommended for strict OMR exams) and optionally **Re-evaluate & replace if a Roll Number already exists in this exam**.
5. Click **Execute Batch & Generate Excel**.
6. **Sequential Isolated Execution (`process_batch_sequential_task`)**:
   - Every student page is processed sequentially in isolation—if one sheet fails security/OCR, the rest of the batch still finishes cleanly and errors are listed separately.
   - Valid sheets are automatically OCR-read (extracting Student Name, Roll Number, Paper Set, Institution, Class, Subject), evaluated, finalized with sequential serial numbers, and written into one unified **Batch `.xlsx` Excel workbook** (`generate_batch_excel_export`).
7. Click **Download Batch Excel (.xlsx)** to download the complete class sheet, or click **Open Workspace (`Roll Number`)** on any sheet flagged for manual review.

---

### Procedure 5: Manual Review, Correction & Result Finalization

1. Click **Open Workspace** (or **Review**) on any submission or evaluation to open the **Three-Panel Evaluation Workspace**.
2. **Inspect Side by Side**:
   - **Left Panel**: Locked Official Answer Key (`Set X v#`).
   - **Middle Panel**: Full scanned/rendered sheet with color-coded bounding boxes (**Zoom In/Out** `50%–200%`, **Regions** toggle, page tabs `P1/P2`, and cropped **Original Image Crop** for the selected question).
   - **Right Panel**: Quick **Question Navigator (`Q1`, `Q2`, ...)**, confidence bar (`0–100%`), anomaly flags, and answer table.
3. **State Color Guide**:
   - **Green**: Correct / Verified / High-confidence accepted (`>= 0.85`).
   - **Red**: Incorrect answer / Invalid region.
   - **Amber**: Multiple marks selected (`MULTIPLE_MARKS`).
   - **Orange**: Uncertain detection (`UNCERTAIN` / `NEEDS_REVIEW`).
   - **Grey**: Unattempted (`BLANK`).
4. **Fix or Confirm Flagged Questions**:
   - Click **Needs Review** to filter only flagged questions, or step using **Prev / Next**.
   - Click option pills **A / B / C / D / E** (or **Blank** to clear), enter an **Audit Correction Reason**, and click **Save / Confirm Q#**. Every correction creates an immutable `ReviewRecord` audit entry.
5. **Score & Finalize**:
   - Click **Evaluate** to compute/recompute a `DRAFT` score.
   - Click **Finalize Result** to lock the evaluation (`FINALIZED`), assign an official sequential Serial Number, add the student to the **Result Register**, and generate downloadable **PDF Report** and **Excel Report** files.

---

### Procedure 6: Under-the-Hood PDF, OMR & Deterministic Scoring Pipeline

When any PDF or image enters the platform, the backend runs a modular 8-stage pipeline:

1. **Streaming Security Scan (`apps/ocr/validator.py`)**:
   - Verifies file size, PDF `%PDF-` / image magic bytes, and page counts.
   - Scans outside compressed page streams for disallowed `/JavaScript`, `/JS`, `/Launch`, dangerous `/OpenAction` scripts, and executable attachments while permitting benign navigation actions (`/Fit`, `/GoTo`) and passive C2PA `"Content Credentials"` provenance boxes.
2. **Page Extraction (`pymupdf`)**:
   - Extracts selectable PDF text (when digital) and renders each page to high-resolution PNG (`200 DPI` default).
3. **Orientation, Perspective & Image Preprocessing (`apps/ocr/preprocessing.py`)**:
   - Detects and rotates upside-down or sideways scans (`0°`, `90°`, `180°`, `270°`), applies 4-point perspective warp (`correct_perspective`) for skewed borders, deskews lines, and enhances contrast cleanly for OMR.
4. **Template & Layout Detection (`apps/ocr/templates.py`, `apps/ocr/tam_inference.py`)**:
   - Matches single-column, two-column (`TWO_COL_OMR_4`), 5-option (`FIVE_OPT_OMR`), Tamaulipas 3-column (`TAM_3COL_90`, `TAM_3COL_100`), or handwritten answer lists (`HANDWRITTEN_LIST`).
5. **Bubble Feature Extraction & Secondary Pass (`apps/ocr/classifier.py`)**:
   - Measures inner fill ratio, core darkness, quadrant variance, edge density, outer ring overflow, and crossed-out stroke ink on every bubble—automatically triggering an enhanced secondary pass on borderline marks.
6. **Calibrated Confidence & Classification**:
   - Maps raw fill margins through logistic calibration (`calibrate_confidence`) and assigns tiers:
     - **`HIGH`** (`>= 0.85`): Auto-accepted (`AUTO_ACCEPTED`).
     - **`MEDIUM`** (`>= 0.62`): Secondary check / review if ambiguous.
     - **`LOW`** (`< 0.62`): Routed cleanly to `NEEDS_REVIEW`.
   - Never silently converts unreadable regions or unconfirmed blanks into guesses.
7. **Deterministic `Decimal` Grading (`apps/evaluations/scoring.py`)**:
   - Completely decoupled from AI/OCR; scores strictly against the locked `PUBLISHED` key using exact `Decimal` arithmetic (`_score_question`).
   - Supports per-question overrides, section rules, dropped policies (`EXCLUDE`, `FULL_MARKS`, `ZERO_MARKS`), bonus marks, rounding (`NONE`, `HALF_UP_2`, `HALF_UP_1`, `HALF_UP_0`), and multi-selection rules (`INCORRECT`, `ALL_OR_NOTHING`, `PARTIAL_CREDIT`, `ANY_CORRECT`).
8. **Immutable Auditing & Reports (`apps/evaluations/models.py`, `apps/reports/services.py`)**:
   - Stores original page images, cropped question images, answer key version IDs, marking scheme snapshots, `AuditLog` entries, and `GradingRunRevision` diffs.

---

### Procedure 7: Result Register Exports & Admin Security Maintenance

- **Exporting Exam Registers**: Open **Result Register**, pick an examination, optionally filter by Name / Roll Number / Set, sort by Serial Number or Marks, and click **Download Excel Register** (17-column `.xlsx`) or **PDF Summary** (`A4` landscape PDF), or click **Notify Admin** to dispatch an alert for the latest export version.
- **Managing Your Account**: Open **Trusted Devices** (`⚙️` gear icon) to enroll backup hardware/platform keys, configure or rotate your 6-digit **TOTP Recovery** secret, or **Revoke** lost passkeys.
- **Admin Security Console**: Open **Security & Users** (`SUPER_ADMIN`) to create invite tokens, **Approve** / **Block** user passkey devices, **Resolve** security alerts, **Revoke Sessions**, **Disable** / **Enable** user accounts, and audit **Recent Login & IP Risk Events**.

---

## Complete Guide to Every Button (Easy Language)

Every button in the app is color-coded by what it does:
- **Indigo / Violet (Blue-Purple)**: Main actions like creating, saving, submitting, or running OCR.
- **Green / Teal**: Confirming, verifying, approving, finalizing, and downloading Excel reports.
- **Soft Blue**: Opening pages, viewing workspaces, switching tabs, or refreshing lists.
- **Orange**: Downloading PDF reports or viewing Uncertain (`NEEDS_REVIEW`) warnings.
- **Amber / Yellow**: Warnings, manual review attention, Blank option, or recovery actions.
- **Red**: Deleting, revoking, blocking, or disabling items.

---

### 1. Sidebar & Top Header Controls

| Button | Location | What It Does (Easy Language) |
| :--- | :--- | :--- |
| **Dashboard** | Left Sidebar | Opens the main overview screen with KPI cards, charts, pending reviews, and recent results. |
| **Exams & Answer Keys** | Left Sidebar | Opens the page where you create/edit exams and upload official answer keys. |
| **Submissions & Batch** | Left Sidebar | Opens the upload screen for checking single students or whole batches into Excel. |
| **Result Register** | Left Sidebar | *(Admins/Reviewers)* Opens the finalized score table and full exam Excel/PDF export tools. |
| **Trusted Devices** | Left Sidebar | Opens your passkey devices and backup 2FA TOTP settings. |
| **Security & Users** | Left Sidebar | *(Super Admin only)* Opens user creation, device approvals, security alerts, and login risk logs. |
| **Collapse / Expand Sidebar** | Top of Left Sidebar (Desktop) | Shrinks the sidebar to icons only so you get more workspace room, or expands it back. |
| **☰ Menu** & **✕ Close** | Top Bar / Drawer (Mobile & Tablet) | Opens or closes the navigation menu drawer on smaller screens. *(Hidden on big desktop screens.)* |
| **Search student / roll...** | Top Bar (Desktop) | Type any student name or roll number and press **Enter** to jump straight to matching submissions. |
| **Bell Icon (`🔔`)** | Top Bar | Shows how many sheets wait for manual review; clicking jumps straight to those pending sheets. |
| **Gear Icon (`⚙️`)** | Top Bar | Shortcut button that opens **Trusted Devices & Recovery**. |
| **Dark / Light (`🌙` / `☀️`)** | Top Bar | Switches the whole website between Light Mode and Dark Mode and remembers your choice. |
| **Sign Out** | Bottom of Left Sidebar | Safely logs you out and clears your browser session. |

---

### 2. Login & Account Activation Pages

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Show / Hide Password (`👁️`)** | Temporarily reveals or hides the password you are typing so you can check for typos. |
| **Continue to Passkey Verification** | Checks your username and password first, then asks for your passkey. |
| **Authenticate with Passkey** | Prompts your computer/phone security key (Windows Hello, Touch ID, USB key) to finish logging in. |
| **Activate Invitation** | Opens the screen for new users to redeem an admin-issued one-time invitation token. |
| **TOTP Recovery** | Opens backup login using a 6-digit authenticator app code instead of a passkey prompt. |
| **Sign In with TOTP Recovery** | Logs you in using your username, password, and 6-digit TOTP code (requires an approved device). |
| **Complete Risk Verification** | Appears only when logging in from an unfamiliar IP address; verifies your password or TOTP code before entering. |
| **Set Password & Continue** *(Activation)* | Uses your activation token to save a new password (min 12 characters) and proceeds to passkey registration. |
| **Register WebAuthn Passkey** *(Activation)* | Saves a passkey on your device; afterward, an admin must approve the device before you can sign in. |
| **Back / Back to Passkey Login / Back to Login / Return to Login** | Goes back to the login or previous step without making changes. |

---

### 3. Dashboard Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **New Submission** | Jumps directly to **Submissions & Batch** so you can upload answer sheets right away. |
| **Result Register** | *(Admins/Reviewers)* Jumps directly to the **Centralized Examination Result Register**. |
| **Review / Review Sheet** | Opens a student sheet that is waiting for manual review or identity confirmation inside the **Evaluation Workspace**. |
| **Exams** | Jumps to **Exams & Answer Keys** to configure exams or publish keys. |
| **Open / Open Workspace** | Opens any recent evaluation in the **Evaluation Workspace** to view its scanned image, answers, and score. |

---

### 4. Examinations & Official Answer Keys Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Create Exam & Paper Sets** | Creates a new exam with Sets A, B, C, and D and saves its positive, negative, and unattempted marks. |
| **Edit** | Opens a popup editor on that exam so you can update its name, date, subject, org, total questions, or status (`ACTIVE`, `DRAFT`, `ARCHIVED`). |
| **Save Changes / Cancel** *(Edit Modal)* | Saves your edited exam details or closes the modal without saving. |
| **Delete → Confirm Delete / Cancel** | Permanently deletes an exam and all its attached keys, submissions, and PDFs. Clicking once shows **Confirm Delete** and **Cancel** to prevent mistakes. *(Finalized exams can only be deleted by a Super Admin.)* |
| **Set A/B/C/D Version Tabs** | Switches which paper set and version (`Set A v1`, etc.) is currently displayed below. |
| **Remove** *(inside file box)* | Removes a chosen answer-key PDF/image from the upload queue before uploading. |
| **Upload & Parse Key PDFs** | Uploads one or multiple answer-key files (auto-splitting merged multi-set PDFs when checked) and automatically reads the official answers. |
| **All / Unverified / Dropped** | Filters the official answer-key question list to show every question, only unverified ones, or only dropped ones. |
| **Verify** *(per row/card)* | Saves your typed option edit (e.g., `A` or `A|C`) or `Drop` checkbox for that single question and marks that question green **Verified**. |
| **Verify All** | Marks **every unverified question** in that answer key version as **Verified** in one click (turns into disabled **All Verified** when done). |
| **Approve & Publish Key** | Permanently locks the answer key (`PUBLISHED`) so student sheets can be scored against it (may ask you to re-enter your password for security). |

---

### 5. Submissions & Batch Upload Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Individual Upload** | Switches to the form for checking one student sheet at a time and tracking its score in the table below. |
| **Batch Upload** | Switches to the form for uploading multiple files or a merged multi-page PDF and generating one Excel sheet for the whole class. |
| **Go to Exams & Answer Keys** | *(Shown when no exams exist)* Shortcuts you to create an exam first. |
| **Remove** *(inside file box)* | Removes a selected file before submitting. |
| **Upload Answer Sheet** *(Individual)* | Validates and uploads the student's PDF/image, runs OCR/OMR, and calculates their score automatically. |
| **Execute Batch & Generate Excel** *(Batch)* | Uploads all selected/merged files, splits pages per student, extracts names/rolls/sets/answers automatically, evaluates everyone, and builds a downloadable `.xlsx` file. |
| **Download Batch Excel (.xlsx)** | Downloads the generated Excel workbook containing every student from that batch run with their full details and score. |
| **Open Workspace (`Roll Number`)** *(Batch review banner)* | Opens any student sheet from the batch that paused for manual review. |
| **Refresh** | Reloads the **Submitted Answer Sheets** list so you see updated processing statuses and scores. |
| **Clear Filters** | Resets the search box, exam dropdown, and status dropdown to show all submissions. |
| **Confirm Details → Confirm Identity / Cancel** | Opens a popup showing what OCR read for Name/Roll/Institution so you can confirm or fix it before scoring. |
| **Open Workspace** | Opens that student's sheet in the **Three-Panel Evaluation Workspace**. |
| **Previous / Next** | Navigates between pages of submitted answer sheets (`10` records per page). |

---

### 6. OMR Evaluation Workspace Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Run OCR** | Re-runs image alignment and bubble/handwriting detection on the sheet (obeying the **Multi-mark = Wrong** checkbox). |
| **Evaluate** | Scores the recognized answers against the published official answer key and creates/updates a `DRAFT` evaluation. |
| **Finalize Result** | Locks the score as `FINALIZED`, assigns an official Serial Number, records it in the **Result Register**, and notifies administrators. |
| **PDF Report** | Downloads an individual formatted PDF scorecard for this student. |
| **Excel Report** | Downloads an individual Excel `.xlsx` scorecard for this student. |
| **Confirm Identity** | *(Warning banner when unconfirmed)* Marks the student's identity verified so scoring can proceed. |
| **All Panels / Sheet Preview / Questions / Answer Key** | *(Mobile & small screens)* Switches cleanly between panels so you don't have to scroll up and down endlessly on a phone. |
| **Zoom Out (`🔍-`) / Zoom In (`🔍+`)** | Shrinks or enlarges (`50%–200%`) the answer-sheet image inside its scrollable viewer frame. |
| **Page Tabs (`P1`, `P2`, ...)** | Switches the sheet preview when an answer sheet spans multiple pages. |
| **Prev / Next** | Jumps to the previous or next question in the list. |
| **All / Needs Review** | Filters the question buttons and table to show either every question or only flagged (`NEEDS_REVIEW` / `INVALID_QUESTION`) items. |
| **Question Pills (`Q1`, `Q2`, ...)** | Selects that question, zooms/highlights its region on the sheet image, and shows its cropped bubble strip. |
| **A / B / C / D / E** | Toggles option A, B, C, D, or E on/off when correcting or confirming the student's answer. |
| **Blank** | Clears all selected options so the question is saved as unattempted (`BLANK`). |
| **Save / Confirm Q#** | Saves your manual answer selection + **Audit Correction Reason**, logs the change in Revision Audit History, and updates the question status. |

---

### 7. Centralized Result Register Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Download Excel Register** | Downloads the official examination-wide `.xlsx` Excel register of all finalized students. |
| **PDF Summary** | Downloads a printable PDF summary report of the entire selected exam. |
| **Notify Admin (v#)** | Sends a notification email/log alerting administrators about the latest exported register version. |
| **Apply** | Filters the finalized register table using the Name, Roll Number, and Paper Set filters you entered. |
| **ASC / DESC** | Switches sorting between ascending (`ASC`) and descending (`DESC`) order. |
| **PDF / Download PDF Report** | Downloads the finalized individual PDF report card for that specific student. |

---

### 8. Trusted Devices & Recovery Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Register Passkey Device** | Enrolls a new FIDO2 passkey or security key under the device label you typed (must be approved by an admin before use). |
| **Configure TOTP Fallback / Rotate TOTP Secret** | Generates a secret key to link an authenticator app (like Google Authenticator) as backup 2FA recovery. |
| **Confirm TOTP** | Checks a 6-digit code from your authenticator app to enable TOTP recovery on your account. |
| **Revoke / Revoke Device** | Disables a registered passkey device so it can no longer be used to access your account. |

---

### 9. Security & User Administration Page

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Create User & Issue Activation Token** | Creates a new `USER`, `REVIEWER`, or `SUPER_ADMIN` account and displays their one-time activation token. |
| **Resolve / Resolve Alert** | Marks an open security warning/alert as `RESOLVED` after you inspect it. |
| **Approve** | Approves a pending passkey device so that user can log in with it. |
| **Block** | Blocks a suspicious or lost device from being used to sign in. |
| **Revoke Sessions** | Instantly signs that user out of all active sessions on every device. |
| **Disable / Enable** | Temporarily locks a user account (`Disable`) so they cannot log in, or unlocks it again (`Enable`). |

---

### 10. Security Reauthentication Popup

| Button | What It Does (Easy Language) |
| :--- | :--- |
| **Verify & Continue** | Asks you to re-enter your current password before completing sensitive actions (such as publishing official keys, deleting finalized exams, approving/blocking devices, or creating users). |
| **Cancel** | Closes the popup safely without performing the sensitive action. |

---

## Automated Testing & Verification

### Backend Tests (Django + Pytest)
```powershell
backend\.venv\Scripts\python.exe backend\manage.py check
backend\.venv\Scripts\pytest.exe backend\tests -v
```

### Frontend Build & Tests (TypeScript + Vite + Vitest)
```powershell
npm --prefix frontend run build
npm --prefix frontend test 
```

---

## Additional Project Reports

Detailed engineering reports and training/accuracy artifacts in the repository root:
- [PROJECT_AUDIT.md](PROJECT_AUDIT.md) / [FINAL_PROJECT_AUDIT.md](FINAL_PROJECT_AUDIT.md)
- [MODEL_AND_ALGORITHM_DOCUMENTATION.md](MODEL_AND_ALGORITHM_DOCUMENTATION.md)
- [TESTING_REPORT.md](TESTING_REPORT.md) / [ACCURACY_REPORT.md](ACCURACY_REPORT.md)
- [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) / [USER_GUIDE.md](USER_GUIDE.md)
