# T20 offline reranker boundary

The model adapter receives only authorized query–chunk pairs, a model version and an explicit transport timeout. Output count and finite scores are checked; permission is checked again after scoring. Timeouts are explicit failures, not fabricated rankings. The telemetry callback sees only stage and outcome. Synthetic scores test ordering and input isolation. No hosted cross-encoder has been selected, deployed, invoked or benchmarked.
