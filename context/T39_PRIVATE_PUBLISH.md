# T39 private publishing: local verification checkpoint

This checkpoint does not create a GitHub environment, federated credential,
registry, or Azure workload. The release images remain the three scanned
Linux/amd64 archives built from f11862a. A disposable Mac-loopback OCI
registry returned all three unchanged image digests and all 35 referenced
manifests and blobs byte-for-byte. That registry was removed.

The separate GitHub no-op probe confirmed that a GitHub Actions bot can
dispatch a main-branch workflow for the owner to review. The named test
environment enforced no self-review, and the approval job completed. The
temporary workflow and environment were cleaned up. The public GitHub
endpoints return run, job and review information without credentials.
Deleted environments lose the environment ID/name in that review response;
do not use the old probe as a release authorization.

The offline review check deliberately does not publish. A future publisher
must load its expectations from an operator-reviewed one-shot release plan
that pins the workflow revision, one run ID, the destination and the exact
archive digests and source versions. It must fetch fresh run, first-attempt
jobs and approval records directly from GitHub's canonical TLS API and fail
closed on missing fields, bad status, wrong reviewer or bot, fork, rerun,
unapproved or deleted environment, mismatched workflow or expired window.
Require the live environment's main-only policy, required owner reviewer,
self-review denial and administrator-bypass denial to be independently
verified. Do not use a caller-provided receipt as evidence from GitHub.

## Proposed private transfer, not approved to provision

Use a time-limited point-to-site VPN from the Mac to a private Blob staging
container. Use a job inside the virtual network to verify and copy the exact
archives to a private Premium Azure Container Registry, then read back all
descriptors by digest. Give file transfer access to the one staging container,
the publisher write access to the three approved registry repositories,
and the staging runtime read-only pull permissions. Pin the publisher image
and command in the trusted deployment; don't give the GitHub workflow direct
Container Apps Jobs start permission, which allows execution overrides.
The GitHub review check is one layer, not a substitute for the required
federation and protected environments. Live identity wiring, one-shot
execution, publisher authentication, dependency versions, complete costs,
independent teardown, and T40 staging remain open.

## Local orchestration checkpoint

The local rehearsal adapter checks the review before opening release archives,
checks all three archive and image pins before the first transfer, and
rechecks review expiry at each transfer and before issuing a rehearsal
record. A mismatching readback stops the sequence without a record. Tests
use injected offline adapters, not Azure; a partial transfer is not a release
and the record cannot approve a deployment.

A disposable loopback-registry check on the Mac left the registry empty
without valid review evidence. With test-only review evidence, it accepted
only the three pre-scanned archives and verified all 35 manifest and blob
descriptors by byte count and digest on readback. The registry and its
helper image were removed. This did not exercise Microsoft Entra, Blob, or
ACR, and no image bytes left the Mac.

## Repeatable hosted build, instead of a Mac-only handoff

The read-only GitHub runtime check now builds and scans the images, then
freezes the exact scanned bytes and their receipt on the same runner. The job
does not retain them as public workflow artifacts. OCI root, archive, and
scanner identities are checked independently rather than assumed identical.
A failed scan or changed image prevents this handoff.

For a future live workflow, the candidate transfer path is an authenticated
Azure Relay Hybrid Connection. A scoped GitHub OIDC sender could stream to a
one-shot, no-public-ingress publisher that opens its connection outward from
inside the Azure VNet. Only that publisher would write to private ACR. Have
the publisher check the exact approved run, all archive and image digests and
size limits before allowing publication; then read back by digest.
The relay hostname is publicly reachable but requires Entra authorization;
the registry is private and there is no public artifact endpoint or public
image. This is a candidate, not an approved transport. Confirm UK South
availability, end-to-end sender/listener permissions, throughput and
max volume, and cost/teardown in a separately scoped synthetic run. Do not
replace the existing approved release digests silently with the output of a
new build. No Azure Relay resource, GitHub environment or federated access
was added for this checkpoint.

References: [Azure Relay Entra authorization](https://learn.microsoft.com/en-us/azure/azure-relay/authenticate-application)
and [Azure Relay protocol](https://learn.microsoft.com/en-us/azure/azure-relay/relay-hybrid-connections-protocol).
