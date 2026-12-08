"""Heartbeat supervisor tests: detection, failover trigger, and recovery.

The supervisor's private tick methods are called directly so timing is
deterministic; the loop itself is covered by the cluster verification script.
"""

from unittest import mock

import requests

from app.config import Config
from app.distributed import bully
from app.distributed.heartbeat import HeartbeatService
from app.distributed.node import node_state

PEER = "http://node2:5000"


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


def test_leader_sends_heartbeats_to_peers(cluster_two_nodes):
    service = HeartbeatService()
    node_state.become_leader(1)
    sent = []

    def capture(url, **kwargs):
        sent.append((url, kwargs["json"]))
        return FakeResponse({"accepted": True})

    with mock.patch.object(bully.requests, "post", side_effect=capture):
        service._send_heartbeats()

    assert sent
    url, body = sent[0]
    assert url == f"{PEER}/internal/heartbeat"
    assert body["leader_id"] == "1"
    assert body["priority"] == 10
    assert node_state.peer_is_alive(PEER) is True


def test_failed_heartbeat_marks_peer_dead(cluster_two_nodes):
    service = HeartbeatService()
    node_state.become_leader(1)

    with mock.patch.object(bully.requests, "post", side_effect=requests.ConnectionError("down")):
        service._send_heartbeats()

    assert node_state.peer_is_alive(PEER) is False


def test_follower_starts_election_after_failure_timeout(cluster_two_nodes):
    service = HeartbeatService()
    node_state.follow("2", 3, 20)

    # Simulate a long silence by moving our own heartbeat clock backwards.
    node_state.mark_heartbeat()
    node_state._last_heartbeat -= (Config.FAILURE_TIMEOUT + 5)

    with mock.patch.object(bully, "fetch_status", return_value=None):
        with mock.patch.object(bully, "run_election", return_value={}) as election:
            service._check_leader_liveness()

    election.assert_called_once()
    kinds = [message["kind"] for message in node_state.messages(10)]
    assert "HEARTBEAT_TIMEOUT" in kinds


def test_no_election_while_heartbeats_are_fresh(cluster_two_nodes):
    service = HeartbeatService()
    node_state.follow("2", 3, 20)
    node_state.mark_heartbeat()

    with mock.patch.object(bully, "run_election") as election:
        service._check_leader_liveness()

    election.assert_not_called()


def test_probe_rescues_a_leader_that_is_still_alive(cluster_two_nodes):
    """A single dropped packet must not trigger a false election."""
    service = HeartbeatService()
    node_state.follow("2", 3, 20)
    node_state.mark_heartbeat()
    node_state._last_heartbeat -= (Config.FAILURE_TIMEOUT + 5)

    alive = {"node_id": "2", "role": "leader", "term": 3, "leader_id": "2", "priority": 20}
    with mock.patch.object(bully, "fetch_status", return_value=alive):
        with mock.patch.object(bully, "run_election") as election:
            service._check_leader_liveness()

    election.assert_not_called()
    assert node_state.heartbeat_age() < Config.FAILURE_TIMEOUT


def test_missing_leader_triggers_election(cluster_two_nodes):
    service = HeartbeatService()
    node_state.init(
        node_id="1",
        priority=10,
        peers=[PEER],
        peer_priorities={PEER: 20},
    )
    node_state._leader_id = None

    with mock.patch.object(bully, "run_election", return_value={}) as election:
        service._check_leader_liveness()

    election.assert_called_once()


def test_stalled_election_is_retried(cluster_two_nodes):
    service = HeartbeatService()
    node_state.set_election_state("electing")
    node_state._election_started_at -= (Config.ELECTION_TIMEOUT + 2)

    with mock.patch.object(bully, "run_election", return_value={}) as election:
        service._recover_stalled_election()

    election.assert_called_once()
    assert "ELECTION_TIMEOUT" in [m["kind"] for m in node_state.messages(10)]


def test_boot_sync_adopts_existing_leader(cluster_two_nodes):
    service = HeartbeatService()
    reported = {
        "node_id": "2",
        "priority": 20,
        "role": "leader",
        "term": 4,
        "leader_id": "2",
        "leader_priority": 20,
    }
    with mock.patch.object(bully, "fetch_status", return_value=reported):
        with mock.patch.object(bully, "run_election") as election:
            service.sync_with_peers()

    assert node_state.leader_id() == "2"
    assert node_state.term() == 4
    # Node 1 (priority 10) must not try to take over from a stronger leader.
    election.assert_not_called()


def test_boot_sync_takes_over_from_weaker_leader(cluster_two_nodes):
    """Node 2 restarting must reclaim leadership from lower-priority node 1."""
    node_state.init(
        node_id="2",
        priority=20,
        peers=["http://node1:5000"],
        peer_priorities={"http://node1:5000": 10},
    )
    service = HeartbeatService()
    reported = {
        "node_id": "1",
        "priority": 10,
        "role": "leader",
        "term": 7,
        "leader_id": "1",
        "leader_priority": 10,
    }
    with mock.patch.object(bully, "fetch_status", return_value=reported):
        with mock.patch.object(bully, "run_election", return_value={}) as election:
            service.sync_with_peers()

    election.assert_called_once()
    assert "BOOT_TAKEOVER" in [m["kind"] for m in node_state.messages(10)]


def test_health_endpoint_is_liveness_only(client):
    payload = client.get("/api/health").get_json()
    assert payload["status"] == "ok"
    assert payload["node_id"] == "1"


def test_ready_endpoint_reports_storage(client):
    response = client.get("/api/ready")
    assert response.status_code == 200
    assert response.get_json()["storage"]["connected"] is True