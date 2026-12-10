"""Node identity and cluster membership state.

Single source of truth for "who am I" and "who leads" inside one process. Every
attribute is guarded by one re-entrant lock, because Gunicorn serves uploads and
heartbeats on several threads at once.

Peers are keyed by base URL and each carries its configured priority. A missing
priority would compare as ``0`` and make every node elect itself, which is why
``Settings.validate()`` rejects that configuration outright.
"""

from __future__ import annotations

import threading
import time
from collections import deque

MESSAGE_BACKLOG = 250

# Frames that explain a state change are never the first to be evicted; the
# periodic HEARTBEAT traffic would otherwise push an outage out of the log.
CRITICAL_KINDS = frozenset(
    {
        "ELECTION",
        "COORDINATOR",
        "HEARTBEAT_TIMEOUT",
        "ELECTION_TIMEOUT",
        "LEADER_UNKNOWN",
        "BOOT",
        "BOOT_SYNC",
        "BOOT_TAKEOVER",
        "REJECT",
        "RECOVERED",
    }
)


class NodeState:
    ROLE_LEADER = "leader"
    ROLE_FOLLOWER = "follower"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._node_id = "1"
        self._priority = 10
        self._peers: dict[str, dict] = {}
        self._peer_ids: dict[str, str] = {}
        self._role = self.ROLE_FOLLOWER
        self._leader_id: str | None = None
        self._leader_priority = 0
        self._term = 0
        self._election_state = "stable"  # stable | electing | waiting
        self._started_at = time.time()
        self._last_heartbeat = 0.0
        self._election_started_at = 0.0
        self._waiting_since = 0.0
        self._leader_changed_at = 0.0
        self._messages: deque[dict] = deque(maxlen=MESSAGE_BACKLOG)
        self._request_count = 0
        self._upload_count = 0

    # --- lifecycle ---

    def init(
        self,
        node_id: str,
        priority: int,
        peers: list[str],
        peer_priorities: dict[str, int],
    ) -> None:
        with self._lock:
            self._node_id = str(node_id)
            self._priority = int(priority)
            self._peers = {
                peer: {
                    "priority": peer_priorities.get(peer),
                    "alive": True,
                    "last_seen": 0.0,
                }
                for peer in peers
            }
            self._peer_ids = {}
            single = not peers
            self._role = self.ROLE_LEADER if single else self.ROLE_FOLLOWER
            self._leader_id = self._node_id if single else None
            self._leader_priority = self._priority if single else 0
            self._term = 0
            self._election_state = "stable"
            self._last_heartbeat = time.time()
            self._leader_changed_at = time.time()
            self._messages.clear()

    # --- identity ---

    def node_id(self) -> str:
        with self._lock:
            return self._node_id

    def priority(self) -> int:
        with self._lock:
            return self._priority

    def peer_urls(self) -> list[str]:
        with self._lock:
            return list(self._peers)

    def peer_priority(self, peer: str) -> int | None:
        with self._lock:
            return self._peers.get(peer, {}).get("priority")

    def is_single_node(self) -> bool:
        with self._lock:
            return not self._peers

    # --- leadership ---

    def term(self) -> int:
        with self._lock:
            return self._term

    def next_term(self) -> int:
        with self._lock:
            self._term += 1
            return self._term

    def set_term(self, term: int) -> None:
        with self._lock:
            self._term = max(self._term, int(term))

    def leader_id(self) -> str | None:
        with self._lock:
            return self._leader_id

    def leader_priority(self) -> int:
        with self._lock:
            return self._leader_priority

    def is_leader(self) -> bool:
        with self._lock:
            return self._role == self.ROLE_LEADER and self._leader_id == self._node_id

    def become_leader(self, term: int) -> None:
        with self._lock:
            changed = self._leader_id != self._node_id
            self._role = self.ROLE_LEADER
            self._leader_id = self._node_id
            self._leader_priority = self._priority
            self._term = max(self._term, int(term))
            self._election_state = "stable"
            self._last_heartbeat = time.time()
            if changed:
                self._leader_changed_at = time.time()

    def follow(self, leader_id: str, term: int, leader_priority: int = 0) -> None:
        with self._lock:
            if leader_id == self._node_id:
                # A stale announcement must not demote us into following ourselves.
                self._role = self.ROLE_LEADER
            else:
                self._role = self.ROLE_FOLLOWER
            if self._leader_id != leader_id:
                self._leader_changed_at = time.time()
            self._leader_id = leader_id
            self._leader_priority = int(leader_priority)
            self._term = max(self._term, int(term))
            self._election_state = "stable"

    def election_state(self) -> str:
        with self._lock:
            return self._election_state

    def set_election_state(self, state: str) -> None:
        with self._lock:
            now = time.time()
            if state == "electing" and self._election_state != "electing":
                self._election_started_at = now
            if state == "waiting" and self._election_state != "waiting":
                self._waiting_since = now
            self._election_state = state

    def election_age(self) -> float:
        with self._lock:
            if not self._election_started_at:
                return 0.0
            return time.time() - self._election_started_at

    def waiting_age(self) -> float:
        with self._lock:
            if not self._waiting_since:
                return 0.0
            return time.time() - self._waiting_since

    def leader_changed_ago(self) -> float:
        with self._lock:
            if not self._leader_changed_at:
                return 0.0
            return time.time() - self._leader_changed_at

    # --- liveness ---

    def mark_heartbeat(self) -> None:
        with self._lock:
            self._last_heartbeat = time.time()

    def heartbeat_age(self) -> float:
        with self._lock:
            if not self._last_heartbeat:
                return 0.0
            return time.time() - self._last_heartbeat

    def register_peer_identity(self, peer: str, node_id: str | None) -> None:
        """Remember which node ID answered on a peer URL.

        Internal frames identify the sender by node ID only (``leader_id``,
        ``candidate``). Without this map those frames would be recorded under a
        key like ``"2"``, creating a phantom member that inflates the cluster
        size and skews the Split Brain warning.
        """
        if not node_id:
            return
        with self._lock:
            self._peer_ids[str(node_id)] = peer

    def resolve_peer(self, peer_or_id: str) -> str | None:
        """Return the configured peer URL for a URL or a bare node ID."""
        with self._lock:
            if peer_or_id in self._peers:
                return peer_or_id
            return self._peer_ids.get(str(peer_or_id))

    def mark_peer_seen(
        self, peer: str, priority: int | None = None, node_id: str | None = None
    ) -> bool:
        """Record that a peer answered. Returns False for an unknown identity."""
        with self._lock:
            key = self.resolve_peer(peer)
            if key is None:
                # A frame identifies its sender by node ID. With a single
                # configured peer there is exactly one candidate, so the mapping
                # is unambiguous; with more peers we refuse to guess and keep the
                # membership table equal to the PEERS configuration.
                if len(self._peers) == 1:
                    key = next(iter(self._peers))
                    if node_id:
                        self._peer_ids[str(node_id)] = key
                    else:
                        self._peer_ids[str(peer)] = key
                else:
                    return False
            if node_id:
                self._peer_ids[str(node_id)] = key
            entry = self._peers.setdefault(
                key, {"priority": None, "alive": True, "last_seen": 0.0}
            )
            was_dead = not entry.get("alive", True)
            entry["alive"] = True
            entry["last_seen"] = time.time()
            # Adopt a reported priority only when we have none configured, so a
            # misconfigured peer cannot rewrite our own membership table.
            if priority is not None and entry.get("priority") is None:
                entry["priority"] = int(priority)
            if was_dead:
                self._append(
                    {
                        "kind": "RECOVERED",
                        "sender": peer,
                        "recipient": self._node_id,
                        "detail": "peer reachable again",
                        "term": self._term,
                        "at": time.time(),
                    }
                )

    def mark_peer_dead(self, peer: str) -> None:
        with self._lock:
            if peer in self._peers:
                self._peers[peer]["alive"] = False

    def peer_is_alive(self, peer: str) -> bool:
        with self._lock:
            return bool(self._peers.get(peer, {}).get("alive", False))

    def alive_peers(self) -> list[str]:
        with self._lock:
            return [peer for peer, info in self._peers.items() if info.get("alive", True)]

    def peers_snapshot(self) -> dict:
        with self._lock:
            return {peer: dict(info) for peer, info in self._peers.items()}

    # --- observability ---

    def log_message(
        self,
        kind: str,
        sender: str,
        recipient: str,
        detail: str = "",
        term: int | None = None,
    ) -> None:
        with self._lock:
            if len(self._messages) >= MESSAGE_BACKLOG:
                self._evict_one()
            self._append(
                {
                    "kind": kind,
                    "sender": sender,
                    "recipient": recipient,
                    "detail": detail,
                    "term": self._term if term is None else term,
                    "at": time.time(),
                }
            )

    def _append(self, frame: dict) -> None:
        """Caller already holds the lock."""
        self._messages.appendleft(frame)

    def _evict_one(self) -> None:
        """Drop the oldest routine frame; evict a critical one only if forced."""
        for frame in self._messages:
            if frame.get("kind") not in CRITICAL_KINDS:
                self._messages.remove(frame)
                return
        self._messages.pop()

    def messages(self, limit: int = 20) -> list[dict]:
        with self._lock:
            return list(self._messages)[:limit]

    def count_request(self) -> None:
        with self._lock:
            self._request_count += 1

    def count_upload(self) -> None:
        with self._lock:
            self._upload_count += 1

    def counters(self) -> dict:
        with self._lock:
            return {
                "requests_handled": self._request_count,
                "uploads_handled": self._upload_count,
                "uptime_seconds": int(time.time() - self._started_at),
            }

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "node_id": self._node_id,
                "priority": self._priority,
                "role": self._role,
                "leader_id": self._leader_id,
                "leader_priority": self._leader_priority,
                "term": self._term,
                "election_state": self._election_state,
                "heartbeat_age_seconds": round(
                    (time.time() - self._last_heartbeat) if self._last_heartbeat else 0.0, 3
                ),
                "election_age_seconds": round(
                    (time.time() - self._election_started_at) if self._election_started_at else 0.0,
                    3,
                ),
                "leader_changed_ago_seconds": round(
                    (time.time() - self._leader_changed_at) if self._leader_changed_at else 0.0,
                    3,
                ),
                "peers": {peer: dict(info) for peer, info in self._peers.items()},
                "is_leader": self._role == self.ROLE_LEADER and self._leader_id == self._node_id,
                "counters": {
                    "requests_handled": self._request_count,
                    "uploads_handled": self._upload_count,
                    "uptime_seconds": int(time.time() - self._started_at),
                },
            }


node_state = NodeState()

__all__ = ["NodeState", "node_state", "MESSAGE_BACKLOG"]