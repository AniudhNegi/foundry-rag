# T26 GitHub App candidate

Status: implemented and verified locally; live continuation is now authorized.
App registration/installation and live acceptance are pending. The default-off
live templates require the independent cleanup gate described below.
The owner selected `AniudhNegi/foundry-rag`, repository ID `1499772511`, account
ID `69972736`, default branch `main`. The identifiers were read from GitHub;
[the non-secret selection profile](selected-repository.json) deliberately has no
invented App, installation, endpoint or secret references.

## Runtime contract

Deploy this as a separate webhook service, keeping the document API private.
The `/hooks/github` POST route uses HMAC-SHA256 over the original bytes and
constant-time signature comparison. Functions auth is anonymous because GitHub
uses the webhook signature, not an Entra user token. Only the GitHub receiver
needs ingress; no API ingress change is included here. The candidate indexes
no functions unless `FOUNDRY_T26_GITHUB=1`.

The runtime needs existing resources, the scoped managed identity, and these
non-secret settings:

| Setting | Purpose |
|---|---|
| `FOUNDRY_T26_GITHUB` | Default off; explicitly set `1` only for approved setup |
| `AZURE_CLIENT_ID` | Existing receiver/outbox managed identity |
| `FOUNDRY_COSMOS_ENDPOINT` | Existing Strong-consistency operations catalog |
| `FOUNDRY_GITHUB_APP_ID` | Registered App's numeric ID |
| `FOUNDRY_GITHUB_WEBHOOK_SECRET_REFS` | One or two comma-separated, version-pinned Key Vault secret URIs |
| `FOUNDRY_SERVICEBUS_NAMESPACE` | Existing namespace; sender targets only `github-sync` |
| `AzureWebJobsStorage` or its approved identity-based equivalent | Functions timer monitor storage |

Install the repository's ingestion/Entra dependencies and the pinned Functions
SDK from `infra/t23-local/requirements.txt`. `host.json` exposes the exact route
without an `/api` prefix. Apply request-size limits at the ingress as well as in
the app; the receiver accepts at most 1 MiB and returns 413 for larger deliveries.
Large or missed pushes require the later T30 inventory/reconciliation path.

## App registration and credentials

Generate the reviewable registration manifest without contacting GitHub:

```sh
python scripts/github_app_manifest.py --webhook-url https://approved-host.example/hooks/github
```

The manifest requests only `contents: read` and `metadata: read`, subscribes to
push, disables OAuth-on-install, and makes the App private. Register it under the
owner's account, then install with **Only select repositories**, selecting only
`AniudhNegi/foundry-rag`. GitHub sends installation lifecycle events independently
of a push subscription. Do not configure organization-wide/all-repository access.

Store the generated App PEM and webhook secret directly in the approved Key
Vault. Never print them, commit them, send them in chat, or put their values in
environment variables. Do not create an OAuth client secret for this integration.
Give the receiver only secret-get access to the webhook credential; the future
snapshot worker separately needs secret-get access to the App PEM. No Key Vault,
role grants or secrets have been created by this task.

`VaultSecrets` reads only explicit Azure Key Vault HTTPS secret-version URIs
with managed-identity authorization. Disabled, expired, not-yet-valid or
mismatched secret versions fail closed. Rotation can temporarily configure two
pinned webhook versions: add the new version, update the hook, remove the old
reference, then disable the old version. An unavailable configured version fails
the request rather than skipping credential validation.

`GitHubApp.installation_token` loads the pinned PEM from Key Vault, signs a
short-lived RS256 App JWT, verifies the App/installation/account and read-only
permissions, and requests a token narrowed to exactly the selected repository ID.
Suspended installations, all-repository selection and broader permissions are
refused. Tokens remain ephemeral in memory. No PAT fallback exists. T27 must
reauthorize through this provider before every snapshot fetch.

## Trusted mapping and durable enqueue

The owner/control plane supplies a tenant, collection, policy, selected branch
and enrollment epoch. `mapping_records(...)` produces the installation and
repository control records for those explicit numeric IDs. Validate the live
installation using `GitHubApp` before seeding them in the `sources` container.
Provision these records only through an approved control identity; there is no
public mapping-write endpoint and webhooks never self-enroll a repository.
An enrollment change increments the parent and repository epoch; any gap fails
closed. Each installation currently belongs to one collection/policy.

A valid selected push reserves one create-only `t26_github` Jobs record before
HTTP 202. It stores the chosen scope, branch, exact commit, payload digest and
opaque trace; commit messages, file lists, clone URLs, credentials and raw event
bodies are discarded. Tenant/policy fields in the delivery cannot select scope.
A repeated delivery UUID returns the original job; the same UUID with different
signed content is refused. Idempotency records do not expire.

