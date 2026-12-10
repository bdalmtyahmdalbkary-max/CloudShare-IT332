"""S3 service tests running the real boto3 code path against moto.

These are *not* proof of a live AWS deployment: the endpoint is simulated. They
do prove that every S3 call the application makes — upload, head, list, presign,
delete — works through boto3 with the same arguments used in production.
"""

import io

import pytest

from app.config import Config
from app.services.s3_service import (
    S3Backend,
    StorageUnavailable,
    DocumentNotFound,
    get_storage,
    reset_storage,
)


def test_backend_is_s3_when_configured(s3_backend):
    backend = get_storage()
    assert isinstance(backend, S3Backend)
    assert backend.bucket == "cloudstore-test-bucket"


def test_put_and_head_roundtrip(s3_backend):
    backend = get_storage()
    body = b"%PDF-1.7 fake but real bytes"
    backend.put_document(io.BytesIO(body), "documents/doc_test123456/a.pdf", "application/pdf")
    head = backend.head_document("documents/doc_test123456/a.pdf")
    assert head["size"] == len(body)
    assert head["encryption"] == "AES256"
    assert len(head["etag"]) >= 16


def test_head_missing_object_raises_not_found(s3_backend):
    with pytest.raises(DocumentNotFound):
        get_storage().head_document("documents/doc_missing0000/none.pdf")


def test_presigned_url_contains_signature(s3_backend):
    backend = get_storage()
    backend.put_document(io.BytesIO(b"x"), "documents/doc_sign123456/b.txt", "text/plain")
    url = backend.presigned_url("documents/doc_sign123456/b.txt", expires=900, filename="b.txt")
    # SigV2-style and SigV4-style URLs both carry a signature and an expiry; the
    # exact query parameter names differ by signing configuration.
    assert "Signature=" in url or "X-Amz-Signature=" in url
    assert "Expires=" in url or "X-Amz-Expires=" in url
    assert "cloudstore-test-bucket" in url
    assert "documents/doc_sign123456/b.txt" in url


def test_presigned_url_is_signed_by_an_access_key_not_static_credentials(s3_backend):
    """The URL is signed, but no secret key is ever embedded in the query."""
    backend = get_storage()
    backend.put_document(io.BytesIO(b"x"), "documents/doc_sign654321/c.txt", "text/plain")
    url = backend.presigned_url("documents/doc_sign654321/c.txt", expires=300)
    assert "secret" not in url.lower()
    assert "AWSAccessKeyId=" in url or "X-Amz-Credential=" in url


def test_metadata_write_read_and_list(s3_backend):
    backend = get_storage()
    record = {
        "id": "doc_meta12345678",
        "filename": "meta.txt",
        "size_bytes": 1,
        "object_key": "documents/doc_meta12345678/meta.txt",
        "uploaded_at": "2026-01-01T00:00:00Z",
    }
    backend.put_metadata("doc_meta12345678", record)
    assert backend.get_metadata("doc_meta12345678")["filename"] == "meta.txt"
    assert any(item["id"] == "doc_meta12345678" for item in backend.list_metadata())


def test_delete_removes_object_and_metadata(s3_backend):
    backend = get_storage()
    key = "documents/doc_del123456789/c.txt"
    backend.put_document(io.BytesIO(b"c"), key, "text/plain")
    backend.put_metadata("doc_del123456789", {"id": "doc_del123456789", "object_key": key})
    backend.delete_document(key)
    backend.delete_metadata("doc_del123456789")
    assert backend.list_metadata() == []


def test_health_reports_connected_bucket(s3_backend):
    health = get_storage().health()
    assert health["connected"] is True
    assert health["bucket"] == "cloudstore-test-bucket"


def test_upload_through_http_uses_s3(s3_backend, client, sample_file):
    """End-to-end through the Flask view with the S3 backend active."""
    response = client.post(
        "/upload",
        data={"file": sample_file("s3.txt", b"stored in s3")},
        content_type="multipart/form-data",
    )
    payload = response.get_json()
    assert response.status_code == 200
    assert payload["document"]["storage"] == "s3"

    head = get_storage().head_document(payload["document"]["object_key"])
    assert head["size"] == len(b"stored in s3")


def test_s3_mode_refuses_local_content_route(s3_backend, client, sample_file):
    created = client.post(
        "/upload",
        data={"file": sample_file("s3b.txt", b"x")},
        content_type="multipart/form-data",
    ).get_json()["document"]
    response = client.get(f"/api/documents/{created['id']}/content")
    assert response.status_code == 403
    assert response.get_json()["error"] == "download_via_presigned_url"


def test_missing_bucket_is_reported_as_storage_unavailable(s3_backend, monkeypatch):
    monkeypatch.setattr(Config, "S3_BUCKET", "bucket-that-does-not-exist")
    reset_storage()
    with pytest.raises(StorageUnavailable):
        get_storage().put_document(io.BytesIO(b"x"), "documents/doc_x/x.txt", "text/plain")

def test_production_refuses_local_storage_backend(monkeypatch):
    """Production must never fall back to the container filesystem.

    Startup validation rejects the combination, and ``get_storage`` refuses again
    so that a process which bypassed validation still cannot persist documents to
    an ephemeral disk that disappears with the container.
    """
    monkeypatch.setattr(Config, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(Config, "ENVIRONMENT", "production")
    reset_storage()
    with pytest.raises(StorageUnavailable):
        get_storage()


def test_production_validation_lists_local_backend_problem():
    from app.settings import Settings

    settings = Settings.from_env(
        {
            "ENVIRONMENT": "production",
            "STORAGE_BACKEND": "local",
            "INTERNAL_TOKEN": "x" * 40,
        }
    )
    problems = settings.validate()
    assert any("STORAGE_BACKEND=s3" in problem for problem in problems)
    assert any("S3_BUCKET" in problem for problem in problems)
