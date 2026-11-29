"""File validation: names, extensions, size and empty-content checks."""

import os
import re

from werkzeug.utils import secure_filename

from app.config import Config

UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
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


class ValidationError(Exception):
    """Carries the HTTP status the route must return."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def sanitize_filename(raw_name: str) -> str:
    if not raw_name or not raw_name.strip():
        raise ValidationError("File name is empty.", 400)

    base = secure_filename(raw_name.replace("\\", "/").split("/")[-1])
    base = UNSAFE_CHARS.sub("_", base).strip("._-")

    if not base:
        raise ValidationError("File name contains only unsafe characters.", 400)
    if len(base) > 160:
        raise ValidationError("File name is longer than 160 characters.", 400)
    return base


def validate_upload(filename: str, size_bytes: int) -> tuple[str, str]:
    """Return (safe_name, content_type) or raise ValidationError."""
    safe_name = sanitize_filename(filename)
    extension = os.path.splitext(safe_name)[1].lower()

    if extension not in Config.ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(Config.ALLOWED_EXTENSIONS))
        raise ValidationError(f"Unsupported file type '{extension or 'none'}'. Allowed: {allowed}", 415)
    if size_bytes <= 0:
        raise ValidationError("File is empty (0 bytes).", 400)
    if size_bytes > Config.MAX_CONTENT_LENGTH:
        raise ValidationError(
            f"File is too large ({size_bytes} bytes). Max is {Config.MAX_CONTENT_LENGTH} bytes.",
            413,
        )
    return safe_name, ALLOWED_CONTENT_TYPES.get(extension, "application/octet-stream")