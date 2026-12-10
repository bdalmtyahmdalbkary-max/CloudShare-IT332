"""Flask-facing configuration object.

The rules live in :mod:`app.settings`; this module only maps the parsed
environment onto class attributes for ``app.config.from_object``.
"""

from __future__ import annotations

import os

from app.settings import Settings, load

_SETTINGS: Settings = load()


def _local_root() -> str:
    if _SETTINGS.local_storage_root:
        return _SETTINGS.local_storage_root
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "instance", "storage")


class Config:
    ENVIRONMENT = _SETTINGS.environment

    NODE_ID = _SETTINGS.node_id
    NODE_PRIORITY = _SETTINGS.node_priority
    NODE_PORT = _SETTINGS.node_port

    PEERS = _SETTINGS.peers
    PEER_PRIORITIES = _SETTINGS.peer_priorities

    STORAGE_BACKEND = _SETTINGS.storage_backend
    S3_BUCKET = _SETTINGS.bucket
    S3_REGION = _SETTINGS.region
    S3_ENDPOINT_URL = _SETTINGS.endpoint_url
    DOC_PREFIX = _SETTINGS.doc_prefix
    META_PREFIX = _SETTINGS.meta_prefix
    LOCAL_STORAGE_ROOT = _local_root()

    MAX_UPLOAD_MB = _SETTINGS.max_upload_mb
    MAX_CONTENT_LENGTH = _SETTINGS.max_upload_mb * 1024 * 1024

    HEARTBEAT_INTERVAL = _SETTINGS.heartbeat_interval
    FAILURE_TIMEOUT = _SETTINGS.failure_timeout
    ELECTION_TIMEOUT = _SETTINGS.election_timeout
    PRESIGN_EXPIRY = _SETTINGS.presign_expiry

    INTERNAL_TOKEN = _SETTINGS.internal_token
    ADMIN_TOKEN = _SETTINGS.admin_token or _SETTINGS.internal_token

    ALLOWED_EXTENSIONS = {
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".txt", ".csv", ".json", ".md", ".rtf", ".xml",
        ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg",
        ".zip", ".tar", ".gz", ".log", ".py", ".html", ".css", ".js",
    }
    CATEGORIES = ("Reports", "Contracts", "Invoices", "Research", "Media", "Other")

    @classmethod
    def is_production(cls) -> bool:
        # Read the class attribute, not the imported settings snapshot, so this
        # predicate always agrees with the other Config values in the process.
        return str(cls.ENVIRONMENT).strip().lower() in {"production", "prod"}

    @classmethod
    def validate(cls) -> list[str]:
        return _SETTINGS.validate()


SETTINGS = _SETTINGS

__all__ = ["Config", "SETTINGS"]