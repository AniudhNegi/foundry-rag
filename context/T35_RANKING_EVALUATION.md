# T35: Compare rankers at matched cutoffs

This is a local retrieval-quality benchmark, not an answer-quality or Azure
release test. On the same state-pinned and permissions-filtered inputs, the
runner compares BM25, cosine similarity over dense vectors, reciprocal-rank
fusion, and a cross-encoder applied to the fused candidate pool. The default
candidate pool is 24 and each method is scored at K=8.

Relevance is evaluated after ranking, independently of indexing and model
inference. Targets match PDF pages, source and inclusive text lines, pinned code
commit/path/lines, image region centers, or original media time. For video,
visual labels match the exact cited frame, and spoken labels match narration
intervals. Coordinate overlap is a retrieval label, not proof the cited chunk
supports every fact. A hit can earn credit for at most one labeled target.
Multiple chunks that cover the same target never add credit, but still consume
positions in the ranking.

Report macro Recall@K, truncated MRR, and binary target-level NDCG@K with the
answerable-case denominator. Abstention cases still execute under their
respective authorization scopes but are not in the average. The private report
records per-case trace IDs, target coordinates, each ranked evidence-ID list,
gain ranks, and the reranked-minus-fused deltas. Use a private output path
outside the checkout; creation is 0600 and will not overwrite an existing file.

## Local models

The optional entry point is `scripts/t35_local_rank_eval.py`. Supply the same
compiled Mac media helpers as T34 and a trusted local model directory:
`dense/` and `cross/` each contain `tokenizer.json` and
`model_qint8_arm64.onnx`. The evaluated public models were:

- [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/onnx)
- [ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/eeed17e3bfc6fa06a790f2d12a9501fec587fccf/onnx)

Local ONNX Runtime CPU inference uses those files without executing remote
Python code. The report fingerprints both model and tokenizer artifacts. These
are not the production Foundry embeddings, Azure Search, or the hosted
cross-encoder. No benchmark material enters the public repository or a hosted
inference service. CI covers the coordinate rules, matching, denominator,
cutoffs, and deltas with generated data, without downloading model weights.

## Observed acceptance

All 29 cases ran locally in the intended states. The comparison scored 26
answerable cases and excluded three abstentions from the averages. The measured
cross-encoder improved fused-list ordering and tied BM25 on target recall at
the selected cutoff. A second complete run using checked float64 cosine
similarity reproduced the aggregate metrics without runtime numerical warnings.
All 259 local tests passed. Private scores and per-case results stayed off the
repository. No production default was changed.
