# Combined T41–T43 staging preparation

On 2026-12-23 the owner approved replacing the project-only cumulative INR
5,000 cap with INR 7,000, and one combined tax-inclusive INR 2,000 staging
allowance, up to eight hours. No Azure subscription or billing settings may
change. Preserve the prior guard for legacy standalone runs. The new
`c41...` run IDs require a separate exact owner-approved combined scope,
commit, inventory hash and one-time allowance. No proof is authorized by code
or a local unit test alone.

The [GitHub-hosted job execution limit](https://docs.github.com/en/actions/reference/limits)
is six hours. One independent teardown job therefore limits this combined
run to 5h45m, starting cleanup no later than +4h15m with at least 90 minutes
of independent verification. Do not extend cleanup deadlines or add new
metered deployments on failure. Independently protect all cleanup scopes,
including external Entra, GitHub and Key Vault access. Prefix and actual
run identity must match the reviewed manifest.

T41 first: generated PDFs (including separately pinned 17-page recovery
fixture), text, image, audio, video and one synthetic GitHub snapshot,
verified source versions, access, citation, telemetry, faults and
actual Event Grid dead-letter replay. The real local GitHub App connector
and archive read succeeded on the isolated synthetic fixture, with token
revoked and temporary App/key removed; another live run requires its own
scoped App and credential lifecycle.

T42 uses the same private environment: the bounded helper targets 304
single-attempt queries in 38 waves of eight, then 30 individually
hash-reviewed normal-size fixtures, with no retry of ambiguous uploads,
and numeric observations only. T02 representative sizes/durations require
owner review. A private direct API transport is still necessary; the
operator relay's per-request shell introduces latency and must not be
used for the SLO test. Correlate actual server-side query spans and
source-version publication/queue observations to the isolated run/window;
never fabricate trace IDs or treat client dispatch as server concurrency.
For the revised cost receipt provide the recorded 700000-paise cap and
exact approval hash. No new spending authority follows from that receipt.

T43 follows after queue drain: same private stack, immutable known-good
revisions, schema/envelope compatibility, maintenance-mode/fence, scoped
logical job recovery, rebuilt index, actual answer/citation and both
outside/revoked access denials. The new injectable orchestration contract
requires a reviewed private transport and disposable restore targets. It
is not Cosmos PITR or live Azure rollback. Any additional data-plane
containers or grants must be pinned in the reviewed cleanup inventory;
do not use live app's authorization records as a restore shortcut.

No Azure resources or production deployment were created by these
preparations. Staging sign-off remains pending until authentic live
observations and teardown are verified.

## Security scan remediation (2026-12-23)

Combined source `cd6a0a3` passed 431 local tests and hosted CI, but the
updated Grype database blocked API and worker image release on pypdf 6.21.4
(GHSA-vxwm-8m4v-3m2w). The scanner identifies 7.2.0 as fixed. All runtime,
local and hash-locked Functions requirements are updated together; the
patched dependency directory scans with no high/critical matches on the
updated database, and 431 local tests pass including the Blob emulator.
The full exact-source release image and hosted CI checks must pass before
any metered deployment. The scan policy remains fail closed.

## Private load and recovery transport preparation

The combined API explicitly opts into eight executing WSGI requests and eight
queued requests, rejecting excess admission with 503; legacy deployments
retain the serial server. Local loopback saturation and graceful recovery
were checked. A direct TLS driver inside the reviewed private network avoids
per-request management-plane relay overhead. Generated-only candidate corpus:
15 PDFs (20–30 pages each, 366 total, dense synthetic text) and 15 text
files (35–96 kB each), about 1.92 MB total. This is proposed PDF/text load
calibration, not an approved T02 representative media/code performance profile.
The media and code end-to-end gates remain separate.

The combined-only recovery-data stage adds 12 exact resources in the same
Cosmos account and storage account: isolated shared-throughput (400 RU/s)
recovery database and three containers, container-scoped roles, and isolated
derivative storage with narrow roles. The 143-resource inventory exceeds
the previous 30,000-character workflow dispatch limit; the bounded 40,000
limit still requires exact manifest hashing and scope validation. Include the
extra database capacity in the cost check. The recovery API is PDF-only
and consults current original access and publication state; ordinary workers
reject recovery settings. Local tests cover exact job copying and revision
management, not an actual Functions upgrade, restored Search index, or live
rollback. No staging sign-off or metered resources created by this change.

The load driver now records the actual server-generated root-query trace ID
from the authorized combined-stage response header. Exact trace joins are
required alongside server UTC interval and client round-trip latency; missing
or duplicate receipts stop the campaign. No synthetic trace is accepted as
Azure performance evidence.

### Disposable combined-stage credential vault (proposed)

The combined-only alternative avoids modifying the persistent project Key
Vault entirely. It adds one run-named Standard RBAC vault and two runtime
read grants to the existing private-link stage, with no public access, no
shared keys or vault access policies. A secure ARM parameter imports only
the temporary fixture App key, expiring at the bounded cutoff; no secret
value is returned. The dedicated vault contains no other credentials and
its deletion is part of the protected stack teardown. GitHub App/key
revocation is independently required; soft-deleted vault metadata may
remain for its seven-day retention. The alternative still needs exact
owner scope approval and a fresh budget check before use.

## Meaningful Azure resource naming (D12 onward)

The approved D12 naming profile is `meaningful-v1`, selected only for the
exact synthetic staging run ID `c41f23d12`. The legacy profile still resolves
all earlier reviewed run IDs, including D11, exactly as before. New runs must
be explicitly reviewed for the profile, and the resolved names must be
used consistently by ARM/Bicep, inventory, role scopes, private endpoints,
package publisher, runtime validation and teardown. Do not rename existing
resources in place. Persistent project resources and standard Azure private
DNS zone names stay unchanged.

| Purpose | D12 resource name |
| --- | --- |
| Staging proof group | `foundry-rag-stg-d12-proof` |
| Managed infrastructure group | `foundry-rag-stg-d12-infra` |
| Virtual network | `foundry-rag-stg-d12-vnet` |
| Container Apps environment | `foundry-rag-stg-d12-apps` |
| API container app | `foundry-rag-stg-d12-api` |
| Function worker | `foundry-rag-stg-d12-worker-fn-64010` |
| Registry | `fdragstgd12acr64010` |
| Document storage | `fdragstgd12docs64010` |
| Functions storage | `fdragstgd12func64010` |
| Search | `foundry-rag-stg-d12-search-64010` |
| Cosmos DB | `foundry-rag-stg-d12-cosmos-64010` |
| Service Bus | `foundry-rag-stg-d12-bus-64010` |
| Fixture vault | `frg-stg-d12-kv-64010` |

Names subject to lowercase/alphanumeric or length constraints use compact
formats and a deterministic collision-avoidance suffix. Human-readable names
include the project, environment, run, and function. The suffix is not a
security boundary or a substitute for exact authorization and manifest IDs.
For future runs, verify provider naming restrictions, global availability,
compiled template and manifest fingerprints, all exact-scoped identity and
role links, private DNS, package pins, and matching teardown scopes before
reviewing any paid launch. D12 has no fresh paid-run authorization at this
point; naming implementation and validation are strictly offline.
