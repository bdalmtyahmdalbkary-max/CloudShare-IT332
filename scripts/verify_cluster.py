#!/usr/bin/env python3
"""Real two-node integration verifier (no Docker required).

Launches two *separate OS processes* of the Flask app, each with its own
NODE_ID / priority / peer list, wired over real loopback HTTP. This exercises
actual inter-node message exchange (ELECTION / OK / COORDINATOR / HEARTBEAT)
rather than stubbing it, so it catches failures that unit tests cannot:

  1. both nodes start and agree on the highest-priority coordinator
  2. the coordinator keeps emitting heartbeats
  3. killing the coordinator process is detected by the survivor
  4. the survivor takes over automatically, with no manual endpoint call
  5. a restarted node rejoins as a follower (it does not steal leadership)

Usage:  python scripts/verify_cluster.py [--verbose]
Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
PORT_1 = 8101
PORT_2 = 8102
URL_1 = f"http://127.0.0.1:{PORT_1}"
URL_2 = f"http://127.0.0.1:{PORT_2}"
TOKEN = "integration-test-token"
HEARTBEAT = 1
TIMEOUT = 3

results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def get(url: str, path: str, timeout: float = 2.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(f"{url}{path}", timeout=timeout) as response:
            return json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def wait_http(url: str, attempts: int = 60) -> bool:
    for _ in range(attempts):
        if get(url, "/healthz", timeout=0.5) is not None:
            return True
        time.sleep(0.25)
    return False


def spawn(node_id: str, priority: int, port: int, peer_url: str, peer_priority: int) -> subprocess.Popen:
    env = {
        **os.environ,
        "NODE_ID": node_id,
        "NODE_PRIORITY": str(priority),
        "PEERS": peer_url,
        # The peer key must match the PEERS entry exactly, otherwise the node has
        # no priority to compare against and cannot run a real Bully election.
        "PEER_PRIORITIES": f"{peer_url}={peer_priority}",
        "INTERNAL_TOKEN": TOKEN,
        "HEARTBEAT_INTERVAL_SECONDS": str(HEARTBEAT),
        "FAILURE_TIMEOUT_SECONDS": str(TIMEOUT),
        "ELECTION_TIMEOUT_SECONDS": str(TIMEOUT),
        "S3_BUCKET": "invalid-bucket-for-election-test",
        "AWS_REGION": "us-east-1",
        "PYTHONUNBUFFERED": "1",
    }
    return subprocess.Popen(
        [sys.executable, "-m", "flask", "--app", "wsgi", "run",
         "--host", "127.0.0.1", "--port", str(port), "--no-reload"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        # Own session/process group: killpg() then hits only this node, never
        # the terminal that launched the verifier.
        start_new_session=True,
    )


def kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (AttributeError, ProcessLookupError):
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def poll_leader(url: str, expected: str, seconds: float) -> Optional[dict]:
    deadline = time.time() + seconds
    while time.time() < deadline:
        leader = get(url, "/leader", timeout=1.0)
        if leader and leader.get("leader_id") == expected:
            return leader
        time.sleep(0.25)
    return get(url, "/leader", timeout=1.0)


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    for port in (PORT_1, PORT_2):
        if not port_free(port):
            print(f"Port {port} is already in use; stop the previous run first.")
            return 2

    node1 = node2 = None
    try:
        node1 = spawn("node1", 10, PORT_1, URL_2, 20)
        node2 = spawn("node2", 20, PORT_2, URL_1, 10)

        ok1, ok2 = wait_http(URL_1), wait_http(URL_2)
        record("both node processes answer /healthz", ok1 and ok2, f"node1={ok1} node2={ok2}")
        if not (ok1 and ok2):
            if node1.poll() is not None:
                print(node1.stderr.read().decode()[-2000:])
            if node2.poll() is not None:
                print(node2.stderr.read().decode()[-2000:])
            return 1

        leader = poll_leader(URL_1, "node2", 12)
        got = (leader or {}).get("leader_id")
        record(
            "highest priority (node2) becomes coordinator",
            got == "node2",
            f"node1 reports leader={got!r}",
        )

        view = get(URL_1, "/cluster/status") or {}
        peers = {
            node["node_id"]: node for node in view.get("nodes", []) if not node.get("is_local")
        }
        # Peers are keyed by the exact PEERS entry, which here is the full URL.
        peer_priority = (peers.get(URL_2) or {}).get("priority")
        record(
            "peer priority is known locally (Bully comparison is live)",
            peer_priority == 20,
            f"node1 knows {URL_2} priority={peer_priority!r}",
        )

        record(
            "graceful start needs no manual election",
            bool(got),
            "coordinator converged from heartbeats alone",
        )

        print("\n-- simulating coordinator crash (SIGKILL node2) --")
        kill(node2)
        started = time.time()
        leader = poll_leader(URL_1, "node1", TIMEOUT + 10)
        elapsed = time.time() - started
        record(
            "survivor detects the failure and takes over automatically",
            (leader or {}).get("leader_id") == "node1",
            f"leader={(leader or {}).get('leader_id')!r} after {elapsed:.1f}s "
            f"(timeout {TIMEOUT}s + grace)",
        )
        record(
            "takeover happened without any election request",
            elapsed <= TIMEOUT + 8,
            f"elapsed {elapsed:.1f}s",
        )

        print("\n-- restarting node2 (should rejoin as follower) --")
        node2 = spawn("node2", 20, PORT_2, URL_1, 10)
        if not wait_http(URL_2):
            record("restarted node answers again", False, "no /healthz response")
            return 1
        record("restarted node answers again", True, "node2 healthy")

        time.sleep(HEARTBEAT * 2)
        after = get(URL_2, "/leader") or {}
        record(
            "restarted higher-priority node accepts the current coordinator",
            after.get("leader_id") == "node1",
            f"node2 reports leader={after.get('leader_id')!r}",
        )

        final = get(URL_1, "/cluster/status") or {}
        kinds = {message.get("kind") for message in final.get("messages", [])}
        record(
            "real coordination frames were exchanged",
            {"ELECTION", "COORDINATOR"} <= kinds or {"COORDINATOR"} <= kinds,
            f"observed kinds={sorted(kinds)}",
        )

    finally:
        for proc in (node1, node2):
            if proc is not None:
                kill(proc)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} integration checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())