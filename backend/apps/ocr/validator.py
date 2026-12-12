import hashlib
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path
import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageOps
from pypdf import PdfReader
from django.conf import settings


logger = logging.getLogger(__name__)

ALLOWED_UPLOAD_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png")
ALLOWED_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
MAX_IMAGE_PIXELS = 80_000_000


MALICIOUS_PDF_PATTERNS = [
    re.compile(rb"/JavaScript\b", re.IGNORECASE),
    re.compile(rb"/S\s*/JS\b", re.IGNORECASE),
    re.compile(rb"/JS\s*(?:\(|<)", re.IGNORECASE),
    re.compile(rb"/Launch\b", re.IGNORECASE),
    re.compile(rb"/SubmitForm\b", re.IGNORECASE),
    re.compile(rb"/RichMedia\b", re.IGNORECASE),
]

POST_EOF_ACTION_PATTERNS = [
    re.compile(rb"/EmbeddedFiles?\b", re.IGNORECASE),
    re.compile(rb"/OpenAction\s*<<", re.IGNORECASE),
    re.compile(rb"/AA\s*<<"),
]

_DANGEROUS_EMBFILE_EXTENSIONS = {
    ".exe", ".dll", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe",
    ".js", ".jse", ".mjs", ".cjs", ".wsf", ".wsh", ".hta", ".msi", ".msp",
    ".scr", ".pif", ".jar", ".py", ".pyc", ".sh", ".bash", ".zsh", ".pl",
    ".rb", ".php", ".asp", ".aspx", ".jsp", ".html", ".htm", ".xhtml",
    ".svg", ".swf", ".lnk", ".scf", ".url", ".docm", ".xlsm", ".pptm",
    ".dotm", ".xltm", ".zip", ".rar", ".7z", ".tar", ".gz", ".iso",
    ".img", ".cab", ".apk", ".dmg", ".pkg", ".app", ".deb", ".rpm", ".pdf",
}
_SAFE_PASSIVE_EMBFILE_PREFIXES = (
    "content cre",
    "c2pa",
    "provenance",
    "metadata",
    "factur-x",
    "zugferd",
)
_SAFE_PASSIVE_EMBFILE_EXTENSIONS = (".json", ".xml", ".xmp", ".txt", ".c2pa", ".cbor")
_MAX_SAFE_EMBFILE_BYTES = 2 * 1024 * 1024
_HIGH_RISK_SCRIPT_MARKERS_RE = re.compile(
    rb"(?:<script\b|<\?php|javascript:|vbscript:|wscript\.shell|activexobject\b|powershell\b)",
    re.IGNORECASE,
)
_MARKUP_CONTAINER_MARKERS_RE = re.compile(
    rb"(?:<html\b|<svg\b)",
    re.IGNORECASE,
)
_SVG_START_RE = re.compile(rb"<svg\b", re.IGNORECASE)
_SVG_UNSAFE_ATTR_RE = re.compile(
    rb"(?:<foreignObject\b|\bon[a-z]{3,20}\s*=)",
    re.IGNORECASE,
)
_MAGIC_HEADER_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"MZ", "PE/MZ executable header"),
    (b"\x7fELF", "ELF executable header"),
    (b"#!", "shell shebang header"),
    (b"PK\x03\x04", "ZIP/Office archive header"),
    (b"Rar!", "RAR archive header"),
    (b"7z\xbc\xaf\x27\x1c", "7z archive header"),
)

STREAM_START_RE = re.compile(rb"(?:>>|[\r\n])[ \t\r\n]*stream[ \t]*(?:\r\n|\n|\r)")
ENDSTREAM_RE = re.compile(rb"endstream\b")


class PdfValidationError(Exception):
    def __init__(self, code: str, message: str, is_security_threat: bool = False, reason_detail: str = ""):
        self.code = code
        self.message = message
        self.is_security_threat = is_security_threat
        self.reason_detail = reason_detail
        super().__init__(message)


@dataclass
class ValidatedPdfResult:
    page_count: int
    file_size: int
    sha256_hash: str


