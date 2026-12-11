"""Internal endpoint protection.

Node-to-node routes must not be callable from the public internet. Two layers:
a shared token header (constant-time comparison) and a Docker-network source
check. Requests proxied by Nginx from the host arrive with a public-looking
address, so the token remains the authoritative control.
"""

import hmac
from functools import wraps
from ipaddress import ip_address

from flask import jsonify, request

from app.config import Config

PRIVATE_PREFIXES = ("127.", "172.", "10.", "192.168.", "::1")


def _is_private(remote_addr: str | None) -> bool:
    if not remote_addr:
        return False
    try:
        return ip_address(remote_addr).is_private or str(ip_address(remote_addr)) == "::1"
    except ValueError:
        return remote_addr.startswith(PRIVATE_PREFIXES)


def internal_only(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if Config.INTERNAL_TOKEN:
            supplied = request.headers.get("X-Internal-Token", "")
            if not hmac.compare_digest(supplied, Config.INTERNAL_TOKEN):
                return jsonify({"error": "forbidden", "detail": "invalid internal token"}), 403

        if not _is_private(request.remote_addr):
            return jsonify({"error": "forbidden", "detail": "internal endpoints are not public"}), 403

        return view(*args, **kwargs)

    return wrapper