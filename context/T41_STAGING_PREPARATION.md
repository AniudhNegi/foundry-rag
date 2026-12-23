# T41 synthetic private staging preparation (local only)

No live test, deployment, resource registration, billing or subscription change
is authorized by this preparation. The T40 PDF-only profile remains the default.

## Verified local inputs and harness

Generate files in a new private local directory with
`scripts/t41_generate_fixtures.py` on macOS. The tested SDK was
`/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk`.
The fixture manifest from the local generation has SHA-256
`f765f73768012a2ed423e71b7e6054156a0e78d7a16948f8d18fa2df0595820c`.
It describes a PDF (887 bytes), UTF-8 text (61), spoken 16 kHz mono WAV (182084),
PNG (60662), and 15-second narrated MP4 (76749). Outputs vary by OS encoder;
review and pin the manifest for each actual generation. Only generator and
harness code are committed, not the media, credentials, workbook or local receipts.
Local OCR saw ORCHID 73 in the image and MAPLE 17, COBALT 29, AMBER 61 in
video frames at 2, 7, 12 seconds respectively. Speech and Video Indexer
recognition are not yet verified by Azure.

The T41 relay pins the five generated inputs by hash and size, restricts
origin, verifies caller sign-in, blocks duplicate or ambiguous upload retries,
and limits source and optional replay routes to the reviewed scope. The
manual Git fixture job accepts only one pre-reserved exact synthetic commit,
rejects a superseding head, and confirms the published commit. Use a
separately approved read-only GitHub App and synthetic-only selected repo;
no public webhook or standing reconciliation job is created for GitHub.

## Disabled infrastructure additions

The existing T40 runtime and Functions templates accept explicit matching
private modality profiles, and require separately verified private provider,
recovery and GitHub access before the respective paths can be enabled.
T41 access and event activation templates are default-off. The access
template is an additional disposable stage, with an extra queue private
endpoint for recovery, narrowly scoped data permissions, and a manual
Git fixture job using an immutable private digest. The event template
requires verified recovery delivery and worker readiness before attaching
the Event Grid dead-letter destination. It never changes the source
storage network firewall. No public API, worker, or registry ingress is added.

## Live launch blockers and acceptance

- Validate posted spend, unsettled spend and available headroom under the
  cumulative INR 5,000 limit. Obtain approval for one exact timed run.
- Prepare and independently review private Speech, Document Intelligence
  and Video Indexer resources, associated identity grants, private DNS, and
  Foundry vision capability. Verify actual hosted request/receipt contracts.
- Verify scoped temporary GitHub App, Entra user, private Key Vault secret
  reference, and source policy. Confirm actual Event Grid dead-letter
  delivery permissions and trusted-service networking with explicit approval;
  do not silently enable public storage or widen access.
- Extend and dry-run the exact independent teardown inventory and readiness
  gates for T41 additional stages and provider grants. The six-stage T40
  watcher alone cannot authorize this expanded deployment. No launch before
  all exact cleanup scopes are covered, including hosted retention and
  independent cleanup time.
- Run the actual six-modality browser and API flows, recording source
  version, authorized evidence, citation preview, observed trace IDs,
  interruption, provider throttling, duplicate delivery, mid-query reindex,
  revocation and dead-letter replay. A local injected fault is not proof of
  a real Azure fault. Record results honestly and independently verify
  complete cleanup before marking T41 complete.


## Expanded provider and cleanup candidate

