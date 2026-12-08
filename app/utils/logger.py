"""Structured logging setup shared by every module."""

from __future__ import annotations

import logging
import os
import sys

FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
_CONFIGURED = False


def setup_logging(level: str | None = None) -> logging.Logger:
    """Configure the root logger once per process.

    Gunicorn imports the app in each worker, so the guard prevents duplicated
    handlers and therefore duplicated heartbeat lines in the console.
    """
    global _CONFIGURED
    resolved = (level or os.environ.get("LOG_LEVEL") or "INFO").upper()

    root = logging.getLogger()
    if not _CONFIGURED:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(FORMAT))
        root.handlers = [handler]
        _CONFIGURED = True

    root.setLevel(getattr(logging, resolved, logging.INFO))
    # boto3 logs every request at DEBUG and drowns the coordination log.
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return logging.getLogger("cloudstore")