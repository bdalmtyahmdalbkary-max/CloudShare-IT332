"""Environment parsing and configuration rules.

This module deliberately has no Flask, boto3 or requests import. That keeps the
deployment validator (``scripts/validate_deployment.py``) able to reject a bad
production environment on a machine where the web stack is not installed.

AWS credentials never appear here: boto3 resolves them from the EC2 instance
profile through its default provider chain.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

PLACEHOLDER_TOKENS = {
    "",
    "change-me",
    "changeme",
    "dev-internal-token-change-me",
    "internal-token",
    "secret",
    "test-token",
}
MIN_TOKEN_LENGTH = 24
TRUE_VALUES = {"1", "true", "yes", "on"}
MAX_UPLOAD_MB_CEILING = 512


def is_production(environment: str) -> bool:
    return (environment or "").strip().lower() in {"production", "prod"}


def as_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in TRUE_VALUES


def as_int(value: str | None, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def parse_peers(raw: str | None) -> list[str]:
    """Normalise a comma-separated peer list into base URLs without trailing slash."""
    peers: list[str] = []
    for chunk in (raw or "").split(","):
        peer = chunk.strip().rstrip("/")
        if not peer:
            continue
        if not peer.startswith(("http://", "https://")):
            peer = f"http://{peer}"
        if peer not in peers:
            peers.append(peer)
    return peers


def parse_peer_priorities(raw: str | None) -> dict[str, int]:
    """Parse ``http://node2:5000=20,...`` into ``{url: priority}``."""
    result: dict[str, int] = {}
    for chunk in (raw or "").split(","):
        entry = chunk.strip()
        if not entry or "=" not in entry:
            continue
        peer, _, priority = entry.rpartition("=")
        peer = peer.strip().rstrip("/")
        if not peer:
            continue
        if not peer.startswith(("http://", "https://")):
            peer = f"http://{peer}"
        try:
            result[peer] = int(priority.strip())
        except ValueError:
            continue
    return result


def token_is_weak(token: str | None) -> bool:
    value = (token or "").strip()
    return value.lower() in PLACEHOLDER_TOKENS or len(value) < MIN_TOKEN_LENGTH


@dataclass
class Settings:
    environment: str = "development"
    node_id: str = "1"
    node_priority: int = 10
    node_port: int = 5000

    peers: list[str] = field(default_factory=list)
    peer_priorities: dict[str, int] = field(default_factory=dict)

    bucket: str = ""
    region: str = "us-east-1"
    endpoint_url: str = ""
    doc_prefix: str = "documents/"
    meta_prefix: str = "meta/"
    storage_backend: str = "local"
    local_storage_root: str = ""

    max_upload_mb: int = 25
    heartbeat_interval: float = 2.0
    failure_timeout: float = 6.0
    election_timeout: float = 8.0
    presign_expiry: int = 900

    internal_token: str = "dev-internal-token-change-me"
    admin_token: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = dict(os.environ if env is None else env)
        bucket = (source.get("S3_BUCKET") or "").strip()
        environment = (source.get("ENVIRONMENT") or "development").strip().lower()
        backend = (source.get("STORAGE_BACKEND") or "").strip().lower()
        if not backend:
            # A configured bucket means "use real S3"; otherwise local dev store.
            backend = "s3" if bucket else "local"

        return cls(
            environment=environment,
            node_id=str(source.get("NODE_ID") or "1").strip(),
            node_priority=as_int(source.get("NODE_PRIORITY"), 10),
            node_port=as_int(source.get("NODE_PORT"), 5000),
            peers=parse_peers(source.get("PEERS")),
            peer_priorities=parse_peer_priorities(source.get("PEER_PRIORITIES")),
            bucket=bucket,
            region=(source.get("S3_REGION") or "us-east-1").strip(),
            endpoint_url=(source.get("S3_ENDPOINT_URL") or "").strip(),
            doc_prefix=(source.get("DOC_PREFIX") or "documents/").strip("/") + "/",
            meta_prefix=(source.get("META_PREFIX") or "meta/").strip("/") + "/",
            storage_backend=backend,
            local_storage_root=(source.get("LOCAL_STORAGE_ROOT") or "").strip(),
            max_upload_mb=as_int(source.get("MAX_UPLOAD_MB"), 25),
            heartbeat_interval=float(source.get("HEARTBEAT_INTERVAL_SECONDS") or 2),
            failure_timeout=float(source.get("FAILURE_TIMEOUT_SECONDS") or 6),
            election_timeout=float(source.get("ELECTION_TIMEOUT_SECONDS") or 8),
            presign_expiry=as_int(source.get("PRESIGN_EXPIRY_SECONDS"), 900),
            internal_token=(source.get("INTERNAL_TOKEN") or "dev-internal-token-change-me").strip(),
            admin_token=(source.get("ADMIN_TOKEN") or "").strip(),
        )

    # --- rules ------------------------------------------------------------

    def validate(self) -> list[str]:
        """Return human-readable problems; an empty list means the node may run."""
        problems: list[str] = []

        if self.node_id not in {"1", "2"}:
            problems.append("NODE_ID must be '1' or '2'.")
        if self.node_priority <= 0:
            problems.append("NODE_PRIORITY must be a positive integer.")
        if not 1 <= self.max_upload_mb <= MAX_UPLOAD_MB_CEILING:
            problems.append(f"MAX_UPLOAD_MB must be between 1 and {MAX_UPLOAD_MB_CEILING}.")
        if not 1 <= self.heartbeat_interval <= 60:
            problems.append("HEARTBEAT_INTERVAL_SECONDS must be between 1 and 60.")
        if self.failure_timeout < self.heartbeat_interval * 2:
            problems.append(
                "FAILURE_TIMEOUT_SECONDS must be at least twice HEARTBEAT_INTERVAL_SECONDS."
            )
        if self.election_timeout < self.heartbeat_interval:
            problems.append("ELECTION_TIMEOUT_SECONDS must be at least HEARTBEAT_INTERVAL_SECONDS.")

        # A peer without its priority would be compared as 0 and every node
        # would elect itself. Refuse the configuration instead.
        for peer in self.peers:
            if peer not in self.peer_priorities:
                problems.append(f"PEER_PRIORITIES is missing an entry for {peer}.")
        for peer in self.peer_priorities:
            if peer not in self.peers:
                problems.append(f"PEER_PRIORITIES lists {peer} which is not in PEERS.")

        if self.storage_backend == "s3" and not self.bucket:
            problems.append("STORAGE_BACKEND=s3 requires S3_BUCKET.")

        if is_production(self.environment):
            if self.storage_backend != "s3":
                problems.append("Production must use STORAGE_BACKEND=s3, not the local dev store.")
            if not self.bucket:
                problems.append("S3_BUCKET is required in production.")
            if token_is_weak(self.internal_token):
                problems.append(
                    "INTERNAL_TOKEN must be a non-placeholder secret of at least "
                    f"{MIN_TOKEN_LENGTH} characters in production."
                )
            if self.endpoint_url:
                problems.append("S3_ENDPOINT_URL must be empty in production.")

        return problems

    def internal_token_is_weak(self) -> bool:
        return token_is_weak(self.internal_token)


def load(env: Mapping[str, str] | None = None) -> Settings:
    return Settings.from_env(env)