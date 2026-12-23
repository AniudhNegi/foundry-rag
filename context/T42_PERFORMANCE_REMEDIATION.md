# T42 latency remediation and bounded follow-up

**Local preparation only.** The prior combined run was a failed performance attempt,
not staging acceptance; no Azure rerun or capacity change is authorized by this note.

## Actual first-wave evidence

At frozen a3e2f6a, eight client requests timed out at 25.985–26.388 seconds
before obtaining the exact server trace header. No ingestion was attempted.
Eight distinct roots in the same time window overlapped for 45.407 seconds,
but there is no one-to-one client/header join. Two completed at 58.204 and
58.498 seconds after the clients timed out; six failed during generation,
without a verified provider HTTP status. Root latency 52.901–67.834 seconds,
retrieval 17.101–47.600 seconds and rerank 7.484–16.196 seconds. These samples
do not establish a 300-query p95, throughput, quota exhaustion, or a 30-input
publication result. They establish a real failed first wave.

The old API had one 0.25-vCPU/0.5-GiB replica with eight bounded workers,
and the reranker one 0.5-vCPU/1-GiB replica with a serial scorer server.
The rerank stage also includes fresh authorization before/after the scorer,
whose configured network deadline was two seconds. Stage latency alone does
not establish ONNX scoring is responsible. CPU, network, Cosmos RU and
provider quota remain hypotheses until read back.

## Local changes and evidence

The integrated candidate already includes a single-flight short bounded cache
for managed-identity service token leases and redacted HTTP status telemetry.
This follow-up removes the duplicate source grant/binding read inside each
individual version authorization for the primary Cosmos adapter. Its
can_read contract already calls the full current _authorized lookup before
the version/policy comparison. The generic router retains distinct source
and version auth; the recovery database path is unchanged. Existing original
and final request entitlement checks, every active publication snapshot,
filters, scorer and generation authorization boundaries remain in place.
No ACL, version, evidence, query or authorization cache is introduced.

Identical synthetic local mock answer through the actual Cosmos adapter:
- without reranker: source strong reads 25 -> 15; publication reads remain 5;
- with fake reranker: source strong reads 37 -> 21; publication reads remain 8.
These are operation counts under controlled fake transport, **not** real
latency measurements or evidence of capacity. Mid-query grant revocation,
binding policy switch and active-version replacement still suppress old
evidence/citations. User/tenant authorization remains fresh.

## Proposed next controlled validation (requires separate approval)

1. Review exact candidate CI, immutable artifact scans, private target,
   approved staging cost and independent cleanup. Confirm scoped credential,
   API and worker health, and provider deployment quotas/capacity read-only.
   Do not automatically raise quota or change billing/SKU.
2. Capture real API and rerank telemetry, client/real root trace timings,
   redacted provider status and dependency resource utilization. Benchmark
   warmup before admission, then 1, 2, 4, and 8 request concurrency in explicitly
   bounded waves on approved synthetic cases. Stop on provider error,
   authentication failure, timeout, citation mismatch, cutoff, or spend guard.
3. The exact next sizing profile is NOT automatically approved. If direct
   readback shows API CPU or memory saturation, propose a one-replica
   candidate with 1 vCPU/2 GiB API instead of 0.25/0.5. If actual scorer
   timing/queue and CPU show the reranker saturates, propose 1 vCPU/2 GiB
   reranker first; separate measured change from API sizing and review the
   incremental cost and cleanup before enabling. Keep eight API worker slots,
   bounded queue and serial scorer until model thread-safety and workload
   profile support a separately tested change. Do not add VMs/AKS or expand
   other services. Merely increasing the 25s client timeout is not a cure for
   the 2s query target. A higher capacity hypothesis is not a performance proof.
4. Only after the warmup/ramp produces valid exact trace and citations,
   complete the 304-query campaign (>=300 successful requests overlapping
   actual server concurrency eight), then exactly 30 individually reviewed
   normal-size inputs, exact version Ready/queue evidence and actual
   acceptance latency thresholds. Report both server and client timing,
   all failures, actual costs and cleanup. If those gates cannot pass within
   the approved window, stop and leave T42 open. Never use local fake
   measurements as hosted performance signoff.
