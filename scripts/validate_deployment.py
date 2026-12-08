#!/usr/bin/env python3
"""Validate a deployment environment before the demonstration.

    python3 scripts/validate_deployment.py            # checks the current env
    ENVIRONMENT=production S3_BUCKET=... python3 scripts/validate_deployment.py

Deliberately imports only ``app.settings``: no Flask, boto3 or requests are
needed, so this can run on a fresh EC2 host before ``pip install`` finishes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.settings import is_production, load  # noqa: E402


def main() -> int:
    settings = load()
    production = is_production(settings.environment)

    print("CloudStore deployment check")
    print("=" * 44)
    print(f"environment     : {settings.environment}")
    print(f"node            : {settings.node_id} (priority {settings.node_priority})")
    print(f"peers           : {', '.join(settings.peers) or 'none (single node)'}")
    print(f"storage backend : {settings.storage_backend}")
    print(f"bucket          : {settings.bucket or '(not set)'}")
    print(f"region          : {settings.region}")
    print(f"max upload      : {settings.max_upload_mb} MB")
    print(
        f"timers          : heartbeat {settings.heartbeat_interval}s / "
        f"failure {settings.failure_timeout}s / election {settings.election_timeout}s"
    )
    print(f"internal token  : {'weak' if settings.internal_token_is_weak() else 'strong'}")
    print()

    env_file = ROOT / ".env"
    notes: list[str] = []
    if not env_file.exists() and not production:
        notes.append("No .env file: development defaults are in use.")

    problems = settings.validate()

    if production and not problems:
        print("[PASS] production configuration is valid")
    elif production:
        print("[FAIL] production configuration has problems:")
    else:
        print("[INFO] development configuration")

    for problem in problems:
        print(f"  - {problem}")

    for note in notes:
        print(f"  note: {note}")

    if production:
        if not settings.bucket:
            print("  hint: aws s3api create-bucket --bucket <name> --region <region>")
        if settings.internal_token_is_weak():
            print('  hint: python -c "import secrets;print(secrets.token_urlsafe(32))"')

    # A production node must not accidentally point at a local mock endpoint.
    if production and settings.endpoint_url:
        print("[FAIL] S3_ENDPOINT_URL must be empty in production")
        return 1

    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())