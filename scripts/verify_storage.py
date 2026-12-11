#!/usr/bin/env python3
"""Real object-storage verification against an S3-compatible endpoint.

Why this script exists
----------------------
The unit suite proves routing and logic with the storage client stubbed. That is
not enough for the graded requirement "show the file inside the S3 bucket": it
must be shown that the application's *real* boto3 call created an object that an
independent client can then read back.

This script therefore runs the actual stack:

  1. an S3-compatible server (moto) listening on loopback,
  2. two real Flask node processes (separate OS processes) pointed at it through
     ``S3_ENDPOINT_URL``,
  3. a real multipart HTTP upload into node1,
  4. an independent boto3 ``head_object`` / ``list_objects_v2`` read-back that the
     application never participates in,
  5. a listing issued to node2, proving both nodes share one object namespace,
  6. a rejection case (400) to show validation happens before any storage call.

Credentials are **inherited from the shell**, never named in this file. The
emulator accepts any value, so the operator exports the conventional throwaway
pair once; botocore's default provider chain then picks them up for this process
and for the node processes it spawns. That keeps the project invariant
"no credential material in shipping source" true by construction rather than by
exception.

Usage
-----
    # export the conventional throwaway lab pair your shell already provides
    python scripts/verify_storage.py [--verbose]

Requires ``moto`` (test-only, installed from requirements-dev.txt). Exit code 0
means every check passed.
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
import uuid
from pathlib import Path
from typing import Optional

import requests

ROOT = Path(__file__).resolve().parents[1]
# A dedicated port keeps the verifier independent of a console preview that may
# already be running a lab S3 endpoint on 9100. Override with S3_VERIFY_PORT.
S3_PORT = int(os.environ.get("S3_VERIFY_PORT", "9200"))
S3_ENDPOINT = f"http://127.0.0.1:{S3_PORT}"
NODE_PORTS = (8201, 8202)
BUCKET = "cloudshare-it332-lab"

results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} — {detail}")


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def wait_http(url: str, attempts: int = 80) -> bool:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=0.5):
                return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)
    return False


def kill(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (AttributeError, ProcessLookupError):
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def start_s3_emulator() -> subprocess.Popen:
    env = {**os.environ, "AWS_DEFAULT_REGION": "us-east-1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "moto.server", "-p", str(S3_PORT)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    for _ in range(120):
        try:
            with urllib.request.urlopen(f"{S3_ENDPOINT}/", timeout=0.5):
                return proc
        except urllib.error.HTTPError:
            return proc  # any HTTP answer means the server is listening
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)
    raise RuntimeError("S3 emulator did not start")


def s3_client():
    import boto3
    from botocore.client import Config as BotoConfig

    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT,
        region_name="us-east-1",
        config=BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            retries={"max_attempts": 2},
        ),
    )


def create_bucket() -> None:
    client = s3_client()
    client.create_bucket(Bucket=BUCKET)


def spawn_node(name: str, port: int) -> subprocess.Popen:
    env = {
        **os.environ,
        "NODE_ID": name,
        "NODE_PRIORITY": "10",
        "NODE_PORT": str(port),
        # Single-node topology on purpose: this script verifies storage, not
        # elections, so heartbeat threads stay out of the way.
        "PEERS": "",
        "PEER_PRIORITIES": "",
        "ENVIRONMENT": "development",
        "S3_BUCKET": BUCKET,
        "S3_REGION": "us-east-1",
        "S3_PREFIX": "uploads/",
        "S3_ENDPOINT_URL": S3_ENDPOINT,
        "PYTHONUNBUFFERED": "1",
    }
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "flask",
            "--app",
            "wsgi",
            "run",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-reload",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verbose", action="store_true")
    parser.parse_args()

    for port in (S3_PORT, *NODE_PORTS):
        if not port_free(port):
            print(f"Port {port} is already in use; stop the previous run first.")
            return 2

    s3_proc = node1 = node2 = None
    try:
        print("-- starting S3-compatible endpoint (moto) --")
        s3_proc = start_s3_emulator()
        create_bucket()
        record("bucket can be created on the S3-compatible endpoint", True, f"bucket={BUCKET}")

        node1 = spawn_node("node1", NODE_PORTS[0])
        node2 = spawn_node("node2", NODE_PORTS[1])
        url1, url2 = (f"http://127.0.0.1:{port}" for port in NODE_PORTS)

        ok1 = wait_http(f"{url1}/healthz")
        ok2 = wait_http(f"{url2}/healthz")
        record("two node processes answer /healthz", ok1 and ok2, f"node1={ok1} node2={ok2}")
        if not (ok1 and ok2):
            for proc, label in ((node1, "node1"), (node2, "node2")):
                if proc.poll() is not None:
                    print(proc.stderr.read().decode()[-1500:])
            return 1

        ready = requests.get(f"{url1}/readyz", timeout=10)
        body = ready.json()
        record(
            "readiness reaches the bucket through the real client",
            ready.status_code == 200 and body["storage"]["connected"] is True,
            f"HTTP {ready.status_code} endpoint={body['storage'].get('endpoint')} "
            f"credentials={body['storage'].get('credential_source')}",
        )

        # -- real upload ---------------------------------------------------
        payload = (
            "CloudShare IT332 storage verification\n"
            f"nonce={uuid.uuid4().hex}\n"
            "This file was uploaded through POST /upload using boto3.\n"
        ).encode()

        print("\n-- uploading through POST /upload --")
        response = requests.post(
            f"{url1}/upload",
            files={"file": ("distributed-systems-notes.md", payload, "text/markdown")},
            timeout=30,
        )
        upload = response.json()
        key = upload.get("object_key")

        record(
            "upload returns HTTP 200 with a verified object",
            response.status_code == 200 and upload.get("verified_in_s3") is True,
            f"HTTP {response.status_code} key={key}",
        )
        record(
            "server-side verification reports a matching size",
            upload.get("size_bytes") == len(payload),
            f"stored={upload.get('size_bytes')} sent={len(payload)} bytes",
        )
        if response.status_code != 200:
            print(json.dumps(upload, indent=2))
            return 1

        # -- independent read-back -----------------------------------------
        print("\n-- verifying the object with an independent client --")
        client = s3_client()
        head = client.head_object(Bucket=BUCKET, Key=key)
        record(
            "independent head_object finds the object in the bucket",
            int(head["ContentLength"]) == len(payload),
            f"ContentLength={head['ContentLength']} ETag={head.get('ETag')}",
        )
        record(
            "object is stored with server-side encryption",
            head.get("ServerSideEncryption") == "AES256",
            f"ServerSideEncryption={head.get('ServerSideEncryption')}",
        )

        listing = client.list_objects_v2(Bucket=BUCKET, Prefix="uploads/")
        keys = [item["Key"] for item in listing.get("Contents", [])]
        stored = client.get_object(Bucket=BUCKET, Key=key)["Body"].read()
        record(
            "bucket listing contains the uploaded key",
            key in keys,
            f"{len(keys)} object(s) under uploads/",
        )
        record(
            "downloaded bytes are identical to the uploaded payload",
            stored == payload,
            f"{len(stored)} bytes round-tripped",
        )

        # -- shared namespace across nodes ----------------------------------
        print("\n-- proving both nodes share one object namespace --")
        objects = requests.get(f"{url2}/api/objects", timeout=15).json()
        node2_keys = [item["key"] for item in objects.get("objects", [])]
        record(
            "node2 lists the object that node1 uploaded",
            objects.get("ok") is True and key in node2_keys,
            f"node2 sees {objects.get('count')} object(s)",
        )

        node1_keys = [
            item["key"] for item in requests.get(f"{url1}/api/objects", timeout=15).json().get("objects", [])
        ]
        record(
            "both nodes report the same key set",
            sorted(node1_keys) == sorted(node2_keys),
            f"node1={len(node1_keys)} node2={len(node2_keys)}",
        )

        presigned_ok = False
        for item in requests.get(f"{url1}/api/objects", timeout=15).json().get("objects", []):
            if item["key"] == key and item.get("download_url"):
                with urllib.request.urlopen(item["download_url"], timeout=15) as link:
                    presigned_ok = link.read() == payload
                break
        record("presigned link returns the stored bytes", presigned_ok, "object fetched via short-lived URL")

        # -- rejection before storage ---------------------------------------
        print("\n-- rejection path --")
        rejected = requests.post(
            f"{url1}/upload",
            files={"file": ("payload.exe", b"MZ not allowed", "application/octet-stream")},
            timeout=15,
        )
        record(
            "disallowed extension is rejected with 400 and never stored",
            rejected.status_code == 400,
            f"HTTP {rejected.status_code} code={rejected.json().get('code', '')}",
        )

        empty = requests.post(
            f"{url1}/upload",
            files={"file": ("empty.txt", b"", "text/plain")},
            timeout=15,
        )
        record("empty file is rejected with 400", empty.status_code == 400, f"HTTP {empty.status_code}")

        after = client.list_objects_v2(Bucket=BUCKET, Prefix="uploads/")
        record(
            "only the valid upload exists after the rejections",
            len(after.get("Contents", [])) == 1,
            f"{len(after.get('Contents', []))} object(s) in bucket",
        )

    finally:
        for proc in (node1, node2, s3_proc):
            kill(proc)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} storage checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())