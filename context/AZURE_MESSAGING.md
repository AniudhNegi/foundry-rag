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