def _validate_filename_and_size(filename: str, size: int, allowed_extensions: tuple[str, ...] = (".pdf",)) -> str:
    lower = (filename or "").lower()
    matched_ext = next((ext for ext in allowed_extensions if lower.endswith(ext)), "")
    if not matched_ext:
        allowed_str = ", ".join(allowed_extensions)
        raise PdfValidationError("INVALID_FILE_EXTENSION", f"Only {allowed_str} files are permitted.")

    if size < 16:
        raise PdfValidationError("EMPTY_OR_CORRUPT_FILE", "Uploaded file is empty or too small to be valid.")

    max_size = settings.MAX_UPLOAD_SIZE_BYTES
    if size > max_size:
        raise PdfValidationError("FILE_TOO_LARGE", f"File exceeds maximum allowed size of {max_size} bytes.")
    return matched_ext


def validate_image_signature(ext: str, header: bytes) -> None:
    if ext in (".jpg", ".jpeg"):
        if not header.startswith(b"\xff\xd8\xff"):
            raise PdfValidationError("INVALID_FILE_SIGNATURE", "File signature does not match a valid JPEG image.")
    elif ext == ".png":
        if not header.startswith(b"\x89PNG\r\n\x1a\n"):
            raise PdfValidationError("INVALID_FILE_SIGNATURE", "File signature does not match a valid PNG image.")
    else:
        raise PdfValidationError("INVALID_FILE_EXTENSION", "Unsupported image file extension.")


