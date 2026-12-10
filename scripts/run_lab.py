#!/usr/bin/env python3
"""Start CloudShare against a local S3-compatible endpoint (no AWS needed).

This is the "rehearse before the real demo" launcher:

* starts a local S3 API (moto) on loopback,
* creates the bucket if it does not exist,
* starts the Flask node in the foreground, so Ctrl+C stops everything.

The application code is untouched: it talks to boto3 exactly as it does on EC2,
only the endpoint differs (``S3_ENDPOINT_URL``). Use ``--second-node`` in another
terminal to run a peer and watch the Bully election and failover in the console.

Usage
-----
    python scripts/run_lab.py                    # node1  -> http://localhost:5000
    python scripts/run_lab.py --second-node      # node2  -> http://localhost:5001
"""

from __future__ import annotations

import argparse
import atexit
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BUCKET = "cloudshare-it332-lab"
S3_PORT = 9100
S3_ENDPOINT = f"http://127.0.0.1:{S3_PORT}"

NODES = {
    "node1": {"priority": 10, "port": 5000, "peer": "http://127.0.0.1:5001"},
    "node2": {"priority": 20, "port": 5001, "peer": "http://127.0.0.1:5000"},
}


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def start_endpoint() -> subprocess.Popen:
    """Return a running S3-compatible endpoint, reusing one that is already up."""
    if port_open(S3_PORT):
        try:
            with urllib.request.urlopen(S3_ENDPOINT, timeout=1):
                print(f"S3 endpoint already running on {S3_ENDPOINT}")
                return None
        except urllib.error.HTTPError:
            print(f"S3 endpoint already running on {S3_ENDPOINT}")
            return None
        except (urllib.error.URLError, TimeoutError, OSError):
            pass

    print(f"Starting S3-compatible endpoint on {S3_ENDPOINT} …")
    proc = subprocess.Popen(
        [sys.executable, "-m", "moto.server", "-p", str(S3_PORT)],
        env={**os.environ, "AWS_DEFAULT_REGION": "us-east-1"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    atexit.register(proc.terminate)
    for _ in range(120):
        if port_open(S3_PORT):
            return proc
        time.sleep(0.25)
    raise SystemExit("The local S3 endpoint did not start. Is requirements-dev.txt installed?")


def ensure_bucket() -> None:
    import boto3

    client = boto3.client("s3", endpoint_url=S3_ENDPOINT, region_name="us-east-1")
    try:
        client.head_bucket(Bucket=BUCKET)
    except Exception:  # noqa: BLE001 - any failure means "create it"
        client.create_bucket(Bucket=BUCKET)
    print(f"Bucket ready: {BUCKET}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--second-node", action="store_true", help="run node2 (priority 20) on :5001")
    parser.add_argument("--no-peer", action="store_true", help="run a single node with no peers")
    args = parser.parse_args()

    name = "node2" if args.second_node else "node1"
    node = NODES[name]

    start_endpoint()
    ensure_bucket()

    # moto accepts any credentials; botocore's default chain reads them from here.
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    os.environ["S3_BUCKET"] = BUCKET
    os.environ["S3_ENDPOINT_URL"] = S3_ENDPOINT
    os.environ["S3_PREFIX"] = "uploads/"
    os.environ["ENVIRONMENT"] = "development"
    os.environ["NODE_ID"] = name
    os.environ["NODE_PRIORITY"] = str(node["priority"])

    if args.no_peer:
        os.environ["PEERS"] = ""
        os.environ["PEER_PRIORITIES"] = ""
    else:
        os.environ["PEERS"] = node["peer"]
        os.environ["PEER_PRIORITIES"] = f"{node['peer']}=20" if name == "node1" else f"{node['peer']}=10"
        os.environ.setdefault("INTERNAL_TOKEN", "local-lab-token-not-for-deployment")

    from app import create_app

    app = create_app()
    banner = f"http://localhost:{node['port']}"
    print("\n" + "=" * 68)
    print(f"  CloudShare {name} (priority {node['priority']})  →  {banner}")
    print("  Console: open the URL above, upload a file, watch the cluster.")
    if not args.no_peer:
        print(f"  Peer: {node['peer']}  (start it with --second-node in another terminal)")
    print("=" * 68 + "\n")
    app.run(host="0.0.0.0", port=node["port"], threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())