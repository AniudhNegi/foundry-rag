# Foundry acceptance closeout plan

Production remains gated. The existing [workload target sheet](WORKLOAD_TARGETS.md),
[operating record](T44_PRODUCTION_OPERATIONS.md) and
[pilot plan](T45_T46_PILOT_HANDOVER.md) hold the owner decisions. Use this plan to
collect missing evidence once and reuse it across release reviews.

**Current release scope (owner decision, 2026-12-23):** PDF, plain text, image,
audio and GitHub code. Video input and its provider are deferred to [BL-001](../BACKLOG.md).
Keep historical six-modality evidence; do not treat a deferred result as a pass.
The current release must explicitly reject unsupported video before side effects.

| Task | Evidence available | Required to close and proposed owner |
| --- | --- | --- |
| T02 | Fixture sizes, proposed owners and units recorded. Eight staging clients timed out and 30 planned uploads were not run. | Platform and product owner approve each environment's input and rate limits, region, retention, capacity, spend, SLOs and recovery targets. Use observed peaks and percentiles with sample counts. |
| T12 | Prior staging exercised private ingestion, Search reads and server traces. | Platform verifies a named development configuration with its exact worker/query identities. Record worker read, embed and Search write, query read and denied write, Application Insights correlation, and the budget alert recipient. |
| T13 | Offline retrieval comparison and partial hosted modality coverage. | RAG lead reviews permitted representative table fidelity, modality coverage, embedding compatibility, generation quality, reranker latency and metered costs for exact provider/model versions. Use synthetic tables unless an independently permitted sample is approved. |
| T36 | Latest local extractive control executed all 29 historical cases. Current scope: 23/23 answerable cases covered every citation target, 3/3 required abstentions, zero access blockers. Two historical video cases missed citations; all three video cases are parked. | Evaluation lead compares the baseline and binds hosted or human semantic reviews to the exact answer/evidence fingerprints. Measure all required sources, abstention and zero unauthorized model context. |
| T37 | Local traces, workbook panels, alert receiver and hosted query spans exist. | On-call owner verifies the actual workspace mapping, queue-snapshot completeness, failed/slow trace joins and receipt of an actual test notification. |
| T38 | Proposed comparisons are versioned. The dossier counts held-out and baseline access failures together. | Owner signs the numerical thresholds. Evaluation and platform provide qualifying, version-bound staging samples. An observed access failure blocks release. |
| T41 | Five hosted modalities returned cited answers under the previous profile. Video provider failure is historical, not current acceptance. | Ingestion owner proves five current-profile exact citations, authenticated video rejection with no Blob/job/event/provider side effects, and outstanding fault/replay/trace scenarios. No video provider deployment or replay. |
| T42 | Eight client timeouts and eight overlapping server spans. | Platform joins each request to its server outcome, diagnoses generation failures and demonstrates the complete approved query and ingestion workloads within agreed limits. The five-profile transport requires the exact reviewed canonical 15 synthetic PDFs plus 15 synthetic text files; a local guard is not capacity evidence. |
| T43 | Scoped logical restore and pointer rollback verified on 17 synthetic records. | Platform and security verify distinct worker upgrade and queue drain, a separately authenticated outside-user denial, production-equivalent restore evidence, and agreed RTO/RPO. |
| T44–T46 | Runbooks and a bounded pilot/handover plan are available. | Release owner accepts the closed gates, assigns on-call and approves exact pilot scope and capacity. Then run the production pilot, validate the stop/rollback action, and sign the handover. |

## Reuse one bounded staging window

1. Before requesting spend, verify teardown and temporary access removal for the
   prior run. Reconcile posted costs, tax, unsettled usage, a fresh itemized quote and
   cleanup reserve against the explicitly approved ₹7,500 current-scope cumulative
   cap (historical ₹7,000 evidence remains unchanged). Require a separate approved
   staging scope and deadline. The prior ₹2,000 run allowance was specific to that
   run. Use the independently reviewed c41f inventory (134 expected resources, no Video Indexer or its nine video-only resource entries). Freeze the source SHA, CI, scanned digests, model versions, fixture hashes,
   identities, trace collection and independent exact-inventory teardown first.
2. During the same readiness window, collect T12 identity probes where the named
   development configuration permits. If this is a staging-only deployment, file
   the probes as staging evidence and record the remaining development distinction.
   In parallel, prove the T37 notification below. Use existing monitored resources
   where approved and include any added monitoring usage in the estimate.
3. Warm one exact cited query and confirm client/server trace correlation. Then
   step through 1, 2, 4 and 8 concurrent requests. Capture timeouts and server
   failures in each denominator. Stop escalation on a failed wave or cutoff risk.
   Reuse successful responses for T13/T36 review and emit T38 results only from
   the qualifying sample. Actual provider invocation counts and token or media
   usage times the reviewed unit rates produce estimates. Attach settled cost later.
4. Run supported modality, fault and outside-user scenarios on isolated synthetic
   collections. Reuse healthy traces for T13 quality and T41 operations. Exercise
   upgrade and restore in the isolated target. Start the full T42 campaign only
   after readiness and short-wave gates, with enough time reserved for teardown.
5. Verify the exact inventory and temporary grants are absent. For planning only, reserve at least 100 minutes for protected teardown within a proposed 5h45m maximum (4h05m readiness/test window); close earlier if evidence is obtained. Admin cleanup and late charges must also be accounted for. Do not launch if prerequisites, price or cutoff cannot be bounded. Keep restricted
   operator receipts outside Git. Record per-task outcome, environment, candidate,
   timestamps, denominator, trace references, cost and remaining gaps.

## T37 notification proof

- Run `PYTHONPATH=src python scripts/t37_local_probe.py` and render the workbook
  with `scripts/t37_render_workbook.py`. These prove the local diagnostic paths.
- In a separately authorized run, route structured `foundry.ops.v1` events to the
  actual workspace. Verify query and failed ingestion trace joins through the
  seven panels in `infra/telemetry/t37-panels.json`. Record scope, query, UTC
  window and sample counts. An absent or incomplete queue snapshot remains unknown.
- Confirm the owner's destination using the approved test route. Then induce one
  bounded, labeled synthetic condition in the disposable environment and verify
  the scheduled alert rule fires and the owner receives it. Pin rule/query version,
  workspace, alert event ID, fired/received timestamps, and recovery or deduplication
  result. An Action Group test alone only proves destination delivery.
- Record the budget alert recipient separately as T12 evidence. Use the monitored
  alert acknowledgement and existing budget configuration evidence without changing
  the threshold or billing settings. Hosted delivery remains pending until observed.
