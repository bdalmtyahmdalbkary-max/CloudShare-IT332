"""Bully algorithm tests.

The network is stubbed at the ``requests`` boundary so the *protocol* is
exercised against a faithful two-node model: a higher-priority peer answers OK
and announces COORDINATOR, a dead peer raises a connection error. The real
container-to-container path is validated separately by scripts/verify_cluster.py.
"""

from unittest import mock

import pytest
import requests

from app.config import Config
from app.distributed import bully
from app.distributed.node import node_state

PEER = "http://node2:5000"


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def test_lowest_node_elects_itself_when_peer_is_down(cluster_two_nodes):
    def dead_post(*_args, **_kwargs):
        raise requests.ConnectionError("peer down")

    with mock.patch.object(bully.requests, "post", side_effect=dead_post):
        result = bully.run_election("unit-test")

    assert result["leader_id"] == "1"
    assert result["role"] == "leader"
    assert result["election_state"] == "stable"
    assert result["term"] == 1
    assert node_state.peer_is_alive(PEER) is False
    kinds = [message["kind"] for message in node_state.messages(20)]
    assert "ELECTION" in kinds
    assert "COORDINATOR" in kinds


def test_lower_node_waits_when_higher_peer_answers_ok(cluster_two_nodes):
    """A lower node sends ELECTION, gets OK, and waits for the announcement.

    The peer's COORDINATOR frame is delivered by the peer's own HTTP call, which
    a stubbed transport cannot do, so this test asserts the protocol step this
    node is responsible for: escalation followed by a waiting state — never a
    premature self-claim of leadership.
    """
    def ok_only(url, **_kwargs):
        return FakeResponse({"type": "OK", "node_id": "2", "priority": 20, "term": 1})

    with mock.patch.object(bully.requests, "post", side_effect=ok_only):
        result = bully.run_election("unit-test", wait_for_coordinator=0.2)

    assert result["is_leader"] is False
    assert result["election_state"] == "waiting"
    kinds = [message["kind"] for message in node_state.messages(20)]
    assert "ELECTION" in kinds
    assert "OK" in kinds
    # It must have deferred to the stronger node instead of announcing itself.
    assert "COORDINATOR" not in kinds


def test_waiting_node_accepts_the_winner_announcement(cluster_two_nodes):
    """After waiting, the COORDINATOR frame settles the node as follower."""
    bully.run_election("prime-term")
    reply = bully.handle_coordinator(term=node_state.term(), leader_id="2", priority=20)
    assert reply["accepted"] is True
    assert node_state.leader_id() == "2"
    assert node_state.is_leader() is False
    assert node_state.election_state() == "stable"


def test_higher_node_becomes_leader_directly(cluster_two_nodes):
    # Node 2 has no higher peer, so no ELECTION is sent and it claims the term.
    with mock.patch.object(bully.requests, "post", return_value=FakeResponse({"accepted": True})):
        node_state.init(
            node_id="2",
            priority=20,
            peers=["http://node1:5000"],
            peer_priorities={"http://node1:5000": 10},
        )
        result = bully.run_election("unit-test")

    assert result["leader_id"] == "2"
    assert result["is_leader"] is True


def test_handle_election_higher_priority_answers_ok(cluster_two_nodes):
    node_state.init(
        node_id="2",
        priority=20,
        peers=["http://node1:5000"],
        peer_priorities={"http://node1:5000": 10},
    )
    with mock.patch.object(bully.requests, "post", return_value=FakeResponse({"accepted": True})):
        with mock.patch.object(bully.threading, "Thread") as thread:
            reply = bully.handle_election(candidate="1", payload_priority=10, term=5)
    assert reply["type"] == "OK"
    assert reply["priority"] == 20
    thread.return_value.start.assert_called_once()


def test_handle_election_lower_priority_answers_no(cluster_two_nodes):
    reply = bully.handle_election(candidate="2", payload_priority=20, term=3)
    assert reply["type"] == "NO"


def test_live_leader_reasserts_instead_of_yielding(cluster_two_nodes):
    node_state.become_leader(4)
    with mock.patch.object(bully, "announce_all", return_value=1) as announce:
        reply = bully.handle_election(candidate="1", payload_priority=10, term=9)
    assert reply["type"] == "OK"
    assert reply["coordinator"] is True
    assert node_state.is_leader() is True
    assert node_state.term() >= 9
    announce.assert_called_once()


def test_handle_coordinator_accepts_newer_term(cluster_two_nodes):
    reply = bully.handle_coordinator(term=7, leader_id="2", priority=20)
    assert reply["accepted"] is True
    assert node_state.leader_id() == "2"
    assert node_state.term() == 7


def test_handle_coordinator_rejects_stale_term(cluster_two_nodes):
    node_state.set_term(10)
    reply = bully.handle_coordinator(term=4, leader_id="2", priority=20)
    assert reply["accepted"] is False
    assert reply["reason"] == "stale_term"
    assert node_state.term() == 10


def test_handle_coordinator_rejects_weaker_claim_on_same_term(cluster_two_nodes):
    node_state.follow("2", 5, 20)
    reply = bully.handle_coordinator(term=5, leader_id="1", priority=10)
    assert reply["accepted"] is False
    assert reply["reason"] == "weaker_claim"
    assert node_state.leader_id() == "2"


def test_handle_heartbeat_updates_liveness(cluster_two_nodes):
    node_state.follow("2", 3, 20)
    before = node_state.heartbeat_age()
    reply = bully.handle_heartbeat(term=3, leader_id="2", priority=20)
    assert reply["accepted"] is True
    assert node_state.heartbeat_age() <= max(before, 0.5)


def test_stale_heartbeat_is_rejected(cluster_two_nodes):
    node_state.set_term(9)
    reply = bully.handle_heartbeat(term=2, leader_id="2", priority=20)
    assert reply["accepted"] is False
    assert reply["reason"] == "stale_term"


def test_manual_election_requires_operator_token(client, cluster_two_nodes):
    assert client.post("/api/election/start").status_code == 401
    response = client.post(
        "/api/election/start", headers={"X-Admin-Token": Config.ADMIN_TOKEN}
    )
    # Either converged (200) or still waiting (202); never a 4xx/5xx error.
    assert response.status_code in {200, 202}


def test_election_endpoint_refuses_single_node(client):
    response = client.post(
        "/api/election/start", headers={"X-Admin-Token": Config.ADMIN_TOKEN}
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "no_peers"


def test_leader_endpoint_reports_local_view(client, cluster_two_nodes):
    node_state.become_leader(2)
    payload = client.get("/api/leader").get_json()
    assert payload["leader_id"] == "1"
    assert payload["is_local_node"] is True
    assert payload["term"] == 2