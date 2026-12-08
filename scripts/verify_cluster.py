#!/usr/bin/env python3
"""Verify that two real containers form a cluster and elect the right leader.

Run from the project root while ``docker compose up -d`` is active:

    python3 scripts/verify_cluster.py

Exits non-zero on the first unmet expectation, so it can gate a demonstration.
This script only reads the public API; it never mutates cluster state.
"""

from __future__ import annotations

import sys

import requests

NODE_1 = "http://localhost:8000"
NODE_2 = "http://localhost:8001"
TIMEOUT = 5
EXPECTED_LEADER = "2"


def get(base: str, path: str) -> dict:
    response = requests.get(f"{base}{path}", timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def check(condition: bool, message: str) -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {message}")
    if not condition:
        raise SystemExit(1)


def main() -> int:
    print("== cluster reachability ==")
    health_1 = get(NODE_1, "/api/health")
    health_2 = get(NODE_2, "/api/health")
    check(health_1["node_id"] == "1", "node 1 answers on :8000 with NODE_ID=1")
    check(health_2["node_id"] == "2", "node 2 answers on :8001 with NODE_ID=2")
    check(health_1["status"] == "ok" and health_2["status"] == "ok", "both nodes are live")

    print("\n== identity and priority ==")
    status_1 = get(NODE_1, "/api/node/status")
    status_2 = get(NODE_2, "/api/node/status")
    check(status_1["priority"] == 10, "node 1 priority is 10")
    check(status_2["priority"] == 20, "node 2 priority is 20")
    check(status_1["node_id"] != status_2["node_id"], "the two containers have distinct identities")

    print("\n== bully election outcome ==")
    leader_1 = get(NODE_1, "/api/leader")
    leader_2 = get(NODE_2, "/api/leader")
    check(
        leader_1["leader_id"] == EXPECTED_LEADER,
        f"node 1 sees node {EXPECTED_LEADER} as leader (saw {leader_1['leader_id']})",
    )
    check(
        leader_2["leader_id"] == EXPECTED_LEADER,
        f"node 2 sees node {EXPECTED_LEADER} as leader (saw {leader_2['leader_id']})",
    )
    check(
        leader_1["term"] == leader_2["term"],
        f"both nodes agree on the term ({leader_1['term']})",
    )
    check(
        leader_2["is_local_node"] is True,
        "the highest-priority node is the coordinator",
    )

    print("\n== heartbeat ==")
    monitoring = get(NODE_1, "/api/monitoring")
    check(monitoring["heartbeat"]["running"] is True, "heartbeat supervisor is running on node 1")
    check(
        monitoring["cluster"]["peers"][0]["reachable"] is True,
        "node 1 can reach its peer",
    )
    check(
        monitoring["cluster"]["election_state"] == "stable",
        "election state has converged to stable",
    )

    print("\n== shared storage ==")
    storage = get(NODE_1, "/api/ready")
    check(storage["storage"]["connected"] is True, "the bucket is reachable from node 1")
    check(storage["storage"]["credential_source"] in {"instance-role", "provider-chain"},
          f"credentials come from the provider chain ({storage['storage']['credential_source']})")

    print("\n== documentation interlock ==")
    docs_1 = get(NODE_1, "/api/documents")
    docs_2 = get(NODE_2, "/api/documents")
    check(
        docs_1["count"] == docs_2["count"],
        f"both nodes report the same document count ({docs_1['count']})",
    )

    print("\nAll cluster checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())