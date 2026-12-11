"""Cluster endpoints: status, leader, manual election and node-to-node messages."""

import logging
import time

from flask import Blueprint, current_app, jsonify, request

from app.services import election_service
from app.services.node_service import node_service
from app.utils.json_safe import finite_or_none
from app.utils.security import internal_only

logger = logging.getLogger(__name__)

cluster_bp = Blueprint("cluster", __name__)


def _node_payload() -> list[dict]:
    """Local node first, then peers with their *locally known* priority."""
    state = node_service.snapshot()
    local = {
        "node_id": state["node_id"],
        "priority": state["priority"],
        "role": state["role"],
        "alive": True,
        "is_local": True,
        # Infinite age (no beat yet) must not become the invalid JSON token
        # `Infinity`; null is the honest spelling and the client shows a dash.
        "heartbeat_age_seconds": finite_or_none(node_service.leader_age(), 3),
    }
    peers = [
        {
            "node_id": peer,
            "priority": info.get("priority"),
            "alive": bool(info.get("alive", True)),
            "is_local": False,
            "last_seen": info.get("last_seen"),
        }
        for peer, info in sorted(state["peers"].items(), key=lambda kv: kv[1].get("priority", 0), reverse=True)
    ]
    return [local, *peers]


@cluster_bp.get("/node/status")
def node_status():
    state = node_service.snapshot()
    return jsonify(
        {
            "node_id": state["node_id"],
            "priority": state["priority"],
            "role": state["role"],
            "leader_id": state["leader_id"],
            "term": state["term"],
            "election_state": state["election_state"],
            "heartbeat_age_seconds": finite_or_none(node_service.leader_age(), 3),
            "is_leader": node_service.is_leader(),
            "peers": state["peers"],
        }
    )


@cluster_bp.get("/cluster/status")
def cluster_status():
    state = node_service.snapshot()
    settings = current_app.config
    return jsonify(
        {
            "observer": state["node_id"],
            "leader_id": state["leader_id"],
            "term": state["term"],
            "election_state": state["election_state"],
            "heartbeat_interval_seconds": settings.get("HEARTBEAT_INTERVAL"),
            "failure_timeout_seconds": settings.get("FAILURE_TIMEOUT"),
            "election_timeout_seconds": settings.get("ELECTION_TIMEOUT"),
            "nodes": _node_payload(),
            "messages": node_service.messages(),
        }
    )


@cluster_bp.get("/leader")
def leader():
    state = node_service.snapshot()
    return jsonify(
        {
            "leader_id": state["leader_id"],
            "term": state["term"],
            "is_local_node": state["leader_id"] == state["node_id"],
            "priority": state["priority"],
        }
    )


@cluster_bp.post("/election/start")
def start_election():
    """Manual Bully election.

    Waits briefly so the caller receives the converged coordinator rather than
    the transient ``waiting`` state; automatic failover does not depend on this
    endpoint at all.
    """
    if not node_service.snapshot()["peers"]:
        return jsonify({"error": "no_peers", "detail": "Single-node mode; election is trivial."}), 400

    result = election_service.run_election(
        "manual",
        wait_for_coordinator=current_app.config.get("ELECTION_TIMEOUT", 6) + 1,
    )
    body = {
        "status": "completed" if result["election_state"] == "stable" else "pending",
        "leader_id": result["leader_id"],
        "term": result["term"],
        "election_state": result["election_state"],
        "result": result,
    }
    return jsonify(body), (200 if body["status"] == "completed" else 202)


# --- Internal node-to-node endpoints (never public) -------------------------


@cluster_bp.post("/internal/election")
@internal_only
def internal_election():
    payload = request.get_json(silent=True) or {}
    try:
        priority = int(payload.get("priority", 0))
        term = int(payload.get("term", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_payload"}), 400

    reply = election_service.handle_election(
        candidate=str(payload.get("candidate", "unknown")),
        payload_priority=priority,
        term=term,
    )
    return jsonify(reply)


@cluster_bp.post("/internal/ok")
@internal_only
def internal_ok():
    payload = request.get_json(silent=True) or {}
    node_service.log_message("OK", str(payload.get("from", "peer")), node_service.node_id(), "acknowledged")
    return jsonify({"received": True, "at": time.time()})


@cluster_bp.post("/internal/coordinator")
@internal_only
def internal_coordinator():
    payload = request.get_json(silent=True) or {}
    try:
        term = int(payload.get("term", 0))
        priority = int(payload.get("priority", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_payload"}), 400

    reply = election_service.handle_coordinator(
        term=term,
        leader_id=str(payload.get("leader_id", "")),
        priority=priority,
    )
    return jsonify(reply)


@cluster_bp.post("/internal/heartbeat")
@internal_only
def internal_heartbeat():
    payload = request.get_json(silent=True) or {}
    try:
        term = int(payload.get("term", 0))
        priority = int(payload.get("priority", 0))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_payload"}), 400

    reply = election_service.handle_heartbeat(
        term=term,
        leader_id=str(payload.get("leader_id", "")),
        priority=priority,
    )
    return jsonify(reply)