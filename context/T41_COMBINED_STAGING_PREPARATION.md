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
