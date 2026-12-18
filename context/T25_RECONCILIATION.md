# T25 Blob, catalog and Search reconciliation

Engineering acceptance uses generated PDFs, persistent local Cosmos wire fixtures
and real publication/query adapters. No Azure deployment or charges. The current
profile is the existing bounded PDF upload path; modality processing and GitHub
synchronization remain their own tasks.

## Current truth and publication fences

Set `FOUNDRY_T25_RECONCILE=1` on the candidate worker only with T24 recovery enabled.
A five-minute timer checks registered input bindings and discovers current blobs
under enrolled prefixes. Created and Deleted queue deliveries use the same
controller. Delivery timestamps and ETags never choose the current version:
a trusted current-Blob properties read does. A delayed delete for an old version
therefore cannot delete a recreated current source. Only an actual not-found
response means absent; authentication errors and timeouts fail the pass.

The reconciler captures the publication ETag before reading Blob properties.
An observation conditionally records the desired version, policy, pipeline,
input ETag and monotonically increasing epoch in that same publication partition.
A stale observation loses its conditional write and reads current Blob truth
again. Jobs bind the epoch into their immutable identity. Both staging and
activation require that epoch, so delayed old jobs cannot publish again.
Repeated inventory/events reuse the same job and Durable instance. Terminal
processing failures still require T24 operator replay, rather than infinite
inventory-triggered retry.

For a same-policy update, the previous complete active version remains readable
until the replacement verifies and activates. Deletion, enrollment removal or a
policy change clears that pointer immediately when observed. Server-owned reader
grants are re-read on every query/preview; no grant is synthesized from input
content. Explicit administrative revocation is permanent and reconciliation
cannot undo it. Recreating a deleted Blob creates a fresh epoch without reversing
an explicit administrative revoke.

Policy changes can reindex the same Blob version in a fresh epoch. The candidate
publisher verifies only rows for the newly fenced policy before activation.
Search results still require the current active policy and manifest; old-policy
rows cannot become evidence. A policy change does not give a reader the new
policy: the corresponding server grant must exist independently.

## Repair and cleanup

Current active Search IDs, source metadata and decoded content hashes are checked
against the publication manifest. Missing, unexpected or corrupt rows fence off
that publication and reserve a fresh epoch. A persistent reset marker blocks
publication while the obsolete index rows are deleted; an interrupted reset
continues on the next pass before dispatch. This repairs a stale worker's late
index writes as well as missed writes. It is not an exhaustive audit of every
stored preview byte or vector value.

After the active pointer changes, cleanup removes only registered obsolete
source-version Search rows, derived previews and exact job-scoped PDF checkpoints.
Both the active version and desired replacement are protected. Deletions use
bounded acknowledged Search batches and version/ETag-pinned Blob deletes.
Provider failures leave the source fenced and cleanup retryable. Job identities
and idempotency records remain; status records distinguish current/ready,
superseded and unavailable work. Physical erasure remains subject to configured
Blob soft-delete/version retention. Old-policy artifacts within a still-retained
source-version namespace stay inaccessible until that version is retired.

There is no answer/evidence cache in this implementation. Protected responses
use `Cache-Control: no-store`; candidate reuse, generation and previews all
refresh authoritative access/publication state. Previously downloaded content
cannot be withdrawn from a recipient's own device.

## Verification and release gates

The 181-test local suite covers out-of-order duplicate updates, failed replacement
preserving the last complete version, a dropped delete event, recreated inputs,
policy/grant changes, revocation during answer generation, denied previews,
no-store responses, damaged-index reset recovery, cleanup failure/retry, obsolete
activation, stale controller CAS, un-enrollment and rejected event locations.
The actual candidate's Functions SDK bindings and queue selection are exercised.
The existing real Functions/Azurite T24 acceptance also passes after these changes.

Before enabling in Azure, serialize reconciliation controllers and Durable starters
across queue and timer hosts. The controller's get/read/write/cleanup sequence is
not a distributed transaction or a multi-host lease. Prove the serialization,
managed identity, private network, real Cosmos query continuation and storage
retention behavior in release testing. Enabling overlapping controllers is not an
approved production topology. The legacy worker must be stopped during cutover.

The worker requires scoped source/job reads and conditional updates, source/job
queries, publication writes, Search read/delete/write and derived Blob list/delete
permissions. The public API does not gain cleanup or grant-write permissions.
No IAM grants, deployment settings, billing choices or resources are changed here.
