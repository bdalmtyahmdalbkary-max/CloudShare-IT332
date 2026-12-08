"""Read models for the dashboard and the monitoring page.

This module composes the local node state, the peers' self-reported state and a
storage probe into the JSON shapes the frontend consumes. It never decides
leadership: it only reports what ``node_state`` observed.
"""

from __future__ import annotations

import time

from app.config import Config
from app.distributed import bully
from app.distributed.heartbeat import heartbeat_service
from app.distributed.node import node_state
from app.services.s3_service import StorageUnavailable, get_storage


def storage_view() -> dict:
    try:
        health = get_storage().health()
    except StorageUnavailable as exc:
        return {
            "connected": False,
            "backend": Config.STORAGE_BACKEND,
            "bucket": Config.S3_BUCKET,
            "reason": exc.reason,
            "credential_source": "unknown",
        }
    health["required"] = True
    return health


def peer_view(peer: str, info: dict) -> dict:
    """Merge our membership entry with the peer's self-reported status."""
    reported = bully.fetch_status(peer)
    last_seen = float(info.get("last_seen") or 0.0)
    snapshot = {
        "url": peer,
        "node_id": None,
        "priority": info.get("priority"),
        "role": "unknown",
        "term": None,
        "leader_id": None,
        "alive": bool(info.get("alive")),
        "reachable": reported is not None,
        "last_seen_seconds_ago": round(time.time() - last_seen, 1) if last_seen else None,
        "heartbeat_age_seconds": None,
    }
    if reported:
        snapshot.update(
            {
                "node_id": str(reported.get("node_id")),
                "priority": reported.get("priority", info.get("priority")),
                "role": reported.get("role"),
                "term": reported.get("term"),
                "leader_id": reported.get("leader_id"),
                "heartbeat_age_seconds": reported.get("heartbeat_age_seconds"),
                "election_state": reported.get("election_state"),
                "counters": reported.get("counters"),
            }
        )
    return snapshot


def local_node_view() -> dict:
    snapshot = node_state.snapshot()
    snapshot["heartbeat_running"] = heartbeat_service.running()
    snapshot["single_node"] = node_state.is_single_node()
    snapshot["environment"] = Config.ENVIRONMENT
    snapshot["config"] = {
        "heartbeat_interval_seconds": Config.HEARTBEAT_INTERVAL,
        "failure_timeout_seconds": Config.FAILURE_TIMEOUT,
        "election_timeout_seconds": Config.ELECTION_TIMEOUT,
        "max_upload_mb": Config.MAX_UPLOAD_MB,
    }
    return snapshot


def cluster_view() -> dict:
    snapshot = node_state.snapshot()
    peers = [
        peer_view(peer, info) for peer, info in node_state.peers_snapshot().items()
    ]
    members = [
        {
            "node_id": snapshot["node_id"],
            "priority": snapshot["priority"],
            "role": snapshot["role"],
            "alive": True,
            "local": True,
            "url": "self",
        }
    ] + [
        {
            "node_id": peer["node_id"] or f"peer-{index + 1}",
            "priority": peer["priority"],
            "role": peer["role"],
            "alive": peer["alive"] and peer["reachable"],
            "local": False,
            "url": peer["url"],
        }
        for index, peer in enumerate(peers)
    ]
    alive = sum(1 for member in members if member["alive"])
    return {
        "node_id": snapshot["node_id"],
        "priority": snapshot["priority"],
        "role": snapshot["role"],
        "leader_id": snapshot["leader_id"],
        "leader_priority": snapshot["leader_priority"],
        "term": snapshot["term"],
        "election_state": snapshot["election_state"],
        "leader_changed_ago_seconds": snapshot["leader_changed_ago_seconds"],
        "heartbeat_age_seconds": snapshot["heartbeat_age_seconds"],
        "members": members,
        "peers": peers,
        "alive_members": alive,
        "total_members": len(members),
        "split_brain_risk": len(members) == 2,
        "split_brain_note": (
            "Two nodes cannot form a majority. If the link between containers "
            "fails, both may briefly claim leadership; a third node would remove "
            "that window."
            if len(members) == 2
            else None
        ),
        "single_node": node_state.is_single_node(),
    }


def status_label(cluster: dict, storage: dict) -> str:
    if not storage.get("connected"):
        return "degraded"
    if cluster.get("election_state") != "stable":
        return "electing"
    if cluster.get("alive_members", 0) < cluster.get("total_members", 1):
        return "degraded"
    return "healthy"


__all__ = ["storage_view", "cluster_view", "local_node_view", "status_label", "peer_view"]