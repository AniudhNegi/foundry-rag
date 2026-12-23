# T20 offline reranker boundary

The model adapter receives only authorized query–chunk pairs, a model version and an explicit transport timeout. Output count and finite scores are checked; permission is checked again after scoring. Timeouts are explicit failures, not fabricated rankings. The telemetry callback sees only stage and outcome. Synthetic scores test ordering and input isolation. No hosted cross-encoder has been selected, deployed, invoked or benchmarked.

The protected API can accept a host-supplied `Reranker`. It scores only
the fused candidates in the current authorized publication manifest, then
rechecks authorization and manifest membership before handing evidence to
the answer model. Timeouts return a redacted 503 and do not call the answer
model. With no scorer supplied, the existing local query path is unchanged.
The CLI does not configure a live scorer by default. Signed API tests cover
an unpublished candidate, timeout, and access revoked during scoring.
