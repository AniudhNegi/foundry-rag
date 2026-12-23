# T39 runnable image candidates (no publish or deployment)

The release Dockerfile builds three linux/amd64 targets: protected API,
Blob/Service Bus worker, and an internal cross-encoder. The public
[MiniLM model revision](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/tree/eeed17e3bfc6fa06a790f2d12a9501fec587fccf)
is Apache-2.0. The build checks both public artifacts by SHA-256 before Docker,
and the reranker verifies them again before becoming ready. The weights are
not in the Git tree. No private documents, credentials, prompts or evaluation
outputs belong in build inputs. The Docker context is assembled from the
selected tracked revision and only the two checked model files.

For local verification, run `bash scripts/build_t39_runtime.sh HEAD`.
The tests run without network access in each container using synthetic
requests. The worker check proves the executable command, not Azure delivery.
The reranker must score a known relevant pair above an unrelated one and
reject unauthenticated calls. Use `bash scripts/scan_t39_runtime.sh /path/to/grype`
with the checksum-verified scanner. Every image must have a successful fresh
scan with no High or Critical findings before promotion. Scan output is tied
to the local image identity; that identity is not a registry digest.

The API only enables remote scoring when an operator supplies the HTTPS
origin and a scoped service token. The service accepts only that token,
bounded batches and the baked model revision. Application authorization
and active publication checks continue to bracket scoring. In staging the
reranker requires internal-only ingress, verified TLS and a Key Vault-backed
secret available only to the API and scorer identities. Do not expose it
publicly or configure a plaintext client. The local readiness/scoring tests
do not prove these hosted controls.

The read-only GitHub workflow builds, smokes and scans the runnable candidates.
It cannot publish an image, obtain Azure federation, create environments or
deploy. T39 still requires exact hosted artifact evidence, protected GitHub
environments, scoped publish/deploy/pull identities, immutable private ACR
digests, and promotion of those same tested digests. A successful build
alone never authorizes T40. No release exception is implied by these files.

## Earlier Wolfi comparison

The three Wolfi Python 3.12 linux/amd64 images built and passed the
network-disabled container checks. The full local suite passed 283 tests.
Grype 0.124.0 found zero Critical and three High matches in each image,
all against the shared glibc-2.44 package at 2.44-r37. The selected package
index did not offer a newer revision at verification time. The security
check failed as intended; the build is a local candidate, not an approved
release. No commit, GitHub release run, image publishing or Azure deployment
was performed for this checkpoint. Rebuild and rerun functional checks and
the scanner after finding a verified patched or unaffected base.

## Patched local checkpoint

The release runtime now uses a pinned Microsoft Azure Linux 3.0 base
with refreshed signed packages and patched Expat and PCRE2 package
revisions. The patched base and each of the three linux/amd64 application
images were scanned locally with Grype 0.124.0; no vulnerabilities were
reported in those scans. All three network-disabled container checks and
283 local tests passed. The prior Wolfi library blocker no longer applies
to these candidates. No image has been published; exact-commit GitHub
checks, hosted federation, private ACR digests and deployment remain
separate release gates.
