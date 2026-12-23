"""Versioned PDF extraction checkpoints for the isolated Durable Functions probe.

Document bytes and page text stay in the configured artifact store. Orchestration
history contains only an immutable document digest, page bounds and status codes.
"""

from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from itertools import islice
from pathlib import Path
import json
import os
import re
import tempfile

from pypdf import PdfReader, __version__

PAGE_LIMIT = 160
PDF_LIMIT = 12 * 1024 * 1024
TEXT_LIMIT = 2_000_000
RANGE_SIZE = 8
CONCURRENCY = 3
ATTEMPTS = 4
MAX_DELAY = 60


def document_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("invalid PDF checkpoint identity")
    return value


def retry_delay(key, first, attempt, retry_after):
    if type(retry_after) is not int or retry_after < 0 or retry_after > MAX_DELAY:
        return None
    sample = sha256(f"{key}:{first}:{attempt}".encode()).digest()[0] / 256
    return max(retry_after, (2 ** attempt) * (1 + sample))


def orchestrate(context):
    request = context.get_input()
    if not isinstance(request, dict) or set(request) != {"document"}:
        return {"state": "failed", "reason": "invalid_request"}
    try:
        key = document_key(request["document"])
    except ValueError:
        return {"state": "failed", "reason": "invalid_request"}
    count = yield context.call_activity("t23_inspect", key)
    if type(count) is not int or not 1 <= count <= PAGE_LIMIT:
        return {"state": "failed", "reason": "invalid_pdf"}
    pending = [(first, min(first + RANGE_SIZE - 1, count))
               for first in range(1, count + 1, RANGE_SIZE)]
    for offset in range(0, len(pending), CONCURRENCY):
        group = pending[offset:offset + CONCURRENCY]
        for attempt in range(ATTEMPTS):
            tasks = [context.call_activity("t23_extract", [key, first, last])
                     for first, last in group]
            try:
                results = yield context.task_all(tasks)
            except Exception:
                # A worker exit or host timeout can fail the fan-out before it
                # returns results. Re-dispatch the group; saved ranges are immutable.
                if attempt + 1 == ATTEMPTS:
                    return {"state": "failed", "reason": "worker_retry_budget",
                            "first_page": group[0][0]}
                delay = retry_delay(key, group[0][0], attempt, 0)
                yield context.create_timer(context.current_utc_datetime + timedelta(seconds=delay))
                continue
            remaining = []
            delays = []
            for (first, last), result in zip(group, results, strict=True):
                if result == {"state": "saved"}:
                    continue
                if not isinstance(result, dict) or result.get("state") != "transient":
                    return {"state": "failed", "reason": "segment_failed", "first_page": first}
                delay = retry_delay(key, first, attempt, result.get("retry_after"))
                if delay is None or attempt + 1 == ATTEMPTS:
                    return {"state": "failed", "reason": "retry_budget", "first_page": first}
                remaining.append((first, last))
                delays.append(delay)
            if not remaining:
                break
            group = remaining
            yield context.create_timer(context.current_utc_datetime + timedelta(seconds=max(delays)))
    return (yield context.call_activity("t23_verify", [key, count]))


class LocalArtifacts:
    """Local probe adapter, not an Azure or multi-host artifact store."""

    def __init__(self, directory):
        self.directory = Path(directory).resolve(strict=True)
        if not self.directory.is_dir():
            raise ValueError("expected a checkpoint directory")

    def reader(self, key):
        with (self.directory / (document_key(key) + ".pdf")).open("rb") as stream:
            raw = stream.read(PDF_LIMIT + 1)
        if not raw.startswith(b"%PDF-") or len(raw) > PDF_LIMIT or sha256(raw).hexdigest() != key:
            raise ValueError("PDF does not match its immutable identity")
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted or not 1 <= len(reader.pages) <= PAGE_LIMIT:
            raise ValueError("unsupported PDF")
        return reader

    def path(self, key, first, last):
        if (type(first) is not int or type(last) is not int
                or not 1 <= first <= last <= PAGE_LIMIT or last - first >= RANGE_SIZE
                or (first - 1) % RANGE_SIZE):
            raise ValueError("invalid page range")
        return self.directory / f"{document_key(key)}.layout-v1-pypdf-{__version__}.{first}-{last}.json"

    def read(self, key, first, last):
        with self.path(key, first, last).open("rb") as stream:
            raw = stream.read(TEXT_LIMIT * 6 + 4097)
        if len(raw) > TEXT_LIMIT * 6 + 4096:
            raise ValueError("oversized segment artifact")
        saved = json.loads(raw)
        pages = saved["pages"]
        if (saved["document"] != key or len(pages) != last - first + 1
                or any(type(row) is not list or len(row) != 2 or row[0] != number
                       or not isinstance(row[1], str) for number, row in enumerate(pages, first))
                or sum(len(row[1]) for row in pages) > TEXT_LIMIT
                or saved["digest"] != sha256(encode(pages)).hexdigest()):
            raise ValueError("invalid segment artifact")
        return pages

    def extract(self, key, first, last, *, extract_page=None):
        path = self.path(key, first, last)
        try:
            self.read(key, first, last)
            return
        except FileNotFoundError:
            pass
        reader = self.reader(key)
        if last != min(first + RANGE_SIZE - 1, len(reader.pages)):
            raise ValueError("range does not match this PDF")
        extract_page = extract_page or (lambda page: page.extract_text(extraction_mode="layout"))
        pages = []
        remaining = TEXT_LIMIT
        for number, page in enumerate(islice(reader.pages, first - 1, last), first):
            content = extract_page(page)
            remaining -= len(content)
            if remaining < 0:
                raise ValueError("PDF text exceeds the supported limit")
            pages.append([number, content])
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as stream:
            tmp = Path(stream.name)
            try:
                stream.write(encode({"document": key, "digest": sha256(encode(pages)).hexdigest(),
                                     "pages": pages}))
                stream.flush()
                os.fsync(stream.fileno())
                try:
                    os.link(tmp, path)
                except FileExistsError:
                    pass
            finally:
                tmp.unlink()
        self.read(key, first, last)

    def verify(self, key, count):
        if len(self.reader(key).pages) != count:
            raise ValueError("checkpoint manifest page count changed")
        total = 0
        manifest = sha256()
        for first in range(1, count + 1, RANGE_SIZE):
            for row in self.read(key, first, min(first + RANGE_SIZE - 1, count)):
                total += len(row[1])
                if total > TEXT_LIMIT:
                    raise ValueError("PDF text exceeds the supported limit")
                manifest.update(encode(row))
        if not total:
            raise ValueError("no extractable PDF text")
        return {"state": "extracted", "pages": count, "manifest": manifest.hexdigest()}


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")
