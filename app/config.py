"""CloudShare configuration.

Everything is read from the environment at import time. AWS credentials are
deliberately absent: boto3 resolves them from the EC2 instance profile through
its default provider chain, so no key ever enters the codebase or the image.

Three values are easy to get wrong, so they are validated at startup instead of
failing later with an obscure boto3 error:

* ``S3_BUCKET``       must be set and must be a legal S3 name.
* ``PEER_PRIORITIES`` must describe every peer, because the Bully algorithm
  compares priorities. Without them the comparison silently degenerates to
  "everyone believes they are the highest", which is exactly the kind of fake
  election this project must not contain.
* ``INTERNAL_TOKEN``  must be a real secret in production. The placeholder from
  ``.env.example`` is rejected there, because shipping it would make every
  ``/internal/*`` endpoint callable by any process on the Docker network.

``ENVIRONMENT`` selects the rule set. Development (the default) only warns, so
unit tests and single-node runs stay usable; production refuses to boot.
"""

import os
import re

# Values that appear in documentation or examples and must never protect a real
# deployment. Compared case-insensitively against the configured token.
TOKEN_PLACEHOLDERS = {
    "",
    "change-me",
    "change-me-to-a-long-random-string",
    "changeme",
    "secret",
    "test-token",
    "token",
    "password",
    "internal-token",
}

MIN_TOKEN_LENGTH = 32

# S3 bucket naming rules, reduced to the part that actually causes failures:
# 3-63 characters, lowercase alphanumerics, dots and hyphens, alphanumeric ends.
_BUCKET_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_IP_LIKE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _peer_list() -> list[str]:
    return [peer.strip() for peer in os.environ.get("PEERS", "").split(",") if peer.strip()]


def _peer_priorities() -> dict[str, int]:
    """Parse ``node1=10,node2=20`` into a mapping of peer id to priority."""
    raw = os.environ.get("PEER_PRIORITIES", "").strip()
    mapping: dict[str, int] = {}
    if not raw:
        return mapping
    for chunk in raw.split(","):
        item = chunk.strip()
        if not item:
            continue
        key, _, value = item.partition("=")
        try:
            mapping[key.strip()] = int(value.strip())
        except ValueError:
            continue
    return mapping


class Config:
    # "development" (local, tests) or "production" (EC2). Only production
    # enforces the secret rules below.
    ENVIRONMENT = os.environ.get("ENVIRONMENT", "development").strip().lower()

    NODE_ID = os.environ.get("NODE_ID", "node1")
    NODE_PRIORITY = _int("NODE_PRIORITY", 10)
    NODE_PORT = _int("NODE_PORT", 5000)

    PEERS = _peer_list()
    PEER_PRIORITIES = _peer_priorities()

    S3_BUCKET = os.environ.get("S3_BUCKET", "")
    S3_REGION = os.environ.get("AWS_REGION", "us-east-1")
    S3_PREFIX = os.environ.get("S3_PREFIX", "uploads/")
    # Optional S3-compatible endpoint (MinIO, LocalStack, moto server). Empty
    # means the real AWS S3 endpoint, which is what EC2 uses. This exists so the
    # storage path can be executed and verified without an AWS account, and it is
    # also how an offline lab or a local demo runs.
    S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "").strip()

    # Heartbeat timing. The failure timeout must be a clear multiple of the
    # interval so a single delayed packet cannot trigger a false election.
    HEARTBEAT_INTERVAL = _int("HEARTBEAT_INTERVAL_SECONDS", 2)
    FAILURE_TIMEOUT = _int("FAILURE_TIMEOUT_SECONDS", 6)
    # An election that cannot complete (winner died mid-contest) must not block
    # the node forever, so it is abandoned after this window and retried.
    ELECTION_TIMEOUT = _int("ELECTION_TIMEOUT_SECONDS", 6)

    INTERNAL_TOKEN = os.environ.get("INTERNAL_TOKEN", "").strip()

    MAX_CONTENT_LENGTH = _int("MAX_UPLOAD_MB", 25) * 1024 * 1024
    ALLOWED_EXTENSIONS = {
        ".pdf", ".png", ".jpg", ".jpeg", ".webp",
        ".txt", ".csv", ".json", ".md", ".zip", ".docx",
    }

    @classmethod
    def is_production(cls) -> bool:
        return cls.ENVIRONMENT in {"production", "prod"}

    @classmethod
    def token_is_weak(cls) -> bool:
        """True when the configured token could not protect a real deployment."""
        token = (cls.INTERNAL_TOKEN or "").strip()
        return token.lower() in TOKEN_PLACEHOLDERS or len(token) < MIN_TOKEN_LENGTH

    @classmethod
    def validate(cls) -> list[str]:
        """Return human-readable configuration problems (empty list when valid)."""
        problems: list[str] = []

        if not cls.S3_BUCKET:
            problems.append("S3_BUCKET is empty — create the bucket and set it in .env")
        elif not _BUCKET_NAME.match(cls.S3_BUCKET) or _IP_LIKE.match(cls.S3_BUCKET):
            problems.append(
                f"S3_BUCKET '{cls.S3_BUCKET}' is not a legal S3 bucket name "
                "(3-63 chars, lowercase letters/digits/dots/hyphens, no IP address)"
            )

        if cls.PEERS and not cls.PEER_PRIORITIES:
            problems.append(
                "PEER_PRIORITIES is empty — set it to e.g. 'node2=20' so the Bully "
                "algorithm can compare priorities"
            )

        for peer in cls.PEERS:
            if peer not in cls.PEER_PRIORITIES:
                problems.append(f"PEER_PRIORITIES is missing an entry for peer '{peer}'")

        if cls.S3_ENDPOINT_URL and not cls.S3_ENDPOINT_URL.startswith(("http://", "https://")):
            problems.append(
                f"S3_ENDPOINT_URL '{cls.S3_ENDPOINT_URL}' must be an http(s) URL, "
                "or be left empty to use AWS S3"
            )

        if cls.FAILURE_TIMEOUT < cls.HEARTBEAT_INTERVAL * 2:
            problems.append(
                f"FAILURE_TIMEOUT_SECONDS ({cls.FAILURE_TIMEOUT}) should be at least twice "
                f"HEARTBEAT_INTERVAL_SECONDS ({cls.HEARTBEAT_INTERVAL})"
            )

        if cls.PEERS and not cls.INTERNAL_TOKEN:
            problems.append(
                "INTERNAL_TOKEN is empty — /internal/* endpoints would be reachable by any "
                "process on the Docker network"
            )

        # Only production rejects a weak secret. Development and the test suite
        # use short values on purpose and never listen on a shared network.
        if cls.is_production() and cls.token_is_weak():
            problems.append(
                "INTERNAL_TOKEN is missing, a documented placeholder, or shorter than "
                f"{MIN_TOKEN_LENGTH} characters — generate one with "
                "'openssl rand -hex 32' and set it in both containers"
            )

        return problems