"""Normalize provider retry hints without retaining headers or bodies."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
import re

TRANSIENT_HTTP = frozenset({408, 429, 500, 502, 503, 504})
_BUDGET_SENTINEL = 61


def retry_after_seconds(headers, *, now=None):
    if headers is None:
        return 0
    selected = {str(key).casefold(): value for key, value in headers.items()
                if str(key).casefold() in {"retry-after", "retry-after-ms", "x-ms-retry-after-ms"}}
    delays = [0]
    for key, value in selected.items():
        if not isinstance(value, str):
            continue
        value = value.strip()
        if re.fullmatch(r"[0-9]+", value):
            if len(value.lstrip("0")) > 9:
                return _BUDGET_SENTINEL
            amount = int(value.lstrip("0") or "0")
            delays.append(amount if key == "retry-after" else (amount + 999) // 1000)
        elif key == "retry-after" and len(value) <= 80:
            try:
                when = parsedate_to_datetime(value)
                if when is not None and when.tzinfo is not None:
                    delays.append(ceil((when - (now or datetime.now(timezone.utc))).total_seconds()))
            except (ValueError, TypeError, OverflowError):
                pass
    return min(max(delays), _BUDGET_SENTINEL)
