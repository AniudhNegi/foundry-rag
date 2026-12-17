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

## Offline runtime package

From the repo root, run `python scripts/package_t22.py /tmp/foundry-t22.pyz`.
It selects only the application sources, browser asset and pinned dependency
lists from the chosen Git tree (HEAD by default). It records the source tree
ID and excludes untracked data, environment files and credentials. Build with
the same Python toolchain for byte-for-byte comparison.

Use a Python 3.12 environment with the listed requirements installed.
The commands are `python /tmp/foundry-t22.pyz api` and
`python /tmp/foundry-t22.pyz worker consume`. The browser remains loopback
only. This bundle is not a container image, Entra configuration or Azure
deployment; cloud artifact delivery and runtime wiring still need verification.
