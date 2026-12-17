"""Capture ID-only branch and fused rankings using an authorized query adapter."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RankingCase:
    case_id: str
    question: str
    relevant_ids: frozenset


def evaluate_rankings(cases, retrieve):
    """Return one report per case, without logging query text or evidence excerpts.

    Supply a retrieval callable bound to the evaluation principal's current
    authorization. Only post-authorization rankings belong in the report.
    """
    report = {}
    for case in cases:
        if not case.case_id or case.case_id in report:
            raise ValueError("evaluation cases require unique IDs")
        if not case.relevant_ids:
            raise ValueError("ranking cases require expected evidence IDs")
        result = retrieve(case.question)
        rankings = {
            "bm25": result.bm25_ids,
            "dense": result.dense_ids,
            "fused": tuple(chunk.key for chunk in result.evidence),
        }
        report[case.case_id] = {
            branch: {"ids": ids, "first_hit_rank": next(
                (rank for rank, key in enumerate(ids, 1) if key in case.relevant_ids), None
            )}
            for branch, ids in rankings.items()
        }
    return report
