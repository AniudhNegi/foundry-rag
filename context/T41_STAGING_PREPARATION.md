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