def convert_validated_image_file_to_pdf(
    filename: str,
    file_path: str | Path,
    file_size: int | None = None,
    sha256_hash: str | None = None,
) -> tuple[bytes, ValidatedPdfResult]:
    """
    Validate a JPEG or PNG scan (header signature, Pillow verification,
    decompression bomb guard, EXIF orientation normalization) and wrap it cleanly
    into a 1-page canonical PDF at OCR_RENDER_DPI resolution.
    """
    path = Path(file_path)
    actual_size = file_size if file_size is not None else path.stat().st_size
    ext = _validate_filename_and_size(filename, actual_size, ALLOWED_IMAGE_EXTENSIONS)

    raw_bytes = path.read_bytes()
    validate_image_signature(ext, raw_bytes[:16])

    prev_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_probe:
            img_probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            exif = img.getexif() if hasattr(img, "getexif") else None
            orientation_tag = int(exif.get(274, 1)) if exif else 1
            mode = img.mode
            w, h = img.size
            if w <= 0 or h <= 0 or w * h > MAX_IMAGE_PIXELS:
                raise PdfValidationError("INVALID_IMAGE_DIMENSIONS", "Image dimensions are invalid or exceed limits.")
            if orientation_tag != 1 or mode != "RGB":
                transposed = ImageOps.exif_transpose(img).convert("RGB")
                w, h = transposed.size
                img_np = np.array(transposed, dtype=np.uint8)
                ok, buf = cv2.imencode(".png", cv2.cvtColor(img_np, cv2.COLOR_RGB2BGR))
                if not ok:
                    raise PdfValidationError("CORRUPT_IMAGE", "Could not normalize uploaded image.")
                embed_bytes = buf.tobytes()
            else:
                embed_bytes = raw_bytes
    except PdfValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise PdfValidationError(
            "SECURITY_SCAN_REJECTED",
            f"Uploaded image exceeds safe pixel decompression bounds: {exc}",
            is_security_threat=True,
        ) from exc
    except Exception as exc:
        raise PdfValidationError("CORRUPT_IMAGE", f"Image structure could not be decoded: {exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max

    dpi_ref = float(getattr(settings, "OCR_RENDER_DPI", 200))
    page_w = max(72.0, (w * 72.0) / dpi_ref)
    page_h = max(72.0, (h * 72.0) / dpi_ref)
    pdf_doc = pymupdf.open()
    try:
        page = pdf_doc.new_page(width=page_w, height=page_h)
        page.insert_image(page.rect, stream=embed_bytes)
        pdf_bytes = pdf_doc.tobytes(deflate=True)
    finally:
        pdf_doc.close()

    digest = sha256_hash if sha256_hash is not None else hashlib.sha256(raw_bytes).hexdigest()
    # Structural verification of generated canonical PDF
    _validate_structural_pdf(doc_source=pdf_bytes, pypdf_stream=io.BytesIO(pdf_bytes), max_pages=1)
    return pdf_bytes, ValidatedPdfResult(page_count=1, file_size=len(pdf_bytes), sha256_hash=digest)


def _raise_security_rejection(reason: str) -> None:
    logger.warning("PDF rejected by security scan: %s", reason)
    raise PdfValidationError(
        "SECURITY_SCAN_REJECTED",
        f"Uploaded PDF contains disallowed active scripts, embedded files, or launch actions ({reason}).",
        is_security_threat=True,
        reason_detail=reason,
    )


def _scan_chunk_for_threats(chunk: bytes) -> None:
    for pattern in MALICIOUS_PDF_PATTERNS:
        m = pattern.search(chunk)
        if m:
            snippet = chunk[max(0, m.start() - 16) : m.end() + 24].decode("latin-1", errors="replace").replace("\n", " ").replace("\r", " ")
            _raise_security_rejection(f"token {pattern.pattern.decode('latin-1', errors='replace')} near {snippet!r}")


def _scan_post_eof_tail(tail: bytes) -> None:
    eof_idx = tail.rfind(b"%%EOF")
    trailing = tail[eof_idx:] if eof_idx >= 0 else tail
    _scan_chunk_for_threats(trailing)
    for pattern in POST_EOF_ACTION_PATTERNS:
        m = pattern.search(trailing)
        if m:
            _raise_security_rejection(f"post-EOF action {pattern.pattern.decode('latin-1', errors='replace')}")


class _NonStreamThreatScanner:
    """Scan PDF bytes for active threat directives while skipping binary stream...endstream bodies."""

    def __init__(self) -> None:
        self.in_stream = False
        self.buf = b""
        self.tail_window = b""

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.tail_window = (self.tail_window + chunk)[-4096:]
        data = self.buf + chunk
        pos = 0
        data_len = len(data)
        while pos < data_len:
            if not self.in_stream:
                m = STREAM_START_RE.search(data, pos)
                if m is None:
                    safe_end = max(pos, data_len - 64)
                    if safe_end > pos:
                        scan_end = min(data_len, safe_end + 32)
                        _scan_chunk_for_threats(data[pos:scan_end])
                    self.buf = data[safe_end:]
                    return
                if m.start() > pos:
                    _scan_chunk_for_threats(data[pos:m.start()])
                self.in_stream = True
                pos = m.end()
            else:
                m_end = ENDSTREAM_RE.search(data, pos)
                if m_end is None:
                    self.buf = data[max(pos, data_len - 32):]
                    return
                self.in_stream = False
                pos = m_end.end()
        self.buf = b""

    def finish(self) -> None:
        if self.buf:
            _scan_chunk_for_threats(self.buf)
            self.buf = b""
        if self.tail_window:
            _scan_post_eof_tail(self.tail_window)
            self.tail_window = b""


def _extract_xref_num(xref_val: str) -> int | None:
    m = re.match(r"^\s*(\d+)\s+0\s+R\b", xref_val or "")
    return int(m.group(1)) if m else None


def _is_safe_open_action_src(src: str) -> bool:
    s = (src or "").strip()
    if not s:
        return False
    if re.search(
        r"/(?:JavaScript|JS|Launch|EmbeddedFiles?|SubmitForm|RichMedia|URI|GoToR|GoToE|ImportData|Named|Next|AA)\b",
        s,
        re.IGNORECASE,
    ):
        return False
    if s.startswith("["):
        return True
    if s.startswith("<<") and re.search(r"/S\s*/GoTo\b", s, re.IGNORECASE):
        return True
    return False


_BENIGN_RESOURCE_SUBTYPES = {
    "/Image",
    "/Form",
    "/Type0",
    "/TrueType",
    "/Type1",
    "/MMType1",
    "/Type3",
    "/Type1C",
    "/CIDFontType0",
    "/CIDFontType0C",
    "/CIDFontType2",
    "/OpenType",
}
_BENIGN_RESOURCE_TYPES = {
    "/Font",
    "/FontDescriptor",
    "/ExtGState",
    "/XObject",
    "/Pattern",
    "/Shading",
    "/ColorSpace",
    "/Encoding",
    "/Metadata",
    "/OPI",
}


def _is_benign_pdf_resource_xref(doc: pymupdf.Document, ref_num: int | None) -> bool:
    if not ref_num:
        return False
    _, tgt_sub = doc.xref_get_key(ref_num, "Subtype")
    _, tgt_type = doc.xref_get_key(ref_num, "Type")
    try:
        tgt_src = doc.xref_object(ref_num, compressed=False) or ""
    except Exception:
        return False
    has_action_tokens = bool(
        re.search(r"/(?:JavaScript|JS|Launch|EmbeddedFiles?|SubmitForm|RichMedia|S)\b", tgt_src, re.IGNORECASE)
    )
    if has_action_tokens:
        return False
    if tgt_sub in _BENIGN_RESOURCE_SUBTYPES or tgt_type in _BENIGN_RESOURCE_TYPES:
        return True
    # Permit indirect resource dictionaries/arrays/streams lacking action directives (e.g. /Encoding, /ExtGState, /ICCBased)
    s_kind, _ = doc.xref_get_key(ref_num, "S")
    if s_kind == "null":
        return True
    return False


def _svg_segments_contain_active_markup(payload: bytes) -> str | None:
    """Inspect every <svg> block in payload for embedded scripts, foreignObject, or event handlers."""
    for match in _SVG_START_RE.finditer(payload):
        end_idx = payload.find(b"</svg", match.start())
        segment = payload[match.start() : (end_idx + 6 if end_idx != -1 else len(payload))]
        high_risk = _HIGH_RISK_SCRIPT_MARKERS_RE.search(segment)
        if high_risk:
            return high_risk.group(0).decode("latin-1", errors="replace")
        attr_hit = _SVG_UNSAFE_ATTR_RE.search(segment)
        if attr_hit:
            return attr_hit.group(0).decode("latin-1", errors="replace").strip()
    return None


def _validate_embedded_payload(label: str, payload: bytes, *, alt_labels: list[str] | None = None) -> None:
    all_labels = [lbl.strip() for lbl in ([label] + (alt_labels or [])) if lbl and lbl.strip()]
    for lbl in all_labels:
        lower_lbl = lbl.lower()
        for ext in _DANGEROUS_EMBFILE_EXTENSIONS:
            if lower_lbl.endswith(ext):
                _raise_security_rejection(f"disallowed embedded file extension '{lbl}'")

    if len(payload) > _MAX_SAFE_EMBFILE_BYTES:
        _raise_security_rejection(f"embedded file '{label}' exceeds safe size limit ({len(payload)} bytes)")

    for magic, desc in _MAGIC_HEADER_SIGNATURES:
        if payload.startswith(magic):
            _raise_security_rejection(f"disallowed payload in embedded file '{label}' ({desc})")

    head = payload[:4096].lstrip()
    if head.startswith(b"%PDF-"):
        _raise_security_rejection(f"disallowed payload in embedded file '{label}' (nested PDF header)")

    high_risk_match = _HIGH_RISK_SCRIPT_MARKERS_RE.search(head)
    if high_risk_match:
        token = high_risk_match.group(0).decode("latin-1", errors="replace")
        _raise_security_rejection(
            f"disallowed executable or script payload in embedded file '{label}' (matched '{token}')"
        )

    is_c2pa_jumbf = (
        any(lbl.lower().startswith(("content cre", "c2pa", "provenance")) for lbl in all_labels)
        and len(payload) >= 24
        and payload[4:8] == b"jumb"
        and b"c2pa" in payload[:64]
    )
    markup_match = _MARKUP_CONTAINER_MARKERS_RE.search(head)
    if markup_match:
        token = markup_match.group(0).decode("latin-1", errors="replace")
        if is_c2pa_jumbf and token.lower() == "<svg":
            # Scan the entire JUMBF container for active script payloads or unsafe SVG attributes
            # before accepting the passive creator icon badge.
            if not _HIGH_RISK_SCRIPT_MARKERS_RE.search(payload):
                unsafe_svg_token = _svg_segments_contain_active_markup(payload)
                if unsafe_svg_token is None:
                    return
                _raise_security_rejection(
                    f"disallowed executable or script payload in embedded file '{label}' (matched '{unsafe_svg_token}')"
                )
        _raise_security_rejection(
            f"disallowed executable or script payload in embedded file '{label}' (matched '{token}')"
        )

    is_known_safe_name = any(
        lbl.lower().endswith(_SAFE_PASSIVE_EMBFILE_EXTENSIONS)
        or any(lbl.lower().startswith(p) for p in _SAFE_PASSIVE_EMBFILE_PREFIXES)
        for lbl in all_labels
    )
    if not is_known_safe_name:
        # Require extensionless/unknown-named attachments to be clean UTF-8/JSON/XML text rather than arbitrary binary blobs
        is_text_like = head.startswith((b"{", b"[", b"<")) or all(
            b in (9, 10, 13) or 32 <= b <= 126 or b >= 128 for b in payload[:1024]
        )
        if not is_text_like:
            _raise_security_rejection(f"unrecognized binary embedded file '{label}'")


def _validate_embedded_files(doc: pymupdf.Document) -> None:
    emb_count = doc.embfile_count()
    validated_hashes: set[str] = set()
    for idx in range(emb_count):
        info = doc.embfile_info(idx)
        alt_labels = [str(info.get(k) or "") for k in ("name", "filename", "ufilename") if info.get(k)]
        label = alt_labels[0] if alt_labels else f"embedded_{idx}"
        try:
            payload = doc.embfile_get(idx)
        except Exception:
            _raise_security_rejection(f"unreadable embedded file '{label}'")
        _validate_embedded_payload(label, payload, alt_labels=alt_labels)
        validated_hashes.add(hashlib.sha256(payload).hexdigest())

    xref_count = doc.xref_length()
    filespec_labels: dict[int, str] = {}
    for xref in range(1, xref_count):
        try:
            _, type_val = doc.xref_get_key(xref, "Type")
            if type_val == "/Filespec":
                ef_kind, ef_val = doc.xref_get_key(xref, "EF")
                if ef_kind != "null":
                    _, fname_val = doc.xref_get_key(xref, "F")
                    _, ufname_val = doc.xref_get_key(xref, "UF")
                    f_label = (ufname_val or fname_val or f"filespec_{xref}").strip("()")
                    for ref_m in re.finditer(r"(\d+)\s+0\s+R", ef_val or ""):
                        filespec_labels[int(ref_m.group(1))] = f_label
        except Exception:
            continue

    # Also inspect any raw /Filespec or /EmbeddedFile stream xrefs not already validated via Catalog /Names
    for xref in range(1, xref_count):
        try:
            _, sub_val = doc.xref_get_key(xref, "Subtype")
            _, type_val = doc.xref_get_key(xref, "Type")
        except Exception:
            continue
        if sub_val == "/EmbeddedFile" and doc.xref_is_stream(xref):
            try:
                stream_bytes = doc.xref_stream(xref) or b""
            except Exception:
                _raise_security_rejection(f"unreadable /EmbeddedFile stream xref {xref}")
            if hashlib.sha256(stream_bytes).hexdigest() in validated_hashes:
                continue
            _validate_embedded_payload(filespec_labels.get(xref, f"xref_{xref}"), stream_bytes)
        elif type_val == "/Filespec":
            ef_kind, ef_val = doc.xref_get_key(xref, "EF")
            if ef_kind != "null" and emb_count == 0:
                _, fname_val = doc.xref_get_key(xref, "F")
                _, ufname_val = doc.xref_get_key(xref, "UF")
                f_label = (ufname_val or fname_val or f"filespec_{xref}").strip("()")
                ref_match = re.search(r"(\d+)\s+0\s+R", ef_val or "")
                if not ref_match:
                    _raise_security_rejection(f"suspicious /Filespec xref {xref} without safe stream")
                tgt_xref = int(ref_match.group(1))
                try:
                    tgt_bytes = doc.xref_stream(tgt_xref) or b""
                except Exception:
                    _raise_security_rejection(f"unreadable /Filespec target stream xref {tgt_xref}")
                if hashlib.sha256(tgt_bytes).hexdigest() not in validated_hashes:
                    _validate_embedded_payload(f_label, tgt_bytes)


def _scan_doc_xrefs_for_threats(doc: pymupdf.Document) -> None:
    _validate_embedded_files(doc)
    xref_count = doc.xref_length()
    for xref in range(1, xref_count):
        try:
            obj_src = doc.xref_object(xref, compressed=False)
        except Exception:
            continue
        if not obj_src:
            continue
        obj_bytes = obj_src.encode("latin-1", errors="ignore")
        _scan_chunk_for_threats(obj_bytes)

        oa_kind, oa_val = doc.xref_get_key(xref, "OpenAction")
        if oa_kind != "null":
            if oa_kind in ("array", "dict"):
                if not _is_safe_open_action_src(oa_val):
                    _raise_security_rejection(f"xref {xref} unsafe OpenAction {oa_kind}: {oa_val[:120]}")
            elif oa_kind == "xref":
                ref_num = _extract_xref_num(oa_val)
                target_src = (doc.xref_object(ref_num, compressed=False) or "") if ref_num else ""
                if not _is_safe_open_action_src(target_src):
                    _raise_security_rejection(f"xref {xref} unsafe OpenAction ref {oa_val}: {target_src[:120]}")
            else:
                _raise_security_rejection(f"xref {xref} unexpected OpenAction kind={oa_kind}")

        aa_kind, aa_val = doc.xref_get_key(xref, "AA")
        if aa_kind != "null":
            _, type_val = doc.xref_get_key(xref, "Type")
            _, subtype_val = doc.xref_get_key(xref, "Subtype")
            ft_kind, _ = doc.xref_get_key(xref, "FT")
            is_action_host = (
                type_val in ("/Catalog", "/Page", "/Annot")
                or subtype_val in ("/Widget", "/Link", "/Screen")
                or ft_kind != "null"
                or (aa_kind == "dict" and bool(re.search(r"/(?:S|JavaScript|JS|Launch|SubmitForm|RichMedia|Next)\b", aa_val, re.IGNORECASE)))
            )
            if is_action_host:
                _raise_security_rejection(f"xref {xref} disallowed /AA trigger host ({type_val or subtype_val or 'dict'})")
            if aa_kind == "xref" and not _is_benign_pdf_resource_xref(doc, _extract_xref_num(aa_val)):
                _raise_security_rejection(f"xref {xref} suspicious /AA target {aa_val}")

        js_kind, js_val = doc.xref_get_key(xref, "JS")
        if js_kind != "null":
            s_kind, _ = doc.xref_get_key(xref, "S")
            _, type_val = doc.xref_get_key(xref, "Type")
            is_js_action = (
                s_kind != "null"
                or type_val in ("/Action", "/Names")
                or js_kind in ("string", "dict")
            )
            if is_js_action or (js_kind == "xref" and not _is_benign_pdf_resource_xref(doc, _extract_xref_num(js_val))):
                _raise_security_rejection(f"xref {xref} disallowed /JS object ({js_kind})")


def _validate_structural_pdf(
    *,
    doc_source: bytes | Path,
    pypdf_stream,
    max_pages: int | None,
) -> int:
    try:
        if isinstance(doc_source, Path):
            doc = pymupdf.open(str(doc_source))
        else:
            doc = pymupdf.open(stream=doc_source, filetype="pdf")
        page_count = doc.page_count
        if doc.needs_pass:
            doc.close()
            raise PdfValidationError("ENCRYPTED_PDF_UNSUPPORTED", "Password-protected PDFs are not supported.")
        _scan_doc_xrefs_for_threats(doc)
        for idx in range(page_count):
            _ = doc.load_page(idx).rect
        doc.close()
    except PdfValidationError:
        raise
    except Exception as exc:
        raise PdfValidationError("CORRUPT_PDF", f"PDF structure could not be parsed: {exc}") from exc

    try:
        reader = PdfReader(pypdf_stream, strict=False)
        if len(reader.pages) != page_count:
            raise PdfValidationError("CORRUPT_PDF", "PDF page directory mismatch.")
    except PdfValidationError:
        raise
    except Exception as exc:
        raise PdfValidationError("CORRUPT_PDF", f"PDF validation failed: {exc}") from exc

    limit = max_pages or settings.MAX_PDF_PAGES
    if page_count < 1:
        raise PdfValidationError("EMPTY_PDF", "PDF contains zero pages.")
    if page_count > limit:
        raise PdfValidationError(
            "PAGE_LIMIT_EXCEEDED",
            f"Document has {page_count} pages, exceeding the limit of {limit} pages.",
        )
    return page_count


def validate_and_scan_pdf(filename: str, data: bytes, max_pages: int | None = None) -> ValidatedPdfResult:
    """
    Validate file extension, magic header, size, PDF structural integrity,
    page limit, and active-content threat signatures before worker rendering.
    """
    _validate_filename_and_size(filename, len(data) if data else 0)

    # Actual file signature check (reject non-PDF renamed to .pdf)
    if not data.lstrip()[:5].startswith(b"%PDF-"):
        raise PdfValidationError("INVALID_FILE_SIGNATURE", "File signature does not match a valid PDF document.")

    scanner = _NonStreamThreatScanner()
    scanner.feed(data)
    scanner.finish()
    page_count = _validate_structural_pdf(
        doc_source=data,
        pypdf_stream=io.BytesIO(data),
        max_pages=max_pages,
    )
    sha256_hash = hashlib.sha256(data).hexdigest()
    return ValidatedPdfResult(page_count=page_count, file_size=len(data), sha256_hash=sha256_hash)


def validate_and_scan_pdf_file(
    filename: str,
    file_path: str | Path,
    max_pages: int | None = None,
    file_size: int | None = None,
    sha256_hash: str | None = None,
) -> ValidatedPdfResult:
    """
    Validate a PDF stored in a bounded temporary file using chunked scanning
    so large payloads are verified without redundant full-file regex buffers.
    """
    path = Path(file_path)
    actual_size = file_size if file_size is not None else path.stat().st_size
    _validate_filename_and_size(filename, actual_size)

    hasher = hashlib.sha256() if sha256_hash is None else None
    header_checked = False
    scanner = _NonStreamThreatScanner()
    chunk_size = 65536

    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            if hasher is not None:
                hasher.update(chunk)
            if not header_checked:
                stripped = chunk.lstrip()
                if stripped:
                    header_checked = True
                    if not stripped[:5].startswith(b"%PDF-"):
                        raise PdfValidationError(
                            "INVALID_FILE_SIGNATURE",
                            "File signature does not match a valid PDF document.",
                        )
            scanner.feed(chunk)

    scanner.finish()

    if not header_checked:
        raise PdfValidationError("INVALID_FILE_SIGNATURE", "File signature does not match a valid PDF document.")

    with path.open("rb") as fh:
        page_count = _validate_structural_pdf(
            doc_source=path,
            pypdf_stream=fh,
            max_pages=max_pages,
        )

    digest = sha256_hash if sha256_hash is not None else hasher.hexdigest()  # type: ignore[union-attr]
    return ValidatedPdfResult(page_count=page_count, file_size=actual_size, sha256_hash=digest)
