# T22 synthetic private data and messaging preflight

**Latest evidence (2026-12-18):** the bounded synthetic Azure browser flow passed
upload, Ready, cited answer, page-63 preview, reader revocation and abstention.
See [the live acceptance record](../../context/evidence/T22_LIVE_ACCEPTANCE.md). Early teardown
has been requested; absence verification is pending. The sections below describe
the implementation and its earlier readiness checkpoints. They are not production
deployment approval or private workbook sign-off.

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
  trusted Microsoft services exception permits Event Grid. One explicit
  network rule selects the disposable private-services subnet with its
  Microsoft.ServiceBus service endpoint. This satisfies Azure's nonempty
  selected-network requirement. Worker DNS resolves the Private Link endpoint. The worker uses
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

## Independent GitHub teardown runner

The manual **Independent T22 teardown** workflow has a rehearsal mode using
local provider fixtures and a live mode using GitHub OIDC federation. Live mode
requires an existing authorized identity in repository variables
`T22_TEARDOWN_TENANT_ID` and `T22_TEARDOWN_CLIENT_ID`. Use the effective subject returned by
`gh api repos/AniudhNegi/foundry-rag/actions/oidc/customization/sub`.
This repository uses the immutable subject
`repo:AniudhNegi@69972736/foundry-rag@1499772511:ref:refs/heads/main` with audience
`api://AzureADTokenExchange`. Its effective resource-group permissions must
include reading the reviewed resource types and deleting their pinned parents and deployment stack. Child resources removed with a pinned parent need read permission.
Identity creation and Azure role grants follow the owner-approved continuation scope.

Before dispatching live mode, prepare a JSON manifest containing `run`
(the serialized `t22_deadline.Run`) and `resources` (the exact reviewed list
of objects with ARM `id` and `apiVersion`). Pin its canonical SHA256 with
`t22_watchdog.fingerprint`. Do not include credentials or private data.
Choose a fresh run ID and clock starting within two minutes after successful
arming. The workflow refuses pre-existing stack or resource IDs and verifies
effective read/delete actions. Wait for the uploaded `teardown-armed` artifact
and the running watch step before starting any Azure deployment. Verify the
artifact hash, commit, GitHub run ID and absolute times. If runner startup or
authentication misses that window, generate a new manifest and re-arm.

The GitHub runner remains active independently of the Mac. It exchanges fresh
OIDC credentials for each ARM call, begins deletion at `watch_at` (no later than
+2h45m), and checks every pinned ID for absence. Only the named stack is deleted,
using delete-resources with resource-group and management-group detach.
Tags must match and managed IDs must be a subset of the reviewed inventory,
allowing cleanup after partial creation or deletion. Unknown managed IDs halt
deletion. HTTP failures retry until the absolute four-hour deadline, then fail
the workflow visibly. An absent stack with remaining resources fails verification.
A canceled runner, GitHub outage, Azure denial or slow provider deletion can
still defeat the cutoff. Keep time for recovery and verify actual absence.

Run the same rehearsal locally with
`python -m unittest discover -s tests -p test_t22_watchdog.py -v`.
A green rehearsal proves cleanup logic. Live readiness additionally requires
successful federation, effective permission checks and an armed GitHub run with
the actual reviewed inventory. The rehearsal makes no Azure requests.


The live empty-stack proof succeeded on 2026-12-18 IST in
[GitHub run 50149046391](https://github.com/AniudhNegi/foundry-rag/actions/runs/50149046391).
The runner authenticated, published arming evidence, deleted the tagged empty
stack and verified absence. No billable resources were in that proof.
The fixture runtime and browser upload still need their own acceptance evidence.

## Temporary operator console relay

When the Mac cannot configure a VPN unattended, the synthetic localhost test
can use the existing worker's authenticated Container Apps console connection.
Run the loopback module with the installed Azure CLI 2.94.1 Python interpreter,
`PYTHONPATH=src`, `--api-host` and `--console-worker fdrt22-{runId}-worker`.
This option requires the operator's existing Azure console access and the
same test subscription. The remote Python process uses standard HTTPS to the
API within its own environment, including certificate verification. The API's
delegated Entra authorization stays active on every request.

The temporary relay requires no additional deployed service or published
image. It disables remote terminal echo and waits for readiness before
forwarding any delegated credential. It accepts only the synthetic test
collection at localhost. Credentials remain in memory and failures expose a
redacted response. The CLI console transport is an internal SDK dependency
verified against the installed version. Local fixtures cover framing and
credential readiness. An actual worker console connection must be verified
during the bounded synthetic run. This option is for operator acceptance.
Production browser access still requires its own deployed design.


The temporary API emits one redacted W3C span per request and returns its
traceparent header. Console records contain stage, opaque route digest,
duration and outcome. Acceptance can inspect them through the authorized
Container Apps console log stream. The request body, access token and response
text are excluded from these records. Persistent export and cross-service
propagation still belong to monitoring tasks.


A resumed synthetic attempt can choose shorter windows with
`Run.new(..., cleanup_after=timedelta(minutes=45), expire_after=timedelta(minutes=90))`.
Record validation preserves those timestamps and rejects a cleanup interval
beyond 2h45m or a lifetime beyond four hours. Older four-hour run records
remain valid. The watchdog recognizes Azure's lower-case deleting state and
waits for completion without resubmitting deletion on each poll.
