"""Console routes: the page, the aggregated state, and the live bucket listing.

These tests exercise the *contract* the browser script depends on. The storage
side is stubbed, everything else (routing, aggregation, peer merging, registry)
is real.
"""

import io
from unittest.mock import MagicMock

import pytest

from tests.conftest import make_config


@pytest.fixture
def console_client(monkeypatch):
    """A single-node app whose storage calls are stubbed for the console."""
    from app import create_app
    from app.routes import console as console_module
    from app.services import upload_registry
    from app.services.s3_service import StorageUnavailable

    service = MagicMock()
    service.bucket = "cloudshare-bucket"
    service.prefix = "uploads/"
    service.endpoint_url = ""
    service.health.return_value = {
        "connected": True,
        "bucket": "cloudshare-bucket",
        "endpoint": "aws",
        "reason": None,
        "credential_source": "instance-role",
    }
    service.list_objects.return_value = [
        {
            "key": "uploads/20261210T101500Z-abc123-report.pdf",
            "size_bytes": 481223,
            "etag": "6f1f0c2a",
            "last_modified": "2026-12-10T10:15:00+00:00",
            "download_url": "https://example.invalid/presigned",
        }
    ]
    service.StorageUnavailable = StorageUnavailable

    monkeypatch.setattr(console_module, "S3Service", lambda: service)
    monkeypatch.setattr(console_module, "_storage_cache", {"at": 0.0, "value": None})
    upload_registry.clear()

    config = make_config(NODE_ID="node1", NODE_PRIORITY=10)
    application = create_app(config)
    application.config.update(TESTING=True)
    with application.test_client() as client:
        client.storage = service
        yield client


def test_console_page_renders_identity_and_bucket(console_client):
    response = console_client.get("/")
    assert response.status_code == 200

    body = response.get_data(as_text=True)
    assert 'dir="rtl"' in body
    assert "CloudShare" in body
    assert "node1" in body
    assert "cloudshare-bucket" in body
    assert "لوحة التحكم" in body
    # Every navigation target exists as a route; none are decorative labels.
    for path in ("/upload", "/files", "/cluster", "/monitor", "/docs", "/settings"):
        assert f'href="{path}"' in body, path


def test_every_navigation_page_renders(console_client):
    """The sidebar must not contain links to pages that do not exist."""
    for path, marker in [
        ("/upload", "اسحب الملف هنا"),
        ("/files", "محتويات المخزن"),
        ("/cluster", "القائد الحالي"),
        ("/monitor", "نقاط النهاية"),
        ("/docs", "خوارزمية Bully"),
        ("/settings", "هوية العقدة"),
    ]:
        response = console_client.get(path)
        assert response.status_code == 200, path
        assert marker in response.get_data(as_text=True), path


def test_console_page_escapes_untrusted_configuration(monkeypatch):
    """A hostile bucket value must never become executable markup."""
    from app import create_app
    from app.routes import console as console_module

    service = MagicMock()
    service.bucket = "valid-bucket-name"
    service.prefix = "uploads/"
    service.endpoint_url = ""
    service.health.return_value = {"connected": False, "bucket": service.bucket, "reason": "unknown"}

    monkeypatch.setattr(console_module, "S3Service", lambda: service)
    monkeypatch.setattr(console_module, "_storage_cache", {"at": 0.0, "value": None})

    # The bucket name is a deployment value printed into the page. It is not
    # trusted input, even though a well-behaved deployment never contains markup.
    application = create_app(make_config(S3_BUCKET="<script>alert(1)</script>"))
    application.config.update(TESTING=True)
    with application.test_client() as client:
        body = client.get("/").get_data(as_text=True)

    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


def test_api_state_exposes_cluster_storage_and_uploads(console_client):
    response = console_client.get("/api/state")
    assert response.status_code == 200

    body = response.get_json()
    assert body["config"]["node_id"] == "node1"
    assert body["cluster"]["local"]["node_id"] == "node1"
    assert body["cluster"]["single_node"] is True
    assert body["cluster"]["split_brain"] is False
    assert body["storage"]["connected"] is True
    assert "uploads" in body


