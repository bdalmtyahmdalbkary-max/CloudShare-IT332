"""JSON-safe numeric conversion.

Python serialises ``float("inf")`` and ``float("nan")`` as the bare tokens
``Infinity``/``NaN``. Those are not valid JSON, and browsers reject them with a
``SyntaxError`` inside ``JSON.parse`` — the request "succeeds" at HTTP level while
the page silently loses every value in the body.

A node that has never received a heartbeat legitimately has an infinite age, so
the value must be representable. ``null`` is the honest JSON spelling for "no
measurement yet", and the client renders it as a dash.
"""

import math
from typing import Any, Optional


def finite_or_none(value: Any, digits: Optional[int] = None) -> Optional[float]:
    """Return a JSON-safe number, or ``None`` when it is not finite."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits) if digits is not None else number