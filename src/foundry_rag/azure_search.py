"""Azure AI Search branches using server-authorized scopes and Entra tokens."""

from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass
import json
import math
import re
from threading import BoundedSemaphore
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .provider_retry import retry_after_seconds
from .azure_models import _NoRedirect
from .contracts import Chunk, Citation
from .retrieval import HybridResult, Scope, hybrid_retrieve, odata

_API = "2025-09-01"
_FIELDS = (
    "id", "tenant_id", "source_id", "source_version", "source_key", "access_policy_id",
    "modality", "text", "locator_json", "parent_id", "ordinal", "embedding_version",
    "extractor_version", "chunker_version", "content_hash",
)
_LOCATORS = {"page", "line_start", "line_end", "path", "commit", "box", "start_ms", "end_ms",
             "image_width", "image_height", "image_provenance", "video_track", "frame_ms"}
_ENDPOINT = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,58}[a-z0-9])?\.search\.windows\.net/?")
_INDEX = re.compile(r"[a-z0-9][a-z0-9-]{1,126}[a-z0-9]")



class SearchError(RuntimeError):
    """Redacted provider or response failure; never retry without the access filter."""

    def __init__(self, message, *, status=None, retry_after=0, transient=False):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.transient = transient


class _BoundedSearchBranches:
    """One process-wide, bounded set of two-branch retrieval admissions.

    No more than eight pairs (sixteen workers/tasks) are admitted concurrently.
    Reject overload rather than queue unbounded work or retry a failed branch.
    The adapters use separate per-call HTTP transports and the runtime's
    managed identity token provider serializes credential refresh.
    """
    def __init__(self, max_pairs=8):
        self._slots = BoundedSemaphore(max_pairs)
        self._executor = ThreadPoolExecutor(max_workers=2 * max_pairs,
                                            thread_name_prefix="azure-search")

    def run(self, lexical, vector):
        if not self._slots.acquire(blocking=False):
            raise SearchError("Search branch capacity exhausted", transient=True)
        futures = []
        try:
            # A Context cannot be entered by two workers simultaneously.
            # Copy separately so the embedded provider span keeps its parent.
            for branch in (lexical, vector):
                ctx = copy_context()
                futures.append(self._executor.submit(ctx.run, branch))
            wait(futures)
            return tuple(f.result() for f in futures)
        finally:
            # Observe both completions before returning or releasing admission;
            # no orphan work can outlive the query or grow the executor queue.
            for future in futures:
                future.cancel()
            wait(futures)
            self._slots.release()

    def close(self):
        self._executor.shutdown(wait=True, cancel_futures=True)


_SEARCH_BRANCHES = _BoundedSearchBranches()


def _post_json(url, body, token, timeout):
    limit = 4 * 1024 * 1024
    request = Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            data = response.read(limit + 1)
        if len(data) > limit:
            raise SearchError("Search response exceeds size limit")
        return json.loads(data)
    except HTTPError as error:
        retry_after = retry_after_seconds(error.headers)
        error.close()
        raise SearchError(f"Search returned HTTP {error.code}", status=error.code, retry_after=retry_after) from None
    except (URLError, TimeoutError):
        raise SearchError("Search request could not complete", transient=True) from None
    except (ValueError, RecursionError):
        raise SearchError("Search returned invalid JSON") from None


