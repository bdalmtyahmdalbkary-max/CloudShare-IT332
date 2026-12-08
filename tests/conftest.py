"""Shared pytest fixtures.

Environment variables are set *before* importing anything from ``app`` because
``app.config`` parses the environment once at import time. Tests therefore run
against the local storage mirror by default; the S3 tests switch the backend to
boto3 with moto for the duration of a single test.
"""

from __future__ import annotations

import io
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TEST_STORAGE = tempfile.mkdtemp(prefix="cloudstore-test-")
os.environ.update(
    {
        "ENVIRONMENT": "development",
        "NODE_ID": "1",
        "NODE_PRIORITY": "10",
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_ROOT": TEST_STORAGE,
        "INTERNAL_TOKEN": "test-internal-token-0123456789abcdef",
        "ADMIN_TOKEN": "test-admin-token-0123456789abcdef",
        "MAX_UPLOAD_MB": "2",
        "HEARTBEAT_INTERVAL_SECONDS": "1",
        "FAILURE_TIMEOUT_SECONDS": "6",
        "ELECTION_TIMEOUT_SECONDS": "8",
        "PEERS": "",
        "PEER_PRIORITIES": "",
    }
)

from app import create_app  # noqa: E402
from app.config import Config  # noqa: E402
from app.distributed.node import node_state  # noqa: E402
from app.services import s3_service  # noqa: E402


@pytest.fixture()
def app():
    from app.distributed.bully import reset_escalation_guard

    reset_escalation_guard()
    application = create_app()
    application.config.update(TESTING=True)
    node_state.init(node_id="1", priority=10, peers=[], peer_priorities={})
    s3_service.reset_storage()
    yield application
    reset_escalation_guard()
    s3_service.reset_storage()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def clean_storage():
    """Empty the local mirror between tests that assert on document counts."""
    for folder in ("documents", "meta"):
        path = os.path.join(TEST_STORAGE, folder)
        if not os.path.isdir(path):
            continue
        for entry in os.listdir(path):
            target = os.path.join(path, entry)
            if os.path.isdir(target):
                for inner in os.listdir(target):
                    os.remove(os.path.join(target, inner))
                os.rmdir(target)
            else:
                os.remove(target)
    s3_service.reset_storage()
    yield
    s3_service.reset_storage()


@pytest.fixture()
def sample_file():
    def _make(name="notes.txt", body=b"CloudStore test payload"):
        return (io.BytesIO(body), name)

    return _make


@pytest.fixture()
def uploaded(client, sample_file, clean_storage):
    """Create one real document through the official endpoint."""
    response = client.post(
        "/upload",
        data={"file": sample_file(), "category": "Reports"},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["document"]


@pytest.fixture()
def s3_backend(monkeypatch):
    """Switch to the real boto3 code path against a mocked S3 service.

    ``moto`` intercepts botocore at the HTTP layer, so upload_fileobj,
    head_object, list_objects_v2 and generate_presigned_url are all exercised —
    only the network endpoint is simulated.
    """
    moto = pytest.importorskip("moto")
    import boto3

    with moto.mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="cloudstore-test-bucket")
        monkeypatch.setattr(Config, "STORAGE_BACKEND", "s3")
        monkeypatch.setattr(Config, "S3_BUCKET", "cloudstore-test-bucket")
        monkeypatch.setattr(Config, "S3_REGION", "us-east-1")
        monkeypatch.setattr(Config, "S3_ENDPOINT_URL", "")
        monkeypatch.setattr(Config, "DOC_PREFIX", "documents/")
        monkeypatch.setattr(Config, "META_PREFIX", "meta/")
        s3_service.reset_storage()
        yield boto3
        s3_service.reset_storage()


@pytest.fixture()
def cluster_two_nodes():
    """Configure both nodes in-process so election logic can be exercised.

    The escalation cooldown is reset too: it is a real anti-storm guard that
    persists for 400 ms, which would otherwise leak between consecutive tests
    and silently skip the ELECTION frame a test is asserting on.
    """
    from app.distributed.bully import reset_escalation_guard

    reset_escalation_guard()
    node_state.init(
        node_id="1",
        priority=10,
        peers=["http://node2:5000"],
        peer_priorities={"http://node2:5000": 20},
    )
    yield node_state
    reset_escalation_guard()
    node_state.init(node_id="1", priority=10, peers=[], peer_priorities={})