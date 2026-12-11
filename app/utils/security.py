"""Internal endpoint protection.

Node-to-node routes must not be callable from the public internet. Two layers:
a shared token header (constant-time comparison) and a private-source check.
Requests proxied by Nginx from the host arrive with a public-looking address, so
the token remains the authoritative control — and Nginx blocks ``/internal/``
outright (see ``nginx/nginx.conf``).

The token is read from the *running* app configuration rather than the imported
``Config`` class, so a test, a lab profile or a per-node override is honoured
instead of silently validating against another deployment's secret.
"""

import hmac
from functools import wraps
from ipaddress import ip_address

from flask import current_app, jsonify, request

PRIVATE_PREFIXES = ("127.", "172.", "10.", "192.168.")


def _configured_token() -> str:
    try:
        return current_app.config.get("INTERNAL_TOKEN") or ""
    except RuntimeError:  # outside an app context (unit tests of the helper)
        from app.config import Config

        return Config.INTERNAL_TOKEN or ""


def _is_private(remote_addr: str | None) -> bool:
    if not remote_addr:
        return False
    try:
        parsed = ip_address(remote_addr)
        return parsed.is_private or parsed.is_loopback
    except ValueError:
        return remote_addr.startswith(PRIVATE_PREFIXES)


def internal_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        token = _configured_token()
        if token:
            supplied = request.headers.get("X-Internal-Token", "")
            if not hmac.compare_digest(supplied, token):
                return jsonify({"error": "forbidden", "detail": "invalid internal token"}), 403

        if not _is_private(request.remote_addr):
            return jsonify({"error": "forbidden", "detail": "internal endpoints are not public"}), 403

        return view(*args, **kwargs)

    return wrapper