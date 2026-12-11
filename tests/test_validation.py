"""Validator unit tests: the pure rules behind the graded 400 responses."""

import pytest

from app.config import Config
from app.utils.validators import (
    CODE_CONTENT_MISMATCH,
    CODE_CORRUPTED,
    CODE_EMPTY_FILE,
    CODE_INVALID_NAME,
    CODE_TOO_LARGE,
    CODE_UNSUPPORTED_TYPE,
    ValidationError,
    display_name,
    sanitize_filename,
    sniff_family,
    validate_upload,
)
from tests.conftest import JPG_BYTES, PDF_BYTES, PNG_BYTES


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd.txt", "passwd.txt"),
        ("my file (1).png", "my_file_1.png"),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


@pytest.mark.parametrize("raw", ["ملف.pdf", "تقرير المشروع.pdf", "صورة.png", "مستند.docx"])
def test_non_ascii_name_keeps_its_extension(raw):
    """Regression for the reported bug: `ملف.pdf` used to sanitise to `pdf`.

    ``secure_filename`` strips every non-ASCII character, which swallowed the
    extension too. The stem is now sanitised separately from the extension.
    """
    safe = sanitize_filename(raw)
    extension = "." + raw.rsplit(".", 1)[1].lower()
    assert safe.endswith(extension), safe
    assert safe != extension.lstrip(".")


@pytest.mark.parametrize(
    "raw,expected",
    [("REPORT.PDF", "REPORT.pdf"), ("Scan 2024.PDF", "Scan_2024.pdf"), ("photo.JPEG", "photo.jpeg")],
)
def test_extension_case_is_normalised_not_dropped(raw, expected):
    assert sanitize_filename(raw) == expected


def test_empty_filename_rejected_as_400():
    with pytest.raises(ValidationError) as exc:
        sanitize_filename("   ")
    assert exc.value.status_code == 400
    assert exc.value.code == CODE_INVALID_NAME


def test_unsupported_extension_is_400_with_a_code():
    with pytest.raises(ValidationError) as exc:
        validate_upload("archive.rar", 10)
    assert exc.value.status_code == 400
    assert exc.value.code == CODE_UNSUPPORTED_TYPE


def test_zero_byte_is_400_with_a_code():
    with pytest.raises(ValidationError) as exc:
        validate_upload("note.txt", 0)
    assert exc.value.status_code == 400
    assert exc.value.code == CODE_EMPTY_FILE


def test_oversize_is_400_with_a_code():
    with pytest.raises(ValidationError) as exc:
        validate_upload("big.zip", Config.MAX_CONTENT_LENGTH + 1)
    assert exc.value.status_code == 400
    assert exc.value.code == CODE_TOO_LARGE


def test_content_type_mapping():
    _, content_type = validate_upload("photo.png", 128)
    assert content_type == "image/png"


@pytest.mark.parametrize(
    "name,payload,expected",
    [
        ("doc.pdf", PDF_BYTES, "application/pdf"),
        ("doc.PDF", PDF_BYTES, "application/pdf"),
        ("pic.png", PNG_BYTES, "image/png"),
        ("pic.jpg", JPG_BYTES, "image/jpeg"),
        ("pic.jpeg", JPG_BYTES, "image/jpeg"),
    ],
)
def test_real_signatures_are_accepted(name, payload, expected):
    safe_name, content_type = validate_upload(name, len(payload), head=payload, tail=payload)
    assert content_type == expected
    assert safe_name.lower().endswith("." + name.rsplit(".", 1)[1].lower())


def test_renamed_executable_is_detected_by_signature():
    payload = b"MZ\x90\x00\x03\x00\x00\x00executable"
    with pytest.raises(ValidationError) as exc:
        validate_upload("invoice.pdf", len(payload), head=payload, tail=payload)
    assert exc.value.code == CODE_CONTENT_MISMATCH


def test_truncated_pdf_is_rejected():
    truncated = PDF_BYTES[: len(PDF_BYTES) // 2]
    with pytest.raises(ValidationError) as exc:
        validate_upload("broken.pdf", len(truncated), head=truncated, tail=truncated)
    assert exc.value.code == CODE_CORRUPTED


def test_binary_masquerading_as_text_is_rejected():
    payload = b"\x00\x01\x02binary"
    with pytest.raises(ValidationError) as exc:
        validate_upload("notes.txt", len(payload), head=payload, tail=payload)
    assert exc.value.code == CODE_CONTENT_MISMATCH


def test_sniff_family_classifies_known_formats():
    assert sniff_family(PDF_BYTES) == "pdf"
    assert sniff_family(PNG_BYTES) == "png"
    assert sniff_family(JPG_BYTES) == "jpeg"
    assert sniff_family(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert sniff_family(b"PK\x03\x04rest") == "zip"
    assert sniff_family(b"plain text") is None


def test_display_name_preserves_original_characters():
    assert display_name("تقرير المشروع.pdf") == "تقرير المشروع.pdf"
    assert display_name("/tmp/../../etc/passwd") == "passwd"


def test_empty_browser_mime_type_does_not_matter():
    """The validator never reads a supplied MIME type, so an empty one is fine.

    Some browsers report ``""`` for a PDF dragged from the file system. The
    decision is made from the extension plus the bytes, so this must pass.
    """
    safe_name, content_type = validate_upload("scan.pdf", len(PDF_BYTES), head=PDF_BYTES, tail=PDF_BYTES)
    assert safe_name == "scan.pdf"
    assert content_type == "application/pdf"