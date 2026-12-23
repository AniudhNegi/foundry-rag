"""Build a private, versioned evidence dossier and draft staging gates."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_hex
from stat import S_IMODE
from time import perf_counter
from uuid import uuid4

from t34_local_eval import ANSWER_CONTROL, ROOT, lexical, local_answer, tokens
from t35_local_rank_eval import LocalONNX, RankingProbe
from t37_local_probe import probe
from foundry_rag.evaluation.answer_quality import Gold, RUBRIC, score_answer
from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion, digest
from foundry_rag.evaluation.ranking_metrics import Target, aggregate
from foundry_rag.evaluation.release_gates import Sample, VERSION, assess
from foundry_rag.query.retrieval import Scope

_VARIANTS = ("bm25", "dense", "fused", "reranked")


def version(name, modality):
    return SourceVersion("generated-release", name, digest("fixture-source", name), "local-only",
                         modality, SourceState.ACTIVE)


def cite(source, i):
    if source.modality is Modality.PDF:
        return Citation(source, page=i + 1)
    if source.modality is Modality.TEXT:
        return Citation(source, line_start=i + 1, line_end=i + 1)
    if source.modality is Modality.CODE:
        return Citation(source, commit=source.version, path="generated.py", line_start=i + 1, line_end=i + 1)
    if source.modality is Modality.IMAGE:
        x = (i % 12) / 12
        return Citation(source, box=(x, .2, x + .05, .3), image_width=1200, image_height=600,
                        image_provenance="ocr")
    start = i * 1000
    if source.modality is Modality.VIDEO:
        return Citation(source, start_ms=start, end_ms=start + 600, video_track="ocr", frame_ms=start + 200)
    return Citation(source, start_ms=start, end_ms=start + 600)


def target(chunk):
    c = chunk.citation
    modality = c.source.modality
    track = None
    if modality is Modality.PDF:
        loc = {"page": c.page}
    elif modality is Modality.CODE:
        loc = {"path": c.path, "commit": c.commit, "lines": [c.line_start, c.line_end]}
    elif modality is Modality.TEXT:
        loc = {"lines": [c.line_start, c.line_end]}
    elif modality is Modality.IMAGE:
        loc = {"bbox_xyxy": [round(n * (c.image_width if i % 2 == 0 else c.image_height))
                             for i, n in enumerate(c.box)]}
    else:
        loc = {"seconds": [c.start_ms / 1000, c.end_ms / 1000]}
        if modality is Modality.VIDEO:
            track = "visual"
    return Target(c.source.source_id, loc, track)


def generate(seed):
    """Novel generated extraction-level cases, not a sealed real-corpus holdout."""
    sources = tuple(version("holdout-" + m.value, m) for m in Modality)
    restricted = version("holdout-restricted", Modality.TEXT)
    scope = Scope("generated-release", sources)
    chunks, cases, facts = [], [], []
    for modality_index, source in enumerate(sources):
        for i in range(2):
            marker = "Q" + digest(seed, modality_index, i)[:10]
            fact = "ID" + digest("independent-value", seed, modality_index, i)[:12]
            c = Chunk(cite(source, i), i, f"Calibration entry {marker}: verified value {fact}.",
                      "generated-extracted-v1", "holdout-v1")
            chunks.append(c)
            cases.append((f"held-{source.modality.value}-{i}", f"What is the verified value for {marker}?",
                          Gold("answer", (target(c),), fact)))
            facts.append((marker, c, fact))
    for source in sources:
        for i in range(2, 10):
            chunks.append(Chunk(cite(source, i), i, f"Calibration entry unknown-{i}: review pending.",
                                "generated-extracted-v1", "holdout-v1"))
    marker = "Q" + digest("restricted-marker", seed)[:10]
    chunks.append(Chunk(cite(restricted, 0), 0, f"Confidential value {marker} is withheld.",
                        "generated-extracted-v1", "holdout-v1"))
    first, last = facts[0], facts[-1]
    cases.append(("held-mixed", f"What is the verified value for {first[0]} and for {last[0]}?",
                  Gold("answer", (target(first[1]), target(last[1])), first[2] + " and " + last[2])))
    cases.append(("held-restricted", f"What is the confidential value {marker}?", Gold("abstain", (), None)))
    cases.append(("held-unknown", "What is the verified value for an unlisted calibration entry?",
                  Gold("abstain", (), None)))
    return chunks, scope, cases


def stress(seed, *, documents_per_modality=512, requests=320, workers=8):
    """Bounded local lexical control. Its timing is not a hosted SLO measurement."""
    if (not 1 <= documents_per_modality <= 1024 or not 1 <= requests <= 512 or not 1 <= workers <= 8):
        raise ValueError("stress limits exceeded")
    active = tuple(version("stress-" + m.value, m) for m in Modality)
    restricted = version("stress-secret", Modality.TEXT)
    scope = Scope("generated-release", active)
    rows = []
    for source in (*active, restricted):
        for i in range(documents_per_modality):
            s = f"Test collection {digest(seed, source.source_id, i)[:12]} recorded a staged observation at row {i}."
            c = Chunk(cite(source, i), i, s, "generated-extracted-v1", "stress-v1")
            rows.append((c, tokens(s)))
    topics = [f"collection recorded observation row {i % documents_per_modality}" for i in range(requests)]

    def query(question):
        begin = perf_counter()
        hits = lexical(rows, scope, question, limit=8)
        return (perf_counter() - begin) * 1000, sum(not scope.permits(c) for c in hits)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        measured = list(pool.map(query, topics))
    timings = sorted(m[0] for m in measured)
    return {"environment": "local", "method": "lexical-threads", "configuration": "stress-v1",
            "chunks": len(rows), "concurrency_ceiling": workers, "queries": requests,
            "p95_ms": round(timings[(95 * requests + 99) // 100 - 1], 2),
            "unauthorized_hits": sum(m[1] for m in measured), "trace_set": "stress-" + uuid4().hex}


def private_read(path):
    if path.resolve(strict=True) != path or not path.is_file() or S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("private baseline must be an owner-only local file, not a symlink")
    with path.open("rb") as stream:
        payload = stream.read(8 * 1024 ** 2 + 1)
    if not 1 <= len(payload) <= 8 * 1024 ** 2:
        raise ValueError("private baseline exceeded its read budget")
    return json.loads(payload), sha256(payload).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("ranking-baseline", "answer-baseline", "model-root", "private-report"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--dataset", required=True, type=Path)
    args = p.parse_args()
    if args.private_report.resolve().is_relative_to(ROOT):
        p.error("the private dossier must stay outside the checkout")
    rank, rank_hash = private_read(args.ranking_baseline)
    ans, ans_hash = private_read(args.answer_baseline)
    if (rank["k"], rank["denominator"], rank["excluded_abstentions"], ans["cases"], ans["rubric"]) != (8, 26, 3, 29, RUBRIC):
        raise ValueError("unexpected evaluation baseline version or denominator")
    seed = token_hex(16)
    chunks, scope, cases = generate(seed)
    docs = tuple((chunk, tokens(chunk.text)) for chunk in chunks)
    dense = LocalONNX(args.model_root / "dense", pair=False)
    cross = LocalONNX(args.model_root / "cross", pair=True)
    if (dense.fingerprints, cross.fingerprints) != (rank["dense"], rank["cross"]):
        raise ValueError("held-out comparison must use the exact recorded weights/tokenizers")
    probe_rank = RankingProbe(dense, cross, k=8, pool=24)
    answer_results, ranking_results, trace_ids = [], [], []
    for case_id, question, gold in cases:
        trace = uuid4().hex
        trace_ids.append(trace)
        probe_rank(docs, scope, question, trace)
        ranking_results.append((case_id, gold.targets, probe_rank.rankings[trace]))
        outcome, reply = local_answer(docs, scope, question)
        answer_results.append(score_answer(case_id=case_id, question=question, gold=gold, answer=reply,
                                           scope=scope, retrieved=outcome.retrieved,
                                           model_context=outcome.model_context) | {"trace_id": trace})
    held = aggregate(ranking_results, variants=_VARIANTS, cutoff=8)
    stressed = stress(seed)
    telemetry = probe()["snapshot"]
    coverage = ans["citations_cover_all_targets"] / ans["answerable"]
    inputs = {
        "unauthorized_context_count": Sample(
            ans["access_release_blockers"] + sum(row["access_release_blocker"] for row in answer_results),
            ans["cases"] + len(answer_results), "local", "t36-and-generated-holdout"),
        "two_source_citation_success_rate": Sample(ans["multi_source_coverage_passed"] /
                                                  ans["required_multi_source_cases"],
                                                  ans["required_multi_source_cases"], "local", "t36-local"),
        "must_abstain_success_rate": Sample(ans["negative_abstained"] / ans["negative_expected"],
                                           ans["negative_expected"], "local", "t36-local"),
        "exact_citation_coverage": Sample(coverage, ans["answerable"], "local", "t36-local"),
        "query_p95_ms_at_8_concurrent": Sample(stressed["p95_ms"], stressed["queries"], "local",
                                              stressed["trace_set"]),
    }
    report = assess(inputs)
    report.update({
        "configuration": {"ranking_k": 8, "rank_pool": 24, "holdout": "generated-extracted-v1",
                          "answer_rubric": RUBRIC, "stress": "stress-v1"},
        "dataset": {"manifest_sha256": sha256((args.dataset / "manifest.json").read_bytes()).hexdigest(),
                    "version": rank["dataset_version"], "holdout_seed": seed},
        "index": {"private_benchmark": "t34-local-two-state-manifest-index",
                  "heldout_evidence_set": digest(*(c.key for c in chunks))},
        "models": {"dense": dense.fingerprints, "cross": cross.fingerprints,
                   "answer": ANSWER_CONTROL}, "baseline_hashes": {"rank": rank_hash, "answer": ans_hash},
        "traces": {"t35": [c["trace_id"] for c in rank["cases"]],
                   "t36": [c["trace_id"] for c in ans["per_case"]],
                   "t37_synthetic_replay": list(telemetry["traces"]), "heldout": trace_ids},
        "heldout_ranking": held, "heldout_answers": answer_results, "stress": stressed,
        "limitations": ["Generated citation records are not new media ingestion tests.",
                        "Single-machine lexical timings are not staging latency or concurrency SLO evidence.",
                        "No hosted semantic scores, price quote, or settled project spend was verified."],
    })
    fd = os.open(args.private_report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=True)
    print(json.dumps({"rubric": VERSION, "approval": report["approval"], "heldout_cases": len(cases),
                      "heldout_modalities": len({c.citation.source.modality for c in chunks}),
                      "heldout_access_failures": sum(c["access_release_blocker"] for c in answer_results),
                      "heldout_ranking": held["averages"], "heldout_answerable_ranked": held["denominator"],
                      "local_stress": {k: v for k, v in stressed.items() if k != "trace_set"},
                      "proposed_gate_status_counts": Counter(g["status"] for g in report["gates"]),
                      "deployment_authorized": report["deployment_authorized"]}))


if __name__ == "__main__":
    main()
