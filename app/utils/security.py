"""Request guards for internal and operator endpoints.

Two independent boundaries exist, and they protect different things:

* ``internal_only`` guards ``/internal/*``. Those frames are the transport of the
  Bully algorithm and the heartbeat, so they accept a shared cluster token *and*
  an optional source-address allow-list. Nginx additionally refuses the whole
  prefix, so the endpoints are never publicly reachable.
* ``admin_only`` guards operator actions such as forcing an election or seeding
  the archive.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
from functools import wraps

from flask import jsonify, request

from app.config import Config

logger = logging.getLogger(__name__)


def _token_valid(supplied: str, expected: str) -> bool:
    if not expected or not supplied:
        return False
    # Constant-time comparison: a length leak is still a leak.
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _source_allowed() -> bool:
    """Optional CIDR allow-list for node-to-node traffic.

    Empty means "no address restriction", which is correct inside a private
    Docker network. A deployment can pin it to the bridge subnet.
    """
    raw = (os.environ.get("INTERNAL_ALLOWED_CIDRS") or "").strip()
    if not raw:
        return True
    remote = request.headers.get("X-Forwarded-For", request.remote_addr or "")
    remote = remote.split(",")[0].strip()
    try:
        address = ipaddress.ip_address(remote)
    except ValueError:
        return False
    for chunk in raw.split(","):
        try:
            if address in ipaddress.ip_network(chunk.strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


def internal_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        supplied = request.headers.get("X-Internal-Token", "")
        if not _token_valid(supplied, Config.INTERNAL_TOKEN):
            logger.warning("Rejected internal call to %s: bad token", request.path)
            return (
                jsonify(
                    {
                        "success": False,
                        "error": "unauthorized",
                        "message": "A valid X-Internal-Token header is required.",
                    }
                ),
                401,
            )
        if not _source_allowed():
            logger.warning("Rejected internal call to %s: source not allowed", request.path)
            return (
                jsonify(
                    {
                        "success": False,
                        "error": "forbidden",
                        "message": "This source address may not call internal endpoints.",
                    }
                ),
                403,
            )
        return view(*args, **kwargs)

    return wrapper


def admin_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        supplied = request.headers.get("X-Admin-Token") or request.headers.get("X-Internal-Token", "")
        if not _token_valid(supplied, Config.ADMIN_TOKEN):
            return (
                jsonify(
                    {
                        "success": False,
                        "error": "unauthorized",
                        "message": "A valid X-Admin-Token header is required.",
                    }
                ),
                401,
            )
        return view(*args, **kwargs)

    return wrapper


def operator_token_hint() -> str:
    """Where to find the operator credential, without printing it."""
    return "Send the X-Admin-Token header (value of ADMIN_TOKEN in .env)."


__all__ = ["internal_only", "admin_only", "operator_token_hint"]