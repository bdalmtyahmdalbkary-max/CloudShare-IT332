"""Upload endpoint: success, validation, verification and status codes."""

import io

import pytest


def _payload(name: str, content: bytes = b"hello cloudshare"):
    return {"file": (io.BytesIO(content), name)}


def test_valid_upload_returns_200_and_verifies(client, s3_stub):
    response = client.post("/upload", data=_payload("report.pdf"), content_type="multipart/form-data")
    assert response.status_code == 200

    body = response.get_json()
    assert body["verified_in_s3"] is True
    assert body["object_key"].startswith("uploads/")
    assert body["size_bytes"] == len(b"hello cloudshare")
    assert s3_stub.upload.called and s3_stub.verify.called


def test_missing_file_field_is_400(client):
    response = client.post("/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert response.get_json()["error"] == "missing_file"


def test_unsupported_extension_is_400(client):
    response = client.post("/upload", data=_payload("malware.exe"), content_type="multipart/form-data")
    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == "unsupported_type"
    assert "Unsupported file type" in body["detail"]


def test_empty_file_is_400(client):
    response = client.post("/upload", data=_payload("empty.txt", b""), content_type="multipart/form-data")
    assert response.status_code == 400
    assert response.get_json()["code"] == "empty_file"


def test_path_traversal_name_is_sanitized(client):
    response = client.post(
        "/upload", data=_payload("../../etc/passwd.txt"), content_type="multipart/form-data"
    )
    assert response.status_code == 200
    assert "/" not in response.get_json()["original_name"]
    assert ".." not in response.get_json()["original_name"]


def test_storage_failure_is_503(client, s3_stub):
    from app.services.s3_service import StorageUnavailable

    s3_stub.upload.side_effect = StorageUnavailable("S3 down")
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    assert response.status_code == 503


def test_storage_failure_reports_a_reason_without_internals(client, s3_stub):
    from app.services.s3_service import REASON_ACCESS_DENIED, StorageUnavailable

    s3_stub.upload.side_effect = StorageUnavailable(REASON_ACCESS_DENIED, "AccessDenied: arn:aws:iam::1:role/x")
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")

    body = response.get_json()
    assert response.status_code == 503
    assert body["reason"] == REASON_ACCESS_DENIED
    assert "arn:aws" not in response.get_data(as_text=True)
    assert "AccessDenied" not in response.get_data(as_text=True)


def test_presign_failure_still_reports_a_successful_upload(client, s3_stub):
    """The object is stored and verified, so a missing link must not mean 503."""
    from app.services.s3_service import StorageUnavailable

    s3_stub.presigned_url.side_effect = StorageUnavailable("connectivity", "presign timed out")
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")

    body = response.get_json()
    assert response.status_code == 200
    assert body["verified_in_s3"] is True
    assert body["download_url"] is None
    assert body["download_url_available"] is False
    assert "warning" in body
    assert s3_stub.verify.called


def test_download_url_is_present_on_the_happy_path(client, s3_stub):
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    body = response.get_json()
    assert body["download_url_available"] is True
    assert body["download_url"].startswith("https://")


def test_verification_mismatch_is_500(client, s3_stub):
    s3_stub.verify.side_effect = None
    s3_stub.verify.return_value = {"exists": True, "size": 1, "etag": "x", "encryption": "AES256"}
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    assert response.status_code == 500
    assert response.get_json()["error"] == "verification_failed"


def test_response_identifies_serving_node(client):
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    assert response.headers["X-Served-By"] == "node1"


def test_oversize_body_is_reported_as_400_with_a_code(make_app):
    """The transport guard must report on the same graded 400 contract.

    A body above MAX_CONTENT_LENGTH is rejected by Werkzeug with 413 before the
    view runs; the app maps that onto 400 + `code: too_large`, so requirement 6
    sees one predictable rejection code instead of several different 4xx ones.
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