Offline Bicep compilation covers separate S0 Speech and Document Intelligence
accounts with key authentication off and private access, and a private Video
Indexer account with its own Standard LRS storage and a scoped token-only
worker role. Microsoft's [private Speech configuration](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-private-link),
[private Video Indexer configuration](https://learn.microsoft.com/en-us/azure/azure-video-indexer/private-endpoint-how-to)
and [2025-04-01 Video Indexer update contract](https://learn.microsoft.com/en-us/rest/api/videoindexer/accounts/update?view=rest-videoindexer-2025-04-01)
inform the template. The Video Indexer storage and Event Grid dead-letter
source-storage exceptions are default-deny and require separate explicit approval;
no anonymously accessible container or shared key is configured. Do not call
this access fully private until inside-network and outside-network tests pass.

The T41 inventory adds 19 provider, four GitHub network and 10 access entries to the T40 inventory.
The T41 entry point enforces a minimum 90-minute cleanup reserve and exact
extra-stage membership before any watch action. A separate default-disabled
protected workflow requires the owner as reviewer and exact main SHA. The
stack metadata uses the existing T40 disposable prefix for compatibility.
Offline simulated deletion follows events, runtime, functions, access,
GitHub network, providers, publisher, function storage, foundation. Existing T40 default
stage set and behavior are unchanged. No workflow environment, OIDC identity,
or test has been activated.

This covers disposable Azure resource stacks, not arbitrary external grants
or the GitHub App, temporary Entra consent, or external Key Vault secret
lifecycle. Before any launch, preflight and independently verify that those
exact temporary access records can be removed; do not assume the Azure
stack watcher deletes external access. Provider availability, quota, actual
cost and hosted privacy readbacks are still unverified. The local readiness
gate rejects missing, mock, cross-run or stale observations, and requires the
exact nine recovery-enabled function names before event activation.

## First-write gate and acceptance receipt

A separate T41 launch gate checks an exact, fresh successful CI result,
owner-approved single-run allowance, actual posted INR plus unsettled
usage and tax reserves, owner-reviewed protected cleanup receipt, independently
armed temporary Entra/GitHub/Key Vault access cleanup, both trusted-service
exceptions, and exact per-stage what-if. No cloud action is performed by
the verifier. A local test of the verifier does not create or arm those
external resources.

The receipt validator requires the pinned five file hashes and exact GitHub
commit (synthetic fixture.py first line T41_CODE_MARKER = 417), all six
authorized browser/API answers, same-version previews and restricted reader
denials, exact extraction/index/publication/query/reranking/generation/preview
traces, and all staged fault results. Audio is checked via the actual WAV
preview rather than a nonexistent text preview. Actual Event Grid
dead-letter delivery is mandatory, not simulated success. Controlled
Azure fault injection is distinct from a naturally occurring provider error.
This validator checks supplied evidence structure; the operator must obtain
authentic readbacks. Neither it nor an offline unit test is live acceptance.

For the frozen combined runtime, keep the original span IDs and keys. Supply
`active_publication` from the authorized catalog read with `version`,
`version_key` and `evidence_ids`. The cited ID must be in that manifest.
Supply `query_trace_id` from the authenticated direct API response's
`X-Foundry-Query-Trace` header. Keep the publication and query span trees
with their original `root_stage`, `parent_span_id`, `span_id` and outcomes.
The query tree binds the tenant and source, while the publication tree binds
the immutable source version.

For each citation JSON GET, observe one request in isolation before opening any
audio media URL. Record a `preview_readback` with method, path, status, exact
replica log stream, request window (`start_utc_ms`, `end_utc_ms`), and matching
server access log time (`access_utc_ms`). Set `isolated_complete_slice` only
after verifying the complete stream slice contains exactly one preview span
and the matching successful access line. Include the original preview span
with that `stream` and collector timestamp as `observed_utc_ms`. The frozen
preview span has no version binding. The authenticated response and active
publication establish the version and the isolated log slice ties the span to
the exact request. Ambiguous or incomplete logs leave the check open.
Generation-boundary evidence is still required for restricted context.
If an approved Git snapshot execution exits with `PublicationNotVisible`,
first verify that the execution is terminal and no other worker can publish
that source concurrently. Strong-read the same browser-reserved job and its
staged snapshot, confirm the exact commit and enrollment epoch are still
current and authorized, and verify the exact desired/staged publication and
existing active pointer. Read the complete Search manifest for the staged
version and compare IDs, metadata, policy, model version and content with
the pinned snapshot. A matching active version requires only readback. An
unexpected row, a mismatch, a changed pointer or an unresolved partial view
requires investigation. Never force the Cosmos pointer or reserve a new job
to get past the guard.

If Search eventually shows the complete matching manifest and the approved
timing and scope allow, one rerun of the same logical job can reuse the
attached Blob snapshot and skip Search upserts for already verified rows.
The frozen runtime still checks GitHub head and enrollment and commits with
the normal publication fence. The offline code fix adds four bounded
read-only visibility checks after the initial verification for code sources.
It neither re-embeds nor resubmits rows during those checks. A persistent
visibility miss or changed publication fence still blocks activation.


## Exact synthetic seed and project vault connectivity

The existing project's Key Vault public access is disabled. T41 must not
enable that public path or read any existing secret as a setup shortcut.
The default-off GitHub network stage adds one temporary private endpoint,
one DNS zone, its virtual-network link and DNS-zone group. The owner must
separately approve the link, scoped temporary secret-reader grants for the
two test identities, and exact external connection/grant cleanup. The
temporary endpoint is removed before the base network. The independent T41 watcher also checks the remote vault connection list,
verifies exact secret-scoped temporary reader grants belong to this run
before removal, and confirms their absence. It never reads a secret and
does not delete arbitrary vault connections or grants. A separate temporary
GitHub App key/consent/secret lifecycle still needs documented cleanup;
the stack watcher does not claim that deletion.

The bootstrap remains PDF-only by default. The opt-in recovery profile
adds one operator grant for the same test subject. An exact separately
hash-pinned GitHub fixture record adds only the installation, selected
repository and reader entitlement in the disposable collection before
the authorized browser reserves the pinned snapshot job. The original
Foundry repository is rejected as a synthetic fixture target. No actual
GitHub fixture repository or App credential was created by these tests.


## Separate bounded checkpoint fixture

The base five-fixture manifest remains unchanged. To exercise three actual
PDF checkpoint ranges (1–8, 9–16, 17), the operator may pass
`--recovery-pdf <generated-file> --recovery-pin <reviewed-sha256>` to the
T41 staging console *only after approval of that exact extra fixture*.
The local operator validates the pin, 64 KiB bound, 17 pages and per-page
synthetic marker before exposing its optional browser selection. The default
console cannot serve or upload it; the enabled console accepts the exact bytes
once, with the same persistent attempt and source-scope guards. There is no
change to the runtime API or default manifest. This enables a future real
recovery exercise; actual checkpoint reuse, interruption, replay and telemetry
must still be observed in Azure. No file, deployment or cost is authorized by
this code change.
