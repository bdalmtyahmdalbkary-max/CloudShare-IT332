"""Heartbeat supervision and unattended failover.

Two background threads:

* **leader loop** — while this node is the coordinator it POSTs
  ``/internal/heartbeat`` to every peer each interval, which is what makes
  failure *detectable* by the follower.
* **follower loop** — compares the last accepted heartbeat against
  ``FAILURE_TIMEOUT``; once exceeded it starts a Bully election with no operator
  involvement. It also recovers stalled elections, so the survivor cannot be
  stranded in ``waiting``.

Before the loops start, a one-shot **boot sync** asks each peer for its term.
That closes the dangerous window where a restarted high-priority node would
otherwise declare itself leader while a newer coordinator already exists.

Timing discipline: the timeout is at least twice the interval, so one delayed
packet cannot trigger a false election. A timeout is a *suspicion*, not proof of
death — a crash and a network freeze look identical from here.
"""

import logging
import threading
import time

from app.config import Config
from app.services import election_service
from app.services.node_service import node_service

logger = logging.getLogger(__name__)


class HeartbeatService:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last_election_at = 0.0
        self._started_at = 0.0

    def start(self) -> None:
        if not Config.PEERS:
            logger.info("No peers configured; heartbeat supervisor disabled (single-node mode).")
            return
        if self._threads and any(thread.is_alive() for thread in self._threads):
            logger.info("Heartbeat supervisor already running.")
            return

        self._stop.clear()
        self._sync_with_peers()
        self._started_at = time.time()

        for target, name in (
            (self._leader_loop, "heartbeat-leader"),
            (self._follower_loop, "heartbeat-follower"),
        ):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        logger.info(
            "Heartbeat supervision started (interval=%ss, timeout=%ss, peers=%s)",
            Config.HEARTBEAT_INTERVAL,
            Config.FAILURE_TIMEOUT,
            Config.PEERS,
        )

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads.clear()

    # -- boot synchronisation ------------------------------------------------

    def _sync_with_peers(self) -> None:
        """Adopt a peer's newer term before this node claims anything.

        A restarted container starts with term 0 and no leader. If a healthy
        coordinator is already at term 3, adopting it here prevents the restart
        from briefly declaring itself leader.
        """
        local = node_service.snapshot()
        best_term = local["term"]
        best_leader = local["leader_id"]

        for peer in Config.PEERS:
            data = election_service.fetch_status(peer)
            if not data:
                continue
            peer_term = int(data.get("term", 0) or 0)
            peer_leader = data.get("leader_id")
            if peer_leader and peer_term > best_term:
                best_term, best_leader = peer_term, peer_leader

        if best_leader and best_term > local["term"]:
            priority = Config.PEER_PRIORITIES.get(best_leader, 0)
            result = election_service.handle_coordinator(best_term, best_leader, priority)
            if result.get("accepted"):
                logger.info("Boot sync adopted leader %s at term %s", best_leader, best_term)

    # -- leader side ---------------------------------------------------------

    def _leader_loop(self) -> None:
        while not self._stop.is_set():
            try:
                if node_service.is_leader():
                    state = node_service.snapshot()
                    node_service.record_heartbeat()
                    for peer in state["peers"]:
                        election_service.send(
                            peer,
                            "/internal/heartbeat",
                            {
                                "term": state["term"],
                                "leader_id": state["node_id"],
                                "priority": state["priority"],
                            },
                        )
                    node_service.log_message(
                        "HEARTBEAT", state["node_id"], "*", f"term {state['term']} broadcast"
                    )
            except Exception as exc:  # noqa: BLE001 - the supervisor must never die
                logger.error("Leader heartbeat loop error: %s", exc)
            self._stop.wait(Config.HEARTBEAT_INTERVAL)

    # -- follower side -------------------------------------------------------

    def _recover_stalled_election(self) -> bool:
        """Abandon an election that cannot converge. Returns True when it did."""
        state = node_service.snapshot()
        election_state = state["election_state"]

        if election_state == "electing" and node_service.election_age() > Config.ELECTION_TIMEOUT:
            node_service.set_election_state("idle")
            node_service.log_message("ELECTION_TIMEOUT", state["node_id"], "*", "contest did not converge")
            return True

        if election_state == "waiting" and node_service.waiting_age() > Config.ELECTION_TIMEOUT:
            node_service.set_election_state("idle")
            node_service.log_message(
                "ELECTION_TIMEOUT",
                state["node_id"],
                state["leader_id"] or "?",
                "no coordinator announced; retrying",
            )
            return True

        return False

    def _follower_loop(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(Config.HEARTBEAT_INTERVAL)
            try:
                if node_service.is_leader():
                    continue

                if self._recover_stalled_election():
                    continue

                state = node_service.snapshot()
                if state["election_state"] not in {"idle", "stable"}:
                    continue

                # Boot grace: give the peer a chance to answer before concluding
                # the cluster is leaderless.
                if time.time() - self._started_at < Config.FAILURE_TIMEOUT:
                    continue

                has_leader = bool(state["leader_id"])
                age = node_service.leader_age()

                if has_leader and age <= Config.FAILURE_TIMEOUT:
                    continue

                now = time.time()
                if now - self._last_election_at < Config.FAILURE_TIMEOUT:
                    continue  # debounce: never fork an election every interval
                self._last_election_at = now

                if has_leader:
                    node_service.log_message(
                        "HEARTBEAT_TIMEOUT",
                        state["node_id"],
                        state["leader_id"],
                        f"{age:.1f}s since last heartbeat (timeout {Config.FAILURE_TIMEOUT}s)",
                    )
                    logger.warning("Leader heartbeat stale for %.1fs; starting Bully election", age)
                else:
                    node_service.log_message(
                        "LEADER_UNKNOWN", state["node_id"], "*", "no coordinator known; starting Bully election"
                    )

                election_service.run_election("heartbeat-timeout")

            except Exception as exc:  # noqa: BLE001 - the supervisor must never die
                logger.error("Follower heartbeat loop error: %s", exc)
                node_service.set_election_state("idle")


heartbeat_service = HeartbeatService()