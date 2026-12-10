"""Bully leader election over real HTTP between independent containers.

Flow:

1. A node that suspects the coordinator is gone sends ``ELECTION`` (carrying its
   own priority) to every peer with a strictly higher configured priority.
2. A higher-priority peer answers ``OK`` and starts its own contest, so the
   challenge escalates upward until it reaches the highest live node.
3. A node that received OK does not claim leadership; it waits for a
   ``COORDINATOR`` announcement.
4. The highest live node receives no OK, announces ``COORDINATOR`` to every peer
   and becomes leader.

Two guards keep this stable across restarts, which is where naive
implementations break:

* a live leader receiving a stale ``ELECTION`` re-asserts its own term instead of
  yielding, so booting a node cannot steal leadership;
* on equal terms the higher ``(priority, node_id)`` pair wins, and every node
  stores the winner's priority so later comparisons use a real number.

Split brain is bounded, not eliminated: with two nodes and no quorum there is a
window where both can believe they lead. The term guard closes it after one
round trip; the limitation is documented instead of hidden.
"""

from __future__ import annotations

import logging
import threading
import time

import requests

from app.config import Config
from app.distributed.node import node_state

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 1.5
# Stops two threads escalating the same contest into an election storm.
_ESCALATION_COOLDOWN = 0.4
_escalation_lock = threading.Lock()
_last_escalation: dict[str, float] = {}


def reset_escalation_guard() -> None:
    """Clear the in-flight escalation marker.

    Used by tests so one contest cannot suppress the next, and by nothing else:
    the cooldown exists to collapse simultaneous escalations into one round.
    """
    with _escalation_lock:
        _last_escalation.clear()


def internal_headers() -> dict:
    """Read the token per call: a value captured at import would ignore changes."""
    headers = {"Content-Type": "application/json"}
    if Config.INTERNAL_TOKEN:
        headers["X-Internal-Token"] = Config.INTERNAL_TOKEN
    return headers


