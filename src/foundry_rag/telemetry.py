"""Minimal W3C context and allowlisted structured spans for trusted queues."""

import re
import secrets
import time

TRACEPARENT = re.compile(r"00-([a-f0-9]{32})-([a-f0-9]{16})-(00|01)")
VERSION = re.compile(r"[a-f0-9]{64}")
STAGES = {"upload", "queue", "extract", "chunk", "embed", "index", "retrieve", "rerank",
          "generate", "evaluate", "query", "publish", "preview"}
OUTCOMES = {"ok", "retry", "failed", "denied", "abstain"}


def new_id(size):
    value = secrets.token_hex(size)
    while not int(value, 16):
        value = secrets.token_hex(size)
    return value


def start(stage, version_key, attempt, trusted_queue_metadata=None):
    """Start a span, reading only traceparent from an authenticated broker."""
    if stage not in STAGES or not isinstance(version_key, str) or not VERSION.fullmatch(version_key):
        raise ValueError("stage and opaque version key required")
    if type(attempt) is not int or attempt < 0:
        raise ValueError("attempt must be a nonnegative integer")
    raw = (trusted_queue_metadata or {}).get("traceparent")
    parent = TRACEPARENT.fullmatch(raw) if isinstance(raw, str) else None
    if parent and int(parent[1], 16) and int(parent[2], 16):
        trace_id, parent_id, flags = parent.groups()
    else:
        trace_id, parent_id, flags = new_id(16), None, "00"
    return Span(trace_id, parent_id, flags, stage, version_key, attempt)


class Span:
    def __init__(self, trace_id, parent_id, flags, stage, version_key, attempt):
        self._trace_id, self._parent_id, self._flags = trace_id, parent_id, flags
        self._span_id = new_id(8)
        self._stage, self._version_key, self._attempt = stage, version_key, attempt
        self._start = time.monotonic_ns()

    def inject_queue(self):
        return {"traceparent": f"00-{self._trace_id}-{self._span_id}-{self._flags}"}

    def finish(self, outcome):
        if outcome not in OUTCOMES:
            raise ValueError("invalid outcome")
        return {
            "trace_id": self._trace_id, "span_id": self._span_id,
            "parent_span_id": self._parent_id, "stage": self._stage,
            "version_key": self._version_key, "attempt": self._attempt,
            "duration_ms": (time.monotonic_ns() - self._start) // 1_000_000,
            "outcome": outcome,
        }
