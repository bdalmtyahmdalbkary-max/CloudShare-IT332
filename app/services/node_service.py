"""Thread-safe node membership and election state.

Each container is exactly one node, and one node is exactly one Python process
(see the Gunicorn command: a single worker with many threads). That matters:

* If Gunicorn ran multiple *workers*, each worker would hold its own copy of
  this state and the container would effectively be several nodes pretending to
  be one — leader identity would flap between requests. One process, many
  threads is therefore a correctness requirement, not a tuning preference.

All reads and writes go through an RLock because request threads, the heartbeat
thread and election threads mutate this state concurrently.
"""

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional


@dataclass
class NodeState:
    node_id: str
    priority: int
    role: str = "follower"          # follower | candidate | leader
    leader_id: Optional[str] = None
    # Priority of the node currently believed to be leader. Required to resolve
    # same-term conflicts deterministically: without it a rival's priority would
    # be compared against 0 and any claim would win.
    leader_priority: int = 0
    term: int = 0
    election_state: str = "idle"    # idle | electing | waiting | stable
    last_heartbeat: float = 0.0     # last heartbeat received from the leader
    last_heartbeat_sent: float = 0.0
    election_started_at: float = 0.0
    waiting_since: float = 0.0
    leader_reachable: bool = True
    peers: Dict[str, dict] = field(default_factory=dict)
    messages: List[dict] = field(default_factory=list)


class NodeService:
    """Single source of truth for this node's view of the cluster."""

    def __init__(self):
        self._lock = threading.RLock()
        self._state: Optional[NodeState] = None

    def init_node(
        self,
        node_id: str,
        priority: int,
        peers: List[str],
        peer_priorities: Optional[Dict[str, int]] = None,
    ) -> None:
        """Reset state for a (re)start.

        ``peer_priorities`` is what makes the Bully comparison meaningful; a peer
        with no known priority is treated as priority 0 and therefore ranked
        below every real node.
        """
        priorities = peer_priorities or {}
        with self._lock:
            self._state = NodeState(node_id=node_id, priority=priority)
            self._state.peers = {
                peer: {
                    "alive": True,
                    "last_seen": time.time(),
                    "priority": priorities.get(peer, 0),
                }
                for peer in peers
            }
            # A node with no peers is alone in the cluster: it owns the role.
            if not peers:
                self._state.role = "leader"
                self._state.leader_id = node_id
                self._state.leader_priority = priority
                self._state.term = 1
                self._state.election_state = "stable"

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def _require(self) -> NodeState:
        if self._state is None:
            raise RuntimeError("NodeService is not initialized")
        return self._state

    def snapshot(self) -> dict:
        with self._lock:
            return asdict(self._require())

    def node_id(self) -> str:
        with self._lock:
            return self._require().node_id

    def priority(self) -> int:
        with self._lock:
            return self._require().priority

    def peers(self) -> Dict[str, dict]:
        with self._lock:
            return {key: dict(value) for key, value in self._require().peers.items()}

    def leader_id(self) -> Optional[str]:
        with self._lock:
            return self._require().leader_id

    def is_leader(self) -> bool:
        with self._lock:
            state = self._require()
            return state.role == "leader" and state.leader_id == state.node_id

    def set_role(
        self,
        role: str,
        leader_id: Optional[str],
        term: Optional[int] = None,
        leader_priority: Optional[int] = None,
    ) -> None:
        with self._lock:
            state = self._require()
            state.role = role
            state.leader_id = leader_id
            if term is not None:
                state.term = term
            if leader_priority is not None:
                state.leader_priority = leader_priority

    def set_term(self, term: int) -> None:
        with self._lock:
            self._require().term = term

    def set_election_state(self, value: str) -> None:
        with self._lock:
            state = self._require()
            state.election_state = value
            if value == "electing":
                state.election_started_at = time.time()
            if value == "waiting":
                state.waiting_since = time.time()

    def election_age(self) -> float:
        with self._lock:
            started = self._require().election_started_at
            return float("inf") if started <= 0 else time.time() - started

    def waiting_age(self) -> float:
        with self._lock:
            since = self._require().waiting_since
            return float("inf") if since <= 0 else time.time() - since

    def record_heartbeat(self, now: Optional[float] = None) -> None:
        with self._lock:
            state = self._require()
            moment = now if now is not None else time.time()
            state.last_heartbeat = moment
            state.last_heartbeat_sent = moment
            state.leader_reachable = True

    def leader_age(self) -> float:
        with self._lock:
            state = self._require()
            if state.last_heartbeat <= 0:
                return float("inf")
            return time.time() - state.last_heartbeat

    def mark_peer(self, peer: str, alive: bool, priority: Optional[int] = None) -> None:
        with self._lock:
            state = self._require()
            entry = state.peers.setdefault(
                peer, {"alive": True, "last_seen": time.time(), "priority": priority or 0}
            )
            entry["alive"] = alive
            if alive:
                entry["last_seen"] = time.time()
            if priority is not None:
                entry["priority"] = priority

    def log_message(self, kind: str, sender: str, recipient: str, detail: str = "") -> None:
        with self._lock:
            state = self._require()
            state.messages.append(
                {
                    "kind": kind,
                    "sender": sender,
                    "recipient": recipient,
                    "detail": detail,
                    "term": state.term,
                    "at": time.time(),
                }
            )
            del state.messages[:-50]

    def messages(self) -> List[dict]:
        with self._lock:
            return list(reversed(self._require().messages))


node_service = NodeService()