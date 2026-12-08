"""Concurrent upload tests.

Real parallelism is exercised with a thread per request against the Flask test
client. Each upload must produce a distinct document id and a distinct object
key, which is what proves the pipeline does not share mutable request state.
"""

import io
from concurrent.futures import ThreadPoolExecutor

from app.distributed.node import node_state


def test_concurrent_uploads_do_not_collide(client, clean_storage):
    total = 12

    def upload(index):
        body = f"payload-{index}".encode()
        response = client.post(
            "/upload",
            data={"file": (io.BytesIO(body), f"file-{index}.txt")},
            content_type="multipart/form-data",
        )
        return response.status_code, response.get_json()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(upload, range(total)))

    assert all(status == 200 for status, _ in results)
    ids = [payload["document"]["id"] for _, payload in results]
    keys = [payload["document"]["object_key"] for _, payload in results]
    assert len(set(ids)) == total
    assert len(set(keys)) == total

    listing = client.get("/api/documents").get_json()
    assert listing["count"] == total


def test_concurrent_uploads_of_same_filename_stay_separate(client, clean_storage):
    """Same name, different ids: the key includes the document id."""
    def upload(index):
        return client.post(
            "/upload",
            data={"file": (io.BytesIO(f"v{index}".encode()), "report.txt")},
            content_type="multipart/form-data",
        ).get_json()["document"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        documents = list(pool.map(upload, range(6)))

    assert len({doc["id"] for doc in documents}) == 6
    assert len({doc["object_key"] for doc in documents}) == 6
    assert client.get("/api/documents").get_json()["count"] == 6


def test_concurrent_writes_keep_counters_consistent(client, clean_storage):
    before = client.get("/api/monitoring").get_json()["counters"]["uploads_handled"]

    def upload(index):
        return client.post(
            "/upload",
            data={"file": (io.BytesIO(b"x"), f"c{index}.txt")},
            content_type="multipart/form-data",
        ).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(upload, range(5)))

    assert statuses == [200] * 5
    after = client.get("/api/monitoring").get_json()["counters"]["uploads_handled"]
    assert after - before == 5


def test_node_state_reads_are_thread_safe(cluster_two_nodes):
    def touch(index):
        node_state.count_request()
        node_state.mark_peer_seen("http://node2:5000", 20)
        node_state.log_message("HEARTBEAT", "1", "http://node2:5000", f"tick {index}")
        return node_state.snapshot()["term"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(touch, range(60)))

    counters = node_state.counters()
    assert counters["requests_handled"] >= 60
    assert len(node_state.messages(200)) <= 250