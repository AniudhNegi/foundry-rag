"""Bounded T42 workload orchestration; callbacks must target the private synthetic API.

Client observations are NOT ingestion/query trace receipts. Join against actual
service telemetry before using load_measurement.summarize.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Barrier
import re
import time


_QUERY_COUNT = 304
_CONCURRENCY = 8
_INGEST_COUNT = 30
_HASH = re.compile(r"[a-f0-9]{64}")
_MODALITIES = {"pdf", "text", "image", "audio", "video"}


def reviewed_fixtures(directory, rows):
    """Accept exactly 30 distinct pre-reviewed generated files, never raw user data."""
    root = Path(directory).resolve(strict=True)
    if not root.is_dir() or type(rows) is not list or len(rows) != _INGEST_COUNT:
        raise ValueError("exact 30-fixture manifest required")
    result, seen = [], set()
    for item in rows:
        if set(item) != {"file", "sha256", "modality", "bytes", "media_ms", "normal_size_reviewed"}:
            raise ValueError("unexpected fixture fields")
        name = item["file"]
        if (not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+", name)
                or item["modality"] not in _MODALITIES
                or item["normal_size_reviewed"] is not True
                or not isinstance(item["sha256"], str) or not _HASH.fullmatch(item["sha256"])
                or item["sha256"] in seen or type(item["bytes"]) is not int or item["bytes"] <= 0):
            raise ValueError("fixture is not uniquely reviewed")
        duration = item["media_ms"]
        if ((item["modality"] in {"audio", "video"} and (type(duration) is not int or duration <= 0))
                or (item["modality"] not in {"audio", "video"} and duration is not None)):
            raise ValueError("missing or unexpected reviewed media duration")
        file = root / name
        if file.is_symlink() or not file.is_file() or file.stat().st_size != item["bytes"]:
            raise ValueError("fixture differs from reviewed file")
        with file.open("rb") as stream:
            if sha256(stream.read()).hexdigest() != item["sha256"]:
                raise ValueError("fixture does not match review digest")
        seen.add(item["sha256"])
        result.append((dict(item), file))
    return tuple(result)


def run_queries(request, cases, *, deadline, clock=time.time):
    """304 single-attempt queries in 38 eight-request waves.

    request(case, timeout_seconds) must perform a single API call and return
    ok/expected_denial/error/timeout or {outcome, trace_id} after bounded I/O and citation validation.
    The barrier synchronizes dispatch, not proof of server-side overlap.
    """
    if not isinstance(cases, (tuple, list)) or not cases:
        raise ValueError("reviewed answer cases required")
    observations, seen_traces = [], set()
    with ThreadPoolExecutor(max_workers=_CONCURRENCY) as pool:
        for wave in range(_QUERY_COUNT // _CONCURRENCY):
            if clock() >= deadline:
                break
            gate = Barrier(_CONCURRENCY)

            def call(index):
                case = cases[index % len(cases)]
                gate.wait(timeout=5)
                start = clock()
                if start >= deadline:
                    return None
                trace = None
                try:
                    outcome = request(case, min(25, deadline - start))
                    if isinstance(outcome, dict):
                        candidate = outcome.get("trace_id")
                        if (set(outcome) == {"outcome", "trace_id"} and isinstance(candidate, str)
                                and re.fullmatch(r"[a-f0-9]{32}", candidate) and int(candidate, 16)):
                            trace, outcome = candidate, outcome["outcome"]
                        else:
                            outcome = "error"
                    if not isinstance(outcome, str) or outcome not in {"ok", "expected_denial", "error", "timeout"}:
                        outcome = "error"
                except TimeoutError:
                    outcome = "timeout"
                except Exception:
                    outcome = "error"
                row = {"ordinal": index, "start_ms": int(start * 1000),
                       "end_ms": int(clock() * 1000), "outcome": outcome}
                if trace:
                    row["trace_id"] = trace
                return row
            futures = [pool.submit(call, wave * _CONCURRENCY + i) for i in range(_CONCURRENCY)]
            for future in futures:
                row = future.result()
                if row is not None:
                    trace = row.get("trace_id")
                    if trace:
                        if trace in seen_traces:
                            row["outcome"] = "error"
                        seen_traces.add(trace)
                    observations.append(row)
            # Stop further billable activity after any scope/availability failure.
            if len(observations) != (wave + 1) * _CONCURRENCY or any(
                    row["outcome"] != "ok" for row in observations[-_CONCURRENCY:]):
                break
    return observations


def run_ingestions(fixtures, upload, read_status, *, deadline, clock=time.time, sleep=time.sleep):
    """Upload each approved fixture once then poll only returned source IDs.

    upload(item, path, timeout_seconds) returns opaque source ID; read_status
    returns ready/error/pending. No retry of ambiguous uploads or non-ready writes.
    """
    if len(fixtures) != _INGEST_COUNT:
        raise ValueError("exact 30 reviewed fixtures required")
    results, pending, used = [], {}, set()
    for item, path in fixtures:
        start = clock()
        if start >= deadline:
            break
        row = {"sha256": item["sha256"], "start_ms": int(start * 1000), "source_id": None}
        try:
            source_id = upload(item, path, min(25, deadline - start))
            if not isinstance(source_id, str) or not _HASH.fullmatch(source_id) or source_id in used:
                raise ValueError("invalid or duplicate source")
            row["source_id"] = source_id
            used.add(source_id)
            pending[source_id] = row
        except Exception:
            row.update(end_ms=int(clock() * 1000), outcome="error")
            results.append(row)
            break  # ambiguous upload is never retried
    while pending and clock() < deadline:
        for source, row in list(pending.items()):
            now = clock()
            if now >= deadline:
                break
            try:
                state = read_status(source, min(25, deadline - now))
            except Exception:
                state = "error"
            if state in {"ready", "error"}:
                row.update(end_ms=int(clock() * 1000), outcome=state)
                results.append(row)
                del pending[source]
            elif state != "pending":
                row.update(end_ms=int(clock() * 1000), outcome="error")
                results.append(row)
                del pending[source]
        if pending:
            sleep(max(0, min(5, deadline - clock())))
    for row in pending.values():
        row.update(end_ms=int(clock() * 1000), outcome="timeout")
        results.append(row)
    return results
