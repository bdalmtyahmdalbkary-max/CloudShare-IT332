"""Thread-safe upload counters for this node's console.

These are *process* counters, and the console labels them that way. Totals for
the whole bucket are read from S3 instead — this module only answers "how many
uploads has this node accepted or rejected since it started", which is the one
number local bookkeeping can honestly provide.
"""

import threading
import time
from typing import Dict, Optional

_lock = threading.Lock()
_successes = 0
_failures = 0
_failures_by_code: Dict[str, int] = {}
_bytes_stored = 0
_last_success_at: Optional[float] = None
_last_failure_at: Optional[float] = None


def record_success(size_bytes: int = 0) -> None:
    global _successes, _bytes_stored, _last_success_at
    with _lock:
        _successes += 1
        _bytes_stored += max(0, int(size_bytes))
        _last_success_at = time.time()


def record_failure(code: str) -> None:
    global _failures, _last_failure_at
    with _lock:
        _failures += 1
        _last_failure_at = time.time()
        key = code or "unknown"
        _failures_by_code[key] = _failures_by_code.get(key, 0) + 1


def snapshot() -> dict:
    with _lock:
        return {
            "successes": _successes,
            "failures": _failures,
            "failures_by_code": dict(_failures_by_code),
            "bytes_stored": _bytes_stored,
            "last_success_at": _last_success_at,
            "last_failure_at": _last_failure_at,
        }


def reset() -> None:
    """Test helper: counters are process-wide, so each test starts clean."""
    global _successes, _failures, _bytes_stored, _last_success_at, _last_failure_at
    with _lock:
        _successes = 0
        _failures = 0
        _bytes_stored = 0
        _last_success_at = None
        _last_failure_at = None
        _failures_by_code.clear()