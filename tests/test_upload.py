"""Upload endpoint: success, validation, verification and status codes.

The valid files here carry real signatures. That matters: a renamed ``.exe`` must
be rejected, so a test that uploads arbitrary text as ``report.pdf`` would now be
asserting the bug, not the behaviour.
"""

import io

import pytest

from tests.conftest import JPG_BYTES, PDF_BYTES, PNG_BYTES


def _payload(name: str, content: bytes = b"hello cloudshare"):
    return {"file": (io.BytesIO(content), name)}


def _post(client, name, content):
    return client.post("/upload", data=_payload(name, content), content_type="multipart/form-data")


def test_valid_upload_returns_200_and_verifies(client, s3_stub):
    response = _post(client, "report.pdf", PDF_BYTES)
    assert response.status_code == 200

    body = response.get_json()
    assert body["verified_in_s3"] is True
    assert body["object_key"].startswith("uploads/")
    assert body["object_key"].endswith(".pdf")
    assert body["size_bytes"] == len(PDF_BYTES)
    assert body["content_type"] == "application/pdf"
    assert s3_stub.upload.called and s3_stub.verify.called


@pytest.mark.parametrize(
    "name,content,expected_type",
    [
        ("report.pdf", PDF_BYTES, "application/pdf"),
        ("REPORT.PDF", PDF_BYTES, "application/pdf"),
        ("photo.png", PNG_BYTES, "image/png"),
        ("photo.jpg", JPG_BYTES, "image/jpeg"),
        ("photo.jpeg", JPG_BYTES, "image/jpeg"),
    ],
)
def test_all_required_types_are_accepted(client, name, content, expected_type):
    response = _post(client, name, content)
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["content_type"] == expected_type
    assert body["object_key"].lower().endswith(name.split(".")[-1].lower() and "." + name.split(".")[-1].lower())


def test_arabic_pdf_filename_keeps_its_extension(client):
    """The reported bug: `ملف.pdf` lost its extension during sanitisation.

    The stem is transliterated away, so a legal placeholder is used — but the
    extension and therefore the accepted type must survive.
    """
    response = _post(client, "تقرير المشروع.pdf", PDF_BYTES)
    assert response.status_code == 200, response.get_json()

    body = response.get_json()
    assert body["object_key"].endswith(".pdf")
    assert body["content_type"] == "application/pdf"
    assert body["original_name"].endswith(".pdf")
    assert body["display_name"] == "تقرير المشروع.pdf"


def test_arabic_image_filename_keeps_its_extension(client):
    response = _post(client, "صورة.png", PNG_BYTES)
    assert response.status_code == 200
    assert response.get_json()["content_type"] == "image/png"


def test_renamed_non_pdf_is_rejected_as_content_mismatch(client):
    """An executable renamed to .pdf must never reach S3."""
    response = _post(client, "invoice.pdf", b"MZ\x90\x00not-a-pdf-at-all")
    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == "content_mismatch"


def test_corrupted_pdf_without_eof_is_rejected(client):
    truncated = PDF_BYTES[: len(PDF_BYTES) // 2]
    response = _post(client, "broken.pdf", truncated)
    assert response.status_code == 400
    assert response.get_json()["code"] == "corrupted_file"


def test_missing_file_field_is_400(client):
    response = client.post("/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert response.get_json()["error"] == "missing_file"


def test_unsupported_extension_is_400(client):
    response = _post(client, "malware.exe", b"MZ")
    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == "unsupported_type"
    assert "Unsupported file type" in body["detail"]


def test_empty_file_is_400(client):
    response = _post(client, "empty.txt", b"")
    assert response.status_code == 400
    assert response.get_json()["code"] == "empty_file"


def test_path_traversal_name_is_sanitized(client):
    response = _post(client, "../../etc/passwd.txt", b"root:x:0:0")
    assert response.status_code == 200
    assert "/" not in response.get_json()["original_name"]
    assert ".." not in response.get_json()["original_name"]


def test_storage_failure_is_503(client, s3_stub):
    from app.services.s3_service import StorageUnavailable

    s3_stub.upload.side_effect = StorageUnavailable("S3 down")
    response = _post(client, "doc.txt", b"hello")
    assert response.status_code == 503


def test_storage_failure_reports_a_reason_without_internals(client, s3_stub):
    from app.services.s3_service import REASON_ACCESS_DENIED, StorageUnavailable

    s3_stub.upload.side_effect = StorageUnavailable(REASON_ACCESS_DENIED, "AccessDenied: arn:aws:iam::1:role/x")
    response = _post(client, "doc.txt", b"hello")

    body = response.get_json()
    assert response.status_code == 503
    assert body["reason"] == REASON_ACCESS_DENIED
    assert "arn:aws" not in response.get_data(as_text=True)
    assert "AccessDenied" not in response.get_data(as_text=True)


def test_presign_failure_still_reports_a_successful_upload(client, s3_stub):
    """The object is stored and verified, so a missing link must not mean 503."""
    from app.services.s3_service import StorageUnavailable

    s3_stub.presigned_url.side_effect = StorageUnavailable("connectivity", "presign timed out")
    response = _post(client, "doc.txt", b"hello")

    body = response.get_json()
    assert response.status_code == 200
    assert body["verified_in_s3"] is True
    assert body["download_url"] is None
    assert body["download_url_available"] is False
    assert "warning" in body
    assert s3_stub.verify.called


def test_download_url_is_present_on_the_happy_path(client, s3_stub):
    response = _post(client, "doc.txt", b"hello")
    body = response.get_json()
    assert body["download_url_available"] is True
    assert body["download_url"].startswith("https://")


def test_verification_mismatch_is_500(client, s3_stub):
    s3_stub.verify.side_effect = None
    s3_stub.verify.return_value = {"exists": True, "size": 1, "etag": "x", "encryption": "AES256"}
    response = _post(client, "doc.txt", b"hello")
    assert response.status_code == 500
    assert response.get_json()["error"] == "verification_failed"


def test_response_identifies_serving_node(client):
    response = _post(client, "doc.txt", b"hello")
    assert response.headers["X-Served-By"] == "node1"


def test_oversize_body_is_reported_as_400_with_a_code(make_app):
    """The transport guard must report on the same graded 400 contract.

    A body above MAX_CONTENT_LENGTH is rejected by Werkzeug with 413 before the
    view runs; the app maps that onto 400 + `code: too_large`.
    """
    app = make_app(MAX_CONTENT_LENGTH=1024)
    with app.test_client() as client:
        response = client.post(
            "/upload",
            data={"file": (io.BytesIO(b"x" * 4096), "big.txt")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == "too_large"
    assert body["error"] == "validation_failed"


def test_missing_file_field_has_no_validation_code(client):
    response = client.post("/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert "code" not in response.get_json()


def test_rejected_uploads_are_counted(client):
    from app.services import upload_metrics

    _post(client, "malware.exe", b"MZ")
    _post(client, "invoice.pdf", b"not a pdf")

    snapshot = upload_metrics.snapshot()
    assert snapshot["failures"] == 2
    assert snapshot["successes"] == 0
    assert snapshot["failures_by_code"]["unsupported_type"] == 1
    assert snapshot["failures_by_code"]["content_mismatch"] == 1


def test_successful_upload_is_counted_with_its_size(client):
    from app.services import upload_metrics

    _post(client, "report.pdf", PDF_BYTES)

    snapshot = upload_metrics.snapshot()
    assert snapshot["successes"] == 1
    assert snapshot["bytes_stored"] == len(PDF_BYTES)
    assert snapshot["last_success_at"] is not None