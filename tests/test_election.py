"""Bully election tests with peers stubbed at the HTTP boundary.

The algorithm runs for real: priority comparison, ELECTION/OK/COORDINATOR
decisions and term bookkeeping are all exercised; only the socket hop is faked.
"""

import pytest

from app.config import Config
from app.services import election_service
from app.services.node_service import node_service


def test_peer_priorities_are_seeded(two_node):
    """Regression: without seeded priorities the Bully comparison was dead code.

    node1 must *know* that node2 has priority 20, otherwise "is a higher node
    alive?" always answers no and node1 elects itself regardless of the cluster.
    """
    peers = two_node.peers()
    assert peers["node2"]["priority"] == 20


def test_higher_priority_peer_forces_wait(two_node, monkeypatch):
    monkeypatch.setattr(
        election_service,
        "send",
        lambda peer, path, payload=None: {"type": "OK", "node_id": "node2", "priority": 20},
    )
    result = election_service.run_election("test")
    assert result["leader_id"] is None
    assert result["election_state"] == "waiting"
    assert result["role"] == "follower"


def test_lowest_node_wins_when_peer_is_down(two_node, monkeypatch):
    monkeypatch.setattr(election_service, "send", lambda *args, **kwargs: None)
    monkeypatch.setattr(election_service, "announce", lambda *args, **kwargs: None)

    result = election_service.run_election("test")
    assert result["leader_id"] == "node1"
    assert result["role"] == "leader"
    assert result["election_state"] == "stable"
    assert result["term"] == 1


def test_election_increments_term_on_every_contest(two_node, monkeypatch):
    monkeypatch.setattr(election_service, "send", lambda *args, **kwargs: None)
    monkeypatch.setattr(election_service, "announce", lambda *args, **kwargs: None)

    first = election_service.run_election("test")
    second = election_service.run_election("test")
    assert second["term"] == first["term"] + 1


def test_coordinator_announcement_makes_us_follower(two_node):
    reply = election_service.handle_coordinator(term=5, leader_id="node2", priority=20)
    assert reply["accepted"] is True
    state = node_service.snapshot()
    assert state["leader_id"] == "node2"
    assert state["role"] == "follower"
    assert state["term"] == 5


def test_stale_coordinator_is_rejected(two_node):
    election_service.handle_coordinator(term=5, leader_id="node2", priority=20)
    reply = election_service.handle_coordinator(term=3, leader_id="node1", priority=10)
    assert reply["accepted"] is False
    assert node_service.snapshot()["leader_id"] == "node2"


def test_same_term_conflict_prefers_higher_priority(two_node):
    """Two claimants in one term must resolve deterministically, not flap."""
    election_service.handle_coordinator(term=4, leader_id="node1", priority=10)
    reply = election_service.handle_coordinator(term=4, leader_id="node2", priority=20)
    assert reply["accepted"] is True
    assert node_service.snapshot()["leader_id"] == "node2"


def test_same_term_conflict_rejects_lower_priority(two_node):
    election_service.handle_coordinator(term=4, leader_id="node2", priority=20)
    reply = election_service.handle_coordinator(term=4, leader_id="node1", priority=10)
    assert reply["accepted"] is False
    assert node_service.snapshot()["leader_id"] == "node2"


def test_never_announced_leader_is_rejected(two_node):
    reply = election_service.handle_coordinator(term=2, leader_id="", priority=0)
    assert reply["accepted"] is False


def test_live_leader_reasserts_term_against_stale_caller(two_node, monkeypatch):
    """Regression: a restarted node must not steal leadership back.

    node1 already coordinates term 5; node2 (freshly restarted, low term) sends
    ELECTION. node1 must answer OK *and* re-announce term 5, not start a new
    contest that would overwrite its own leadership.
    """
    node_service.set_role("leader", "node1", term=5)
    node_service.set_election_state("stable")

    announced: list[tuple] = []
    monkeypatch.setattr(
        election_service, "announce", lambda peer, term, leader, prio: announced.append((peer, term, leader))
    )
    monkeypatch.setattr(election_service, "_escalate", lambda term: pytest.fail("must not re-contest"))

    reply = election_service.handle_election(candidate="node2", payload_priority=20, term=3)

    assert reply["type"] == "OK"
    assert reply.get("coordinator") is True
    assert announced and announced[0][1] == 5 and announced[0][2] == "node1"
    state = node_service.snapshot()
    assert state["leader_id"] == "node1"
    assert state["term"] == 5


def test_outranked_candidate_defers_with_ok(two_node, monkeypatch):
    """When the candidate outranks us we answer OK and never self-promote."""
    monkeypatch.setattr(election_service, "_escalate", lambda term: pytest.fail("must not escalate"))
    reply = election_service.handle_election(candidate="node2", payload_priority=20, term=2)
    assert reply["type"] == "OK"
    assert reply["priority"] == 10
    assert node_service.snapshot()["role"] != "leader"


def test_election_endpoint_reports_leader(two_node, monkeypatch):
    monkeypatch.setattr(election_service, "send", lambda *args, **kwargs: None)
    monkeypatch.setattr(election_service, "announce", lambda *args, **kwargs: None)

    from app import create_app
    from tests.conftest import make_config

    # The endpoint waits on the *running* app's ELECTION_TIMEOUT, so the short
    # value must be set in the app config rather than on the imported class.
    app = create_app(
        make_config(PEERS=["node2"], PEER_PRIORITIES={"node2": 20}, ELECTION_TIMEOUT=1)
    )
    app.config.update(TESTING=True)
    response = app.test_client().post("/election/start")

    assert response.status_code == 200
    body = response.get_json()
    assert body["leader_id"] == "node1"
    assert body["term"] >= 1


def test_single_node_election_is_rejected(two_node, monkeypatch):
    from app import create_app
    from tests.conftest import make_config

    app = create_app(make_config(PEERS=[], PEER_PRIORITIES={}))
    response = app.test_client().post("/election/start")
    assert response.status_code == 400
    assert response.get_json()["error"] == "no_peers"


def test_config_validation_flags_missing_peer_priorities():
    """The original defect class: peers configured but no priorities known."""
    from tests.conftest import make_config

    problems = make_config(PEERS=["node2"], PEER_PRIORITIES={}).validate()
    assert any("PEER_PRIORITIES" in problem for problem in problems)


def test_config_validation_passes_for_correct_setup():
    from tests.conftest import make_config

    assert make_config(PEERS=["node2"], PEER_PRIORITIES={"node2": 20}).validate() == []


def test_config_validation_flags_unsafe_timeout_ratio():
    from tests.conftest import make_config

    problems = make_config(
        PEERS=["node2"], PEER_PRIORITIES={"node2": 20}, HEARTBEAT_INTERVAL=5, FAILURE_TIMEOUT=5
    ).validate()
    assert any("FAILURE_TIMEOUT_SECONDS" in problem for problem in problems)