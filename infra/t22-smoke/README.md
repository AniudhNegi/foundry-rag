# T22 synthetic private data and messaging preflight

This default-off template is not a complete deployment. Its three conditional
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
and role scopes. Before provisioning, still verify a private browser path,
synthetic sign-in, fixture bootstrap and the teardown deadline.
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

## Container image check

The Foundry CI workflow builds with an isolated context containing only the
bundle, then smoke-tests the image as a non-root user on a read-only
filesystem with no external network. It does not publish an image or make
Azure calls. For a local build with Docker available:

```sh
build_context="$(mktemp -d)"
python scripts/package_t22.py "$build_context/foundry-t22.pyz"
docker build -t foundry-t22:test -f infra/t22-smoke/Dockerfile "$build_context"
docker run --rm -i --network none --read-only --entrypoint python foundry-t22:test \
  - /app/foundry-t22.pyz < scripts/check_t22_image.py
```

A deployable registry location, Container Apps wiring, and actual
Entra sign-in remain separate from the offline image check.

## Temporary Azure runtime (not deployed)

The default-off runtime module pins the verified public synthetic image by
digest. It uses an internal, VNet-integrated Consumption environment. The
API accepts HTTPS ingress only within that environment, deliberately omits
the developer token-entry page, and retains its existing delegated token
checks. The worker has no ingress. Both are fixed to one small replica with
separate managed identities. Inference access is scoped to the existing
Foundry resource, and the environment uses Azure Monitor for logs. No shared
credentials, new registry or Azure billing changes are included.

The fixture bootstrap is a manually started job, capped at 120 seconds
with no automatic retry. It is restricted to this run's Search and Cosmos
endpoints. It creates the synthetic index and the reader/uploader records
for one approved test user's object ID. Retries verify matching state
without overwriting a conflicting index or grant. It does not upload any
document or grant tenant-wide access.

Still required: a private way to reach the API from the test browser, the
test Entra registrations and delegated consent, a generated PDF upload,
and a verified teardown mechanism. Nothing has run in Azure.

## Optional private browser route (not deployed)

Both `deployApproved` and `deployVpnApproved` default to false. The extra
gate authorizes only a certificate-authenticated IKEv2 point-to-site VPN
for the disposable VNet. Its public address accepts VPN connections; it
does not serve the API. The Container Apps environment stays internal.
With the VPN option, app ingress is enabled for clients that reach the
environment's private VNet address, with HTTPS and Entra checks still on.

Before provisioning, confirm no client address overlap and reserve time
for gateway creation and deletion. Install the one-off client certificate
on the Mac, connect the native IKEv2 client, and use the returned internal
IP and API hostname for private DNS/TLS. Only the public root certificate
belongs in deployment parameters; client and root private keys never go
to GitHub or Azure. Verify that the API is unreachable off VPN, then on
VPN verify HTTPS, anonymous denial, and an allowed synthetic request. Keep
Storage, Cosmos, Search, and worker off the public internet. Delete the
gateway and its public address with the rest of the disposable stack.

## Local sign-in and cleanup guard

Run `python -m foundry_rag.t22_loopback --tenant … --client … --audience …`
with the temporary Entra IDs and open `http://localhost:8765`. To test the
private API through the approved VPN add `--api-host … --api-ip …` from the
deployment outputs. The loopback origin uses authorization-code PKCE with
a short-lived, one-use state. The browser retains the returned access token
only in memory. The relay verifies TLS against the Container Apps hostname
and forwards only the synthetic collection routes to the specified private
IP. Without the two endpoint arguments, sign-in can be checked without Azure
compute; document routes cannot reach Azure.

The deadline guard derives teardown at +2h45m and a hard deadline at +4h
from the same UTC start, and rejects an absent or late cleanup wake. Its
cleanup command is unavailable unless the tagged stack and managed IDs
match the reviewed inventory. It generates a command; it does not start
or delete a deployment. Before a paid run, confirm an independently
scheduled authenticated cleanup path can actually run, including if the
Mac goes offline. Begin deletion at the earlier boundary, verify absence,
and don't use an expiry tag as a guaranteed cutoff.
