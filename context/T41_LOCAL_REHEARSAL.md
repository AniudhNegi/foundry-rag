# T41 local staging rehearsal — live gate remains open

Base: `110a31e6a005186d90256e8a1713ccc7862a990e` (verified T40). This is generated-only local validation with real application code, synthetic Azure transports, and loopback Azurite where applicable. It is not an Azure staging deployment, a hosted-model evaluation, or production sign-off.

## Running the matrix

Use the pinned Python 3.12 test environment, Node, and Azurite 3.38.0. Put their executable directories first on `PATH` so child processes use the same Python version. From the checkout:

```sh
PYTHONPATH=src python scripts/t41_local_rehearsal.py --output /tmp/t41-local-evidence.json
```

The report cannot overwrite an existing file or write inside the checkout. It records actual test statuses, source-version expectations and observed trace spans when available, and marks all rows as requiring live trace evidence. A skip or failure exits nonzero. It never emits an Azure or production pass.

## Local scenario results

| Scenario | Observed local outcome | Version / evidence |
|---|---|---|
| Six modalities | Signed synthetic bearer access; publish, answer, same-version citation, preview and revocation all passed. Actual browser script replayed captured API responses for PDF, text, code, image, audio and video. | Generated `v1` records; exact code commit fixture. Publication, indexing, retrieval, generation and preview spans captured per case. |
| Reindex during query | Publish v2 during v1 generation; in-flight v1 answer abstained, old citation denied, subsequent v2 answer and preview returned 2.58. | v1 → v2; actual publish/query/preview spans. |
| Permission revocation | Revoke during generation, discard response and reject citation; no-store API response. | Existing generated PDF; operation spans captured. |
| Worker interruption | Child process exited mid-extraction; saved ranges reused, incomplete range resumed and 17 physical pages verified. | Generated PDF version; loopback/process proof, not hosted trace. |
| Throttling | Synthetic provider HTTP 429 with Retry-After 14 seconds honored; durable retry waited and reentered the same job. | Synthetic job reference; local retry proof, not hosted trace. |
| Duplicate delivery | Interrupted discovery, inventory and four deliveries converged to one job for the exact uploaded Blob version. | Azurite version and persisted job equality; not actual Service Bus. |
| Dead-letter replay | Invalid immutable v1 remains failed; corrected v2 is registered separately, replay becomes Ready under its original trace. | Version1 / version2 and actual traced attempts. |
| Dead-letter deduplication | Duplicate dead-letter association idempotent; quarantine stores no event bodies. | Generated job reference; local journal assertions. |

Six-modality cases are extraction-level inputs, not a substitute for live extraction of media files. Browser testing executes the shipped JS against captured local API responses, not a real Entra browser session. Audio clip bytes are checked; video evidence resolves exact text/frame coordinates, not video playback. Existing modality-specific tests also cover actual local extraction or mocked external extraction as documented in T27–T33.

## Live staging blockers and next steps

The T40 deployment enabled `FOUNDRY_T23_DURABLE_WORKER=1` and its queue dispatch only recognizes enrolled, opaque `.pdf` names. The private browser's upload action is PDF-only. The general query/publication contracts support all six modalities, but the T40 runtime does not enable the T27 GitHub snapshot or T24 failure routes. Image/audio/video extraction and text ingestion have local adapters; the hosted staging dispatcher and provider wiring must be reviewed and exercised before a paid six-modality run. Do not seed already-extracted chunks into Azure and label that as end-to-end ingestion. Do not manually publish a version to hide an ingestion failure.

Required next steps:

1. Establish exact admitted source types, immutable Blob version / pinned Git commit routing and provider readiness for each modality. Confirm extraction, checkpoint and citation contracts against generated source files, not just derived text.
2. Enable only the scoped staged snapshot and replay paths, using least-privilege roles and isolated fixture sources; exercise actual browser and API flows.
3. Select cost-bounded synthetic cases and controlled faults; capture real trace IDs, expected active version, citation coordinates and observed results per case. Verify no hidden evidence and one published version following retries.
4. Reuse the pinned private-release pipeline, independent teardown and verified-absence gate. Check freshly posted cost, unsettled usage and tax reserves within the INR 5,000 project cap. Obtain separate approval for any billable staging run. No subscription, billing, quota changes or production promotion.

T41 remains open until the live end-to-end and fault acceptance is demonstrated. T42 load/cost and T43 rollback remain separate requirements.