@dataclass(frozen=True)
class SearchConfig:
    endpoint: str
    index: str
    dimensions: int
    embedding_version: str

    def __post_init__(self):
        if not isinstance(self.endpoint, str) or not _ENDPOINT.fullmatch(self.endpoint):
            raise ValueError("expected an Azure Search HTTPS endpoint")
        if not isinstance(self.index, str) or not _INDEX.fullmatch(self.index):
            raise ValueError("invalid Search index name")
        if type(self.dimensions) is not int or not 1 <= self.dimensions <= 4096:
            raise ValueError("invalid Search vector dimensions")
        if (not isinstance(self.embedding_version, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", self.embedding_version)):
            raise ValueError("invalid Search embedding version")


def _decode(row, scope, version):
    """Use authoritative source metadata, then verify the returned chunk ID and content hash."""
    if not isinstance(row, dict):
        return None
    for source in scope.active_sources:
        expected = {
            "source_key": source.key, "tenant_id": source.tenant_id, "source_id": source.source_id,
            "source_version": source.version, "access_policy_id": source.access_policy_id,
            "modality": source.modality.value, "embedding_version": version,
        }
        if all(row.get(field) == value for field, value in expected.items()):
            break
    else:
        return None
    try:
        location = json.loads(row["locator_json"])
        if not isinstance(location, dict) or not location or not location.keys() <= _LOCATORS:
            return None
        if isinstance(location.get("box"), list):
            location["box"] = tuple(location["box"])
        chunk = Chunk(Citation(source, **location), row["ordinal"], row["text"],
                      row["extractor_version"], row["chunker_version"], parent_id=row.get("parent_id"))
        if chunk.key == row["id"] and chunk.content_hash == row["content_hash"]:
            return chunk
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError):
        return None
    return None


class _SearchClient:
    def __init__(self, config, get_token, *, post_json=_post_json):
        self.config = config
        self.get_token = get_token
        self.post_json = post_json

    def _request(self, action, body):
        try:
            token = self.get_token()
        except Exception:
            raise SearchError("Could not acquire an Entra token for Search") from None
        if (not isinstance(token, str) or not token or not token.isascii()
                or any(ord(ch) < 33 or ord(ch) == 127 for ch in token)):
            raise SearchError("Search Entra token is missing or invalid")
        base = self.config.endpoint.rstrip("/")
        url = f"{base}/indexes('{self.config.index}')/docs/{action}?api-version={_API}"
        return self.post_json(url, body, token, 20)


class AzureSearch(_SearchClient):
    def _fetch(self, body, scope, count):
        payload = self._request("search.post.search", body)
        if not isinstance(payload, dict) or not isinstance(payload.get("value"), list):
            raise SearchError("Search returned malformed results")
        return tuple(chunk for row in payload["value"][:count]
                     if (chunk := _decode(row, scope, self.config.embedding_version)) is not None)

    def find_evidence(self, evidence_id, *, scope):
        """Look up one evidence ID with the same authorization filter as ranked search."""
        if (not isinstance(evidence_id, str) or not re.fullmatch(r"[0-9a-f]{64}", evidence_id)
                or not isinstance(scope, Scope) or not scope.active_sources):
            return None
        predicate = scope.search_filter()
        if len(predicate.encode("utf-8")) > 32000 or len(scope.active_sources) > 128:
            raise SearchError("authorization scope too large for one Search request")
        body = {
            "search": "*", "select": ",".join(_FIELDS), "top": 2,
            "filter": f"({predicate}) and id eq {odata(evidence_id)}"
                      f" and embedding_version eq {odata(self.config.embedding_version)}",
        }
        found = self._fetch(body, scope, 2)
        return found[0] if len(found) == 1 and found[0].key == evidence_id else None

    def retrieve(self, query, *, authorize, embed_query, top_k=8, pool_size=32):
        """Run filtered BM25 and vector branches; consume only currently authorized results."""
        if not isinstance(query, str) or not query.strip() or len(query) > 4096:
            raise ValueError("a bounded Search query is required")
        if (type(pool_size) is not int or not 1 <= pool_size <= 64
                or type(top_k) is not int or not 1 <= top_k <= pool_size):
            raise ValueError("invalid Search candidate limits")
        initial = authorize()
        if not isinstance(initial, Scope) or not initial.active_sources:
            return HybridResult((), (), ())
        predicate = initial.search_filter()
        if len(predicate.encode("utf-8")) > 32000 or len(initial.active_sources) > 128:
            raise SearchError("authorization scope too large for one Search request")

        captured = False

        def snapshot():
            nonlocal captured
            if not captured:
                captured = True
                return initial
            return authorize()

        def body(search_filter, count):
            if search_filter != predicate:
                raise SearchError("Search authorization scope changed")
            return {
                "filter": f"({search_filter}) and embedding_version eq {odata(self.config.embedding_version)}",
                "select": ",".join(_FIELDS), "top": count,
            }

        def bm25(text, search_filter, count):
            payload = body(search_filter, count)
            payload.update(search=text, queryType="simple", searchFields="title,text,identifiers")
            return self._fetch(payload, initial, count)

        def dense(text, search_filter, count):
            payload = body(search_filter, count)
            vector = embed_query(text)
            try:
                valid = (isinstance(vector, (tuple, list)) and len(vector) == self.config.dimensions
                         and all(type(value) in (int, float) and math.isfinite(value) for value in vector)
                         and any(vector))
            except OverflowError:
                valid = False
            if not valid:
                raise SearchError("query embedding is incompatible with the Search index")
            payload.update(vectorFilterMode="preFilter", vectorQueries=[
                {"kind": "vector", "fields": "vector", "vector": list(vector), "k": count}
            ])
            return self._fetch(payload, initial, count)

        return hybrid_retrieve(query, authorize=snapshot, bm25=bm25, dense=dense,
                               top_k=top_k, pool_size=pool_size, run_pair=_SEARCH_BRANCHES.run)
