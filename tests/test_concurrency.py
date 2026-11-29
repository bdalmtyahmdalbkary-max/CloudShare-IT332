"""Concurrency: parallel uploads must succeed with distinct keys and no crosstalk."""

import io
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest


def _upload(make_client, index):
    # A fresh client per call: Werkzeug's test client keeps request state on the
    # client object, so sharing one across threads corrupts the context.
    client = make_client()
    return client.post(
        "/upload",
        data={"file": (io.BytesIO(f"payload-{index}".encode()), f"file-{index}.txt")},
        content_type="multipart/form-data",
    )


def test_concurrent_uploads_all_succeed_with_unique_keys(client_factory, s3_stub):
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda i: _upload(client_factory, i), range(8)))

    assert all(response.status_code == 201 for response in responses)
    keys = {response.get_json()["object_key"] for response in responses}
    assert len(keys) == 8, "object keys must not collide"


def test_one_failed_request_does_not_break_the_batch(client_factory, s3_stub):
    """One transient storage failure must return 503 without failing its siblings."""
    from app.services.s3_service import StorageUnavailable

    original = s3_stub.upload.side_effect
    calls = {"n": 0}
    lock = threading.Lock()

    def flaky(stream, key, content_type):
        with lock:
            calls["n"] += 1
            should_fail = calls["n"] == 2
        if should_fail:
            raise StorageUnavailable("transient S3 error")
        return original(stream, key, content_type)

    s3_stub.upload.side_effect = flaky

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda i: _upload(client_factory, i), range(4)))

    statuses = sorted(response.status_code for response in responses)
    assert statuses.count(201) == 3
    assert statuses.count(503) == 1


def test_uploads_are_counted_per_process(client):
    for index in range(3):
        response = client.post(
            "/upload",
            data={"file": (io.BytesIO(b"payload"), f"count-{index}.txt")},
            content_type="multipart/form-data",
        )
        assert response.status_code == 201

    stats = client.get("/upload/stats").get_json()
    assert stats["uploads_this_process"] >= 3