"""Upload endpoint tests: the official contract and the UI alias."""

import io

from app.config import Config


def test_official_upload_returns_200_and_link(client, sample_file, clean_storage):
    response = client.post(
        "/upload",
        data={"file": sample_file("quarterly.txt", b"real bytes")},
        content_type="multipart/form-data",
    )
    payload = response.get_json()
    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["url"]
    assert payload["document"]["object_key"].startswith("documents/")
    assert payload["document"]["size_bytes"] == len(b"real bytes")


def test_official_upload_reports_missing_file(client):
    response = client.post("/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert response.get_json()["code"] == "missing_file"


def test_official_upload_rejects_empty_file(client, clean_storage):
    response = client.post(
        "/upload",
        data={"file": (io.BytesIO(b""), "empty.txt")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == "empty_file"


def test_official_upload_rejects_bad_extension_with_400(client):
    response = client.post(
        "/upload",
        data={"file": (io.BytesIO(b"MZ"), "payload.exe")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert response.get_json()["code"] == "unsupported_file_type"


def test_ui_upload_returns_201(client, sample_file, clean_storage):
    response = client.post(
        "/api/upload",
        data={"file": sample_file("ui.txt", b"ui path")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    assert response.get_json()["document"]["filename"] == "ui.txt"


def test_ui_upload_returns_413_when_too_large(app, client, monkeypatch, clean_storage):
    monkeypatch.setattr(Config, "MAX_CONTENT_LENGTH", 64)
    monkeypatch.setattr(Config, "MAX_UPLOAD_MB", 1)
    # Flask reads MAX_CONTENT_LENGTH from app.config per request, so patch the
    # running application too rather than only the class attribute.
    app.config["MAX_CONTENT_LENGTH"] = 64
    response = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"x" * 2048), "big.txt")},
        content_type="multipart/form-data",
    )
    # The body is rejected before the view runs, then mapped to 413.
    assert response.status_code == 413
    assert response.get_json()["code"] == "file_too_large"


def test_ui_upload_returns_415_for_unsupported_type(client):
    response = client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"x"), "script.sh")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 415


def test_path_traversal_filename_is_contained(client, clean_storage):
    response = client.post(
        "/upload",
        data={"file": (io.BytesIO(b"payload"), "../../../../etc/passwd.txt")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    document = response.get_json()["document"]
    assert document["filename"] == "passwd.txt"
    assert ".." not in document["object_key"]


def test_upload_metadata_is_persisted(client, sample_file, uploaded):
    detail = client.get(f"/api/documents/{uploaded['id']}").get_json()["document"]
    assert detail["category"] == "Reports"
    assert detail["uploaded_by_node"] == "1"
    assert detail["storage"] == "local"
    assert detail["id"] == uploaded["id"]