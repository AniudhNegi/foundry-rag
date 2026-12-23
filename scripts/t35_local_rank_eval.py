"""Compare local BM25, MiniLM embeddings, RRF, and joint MiniLM reranking."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from t34_local_eval import LocalIndex, ROOT, lexical
from foundry_rag.evaluation.ranking_metrics import Target, aggregate
from foundry_rag.query.rerank import RerankConfig, rerank
from foundry_rag.query.retrieval import hybrid_retrieve
from foundry_rag.evaluation.state_eval import Outcome, evaluate, load_benchmark

_VARIANTS = ("bm25", "dense", "fused", "reranked")


class LocalONNX:
    """CPU inference on local weights; no download or remote model code path."""

    def __init__(self, directory, *, pair):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        model, tokenizer = directory / "model_qint8_arm64.onnx", directory / "tokenizer.json"
        self.fingerprints = {"model": sha256(model.read_bytes()).hexdigest(),
                             "tokenizer": sha256(tokenizer.read_bytes()).hexdigest()}
        self.tokenizer = Tokenizer.from_file(str(tokenizer))
        self.tokenizer.enable_truncation(max_length=384 if pair else 256, strategy="longest_first")
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        options.inter_op_num_threads = 1
        ort.disable_telemetry_events()
        self.session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
        self.input_names = {item.name for item in self.session.get_inputs()}
        if not {"input_ids", "attention_mask"} <= self.input_names or (
                self.input_names - {"input_ids", "attention_mask", "token_type_ids"}):
            raise ValueError("unexpected model input contract")
        outputs = {o.name for o in self.session.get_outputs()}
        choices = ("logits",) if pair else ("last_hidden_state", "token_embeddings")
        self.output = next((name for name in choices if name in outputs), None)
        if self.output is None:
            raise ValueError("unexpected model output contract")
        self.pair = pair

    def run(self, rows):
        np = self.np
        result = []
        for start in range(0, len(rows), 12):
            batch = rows[start:start + 12]
            encoded = self.tokenizer.encode_batch(batch)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            inputs = {"input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                      "attention_mask": mask}
            if "token_type_ids" in self.input_names:
                inputs["token_type_ids"] = np.array([e.type_ids for e in encoded], dtype=np.int64)
            out, = self.session.run([self.output], inputs)
            if self.pair:
                if out.shape not in ((len(batch),), (len(batch), 1)):
                    raise ValueError("unexpected cross-encoder result shape")
                result.extend(float(x) for x in out.reshape(-1))
            else:
                if out.ndim != 3 or out.shape[:2] != mask.shape or out.shape[2] != 384:
                    raise ValueError("unexpected sentence encoder result shape")
                keep = mask[:, :, None]
                vector = (out * keep).sum(axis=1, dtype=np.float64) / keep.sum(axis=1).clip(min=1)
                length = np.sqrt(np.sum(np.square(vector), axis=1, keepdims=True, dtype=np.float64))
                if not np.isfinite(length).all() or not (length > 1e-12).all():
                    raise ValueError("invalid embedding normalization")
                result.extend(vector / length)
            if not np.isfinite(out).all():
                raise ValueError("invalid numerical model output")
        return result


class RankingProbe:
    def __init__(self, dense, cross, *, k, pool):
        self.dense, self.cross = dense, cross
        self.k, self.pool = k, pool
        self.config = RerankConfig("local-ms-marco-MiniLM-qint8-arm64", candidates=pool,
                                   results=k, timeout_seconds=60)
        self.vectors, self.rankings = {}, {}

    def __call__(self, documents, scope, question, trace):
        allowed = [c for c, _ in documents if scope.permits(c)]
        if not allowed:
            self.rankings[trace] = {v: () for v in _VARIANTS}
            return Outcome((), (), ())
        missing = [c for c in allowed if c.key not in self.vectors]
        vectors = self.dense.run([c.text for c in missing])
        self.vectors.update({c.key: v for c, v in zip(missing, vectors, strict=True)})
        vector, = self.dense.run([question])
        np = self.dense.np
        matrix = np.asarray([self.vectors[c.key] for c in allowed], dtype=np.float64)
        cosine = np.sum(matrix * vector, axis=1, dtype=np.float64)
        if not np.isfinite(cosine).all() or np.any(np.abs(cosine) > 1.000001):
            raise ValueError("invalid cosine similarity")
        by_key = {c.key: c for c in allowed}

        def bm25(query, filter_, limit):
            if scope.search_filter() != filter_:
                raise ValueError("lexical branch without caller filter")
            return lexical(documents, scope, query, limit=limit)

        def dense(query, filter_, limit):
            if scope.search_filter() != filter_:
                raise ValueError("dense branch without caller filter")
            return [c for c, _ in sorted(zip(allowed, cosine, strict=True),
                                         key=lambda row: (-row[1], row[0].key))[:limit]]

        hybrid = hybrid_retrieve(question, authorize=lambda: scope, bm25=bm25, dense=dense,
                                 top_k=self.pool, pool_size=self.pool)
        reranked = rerank(question, hybrid.evidence, config=self.config, authorize=lambda: scope,
                          score_pairs=lambda pairs, **_: self.cross.run(list(pairs)),
                          report=lambda *_: None)
        variants = {
            "bm25": tuple(by_key[i] for i in hybrid.bm25_ids[:self.k]),
            "dense": tuple(by_key[i] for i in hybrid.dense_ids[:self.k]),
            "fused": hybrid.evidence[:self.k],
            "reranked": tuple(item.chunk for item in reranked),
        }
        if not all(scope.permits(chunk) for ranked in variants.values() for chunk in ranked):
            raise ValueError("unauthorized ranking evidence")
        self.rankings[trace] = variants
        return Outcome(variants["reranked"], (), ())


def grade_labels(directory, rows):
    """Open relevance labels only after ranking. Never give them to the index or rankers."""
    path = directory.resolve() / "evaluation" / "questions.jsonl"
    if path.resolve(strict=True) != path:
        raise ValueError("expected local non-symlinked benchmark labels")
    with path.open("rb") as stream:
        data = stream.read(262145)
    if not 1 <= len(data) <= 262144:
        raise ValueError("invalid benchmark label file length")
    labels = {}
    for line in data.splitlines():
        obj = json.loads(line)
        track = {"video_visual": "visual", "video_speech": "narration"}.get(obj["task"])
        if obj["expected_action"] not in ("answer", "abstain") or obj["id"] in labels:
            raise ValueError("unknown/duplicate benchmark label")
        if obj["expected_action"] == "answer" and not obj["evidence"]:
            raise ValueError("answerable benchmark case has no evidence labels")
        labels[obj["id"]] = tuple(Target(one["source"], one["locator"], track) for one in obj["evidence"]
                                  ) if obj["expected_action"] == "answer" else ()
    if set(labels) != {row["id"] for row in rows}:
        raise ValueError("private labels do not match executed cases")
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    for name in ("frame-helper", "image-helper", "speech-helper", "model-root", "private-report"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--k", default=8, type=int)
    parser.add_argument("--pool", default=24, type=int)
    args = parser.parse_args()
    if not 1 <= args.k <= args.pool <= 64 or args.private_report.resolve().is_relative_to(ROOT):
        parser.error("use valid matched cutoffs and a private report outside the checkout")
    if any(not p.is_absolute() or not p.is_file() for p in
           (args.frame_helper, args.speech_helper, args.image_helper)):
        parser.error("supply absolute paths to the three trusted compiled Mac helpers")
    benchmark = load_benchmark(args.dataset)
    dense = LocalONNX(args.model_root / "dense", pair=False)
    cross = LocalONNX(args.model_root / "cross", pair=True)
    probe = RankingProbe(dense, cross, k=args.k, pool=args.pool)
    with TemporaryDirectory(prefix="foundry-ranking-eval-") as work:
        backend = LocalIndex(Path(work), frame_helper=args.frame_helper, image_helper=args.image_helper,
                             speech_helper=args.speech_helper)
        rows = evaluate(benchmark, prepare=backend.prepare, query=probe)
    relevant = grade_labels(args.dataset, rows)
    summaries = aggregate(((r["id"], relevant[r["id"]], probe.rankings[r["trace_id"]]) for r in rows),
                          variants=_VARIANTS, cutoff=args.k)
    for case, row in zip(summaries["cases"], rows, strict=True):
        case.update({key: row[key] for key in ("state", "trace_id", "group")})
        case["relevance"] = [vars(t) for t in relevant[case["id"]]]
        case["rankings"] = {name: [c.key for c in ranking]
                            for name, ranking in probe.rankings[row["trace_id"]].items()}
    summaries.update({"dataset_version": benchmark.version, "pool": args.pool,
                      "dense": dense.fingerprints, "cross": cross.fingerprints})
    fd = os.open(args.private_report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(summaries, stream, ensure_ascii=True)
    print(json.dumps({k: v for k, v in summaries.items() if k != "cases"}))


if __name__ == "__main__":
    main()
