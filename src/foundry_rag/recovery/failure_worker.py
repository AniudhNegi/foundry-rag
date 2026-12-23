"""Persist terminal outcomes and drain a bounded, idempotent replay outbox."""

from datetime import timedelta, datetime, timezone
import hashlib
import json

from ..contracts import digest
from ..durable_pdf_worker import PdfJobRef
from ..extractors.pdf_checkpoints import ATTEMPTS, retry_delay
from ..observability.telemetry import start
from ..operations import operation


def tracked_orchestration(context, generation=0):
    ref = PdfJobRef(**context.get_input())
    result = {"state": "failed", "reason": "retry_budget"}
    attempt = polls = 0
    while attempt < ATTEMPTS:
        try:
            result = yield context.call_activity("t24_publish_pdf", {
                **ref.payload(), "generation": generation, "attempt": attempt,
            })
        except Exception:
            result = {"state": "transient", "retry_after": 0}
        if isinstance(result, dict) and result.get("state") in {"failed", "ready"}:
            break
        if isinstance(result, dict) and result.get("state") == "provider_pending":
            if result.get("retry_after") != 30 or polls >= 12:
                result = {"state": "failed", "reason": "retry_budget"}
                break
            polls += 1
            yield context.create_timer(context.current_utc_datetime + timedelta(seconds=30))
            continue
        if not isinstance(result, dict) or result.get("state") != "transient":
            result = {"state": "failed", "reason": "processing_failed"}
            break
        delay = retry_delay(ref.job_id, 1, attempt, result.get("retry_after"))
        if delay is None or attempt + 1 == ATTEMPTS:
            result = {"state": "failed", "reason": "retry_budget"}
            break
        now = context.current_utc_datetime
        deadline = now + timedelta(seconds=delay)
        not_before = result.get("not_before", 0)
        if type(not_before) is not int or not 0 <= not_before <= now.timestamp() + 65:
            result = {"state": "failed", "reason": "processing_failed"}
            break
        deadline = max(deadline, datetime.fromtimestamp(not_before, timezone.utc))
        yield context.create_timer(deadline)
        attempt += 1
    for write_attempt in range(3):
        try:
            saved = yield context.call_activity("t24_terminal", {
                **ref.payload(), "generation": generation, "outcome": result,
            })
            return saved
        except Exception:
            if write_attempt == 2:
                raise RuntimeError("terminal outcome persistence unavailable") from None
            yield context.create_timer(context.current_utc_datetime + timedelta(seconds=2))


def traced_attempt(ref, generation, attempt, journal, process, report):
    if type(generation) is not int or not 0 <= generation <= 3:
        raise ValueError("invalid replay generation")
    if type(attempt) is not int or not 0 <= attempt < ATTEMPTS:
        raise ValueError("invalid processing attempt")
    row = journal.read(ref)
    if row and (row["generation"] != generation or row["phase"] in {"ready", "failed"}):
        return {"state": "ready"} if row["phase"] == "ready" else {
            "state": "failed", "reason": "processing_failed",
        }
    if not row and generation:
        return {"state": "failed", "reason": "processing_failed"}
    job = journal.store.lookup_job(ref.source_key, ref.job_id)
    if job is None:
        return {"state": "failed", "reason": "job_unavailable"}
    trace = digest("t24_trace", ref.source_key, ref.job_id)[:32]
    span = start("queue", digest(job["tenant"], job["source"], job["version"]), attempt,
                 {"traceparent": "00-" + trace + "-0000000000000001-01"})
    result = None
    try:
        with operation("queue", version=digest(job["tenant"], job["source"], job["version"]),
                       attempt=attempt, trusted_parent=span.inject_queue()) as op:
            result = process()
            state = result.get("state") if isinstance(result, dict) else None
            reason = result.get("reason") if isinstance(result, dict) else None
            op.finish_as("ok" if state == "ready" else "retry" if state in ("transient", "provider_pending") else "failed",
                         "throttled" if state == "transient" else reason)
            return result
    finally:
        state = result.get("state") if isinstance(result, dict) else "failed"
        report({**span.finish("ok" if state == "ready" else "retry" if state in ("transient", "provider_pending") else "failed"),
                "replay_generation": generation, "job_key": ref.job_id})


async def drain_replays(journal, client, allowed):
    """One serialized starter. Restart after start-before-ack reuses the same instance."""
    for candidate in journal.query():
        ref = PdfJobRef(candidate["sourceKey"], candidate["job_id"])
        row = journal.read(ref)
        if not row or row["generation"] != candidate["generation"] or row["phase"] not in {"pending", "dispatched"}:
            continue
        generation = row["generation"]
        if not allowed(ref):
            journal.finish(ref, generation, {"state": "failed", "reason": "job_not_enrolled"})
            continue
        instance = digest("t24_replay", ref.instance, generation)
        status = await client.get_status(instance)
        if status:
            phase = getattr(status.runtime_status, "name", str(status.runtime_status)).split(".")[-1].lower()
            if phase in {"completed", "failed", "terminated", "canceled"}:
                output = getattr(status, "output", None)
                outcome = output if isinstance(output, dict) and output.get("state") in {"ready", "failed"} else {
                    "state": "failed", "reason": "processing_failed",
                }
                journal.finish(ref, generation, outcome)
                continue
        elif row["phase"] == "pending":
            started = await client.start_new("t24_replay_pdf", instance, {
                **ref.payload(), "generation": generation,
            })
            if started != instance:
                raise RuntimeError("replay dispatch not confirmed")
        else:
            journal.finish(ref, generation, {"state": "failed", "reason": "processing_failed"})
            continue
        journal.dispatched(ref, generation)  # CAS touch also rotates the bounded scan.


def consume_dead_letter(raw, *, register, journal, store):
    """Untrusted dead letters are never used as URLs, credentials or error messages."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 1024 * 1024:
        raise ValueError("dead letter exceeds bound")
    try:
        body = json.loads(raw)
        events = body if isinstance(body, list) else [body]
        if not 1 <= len(events) <= 64:
            raise ValueError
    except (ValueError, RecursionError):
        events = [None]
    associated = 0
    for index, event in enumerate(events):
        try:
            if not isinstance(event, dict):
                raise ValueError
            refs = register(json.dumps(event).encode())
            if not refs:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            key = digest("t24_delivery", hashlib.sha256(raw).hexdigest(), index)
            store.create("jobs", {"id": key, "sourceKey": key, "kind": "t24_quarantine",
                                  "reason": "invalid_delivery", "ttl": -1})
            continue
        for ref in refs:
            journal.finish(ref, 0, {"state": "failed", "reason": "event_delivery_failed"})
            associated += 1
    return {"associated_jobs": associated}
