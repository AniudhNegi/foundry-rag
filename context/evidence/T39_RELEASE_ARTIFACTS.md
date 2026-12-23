# T39: Offline artifact and promotion rehearsal

The local runner uses the exact Git HEAD and a tracked-source inventory, not
the dirty worktree. It builds one deterministic, **non-runnable** OCI fixture for
each candidate role (API, worker and reranker). The verifier checks the OCI
manifest, configuration and layer digests and sizes, requires the exact
generated payload and source revision, and rejects extra content, tags, links,
foreign descriptors and unexpected image metadata. It reconstructs every
fixture independently and verifies the same digest. Staging and production in
this rehearsal use an identical commit-linked digest record. The rehearsal
cannot issue a deployment grant or accept a rebuilt image.

The optional GitHub fixture workflow is off by default and limited to main
with read-only contents permission, no OIDC permission, no login, no push, no
upload and no environment reference. The normal CI still builds and runs the
existing, unpushed, synthetic T22 runtime image and runs authorization,
citation, publication, sync, and retry checks. The OCI fixture scan is an
allowlist/integrity check, not a dependency CVE scan or a secured production
image scan. An optional local rehearsal record is create-only, permission
0600, and must stay outside the checkout.

## Future federation and promotion, not configured

Use distinct protected GitHub environments and Azure identities for publishing
artifacts, deploying staging, and deploying production. Verify the exact
GitHub subject that binds the organization/repository and environment before
creating a federated credential. If the repository uses immutable subject IDs,
bind the real observed subject with those IDs rather than assuming the legacy
text format. The future publisher should have repository-scoped
Container Registry Repository Writer where an ABAC-enabled ACR supports it;
the runtime pull identity should have only repository-scoped Reader. Do not
give a publisher control-plane or production deployment access. Deployers
must get only the permissions validated for their own environment.

Require reviewed main-only deployments, prevent self-review and privileged
approval bypass, and bind promotion to an authenticated successful staging
receipt for the same index, application commit and immutable manifest digests.
Build and vulnerability-scan actual runtime images once in a trusted pipeline;
record dependency versions, image digests and scanner provenance. Publish only
from an independently approved protected security context. Deploy by digest and
reuse those digests for production; do not rebuild or promote by mutable tags.
See [GitHub’s Azure OIDC guidance](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-azure)
and the [ACR role reference](https://learn.microsoft.com/en-us/azure/container-registry/container-registry-rbac-built-in-roles-overview).

No GitHub environment, branch protection, credential, federated identity,
registry, role assignment or Azure resource was created or changed. The fixture
format and offline controls are verified separately from actual Docker builds
on this Mac, runtime scanning, ACR publishing, or a hosted staging promotion.
T40 needs separately reviewed staging scope, expected costs, remaining project
headroom, and explicit approval, and cannot be started by this rehearsal.

## Observed offline acceptance

All three synthetic OCI roles rebuilt deterministically and used one identical
staging/production lock. Tests rejected mutated manifest bytes, a substituted
source SHA, tags, links, unrelated files, changed promotion digests and a
weakened production-approval draft. The Git source-only infrastructure review
checks a verified ancestor diff; it is not an Azure what-if. Four local Bicep
entry points compiled (compute, messaging, search, telemetry), and all 278
local tests passed. A local container engine was not running, so the Mac did
not build actual runtime images during this task.
