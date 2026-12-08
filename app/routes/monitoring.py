"""Cluster and monitoring API, plus the internal node-to-node endpoints.

Public routes report what the cluster actually observed. Internal routes are the
transport for the Bully algorithm and the heartbeat supervisor. That split is the
security boundary: everything under ``/internal/`` requires the cluster token,
may be restricted by source address and is refused outright by Nginx.
"""

from __future__ import annotations

import logging
import time

from flask import Blueprint, jsonify, request

from app.config import Config
from app.distributed import bully, leader_manager
from app.distributed.heartbeat import heartbeat_service
from app.distributed.node import node_state
from app.services.document_service import document_service
from app.services.s3_service import DocumentNotFound, StorageUnavailable
from app.utils.security import admin_only, internal_only, operator_token_hint

logger = logging.getLogger(__name__)

monitoring_bp = Blueprint("monitoring", __name__)


def _int_field(payload: dict, name: str, default: int = 0) -> int:
    try:
        return int(payload.get(name, default))
    except (TypeError, ValueError):
        raise ValueError(f"'{name}' must be an integer")


# --- public monitoring ---------------------------------------------------


@monitoring_bp.get("/api/health")
def health():
    """Liveness for Docker health checks. Never touches object storage."""
    snapshot = node_state.snapshot()
    return jsonify(
        {
            "status": "ok",
            "node_id": snapshot["node_id"],
            "role": snapshot["role"],
            "leader_id": snapshot["leader_id"],
            "election_state": snapshot["election_state"],
            "uptime_seconds": snapshot["counters"]["uptime_seconds"],
        }
    )


@monitoring_bp.get("/api/ready")
def ready():
    """Readiness including a real storage reachability probe."""
    storage = leader_manager.storage_view()
    healthy = bool(storage.get("connected"))
    return (
        jsonify(
            {
                "status": "ready" if healthy else "degraded",
                "node_id": node_state.node_id(),
                "storage": storage,
            }
        ),
        200 if healthy else 503,
    )


@monitoring_bp.get("/api/node/status")
def node_status():
    return jsonify(leader_manager.local_node_view())


@monitoring_bp.get("/api/cluster/status")
def cluster_status():
    return jsonify(leader_manager.cluster_view())


@monitoring_bp.get("/api/leader")
def leader():
    snapshot = node_state.snapshot()
    return jsonify(
        {
            "leader_id": snapshot["leader_id"],
            "leader_priority": snapshot["leader_priority"],
            "term": snapshot["term"],
            "is_local_node": snapshot["leader_id"] == snapshot["node_id"],
            "election_state": snapshot["election_state"],
            "node_id": snapshot["node_id"],
            "priority": snapshot["priority"],
        }
    )


@monitoring_bp.get("/api/monitoring")
def monitoring_snapshot():
    """Everything the monitoring page needs in one round trip."""
    cluster = leader_manager.cluster_view()
    storage = leader_manager.storage_view()

    try:
        summary = document_service.summary()
    except StorageUnavailable as exc:
        logger.warning("Stats unavailable for monitoring page: %s", exc.detail)
        summary = {
            "total_documents": 0,
            "uploaded_today": 0,
            "total_bytes": 0,
            "total_display": "0 B",
            "categories": {},
            "extensions": {},
            "largest_document": None,
        }

    return jsonify(
        {
            "success": True,
            "status": leader_manager.status_label(cluster, storage),
            "cluster": cluster,
            "storage": storage,
            "summary": summary,
            "activity": document_service.recent_activity(8),
            "messages": node_state.messages(30),
            "heartbeat": {
                "running": heartbeat_service.running(),
                "interval_seconds": Config.HEARTBEAT_INTERVAL,
                "failure_timeout_seconds": Config.FAILURE_TIMEOUT,
                "election_timeout_seconds": Config.ELECTION_TIMEOUT,
            },
            "counters": node_state.counters(),
            "watched_at": time.time(),
        }
    )


