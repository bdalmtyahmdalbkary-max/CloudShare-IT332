"""Heartbeat failure detection, stalled-election recovery and endpoint guards."""

import time

import pytest

from app.services.heartbeat_service import HeartbeatService
from app.services.node_service import node_service
from tests.conftest import make_config


@pytest.fixture
def follower(two_node):
    node_service.set_role("follower", "node2", term=2)
    node_service.record_heartbeat()
    return node_service


def test_fresh_heartbeat_is_within_timeout(follower):
    assert follower.leader_age() < 1
    assert follower.leader_age() < 6


def test_stale_heartbeat_exceeds_timeout(follower):
    follower.record_heartbeat(now=time.time() - 7)
    assert follower.leader_age() > 6


def test_heartbeat_endpoint_refreshes_clock(follower):
    follower.record_heartbeat(now=time.time() - 30)
    from app import create_app

    app = create_app(make_config(PEERS=["node2"], PEER_PRIORITIES={"node2": 20}))
    response = app.test_client().post(
        "/internal/heartbeat",
        json={"term": 2, "leader_id": "node2", "priority": 20},
        headers={"X-Internal-Token": "test-token"},
        environ_base={"REMOTE_ADDR": "172.18.0.3"},
    )
    assert response.status_code == 200
    assert response.get_json()["accepted"] is True
    assert node_service.leader_age() < 1


def test_heartbeat_rejects_stale_term(follower):
    from app import create_app

    app = create_app(make_config(PEERS=["node2"], PEER_PRIORITIES={"node2": 20}))
    node_service.set_role("follower", "node2", term=5)
    response = app.test_client().post(
        "/internal/heartbeat",
        json={"term": 1, "leader_id": "node2"},
        headers={"X-Internal-Token": "test-token"},
        environ_base={"REMOTE_ADDR": "172.18.0.3"},
    )
    assert response.get_json()["accepted"] is False


def test_internal_endpoint_blocks_public_ip(client):
    response = client.post(
        "/internal/election",
        json={"term": 3, "candidate": "node2", "priority": 20},
        environ_base={"REMOTE_ADDR": "8.8.8.8"},
    )
    assert response.status_code == 403


def test_internal_endpoint_blocks_wrong_token(client, monkeypatch):
    # The guard reads the running app's token, so override it there.
    client.application.config["INTERNAL_TOKEN"] = "expected-secret"
    response = client.post(
        "/internal/election",
        json={"term": 3, "candidate": "node2", "priority": 20},
        headers={"X-Internal-Token": "wrong"},
        environ_base={"REMOTE_ADDR": "172.18.0.3"},
    )
    assert response.status_code == 403


def test_internal_endpoint_accepts_valid_token(client):
    response = client.post(
        "/internal/heartbeat",
        json={"term": 0, "leader_id": "node2", "priority": 20},
        headers={"X-Internal-Token": "test-token"},
        environ_base={"REMOTE_ADDR": "172.18.0.3"},
    )
    # node2 is not a configured peer here, but the frame must pass the guard.
    assert response.status_code == 200


def test_internal_endpoint_rejects_malformed_payload(client):
    response = client.post(
        "/internal/election",
        json={"term": "not-a-number", "candidate": "node2", "priority": 20},
        headers={"X-Internal-Token": "test-token"},
        environ_base={"REMOTE_ADDR": "172.18.0.3"},
    )
    assert response.status_code == 400


def test_stalled_election_is_abandoned(follower):
    """Regression: a winner that dies mid-contest must not strand the survivor."""
    node_service.set_election_state("waiting")
    node_service._state.waiting_since = time.time() - 60  # noqa: SLF001 - simulate elapsed time

    service = HeartbeatService()
    recovered = service._recover_stalled_election()  # noqa: SLF001
    assert recovered is True
    assert node_service.snapshot()["election_state"] == "idle"


def test_healthy_election_is_not_abandoned(follower):
    node_service.set_election_state("electing")  # started just now
    service = HeartbeatService()
    assert service._recover_stalled_election() is False  # noqa: SLF001
    assert node_service.snapshot()["election_state"] == "electing"


def test_heartbeat_threads_do_not_start_without_peers(client):
    from app.services.heartbeat_service import heartbeat_service

    assert heartbeat_service._threads == []  # noqa: SLF001 - single-node mode