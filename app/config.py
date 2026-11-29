"""CloudShare configuration.

Everything is read from the environment at import time. AWS credentials are
deliberately absent: boto3 resolves them from the EC2 instance profile through
its default provider chain.

Two values are easy to get wrong, so they are validated at startup instead of
failing later with an obscure boto3 error:

* ``S3_BUCKET``       must be set for uploads to work at all.
* ``PEER_PRIORITIES`` must describe every peer, because the Bully algorithm
  compares priorities. Without them the comparison silently degenerates to
  "everyone believes they are the highest", which is exactly the kind of fake
  election this project must not contain.
"""

import os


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
    NODE_ID = os.environ.get("NODE_ID", "node1")
    NODE_PRIORITY = _int("NODE_PRIORITY", 10)
    NODE_PORT = _int("NODE_PORT", 5000)

    PEERS = _peer_list()
    PEER_PRIORITIES = _peer_priorities()

    S3_BUCKET = os.environ.get("S3_BUCKET", "")
    S3_REGION = os.environ.get("AWS_REGION", "us-east-1")
    S3_PREFIX = os.environ.get("S3_PREFIX", "uploads/")

    # Heartbeat timing. The failure timeout must be a clear multiple of the
    # interval so a single delayed packet cannot trigger a false election.
    HEARTBEAT_INTERVAL = _int("HEARTBEAT_INTERVAL_SECONDS", 2)
    FAILURE_TIMEOUT = _int("FAILURE_TIMEOUT_SECONDS", 6)
    # An election that cannot complete (winner died mid-contest) must not block
    # the node forever, so it is abandoned after this window and retried.
    ELECTION_TIMEOUT = _int("ELECTION_TIMEOUT_SECONDS", 6)

    INTERNAL_TOKEN = os.environ.get("INTERNAL_TOKEN", "")

    MAX_CONTENT_LENGTH = _int("MAX_UPLOAD_MB", 25) * 1024 * 1024
    ALLOWED_EXTENSIONS = {
        ".pdf", ".png", ".jpg", ".jpeg", ".webp",
        ".txt", ".csv", ".json", ".md", ".zip", ".docx",
    }

    @classmethod
    def validate(cls) -> list[str]:
        """Return human-readable configuration problems (empty list when valid)."""
        problems: list[str] = []

        if not cls.S3_BUCKET:
            problems.append("S3_BUCKET is empty — create the bucket and set it in .env")

        if cls.PEERS and not cls.PEER_PRIORITIES:
            problems.append(
                "PEER_PRIORITIES is empty — set it to e.g. 'node2=20' so the Bully "
                "algorithm can compare priorities"
            )

        for peer in cls.PEERS:
            if peer not in cls.PEER_PRIORITIES:
                problems.append(f"PEER_PRIORITIES is missing an entry for peer '{peer}'")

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

        return problems