"""Heartbeat supervision: liveness detection and unattended re-election.

Two background loops run inside the single application process:

* the leader posts ``/internal/heartbeat`` to every peer every
  ``HEARTBEAT_INTERVAL_SECONDS``;
* every node checks how long it has been since the last heartbeat and, after
  ``FAILURE_TIMEOUT_SECONDS`` of silence from a leader that is not itself, runs
  the same election code the manual endpoint uses.

Two recovery paths exist because an election can fail in two ways:

* ``_recover_stalled_election`` re-runs a contest that exceeded
  ``ELECTION_TIMEOUT_SECONDS`` (the winner died mid-contest);
* a node waiting for a coordinator that never arrives re-checks its peers on the
  next tick and elects if nobody outranks it.

At boot a node synchronises with any reachable peer first, so a restarting node
adopts the current term instead of starting a fresh contest it might win.
"""

from __future__ import annotations

import logging
import threading
import time

import requests

from app.config import Config
from app.distributed import bully
from app.distributed.node import node_state

logger = logging.getLogger(__name__)


class HeartbeatService:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._started = False

    # --- lifecycle ---

    def start(self) -> None:
        """Start the supervisor once per process. No peers means nothing to watch."""
        with self._lock:
            if self._started or not Config.PEERS:
                return
            self._started = True

        self.sync_with_peers()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="heartbeat-supervisor"
        )
        self._thread.start()
        logger.info(
            "Heartbeat supervisor started (interval=%ss, timeout=%ss, peers=%s)",
            Config.HEARTBEAT_INTERVAL,
            Config.FAILURE_TIMEOUT,
            Config.PEERS,
        )

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # --- boot synchronisation ---

    def sync_with_peers(self) -> None:
        """Adopt the newest term we can see before deciding anything ourselves."""
        best: dict | None = None
        for peer in node_state.peer_urls():
            payload = bully.fetch_status(peer)
            if payload and (best is None or payload.get("term", 0) > best.get("term", 0)):
                best = payload

        if not best:
            logger.info("No peer reachable at boot; node %s starts alone", node_state.node_id())
            return

        leader_id = best.get("leader_id")
        term = best.get("term", 0)
        leader_priority = best.get("leader_priority", 0) or 0

        if leader_id and leader_id == node_state.node_id():
            node_state.become_leader(term)
            node_state.log_message(
                "BOOT_SYNC", node_state.node_id(), "*", "peers report us as leader", term
            )
            return

        if leader_id:
            node_state.follow(leader_id, term, leader_priority)
            node_state.log_message(
                "BOOT_SYNC", node_state.node_id(), "*", f"adopted leader {leader_id}", term
            )
            logger.info(
                "Boot sync: node %s adopts %s as leader (term %s)",
                node_state.node_id(),
                leader_id,
                term,
            )

            if node_state.priority() > leader_priority:
                # Bully rule: an outranking node takes over. The hand-over goes
                # through a NEW term so the incumbent accepts a legitimate
                # successor instead of two nodes fighting over the same term.
                node_state.log_message(
                    "BOOT_TAKEOVER",
                    node_state.node_id(),
                    leader_id,
                    f"priority {node_state.priority()} outranks {leader_priority}",
                    term,
                )
                bully.run_election("higher-priority-boot", 0.0)
            return

        node_state.set_term(term)

    # --- main loop ---

    def _loop(self) -> None:
        # Small grace period so both containers finish booting before anyone
        # concludes the other is dead.
        time.sleep(min(Config.HEARTBEAT_INTERVAL, 2))

        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001 - the supervisor must never die
                logger.exception("Heartbeat tick failed: %s", exc)
            self._stop.wait(Config.HEARTBEAT_INTERVAL)

    def _tick(self) -> None:
        if node_state.is_leader():
            self._send_heartbeats()
        else:
            self._check_leader_liveness()
        self._recover_stalled_election()

    def _send_heartbeats(self) -> None:
        term = node_state.term()
        body = {
            "term": term,
            "leader_id": node_state.node_id(),
            "priority": node_state.priority(),
        }
        node_state.mark_heartbeat()

        for peer in node_state.peer_urls():
            try:
                response = requests.post(
                    f"{peer}/internal/heartbeat",
                    json=body,
                    timeout=bully.HTTP_TIMEOUT,
                    headers=bully.internal_headers(),
                )
                if response.status_code == 200:
                    node_state.mark_peer_seen(peer)
                node_state.log_message("HEARTBEAT", node_state.node_id(), peer, "sent", term)
            except (requests.RequestException, ValueError) as exc:
                logger.warning("Heartbeat -> %s failed: %s", peer, exc)
                node_state.mark_peer_dead(peer)

    def _check_leader_liveness(self) -> None:
        leader = node_state.leader_id()
        if not leader:
            node_state.log_message(
                "LEADER_UNKNOWN", node_state.node_id(), "*", "no coordinator known"
            )
            bully.run_election("no-leader", 0.0)
            return

        if leader == node_state.node_id():
            return

        if node_state.heartbeat_age() <= Config.FAILURE_TIMEOUT:
            return

        # Do not trust a silent clock alone: ask the peer once before declaring
        # failure, so one dropped heartbeat cannot trigger a false election.
        peer_payload = None
        for peer in node_state.peer_urls():
            payload = bully.fetch_status(peer)
            if payload and str(payload.get("node_id")) == str(leader):
                peer_payload = payload
                break

        if peer_payload and peer_payload.get("role") == "leader":
            node_state.mark_heartbeat()
            return

        node_state.log_message(
            "HEARTBEAT_TIMEOUT",
            leader,
            node_state.node_id(),
            f"no heartbeat for {node_state.heartbeat_age():.1f}s",
        )
        logger.warning(
            "Leader %s silent for %.1fs (timeout %ss); starting election",
            leader,
            node_state.heartbeat_age(),
            Config.FAILURE_TIMEOUT,
        )
        bully.run_election("heartbeat-timeout", 0.0)

    def _recover_stalled_election(self) -> None:
        state = node_state.election_state()
        if state == "electing" and node_state.election_age() > Config.ELECTION_TIMEOUT:
            node_state.log_message(
                "ELECTION_TIMEOUT", node_state.node_id(), "*", "contest did not converge"
            )
            logger.warning("Election stalled for %.1fs; retrying", node_state.election_age())
            bully.run_election("election-timeout", 0.0)
        elif state == "waiting" and node_state.waiting_age() > Config.ELECTION_TIMEOUT:
            node_state.log_message(
                "ELECTION_TIMEOUT", node_state.node_id(), "*", "no coordinator announced"
            )
            bully.run_election("waiting-timeout", 0.0)


heartbeat_service = HeartbeatService()

__all__ = ["HeartbeatService", "heartbeat_service"]