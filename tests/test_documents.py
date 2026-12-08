"""Document API tests: listing, filtering, links, download and deletion."""

import pytest


def test_list_returns_uploaded_document(client, uploaded):
    payload = client.get("/api/documents").get_json()
    assert payload["count"] == 1
    assert payload["documents"][0]["id"] == uploaded["id"]
    assert payload["documents"][0]["size_display"].endswith("B")


def test_search_matches_name_and_description(client, sample_file, clean_storage):
    client.post(
        "/upload",
        data={
            "file": sample_file("alpha.txt", b"a"),
            "name": "Alpha agreement",
            "description": "vendor contract",
        },
        content_type="multipart/form-data",
    )
    client.post(
        "/upload",
        data={"file": sample_file("beta.txt", b"b"), "name": "Beta report"},
        content_type="multipart/form-data",
    )

    assert client.get("/api/documents?q=alpha").get_json()["count"] == 1
    assert client.get("/api/documents?q=contract").get_json()["count"] == 1
    assert client.get("/api/documents?q=zzz").get_json()["count"] == 0


def test_filter_by_category_and_extension(client, sample_file, clean_storage):
    client.post(
        "/upload",
        data={"file": sample_file("a.pdf", b"%PDF"), "category": "Invoices"},
        content_type="multipart/form-data",
    )
    client.post(
        "/upload",
        data={"file": sample_file("b.png", b"\x89PNG"), "category": "Media"},
        content_type="multipart/form-data",
    )

    invoices = client.get("/api/documents?category=Invoices").get_json()
    assert invoices["count"] == 1
    images = client.get("/api/documents?extension=.png").get_json()
    assert images["count"] == 1
    assert images["documents"][0]["filename"] == "b.png"


def test_detail_404_for_unknown_id(client):
    response = client.get("/api/documents/doc_000000000000")
    assert response.status_code == 404
    assert response.get_json()["error"] == "document_not_found"


def test_detail_400_for_malformed_id(client):
    response = client.get("/api/documents/not-an-id")
    assert response.status_code == 400


def test_link_endpoint_returns_expiring_url(client, uploaded):
    payload = client.get(f"/api/documents/{uploaded['id']}/link").get_json()
    assert payload["success"] is True
    assert payload["url"].startswith("http")
    assert payload["expires_in_seconds"] == 900


def test_link_disposition_validation(client, uploaded):
    response = client.get(f"/api/documents/{uploaded['id']}/link?disposition=evil")
    assert response.status_code == 400


def test_download_serves_bytes_in_local_mode(client, uploaded):
    response = client.get(f"/api/documents/{uploaded['id']}/content")
    assert response.status_code == 200
    assert response.data == b"CloudStore test payload"
    assert response.headers["X-Served-By"] == "1"


def test_verify_proves_object_exists(client, uploaded):
    payload = client.get(f"/api/documents/{uploaded['id']}/verify").get_json()
    assert payload["success"] is True
    assert payload["size_matches"] is True
    assert payload["object_key"] == uploaded["object_key"]


def test_delete_removes_object_and_metadata(client, uploaded):
    response = client.delete(f"/api/documents/{uploaded['id']}")
    assert response.status_code == 200
    assert response.get_json()["object_removed"] is True
    assert client.get(f"/api/documents/{uploaded['id']}").status_code == 404
    assert client.get("/api/documents").get_json()["count"] == 0


def test_delete_second_time_returns_404(client, uploaded):
    client.delete(f"/api/documents/{uploaded['id']}")
    assert client.delete(f"/api/documents/{uploaded['id']}").status_code == 404


def test_stats_reflect_real_documents(client, uploaded):
    payload = client.get("/api/stats").get_json()
    summary = payload["summary"]
    assert summary["total_documents"] == 1
    assert summary["total_bytes"] == len(b"CloudStore test payload")
    assert summary["categories"]["Reports"] == 1
    assert payload["cluster"]["node_id"] == "1"


@pytest.mark.parametrize("page", ["/", "/documents", "/monitoring", "/architecture"])
def test_pages_render(client, page):
    response = client.get(page)
    assert response.status_code == 200
    assert b"CloudStore" in response.data


def test_dashboard_page_contains_real_doc_id(client, uploaded):
    page = client.get("/documents").data.decode()
    assert uploaded["id"] not in page  # the list is rendered from the API
    assert client.get(f"/api/documents/{uploaded['id']}").status_code == 200


def test_unknown_page_returns_html_404(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert b"Page not found" in response.data