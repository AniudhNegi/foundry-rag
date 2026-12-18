# T23 private Durable worker candidate

This candidate is not deployed or enabled by the existing templates. Do not
run it alongside the existing receiver on `blob-ingest`. Before live use,
verify a single serialized starter across all hosts for this task hub, including
any core-count multiplier in the Service Bus listener, and managed identity,
private networking and cost approval. The get-status/start pair alone is not a
distributed lock. Keep instance history for at least the delivery lifetime;
terminal states are deliberately not restarted by repeated queue messages.

The starter uses the existing Blob enrollment and creates the source/job
records before scheduling. The Durable input includes only two opaque job
IDs; no event URL, PDF contents, ETag, credentials, or Azure response body.
The activity re-reads the catalog and job, matches current enrollment, fetches
only the registered Blob version, and reuses already committed page artifacts.
The orchestrator uses replay-safe timers and at most four attempts. A
`Retry-After` beyond 60 seconds fails closed. Known Blob, Search, and Foundry
transport timeouts and retryable HTTP responses are eligible for retry, not
authorization or data-validation failures.

This is a single bounded publish activity with reusable page checkpoints,
not a production fan-out across page ranges. Infrastructure, managed identity
permissions, Azure Service Bus delivery, deployed stage-level concurrency,
and release acceptance are not verified by local tests. Keep this worker
off by default and scope identity access to the existing approved resources.
