"""Web console and its aggregate JSON endpoints.

The page is served by the same Flask process that answers `/upload` and the
cluster endpoints, so the browser talks to its own origin: no CORS, no second
build pipeline, no extra container.

Every number shown on the dashboard is derived from a real source:

* files, bytes, per-type counts  -> live ``list_objects_v2`` on the bucket
* successes / failures           -> this process's upload counters
* nodes, leader, term, heartbeats -> the node's own coordination state plus each
  reachable peer's ``/node/status``

Nothing is seeded or invented. A bucket that cannot be reached renders as
"unavailable" rather than as zero files.
"""

import logging
import time
from typing import Optional

import requests
from flask import Blueprint, current_app, jsonify, render_template, request

from app.services import election_service, upload_metrics, upload_registry
from app.services.node_service import node_service
from app.services.s3_service import S3Service, StorageUnavailable
from app.utils.json_safe import finite_or_none

logger = logging.getLogger(__name__)

console_bp = Blueprint("console", __name__)

STORAGE_CACHE_SECONDS = 15
_storage_cache: dict = {"at": 0.0, "value": None}
_objects_cache: dict = {"at": 0.0, "value": None, "error": None}

MAX_LISTED_OBJECTS = 200


def _settings() -> dict:
    """Read the *active* app configuration, not the module-level import.

    ``Config`` is read once at import from the environment. A test, a lab profile
    or a future per-node override would otherwise be invisible here, and the
    console would confidently display another deployment's bucket name.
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
        "heartbeat_age_seconds": data.get("heartbeat_age_seconds"),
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


def _inventory(force: bool = False) -> dict:
    """Real bucket inventory: the only honest source of storage statistics.

    The listing is cached briefly because the dashboard polls every couple of
    seconds and a demo does not create hundreds of objects per second.
    """
    now = time.time()
    if not force and _objects_cache["value"] is not None and now - _objects_cache["at"] < 8:
        return _objects_cache["value"]

    settings = _settings()
    try:
        service = S3Service()
        objects = service.list_objects(limit=MAX_LISTED_OBJECTS)
        bucket = service.bucket
        prefix = service.prefix
        value = {
            "ok": True,
            "bucket": bucket,
            "prefix": prefix,
            "endpoint": service.endpoint_url or "AWS S3",
            "objects": objects,
            "count": len(objects),
            "total_bytes": sum(int(item.get("size_bytes") or 0) for item in objects),
            "reason": None,
        }
    except StorageUnavailable as exc:
        logger.warning("Bucket inventory unavailable (reason=%s)", exc.reason)
        value = {
            "ok": False,
            "bucket": settings.get("S3_BUCKET", ""),
            "prefix": settings.get("S3_PREFIX", ""),
            "endpoint": settings.get("S3_ENDPOINT_URL") or "AWS S3",
            "objects": [],
            "count": 0,
            "total_bytes": 0,
            "reason": exc.reason,
        }
    _objects_cache["at"] = now
    _objects_cache["value"] = value
    return value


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
            "heartbeat_age_seconds": None,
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
        "messages": node_service.messages()[:20],
        "election_age_seconds": finite_or_none(
            node_service.election_age() if state["election_state"] != "stable" else 0, 2
        ),
    }


def _dashboard_view() -> dict:
    """Everything the dashboard renders, from real state only."""
    cluster = _cluster_view()
    inventory = _inventory()
    metrics = upload_metrics.snapshot()
    storage = _storage_view()

    by_type = {"pdf": 0, "image": 0, "other": 0}
    for item in inventory["objects"]:
        key = (item.get("key") or "").lower()
        if key.endswith(".pdf"):
            by_type["pdf"] += 1
        elif key.endswith((".png", ".jpg", ".jpeg", ".webp")):
            by_type["image"] += 1
        else:
            by_type["other"] += 1

    limit_bytes = int(_settings().get("MAX_CONTENT_LENGTH") or 0)
    # Storage usage is measured honestly against the configured ceiling of one
    # upload, which is the only capacity number the deployment actually knows.
    usage_ratio = (inventory["total_bytes"] / limit_bytes) if limit_bytes else 0

    return {
        "cluster": cluster,
        "storage": storage,
        "inventory": {
            key: value for key, value in inventory.items() if key != "objects"
        },
        "by_type": by_type,
        "metrics": metrics,
        "recent": upload_registry.recent(8),
        "used_ratio": round(min(usage_ratio, 1.0), 4),
        "max_upload_bytes": limit_bytes,
        "at": time.time(),
    }


def _client_config() -> dict:
    settings = _settings()
    max_upload_mb = settings.get("MAX_CONTENT_LENGTH", 0) // (1024 * 1024)
    return {
        "nodeId": settings.get("NODE_ID"),
        "priority": settings.get("NODE_PRIORITY"),
        "failureTimeout": settings.get("FAILURE_TIMEOUT"),
        "heartbeatInterval": settings.get("HEARTBEAT_INTERVAL"),
        "singleNode": not settings.get("PEERS"),
        "maxUploadMb": max_upload_mb,
        "maxUploadBytes": settings.get("MAX_CONTENT_LENGTH", 0),
        "allowedExtensions": sorted(settings.get("ALLOWED_EXTENSIONS") or []),
        "bucket": settings.get("S3_BUCKET", ""),
        "prefix": settings.get("S3_PREFIX", ""),
        "endpoint": settings.get("S3_ENDPOINT_URL") or "AWS S3",
        "environment": settings.get("ENVIRONMENT"),
    }


def _render(template: str, active: str, **context):
    settings = _settings()
    return render_template(
        template,
        active=active,
        client_config=_client_config(),
        node_id=settings.get("NODE_ID"),
        node_priority=settings.get("NODE_PRIORITY"),
        environment=settings.get("ENVIRONMENT"),
        bucket=settings.get("S3_BUCKET", ""),
        prefix=settings.get("S3_PREFIX", ""),
        endpoint=settings.get("S3_ENDPOINT_URL") or "AWS S3",
        max_upload_mb=settings.get("MAX_CONTENT_LENGTH", 0) // (1024 * 1024),
        allowed_extensions=sorted(settings.get("ALLOWED_EXTENSIONS") or []),
        config_problems=settings.get("CONFIG_PROBLEMS", []),
        **context,
    )


# -- pages ------------------------------------------------------------------


@console_bp.get("/")
def index():
    return _render("dashboard.html", "dashboard")


@console_bp.get("/upload")
def upload_page():
    return _render("upload.html", "upload")


@console_bp.get("/files")
def files_page():
    return _render("files.html", "files")


@console_bp.get("/cluster")
def cluster_page():
    return _render("cluster.html", "cluster")


@console_bp.get("/monitor")
def monitor_page():
    return _render("monitor.html", "monitor")


@console_bp.get("/docs")
def docs_page():
    return _render("docs.html", "docs")


@console_bp.get("/settings")
def settings_page():
    return _render(
        "settings.html",
        "settings",
        heartbeat_interval=_settings().get("HEARTBEAT_INTERVAL"),
        failure_timeout=_settings().get("FAILURE_TIMEOUT"),
        election_timeout=_settings().get("ELECTION_TIMEOUT"),
        storage_priority=_settings().get("NODE_PRIORITY"),
        peers=_settings().get("PEERS") or [],
        peer_priorities=_settings().get("PEER_PRIORITIES") or {},
    )


# -- JSON -------------------------------------------------------------------


@console_bp.get("/api/state")
def api_state():
    refresh = request.args.get("refresh_storage") == "1"
    return jsonify(
        {
            "at": time.time(),
            "cluster": _cluster_view(),
            "storage": _storage_view(force=refresh),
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


@console_bp.get("/api/dashboard")
def api_dashboard():
    return jsonify(_dashboard_view())


@console_bp.get("/api/objects")
def api_objects():
    """Live listing straight from the bucket — the requirement-1 proof."""
    inventory = _inventory(force=request.args.get("refresh") == "1")
    payload = {key: value for key, value in inventory.items() if key != "objects"}
    payload["objects"] = inventory["objects"]
    return jsonify(payload), (200 if inventory["ok"] else 503)


@console_bp.get("/api/monitor")
def api_monitor():
    """Monitoring view: node health, heartbeat ages and the coordination log."""
    cluster = _cluster_view()
    return jsonify(
        {
            "at": time.time(),
            "cluster": cluster,
            "storage": _storage_view(),
            "heartbeat_interval_seconds": _settings().get("HEARTBEAT_INTERVAL"),
            "failure_timeout_seconds": _settings().get("FAILURE_TIMEOUT"),
            "election_timeout_seconds": _settings().get("ELECTION_TIMEOUT"),
            "messages": node_service.messages()[:30],
        }
    )