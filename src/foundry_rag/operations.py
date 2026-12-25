"""Privacy-bounded operation spans and numeric snapshots for operators."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
import json
import logging
import time

from .contracts import digest
from .telemetry import start

SCHEMA = "foundry.ops.v1"
_ACTIVE = ContextVar("foundry_active_operation", default=None)
_SINK = ContextVar("foundry_operations_sink", default=None)
_CLOCK = ContextVar("foundry_monotonic", default=time.monotonic_ns)
_QUERY_RECEIPT = ContextVar("foundry_query_receipt", default=None)
_KINDS = {
    "queue_snapshot": {"queue_depth", "oldest_queued_ms", "dead_letters"},
    "freshness": {"freshness_ms"},
    "usage": {"input_tokens", "output_tokens", "estimated_cost_microunits"},
    "quality": {"cases", "citation_passes", "access_failures"},
    "model_transport": {"completed", "token_ms", "connect_ms", "request_ms",
                        "headers_ms", "body_ms", "decode_ms", "reused"},
}
_REQUIRED = {**_KINDS, "usage": {"input_tokens", "output_tokens"},
             "model_transport": {"completed", "token_ms"}}
_REASONS = frozenset({"timeout", "provider_rejected", "throttled", "processing_failed", "invalid_document",
                      "job_unavailable", "job_not_enrolled", "upload_not_eligible", "retry_budget"})


def enable_stage_operation_logs():
    """Enable only allowlisted operation JSON, never general request logging."""
    logger = logging.getLogger("foundry.operations")
    if not any(getattr(h, "name", "") == "foundry-stage-operations" for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.set_name("foundry-stage-operations")
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def _log(row):
    logging.getLogger("foundry.operations").info("%s", json.dumps(row, separators=(",", ":")))


def _emit(row):
    try:
        (_SINK.get() or _log)(row)
    except Exception:
        # Diagnostics must not turn a completed op into a retry or expose sink errors.
        pass


@contextmanager
def observe_with(sink, *, monotonic=time.monotonic_ns):
    """Set a trusted process-local sink/clock, used by the isolated acceptance."""
    st, ct = _SINK.set(sink), _CLOCK.set(monotonic)
    try:
        yield
    finally:
        _CLOCK.reset(ct)
        _SINK.reset(st)


@contextmanager
def capture_query_trace():
    """Capture the actual root query ID within one authorized response scope."""
    captured = []
    mark = _QUERY_RECEIPT.set(captured)
    try:
        yield captured
    finally:
        _QUERY_RECEIPT.reset(mark)


@dataclass
class Observation:
    span: object
    version: str
    attempt: int
    stage: str
    root_stage: str
    outcome: str = "ok"
    reason: str | None = None
    provider_status: int | None = None
    provider_retry_after_s: int | None = None

    def finish_as(self, outcome, reason=None):
        if outcome not in ("ok", "retry", "failed", "denied", "abstain"):
            raise ValueError("invalid operation outcome")
        self.outcome = outcome
        self.reason = reason if isinstance(reason, str) and reason in _REASONS else None


def note_provider_http_failure(status, retry_after):
    """Capture numeric status/hint from a trusted provider adapter, never bodies."""
    observer = _ACTIVE.get()
    if observer is None or type(status) is not int or not 400 <= status <= 599:
        return
    observer.provider_status = status
    observer.reason = "throttled" if status == 429 else "provider_rejected"
    if type(retry_after) is int and 0 <= retry_after <= 61:
        observer.provider_retry_after_s = retry_after


@contextmanager
def operation(stage, *, version=None, attempt=None, trusted_parent=None):
    parent = _ACTIVE.get()
    version = version or (parent.version if parent else digest("ops:unbound"))
    if attempt is None:
        attempt = parent.attempt if parent else 0
    metadata = parent.span.inject_queue() if parent else trusted_parent
    observer = Observation(start(stage, version, attempt, metadata), version, attempt, stage,
                           parent.root_stage if parent else stage)
    mark = _ACTIVE.set(observer)
    clock = _CLOCK.get()
    begin = clock()
    begin_utc_ms = time.time_ns() // 1_000_000
    try:
        yield observer
    except Exception as error:
        observer.finish_as("failed", observer.reason if observer.provider_status is not None else
                           "timeout" if isinstance(error, TimeoutError) else "processing_failed")
        raise
    finally:
        _ACTIVE.reset(mark)
        row = observer.span.finish(observer.outcome)
        row.update(schema=SCHEMA, kind="span", root_stage=observer.root_stage, duration_ms=max(0, (clock() - begin) // 1_000_000))
        # Actual wall-clock interval for correlating concurrent query spans.
        # Keep latency monotonic; ingestion/collector time is not request start.
        if observer.stage == observer.root_stage == "query":
            row.update(start_utc_ms=begin_utc_ms, end_utc_ms=time.time_ns() // 1_000_000)
            receipt = _QUERY_RECEIPT.get()
            if receipt is not None:
                receipt.append(row["trace_id"])
        if observer.reason is not None:
            row["reason_code"] = observer.reason
        if observer.provider_status is not None:
            row["provider_status"] = observer.provider_status
            if observer.provider_retry_after_s is not None:
                row["provider_retry_after_s"] = observer.provider_retry_after_s
        _emit(row)


def metric(kind, **values):
    if (kind not in _KINDS or not _REQUIRED[kind] <= values.keys() <= _KINDS[kind]
            or any(type(n) is not int or not 0 <= n <= 10**12 for n in values.values())):
        raise ValueError("invalid operator metric")
    if kind == "queue_snapshot" and values["queue_depth"] == 0 and values["oldest_queued_ms"] != 0:
        raise ValueError("empty queue cannot have an oldest age")
    if kind == "model_transport" and (values["completed"] not in (0, 1) or values.get("reused", 0) not in (0, 1)):
        raise ValueError("invalid model transport observation")
    if kind == "quality" and (values["citation_passes"] > values["cases"]
                              or values["access_failures"] > values["cases"]):
        raise ValueError("invalid evaluation counts")
    active = _ACTIVE.get()
    row = {"schema": SCHEMA, "kind": kind, "metrics": values}
    if active:
        context = active.span.finish("ok")
        row.update(trace_id=context["trace_id"], span_id=context["span_id"],
                   stage=active.stage, root_stage=active.root_stage)
    _emit(row)


@dataclass(frozen=True)
class TokenRates:
    """Operator-supplied observation-only rates, not billing configuration.

    Values are millionths of a currency unit per million tokens; configure one
    currency consistently for the reporting environment, or leave rates unset.
    """
    input_per_million: int
    output_per_million: int

    def __post_init__(self):
        if any(type(n) is not int or not 0 <= n <= 10**10
               for n in (self.input_per_million, self.output_per_million)):
            raise ValueError("invalid cost estimate parameters")

    def estimate(self, input_tokens, output_tokens):
        return int((Decimal(input_tokens * self.input_per_million
                            + output_tokens * self.output_per_million) / 10**6).to_integral_value())


def usage(payload, rates=None):
    """Record counts only from explicit validated provider usage fields."""
    if not isinstance(payload, dict) or not isinstance(payload.get("usage"), dict):
        return
    row = payload["usage"]
    prompt, completion = row.get("prompt_tokens"), row.get("completion_tokens", 0)
    if any(type(n) is not int or not 0 <= n <= 10**8 for n in (prompt, completion)):
        return
    values = {"input_tokens": prompt, "output_tokens": completion}
    if rates is not None:
        if not isinstance(rates, TokenRates):
            raise ValueError("invalid rates adapter")
        estimate = rates.estimate(prompt, completion)
        if estimate <= 10**12:
            values["estimated_cost_microunits"] = estimate
    metric("usage", **values)
