"""Validator unit tests: the pure rules behind the 400/413/415 responses."""

import pytest

from app.config import Config
from app.utils.validators import ValidationError, sanitize_filename, validate_upload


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


def test_empty_filename_rejected():
    with pytest.raises(ValidationError) as exc:
        sanitize_filename("   ")
    assert exc.value.status_code == 400


def test_unsupported_extension():
    with pytest.raises(ValidationError) as exc:
        validate_upload("archive.rar", 10)
    assert exc.value.status_code == 415


def test_zero_byte_rejected():
    with pytest.raises(ValidationError) as exc:
        validate_upload("note.txt", 0)
    assert exc.value.status_code == 400


def test_oversize_rejected():
    with pytest.raises(ValidationError) as exc:
        validate_upload("big.zip", Config.MAX_CONTENT_LENGTH + 1)
    assert exc.value.status_code == 413


def test_content_type_mapping():
    _, content_type = validate_upload("photo.png", 128)
    assert content_type == "image/png"