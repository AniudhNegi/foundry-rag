# T45/T46 production pilot and handover plan

**Offline plan.** The production approver must fill every required field and approve the exact manifest, expected spend, duration and rollback target after T44 evidence review and prior staging teardown. The staging allowance applies only to staging.

The current scope is PDF, text, image, audio and GitHub code. Verify video
rejection on the intended production upload route and omit Video Indexer from
the pilot inventory. The compute, Search and messaging production parameter
samples compile offline. Integrated what-if and live pilot evidence remain
required.

## Pilot approval record

| Field | Proposed boundary and required value |
| --- | --- |
| Audience and data | One Entra tenant, one collection, one approved repository and branch, one named operator, one allowed reader and one denied test identity. Start with one authorized versioned Blob and one bounded repository snapshot. Record approved classifications, file/byte limits and repository path exclusions. |
| Workload | Start with one concurrent query and one in-flight ingestion job. One reader cohort, one Blob update and one GitHub push for the smoke. Set hard limits on requests/minute, media duration, archive bytes/files, queued work, worker scale and model RPM/TPM before opening admission. Raise ceilings only after the prior batch passes. |
| Capacity | Record region, Search SKU/units/index quotas and measured vector size, Service Bus SKU/units/sessions, Cosmos throughput/storage and backup retention, Blob versioning/retention, replica min/max and vCPU/GiB, Functions concurrency and model quotas. Compare approved sustained and burst demand to observed staging usage. Document headroom per dependency and disposition of unmet T42 gates. |
| Cost | Enter timestamped rates and quantity ceilings. Multiply each fixed SKU by its billable hours or days including rollback/cleanup time. Add replica vCPU/GiB seconds, job executions, model input/output tokens, storage, operations, data transfer, telemetry and backup, then tax and contingency. Record posted cumulative spend plus unsettled reserve, pilot ceiling, retained monthly run rate and separate expansion allowance. Approve the sum against the current owner-approved cap. |
| Spend and time | Set notification recipients and approved thresholds. Proposed pilot alerts at 50% and 75% of pilot ceiling, stop admitting work at 90% estimated or reported use, or when remaining allowance cannot cover rollback and retention. Define exact UTC start, stop, rollback window and teardown/retention disposition. Cost reports can lag. Use resource bounds and the timer to control exposure. |
| Network and identity | Record approved private endpoint/DNS/TLS routes, managed identity role scopes and Key Vault references. For GitHub use the reviewed webhook endpoint, allowlisted installation and repo, signature verification and route-specific exposure. Review role and private-network diffs and test access from both permitted and denied locations. |
| Change record | Pending owner approval, exact production resource/role what-if, infrastructure artifact hash, CI/scans/digests, operator and delegate, backup evidence, monitoring links and rollback entries from the [T44 record](T44_PRODUCTION_OPERATIONS.md). |

## T45 rollout sequence

1. Compile the default-off compute, Search and messaging production parameter files. Fill a separate approved production configuration. Review exact ARM what-if for dependencies, deployed settings, deletions, role changes and any public exposure. Validate the integrated production configuration before applying it. The checked-in sample files supply no production capacity or network values.
2. Provision network and identities, storage/catalog, private registry, Search, queue and telemetry in dependency order. Verify DNS, TLS, resource authorization, backup, current cost controls and alert delivery. Publish reviewed immutable artifacts and independently verify digests and package. Keep triggers and traffic closed until containers, Functions bindings, index schema/model compatibility and protected route probes pass.
3. Enable only the named collection and repository. Record the Blob version and repository starting commit. Upload and wait for Ready, ask a known question, open the version-matched citation and verify the denied identity gets no evidence. Submit one authorized Blob change and one allowed push. Compare the desired and active Blob version and the exact GitHub HEAD, then verify new citations, deduplication and revoked access. Capture traces, error counts, actual freshness timestamps, oldest queue age, cost and drift from the approved resource inventory.
4. Hold expansion until the approver signs the T45 row. On any access failure, immediately pause traffic and triggers and invoke T44 containment. On a missing citation or version mismatch, failed readiness, missed approved performance/freshness threshold, growing backlog, failed alert, capacity breach or budget trigger, pause admission and diagnose. Use the known-good revision/pointer when the defect is release-related and rollback compatibility passes. Verify safe operation before reopening.

## T46 batches and ownership

Advance one approved cohort, collection or bounded backfill partition at a time. Record start/end, prior and new capacity, exact version or commit range, input counts and bytes, queue snapshots, p95 where the sample qualifies, errors, denials, citation checks, cost and named approver. Compare to the approved gate sheet. Missing signals block expansion. On a breach record the stop/rollback action, time, expected safe state and verified outcome. Exercise the agreed stop or rollback in an approved pilot window before handover.

| Batch | Scope and bounds | Evidence and gate outcome | Decision and owner |
| --- | --- | --- | --- |
| 0 | T45 initial scope | Pending signed live record | Pending |
| 1+ | One approved increment per row | Pending traces, costs and rollback evidence | Pending |

Assign named primary and backup owners for incidents, access review and credential rotation, dependency upgrades and rescans, backup/restore drills, evaluation and privacy review, spend review, and release/rollback. Record pager contacts, escalation times and exercise dates in the restricted register. Handover requires a working alert, a witnessed recovery or stop procedure, and an inventory of active and rollback revisions, digests, model/index versions, enabled scopes and retained resources. Close T45/T46 only against actual pilot and batch evidence.
