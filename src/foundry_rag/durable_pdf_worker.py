"""Dispatch previously authorized immutable PDF jobs and replay safe publication."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil
import json
import re

from azure.core.exceptions import HttpResponseError, ServiceRequestError, ServiceResponseError

from .azure_blob import BlobError
from .azure_models import FoundryError
from .azure_search import SearchError
from .blob_ingress import BlobDiscovery
from .contracts import digest
from .pdf_checkpoints import ATTEMPTS, retry_delay
from .private_formats import DEFAULT, check_formats, from_name
from .azure_speech import SpeechError
from .azure_document_ocr import OCRError
from .azure_video_indexer import VideoIndexerError, VideoIndexerPending
from .provider_retry import TRANSIENT_HTTP, retry_after_seconds
from .publication import PublicationNotVisible

_ID = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class PdfJobRef:
    source_key: str
    job_id: str

    def __post_init__(self):
        if any(not isinstance(key, str) or not _ID.fullmatch(key)
               for key in (self.source_key, self.job_id)):
            raise ValueError("invalid durable PDF job reference")

    @property
    def instance(self):
        return digest("t23-durable-pdf-v1", self.source_key, self.job_id)

    def payload(self):
        return {"source_key": self.source_key, "job_id": self.job_id}


def queue_refs(raw, *, blobs, entries, store, pipeline, private_formats=DEFAULT):
    """Turn Entra-enrolled, version-verified Event Grid deliveries into opaque IDs."""
    check_formats(private_formats)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 1024 * 1024:
        raise ValueError("invalid ingest delivery size")
    body = json.loads(raw)
    events = body if isinstance(body, list) else [body]
    if not 1 <= len(events) <= 64 or any(
            not isinstance(event, dict) or event.get("eventType") not in {
                "Microsoft.Storage.BlobCreated", "Microsoft.Storage.BlobDeleted",
            } for event in events):
        raise ValueError("unsupported ingest delivery")
    # Do not acknowledge deletions through this processing route.
    if any(event["eventType"] == "Microsoft.Storage.BlobDeleted" for event in events):
        raise ValueError("delivery requires deletion reconciliation")

    refs = {}

    def register(entry, job):
        if from_name(job["name"], private_formats, prefix=entry.prefix) is not None:
            ref = PdfJobRef(job["sourceKey"], job["id"])
            refs[ref.instance] = ref

    discovery = BlobDiscovery(blobs, entries, store, pipeline, process=register)
    for event in events:
        discovery.event(event)
    return tuple(refs.values())


async def dispatch(refs, client):
    """Requires one serialized starter per task hub; host scaling is not implicit."""
    for ref in refs:
        if await client.get_status(ref.instance):
            continue
        started = await client.start_new("t23_durable_pdf", ref.instance, ref.payload())
        if started != ref.instance:
            raise RuntimeError("durable PDF start was not confirmed")


def throttled(delay):
    result = {"state": "transient", "retry_after": delay}
    if 0 < delay <= 60:
        # The storage queue's timer deadline can be rounded down to seconds.
        result["not_before"] = ceil(datetime.now(timezone.utc).timestamp()) + delay
    return result


def run_publication(ref, *, store, entries, pipeline, source_binding, processor):
    """Resolve the strong job and source reads on every attempt, not from queue data."""
    job = store.lookup_job(ref.source_key, ref.job_id)
    if not job or job.get("pipeline") != pipeline:
        return {"state": "failed", "reason": "job_unavailable"}
    match = [entry for entry in entries if (entry.tenant, entry.collection, entry.policy)
             == (job.get("tenant"), job.get("collection"), job.get("policy"))]
    if len(match) != 1 or not source_binding(job, match[0]):
        return {"state": "failed", "reason": "job_not_enrolled"}
    try:
        outcome = processor(match[0], job)
    except PublicationNotVisible:
        # Re-enter through the job and source checks; retain the existing retry budget.
        return throttled(3)
    except ValueError:
        # Malformed or unsupported document data is terminal, not a provider
        # outage. Never put parser messages, paths or document bytes in history.
        return {"state": "failed", "reason": "invalid_document"}
    except (TimeoutError, ServiceRequestError, ServiceResponseError):
        return {"state": "transient", "retry_after": 0}
    except HttpResponseError as error:
        if error.status_code in TRANSIENT_HTTP:
            headers = error.response.headers if error.response is not None else None
            return throttled(retry_after_seconds(headers))
        return {"state": "failed", "reason": "provider_rejected"}
    except VideoIndexerPending:
        return {"state": "provider_pending", "retry_after": 30}
    except (FoundryError, SearchError, BlobError, SpeechError, OCRError, VideoIndexerError) as error:
        if error.status in TRANSIENT_HTTP or error.transient:
            return throttled(error.retry_after)
        return {"state": "failed", "reason": "provider_rejected"}
    return {"state": "ready"} if outcome in ("published", "already_published") else {
        "state": "failed", "reason": "upload_not_eligible",
    }


def orchestrate_publication(context):
    try:
        ref = PdfJobRef(**context.get_input())
    except (ValueError, TypeError):
        return {"state": "failed", "reason": "invalid_job_reference"}
    attempt = polls = 0
    while attempt < ATTEMPTS:
        try:
            result = yield context.call_activity("t23_publish_pdf", ref.payload())
        except Exception:
            # Worker death is retriable; the activity reuses versioned page artifacts.
            result = {"state": "transient", "retry_after": 0}
        if isinstance(result, dict) and result.get("state") == "provider_pending":
            if result.get("retry_after") != 30 or polls >= 12:
                return {"state": "failed", "reason": "retry_budget"}
            polls += 1
            yield context.create_timer(context.current_utc_datetime + timedelta(seconds=30))
            continue
        if not isinstance(result, dict) or result.get("state") != "transient":
            return result if isinstance(result, dict) else {"state": "failed", "reason": "invalid_result"}
        delay = retry_delay(ref.job_id, 1, attempt, result.get("retry_after"))
        if delay is None or attempt + 1 == ATTEMPTS:
            return {"state": "failed", "reason": "retry_budget"}
        now = context.current_utc_datetime
        deadline = now + timedelta(seconds=delay)
        if "not_before" in result:
            seconds = result["not_before"]
            if type(seconds) is not int or seconds < 0 or seconds > now.timestamp() + 65:
                return {"state": "failed", "reason": "invalid_retry_deadline"}
            deadline = max(deadline, datetime.fromtimestamp(seconds, tz=timezone.utc))
        yield context.create_timer(deadline)
        attempt += 1
