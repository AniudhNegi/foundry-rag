# T18 local publication and replay

The publisher writes deterministic IDs through an injected index, checks every result and then verifies observed IDs against the full version manifest. It requests a compare-and-swap activation only after verification. The publication adapter must recheck authorization, expected revision and the target's current eligibility atomically. Retrieval must use that authoritative pointer, not whichever Search records are visible. Failed or late jobs must not change it.

Synthetic tests fail an individual write, preserve the old pointer, and repair the missing rows on replay. They also reject embedding dimension mismatch and denied publication. Live Foundry embedding, Search per-document results, consistency timing and durable Cosmos compare-and-swap are still pending; the ports do not claim to provide those guarantees by themselves.

## Azure Cosmos publication adapter (offline protocol verification)

`CosmosPublicationCatalog` puts stage eligibility, the active pointer, its
verified manifest IDs, and the versioned Blob preview locators in one bounded
document keyed by tenant and logical source. The worker binds a complete set of
preview locators before calling the Search publisher, which changes the pointer
only after Search readback passes. The trusted control plane must perform stage
and revoke operations after authorization. Query callers use the active pointer
as input to independent ACL evaluation and recheck authorization after preview
reads. A stale revision or concurrent revocation causes the conditional write
to fail, without retrying against the new revision.

The Azure draft uses a single-region Strong consistency policy for authoritative
authorization reads; plan its throughput cost before provisioning. The Entra
token callback is for the Cosmos data plane. Offline tests model the
[document read](https://learn.microsoft.com/en-us/rest/api/cosmos-db/get-a-document)
and [conditional replace](https://learn.microsoft.com/en-us/rest/api/cosmos-db/replace-a-document)
protocol. The adapter intentionally rejects oversized manifests rather than
partially activating a source; live identity, private networking, and Azure
consistency behavior have not yet been tested.

## Integrated document path (synthetic)

`ingest_document` validates and groups citation-bearing chunks, writes previews,
then publishes through Search and the Cosmos compare-and-swap catalog.
`DocumentQuery` rechecks the caller's source access and published manifest,
limits Search to authorized evidence, validates exact quotes, and resolves them to
a matching version-pinned preview. The integrated test uses the production
adapters with simulated transports; it exercises the whole page-63 path, partial
index failure, unauthorized citation lookup and revocation during a preview read.
The browser upload route and the live Azure run remain separate.

The opt-in `foundry_rag.azure_smoke --execute --run-id <disposable-suffix>`
command uses fixed synthetic content and hard-bound Search, Blob and Cosmos
test names. It provisions no Azure resources. Run it only from the preapproved
private test job; it writes a fixture and index there, reads it back through
the reader adapters, and verifies that the reader receives HTTP 403 for a
non-creating Search write probe. This command does not by itself verify live
telemetry or execute a deployment or cleanup.
