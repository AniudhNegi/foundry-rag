"""Worker-side Azure Search staging; only the publication store activates versions."""

from dataclasses import asdict
import json
from time import sleep

from .azure_search import SearchError, _SearchClient, _post_json
from .contracts import Chunk, Modality, SourceState, SourceVersion
from .publication import publish
from .retrieval import odata

_PAGE = 200
_MAX_SKIP = 100_000
_MAX_REQUEST_BYTES = 12 * 1024 * 1024


def _metadata(chunk, version):
    cite = chunk.citation
    source = cite.source
    location = asdict(cite)
    location.pop("source")
    return {
        "id": chunk.key, "tenant_id": source.tenant_id, "source_id": source.source_id,
        "source_version": source.version, "source_key": source.key,
        "access_policy_id": source.access_policy_id, "modality": source.modality.value,
        "locator_json": json.dumps({k: v for k, v in location.items() if v is not None},
                                   separators=(",", ":"), sort_keys=True),
        "path": cite.path, "commit": cite.commit, "parent_id": chunk.parent_id,
        "ordinal": chunk.ordinal, "embedding_version": version,
        "extractor_version": chunk.extractor_version, "chunker_version": chunk.chunker_version,
        "content_hash": chunk.content_hash,
    }


class _VersionIndex:
    def __init__(self, request, config, source, chunks, reconciled=False):
        self.request = request
        self.reconciled = reconciled
        self.config = config
        self.source = source
        self.chunks = {chunk.key: chunk for chunk in chunks}

    def present_ids(self, key, version):
        if key != self.source.key or version != self.config.embedding_version:
            raise SearchError("publication scope differs from the staged manifest")
        # Scan the whole version, not only expected IDs: unexplained rows must block activation.
        # Do not filter on the embedded model or ACL: inconsistent rows must also be detected.
        predicate = f"source_key eq {odata(key)}"
        if self.reconciled:
            predicate += f" and access_policy_id eq {odata(self.source.access_policy_id)}"
        fields = tuple(_metadata(next(iter(self.chunks.values())), version))
        seen = set()
        previous = ""
        for skip in range(0, _MAX_SKIP + 1, _PAGE):
            payload = self.request("search.post.search", {
                "search": "*", "filter": predicate, "select": ",".join((*fields, "text")),
                "orderby": "id asc", "top": _PAGE, "skip": skip, "minimumCoverage": 100,
            })
            rows = payload.get("value") if isinstance(payload, dict) else None
            if (not isinstance(rows, list) or len(rows) > _PAGE
                    or "@odata.nextLink" in payload or "@search.nextPageParameters" in payload):
                raise SearchError("Search did not return a complete verification page")
            for row in rows:
                row_id = row.get("id") if isinstance(row, dict) else None
                if not isinstance(row_id, str) or row_id <= previous or row_id not in self.chunks:
                    raise SearchError("Search version contains an unexpected or duplicate row")
                chunk = self.chunks[row_id]
                expected = _metadata(chunk, version)
                if any(type(row.get(field)) is not type(value) or row.get(field) != value
                       for field, value in expected.items()):
                    raise SearchError("Search row does not match the staged manifest")
                if row.get("text") != chunk.text:
                    raise SearchError("Search row text does not match the staged manifest")
                seen.add(row_id)
                previous = row_id
            if len(rows) < _PAGE:
                return seen
        raise SearchError("Search verification exceeded the paging limit")

    def upsert(self, records):
        if not 1 <= len(records) <= 1000:
            raise SearchError("Search write batch is outside the permitted size")
        rows = {}
        for record in records:
            chunk, version, vector = record.chunk, record.embedding_version, record.embedding
            if (chunk.key in rows or self.chunks.get(chunk.key) != chunk
                    or version != self.config.embedding_version):
                raise SearchError("Search write is outside the staged manifest")
            if not any(vector) or any(abs(value) > 3.4028234663852886e38 for value in vector):
                raise SearchError("Search write requires a nonzero single-precision vector")
            rows[chunk.key] = {
                "@search.action": "upload", **_metadata(chunk, version),
                "text": chunk.text, "vector": list(vector),
                "title": chunk.citation.path, "identifiers": [],
            }
        body = {"value": list(rows.values())}
        if len(json.dumps(body).encode("utf-8")) > _MAX_REQUEST_BYTES:
            raise SearchError("Search write batch exceeds the request byte limit")
        response = self.request("search.index", body)
        values = response.get("value") if isinstance(response, dict) else None
        if not isinstance(values, list) or len(values) != len(rows):
            raise SearchError("Search write returned incomplete results")
        statuses = {}
        for value in values:
            key = value.get("key") if isinstance(value, dict) else None
            if (not isinstance(key, str) or key not in rows or key in statuses
                    or type(value.get("status")) is not bool
                    or type(value.get("statusCode")) is not int):
                raise SearchError("Search write returned invalid document results")
            statuses[key] = value["status"] and value["statusCode"] in (200, 201)
        return statuses


class AzureSearchPublisher(_SearchClient):
    """Use an ingestion identity, a leased staged version and an atomic publication store."""

    def __init__(self, config, get_token, *, post_json=_post_json,
                 visibility_delays=None, visibility_wait=sleep):
        super().__init__(config, get_token, post_json=post_json)
        self.visibility_delays = visibility_delays
        self.visibility_wait = visibility_wait

    def publish(self, source, chunks, *, batch_size, embed, publication, expected_revision):
        if not isinstance(source, SourceVersion) or source.state is not SourceState.STAGED:
            raise SearchError("Search writes require a staged source")
        if type(batch_size) is not int or not 1 <= batch_size <= 1000:
            raise ValueError("Search batch size must be between 1 and 1000")
        chunks = tuple(chunks)
        if not all(isinstance(chunk, Chunk) for chunk in chunks):
            raise ValueError("Search publication requires valid chunks")
        index = _VersionIndex(self._request, self.config, source, chunks, getattr(self, "reconciled", False))
        # Explicit reviewed recovery schedule takes precedence. Only code uses
        # the bounded default polling schedule; all other defaults are immediate.
        delays = self.visibility_delays
        if delays is None:
            delays = (1, 2, 4, 8) if source.modality is Modality.CODE else ()
        return publish(source, chunks, dimensions=self.config.dimensions,
                       embedding_version=self.config.embedding_version, batch_size=batch_size,
                       embed=embed, index=index, publication=publication,
                       expected_revision=expected_revision, visibility_delays=delays,
                       visibility_wait=self.visibility_wait)
