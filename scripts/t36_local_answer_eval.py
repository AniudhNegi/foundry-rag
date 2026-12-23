"""Run the access and citation rubric against the offline extractive control."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from t34_local_eval import ANSWER_CONTROL, LocalIndex, ROOT, local_answer
from foundry_rag.evaluation.answer_quality import Gold, RUBRIC, score_answer
from foundry_rag.evaluation.ranking_metrics import Target
from foundry_rag.operations import metric, operation
from foundry_rag.evaluation.state_eval import evaluate, load_benchmark


def labels(directory, rows):
    root = directory.resolve(strict=True)
    path = root / "evaluation/questions.jsonl"
    if path.resolve(strict=True) != path:
        raise ValueError("evaluation labels must not be symbolic links")
    with path.open("rb") as stream:
        data = stream.read(262145)
    if not 1 <= len(data) <= 262144:
        raise ValueError("evaluation labels exceed budget")
    entries = {}
    for line in data.splitlines():
        row = json.loads(line)
        case = row["id"]
        if case in entries:
            raise ValueError("duplicate case label")
        action = row["expected_action"]
        track = {"video_visual": "visual", "video_speech": "narration"}.get(row["task"])
        targets = (tuple(Target(e["source"], e["locator"], track) for e in row["evidence"])
                   if action == "answer" else ())
        entries[case] = Gold(action, targets, row["reference_answer"])
    if set(entries) != {row["id"] for row in rows}:
        raise ValueError("labels and executed cases differ")
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    for name in ("frame-helper", "image-helper", "speech-helper", "private-report"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.private_report.resolve().is_relative_to(ROOT):
        parser.error("the report may not be placed in the checkout")
    for helper in (args.frame_helper, args.image_helper, args.speech_helper):
        if not helper.is_absolute() or not helper.is_file():
            parser.error("provide absolute paths to trusted compiled media helpers")
    benchmark = load_benchmark(args.dataset)
    captured = {}

    def query(documents, scope, question, trace_id):
        outcome, reply = local_answer(documents, scope, question)
        captured[trace_id] = scope, question, outcome, reply
        return outcome

    with TemporaryDirectory(prefix="foundry-answer-eval-") as work:
        corpus = LocalIndex(Path(work), image_helper=args.image_helper, frame_helper=args.frame_helper,
                            speech_helper=args.speech_helper)
        rows = evaluate(benchmark, prepare=corpus.prepare, query=query)
    gold = labels(args.dataset, rows)
    scored = []
    for row in rows:
        scope, question, outcome, reply = captured[row["trace_id"]]
        result = score_answer(case_id=row["id"], question=question, gold=gold[row["id"]], answer=reply,
                              scope=scope, retrieved=outcome.retrieved, model_context=outcome.model_context)
        scored.append(result | {"trace_id": row["trace_id"], "state": row["state"], "group": row["group"],
                                "cited": row["citations"]})
    answerable = [r for r in scored if r["expected_action"] == "answer"]
    negatives = [r for r in scored if r["expected_action"] == "abstain"]
    multi = [r for r in answerable if r["required_source_count"] > 1]
    summary = {"rubric": RUBRIC, "backend": ANSWER_CONTROL, "cases": len(scored),
               "states": Counter(r["state"] for r in scored), "answerable": len(answerable),
               "citations_cover_all_targets": sum(r["citation_target_count"] == r["citation_target_coverage"]
                                                 for r in answerable),
               "verbatim_answer_citation_checks_passed": sum(r["verbatim_citations"] is True for r in answerable),
               "negative_expected": len(negatives),
               "negative_abstained": sum(r["abstention_check"] == "pass" for r in negatives),
               "required_multi_source_cases": len(multi),
               "multi_source_coverage_passed": sum(r["citation_source_coverage"] == r["required_source_count"]
                                                   for r in multi),
               "access_release_blockers": sum(r["access_release_blocker"] for r in scored),
               "release_passes": sum(r["release_pass"] for r in scored), "hosted_evaluators_called": False}
    fd = os.open(args.private_report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(summary | {"per_case": scored}, stream, ensure_ascii=True)
    with operation("evaluate"):
        metric("quality", cases=summary["cases"], citation_passes=summary["citations_cover_all_targets"],
               access_failures=summary["access_release_blockers"])
    print(json.dumps(summary))
    if summary["access_release_blockers"]:
        raise SystemExit("Access gate failed")


if __name__ == "__main__":
    main()
