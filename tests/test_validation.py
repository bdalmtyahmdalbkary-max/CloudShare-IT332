"""Validation unit tests: filenames, extensions, size and document ids."""

import pytest

from app.config import Config
from app.utils.validators import (
    ValidationError,
    display_size,
    matches_declared_type,
    sanitize_filename,
    validate_document_id,
    validate_upload,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system.ini", "system.ini"),
        ("  spaced name.txt  ", "spaced name.txt"),
        ("تقرير-الربع-الرابع.pdf", "تقرير-الربع-الرابع.pdf"),
        ("weird<>|name?.txt", "weird___name_.txt"),
    ],
)
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_sanitize_rejects_empty_and_dot_only():
    with pytest.raises(ValidationError):
        sanitize_filename("")
    with pytest.raises(ValidationError):
        sanitize_filename("...")


def test_sanitize_truncates_long_names():
    name = sanitize_filename("a" * 400 + ".pdf")
    assert len(name) <= 120
    assert name.endswith(".pdf")


def test_validate_upload_accepts_allowed_extension():
    safe, content_type, extension = validate_upload("summary.csv", 120)
    assert safe == "summary.csv"
    assert content_type == "text/csv"
    assert extension == ".csv"


def test_validate_upload_rejects_missing_filename():
    with pytest.raises(ValidationError) as exc:
        validate_upload("", 10)
    assert exc.value.code == "missing_file"
    assert exc.value.status_code == 400


def test_validate_upload_rejects_empty_file():
    with pytest.raises(ValidationError) as exc:
        validate_upload("empty.txt", 0)
    assert exc.value.code == "empty_file"


def test_validate_upload_rejects_unsupported_extension():
    with pytest.raises(ValidationError) as exc:
        validate_upload("payload.exe", 10)
    assert exc.value.code == "unsupported_file_type"
    assert exc.value.status_code == 415


def test_validate_upload_rejects_missing_extension():
    with pytest.raises(ValidationError) as exc:
        validate_upload("README", 10)
    assert exc.value.code == "missing_extension"


def test_validate_upload_enforces_size_limit():
    limit = Config.MAX_UPLOAD_MB * 1024 * 1024
    with pytest.raises(ValidationError) as exc:
        validate_upload("big.pdf", limit + 1)
    assert exc.value.code == "file_too_large"
    assert exc.value.status_code == 413


def test_mime_matching_allows_generic_and_canonical():
    assert matches_declared_type("a.pdf", "application/pdf")
    assert matches_declared_type("a.pdf", "application/octet-stream")
    assert matches_declared_type("a.pdf", "")
    assert not matches_declared_type("a.pdf", "text/html")


@pytest.mark.parametrize(
    "doc_id, valid",
    [
        ("doc_ab12cd34ef56", True),
        ("doc_short", False),
        ("../../etc/passwd", False),
        ("", False),
        ("doc_AB12CD34EF56", False),
    ],
)
def test_document_id_validation(doc_id, valid):
    if valid:
        assert validate_document_id(doc_id) == doc_id
    else:
        with pytest.raises(ValidationError):
            validate_document_id(doc_id)


def test_display_size_units():
    assert display_size(512) == "512 B"
    assert display_size(1024) == "1.0 KB"
    assert display_size(5 * 1024 * 1024) == "5.0 MB"