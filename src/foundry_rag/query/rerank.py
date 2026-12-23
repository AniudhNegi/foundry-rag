"""Authorization and timeout boundary for an injected cross-encoder."""

from dataclasses import dataclass
from math import isfinite
from time import monotonic

from .retrieval import Scope


class RerankUnavailable(RuntimeError):
    """The reranker failed; do not silently turn its output into evidence."""


@dataclass(frozen=True)
class RerankConfig:
    model_version: str
    candidates: int = 16
    results: int = 6
    timeout_seconds: float = 2.0

    def __post_init__(self):
        if not isinstance(self.model_version, str) or not self.model_version.strip():
            raise ValueError("model version required")
        if type(self.candidates) is not int or type(self.results) is not int or not (
            0 < self.results <= self.candidates
        ):
            raise ValueError("invalid candidate and output limits")
        if type(self.timeout_seconds) not in (int, float) or not (
            isfinite(self.timeout_seconds) and self.timeout_seconds > 0
        ):
            raise ValueError("positive finite timeout required")


@dataclass(frozen=True)
class Ranked:
    chunk: object
    score: float


def rerank(query, candidates, *, config, authorize, score_pairs, report):
    """score_pairs must enforce its transport deadline and return ordered scores.

    report records stage and outcome only; it never receives prompts or evidence.
    """
    before = authorize()
    if not isinstance(before, Scope):
        return ()
    eligible = {}
    for chunk in candidates:
        if before.permits(chunk):
            eligible.setdefault(chunk.key, chunk)
            if len(eligible) >= config.candidates:
                break
    chunks = tuple(eligible.values())
    if not chunks:
        report("rerank", "abstain")
        return ()
    started = monotonic()
    try:
        scores = tuple(score_pairs(
            tuple((query, chunk.text) for chunk in chunks),
            model_version=config.model_version,
            timeout_seconds=config.timeout_seconds,
        ))
        if monotonic() - started > config.timeout_seconds:
            raise TimeoutError
    except TimeoutError:
        report("rerank", "failed")
        raise RerankUnavailable("cross-encoder timed out") from None
    if len(scores) != len(chunks) or not all(
        type(score) in (int, float) and isfinite(score) for score in scores
    ):
        report("rerank", "failed")
        raise RerankUnavailable("invalid cross-encoder scores")
    after = authorize()
    if not isinstance(after, Scope) or after.tenant_id != before.tenant_id:
        report("rerank", "denied")
        return ()
    ranked = [Ranked(c, score) for c, score in zip(chunks, scores) if after.permits(c)]
    ranked.sort(key=lambda entry: (-entry.score, entry.chunk.key))
    report("rerank", "ok" if ranked else "denied")
    return tuple(ranked[:config.results])


@dataclass(frozen=True)
class Reranker:
    """Host-supplied scorer configuration; never take destinations from a request."""

    config: RerankConfig
    score_pairs: object
    report: object

    def rank(self, question, candidates, authorize):
        return rerank(question, candidates, config=self.config, authorize=authorize,
                      score_pairs=self.score_pairs, report=self.report)
