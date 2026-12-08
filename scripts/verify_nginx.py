#!/usr/bin/env python3
"""Verify the optional Nginx load balancer (bonus component).

    docker compose --profile lb up -d
    python3 scripts/verify_nginx.py --requests 12

Sends N requests through port 80 and counts the ``X-Served-By`` values. With
``least_conn`` and idle connections the split is expected to be roughly even, so
the check requires both nodes to appear and neither to take everything.
"""

from __future__ import annotations

import argparse
import collections
import sys

import requests


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Nginx request distribution")
    parser.add_argument("--base", default="http://localhost:80")
    parser.add_argument("--requests", type=int, default=12)
    args = parser.parse_args()

    try:
        health = requests.get(f"{args.base}/nginx-health", timeout=3)
        if health.status_code != 200:
            print(f"[FAIL] nginx health returned {health.status_code}", file=sys.stderr)
            return 1
    except requests.RequestException as exc:
        print(f"[FAIL] nginx is not reachable on {args.base}: {exc}", file=sys.stderr)
        return 1
    print(f"[PASS] nginx answers on {args.base}")

    served: collections.Counter[str] = collections.Counter()
    priorities: set[str] = set()

    for index in range(args.requests):
        response = requests.get(f"{args.base}/api/health", timeout=5)
        node = response.headers.get("X-Served-By", "unknown")
        priority = response.headers.get("X-Node-Priority", "?")
        served[node] += 1
        priorities.add(priority)
        print(f"  request {index + 1:02d} -> node {node} (priority {priority})")

    for node, count in sorted(served.items()):
        print(f"[INFO] node {node} served {count} request(s)")

    if len(served) < 2:
        print("[FAIL] every request reached one node; distribution is not working", file=sys.stderr)
        return 1
    if max(served.values()) == args.requests:
        print("[FAIL] no balancing occurred", file=sys.stderr)
        return 1

    print("[PASS] requests were distributed across both containers")

    blocked = requests.get(f"{args.base}/internal/heartbeat", timeout=5)
    if blocked.status_code == 403:
        print("[PASS] /internal/* is refused at the public entry point (403)")
    else:
        print(f"[FAIL] /internal/* returned {blocked.status_code}; it must be blocked", file=sys.stderr)
        return 1

    admin = requests.post(f"{args.base}/api/admin/seed", timeout=5)
    if admin.status_code == 403:
        print("[PASS] /api/admin/* is refused at the public entry point (403)")
    else:
        print(f"[FAIL] /api/admin/* returned {admin.status_code}", file=sys.stderr)
        return 1

    print(f"[INFO] priorities observed through the balancer: {sorted(priorities)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())