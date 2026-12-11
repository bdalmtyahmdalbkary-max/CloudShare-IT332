"""Validator unit tests: the pure rules behind the graded 400 responses."""

import pytest

from app.config import Config
from app.utils.validators import (
    CODE_EMPTY_FILE,
    CODE_INVALID_NAME,
    CODE_TOO_LARGE,
    CODE_UNSUPPORTED_TYPE,
    ValidationError,
    sanitize_filename,
    validate_upload,
)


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