# T22 synthetic private data and messaging preflight

This default-off template is not a complete deployment. Its two conditional
modules create only disposable test resources in UK South. The messaging
module references the test storage, VNet, and worker identity from the data
module; it does not accept externally supplied resources.

- Blob Storage is versioned, HTTPS-only, and keyless. The API can write
  `inputs`; the worker reads `inputs` and writes `derived`. The API only
  reads `derived`.
- Azure AI Search uses one Basic replica and partition. The worker can
  initialize and populate the index; the API only queries it.
- Cosmos uses one region, strong consistency and shared 400 RU/s across
  `sources`, `jobs`, and `publication`, partitioned by `/sourceKey`.
  The worker can update those containers. The API reads only source
  authorization and published records.
- All three data services disable public network access and use private
  endpoints and DNS. Use an isolated ownership scope; never reuse a shared
  private DNS zone in a disposable test.
- Only BlobCreated events under `inputs` reach the queue. Event Grid sends
  using its managed identity, and the worker receives using its own
  identity. Service Bus denies general public traffic and local auth; the
  trusted Microsoft services exception permits Event Grid. The worker uses
  Private Link and private DNS.

Offline validation checks the compiled default-off gates, network policies
and role scopes. Before provisioning, still integrate the API/worker runtime,
synthetic sign-in and fixture bootstrap, and a verified teardown deadline.
Do not run this partial template in Azure: expiry tags do not delete
resources automatically.
