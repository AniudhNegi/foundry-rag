"""T42: summarize bounded operator receipts. No deployment or provider calls."""
from collections import Counter
from math import ceil
import re

from .evaluation.release_gates import Sample, assess

TRACE = re.compile(r"[a-f0-9]{32}")
SHA = re.compile(r"[a-f0-9]{40}")
VERSION = re.compile(r"[a-f0-9]{64}")
MODALITIES = {"pdf", "text", "code", "image", "audio", "video"}


def integer(value, low=0, high=10**15):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("invalid measurement integer")
    return value


def match(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) and int(value, 16) != 0


def p95(values):
    return sorted(values)[ceil(len(values) * .95) - 1] if values else None


def summarize(record):
    """Report measurements separately from authenticity, target and release approval."""
    environment = record.get("environment")
    if environment not in {"local", "staging"} or not match(SHA, record.get("commit")):
        raise ValueError("expected scoped local or staging run")
    if not isinstance(record.get("run"), str) or not re.fullmatch(r"[a-z0-9-]{8,64}", record["run"]):
        raise ValueError("invalid run identity")
    start, stop = integer(record.get("start_ms"), 1), integer(record.get("end_ms"), 1)
    if not 0 < stop - start <= 24 * 60 * 60 * 1000:
        raise ValueError("invalid bounded measurement window")
    concurrency = integer(record.get("concurrency"), 1, 8)
    trace_ids, versions = set(), set()
    query_latencies, ingest_latencies, normal_latencies, intervals = {}, [], [], []
    results, ingest_results, modalities = Counter(), Counter(), Counter()
    query, ingest = record.get("queries"), record.get("ingestions")
    if not isinstance(query, list) or not isinstance(ingest, list):
        raise ValueError("expected query and ingestion observations")

    def span(row):
        trace = row.get("trace_id")
        if not match(TRACE, trace) or trace in trace_ids:
            raise ValueError("missing or duplicate trace")
        a, b = integer(row.get("start_ms"), start, stop), integer(row.get("end_ms"), start, stop)
        if b <= a:
            raise ValueError("invalid observation duration")
        trace_ids.add(trace)
        return a, b

    for row in query:
        a, b = span(row)
        outcome = row.get("outcome")
        if outcome not in {"ok", "expected_denial", "error", "timeout"}:
            raise ValueError("unknown query outcome")
        results[outcome] += 1
        trace = row["trace_id"]
        intervals.extend(((a, 1, trace), (b, -1, trace)))
        if outcome == "ok":
            query_latencies[trace] = b - a
    active, eligible, peak = set(), set(), 0
    last = None
    for at, delta, trace in sorted(intervals):
        if last is not None and at > last and len(active) == 8:
            eligible.update(active)
        if delta == 1:
            active.add(trace)
        else:
            active.remove(trace)
        peak = max(len(active), peak)
        last = at
    eight_concurrent = [query_latencies[t] for t in eligible if t in query_latencies]
    if peak > concurrency:
        raise ValueError("observed concurrency exceeds reviewed bound")

    workload = []
    for row in ingest:
        a, b = span(row)
        version = row.get("version_key")
        if not match(VERSION, version) or version in versions:
            raise ValueError("missing or duplicate immutable source version")
        versions.add(version)
        modality = row.get("modality")
        outcome = row.get("outcome")
        if modality not in MODALITIES or outcome not in {"ready", "error", "timeout"}:
            raise ValueError("unknown ingestion observation")
        size = integer(row.get("bytes"), 1)
        duration = row.get("media_ms")
        if modality in {"audio", "video"}:
            integer(duration, 1)
        elif duration is not None:
            raise ValueError("unexpected media duration")
        normal = row.get("normal_size_reviewed")
        if type(normal) is not bool:
            raise ValueError("must classify each input size explicitly")
        workload.append({"modality": modality, "bytes": size, "media_ms": duration, "normal_size_reviewed": normal})
        modalities[modality] += 1
        ingest_results[outcome] += 1
        if outcome == "ready":
            ingest_latencies.append(b - a)
            if normal:
                normal_latencies.append(b - a)

    snapshots = record.get("queue_snapshots")
    if not isinstance(snapshots, list):
        raise ValueError("expected queue snapshots")
    previous = start - 1
    max_depth, max_age, max_dead, positive_at, recovery = 0, 0, 0, None, None
    for row in snapshots:
        at = integer(row.get("at_ms"), start, stop)
        depth = integer(row.get("depth"))
        age = integer(row.get("oldest_ms"))
        max_dead = max(max_dead, integer(row.get("dead_letters")))
        if at <= previous or (depth == 0 and age != 0):
            raise ValueError("invalid queue observation")
        previous = at
        max_depth, max_age = max(max_depth, depth), max(max_age, age)
        if depth and positive_at is None:
            positive_at = at
        elif depth == 0 and positive_at is not None:
            recovery = max(recovery or 0, at - positive_at)
            positive_at = None
    if positive_at is not None:
        recovery = None  # Do not declare a drain if the final backlog remains.

    cost = record.get("cost", {})
    posted, reserve, tax = (integer(cost.get(k)) for k in ("posted_paise", "unsettled_reserve_paise", "tax_reserve_paise"))
    projected = posted + reserve + tax
    if cost.get("currency") != "INR" or type(cost.get("settled")) is not bool:
        raise ValueError("expected INR cost receipt and settlement state")
    cap = integer(cost.get("project_cap_paise", 500000), 500000, 750000)
    if cap != 500000 and (cap not in {700000, 750000}
                          or not record["run"].startswith("c41")
                          or not match(VERSION, cost.get("project_cap_approval_sha256"))):
        raise ValueError("revised cap requires exact combined-run approval evidence")
    if cap == 750000:
        # This is a measurement receipt, not spending authority. The revised
        # budget is permitted only for the five-input, video-deferred run.
        if (not re.fullmatch(r"c41f[a-z0-9]{4,8}", record["run"])
                or record.get("release_profile") != "five-modalities-video-parked"
                or "video" in modalities):
            raise ValueError("revised cap requires five-input release evidence")
        if not cost["settled"] and (reserve < 150000 or tax < 50000):
            raise ValueError("unsettled revised cap requires full prior reserves")
    seconds = (stop - start) / 1000
    trace_set = record["run"]
    samples = {}
    if concurrency == peak == 8 and eight_concurrent:
        samples["query_p95_ms_at_8_concurrent"] = Sample(p95(eight_concurrent), len(eight_concurrent), environment, trace_set)
    if normal_latencies:
        samples["publication_p95_ms_normal_inputs"] = Sample(p95(normal_latencies), len(normal_latencies), environment, trace_set)
    comparison = assess(samples)
    return {"environment": environment, "commit": record["commit"], "run": trace_set,
            "authenticity_requires_operator_verification": True, "deployment_authorized": False,
            "window_seconds": seconds, "query": {"attempted": len(query), "peak_concurrency": peak,
                "outcomes": dict(results), "p95_success_ms": p95(query_latencies.values()),
                "successful_at_8_concurrent": len(eight_concurrent),
                "successful_per_second": len(query_latencies) / seconds,
                "error_rate": (results["error"] + results["timeout"]) / len(query) if query else None},
            "ingestion": {"attempted": len(ingest), "modalities": dict(modalities), "workload": workload,
                "outcomes": dict(ingest_results), "p95_ready_ms": p95(ingest_latencies),
                "p95_normal_ready_ms": p95(normal_latencies), "ready_per_second": len(ingest_latencies) / seconds,
                "error_rate": (ingest_results["error"] + ingest_results["timeout"]) / len(ingest) if ingest else None},
            "queue": {"samples": len(snapshots), "max_depth": max_depth if snapshots else None,
                "max_oldest_ms": max_age if snapshots else None, "observed_drain_ms": recovery,
                "max_dead_letters": max_dead if snapshots else None,
                "final_depth": snapshots[-1]["depth"] if snapshots else None},
            "cost": {"posted_paise": posted, "unsettled_reserve_paise": reserve, "tax_reserve_paise": tax,
                "settled": cost["settled"], "conservative_total_paise": projected,
                "project_cap_paise": cap, "remaining_cap_paise": max(0, cap - projected), "cap_exceeded": projected > cap},
            "comparison": comparison, "staging_signoff": False}