def fetch_status(peer: str) -> dict | None:
    """Read a peer's view of the cluster; ``None`` when unreachable."""
    try:
        response = requests.get(
            f"{peer}/api/node/status", timeout=HTTP_TIMEOUT, headers=internal_headers()
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        node_state.mark_peer_dead(peer)
        return None
    node_state.mark_peer_seen(peer, payload.get("priority"), node_id=payload.get("node_id"))
    node_state.register_peer_identity(peer, payload.get("node_id"))
    return payload


def announce_all(term: int, leader_id: str, priority: int) -> int:
    """Broadcast COORDINATOR to every configured peer; returns how many accepted."""
    accepted = 0
    body = {"term": term, "leader_id": leader_id, "priority": priority}
    for peer in node_state.peer_urls():
        try:
            response = requests.post(
                f"{peer}/internal/coordinator",
                json=body,
                timeout=HTTP_TIMEOUT,
                headers=internal_headers(),
            )
            if response.status_code == 200 and response.json().get("accepted"):
                accepted += 1
            node_state.mark_peer_seen(peer)
        except (requests.RequestException, ValueError) as exc:
            logger.warning("COORDINATOR -> %s failed: %s", peer, exc)
            node_state.mark_peer_dead(peer)
    return accepted


def _escalate(term: int) -> bool:
    """Ask higher-priority peers to run their own election.

    Returns True when at least one answered OK, meaning this node must wait.
    """
    priority = node_state.priority()
    node_id = node_state.node_id()

    # Check membership before the cooldown. A node with no higher-ranked peer is
    # the winner by definition, and a cooldown left over from an earlier contest
    # must never make it wait for an announcement that will not come.
    higher = [
        peer
        for peer in node_state.peer_urls()
        if (node_state.peer_priority(peer) or 0) > priority
    ]
    if not higher:
        return False

    now = time.time()
    with _escalation_lock:
        if now - _last_escalation.get("at", 0.0) < _ESCALATION_COOLDOWN:
            return True  # an escalation is already in flight
        _last_escalation["at"] = now

    body = {"term": term, "candidate": node_id, "priority": priority}
    answered = False
    for peer in higher:
        try:
            response = requests.post(
                f"{peer}/internal/election", json=body, timeout=HTTP_TIMEOUT, headers=internal_headers()
            )
            payload = response.json() if response.status_code == 200 else {}
            if payload.get("type") == "OK":
                answered = True
                node_state.log_message("OK", peer, node_id, "higher peer acknowledged", term)
                node_state.mark_peer_seen(peer)
            else:
                node_state.mark_peer_dead(peer)
        except (requests.RequestException, ValueError) as exc:
            logger.warning("ELECTION -> %s failed: %s", peer, exc)
            node_state.mark_peer_dead(peer)
    return answered


def run_election(reason: str, wait_for_coordinator: float = 0.0) -> dict:
    """Run one contest from this node and return the resulting state.

    ``wait_for_coordinator`` blocks briefly so an HTTP caller receives the
    converged leader instead of a transient ``waiting`` state. Automatic failover
    passes 0 and never blocks.
    """
    node_id = node_state.node_id()
    priority = node_state.priority()
    term = node_state.next_term()
    started = time.time()

    node_state.set_election_state("electing")
    node_state.log_message("ELECTION", node_id, "*", reason, term)
    logger.info("Election started by node %s (reason=%s, term=%s)", node_id, reason, term)

    if _escalate(term):
        # The escalation is a synchronous HTTP call, so the winner may already
        # have announced COORDINATOR and settled this node while we waited. Only
        # enter "waiting" if nothing converged; overwriting a settled state would
        # report a pending election that actually finished.
        if node_state.election_state() == "electing":
            node_state.set_election_state("waiting")
    else:
        # No higher peer answered: this node is the highest live member.
        node_state.become_leader(term)
        accepted = announce_all(term, node_id, priority)
        node_state.log_message(
            "COORDINATOR", node_id, "*", f"announced to {accepted} peer(s)", term
        )
        logger.info("Node %s became coordinator for term %s", node_id, term)
        return node_state.snapshot()

    if wait_for_coordinator > 0:
        deadline = started + wait_for_coordinator
        while time.time() < deadline:
            if node_state.election_state() == "stable" and node_state.leader_id():
                break
            time.sleep(0.05)

    return node_state.snapshot()


# --- inbound frames (called by the /internal routes) ----------------------


def handle_election(candidate: str, payload_priority: int, term: int) -> dict:
    """Receive ELECTION from a lower-priority node."""
    node_id = node_state.node_id()
    priority = node_state.priority()
    node_state.mark_peer_seen(candidate, payload_priority, node_id=candidate)
    node_state.log_message("ELECTION", candidate, node_id, "received", term)

    # A live leader must not yield to a stale contest: it re-asserts itself so
    # the sender learns the current coordinator instead of starting a new round.
    # Its frame must be in a term at least as new as the challenge, otherwise the
    # challenger would reject its own answer as stale.
    if node_state.is_leader():
        if node_state.term() < term:
            node_state.set_term(term + 1)
        announce_all(node_state.term(), node_id, priority)
        return {
            "type": "OK",
            "node_id": node_id,
            "priority": priority,
            "coordinator": True,
            "term": node_state.term(),
        }

    if priority > payload_priority:
        # Adopt the challenger's term before competing, so the resulting
        # announcement is strictly newer and the challenger accepts it.
        if node_state.term() < term:
            node_state.set_term(term)
        threading.Thread(
            target=run_election,
            args=("peer-election", 0.0),
            daemon=True,
            name="election-escalate",
        ).start()
        return {"type": "OK", "node_id": node_id, "priority": priority, "term": node_state.term()}

    if priority == payload_priority and node_id > candidate:
        return {"type": "OK", "node_id": node_id, "priority": priority, "term": node_state.term()}

    # The sender outranks us; it will announce. Stay put.
    return {"type": "NO", "node_id": node_id, "priority": priority, "term": node_state.term()}


def handle_coordinator(term: int, leader_id: str, priority: int) -> dict:
    """Receive COORDINATOR: accept a newer term, reject stale or losing claims."""
    node_id = node_state.node_id()

    if term < node_state.term():
        node_state.log_message("REJECT", leader_id, node_id, f"stale term {term}", term)
        return {"accepted": False, "reason": "stale_term", "term": node_state.term()}

    if term == node_state.term() and node_state.leader_id():
        current_priority = node_state.leader_priority()
        if node_state.leader_id() != leader_id and (
            (priority, leader_id) < (current_priority, node_state.leader_id() or "")
        ):
            # Two nodes claimed the same term; the stronger pair keeps it.
            node_state.log_message("REJECT", leader_id, node_id, "weaker claim", term)
            return {"accepted": False, "reason": "weaker_claim", "term": node_state.term()}

    if leader_id == node_id:
        node_state.become_leader(term)
    else:
        node_state.follow(leader_id, term, priority)
    node_state.mark_heartbeat()
    node_state.log_message("COORDINATOR", leader_id, node_id, "accepted", term)
    logger.info("Node %s accepts %s as coordinator for term %s", node_id, leader_id, term)
    return {"accepted": True, "term": node_state.term()}


def handle_heartbeat(term: int, leader_id: str, priority: int) -> dict:
    """Receive a heartbeat from the coordinator."""
    if term < node_state.term():
        return {"accepted": False, "reason": "stale_term", "term": node_state.term()}

    if leader_id != node_state.leader_id():
        if leader_id != node_state.node_id():
            node_state.follow(leader_id, term, priority)
        node_state.log_message(
            "HEARTBEAT", leader_id, node_state.node_id(), "leader changed", term
        )

    node_state.mark_heartbeat()
    node_state.mark_peer_seen(leader_id, priority, node_id=leader_id)
    return {"accepted": True, "at": time.time(), "term": node_state.term()}


__all__ = [
    "run_election",
    "reset_escalation_guard",
    "fetch_status",
    "announce_all",
    "handle_election",
    "handle_coordinator",
    "handle_heartbeat",
    "internal_headers",
    "HTTP_TIMEOUT",
]