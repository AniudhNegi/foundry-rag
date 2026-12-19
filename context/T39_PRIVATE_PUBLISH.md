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
