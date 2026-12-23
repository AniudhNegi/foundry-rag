"""Local projection and edge-triggered testable alert policy for ops telemetry."""

from collections import defaultdict
from dataclasses import dataclass
from math import ceil

from ..operations import SCHEMA, metric


def health_snapshot(*, oldest_enqueued_epoch_ms, now_epoch_ms, queue_depth, dead_letters):
    """Consume a trusted, complete queue sample; missing data is not zero."""
    if (type(now_epoch_ms) is not int or now_epoch_ms < 0 or type(queue_depth) is not int or queue_depth < 0
            or (queue_depth and (type(oldest_enqueued_epoch_ms) is not int
                                 or not 0 <= oldest_enqueued_epoch_ms <= now_epoch_ms))
            or (not queue_depth and oldest_enqueued_epoch_ms is not None)):
        raise ValueError("queue sample is incomplete or invalid")
    metric("queue_snapshot", queue_depth=queue_depth,
           oldest_queued_ms=now_epoch_ms - oldest_enqueued_epoch_ms if queue_depth else 0,
           dead_letters=dead_letters)


def dashboard(events):
    """Project a chronologically ordered, bounded observation window."""
    queue, freshness = None, None
    quality, traces = [], defaultdict(list)
    retries = tokens_in = tokens_out = cost = cost_samples = 0
    durations = defaultdict(list)
    query_durations = defaultdict(list)
    for event in events:
        if event.get("schema") != SCHEMA:
            continue
        kind = event["kind"]
        values = event.get("metrics")
        if kind == "span":
            trace = event["trace_id"]
            traces[trace].append({key: event[key] for key in (
                "span_id", "parent_span_id", "stage", "duration_ms", "outcome", "attempt", "reason_code")
                if key in event})
            retries += event["outcome"] == "retry"
            durations[event["stage"]].append(event["duration_ms"])
            if event.get("root_stage") == "query" or event["stage"] == "preview":
                query_durations[event["stage"]].append(event["duration_ms"])
        elif kind == "queue_snapshot":
            queue = values.copy()
        elif kind == "freshness":
            freshness = values["freshness_ms"]
        elif kind == "usage":
            tokens_in += values["input_tokens"]
            tokens_out += values["output_tokens"]
            if "estimated_cost_microunits" in values:
                cost += values["estimated_cost_microunits"]
                cost_samples += 1
        elif kind == "quality":
            quality.append(values.copy())
    p95 = {stage: sorted(samples)[ceil(.95 * len(samples)) - 1] for stage, samples in durations.items()}
    query_p95 = {stage: sorted(samples)[ceil(.95 * len(samples)) - 1] for stage, samples in query_durations.items()}
    return {"queue": queue, "retries": retries, "freshness_ms": freshness, "p95_ms_by_stage": p95,
            "query_p95_ms_by_stage": query_p95,
            "tokens": {"input": tokens_in, "output": tokens_out}, "estimated_cost_microunits": cost if cost_samples else None,
            "estimated_cost_samples": cost_samples, "quality_trend": quality, "traces": dict(traces)}


@dataclass(frozen=True)
class AlertPolicy:
    oldest_queued_ms: int = 60000
    dead_letters: int = 1
    query_p95_ms: int = 2000

    def __post_init__(self):
        if any(type(x) is not int or x < 1 for x in (self.oldest_queued_ms, self.dead_letters, self.query_p95_ms)):
            raise ValueError("alert thresholds must be positive integers")


class AlertGate:
    """Bounded test receiver; remember successful sends until the signal recovers."""

    def __init__(self, policy):
        self.policy = policy
        self.active = set()

    def check(self, snapshot, send):
        queue = snapshot["queue"]
        query = snapshot["p95_ms_by_stage"].get("query")
        candidates = {
            "oldest_queued": None if queue is None else queue["oldest_queued_ms"] >= self.policy.oldest_queued_ms,
            "dead_letter_backlog": None if queue is None else queue["dead_letters"] >= self.policy.dead_letters,
            "query_latency": None if query is None else query >= self.policy.query_p95_ms,
        }
        delivered = []
        for code, state in candidates.items():
            if state is False:
                self.active.discard(code)
            elif state and code not in self.active:
                if send(code) is True:
                    self.active.add(code)
                    delivered.append(code)
        return tuple(delivered)
