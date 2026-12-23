"""Version-pinned PDF extraction artifacts, scoped to an authorized ingestion job."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from pypdf import __version__

from .azure_blob import BlobError, _ETAG, _VERSION
from ..contracts import digest
from ..extractors.pdf_checkpoints import PAGE_LIMIT, RANGE_SIZE, TEXT_LIMIT, document_key, encode

_MAX = TEXT_LIMIT * 12 + 4096


@dataclass(frozen=True)
class RangePin:
    scope: str
    first: int
    last: int
    version: str
    etag: str
    body_hash: str
    size: int

    def __post_init__(self):
        range_path(self.scope, self.first, self.last)
        document_key(self.body_hash)
        if (not isinstance(self.version, str) or not _VERSION.fullmatch(self.version)
                or not isinstance(self.etag, str) or not _ETAG.fullmatch(self.etag)
                or type(self.size) is not int or not 0 < self.size <= _MAX):
            raise ValueError("invalid checkpoint pin")


def range_path(scope, first, last):
    if (type(first) is not int or type(last) is not int or not 1 <= first <= last <= PAGE_LIMIT
            or last - first >= RANGE_SIZE or (first - 1) % RANGE_SIZE):
        raise ValueError("invalid checkpoint page range")
    return f"checkpoints/pdf-layout-v1/pypdf-{__version__}/{document_key(scope)}/{first}-{last}.json"


def job_scope(source, job):
    """Called only after behavior validates the nominated job against enrollment."""
    return digest("pdf-checkpoint-v1", source.key, source.access_policy_id, job["collection"],
                  job["account"], job["name"], job["etag"], job["pipeline"], job["id"])


class AzurePdfCheckpointStore:
    """Use a pre-authorized service, fixed private container and non-overwriting writes."""

    def __init__(self, blobs, scope):
        self.blobs = blobs
        self.scope = document_key(scope)

    def _client(self, first, last, version=None):
        return self.blobs.get_blob_client("derived", range_path(self.scope, first, last),
                                          version_id=version)

    def find(self, first, last):
        try:
            properties = self._client(first, last).get_blob_properties(timeout=15)
        except ResourceNotFoundError:
            return None
        try:
            return RangePin(self.scope, first, last, properties.version_id, properties.etag,
                            properties.metadata["sha256"], properties.size)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise BlobError("invalid checkpoint metadata") from None

    def read(self, pin):
        if not isinstance(pin, RangePin) or pin.scope != self.scope:
            raise BlobError("checkpoint is outside this job")
        client = self._client(pin.first, pin.last, pin.version)
        download = client.download_blob(offset=0, length=pin.size + 1, max_concurrency=1,
                                        timeout=15, etag=pin.etag,
                                        match_condition=MatchConditions.IfNotModified)
        raw = download.readall()
        if (getattr(download.properties, "version_id", None) != pin.version
                or getattr(download.properties, "etag", None) != pin.etag
                or not isinstance(raw, bytes) or len(raw) != pin.size
                or sha256(raw).hexdigest() != pin.body_hash):
            raise BlobError("checkpoint did not match its pinned version")
        try:
            payload = json.loads(raw)
            if set(payload) != {"scope", "pages"} or payload["scope"] != self.scope:
                raise ValueError
            pages = payload["pages"]
            validate_pages(pages, pin.first, pin.last)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise BlobError("checkpoint has invalid page evidence") from None
        return pages

    def save(self, first, last, pages):
        client = self._client(first, last)
        validate_pages(pages, first, last)
        data = encode({"scope": self.scope, "pages": pages})
        body_hash = sha256(data).hexdigest()
        if len(data) > _MAX:
            raise ValueError("oversized page evidence")
        try:
            result = client.upload_blob(data, overwrite=False, timeout=15,
                                        metadata={"sha256": body_hash})
        except (ResourceExistsError, ResourceModifiedError):
            pin = self.find(first, last)
            if pin is None or pin.body_hash != body_hash or self.read(pin) != pages:
                raise BlobError("conflicting checkpoint for this immutable input") from None
            return pin
        try:
            return RangePin(self.scope, first, last, result["version_id"], result["etag"],
                            body_hash, len(data))
        except (KeyError, TypeError, ValueError):
            raise BlobError("checkpoint write did not return a pinned version") from None


def validate_pages(pages, first, last):
    if (not isinstance(pages, list) or len(pages) != last - first + 1
            or any(not isinstance(row, list) or len(row) != 2 or type(row[0]) is not int
                   or row[0] != number or not isinstance(row[1], str)
                   for number, row in enumerate(pages, first))
            or sum(len(row[1]) for row in pages) > TEXT_LIMIT):
        raise ValueError("invalid page evidence")


def checkpointed_pages(reader, store):
    """Reassemble physical pages in order; never publish from an incomplete manifest."""
    total = len(reader.pages)
    remaining = TEXT_LIMIT
    for first in range(1, total + 1, RANGE_SIZE):
        last = min(total, first + RANGE_SIZE - 1)
        pin = store.find(first, last)
        if pin is None:
            pages = []
            budget = remaining
            for number, page in enumerate(islice(reader.pages, first - 1, last), first):
                text = page.extract_text(extraction_mode="layout")
                budget -= len(text)
                if budget < 0:
                    raise ValueError("PDF text exceeds the supported limit")
                pages.append([number, text])
            pin = store.save(first, last, pages)
        for page, text in store.read(pin):
            remaining -= len(text)
            if remaining < 0:
                raise ValueError("PDF text exceeds the supported limit")
            yield page, text
