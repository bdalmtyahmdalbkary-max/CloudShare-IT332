"""In-process record of the objects this node has just stored.

The console shows the last few uploads of *this* node so a demonstrator can point
at a key immediately, without reading the response body of a terminal command.
It is a convenience index, never the source of truth: the bucket listing and the
``head_object`` proof are what establish that a file exists.

Bounded on purpose — a long-running node must not grow this list forever — and
guarded by a lock because request threads write to it concurrently.
"""

import threading
import time
from typing import List, Optional

MAX_ENTRIES = 20

_lock = threading.Lock()
_entries: List[dict] = []


def record(entry: dict) -> None:
    with _lock:
        _entries.insert(0, {**entry, "recorded_at": time.time()})
        del _entries[MAX_ENTRIES:]


def recent(limit: int = 10) -> List[dict]:
    with _lock:
        return [dict(item) for item in _entries[:limit]]


def find(key: str) -> Optional[dict]:
    with _lock:
        for item in _entries:
            if item.get("object_key") == key:
                return dict(item)
    return None


def clear() -> None:
    """Test helper: each test starts with an empty index."""
    with _lock:
        _entries.clear()