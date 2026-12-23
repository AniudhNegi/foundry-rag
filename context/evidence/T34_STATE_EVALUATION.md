# T34: Two-state local benchmark

The runner validates unique case IDs and exactly one baseline case. It prepares the
baseline search view and executes its case before advancing the local Git fixture
to the updated commit. A disposable bare repository receives both real local
pushes. The branch tip is verified before code is parsed; the updated index uses
only the updated snapshot, not the union of both snapshots.

Only regular, hash-matching manifest entries under the exact blob and bundled
repository paths can enter extraction. The report runner separately parses the
question JSONL. The index receives approved sources, not the manifest file, the
rubric, the questions, or the labeled answers. The query adapter receives only
question text, trace ID, a server-owned authorization scope, and the current
index handle. It checks ACLs before ranking and rejects reported retrieval,
model-context, or citation evidence outside the caller's current scope.
The report records per-case state, group, trace ID, latency, and evidence
coordinates, not questions, answers, or evidence text. An opt-in local report
is create-only and private, and must be outside the checkout.

The offline entry point is `scripts/t34_local_eval.py`. It accepts the dataset
directory and paths to the trusted compiled Mac image OCR, video frame OCR and
speech helpers. Compile them with a compatible installed SDK. Transcription uses
an installed on-device model and normalizes each bounded clip to PCM before
analysis. No part of this runner deploys or calls Azure, GitHub, or a hosted model.
The corpus and raw report are intentionally excluded from public CI.

This is an execution baseline, not a quality pass. The local BM25 and extractive
control do not implement production dense retrieval, cross-encoder reranking or
grounded generation. Compare ranking variants in T35; score answers, citations,
abstention, and access evidence in T36.

## Observed acceptance

All 29 private cases executed on the Mac, with one baseline case before the
local update and 28 updated cases afterwards. All 29 trace IDs were distinct.
Every returned evidence coordinate matched its registered source version and
caller group. The restricted source was present in the authorized supervisor's
context and absent from the field caller's context. The final test suite passed
255 tests, including a synthetic 29-case run and a real local bundle-to-bare
branch transition. No private data or trace report was sent to a hosted service.
