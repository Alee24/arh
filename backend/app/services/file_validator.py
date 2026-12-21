from __future__ import annotations

import hashlib
import re
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

PYMUPDF_LOCK = threading.Lock()

HTML_SNIFF_RE = re.compile(
    rb"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b|<\?xml\s+version=.*<html)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass
class FileValidationResult:
    is_valid: bool
    validation_status: str  # valid, invalid_html_error, corrupted, unsupported, empty
    detected_format: str
    mime_type: str
    sha256_checksum: str
    file_size_bytes: int
    page_count: Optional[int] = None
    error_message: Optional[str] = None
    has_text_layer: Optional[bool] = None
    sample_text_chars: int = 0


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_downloaded_file(
    path: Path,
    expected_format: Optional[str] = None,
    allowed_formats: Optional[list[str]] = None,
) -> FileValidationResult:
    """Validate file contents using magic bytes and structural parsing.
    Explicitly catches HTML error pages masquerading as PDF/DOC/DOCX documents.
    """
    if not path.exists():
        return FileValidationResult(False, "corrupted", "unknown", "application/octet-stream", "", 0, None, "File does not exist.")

    size = path.stat().st_size
    if size == 0:
        return FileValidationResult(False, "empty", "unknown", "application/octet-stream", "", 0, None, "Downloaded file is empty (0 bytes).")

    sha256 = compute_sha256(path)
    with path.open("rb") as f:
        head = f.read(4096)

    # Detect HTML error pages masquerading as academic documents
    stripped_head = head.lstrip()
    if HTML_SNIFF_RE.match(stripped_head) or (b"<html" in stripped_head[:512].lower() and b"</html>" in head.lower()):
        return FileValidationResult(
            is_valid=False,
            validation_status="invalid_html_error",
            detected_format="html",
            mime_type="text/html",
            sha256_checksum=sha256,
            file_size_bytes=size,
            error_message="HTML page received instead of academic document (possible 403/404/login/error page).",
        )

    # Reject image files explicitly (JPEG, PNG, GIF, WebP, BMP, TIFF, SVG)
    if (
        head.startswith(b"\xff\xd8\xff")
        or head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith((b"GIF87a", b"GIF89a"))
        or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
        or head.startswith((b"BM", b"II*\x00", b"MM\x00*"))
        or stripped_head[:64].lower().startswith(b"<svg")
    ):
        return FileValidationResult(
            is_valid=False,
            validation_status="unsupported",
            detected_format="image",
            mime_type="image/unknown",
            sha256_checksum=sha256,
            file_size_bytes=size,
            error_message="Image file rejected; only actual academic documents (PDF, DOCX, DOC, TXT, RTF, ODT, EPUB) are accepted.",
        )

    detected_fmt = "unknown"
    mime = "application/octet-stream"
    page_count: Optional[int] = None
    has_text_layer: Optional[bool] = None
    sample_text_chars = 0

    # PDF magic bytes (%PDF-)
    if stripped_head.startswith(b"%PDF-"):
        detected_fmt = "pdf"
        mime = "application/pdf"
        if size < 512:
            return FileValidationResult(
                False, "corrupted", "pdf", mime, sha256, size, 0, "PDF file is implausibly small (<512 bytes)."
            )
        try:
            import pymupdf  # PyMuPDF

            with PYMUPDF_LOCK:
                with pymupdf.open(str(path)) as doc:
                    page_count = doc.page_count
                    if page_count <= 0:
                        return FileValidationResult(
                            False, "corrupted", "pdf", mime, sha256, size, 0, "PDF has zero pages."
                        )
                    # Fast text-layer detection across first 5 pages (flags image-only scans immediately!)
                    probe_pages = min(page_count, 5)
                    for p_idx in range(probe_pages):
                        sample_text_chars += len((doc[p_idx].get_text("text") or "").strip())
                    has_text_layer = sample_text_chars >= 80
        except ImportError:
            # Structural check fallback if PyMuPDF not installed in minimal test env
            with path.open("rb") as f:
                f.seek(max(0, size - 2048))
                tail = f.read()
            if b"%%EOF" not in tail and b"endobj" not in head:
                return FileValidationResult(
                    False, "corrupted", "pdf", mime, sha256, size, None, "PDF missing %%EOF trailer."
                )
        except Exception as exc:
            return FileValidationResult(
                False, "corrupted", "pdf", mime, sha256, size, None, f"PyMuPDF failed to parse PDF: {exc}"
            )
    # ZIP-based formats (DOCX, ODT, EPUB)
    elif head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    detected_fmt = "docx"
                    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                elif "content.xml" in names and "mimetype" in names:
                    detected_fmt = "odt"
                    mime = "application/vnd.oasis.opendocument.text"
                elif "META-INF/container.xml" in names:
                    detected_fmt = "epub"
                    mime = "application/epub+zip"
                else:
                    detected_fmt = "zip"
                    mime = "application/zip"
        except zipfile.BadZipFile as exc:
            return FileValidationResult(False, "corrupted", "docx", mime, sha256, size, None, f"Corrupted archive: {exc}")
    # Legacy Microsoft Word (.doc) OLE2 Compound Document
    elif head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        detected_fmt = "doc"
        mime = "application/msword"
    # RTF
    elif stripped_head.startswith(b"{\\rtf"):
        detected_fmt = "rtf"
        mime = "application/rtf"
    else:
        # Check if valid UTF-8/ASCII plain text document
        if b"\x00" not in head:
            try:
                head.decode("utf-8")
                detected_fmt = "txt"
                mime = "text/plain"
            except UnicodeDecodeError:
                detected_fmt = "unknown"

    if expected_format and expected_format.lower() == "pdf" and detected_fmt != "pdf":
        return FileValidationResult(
            False,
            "corrupted",
            detected_fmt,
            mime,
            sha256,
            size,
            None,
            f"Expected PDF document, but file signature matched '{detected_fmt}'.",
        )

    if allowed_formats:
        allowed_lower = {f.lower().lstrip(".") for f in allowed_formats}
        if detected_fmt not in allowed_lower:
            return FileValidationResult(
                False,
                "unsupported",
                detected_fmt,
                mime,
                sha256,
                size,
                page_count,
                f"Detected format '{detected_fmt}' is not in allowed formats {sorted(allowed_lower)}.",
            )

    if detected_fmt == "unknown":
        return FileValidationResult(
            False, "unsupported", "unknown", mime, sha256, size, None, "Unrecognized binary file format."
        )

    return FileValidationResult(
        is_valid=True,
        validation_status="valid",
        detected_format=detected_fmt,
        mime_type=mime,
        sha256_checksum=sha256,
        file_size_bytes=size,
        page_count=page_count,
        has_text_layer=has_text_layer,
        sample_text_chars=sample_text_chars,
    )
