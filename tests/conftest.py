"""Shared pytest fixtures.

Object storage is stubbed with an in-memory dict so the suite runs without AWS.
Everything else — routing, validation, election, heartbeat arithmetic — is real.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Config  # noqa: E402


# Minimal payloads whose signatures are real, so content validation is exercised
# rather than bypassed. Kept here because several test modules need them.
PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
    b"trailer\n<< /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
)
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 32
JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01" + b"\x00" * 32


@pytest.fixture(autouse=True)
def _reset_process_state():
    """Upload counters, the registry and the console caches are process-wide."""
    from app.routes import console as console_module
    from app.services import upload_metrics, upload_registry

    upload_metrics.reset()
    upload_registry.clear()
    console_module._storage_cache.update({"at": 0.0, "value": None})
    console_module._objects_cache.update({"at": 0.0, "value": None, "error": None})
    yield
    upload_metrics.reset()
    upload_registry.clear()


@pytest.fixture
def s3_stub(monkeypatch):
    stored: dict[str, bytes] = {}

    def upload(file_stream, key, content_type):
        stored[key] = file_stream.read()
        return key

    def verify(key):
        if key not in stored:
            raise Exception("object not found (404)")
        return {
            "exists": True,
            "size": len(stored[key]),
            "etag": "stub-etag",
            "encryption": "AES256",
        }

    service = MagicMock()
    service.upload.side_effect = upload
    service.verify.side_effect = verify
    service.bucket = "cloudshare-bucket"
    service.build_key.side_effect = lambda name: f"uploads/{name}"
    service.presigned_url.return_value = "https://example.invalid/presigned"

    monkeypatch.setattr("app.routes.upload.S3Service", lambda: service)
    return service


def make_config(**overrides):
    """Build a Config subclass with explicit values, independent of the env.

    Config is read at import time, so mutating os.environ inside a test would not
    affect an already-imported class. Subclassing makes each test's configuration
    explicit and order-independent.
    """
    base = {
        "ENVIRONMENT": "development",
        "NODE_ID": "node1",
        "NODE_PRIORITY": 10,
        "NODE_PORT": 5000,
        "PEERS": [],
        "PEER_PRIORITIES": {},
        "S3_BUCKET": "cloudshare-bucket",
        "S3_REGION": "us-east-1",
        "S3_PREFIX": "uploads/",
        "HEARTBEAT_INTERVAL": 2,
        "FAILURE_TIMEOUT": 6,
        "ELECTION_TIMEOUT": 6,
        "INTERNAL_TOKEN": "test-token",
        "MAX_CONTENT_LENGTH": 25 * 1024 * 1024,
        "ALLOWED_EXTENSIONS": set(Config.ALLOWED_EXTENSIONS),
    }
    base.update(overrides)
    return type("TestConfig", (Config,), base)


@pytest.fixture
def flask_app(s3_stub):
    """A single-node app: no peers means no heartbeat threads start."""
    from app import create_app

    application = create_app(make_config())
    application.config.update(TESTING=True)
    return application


@pytest.fixture
def make_app(s3_stub):
    """Factory for apps with a specific configuration (e.g. a tiny size limit)."""
    from app import create_app

    def build(**overrides):
        application = create_app(make_config(**overrides))
        application.config.update(TESTING=True)
        return application

    return build


@pytest.fixture
def client(flask_app):
    with flask_app.test_client() as test_client:
        yield test_client


@pytest.fixture
def client_factory(flask_app):
    """Flask test clients are not thread-safe: each worker thread gets its own."""

    def make_client():
        return flask_app.test_client()

    return make_client


@pytest.fixture
def two_node(s3_stub):
    """App configured as node1 with node2 as a higher-priority peer.

    Heartbeat threads stay off (they only start inside create_app with peers, and
    here we seed the node directly), so tests control time explicitly.
    """
    from app.services.node_service import node_service

    node_service.init_node("node1", 10, ["node2"], peer_priorities={"node2": 20})
    return node_service