def test_api_state_reports_an_unreachable_peer_as_dead(monkeypatch):
    """A peer that does not answer must appear as unreachable, not vanish."""
    from app import create_app
    from app.routes import console as console_module

    service = MagicMock()
    service.bucket = "cloudshare-bucket"
    service.prefix = "uploads/"
    service.endpoint_url = ""
    service.health.return_value = {"connected": True, "bucket": "cloudshare-bucket", "reason": None}
    monkeypatch.setattr(console_module, "S3Service", lambda: service)
    monkeypatch.setattr(console_module, "_storage_cache", {"at": 0.0, "value": None})
    monkeypatch.setattr(console_module, "_peer_snapshot", lambda peer: None)

    config = make_config(
        NODE_ID="node1",
        NODE_PRIORITY=10,
        PEERS=["node2"],
        PEER_PRIORITIES={"node2": 20},
    )
    application = create_app(config)
    application.config.update(TESTING=True)
    with application.test_client() as client:
        body = client.get("/api/state").get_json()

    peers = body["cluster"]["peers"]
    assert len(peers) == 1
    assert peers[0]["node_id"] == "node2"
    assert peers[0]["reachable"] is False
    assert peers[0]["role"] == "unreachable"
    assert body["cluster"]["nodes"][1]["priority"] == 20


def test_api_state_flags_split_brain(monkeypatch):
    """Two reachable nodes claiming different leaders is surfaced, not hidden."""
    from app import create_app
    from app.routes import console as console_module

    service = MagicMock()
    service.bucket = "cloudshare-bucket"
    service.prefix = "uploads/"
    service.endpoint_url = ""
    service.health.return_value = {"connected": True, "bucket": "cloudshare-bucket", "reason": None}
    monkeypatch.setattr(console_module, "S3Service", lambda: service)
    monkeypatch.setattr(console_module, "_storage_cache", {"at": 0.0, "value": None})
    monkeypatch.setattr(
        console_module,
        "_peer_snapshot",
        lambda peer: {
            "node_id": "node2",
            "priority": 20,
            "role": "leader",
            "leader_id": "node2",
            "term": 3,
            "election_state": "stable",
            "reachable": True,
            "peer_key": peer,
        },
    )

    config = make_config(
        NODE_ID="node1", NODE_PRIORITY=10, PEERS=["node2"], PEER_PRIORITIES={"node2": 20}
    )
    application = create_app(config)
    application.config.update(TESTING=True)

    # A genuine partition: this node also believes it coordinates term 3 while
    # the peer claims the same term for itself.
    from app.services.node_service import node_service

    node_service.set_role("leader", "node1", term=3, leader_priority=10)

    with application.test_client() as client:
        body = client.get("/api/state").get_json()

    assert body["cluster"]["split_brain"] is True


def test_api_objects_returns_a_live_listing(console_client):
    response = console_client.get("/api/objects")
    assert response.status_code == 200

    body = response.get_json()
    assert body["ok"] is True
    assert body["bucket"] == "cloudshare-bucket"
    assert body["count"] == 1
    assert body["total_bytes"] == 481223
    assert body["objects"][0]["key"].endswith("report.pdf")
    assert body["objects"][0]["download_url"].startswith("https://")


def test_api_dashboard_reports_real_inventory_and_metrics(console_client, s3_stub):
    """Every dashboard number must trace back to S3 or the process counters."""
    import io

    from tests.conftest import PDF_BYTES

    upload = console_client.post(
        "/upload",
        data={"file": (io.BytesIO(PDF_BYTES), "تقرير.pdf")},
        content_type="multipart/form-data",
    )
    assert upload.status_code == 200

    body = console_client.get("/api/dashboard").get_json()

    assert body["inventory"]["ok"] is True
    assert body["inventory"]["count"] == 1
    assert body["inventory"]["total_bytes"] == 481223
    # The bucket listing is the source: one PDF object is listed by the stub.
    assert body["by_type"]["pdf"] == 1
    assert body["metrics"]["successes"] == 1
    assert body["metrics"]["failures"] == 0
    assert body["cluster"]["local"]["node_id"] == "node1"


