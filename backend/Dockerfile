FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /var/lib/mcq-storage \
    && chown -R appuser:appuser /app /var/lib/mcq-storage

USER appuser

EXPOSE 8000
CMD ["gunicorn", "mcq_platform.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "4", "--timeout", "120"]
