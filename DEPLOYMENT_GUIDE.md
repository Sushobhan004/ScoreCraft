# Deployment Guide

## 1. Environment Configuration
Copy `.env.example` to `.env` and replace all placeholder secrets before starting production services:
- `DJANGO_SECRET_KEY`: Random 64+ character cryptographic secret
- `FIELD_ENCRYPTION_KEY`: Fernet URL-safe base64-encoded 32-byte key (protects encrypted files & TOTP secrets)
- `DOWNLOAD_SIGNING_SECRET`: Distinct HMAC secret for short-lived report/crop download tokens
- `DATABASE_URL` / `POSTGRES_PASSWORD`: PostgreSQL credentials for transactional storage & centralized result registers
- `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `REDIS_PASSWORD`: Redis broker & result cache credentials
- `WEBAUTHN_RP_ID`, `WEBAUTHN_ALLOWED_ORIGINS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`: Exact origin configuration matching gateway hostname
- `PRIVATE_STORAGE_ROOT`: Local or persistent volume outside the web root (container default: `/var/lib/mcq-storage`)

## 2. Production / Private-Cloud Container Deployment (`docker-compose.yml`)
The Compose stack builds isolated internal networks (`gateway_net`, `app_net`, `db_net`, `worker_isolated_net`) where PostgreSQL, Redis, and Celery workers (`worker_ocr`, `worker_scoring`) have no external ports.
- `backend/Dockerfile` includes `libgl1`, `libglib2.0-0`, and `tesseract-ocr` for containerized OCR rendering, running as non-root `appuser`.

```powershell
copy .env.example .env
# Edit secrets in .env before starting
docker compose up --build -d
```

1. **Migrate database** (executed automatically by the `backend` container command, or manually via):
   ```powershell
   docker compose exec backend python manage.py migrate --noinput
   ```
2. **Bootstrap initial `SUPER_ADMIN` user**:
   ```powershell
   docker compose exec backend python manage.py bootstrap_admin --username admin --email admin@example.internal
   ```
   Complete activation using the printed single-use token, register the WebAuthn passkey, and approve the device before operational login.
3. **Access the gateway**: Open `http://localhost:8080` (Nginx routes API traffic to `backend:8000` and frontend static bundle cleanly).

## 3. Local Windows Development Setup (PowerShell 5.1)
1. **Backend Virtual Environment & Dependencies**:
   ```powershell
   backend\.venv\Scripts\python.exe backend\manage.py migrate --noinput
   backend\.venv\Scripts\python.exe backend\manage.py runserver 127.0.0.1:8000
   ```
   > **Note on Raster OCR**: The local Windows workspace runs without a native `tesseract` binary by default; install Tesseract OCR onto `PATH` if non-OMR scanned raster text sheets will be processed locally without Celery Linux containers.
2. **Frontend Dev & Production Build**:
   ```powershell
   npm --prefix frontend run dev
   npm --prefix frontend run build
   ```
   Dev UI is served at `http://localhost:5173`.
3. **Verification, Model Training & Benchmark Commands**:
   ```powershell
   backend\.venv\Scripts\python.exe backend\manage.py check
   backend\.venv\Scripts\pytest.exe backend\tests -v
   npm --prefix frontend run build
   npx --yes pyright
   backend\.venv\Scripts\python.exe backend\apps\ocr\benchmark.py --dataset-dir synthetic_dataset --count 120 --regenerate --output-json benchmark_results.json
   # Tamaulipas dataset reproduction (requires extracted datasets/tamaulipas_omr):
   backend\.venv\Scripts\python.exe backend\apps\ocr\tam_dataset.py
   backend\.venv\Scripts\python.exe backend\apps\ocr\tam_trainer.py
   backend\.venv\Scripts\python.exe backend\apps\ocr\tam_evaluate.py
   ```
   - Production model weights live at [tam_omr_hybrid_v1.json](backend/apps/ocr/model_weights/tam_omr_hybrid_v1.json) and load into memory once per worker process with zero extra deep-learning library dependencies.
