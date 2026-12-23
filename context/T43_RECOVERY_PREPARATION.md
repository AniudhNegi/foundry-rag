# T43 rollback and recovery preparation (local only)

The repeatable local rehearsal in `scripts/t43_local_rehearsal.py` runs five
generated-only controls with no Azure access. A SQLite snapshot of the
synthetic job/catalog metadata is deliberately restored after simulated loss of
that state and all derived index/preview artifacts. The same immutable Blob
input is reconciled, a stale worker is fenced, and the index is regenerated.
The verified answer is 1.29, its citation resolves the original source version,
outside access remains denied, and revocation denies answer and preview.
The run measures local elapsed recovery time; it is not Cosmos DB PITR,
Container Apps revision rollback, an Azure queue drain, or a staging RTO/RPO.

From the checkout, with the pinned test dependencies installed:

```sh
PYTHONPATH=src python scripts/t43_local_rehearsal.py --output /path/outside/repo/t43-local.json
```

## Required actual staging evidence

- Before any change, pin known-good app and worker immutable image digests,
  active index schema/alias and source manifest, job-state snapshot timestamp
  and compatibility of the old/new queue envelopes. Preserve the latest
  access-control state independently of the job snapshot.
- With authorized operator access and an independently armed cleanup,
  drain or fence existing workers before changing traffic. Rehearse one
  known-good Container Apps revision rollback and one index-pointer rollback,
  capturing exact old/new revisions and hashes, operator commands, queue
  depth/age/dead-letter counts, and no duplicate publication.
- Rebuild a disposable index from immutable source snapshots and recover job
  state into an isolated target. Preserve/reapply the current ACL and
  revocation records before serving any restored data; do not trust a
  historical snapshot to grant permissions. Compare source/version manifests,
  queue and replay generation, known-good answer and citation, and negative
  access tests. Record elapsed recovery and actual data loss, not estimates.
- Never overwrite the production index, job state or authorization records
  as a test shortcut. Any live exercise requires a separate exact scope,
  budget approval, current compatibility checks and verified teardown.
  T43 remains open until the real staging checks pass.
