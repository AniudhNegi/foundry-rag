# T22 synthetic messaging preflight

This default-off messaging slice is not a complete deployment. It requires
a disposable versioned Blob source, disposable VNet with a private-services
subnet and temporary worker identity. Do not target a shared storage
account, VNet or DNS zone with this disposable module.

Only BlobCreated events under inputs can target blob-ingest. Event Grid uses
its system identity and queue-scoped send access; the worker receives on
that queue. Service Bus denies general public traffic and disables local
auth; the trusted Microsoft service exception is enabled for Event Grid.
The worker uses Private Link and private DNS. Live delivery and network
denial still require Azure validation.

Before provisioning, compose the private data services, API/worker runtime,
Entra sign-in and cleanup deadline into a single owned test deployment.
Do not start the billable queue separately. The expiry tag does not
automatically delete resources.
