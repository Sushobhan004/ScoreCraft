from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from apps.accounts.models import RiskLevel
from apps.accounts.services import create_security_alert
from apps.common.exceptions import AppError
from apps.common.storage import storage_service
from apps.ocr.templates import TEMPLATES
from apps.ocr.validator import (
    ALLOWED_IMAGE_EXTENSIONS,
    ALLOWED_UPLOAD_EXTENSIONS,
    PdfValidationError,
    convert_validated_image_file_to_pdf,
    validate_and_scan_pdf_file,
    validate_image_signature,
)


@dataclass
class PdfUploadResult:
    storage_key: str
    page_count: int
    file_size: int
    sha256_hash: str
    error_code: str = ""
    error_message: str = ""

    @property
    def is_valid(self) -> bool:
        return not self.error_code


def validate_template_name(raw_template: str | None) -> str:
    template_name = (raw_template or "AUTO").strip().upper()
    if template_name not in TEMPLATES:
        allowed = ", ".join(sorted(TEMPLATES.keys()))
        raise AppError("INVALID_TEMPLATE", f"Unknown sheet template '{template_name}'. Allowed: {allowed}.", 400)
    return template_name


def _handle_validation_error(
    exc: PdfValidationError,
    *,
    user,
    source_ip: str | None,
    alert_description_prefix: str,
) -> None:
    if exc.is_security_threat and user is not None:
        detail_suffix = f" [detail: {exc.reason_detail}]" if exc.reason_detail and exc.reason_detail not in exc.message else ""
        create_security_alert(
            event_type="SUSPICIOUS_DOCUMENT_UPLOAD",
            severity=RiskLevel.HIGH,
            description=f"{alert_description_prefix}: {exc.message}{detail_suffix}"[:500],
            user=user,
            source_ip=source_ip,
        )


def delete_storage_key_quietly(storage_key: str | None) -> None:
    if not storage_key:
        return
    try:
        storage_service.delete(storage_key)
    except Exception:
        pass


def stream_validate_and_store_pdf(
    uploaded_file,
    *,
    storage_prefix: str,
    user=None,
    source_ip: str | None = None,
    alert_description_prefix: str = "Suspicious PDF upload rejected",
    max_pages: int | None = None,
    raise_on_error: bool = True,
) -> PdfUploadResult:
    """
    Stream a multipart PDF upload into a bounded temporary file, verify its
    extension, size, magic header, threat patterns, and structural integrity,
    and persist valid files to encrypted private storage before cleanup.
    """
    filename = getattr(uploaded_file, "name", "") or ""
    max_size = settings.MAX_UPLOAD_SIZE_BYTES
    declared_size = getattr(uploaded_file, "size", None)

    storage_key = storage_service.generate_key(storage_prefix, "pdf")
    tmp_path: Path | None = None
    total_bytes = 0

    try:
        lower_name = filename.lower()
        ext = next((e for e in ALLOWED_UPLOAD_EXTENSIONS if lower_name.endswith(e)), "")
        if not ext:
            raise PdfValidationError(
                "INVALID_FILE_EXTENSION",
                "Only .pdf, .jpg, .jpeg, and .png files are permitted.",
            )

        is_image = ext in ALLOWED_IMAGE_EXTENSIONS

        if declared_size is not None and declared_size > max_size:
            raise PdfValidationError(
                "FILE_TOO_LARGE",
                f"File exceeds maximum allowed size of {max_size} bytes.",
            )

        hasher = hashlib.sha256()
        header_buf = b""
        header_checked = False
        chunks_iter = uploaded_file.chunks() if hasattr(uploaded_file, "chunks") else [uploaded_file.read()]

        with tempfile.NamedTemporaryFile(prefix="mcq_upload_", suffix=ext, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            for chunk in chunks_iter:
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > max_size:
                    raise PdfValidationError(
                        "FILE_TOO_LARGE",
                        f"File exceeds maximum allowed size of {max_size} bytes.",
                    )
                if not header_checked:
                    header_buf += chunk
                    if is_image:
                        needed = 8 if ext == ".png" else 3
                        if len(header_buf) >= needed:
                            header_checked = True
                            validate_image_signature(ext, header_buf[:16])
                    else:
                        stripped = header_buf.lstrip()
                        if len(stripped) >= 5:
                            header_checked = True
                            if not stripped[:5].startswith(b"%PDF-"):
                                raise PdfValidationError(
                                    "INVALID_FILE_SIGNATURE",
                                    "File signature does not match a valid PDF document.",
                                )
                hasher.update(chunk)
                tmp.write(chunk)

        if is_image:
            if not header_checked:
                raise PdfValidationError("EMPTY_OR_CORRUPT_FILE", "Uploaded image is empty or truncated.")
            canonical_bytes, validated = convert_validated_image_file_to_pdf(
                filename=filename,
                file_path=tmp_path,
                file_size=total_bytes,
                sha256_hash=hasher.hexdigest(),
            )
            storage_service.write_bytes(storage_key, canonical_bytes)
        else:
            validated = validate_and_scan_pdf_file(
                filename=filename,
                file_path=tmp_path,
                max_pages=max_pages,
                file_size=total_bytes,
                sha256_hash=hasher.hexdigest(),
            )
            storage_service.write_bytes(storage_key, tmp_path.read_bytes())
        return PdfUploadResult(
            storage_key=storage_key,
            page_count=validated.page_count,
            file_size=validated.file_size,
            sha256_hash=validated.sha256_hash,
        )
    except PdfValidationError as exc:
        _handle_validation_error(
            exc,
            user=user,
            source_ip=source_ip,
            alert_description_prefix=alert_description_prefix,
        )
        if raise_on_error:
            raise AppError(exc.code, exc.message, 400) from exc
        return PdfUploadResult(
            storage_key=storage_key,
            page_count=0,
            file_size=declared_size if (total_bytes == 0 and declared_size is not None) else total_bytes,
            sha256_hash="",
            error_code=exc.code,
            error_message=exc.message,
        )
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
