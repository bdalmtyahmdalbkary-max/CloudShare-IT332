"""Bully leader election over real HTTP calls between the Flask nodes.

Message flow (standard Bully):
    ELECTION     lower node  -> every strictly higher-priority peer
    OK           higher node -> sender  ("I am alive, I contest")
    COORDINATOR  winner      -> every peer ("I am the leader for term N")

Three invariants make this a real election rather than a role flip:

1. **Priorities are known.** ``PEER_PRIORITIES`` seeds every peer's priority into
   the local view, so "is a higher node alive?" is an actual comparison.
2. **Terms order announcements.** A new election always uses a term strictly
   greater than anything seen, and COORDINATOR / HEARTBEAT frames carrying a
   lower term are rejected. A restarted node therefore cannot steal leadership.
3. **A live leader re-asserts.** If the coordinator receives an ELECTION from a
   node with a stale term (typical right after a restart), it answers OK *and*
   re-announces its current term, so the newcomer adopts it instead of keeping a
   self-declared leadership.

Elections are bounded: a node waiting for a COORDINATOR gives up after
``ELECTION_TIMEOUT``, so a winner dying mid-contest cannot strand the survivor.
"""

import logging
import threading
import time
from typing import Dict, Optional

import requests

from app.config import Config
from app.services.node_service import node_service

logger = logging.getLogger(__name__)

INTERNAL_TIMEOUT = 1.5
_election_guard = threading.Lock()
_last_escalation = 0.0
ESCALATION_COOLDOWN = 1.0


def _headers() -> Dict[str, str]:
    # Read at call time so tests and restarts pick up a new token.
    return {"X-Internal-Token": Config.INTERNAL_TOKEN} if Config.INTERNAL_TOKEN else {}


def peer_url(peer: str) -> str:
    """Resolve a peer service name (or full URL) to an internal base URL."""
    return peer if peer.startswith("http") else f"http://{peer}:{Config.NODE_PORT}"


