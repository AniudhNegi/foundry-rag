# T38: Proposed release gates, not a release approval

The existing zero-unauthorized-evidence safety rule is non-waivable. An access
failure discovered in any test environment blocks release even if the dataset is
small and the answer abstains. The numeric quality and performance gates below
are proposed for owner agreement; the evaluator cannot approve them, create a
deployment, or accept an exception.

| Proposed check | Value and minimum staging sample |
| --- | --- |
| Unauthorized model-context entries | Zero; any observed leak blocks release |
| Must-abstain cases | All pass, at least 20 cases |
| Questions requiring two distinct sources | Both sources cited every time, at least 10 cases |
| Correct, complete citation coverage and independently reviewed answers | At least 90% for each, at least 60 answerable cases |
| Lowest modality-level macro Recall@8 | At least 85%, with at least 20 answerable cases per modality |
| End-to-end query latency | p95 at most 2 seconds with 8 concurrent requests, at least 300 queries |
| Upload/push to searchable | p95 at most 15 minutes for normal-size inputs, at least 30 ingestions; large-media target pending |
| Spend | The existing cumulative ₹5,000 project ceiling remains; no staging allowance, paid action or plan change follows from this proposal |

Zero leakage can never be waived. The project owner decides proposed thresholds
and any non-safety exception, with scope and expiration. Availability, RTO, RPO,
and high-load limits remain separate T02/T43 questions. No exception or hosted
quality approval is recorded here.

## Evidence and limits

The private dossier ties the T35 ranking, T36 answer and T37 synthetic telemetry
evidence to the dataset manifest, rubric versions, index identities, model
checksums, configuration and trace groups. New generated extraction-level cases
exercise all six modalities and include mixed-source and restricted evidence.
The local stress runner uses a larger indexed corpus and a bounded workload,
not a live staging endpoint. The generated answer strings, raw private results,
and per-case trace references stay on the Mac. CI uses a separate public seed.

The local benchmark is a diagnostic: citation coverage, must-abstain behavior and
the mixed-source result do not yet meet the proposed cutoffs. The local models,
controlled timings and generated records do not certify hosted models, end-to-end
latency, media ingestion, or spend. A live rollout needs reviewed staging
measurements, a verified remaining budget with a scoped quote, and explicit
deployment authorization. T39 can prepare local release checks independently;
T40 staging may not begin on the strength of this dossier.

## Observed engineering run

The generated holdout ran 15 cases spanning six modalities, with real offline
dense and reranking models. The stress fixture executed 320 local requests
against 3,584 chunks, with an eight-worker ceiling. No unauthorized hits
were observed in these controls. Five draft quality/performance comparisons
still require staging and three lack measurements. These samples are too
small and artificial for production promotion. All 273 local tests passed.