def test_api_objects_returns_503_when_storage_is_down(console_client):
    from app.services.s3_service import REASON_CONNECTIVITY, StorageUnavailable

    console_client.storage.list_objects.side_effect = StorageUnavailable(REASON_CONNECTIVITY, "unreachable")
    response = console_client.get("/api/objects")

    assert response.status_code == 503
    body = response.get_json()
    assert body["ok"] is False
    assert body["reason"] == REASON_CONNECTIVITY
    assert body["objects"] == []


def test_a_verified_upload_appears_in_the_console_registry(console_client, s3_stub):
    """The page can point at a fresh key without reading a terminal response."""
    response = console_client.post(
        "/upload",
        data={"file": (io.BytesIO(b"console payload"), "notes.md")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    key = response.get_json()["object_key"]

    state = console_client.get("/api/state").get_json()
    assert state["uploads"][0]["object_key"] == key
    assert state["uploads"][0]["node"] == "node1"
    assert state["uploads"][0]["size_bytes"] == len(b"console payload")


def test_registry_is_bounded(console_client):
    from app.services import upload_registry

    for index in range(40):
        upload_registry.record({"object_key": f"uploads/{index}.txt", "original_name": "x.txt"})

    assert len(upload_registry.recent(100)) == upload_registry.MAX_ENTRIES


def test_api_state_is_strict_json(console_client):
    """A browser calls JSON.parse on this body; `Infinity` would break the page.

    Python writes `float("inf")` as the bare token `Infinity`, which is not JSON.
    A node that has never received a heartbeat legitimately produces an infinite
    age, so the endpoint must convert it rather than emit an invalid document.
    """
    import json

    response = console_client.get("/api/state")
    raw = response.get_data(as_text=True)

    assert "Infinity" not in raw and "NaN" not in raw
    json.loads(raw)  # raises if the body is not strict JSON


def test_api_state_reports_unknown_heartbeat_age_as_null(monkeypatch):
    from app import create_app
    from app.routes import console as console_module
    from app.services.node_service import node_service

    service = MagicMock()
    service.bucket = "cloudshare-bucket"
    service.prefix = "uploads/"
    service.endpoint_url = ""
    service.health.return_value = {"connected": True, "bucket": "cloudshare-bucket", "reason": None}
    monkeypatch.setattr(console_module, "S3Service", lambda: service)
    monkeypatch.setattr(console_module, "_storage_cache", {"at": 0.0, "value": None})

    application = create_app(make_config())
    application.config.update(TESTING=True)
    with application.test_client() as client:
        # A fresh single node records no beat yet: the age is infinite.
        node_service.init_node("node1", 10, [], peer_priorities={})
        body = client.get("/api/state").get_json()

    assert body["cluster"]["local"]["heartbeat_age_seconds"] is None


def test_cluster_and_node_status_are_strict_json(client):
    """The same invalid-token risk exists on the raw cluster endpoints."""
    import json

    for path in ("/cluster/status", "/node/status", "/leader", "/healthz"):
        raw = client.get(path).get_data(as_text=True)
        assert "Infinity" not in raw, path
        json.loads(raw)


def test_json_safe_helper():
    from app.utils.json_safe import finite_or_none

    assert finite_or_none(float("inf")) is None
    assert finite_or_none(float("-inf")) is None
    assert finite_or_none(float("nan")) is None
    assert finite_or_none(None) is None
    assert finite_or_none("not a number") is None
    assert finite_or_none(1.23456, 2) == 1.23
    assert finite_or_none(0) == 0


def test_json_index_still_available(console_client):
    body = console_client.get("/api/info").get_json()
    assert body["service"] == "CloudShare"
    assert "POST /upload" in body["endpoints"]