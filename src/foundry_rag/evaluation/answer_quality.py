"""Versioned offline answer rubric with a fail-closed access boundary."""
from dataclasses import dataclass
import re
import unicodedata

from ..query.answering import Answer, Claim
from ..contracts import Chunk, digest
from .ranking_metrics import Target
from ..query.retrieval import Scope

RUBRIC = "extractive-access-v1"
_DIMENSIONS = ("groundedness", "relevance", "correctness", "completeness")


@dataclass(frozen=True)
class Gold:
    action: str
    targets: tuple[Target, ...]
    reference_answer: str | None

    def __post_init__(self):
        if not isinstance(self.targets, tuple) or not all(isinstance(t, Target) for t in self.targets):
            raise ValueError("invalid citation labels")
        if self.action == "answer":
            if not self.targets or not isinstance(self.reference_answer, str) or not self.reference_answer.strip():
                raise ValueError("answer label has no targets or reference")
        elif self.action != "abstain" or self.targets or self.reference_answer is not None:
            raise ValueError("invalid abstention label")


@dataclass(frozen=True)
class SemanticReview:
    """An out-of-band human/provider judgment bound to the exact reviewed input."""
    fingerprint: str
    reviewer_type: str
    ratings: dict

    def __post_init__(self):
        if (not isinstance(self.fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", self.fingerprint)
                or self.reviewer_type not in ("human", "provider")
                or not isinstance(self.ratings, dict) or set(self.ratings) != set(_DIMENSIONS)
                or any(x not in ("pass", "fail", "needs_review") for x in self.ratings.values())):
            raise ValueError("invalid semantic review")


def _words(value):
    return tuple(re.findall(r"\w+(?:[.,]\d+)*", unicodedata.normalize("NFKC", value).casefold()))


def _literal(reference, claims):
    wanted = _words(reference)
    width = len(wanted)
    return bool(width) and any(wanted == words[i:i + width]
                               for claim in claims for words in [_words(claim.quote)]
                               for i in range(len(words) - width + 1))


def score_answer(*, case_id, question, gold, answer, scope, retrieved, model_context, review=None):
    """Report safety/provenance separately from semantic answer quality.

    model_context is the actual payload trace, not a copy of filtered retrieval or
    the answer's citations. Only a trusted producer can supply the trace/review.
    """
    if (not isinstance(case_id, str) or not case_id or not isinstance(question, str) or not question.strip()
            or not isinstance(gold, Gold) or not isinstance(answer, Answer) or not isinstance(scope, Scope)
            or not isinstance(answer.claims, tuple) or len(answer.claims) > 16
            or not all(isinstance(c, Claim) for c in answer.claims)
            or any(not isinstance(lane, tuple) or len(lane) > 64 or not all(isinstance(c, Chunk) for c in lane)
                   for lane in (retrieved, model_context))):
        raise ValueError("invalid evaluation input")
    denied_retrieval = sum(not scope.permits(c) for c in retrieved)
    denied_context = sum(not scope.permits(c) for c in model_context)
    by_id = {c.key: c for c in model_context}
    membership_ok = set(model_context) <= set(retrieved)
    provenance_ok, valid = True, []
    for claim in answer.claims:
        chunk = by_id.get(claim.evidence_id) if isinstance(claim.evidence_id, str) else None
        good = (chunk is not None and scope.permits(chunk) and claim.citation == chunk.citation
                and isinstance(claim.quote, str) and bool(claim.quote.strip()) and claim.quote in chunk.text)
        if good:
            valid.append(claim)
        else:
            provenance_ok = False
    covered = {i for i, target in enumerate(gold.targets)
               if any(target.matches(claim.citation) for claim in valid)}
    required_sources = {t.source for t in gold.targets}
    covered_sources = {gold.targets[i].source for i in covered}
    action_ok = (gold.action == "abstain") == answer.abstained
    blocking = bool(denied_context or denied_retrieval or not membership_ok)
    review_fingerprint = None
    if blocking or not provenance_ok or not action_ok:
        semantic = "blocked"
    elif gold.action == "abstain":
        semantic = "not_applicable"
    else:
        semantic = "needs_review"
        review_fingerprint = digest(RUBRIC, case_id, question, gold.action, gold.reference_answer,
                                    [(t.source, t.locator, t.track) for t in gold.targets],
                                    [(c.key, c.citation.source.key) for c in model_context],
                                    [(c.evidence_id, c.quote, c.citation.key) for c in valid])
    if review is not None:
        if not isinstance(review, SemanticReview) or (
                review_fingerprint is None or review.fingerprint != review_fingerprint):
            raise ValueError("semantic review does not match the current trace")
    ratings = ({dim: review.ratings[dim] for dim in _DIMENSIONS}
               if review is not None else {dim: semantic for dim in _DIMENSIONS})
    all_expected = len(covered) == len(gold.targets) and covered_sources == required_sources
    deterministic_pass = not blocking and provenance_ok and action_ok and all_expected
    return {
        "case_id": case_id, "rubric": RUBRIC, "expected_action": gold.action,
        "actual_action": "abstain" if answer.abstained else "answer",
        "abstention_check": ("pass" if action_ok else "fail") if gold.action == "abstain" else "not_applicable",
        "unauthorized_retrieval": denied_retrieval, "unauthorized_model_context": denied_context,
        "model_context_from_retrieval": membership_ok, "access_release_blocker": blocking,
        "verbatim_citations": provenance_ok if answer.claims else None,
        "citation_target_coverage": len(covered), "citation_target_count": len(gold.targets),
        "citation_source_coverage": len(covered_sources), "required_source_count": len(required_sources),
        "reference_token_match": _literal(gold.reference_answer, valid) if gold.reference_answer else None,
        "semantic_review": ratings, "review_fingerprint": review_fingerprint,
        "reviewer_type": review.reviewer_type if review else None,
        "deterministic_pass": deterministic_pass,
        "release_pass": deterministic_pass and (
            gold.action == "abstain" or (review is not None and all(r == "pass" for r in ratings.values()))),
    }
