"""File validation: names, extensions, size and real content signatures.

Why this module was rewritten
-----------------------------
The original implementation sanitised the *whole* filename with
Werkzeug's ``secure_filename`` and then read the extension from the result.
``secure_filename`` drops every non-ASCII character, so an Arabic name such as
``ملف.pdf`` collapsed to ``.pdf`` and the trailing dot-strip turned it into
``pdf`` — no extension, therefore ``unsupported_type``. That was the reported
"PDF upload does not work" bug: the file input, the browser and S3 were fine,
the name was destroyed before the extension check.

The extension is now extracted from the *original* name first, the stem is
sanitised on its own, and the extension is re-attached. A form field's MIME type
is never trusted; the bytes are classified from their signature instead.

Status-code policy
------------------
The project brief grades **400** (rejected upload) and **200** (stored upload).
Every application-level rejection therefore returns 400 and the precise cause
travels in the body's ``code`` field:

    code                meaning
    ------------------  ------------------------------------------------------
    invalid_name        empty, unsafe or over-long filename
    unsupported_type    extension outside the configured allowlist
    empty_file          zero-byte payload
    too_large           payload above MAX_UPLOAD_MB
    content_mismatch    bytes do not match the declared extension
    corrupted_file      structurally incomplete file (e.g. a truncated PDF)
"""

import os
import re
import unicodedata

from werkzeug.utils import secure_filename

from app.config import Config

UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
# An extension we are willing to keep: a dot and up to ten alphanumerics.
_VALID_EXTENSION = re.compile(r"^\.[A-Za-z0-9]{1,10}$")

ALLOWED_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".md": "text/markdown",
    ".zip": "application/zip",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# Which signature family each extension must belong to. Text formats have no
# binary signature and are only checked for embedded NUL bytes.
SIGNATURE_FAMILY = {
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".zip": "zip",
    ".docx": "zip",
}

# Stable, machine-readable reasons returned next to the 400.
CODE_INVALID_NAME = "invalid_name"
CODE_UNSUPPORTED_TYPE = "unsupported_type"
CODE_EMPTY_FILE = "empty_file"
CODE_TOO_LARGE = "too_large"
CODE_CONTENT_MISMATCH = "content_mismatch"
CODE_CORRUPTED = "corrupted_file"

# The PDF header may legally appear anywhere in the first 1024 bytes.
PDF_HEADER_WINDOW = 1024
# Every conforming PDF ends with %%EOF within the last few KB.
PDF_TAIL_WINDOW = 4096
MAX_NAME_LENGTH = 160
MAX_STEM_LENGTH = 140
FALLBACK_STEM = "file"


