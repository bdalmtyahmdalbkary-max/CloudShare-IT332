"""Upload validation: filename safety, extension allow-list and size limits.

Every check raises :class:`ValidationError` carrying both the HTTP status the
caller should use and a stable machine-readable ``code``, so the route layer
never has to guess what went wrong.
"""

from __future__ import annotations

import os
import re
import unicodedata

from app.config import Config

DOC_ID_RE = re.compile(r"^doc_[a-f0-9]{12}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_CHARS = re.compile(r"[^\w\-. ()\[\]\u0600-\u06FF]", re.UNICODE)
MAX_FILENAME_LENGTH = 120

# Extension -> accepted MIME types. A browser can lie about the type, so this is
# a sanity check on the declared type, not a substitute for content scanning.
EXTENSION_MIME_MAP: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".doc": {"application/msword"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
    ".xls": {"application/vnd.ms-excel"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
    ".ppt": {"application/vnd.ms-powerpoint"},
    ".pptx": {"application/vnd.openxmlformats-officedocument.presentationml.presentation"},
    ".txt": {"text/plain", "application/octet-stream"},
    ".csv": {"text/csv", "text/plain", "application/csv", "application/octet-stream"},
    ".json": {"application/json", "text/plain", "application/octet-stream"},
    ".md": {"text/markdown", "text/plain", "application/octet-stream"},
    ".rtf": {"application/rtf", "text/rtf", "application/octet-stream"},
    ".xml": {"application/xml", "text/xml", "text/plain", "application/octet-stream"},
    ".log": {"text/plain", "application/octet-stream"},
    ".py": {"text/x-python", "text/plain", "application/octet-stream"},
    ".html": {"text/html", "text/plain", "application/octet-stream"},
    ".css": {"text/css", "text/plain", "application/octet-stream"},
    ".js": {"text/javascript", "application/javascript", "text/plain", "application/octet-stream"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".webp": {"image/webp"},
    ".gif": {"image/gif"},
    ".svg": {"image/svg+xml", "text/xml", "application/xml"},
    ".zip": {"application/zip", "application/x-zip-compressed", "application/octet-stream"},
    ".tar": {"application/x-tar", "application/tar", "application/octet-stream"},
    ".gz": {"application/gzip", "application/x-gzip", "application/octet-stream"},
}

DEFAULT_MIME = "application/octet-stream"

# Canonical type per extension. Kept separate from the accepted-type sets above
# because a set has no order: picking "the first non-generic member" would return
# a different MIME on different runs, and the value is stored in the metadata.
CANONICAL_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".md": "text/markdown",
    ".rtf": "application/rtf",
    ".xml": "application/xml",
    ".log": "text/plain",
    ".py": "text/x-python",
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".zip": "application/zip",
    ".tar": "application/x-tar",
    ".gz": "application/gzip",
}


class ValidationError(Exception):
    def __init__(self, message: str, status_code: int = 400, code: str = "invalid_request") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def max_bytes() -> int:
    return Config.MAX_UPLOAD_MB * 1024 * 1024


def sanitize_filename(raw_name: str) -> str:
    """Reduce any client-supplied name to a safe single path segment.

    Path separators are removed rather than escaped: ``../../etc/passwd`` becomes
    ``passwd``. Unicode letters (Arabic, for example) are preserved so a user's
    file keeps its readable name inside the bucket.
    """
    name = (raw_name or "").replace("\\", "/").split("/")[-1]
    name = unicodedata.normalize("NFC", name)
    name = _CONTROL_CHARS.sub("", name).strip().strip(".")
    name = _UNSAFE_CHARS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip()

    if not name:
        raise ValidationError("The filename is empty or contains no usable characters.", 400, "invalid_filename")
    if ".." in name:
        raise ValidationError("The filename contains an unsafe path sequence.", 400, "path_traversal")

    stem, extension = os.path.splitext(name)
    if not stem:
        raise ValidationError("The filename must have a name before the extension.", 400, "invalid_filename")
    if len(name) > MAX_FILENAME_LENGTH:
        stem = stem[: MAX_FILENAME_LENGTH - len(extension)]
        name = f"{stem}{extension}"
    return name


def validate_extension(safe_name: str) -> tuple[str, str]:
    extension = os.path.splitext(safe_name)[1].lower()
    if not extension:
        raise ValidationError(
            "The file has no extension; CloudStore requires a recognisable file type.",
            415,
            "missing_extension",
        )
    if extension not in Config.ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"'{extension}' files are not allowed. Allowed types: "
            + ", ".join(sorted(Config.ALLOWED_EXTENSIONS)),
            415,
            "unsupported_file_type",
        )
    return extension, _mime_for(extension)


def _mime_for(extension: str) -> str:
    """Deterministic canonical MIME type for an allowed extension."""
    return CANONICAL_MIME.get(extension, DEFAULT_MIME)


def validate_upload(filename: str, size_bytes: int) -> tuple[str, str, str]:
    """Validate a multipart upload.

    Returns ``(safe_name, content_type, extension)`` or raises ValidationError.
    """
    if not filename:
        raise ValidationError("A file is required; the form field must be named 'file'.", 400, "missing_file")
    if size_bytes <= 0:
        raise ValidationError("The file is empty (0 bytes).", 400, "empty_file")

    limit = max_bytes()
    if size_bytes > limit:
        raise ValidationError(
            f"The file is {size_bytes / (1024 * 1024):.1f} MB but the limit is "
            f"{Config.MAX_UPLOAD_MB} MB.",
            413,
            "file_too_large",
        )

    safe_name = sanitize_filename(filename)
    extension, content_type = validate_extension(safe_name)
    return safe_name, content_type, extension


def matches_declared_type(safe_name: str, declared: str | None) -> bool:
    """True when the browser's MIME type is absent or compatible with the extension."""
    if not declared:
        return True
    declared = declared.split(";")[0].strip().lower()
    if declared in {"", DEFAULT_MIME}:
        return True
    allowed = EXTENSION_MIME_MAP.get(os.path.splitext(safe_name)[1].lower(), set())
    return declared in allowed


def validate_document_id(doc_id: str) -> str:
    if not DOC_ID_RE.match(doc_id or ""):
        raise ValidationError("Document ids look like 'doc_ab12cd34ef56'.", 400, "invalid_id")
    return doc_id


def display_size(size_bytes: int) -> str:
    value = float(size_bytes or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"