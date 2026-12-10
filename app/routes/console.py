"""Demo console: server-rendered page plus two aggregate JSON endpoints.

The page is served by the same Flask process that answers `/upload` and the
cluster endpoints, so the browser talks to its own origin. That removes CORS,
a second build pipeline and an extra container from the deliverable — one image,
one port mapping, and the console always inspects the node it is loaded from.

``/api/state`` is the single call the page polls. It merges this node's view with
each reachable peer's view, so the console can show agreement *and* disagreement
(split-brain), instead of only echoing one node's opinion.
"""

import logging
import time
from typing import Optional

import requests
from flask import Blueprint, current_app, jsonify, render_template, request

from app.services import election_service, upload_registry
from app.services.node_service import node_service
from app.services.s3_service import S3Service, StorageUnavailable
from app.utils.json_safe import finite_or_none

logger = logging.getLogger(__name__)

console_bp = Blueprint("console", __name__)

STORAGE_CACHE_SECONDS = 15
_storage_cache: dict = {"at": 0.0, "value": None}


def _settings() -> dict:
    """Read the *active* app configuration, not the module-level import.

    ``Config`` is evaluated once at import from the environment. A test, a lab
    profile or a future per-node override would then be invisible to this
    blueprint, and the console would confidently display another deployment's
    bucket name. Always read through the running app.
    """
    return current_app.config


def _peer_snapshot(peer: str) -> Optional[dict]:
    """Ask a peer for its own view. Failure is information, not an error."""
    token = _settings().get("INTERNAL_TOKEN") or ""
    headers = {"X-Internal-Token": token} if token else {}
    try:
        response = requests.get(
            f"{election_service.peer_url(peer)}/node/status",
            headers=headers,
            timeout=1.2,
        )
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError):
        return None
    return {
        "node_id": data.get("node_id"),
        "priority": data.get("priority"),
        "role": data.get("role"),
        "leader_id": data.get("leader_id"),
        "term": data.get("term"),
        "election_state": data.get("election_state"),
        "reachable": True,
        "peer_key": peer,
    }


def _storage_view(force: bool = False) -> dict:
    """Cached readiness. A wedged endpoint must not slow every console poll."""
    now = time.time()
    cached = _storage_cache["value"]
    if not force and cached is not None and now - _storage_cache["at"] < STORAGE_CACHE_SECONDS:
        return {**cached, "cached": True}

    settings = _settings()
    try:
        value = S3Service().health()
    except StorageUnavailable as exc:
        value = {
            "connected": False,
            "bucket": settings.get("S3_BUCKET", ""),
            "endpoint": settings.get("S3_ENDPOINT_URL") or "aws",
            "reason": exc.reason,
            "credential_source": "unavailable",
        }
    _storage_cache["at"] = now
    _storage_cache["value"] = value
    return {**value, "cached": False}


def _cluster_view() -> dict:
    state = node_service.snapshot()
    local = {
        "node_id": state["node_id"],
        "priority": state["priority"],
        "role": state["role"],
        "leader_id": state["leader_id"],
        "term": state["term"],
        "election_state": state["election_state"],
        "reachable": True,
        "is_local": True,
        # A node that has never recorded a heartbeat has an infinite age, which
        # is not valid JSON. "No measurement yet" is spelled null.
        "heartbeat_age_seconds": finite_or_none(node_service.leader_age(), 2),
        "peer_key": None,
    }
    peers = []
    for peer in state["peers"]:
        snapshot = _peer_snapshot(peer) or {
            "node_id": peer,
            "priority": state["peers"][peer].get("priority"),
            "role": "unreachable",
            "leader_id": None,
            "term": None,
            "election_state": "unknown",
            "reachable": False,
            "peer_key": peer,
        }
        snapshot["is_local"] = False
        peers.append(snapshot)

    reachable_terms = {local["term"], *(p["term"] for p in peers if p["reachable"])}
    opinions = {local["leader_id"], *(p["leader_id"] for p in peers if p["reachable"])}
    return {
        "local": local,
        "peers": peers,
        "nodes": [local, *peers],
        # Two different leaders believed at the same term is split-brain, which a
        # two-node cluster cannot exclude. The console names it instead of hiding it.
        "split_brain": len({value for value in opinions if value}) > 1,
        "term_divergence": len(reachable_terms) > 1,
        "heartbeat_interval_seconds": _settings().get("HEARTBEAT_INTERVAL"),
        "failure_timeout_seconds": _settings().get("FAILURE_TIMEOUT"),
        "election_timeout_seconds": _settings().get("ELECTION_TIMEOUT"),
        "single_node": not state["peers"],
        "messages": node_service.messages()[:14],
        "election_age_seconds": finite_or_none(
            node_service.election_age() if state["election_state"] != "stable" else 0, 2
        ),
    }


@console_bp.get("/")
def index():
    settings = _settings()
    problems = settings.get("CONFIG_PROBLEMS", [])
    max_upload_mb = settings.get("MAX_CONTENT_LENGTH", 0) // (1024 * 1024)
    return render_template(
        "console.html",
        node_id=settings.get("NODE_ID"),
        node_priority=settings.get("NODE_PRIORITY"),
        environment=settings.get("ENVIRONMENT"),
        heartbeat_interval=settings.get("HEARTBEAT_INTERVAL"),
        failure_timeout=settings.get("FAILURE_TIMEOUT"),
        bucket=settings.get("S3_BUCKET", ""),
        prefix=settings.get("S3_PREFIX", ""),
        endpoint=settings.get("S3_ENDPOINT_URL") or "AWS S3",
        max_upload_mb=max_upload_mb,
        allowed_extensions=sorted(settings.get("ALLOWED_EXTENSIONS") or []),
        config_problems=problems,
        client_config={
            "nodeId": settings.get("NODE_ID"),
            "priority": settings.get("NODE_PRIORITY"),
            "failureTimeout": settings.get("FAILURE_TIMEOUT"),
            "heartbeatInterval": settings.get("HEARTBEAT_INTERVAL"),
            "singleNode": not settings.get("PEERS"),
            "maxUploadMb": max_upload_mb,
            "allowedExtensions": sorted(settings.get("ALLOWED_EXTENSIONS") or []),
        },
    )


@console_bp.get("/api/state")
def api_state():
    return jsonify(
        {
            "at": time.time(),
            "cluster": _cluster_view(),
            "storage": _storage_view(force=request.args.get("refresh_storage") == "1"),
            "uploads": upload_registry.recent(8),
            "config": {
                "node_id": _settings().get("NODE_ID"),
                "priority": _settings().get("NODE_PRIORITY"),
                "bucket": _settings().get("S3_BUCKET", ""),
                "prefix": _settings().get("S3_PREFIX", ""),
                "endpoint": _settings().get("S3_ENDPOINT_URL") or "AWS S3",
                "environment": _settings().get("ENVIRONMENT"),
                "problems": _settings().get("CONFIG_PROBLEMS", []),
            },
        }
    )


@console_bp.get("/api/objects")
def api_objects():
    """Live listing straight from the bucket — the requirement-1 proof."""
    try:
        service = S3Service()
        objects = service.list_objects(limit=request.args.get("limit", default=25, type=int))
    except StorageUnavailable as exc:
        return jsonify({"ok": False, "reason": exc.reason, "objects": []}), 503
    return jsonify(
        {
            "ok": True,
            "bucket": service.bucket,
            "prefix": service.prefix,
            "endpoint": service.endpoint_url or "AWS S3",
            "count": len(objects),
            "objects": objects,
        }
    )