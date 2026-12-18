# T24 terminal failures and authorized replay

Engineering acceptance passed locally on 2026-12-18. The production candidate
remains off by default; no Azure deployment or live identity sign-off is implied.

## Behavior

With `FOUNDRY_T24_FAILURES=1`, the T23 Durable worker persists terminal outcomes
in the existing Jobs container before completing. Records contain opaque job,
source and trace identifiers, a bounded replay generation and an allowlisted
reason. Parser exceptions, provider responses and document contents are excluded.
The same job trace identifies initial processing, retries and replay attempts.

The `eventgrid-failed/{name}` Blob trigger consumes failed Event Grid deliveries
through `FoundryDeadLetters`. It uses the existing enrolled URL/version validator
and registration path. Duplicate deliveries share one failure record. Late
failure deliveries cannot replace a published Ready outcome. Unassociated or
malformed deliveries produce only a hashed quarantine receipt, never raw payloads.
Oversized deliveries or unavailable persistence fail the trigger rather than
acknowledging an unrecorded outcome. Service Bus DLQ consumption is not added here.

Sources exposes **Check failures**, redacted reasons and operator replay controls:

- `GET /v1/collections/{collection}/sources/{source}/failures`: authorized reader,
  latest 20 records in the selected source partition.
- `POST .../failures/{job_id}/replay`: Sources.Write token, current source reader
  access and a distinct server-owned operator grant; body `{"generation": 0}`.
  The source grant alone, including upload permission, cannot authorize replay.

Operator grant IDs use `digest("operator", tenant, collection, subject)` in the
existing control catalog, with matching tenant, collection, subject and policies.
There is no client route to create grants. Revoked access, enrollment changes,
stale Blob version/ETag and cross-source jobs fail closed. Replay never changes
input bytes: correcting a malformed file creates a new registered version/job;
correcting provider configuration can replay the same immutable job.

Conditional ETag writes reserve at most three replay generations. Duplicate
requests for the same generation return the same reservation. A 30-second
Durable timer drains the persistent outbox, with deterministic instance IDs and
status reconciliation after lost acknowledgments. The bounded scan rotates
active entries. Keep one serialized starter across hosts; this is not a new
distributed multi-host dispatch lock. Native Cosmos SDK queries handle source
partition scoping and cross-partition continuation/order; point reads stay Strong.

## Configuration and deployment gates

Enable the flag on API and worker only after validating existing T23 settings,
input enrollments and pipeline identity. The API needs Jobs point read/write and
query permissions for the replay journal; operator/source grant records remain
server-owned. The worker needs the existing job permissions plus query and the
scoped dead-letter Blob trigger/receipt permissions. `FoundryDeadLetters` must
use the approved private identity connection. No role grants, resources or
credentials are created by this task. The candidate's managed identity, private
DNS, dead-letter binding and serialized multi-host topology require separate
release checks. API clients and the query adapter follow the API process lifetime.

## Evidence

The full local suite passed 168 tests, including signed synthetic JWT authorization,
concurrent duplicate replay requests, persistence restart, lost start acknowledgment,
stale versions, revocation, redaction, late deliveries and browser controls.

`python scripts/t24_acceptance.py` ran an actual Azure Functions Core Tools host
and Azurite on loopback with generated PDFs. It observed malformed PDF terminal
persistence, a provider Retry-After retry followed by terminal failure, viewer
replay denial, duplicate operator replay acceptance, corrected provider success,
exactly one fixture publication and the shared trace. The harness removes its
owned processes and temporary data. Cosmos is a persistent SQLite wire fixture;
model, Search, publication and identity data are synthetic fixtures. It does not
prove real Cosmos IAM, a hosted model or a live Azure publication.

Standard CI runs that same generated-only host test without Azure credentials,
Service Bus/SQL emulator licensing or billable services. Keep private PDFs and
answer keys out of the public test corpus.
