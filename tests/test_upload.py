"""Upload endpoint: success, validation, verification and status codes."""

import io

import pytest


def _payload(name: str, content: bytes = b"hello cloudshare"):
    return {"file": (io.BytesIO(content), name)}


def test_valid_upload_returns_201_and_verifies(client, s3_stub):
    response = client.post("/upload", data=_payload("report.pdf"), content_type="multipart/form-data")
    assert response.status_code == 201

    body = response.get_json()
    assert body["verified_in_s3"] is True
    assert body["object_key"].startswith("uploads/")
    assert body["size_bytes"] == len(b"hello cloudshare")
    assert s3_stub.upload.called and s3_stub.verify.called


def test_missing_file_field_is_400(client):
    response = client.post("/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert response.get_json()["error"] == "missing_file"


def test_unsupported_extension_is_415(client):
    response = client.post("/upload", data=_payload("malware.exe"), content_type="multipart/form-data")
    assert response.status_code == 415
    assert "Unsupported file type" in response.get_json()["detail"]


def test_empty_file_is_400(client):
    response = client.post("/upload", data=_payload("empty.txt", b""), content_type="multipart/form-data")
    assert response.status_code == 400


def test_path_traversal_name_is_sanitized(client):
    response = client.post(
        "/upload", data=_payload("../../etc/passwd.txt"), content_type="multipart/form-data"
    )
    assert response.status_code == 201
    assert "/" not in response.get_json()["original_name"]
    assert ".." not in response.get_json()["original_name"]


def test_storage_failure_is_503(client, s3_stub):
    from app.services.s3_service import StorageUnavailable

    s3_stub.upload.side_effect = StorageUnavailable("S3 down")
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    assert response.status_code == 503


def test_verification_mismatch_is_500(client, s3_stub):
    s3_stub.verify.side_effect = None
    s3_stub.verify.return_value = {"exists": True, "size": 1, "etag": "x", "encryption": "AES256"}
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    assert response.status_code == 500
    assert response.get_json()["error"] == "verification_failed"


def test_response_identifies_serving_node(client):
    response = client.post("/upload", data=_payload("doc.txt"), content_type="multipart/form-data")
    assert response.headers["X-Served-By"] == "node1"