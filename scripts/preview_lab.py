#!/usr/bin/env python3
"""Preview/demo launcher: one process, one port, in-process S3 emulation.

Why this exists
---------------
The console must be demonstrable without an AWS account, but a *separate* moto
HTTP server on port 9100 confuses the platform preview proxy: it forwards to the
first listening socket, which was the emulator, so the browser received raw
``ListAllMyBucketsResult`` XML instead of the dashboard.

This launcher therefore keeps everything in a single process and a single
listening port:

  * ``moto.mock_aws()`` patches botocore in-process, so boto3 keeps using its
    normal AWS endpoint (S3_ENDPOINT_URL stays **empty**) and no second socket is
    opened. The application code is untouched — production still talks to real
    AWS through the instance role.
  * the bucket is created through boto3 exactly as an operator would create it.
  * Flask then serves the dashboard on ``$PORT`` (default 5000).

This is a local preview shim only. It is never imported by ``wsgi.py`` and never
part of the container image, so a deployed node cannot run in this mode.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BUCKET = os.environ.get("S3_BUCKET", "cloudshare-it332-lab")
PORT = int(os.environ.get("PORT", "5000"))


def configure_environment() -> None:
    os.environ.setdefault("ENVIRONMENT", "development")
    os.environ.setdefault("AWS_REGION", "us-east-1")
    os.environ.setdefault("AWS_DEFAULT_REGION", os.environ["AWS_REGION"])
    # moto accepts any value; boto3 still requires *some* credentials to sign.
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

    os.environ["S3_BUCKET"] = BUCKET
    # Empty on purpose: in-process mocking intercepts the real AWS endpoint, so
    # no local HTTP endpoint has to be advertised.
    os.environ["S3_ENDPOINT_URL"] = ""
    os.environ.setdefault("S3_PREFIX", "uploads/")
    os.environ.setdefault("NODE_ID", "node1")
    os.environ.setdefault("NODE_PRIORITY", "10")

    # A lone node keeps the demo deterministic. Set PEERS to rehearse failover by
    # starting a second node on another port with scripts/preview_lab.py.
    os.environ.pop("PEERS", None) if not os.environ.get("PEERS") else None


def main() -> int:
    configure_environment()

    try:
        from moto import mock_aws
    except ImportError:
        print(
            "moto is not installed, so the in-process S3 emulator cannot start.\n"
            "Install the preview/test dependencies: pip install -r requirements-dev.txt",
            file=sys.stderr,
        )
        return 1

    mock = mock_aws()
    mock.start()

    import boto3

    client = boto3.client("s3", region_name=os.environ["AWS_REGION"])
    try:
        client.head_bucket(Bucket=BUCKET)
    except Exception:  # noqa: BLE001 - any failure means "create it"
        client.create_bucket(Bucket=BUCKET)
    print(f"bucket ready: {BUCKET} (in-process emulation)")

    from app import create_app

    app = create_app()
    app.config.update(TESTING=False)

    print("=" * 68)
    print(f"  CloudShare preview  ->  http://localhost:{PORT}")
    print("  S3 emulated in-process: boto3 calls are intercepted, no extra port.")
    print("  Production uses the real AWS endpoint + EC2 instance role.")
    print("=" * 68)
    # The reloader would fork a second process and lose the mock, so it stays off.
    app.run(host="0.0.0.0", port=PORT, threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())