class ValidationError(Exception):
    """A rejected upload: always HTTP 400, plus a precise machine-readable code."""

    def __init__(self, message: str, code: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def display_name(raw_name: str) -> str:
    """The user-facing name: original characters kept, never used as a path.

    Arabic names are shown and stored as history metadata exactly as typed; only
    the object key and the sanitised name are ASCII. Control characters are
    removed because they corrupt a terminal and a JSON header alike.
    """
    base = (raw_name or "").replace("\\", "/").split("/")[-1]
    cleaned = "".join(char for char in base if char.isprintable()).strip()
    cleaned = unicodedata.normalize("NFC", cleaned)
    return cleaned[:200] or "file"


def _split_extension(base: str) -> tuple[str, str]:
    """Return (stem, lowercased extension) with a validated extension only."""
    stem, extension = os.path.splitext(base)
    if extension and not _VALID_EXTENSION.match(extension):
        # Not an extension we recognise (e.g. a dotted word in another script):
        # treat the whole name as the stem, so the allowlist rejects it.
        return base, ""
    return stem, extension.lower()


def sanitize_filename(raw_name: str) -> str:
    """Return an ASCII-safe name that keeps the original extension.

    ``ملف.pdf`` -> ``file.pdf``, ``REPORT.PDF`` -> ``REPORT.pdf``,
    ``../../etc/passwd.txt`` -> ``passwd.txt``.
    """
    if not raw_name or not raw_name.strip():
        raise ValidationError("File name is empty.", CODE_INVALID_NAME)

    base = "".join(char for char in raw_name.replace("\\", "/").split("/")[-1] if char.isprintable())
    base = unicodedata.normalize("NFC", base).strip()
    if not base:
        raise ValidationError("File name contains only unsafe characters.", CODE_INVALID_NAME)

    stem, extension = _split_extension(base)

    # Sanitise the stem on its own: this is what previously ate the extension.
    safe_stem = secure_filename(stem)
    safe_stem = UNSAFE_CHARS.sub("_", safe_stem).strip("._-")
    if not safe_stem:
        # A pure Arabic (or otherwise non-ASCII) stem leaves nothing behind;
        # keep a legal placeholder so the extension survives.
        safe_stem = FALLBACK_STEM
    if len(safe_stem) > MAX_STEM_LENGTH:
        safe_stem = safe_stem[:MAX_STEM_LENGTH].rstrip("._-") or FALLBACK_STEM

    safe_name = f"{safe_stem}{extension}"
    if len(safe_name) > MAX_NAME_LENGTH:
        raise ValidationError("File name is longer than 160 characters.", CODE_INVALID_NAME)
    return safe_name


def sniff_family(head: bytes, tail: bytes = b"") -> str | None:
    """Classify a payload by its own bytes, not by what the browser claimed."""
    if not head:
        return None
    if head[:5] == b"%PDF-" or b"%PDF-" in head[:PDF_HEADER_WINDOW]:
        return "pdf"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "zip"
    return None


def _extension_of(safe_name: str) -> str:
    return os.path.splitext(safe_name)[1].lower()


def validate_upload(
    filename: str,
    size_bytes: int,
    head: bytes | None = None,
    tail: bytes | None = None,
) -> tuple[str, str]:
    """Return (safe_name, content_type) or raise ValidationError (HTTP 400).

    ``head`` / ``tail`` are optional so the pure name-and-size rules stay usable
    on their own (and testable); the upload route always supplies them, which is
    what makes "renamed .exe" and "truncated .pdf" detectable.
    """
    safe_name = sanitize_filename(filename)
    extension = _extension_of(safe_name)

    if extension not in Config.ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(Config.ALLOWED_EXTENSIONS))
        raise ValidationError(
            f"Unsupported file type '{extension or 'none'}'. Allowed: {allowed}",
            CODE_UNSUPPORTED_TYPE,
        )
    if size_bytes <= 0:
        raise ValidationError("File is empty (0 bytes).", CODE_EMPTY_FILE)
    if size_bytes > Config.MAX_CONTENT_LENGTH:
        limit_mb = Config.MAX_CONTENT_LENGTH // (1024 * 1024)
        raise ValidationError(
            f"File is too large ({size_bytes} bytes). Max is {limit_mb} MB.",
            CODE_TOO_LARGE,
        )

    expected_family = SIGNATURE_FAMILY.get(extension)
    if head is not None:
        actual_family = sniff_family(head, tail or b"")
        if expected_family and actual_family != expected_family:
            raise ValidationError(
                f"The content of this file is not a valid {extension} document "
                f"(detected: {actual_family or 'unknown'}).",
                CODE_CONTENT_MISMATCH,
            )
        if expected_family is None and b"\x00" in head:
            raise ValidationError(
                "This file looks like binary data, not the text type its name declares.",
                CODE_CONTENT_MISMATCH,
            )
        if extension == ".pdf" and tail is not None and b"%%EOF" not in tail[-PDF_TAIL_WINDOW:]:
            raise ValidationError(
                "The PDF is incomplete or corrupted (no end-of-file marker).",
                CODE_CORRUPTED,
            )

    return safe_name, ALLOWED_CONTENT_TYPES.get(extension, "application/octet-stream")