def send(peer: str, path: str, payload: Optional[dict] = None) -> Optional[dict]:
    """POST to a peer; return parsed JSON, or None when it is unreachable."""
    try:
        response = requests.post(
            f"{peer_url(peer)}{path}",
            json=payload or {},
            headers=_headers(),
            timeout=INTERNAL_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.info("Peer %s unreachable on %s: %s", peer, path, type(exc).__name__)
        node_service.mark_peer(peer, False)
        return None


def fetch_status(peer: str) -> Optional[dict]:
    """GET a peer's /node/status (used for boot-time term synchronisation)."""
    try:
        response = requests.get(
            f"{peer_url(peer)}/node/status", headers=_headers(), timeout=INTERNAL_TIMEOUT
        )
        response.raise_for_status()
        data = response.json()
        node_service.mark_peer(peer, True, priority=int(data.get("priority", 0)))
        return data
    except (requests.RequestException, ValueError, TypeError):
        node_service.mark_peer(peer, False)
        return None


def announce(peer: str, term: int, leader_id: str, priority: int) -> None:
    send(peer, "/internal/coordinator", {"term": term, "leader_id": leader_id, "priority": priority})


def announce_all(term: int, leader_id: str, priority: int) -> None:
    """Broadcast COORDINATOR to every peer.

    COORDINATOR is a broadcast message, and broadcasting also avoids a subtle
    failure: the sender's node id is not necessarily one of our PEERS keys (the
    key may be a hostname or a full URL), so addressing "the candidate" could hit
    an unresolvable name and silently skip the announcement.
    """
    for peer in node_service.peers():
        announce(peer, term, leader_id, priority)


def _next_term() -> int:
    """A term newer than anything this node has seen."""
    return node_service.snapshot()["term"] + 1


def run_election(
    trigger: str = "manual",
    *,
    wait_for_coordinator: float = 0.0,
    contested_term: Optional[int] = None,
) -> dict:
    """Run the Bully algorithm from this node and return the resulting view.

    ``wait_for_coordinator`` gives a short budget so a human clicking "start
    election" sees the converged leader instead of the transient waiting state.
    """
    node_id = node_service.node_id()
    priority = node_service.priority()
    peers = node_service.peers()
    term = contested_term or _next_term()

    node_service.set_term(term)
    node_service.set_election_state("electing")
    node_service.log_message("ELECTION", node_id, "*", f"started ({trigger}) for term {term}")

    higher = sorted(
        ((peer, int(info.get("priority", 0))) for peer, info in peers.items()),
        key=lambda item: item[1],
        reverse=True,
    )
    higher = [(peer, prio) for peer, prio in higher if prio > priority]

    acknowledged = False
    for peer, peer_priority in higher:
        node_service.log_message("ELECTION", node_id, peer, f"{priority} -> {peer_priority}")
        reply = send(peer, "/internal/election", {"term": term, "candidate": node_id, "priority": priority})
        if reply and reply.get("type") == "OK":
            acknowledged = True
            node_service.mark_peer(peer, True, priority=int(reply.get("priority", peer_priority)))
            node_service.log_message("OK", peer, node_id, "higher priority peer is alive")
        else:
            node_service.mark_peer(peer, False)

    if acknowledged:
        # Only fall back to waiting while the contest is still unresolved: a
        # COORDINATOR frame may already have arrived and settled the term.
        if node_service.snapshot()["election_state"] == "electing":
            node_service.set_election_state("waiting")
            node_service.log_message("WAIT", node_id, "*", "higher node acknowledged, awaiting coordinator")
        if wait_for_coordinator > 0:
            deadline = time.time() + wait_for_coordinator
            while time.time() < deadline:
                if node_service.snapshot()["election_state"] == "stable":
                    break
                time.sleep(0.1)
        return node_service.snapshot()

    # Nobody outranks us: we coordinate this term.
    node_service.set_role("leader", node_id, term, leader_priority=priority)
    node_service.set_election_state("stable")
    node_service.record_heartbeat()
    node_service.log_message("COORDINATOR", node_id, "*", f"priority {priority} wins term {term}")
    announce_all(term, node_id, priority)
    return node_service.snapshot()


def _escalate(term: int) -> None:
    """Contest an incoming ELECTION because we outrank the candidate."""
    global _last_escalation
    with _election_guard:
        if time.time() - _last_escalation < ESCALATION_COOLDOWN:
            return
        _last_escalation = time.time()

    def worker() -> None:
        try:
            run_election("peer-escalation", contested_term=term)
        except Exception as exc:  # noqa: BLE001 - background election must not crash the node
            logger.error("Escalating election failed: %s", exc)
            node_service.set_election_state("idle")

    threading.Thread(target=worker, name="election-escalation", daemon=True).start()


def handle_election(candidate: str, payload_priority: int, term: int) -> dict:
    """A peer wants to be leader: answer OK, and contest only when appropriate."""
    node_id = node_service.node_id()
    priority = node_service.priority()
    state = node_service.snapshot()

    node_service.log_message("ELECTION", candidate, node_id, f"peer term {term} wants leadership")
    node_service.mark_peer(candidate, True, priority=payload_priority)

    # A live coordinator always wins against a stale contest: re-assert the term
    # it already holds. This is what makes a restarted node adopt the cluster.
    if state["role"] == "leader" and state["term"] >= term and state["leader_id"] == node_id:
        node_service.log_message("OK", node_id, candidate, f"already coordinator (term {state['term']})")
        announce_all(state["term"], node_id, priority)
        return {"type": "OK", "node_id": node_id, "priority": priority, "coordinator": True, "term": state["term"]}

    if priority > payload_priority:
        _escalate(max(term, state["term"]) + 1)
        return {"type": "OK", "node_id": node_id, "priority": priority}

    return {"type": "OK", "node_id": node_id, "priority": priority, "deferring": True}


def handle_coordinator(term: int, leader_id: str, priority: int) -> dict:
    """Adopt an announced coordinator unless our term is newer."""
    if not leader_id:
        return {"accepted": False, "reason": "missing leader_id"}

    with node_service.lock:
        state = node_service.snapshot()

        if term < state["term"]:
            node_service.log_message("REJECT", node_service.node_id(), leader_id, f"stale term {term} ignored")
            return {"accepted": False, "term": state["term"], "reason": "stale term"}

        if term == state["term"] and state["leader_id"] and state["leader_id"] != leader_id:
            # Same term, two claimants: the higher priority wins deterministically.
            current_priority = state["leader_priority"]
            if priority <= current_priority:
                node_service.log_message(
                    "CONFLICT", leader_id, node_service.node_id(), f"tie-break keeps {state['leader_id']}"
                )
                return {"accepted": False, "term": state["term"], "reason": "conflict resolved locally"}
            node_service.log_message(
                "CONFLICT", leader_id, node_service.node_id(), f"tie-break: priority {priority} wins"
            )

        is_self = leader_id == node_service.node_id()
        node_service.set_role(
            "leader" if is_self else "follower",
            leader_id,
            term,
            leader_priority=node_service.priority() if is_self else priority,
        )
        node_service.set_election_state("stable")
        if not is_self:
            node_service.record_heartbeat()
        node_service.log_message("COORDINATOR", leader_id, node_service.node_id(), f"accepted term {term}")
    return {"accepted": True, "term": term}


def handle_heartbeat(term: int, leader_id: str, priority: int = 0) -> dict:
    """The leader says it is alive: adopt the role and refresh the clock."""
    if not leader_id:
        return {"accepted": False, "reason": "missing leader_id"}

    state = node_service.snapshot()
    if term < state["term"]:
        return {"accepted": False, "reason": "stale term", "term": state["term"]}

    is_self = leader_id == node_service.node_id()

    if not is_self and state["leader_id"] and state["leader_id"] != leader_id and term == state["term"]:
        current_priority = state["leader_priority"]
        if priority <= current_priority:
            # Conflicting claim at our own term: ignore it, our leader stands.
            node_service.log_message(
                "CONFLICT", leader_id, node_service.node_id(), "same-term rival heartbeat ignored"
            )
            return {"accepted": False, "reason": "conflict", "term": state["term"]}

    node_service.set_role(
        "leader" if is_self else "follower",
        leader_id,
        term,
        leader_priority=state["priority"] if is_self else priority,
    )
    if not is_self:
        node_service.record_heartbeat()
        if state["election_state"] != "stable":
            node_service.set_election_state("stable")
    return {"accepted": True, "at": time.time()}