@monitoring_bp.post("/api/election/start")
@admin_only
def start_election():
    """Run a Bully election on demand.

    Automatic failover never depends on this route, but it lets an operator
    demonstrate the algorithm without killing a container. It is an operator
    action, so it requires the operator token.
    """
    if node_state.is_single_node():
        return (
            jsonify(
                {
                    "success": False,
                    "error": "no_peers",
                    "message": "Single-node mode; an election would be trivial.",
                }
            ),
            400,
        )

    result = bully.run_election("manual", wait_for_coordinator=Config.ELECTION_TIMEOUT + 1)
    converged = result["election_state"] == "stable"
    return (
        jsonify(
            {
                "success": converged,
                "status": "completed" if converged else "pending",
                "leader_id": result["leader_id"],
                "term": result["term"],
                "election_state": result["election_state"],
                "result": result,
            }
        ),
        200 if converged else 202,
    )


@monitoring_bp.get("/api/messages")
def messages():
    try:
        limit = max(1, min(int(request.args.get("limit", 20)), 200))
    except ValueError:
        limit = 20
    return jsonify({"messages": node_state.messages(limit)})


# --- internal frames -----------------------------------------------------


@monitoring_bp.post("/internal/heartbeat")
@internal_only
def internal_heartbeat():
    payload = request.get_json(silent=True) or {}
    try:
        term = _int_field(payload, "term")
        priority = _int_field(payload, "priority")
    except ValueError as exc:
        return jsonify({"error": "invalid_payload", "message": str(exc)}), 400
    return jsonify(
        bully.handle_heartbeat(
            term=term, leader_id=str(payload.get("leader_id", "")), priority=priority
        )
    )


@monitoring_bp.post("/internal/election")
@internal_only
def internal_election():
    payload = request.get_json(silent=True) or {}
    try:
        term = _int_field(payload, "term")
        priority = _int_field(payload, "priority")
    except ValueError as exc:
        return jsonify({"error": "invalid_payload", "message": str(exc)}), 400
    reply = bully.handle_election(
        candidate=str(payload.get("candidate", "unknown")),
        payload_priority=priority,
        term=term,
    )
    return jsonify(reply)


@monitoring_bp.post("/internal/coordinator")
@internal_only
def internal_coordinator():
    payload = request.get_json(silent=True) or {}
    try:
        term = _int_field(payload, "term")
        priority = _int_field(payload, "priority")
    except ValueError as exc:
        return jsonify({"error": "invalid_payload", "message": str(exc)}), 400
    return jsonify(
        bully.handle_coordinator(
            term=term,
            leader_id=str(payload.get("leader_id", "")),
            priority=priority,
        )
    )


# --- operator helpers ----------------------------------------------------


@monitoring_bp.post("/api/admin/seed")
@admin_only
def seed_archive():
    """Populate an empty archive with genuine sample documents.

    Real bytes, real metadata, real links — never mocks. It refuses to run when
    documents already exist, so it cannot duplicate or overwrite user data.
    """
    try:
        created = document_service.seed_if_empty(node_id=node_state.node_id())
    except StorageUnavailable as exc:
        logger.error("Seed failed: %s", exc.detail)
        return (
            jsonify(
                {
                    "success": False,
                    "error": "storage_unavailable",
                    "reason": exc.reason,
                    "message": "Cannot seed without storage access.",
                }
            ),
            503,
        )

    return jsonify(
        {
            "success": True,
            "created": created,
            "message": (
                f"Created {created} sample documents"
                if created
                else "Archive already has documents"
            ),
        }
    )


@monitoring_bp.get("/api/admin/check/<doc_id>")
@admin_only
def check_document(doc_id: str):
    """Second, independent existence proof used by the demonstration script."""
    from app.utils.validators import ValidationError

    try:
        result = document_service.verify_object(doc_id)
    except ValidationError as exc:
        return jsonify({"success": False, "error": "invalid_id", "message": exc.message}), exc.status_code
    except DocumentNotFound:
        return jsonify({"success": False, "error": "not_found", "message": "No such document."}), 404
    except StorageUnavailable as exc:
        return (
            jsonify(
                {
                    "success": False,
                    "error": "storage_unavailable",
                    "reason": exc.reason,
                    "message": "Could not verify the object.",
                }
            ),
            503,
        )
    return jsonify({"success": True, **result})


@monitoring_bp.get("/api/admin/token-help")
def token_help():
    """Non-secret explanation of how to authenticate an operator call."""
    return jsonify({"authenticated": False, "hint": operator_token_hint()})