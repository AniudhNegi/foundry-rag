# Storage, messaging and operational state (T09)

The offline module separates Blob inputs, Git snapshots, derived artifacts and failed Event Grid deliveries. Only subjects under `/blobServices/default/containers/inputs/blobs/` are accepted. The trailing slash, exact case and create/delete event list keep snapshots, derived artifacts, failed deliveries, and similarly named containers out of this subscription.

Event Grid sends to the Blob-ingest queue through its system-assigned identity. Delivery retries use explicitly supplied count and TTL; exhausted delivery goes to the failed-events container. Service Bus has separate GitHub and Blob queues, duplicate detection, bounded delivery attempts and its native per-queue dead-letter subqueue. A worker still needs durable idempotency, which is not supplied by broker deduplication alone. Replays must verify source version and authorization.

Storage containers do not allow anonymous access, shared keys are disabled, and network access defaults to deny. The storage and Service Bus configurations explicitly allow the trusted-service bypass needed for authenticated Event Grid push; this is not unrestricted public ingress. Have the owner approve the network exception, private endpoints/DNS, the supporting broker tier and actual routing before production deployment. The Event Grid identity has only queue send and failed-container write permissions. API, processor and GitHub worker get container-specific access. Webhook sends only GitHub jobs; only the orchestrator receives the processing queues.

Cosmos holds source, job and publication records keyed by source identity. The API reads the operational database and the orchestrator writes it. Configure job TTL, derived/snapshot/failed retention and queue TTL explicitly. No automatic input deletion is configured; invoke policy-aware application deletion after owner-approved retention. Live DNS and resource permissions, deployment settings, data-plane behavior, retention values and all paid capacity remain unverified and unapproved.

## Version-pinned citation previews

`AzureBlob` reads only server-configured containers over HTTPS using an
Entra token for `https://storage.azure.com/.default`. The authorized API
identity should have container-scoped Blob Data Reader, not account keys.
A trusted locator record maps a citation to an exact derived preview
artifact, Blob version ID, strong ETag and bounded byte range. It does not
interpret PDF page numbers as file offsets or accept a path from the caller.

The read pins the version with `versionid`, sends `If-Match` and verifies
the returned range, length and ETag before using the bytes. The shared
citation gate checks access before resolving a path and after the read.
Provider failures do not fall back to the latest Blob version. A future
HTTP route must choose a safe response content type; this adapter does not
serve stored HTML or forward storage response headers.

Tests simulate the Blob response. A deployed storage account, creation of
derived preview artifacts, and live access tests are separate steps.

`AzureBlobWriter` writes one bounded preview per artifact under a deterministic
source, citation and content key. A [conditional Put Blob request](https://learn.microsoft.com/en-us/rest/api/storageservices/put-blob)
prevents replacement and checks the content checksum. If the object already
exists, a bounded read must match the complete expected bytes before its
version ID and ETag are accepted. The caller must have a leased staged source,
use an identity scoped to the derived container, and persist the locator in
the authorization-controlled publication catalog. The download path still
requires matching citation authorization and the exact stored version.

## T15 upload and discovery

Install the pinned packages in `requirements-ingestion.txt` and `requirements-entra.txt`.
Set `FOUNDRY_INPUT_ENROLLMENTS` on both the protected API and the ingestion worker
to a JSON array of objects with `tenant`, `collection`, `policy` and `prefix`.
Each registered collection owns one distinct directory prefix in the configured
account's private `inputs` container. Prefixes end with a slash. Existing files
under those prefixes use the same policy as newly uploaded files. Inventory
does not infer permissions for other paths.

A trusted administrator creates an uploader grant in the Cosmos `sources` container.
Its fields match the reader grant in [the protected host contract](ACCESS_POLICY.md#protected-api-host),
with `digest("uploader", tenant, collection, subject)` for both keys. Upload
requires the delegated `Sources.Write` scope and this grant for the enrolled policy.
The API identity uses a user delegation key and input-container data access.
The offline Bicep template includes the account-level Blob Delegator role and
optional exact browser origins in `settings.uploadOrigins`.

1. Send `POST /v1/collections/{collection}/uploads` with the user's access
   token and the JSON body `{"extension":"pdf"}`.
2. Send the file bytes directly to the returned URL with its PUT method and
   returned headers. The HTTPS signature expires in 15 minutes and permits
   creation at the one generated blob name. Keep the URL out of logs.
   This flow uses a single Put Blob request; resumable block uploads are a separate capability.
3. Keep the returned source ID to poll the existing status route under a reader
   grant. Its record becomes visible when the worker registers the committed blob.

The orchestrator identity needs input-container read, queue receive and Cosmos
write access. Set `AZURE_CLIENT_ID`, the Container Apps identity environment,
`FOUNDRY_BLOB_ENDPOINT`, `FOUNDRY_COSMOS_ENDPOINT`,
`FOUNDRY_INPUT_ENROLLMENTS`, and `FOUNDRY_PIPELINE_VERSION`.
Run `python -m foundry_rag.ingestion_worker inventory` for initial or repeat discovery.
Run `python -m foundry_rag.ingestion_worker consume` with
`FOUNDRY_SERVICEBUS_NAMESPACE` for the Event Grid-backed `blob-ingest` queue.
Use `PYTHONPATH=src` from a checkout. Both paths require Blob versioning.

An event's subject, account, container, name, and ETag identify the committed
version. A later replacement cannot silently change the job's input.
Cosmos create and conflict verification converge on one job per tenant,
source, Blob version and pipeline version. The source row can be created first;
redelivery repairs an interrupted job write and acknowledgement follows persistence.
The job contains references only and overrides container expiry to preserve
deduplication on later inventory. Retiring these records requires coordinating
source retention and replay eligibility. Delete notifications are preserved in
the dead-letter queue for T25.

Local acceptance uses Azurite 3.38.0 over loopback HTTPS with versioning,
signed synthetic API tokens, and local Cosmos and queue fixtures. With
`azurite-blob` and `openssl` on PATH, run
`PYTHONPATH=src python -m unittest discover -s tests -p test_blob_ingress.py -v`.

## Opt-in private PDF publication

Set \`FOUNDRY_PROCESS_PRIVATE_PDF=1\` on a worker inside the approved private
network to publish browser-profile uploads after recording their durable
job reference. The worker uses the registered input container, exact
Blob version and ETag, a bounded text-layer PDF parser, and the existing
guarded Search/Cosmos publication path. A repeat after commit avoids
downloading or publishing again. The API reports Ready only once the
queued source has a valid active publication for its policy. Unsupported
sources stay on the existing job-reference path. Live automatic replay,
failed-job management, scanned PDFs, and deployed permissions are outside
this offline checkpoint.
