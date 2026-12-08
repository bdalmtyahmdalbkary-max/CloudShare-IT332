"""Internal endpoint security and cross-node visibility tests."""

from app.config import Config

TOKEN = Config.INTERNAL_TOKEN


def test_internal_heartbeat_requires_token(client):
    response = client.post(
        "/internal/heartbeat", json={"term": 1, "leader_id": "2", "priority": 20}
    )
    assert response.status_code == 401
    assert response.get_json()["error"] == "unauthorized"


def test_internal_heartbeat_rejects_wrong_token(client):
    response = client.post(
        "/internal/heartbeat",
        json={"term": 1, "leader_id": "2", "priority": 20},
        headers={"X-Internal-Token": "wrong-token"},
    )
    assert response.status_code == 401


def test_internal_heartbeat_accepts_valid_token(client, cluster_two_nodes):
    response = client.post(
        "/internal/heartbeat",
        json={"term": 2, "leader_id": "2", "priority": 20},
        headers={"X-Internal-Token": TOKEN},
    )
    assert response.status_code == 200
    assert response.get_json()["accepted"] is True


def test_internal_election_requires_token(client):
    assert (
        client.post(
            "/internal/election", json={"term": 1, "candidate": "1", "priority": 10}
        ).status_code
        == 401
    )


def test_internal_coordinator_requires_token(client):
    assert (
        client.post(
            "/internal/coordinator", json={"term": 1, "leader_id": "2", "priority": 20}
        ).status_code
        == 401
    )


def test_internal_payload_validation(client):
    response = client.post(
        "/internal/heartbeat",
        json={"term": "not-a-number", "leader_id": "2", "priority": 20},
        headers={"X-Internal-Token": TOKEN},
    )
    assert response.status_code == 400


def test_admin_seed_requires_operator_token(client):
    assert client.post("/api/admin/seed").status_code == 401


def test_admin_seed_creates_real_documents(client, clean_storage):
    response = client.post(
        "/api/admin/seed", headers={"X-Admin-Token": Config.ADMIN_TOKEN}
    )
    payload = response.get_json()
    assert payload["created"] == 3
    listing = client.get("/api/documents").get_json()
    assert listing["count"] == 3
    # Each seeded document is a genuine object with a working verification call.
    first = listing["documents"][0]["id"]
    assert client.get(f"/api/documents/{first}/verify").get_json()["size_matches"] is True


def test_admin_seed_is_idempotent(client, clean_storage):
    client.post("/api/admin/seed", headers={"X-Admin-Token": Config.ADMIN_TOKEN})
    second = client.post(
        "/api/admin/seed", headers={"X-Admin-Token": Config.ADMIN_TOKEN}
    ).get_json()
    assert second["created"] == 0


def test_security_headers_present(client):
    response = client.get("/")
    assert response.headers["X-Served-By"] == "1"
    assert response.headers["X-Node-Priority"] == "10"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_document_uploaded_by_one_node_is_visible_to_another(client, sample_file, clean_storage):
    """The second container reads the same bucket, so it must see the document.

    Both test clients share one storage backend, which is exactly the property
    the two real containers get from S3.
    """
    first = client.post(
        "/upload",
        data={"file": sample_file("shared.txt", b"shared bytes")},
        content_type="multipart/form-data",
    ).get_json()["document"]

    from app import create_app

    second_app = create_app()
    second_app.config.update(TESTING=True, NODE_ID="2", NODE_PRIORITY=20)
    second = second_app.test_client()

    listing = second.get("/api/documents").get_json()
    assert any(doc["id"] == first["id"] for doc in listing["documents"])
    detail = second.get(f"/api/documents/{first['id']}")
    assert detail.status_code == 200
    assert detail.get_json()["document"]["uploaded_by_node"] == "1"
    assert second.get(f"/api/documents/{first['id']}/content").data == b"shared bytes"


def test_cluster_status_endpoint_shape(client, cluster_two_nodes):
    payload = client.get("/api/cluster/status").get_json()
    assert payload["node_id"] == "1"
    assert payload["total_members"] == 2
    assert payload["split_brain_note"]


def test_monitoring_endpoint_includes_all_panels(client):
    payload = client.get("/api/monitoring").get_json()
    for key in ("cluster", "storage", "summary", "messages", "heartbeat", "counters"):
        assert key in payload
    assert payload["heartbeat"]["interval_seconds"] == Config.HEARTBEAT_INTERVAL