The 30-second outbox timer re-reads both job and current mapping, then sends only
opaque job references to `github-sync`, with a deterministic broker message ID
and traceparent. Broker acknowledgment precedes the conditional sent marker.
A lost acknowledgment may deliver the same reference again, never a new
registered job. Consumers must deduplicate by that job ID; this is at-least-once
transport, not an exactly-once broker guarantee. `sent` means enqueued, not indexed.
Mapping revocation/epoch changes cancel pending jobs. Repository-access changes
at GitHub itself must also be checked before fetch, even if a webhook is missed.

Selected branch deletion and installation lifecycle events persist minimal
control intents for later reconciliation. They do not fetch code or implement
T30's revocation of already indexed content. Unselected branches and pings return
an explicit ignored result; unknown installations/repositories are rejected.

## Verification and live blocker

The full local suite passed 199 tests. T26 tests use generated RSA keys, synthetic
HMAC secrets, persistent SQLite Cosmos wire semantics, actual localhost HTTP,
the Functions WSGI adapter/binding indexer and actual Service Bus SDK message
objects. They cover concurrent duplicates, persistence before acknowledgment,
restart recovery, tampered signatures, bounds, scope injection, rotation, lost
broker acknowledgment, stale mappings, readonly permissions and pinned Vault
references. They do not call Azure, fetch repository contents, or use real keys.
CI also retains the existing real local Functions/Azurite recovery acceptance.

Read-only ARM inventory found no Key Vault, Function App or Container App in the
current subscription on 2026-12-18. The current GitHub CLI credential cannot list
App installations (403); its permissions were not broadened. A selected repository
alone does not establish an installed App. The live gate still needs an approved
webhook host, Key Vault, App registration/installation, pinned secret versions,
identity/network configuration and a live delivery/redelivery check. The repo's
Azure guardrail forbids provisioning or charge-committing operations, so this
part was blocked at cbac20f and is now explicitly authorized as recorded below.
Subscription/billing settings stay unchanged. T26 must not be marked fully
complete from the offline test evidence.

Protocol references: [GitHub signature validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries),
[redelivery guidance](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks),
[App manifests](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest),
[App and installation token REST endpoints](https://docs.github.com/en/rest/apps/apps),
and [Key Vault secret-version reads](https://learn.microsoft.com/en-us/rest/api/keyvault/secrets/get-secret/get-secret).

## Authorized live continuation (2026-12-18)

The owner authorized required Azure resources and App setup within the cumulative
INR 5,000 project cap, without subscription/offer/billing changes. The observed
project-group month-to-date cost was INR 331.8383; reserve INR 2,000 for earlier
unsettled usage and bound this additional runtime to INR 750. Reports lag and
are not a cutoff mechanism. UK South retail Premium Service Bus pricing returned
INR 86.1729 per messaging-unit hour; one unit, six private endpoints, 400 RU/s and
a scale-limited Flex host fit the conservative four-hour allowance.

`vault.bicep` creates a credential-only standard Key Vault and the owner's
vault-scoped setup grant. Keep that vault for the project: secrets do not require
an hourly compute instance. Bootstrap allows only the operator IPv4 under Entra
and RBAC; disable public access after setup. No secrets are template parameters.

`live.bicep` defaults off. Its runtime stack contains the identity, private VNet,
private endpoints/DNS, Strong Cosmos catalog, private Premium Service Bus,
versioned storage, scoped grants and Functions Flex host. Ingress permits only
GitHub hook CIDRs and the operator IPv4. Temporary operator firewall exceptions
for storage/Cosmos support package upload, mapping bootstrap and acceptance;
close them after verification. The document API is not made public.

Before creating the hourly runtime, compile/validate the template, preview and
review all new IDs, run tests and exact-commit CI, and arm `t26-teardown.yml` with
the immutable inventory and absolute timestamps. The independent runner starts
cleanup by +2h45m and verifies absence by +4h even if the Mac disconnects. It has
read/delete permissions for run resource types, no provisioning or secret-read
permission, and no vault-delete permission. Existing Foundry resources and the
credential vault must not be adopted into its inventory.

Build the allowlisted Linux package with `scripts/package_github.py` and pinned
runtime dependencies in this directory. Use `python -m foundry_rag.github_setup`
on loopback for the owner registration flow: a one-use state protects the
callback, generated PEM/webhook values go directly from GitHub into Vault, and
only App metadata and pinned secret references are written locally. The unused
OAuth client-secret response is discarded. Never expose the callback code or
store credential values in a log, environment setting, deployment output or
public artifact. Registration and live delivery evidence are still pending.
