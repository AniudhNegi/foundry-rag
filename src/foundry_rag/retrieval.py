"""Permission-scoped hybrid retrieval and deterministic reciprocal rank fusion."""

from dataclasses import dataclass
from itertools import islice

from .contracts import Chunk, SourceState, SourceVersion


def odata(value):
    return "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True)
class Scope:
    """An authorization snapshot from the server, never from request fields."""

    tenant_id: str
    active_sources: tuple

    def __post_init__(self):
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("an authenticated tenant is required")
        if not isinstance(self.active_sources, tuple):
            raise ValueError("authorized sources must be an immutable snapshot")
        ids = set()
        for source in self.active_sources:
            if not isinstance(source, SourceVersion) or source.tenant_id != self.tenant_id:
                raise ValueError("cross-tenant authorization snapshot")
            if source.state is not SourceState.ACTIVE or source.source_id in ids:
                raise ValueError("scope requires one authorized active version per source")
            ids.add(source.source_id)

    def permits(self, chunk):
        if not isinstance(chunk, Chunk):
            return False
        candidate = chunk.citation.source
        return any(
            candidate.tenant_id == source.tenant_id and candidate.key == source.key
            and candidate.access_policy_id == source.access_policy_id
            and candidate.modality is source.modality
            for source in self.active_sources
        )

    def search_filter(self):
        if not self.active_sources:
            return "false"
        selectors = [
            f"(source_key eq {odata(s.key)} and access_policy_id eq {odata(s.access_policy_id)})"
            for s in self.active_sources
        ]
        return f"tenant_id eq {odata(self.tenant_id)} and (" + " or ".join(selectors) + ")"


@dataclass(frozen=True)
class HybridResult:
    evidence: tuple
    bm25_ids: tuple
    dense_ids: tuple


def hybrid_retrieve(query, *, authorize, bm25, dense, top_k=8, pool_size=32, rrf_constant=60,
                    run_pair=None):
    """Run both branches under the same filter and independently reauthorize results.

    Branch adapters must enforce the supplied filter before ranking, with vector
    prefiltering. If a filter exceeds a provider limit, the adapter must fail
    closed or safely partition it; it must never retry without a filter.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("a query is required")
    if any(type(n) is not int or n < 1 for n in (top_k, pool_size, rrf_constant)):
        raise ValueError("ranking limits must be positive integers")
    initial = authorize()
    if not isinstance(initial, Scope) or not initial.active_sources:
        return HybridResult((), (), ())
    search_filter = initial.search_filter()
    # The immutable, authorized filter is captured before starting either
    # branch. Materialize bounded results before joining, then reauthorize on
    # the calling thread. Keep the lexical/dense order independent of finish
    # order to preserve deterministic fusion.
    def bounded(branch):
        return list(islice(branch(query, search_filter, pool_size), pool_size))
    if run_pair is None:
        branches = [bm25(query, search_filter, pool_size), dense(query, search_filter, pool_size)]
        branches = [list(islice(branch, pool_size)) for branch in branches]
    else:
        branches = run_pair(lambda: bounded(bm25), lambda: bounded(dense))
    current = authorize()
    if not isinstance(current, Scope) or current.tenant_id != initial.tenant_id:
        return HybridResult((), (), ())

    scores = {}
    evidence = {}
    rankings = []
    for branch in branches:
        ranked = []
        seen = set()
        for candidate in branch:
            if not initial.permits(candidate) or not current.permits(candidate):
                continue
            key = candidate.key
            if key in seen:
                continue
            seen.add(key)
            ranked.append(key)
            scores[key] = scores.get(key, 0.0) + 1 / (rrf_constant + len(ranked))
            evidence[key] = candidate
        rankings.append(tuple(ranked))
    ids = sorted(scores, key=lambda key: (-scores[key], key))[:top_k]
    return HybridResult(tuple(evidence[key] for key in ids), *rankings)
