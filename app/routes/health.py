"""Health and readiness endpoints used by Docker health checks."""

from flask import Blueprint, jsonify

from app.services.node_service import node_service
from app.services.s3_service import S3Service

health_bp = Blueprint("health", __name__)


@health_bp.get("/healthz")
def healthz():
    state = node_service.snapshot()
    return jsonify(
        {
            "status": "ok",
            "node_id": state["node_id"],
            "role": state["role"],
            "leader_id": state["leader_id"],
            "election_state": state["election_state"],
        }
    )


@health_bp.get("/readyz")
def readyz():
    """Readiness includes a real S3 reachability probe."""
    storage = S3Service().health()
    healthy = storage.get("connected", False)
    return (
        jsonify(
            {
                "status": "ready" if healthy else "degraded",
                "node_id": node_service.node_id(),
                "storage": storage,
            }
        ),
        200 if healthy else 503,
    )