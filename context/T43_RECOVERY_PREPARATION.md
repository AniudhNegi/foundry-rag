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

## Five-input two-package worker upgrade (offline route)

The `c41f...` profile requires two distinct compatible Functions packages;
a marker-only repack is insufficient. The protected sender builds and scans
the previously proven source `a3e2f6a37e2af86e78f12e9f38f205f96bdcb6e4` and the
exact current source. It packs both after the current OCI image wire. The
reviewed dual manifest pins both package bytes, source commits, scan receipts,
equal queue/host contracts and a material worker-adapter difference.

Before first Azure write, bind the manifest and owner-approved old/new ZIP
pins to the exact current staging inventory, source and budget in
`t41_launch_gate.py`. The additional `dual_sender_window` receipt binds the
sender observation, send and receiver epochs to the same resource start,
cleanup and hard expiry. Current-profile sender coordination may use up to
90 minutes before send (120-minute GitHub job cap), but resource expiry stays
within 5h45 and protected cleanup reserves at least 100 minutes. Legacy
profiles retain their existing single-package and timing behavior.

Capture the exact protected sender's live log text (not another run's log).
The sender emits bounded `FOUNDRY-PUBLISH-LOG-V1` chunks rather than a
single overlong base64 line. Decode each frame with its independent protected
digest line and a fresh output path in a private directory:

```sh
python3 scripts/publisher_log_frame.py decode dual-manifest "<dual-manifest-sha256>" protected.log dual-package-manifest.json
python3 scripts/publisher_log_frame.py decode receipt "<receipt-sha256>" protected.log release-receipt.json
```

Both files must verify byte-for-byte before using them. Re-encode the decoded
dual manifest as base64 (without line breaks) for the existing publisher
template parameter; never concatenate UI snippets or bypass the digest.
Pass the verified base64 and SHA256 values to the exact publisher template
and include the hash-pinned
`scripts/t43_dual_package.py` as `fileHashes.t43DualPackage`. The existing
publisher validates all bytes before publishing, stages both ZIPs as
`function-incoming/upgrade-<package-sha256>.zip` using create-only writes and
readback verification, and submits **only the baseline** via private SCM.
The same existing writer and Relay connection are used; no new identity, role
or service is needed. Receiver cutoff must match the protected sender cutoff.

Before changing the worker, verify the baseline's actual deployed package and
source marker, quiesce new producer/replay work, and prove the queue and
Durable hub are drained. Stop the exact Functions app and independently
confirm stopped state. Only after exact owner approval for one candidate
submission, maintenance/cleanup readback, and protected authority receipt,
an execution-only override of the same private publisher job may download the
candidate content-addressed ZIP from its existing private incoming container,
then call:

```sh
python3 t43_dual_package.py submit-candidate-once \
  candidate.zip dual-package-manifest.json authority.json attempted.json \
  "<dual-manifest-sha256>" "<authority-sha256>" "<run>" "<current-commit>"
```

The command requires an isolated private directory and uses the existing
private SCM submission helper. It verifies the candidate, exact authority
and cutoff, creates a one-attempt receipt, and does not retry after ambiguous
submission. The operator must also enforce one execution externally because a
fresh container cannot prove an earlier execution did not run. HTTP 202 is
not proof of runtime readiness: independently verify deployed package hash,
source commit, trigger inventory and unchanged private host scope. Resume only
the exact approved synthetic probe, verify one job/publication and same-version
citation/ACL, then drain again. Do not claim the current candidate is deployed
until these readbacks are present.

This is implementation and offline verification, not a new live run, worker
upgrade sign-off, production RTO/RPO or Cosmos PITR proof. The earlier
verified recovery/rollback need not be repeated just to prove a package
upgrade. If the protected sender or receiver cannot fit the reviewed window,
stop without extending metered runtime or consuming cleanup time.
