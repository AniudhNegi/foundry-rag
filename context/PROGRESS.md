# Progress and release checklist

**T42 measurement receipt compatibility (local only).** The numeric reporting
validator now recognizes the owner-approved INR 7,500 five-input project cap
only with the exact combined approval fingerprint, explicit video-deferred
profile and full unsettled reserves. Historical caps remain unchanged and a
measurement receipt never authorizes deployment or staging sign-off. All 535
local tests ran, one skipped, zero failures. The final live load/cost/queue
measurements and T41/T43 acceptance remain open.

**BL-002 isolated restructuring branch (local only, 2026-12-24).**
47 implementation modules organized into eight domain packages; legacy
imports resolve to the same module objects and public commands and pinned
worker source paths are unchanged. 37 test modules use recursive discovery,
38 architecture/local/evidence documents are grouped and linked. Runtime,
GitHub and Functions archives preserve nested package paths and known assets;
the historical T12 synthetic archive stays under its existing command limit.
Local regression on the rebased branch: 539 tests, one skipped, zero failures.
The current-release staging main remains independent. No merge, Azure
provisioning or subscription/billing modification is authorized by this
branch; a future integration requires reviewed release artifacts and hosted
CI. See the [repository map](../README.md) and [context index](README.md).

**T41–T43 staging budget-gate preparation (local only).** The owner approved a
revised INR 7,500 project cap for the current five-input release only. The
per-run ceiling remains INR 2,000 and the revised cap requires at least INR 1,500
unsettled-use and INR 500 tax reserves. Historical six-input and INR 7,000
approvals retain their previous behavior. Focused eight launch-gate tests and
full local regression (534 tests, one skipped, zero failures) passed; no
staging deployment or billing/subscription mutation occurred. The held
synthetic setup was removed; actual fresh cost, exact owner release approval,
protected cleanup, scanned package approval, live acceptance and shared
teardown are still required.

**BL-004 local CD milestone.** The protected private publisher has an opt-in
CD mode that validates the owner-pinned authority, scanned candidate and
rollback receipts, and exact Relay frame before requesting an Azure identity.
See [the operator guide](CD_DRY_RUN.md). Protected receipt setup and a hosted
rehearsal remain open.

**T36 final local completeness pass.** Version 6 restores the full spoken
name and completes the mixed-source answer. The Codex review found 19 of 23
answers passed all four dimensions. Citation coverage remains 23 of 23 in
scope, with three abstentions and zero access blockers. All 517 local tests
passed. Four answers remain incomplete. Formal adjudication and hosted
validation remain pending. See [T36 evaluation](evidence/T36_ANSWER_EVALUATION.md).

**T36 local completeness follow-up.** Version 5 retains 23 of 23 citation
sets, three abstentions and zero access blockers in the five-modality scope.
The fingerprint-bound Codex review found 17 of 23 answers met all four
semantic dimensions, up from eight. All 516 local tests passed. Six answers
remain incomplete, with formal adjudication and hosted validation pending.
See the [T36 evaluation](evidence/T36_ANSWER_EVALUATION.md).

**Local semantic and operations follow-up (T36/T44–T46).** Candidate
`9fb5f487` passed 515 local tests. All 23 current-scope citation sets passed,
with three abstentions and zero access blockers. Codex reviewed the exact
fingerprints and found eight of 23 answers met all four semantic dimensions.
See [T36 evaluation](evidence/T36_ANSWER_EVALUATION.md). Formal semantic adjudication
remains open. The three production parameter samples compile offline, and the
operations and pilot records reflect the previous staging evidence and
remaining gates. T44 needs the signed release record and assigned owners.
T45 and T46 need live pilot and expansion evidence.

**Current local handoff (T36/T41, 2026-12-23).** The original T36 offline
benchmark now covers 24 of 26 answerable citation sets. The five-modality
release covers 23 of 23 after excluding all three video cases, with three of
three abstentions and zero access blockers. Hosted semantic review remains open.
For T41, the current-release private upload profile excludes MP4. Its browser
omits video from the file picker and blocks selected video, and its API returns
HTTP 415 with `error_code: unsupported_video` before reading the request body
or writing to Blob Storage. Historical six-modality checks still require the
explicit MP4 profile. All 506 local tests passed, including the Blob emulator
and terminal TLS test. Integrate the local guard with the five-modality staging
candidate and verify the resulting release before live acceptance.

**Local candidate follow-up (T36/T38, 2026-12-23).** The original benchmark
now returns authorized quotes for 26 of 26 answerable cases, with 22 complete
citation sets, both mixed-case sources, three of three required abstentions and
zero unauthorized context observed. Four citation-coordinate gaps remain.
The generated check passes. Responses are
suppressed if a submitted source loses access during generation. Citation
coverage and hosted semantic review remain below release evidence needs. See the
[acceptance closeout plan](ACCEPTANCE_CLOSEOUT_PLAN.md) for owner decisions,
alert delivery proof, validation sequencing and pilot gates. This work is
isolated from frozen main and the current staging run.

**Current handoff (T41–T43 combined staging preparation, 2026-12-23).** The PDF release scanner blocked `cd6a0a3`; patch `7f6138b` updated pypdf to 7.2.0, passed all 431 local tests and exact hosted CI plus all three clean release image scans. The current integrated candidate adds bounded eight-worker direct private querying with actual per-request trace receipts, a generated 30-fixture PDF/text load profile, an isolated recovery database with current-original-ACL checks and real synthetic PDF rebuild adapters, plus a proposed disposable private credential vault. All 462 local tests passed. No T41–T43 live acceptance, worker upgrade, deployed recovery index, or production sign-off is claimed. The combined candidate requires exact owner approval, CI and release scans, reviewed fixture and trusted-service exception scope, fresh cumulative cost check, independent cleanup and exact ARM what-if before paid staging. See [combined preparation](T41_COMBINED_STAGING_PREPARATION.md).

**Current handoff (T40 live acceptance and teardown passed, 2026-12-22).** At frozen source `4a858a5`, the signed-in private synthetic PDF upload reached Ready, answered 1.29, and opened the same-version physical page-2 citation. Actual traces covered embedding, retrieval, cross-encoder reranking and generation; scoped reader revocation denied both citation and answer, and conditional restoration preserved the active two-chunk manifest. All 357 local tests and exact-source CI/image checks passed. Independent cleanup verified absence at 14:56 UTC; an additional 15:20 UTC read-only check confirmed all 95 reviewed resources, both test resource groups, temporary Entra/role records and GitHub settings absent. See [bounded live evidence](evidence/T40_LIVE_ACCEPTANCE.md). No production deployment or subscription/billing changes; settled costs still lag. After evidence commit and exact-commit CI, next is T41 broader staging fault checks; another paid run requires separate approval.

**Current handoff (T40 bounded retry prerequisites, 2026-12-22).** The operator-only browser can upload the exact built-in synthetic PDF without a file chooser. An exclusive local receipt prevents duplicate attempts across concurrent requests and restarts; cutoff and ambiguous-response handling fail closed. The first-write gate now enforces the newly approved INR 1,000 tax-inclusive run estimate, a separate prior-tax reserve within the INR 5,000 project cap, and cleanup starting within two hours; the four-hour maximum remains. All 357 local tests passed, including Azurite, plus real Chrome checks against an explicitly mocked loopback backend. This is not live T40 sign-off. The preceding disposable run's independent cleanup is still being verified; do not launch another runtime until exact old inventory and temporary access are absent, fresh conservative costs fit both caps, exact-commit CI passes and the new independent teardown is armed. Remaining: signed-in private ingestion through Durable Functions to an active source version, answer 1.29 and same-version page-2 citation, access/trace evidence and teardown.

**Current handoff (T39 runnable images, 2026-12-19).** Built the API, worker and MiniLM reranker on a patched, pinned base. All three container smoke checks and 283 local tests passed; Grype reported no findings for the three candidates. See [runnable image evidence](evidence/T39_RUNNABLE_IMAGES.md). These images are not published. After exact CI, verify protected GitHub federation and private ACR digests; T40 remains gated.

Use this checklist to take the Azure RAG service from its local benchmark to production. Check a task when its behavior has been demonstrated in the named environment. For a release, record the commit, container image digests, index and model versions, evaluation run, rollout owner, and rollback target.
**Current handoff (T32 local audio acceptance, 2026-12-18).** Tested source-relative Speech offsets, versioned durable checkpoints and exact authorized WAV citation playback. The generated fixture answered Copper Lantern and retried without duplicate chunks; the actual local H017 clip matched original samples at 0–4.481 seconds. 242 local tests, no live Speech call or Azure deployment. See [T32 evidence](evidence/T32_AUDIO_INGESTION.md). Next development task after exact CI: T33 video.

**Current handoff (T39 offline release-artifact rehearsal, 2026-12-18).** Three non-runnable generated OCI fixtures are reproducible and the staging/production rehearsal shares an exact source-bound digest lock. Source-only infrastructure diff and four local Bicep entry points verified; 278 local tests. No identity, ACR, publication, CVE scan, or hosted promotion was verified or enabled. See [T39 evidence](evidence/T39_RELEASE_ARTIFACTS.md). After exact CI, T40 staging remains gated on separately approved scope, cost and live prerequisites.

**Current handoff (T38 local release dossier, 2026-12-18).** 15 generated holdouts span six modalities; 320 local requests against 3,584 chunks exercised the bounded stress control. No unauthorized hits observed; this is not a production result. Proposed quality/performance thresholds await owner agreement and staging evidence, and do not authorize spend or deployment. 273 local tests. See [T38 proposed gates](evidence/T38_RELEASE_GATES.md). Next after exact CI: T39 offline release-artifact preparation; live T40 remains gated.

**Current handoff (T37 local telemetry and alerting, 2026-12-18).** Redacted traces explain a throttled retry followed by a failed extraction and a 2.6-second synthetic query dominated by retrieval. Seven workbook panels and three candidate alert queries were prepared offline; the local receiver confirmed notifications and deduplication. 268 local tests. No Azure dashboard, collector, alert or billing changes. See [T37 evidence](evidence/T37_OPERATIONS.md). Next after exact CI: T38 release-threshold proposal.

**Current handoff (T36 local answer/access rubric, 2026-12-18).** 29 private cases ran; no unauthorized evidence reached the local control context. The control missed complete citation coverage on some cases, one abstention and one required source in the mixed case. These are open quality findings; no semantic or hosted sign-off. 264 local tests; no Azure calls. See [T36 evidence](evidence/T36_ANSWER_EVALUATION.md). Next after exact CI: T37 telemetry and alerts.

**Current handoff (T35 offline ranking comparison, 2026-12-18).** Local BM25, real MiniLM dense vectors, RRF and a real MiniLM cross-encoder ran at matching K=8 (pool 24). 26 answerable cases scored, three abstentions excluded. Checked cosine rerun reproduced aggregate metrics. 259 local tests, public code only, no Azure calls. See [T35 ranking evidence](evidence/T35_RANKING_EVALUATION.md). Next after exact CI: T36 answer quality and access scoring.

**Current handoff (T34 local state-aware benchmark, 2026-12-18).** All 29 private cases executed: one baseline before the local branch update, then 28 updated. Distinct traces captured authorized source versions and locators; restricted context was present for the supervisor and absent for the field caller. 255 local tests, no cloud deployment or corpus upload. Results are execution evidence, not a quality score. See [T34 evidence](evidence/T34_STATE_EVALUATION.md). Next after exact CI: T35 ranking metrics.

**Current handoff (T33 local video acceptance, 2026-12-18).** Visual scenes, frame OCR and narration keep independent source-timeline citations and recover from an interrupted worker. Two visual and one narration evidence checks matched labeled windows on the manifest-pinned local video. 250 local tests; no Azure deployment or media upload. See [T33 video evidence](evidence/T33_VIDEO_INGESTION.md). Next development task after exact CI: T34 state-aware evaluation.

**Current handoff (T31 local image acceptance, 2026-12-18).** The local Vision OCR run recognized P-08 before reranking and P-03 after reranking in the expected ranking-board regions. OCR and visual-description provenance, image dimensions and region citations remain separate through Search serialization and browser preview. 237 local tests, no live vision API, Azure deployment or fixture upload. See [T31 image evidence](evidence/T31_IMAGE_INGESTION.md). Next development task after exact CI: T32 audio.

**Current handoff (T30 local repository entitlement acceptance, 2026-12-18).** Repository grants bind a caller to the exact enrollment epoch in addition to collection policy. Synthetic acceptance verifies two callers get different results, an authorized preview opens at the exact code commit and lines, revocation during search/preview suppresses disclosure, and scoped disconnect and trusted installation signals fail closed. 232 local tests, no Azure deployment. See [T30 evidence](evidence/T30_REPOSITORY_ENTITLEMENTS.md). Next development task after exact CI: T31 image ingestion.

**Current handoff (T29 local Git synchronization acceptance, 2026-12-18).** The generated local Git remote proves exact limit 8 → 12, an unchanged file rename, a removed pilot file, and a late baseline delivery cannot roll back the searchable commit. Periodic head reconciliation handles missed pushes and a tested force-push; mismatched head/epoch prevents activation. 227 local tests, no new GitHub App or Azure deployment. See [T29 evidence and hosted gates](evidence/T29_GIT_INCREMENTAL.md). Next development task after exact CI: T30 GitHub access revocation.

**Current handoff (T28 local code citation acceptance, 2026-12-18).** Exact pinned Blob archives are verified and parsed without execution. Code evidence preserves repository path, commit, language/symbol and one-based lines, with a syntax fallback. Generated acceptance retrieves and previews retrieval.py lines 3–4 at the pinned commit, excludes detected secrets and binaries, and rejects unsafe archives. 223 local tests, no Azure deployment. See [T28 evidence](evidence/T28_CODE_CITATIONS.md). Next development task after exact CI: T29 incremental publication and reconciliation.

**Current handoff (T27 local engineering acceptance, 2026-12-18).** The protected GitHub Sources route queues the exact selected commit, the default-off snapshot worker stages an immutable versioned Blob, and Sources shows pinned SHA, current head and searchable SHA separately. 219 local tests passed, including real loopback HTTP and Functions binding metadata, with no T27 Azure deployment. See [T27 snapshot evidence and deployment gates](evidence/T27_GITHUB_SNAPSHOTS.md). Next development task after exact CI: T28 code parsing and line citations. Hosted identity, load and recovery remain separate.
**T26 bounded Azure acceptance passed.** Exact commit 22b922a and CI run 50317144652 passed. A real signed push reached Service Bus; redelivery returned 202 in 4.1 seconds with the same one sent job. Temporary operator access was closed. Runtime teardown is separately tracked. See [T26 live evidence](evidence/T26_LIVE_ACCEPTANCE.md).


**Resume handoff (T26 setup prepared; hourly runtime not started, 2026-12-18).** Preparation commit e1537b5 passed [CI](https://github.com/AniudhNegi/foundry-rag/actions/runs/50280364952). The credential-only vault fdr-github-9c5ce900 exists with RBAC, purge protection and a deny-by-default one-IP bootstrap rule. The scoped cleanup identity/federation exists with 44 read/delete actions and no Vault read/delete or data permissions. The final pending change adds only the queue-scoped receive grant required by T27; all 206 local tests and Bicep compilation passed. Review/push that change and verify exact CI, refresh cost/IP checks, regenerate the 51-resource preview/pin and arm the independent runner before any hourly provisioning. No App is registered, no credentials are stored, and T26 live acceptance remains pending.

**Current handoff (T26 live setup authorized; pre-provision gates, 2026-12-18).** The owner authorized required Azure resources and read-only GitHub App setup within the cumulative INR 5,000 project cap, with no subscription/billing-plan changes. Current management inventory is unchanged; GitHub settings confirmed no existing Apps. A successful Cost Management query returned INR 331.8383 month-to-date for rag_foundry_test after an initial 429. Cost reports can lag; reserve INR 2,000 for prior unsettled usage and limit this runtime run to INR 750. The Flex/private-endpoint template passed ARM validation; no hourly-billed runtime has been created. New T26 exact-inventory watchdog and local credential-to-Vault callback are under local verification. Pin the final resource inventory, verify exact-commit CI and arm authenticated independent cleanup before provisioning. Keep the credential-only Vault; delete hourly test runtime on the pinned deadline. T26 remains live-unverified; T27 has not started.

**Current handoff (T26 implementation/local acceptance passed; live setup blocked, 2026-12-18).** Added the default-off separate signed GitHub webhook, trusted installation/repository mappings, persistent delivery deduplication and an acknowledged Service Bus outbox. App JWTs and one-repository read-only tokens use version-pinned Key Vault credentials; no PAT/secret-value environment fallback. The owner selected `AniudhNegi/foundry-rag` (repository ID 1499772511, account ID 69972736, main). All 199 local tests passed, including localhost HTTP, actual Functions/Service Bus SDK boundaries, concurrent duplicates and restart/lost-ack recovery. See [T26 setup, contracts and evidence](../infra/t26-github/README.md). No App has been registered or installed and no live Vault credential has been stored/verified; T26 is not fully complete.

**Blocker / next action: finish the T26 live setup gate.** Read-only current-subscription ARM inventory found no Key Vault, Function App or Container App. The current GitHub CLI credential cannot list App installations (403); no permissions were broadened. Live setup requires an approved webhook host, Key Vault, App/installation and identity wiring, which cannot be provisioned under the current Azure guardrail. No Azure resource, secret, role, subscription or billing change was made. Commit/push the verified implementation and verify exact-commit CI; do not move to T27 as though live T26 acceptance passed. T25's exact commit `1858d2f` passed [CI](https://github.com/AniudhNegi/foundry-rag/actions/runs/50265248919).

**Current handoff (T25 engineering acceptance passed, 2026-12-18, local synthetic adapters).** Current-Blob reconciliation now fences publication by a persistent epoch, handles created/deleted events and scheduled inventory, preserves an authorized complete version during replacement, and denies obsolete jobs. Policy changes and missing/deleted inputs clear active evidence; explicit revocation is never reversed. Search manifest/content verification can reserve a retryable reset; scoped cleanup retires obsolete Search rows, previews, checkpoints and job states. The local suite passed 181 tests, and the real Functions/Azurite T24 acceptance still passed. See [T25 behavior and release gates](evidence/T25_RECONCILIATION.md). Candidate defaults off; serialization across controller/starter hosts, live IAM/networking and retention remain release gates. No Azure action or charges.

**Earlier T26 selection (superseded by current handoff).** Start only after the T25 exact pushed commit passes CI. T24 was completed at `1f83618`, with [exact-commit CI](https://github.com/AniudhNegi/foundry-rag/actions/runs/50262953278) passing all tests, local host acceptance and the unpublished image smoke. Keep private data and unrelated local planning files out of commits.

**Current handoff (T24 engineering acceptance passed, 2026-12-18, local synthetic runtime).** Terminal job outcomes now persist with redacted reasons; failed Event Grid deliveries reuse trusted registration or a hash-only quarantine. Sources exposes scoped failure history and a separate operator-only single-job replay. Conditional generations, deterministic dispatch and current version/access checks cover duplicates, stale jobs and lost acknowledgments. All 168 local tests passed. The real Functions Core Tools/Azurite acceptance observed terminal persistence, Retry-After, viewer denial, duplicate operator replay, one fixture publication and a shared retry/replay trace. See [T24 evidence and deployment gates](evidence/T24_FAILURE_REPLAY.md). Cosmos, providers and publication use synthetic fixtures; live identity/network/multi-host acceptance is still a release gate. No Azure deployment, charges or licensed Service Bus/SQL emulator run.

**Earlier T25 selection (superseded).** Begin only after T24's exact pushed commit passes CI. Use local synthetic fixtures and offline infrastructure validation. The owner chose to keep Chrome file access enabled. The temporary GHCR package remains outside Azure: package cleanup is not verified because the existing token lacks read:packages; do not broaden permissions or publish another image.

**Current handoff (T22 cleanup verified; T24 selected, 2026-12-18).** The independent watchdog 50217716024 succeeded. The stack and managed group were absent by 04:58:27 UTC, before the 05:02:46 UTC hard deadline. A fresh direct ARM check returned 404 for all 108 unique IDs across both T22 inventories, stacks and managed groups. The two temporary Entra applications and service principals are absent. The dedicated cleanup identity, its one assignment and custom role were removed, as were both GitHub teardown identity variables. Provider dependency conflicts required reviewed cleanup retries; direct deletion of the managed load balancer was denied, and Azure subsequently removed it. The Azure-managed deny assignment was preserved; subscription and billing settings were unchanged.

**Earlier T24 selection (superseded by the handoff above).** T23 engineering/emulator acceptance has passed as recorded below; production identity, networking and multi-host cutover remain release gates. Use local synthetic tests for T24; do not relaunch the separately licensed emulator/SQL acceptance without fresh approval. The owner explicitly chose to keep Chrome file access enabled; no browser handback is pending. The temporary GHCR package remains outside Azure: the current CLI token lacks even read:packages permission, so package cleanup is not verified and no broader token permissions were requested.

**Current handoff (T23 engineering acceptance passed, 2026-12-18).** On exact commit 2e51619, [Linux CI with Microsoft Service Bus emulator](https://github.com/AniudhNegi/foundry-rag/actions/runs/50253702247) delivered a generated 17-page PDF job and an explicit duplicate. Azure Functions Core Tools and Azurite recovered an interrupted worker, reused all three version-pinned ranges, waited at least four seconds after a mocked provider throttle, and activated the source once. The earlier 133-page actual workbook run passed crash recovery on the Mac only. Standard CI and 156 local tests passed. The default-off worker has not been deployed; hosted Azure managed identity, private networking, and multi-host cutover remain deployment gates. Next engineering task: T24 dead-letter reporting and authorized replay.

**Current handoff (T23 combined recovery test, 2026-12-18).** The opt-in synthetic acceptance harness killed an actual activity worker after three saved PDF ranges, waited for an injected four-second provider throttle on replay, then restored all 17 pages and published exactly once on loopback Core Tools plus Azurite. A separately gated Linux CI workflow will test Service Bus delivery and duplicate acknowledgment on the same harness only when the owner authorizes the emulator terms for that run. No Azure credentials, calls, or private data. Hosted Azure networking and identity still require their own validation.

**Current handoff (T23 Durable queue candidate and retry timing, 2026-12-18).** The [default-off worker candidate](../infra/t23-worker/README.md) registers an immutable PDF job before scheduling its durable instance, revalidates enrollment and source metadata on each attempt, and reuses the existing pinned Blob checkpoints. Offline tests covered duplicate deliveries, unknown scope rejection, and real HTTP error envelopes without logging bodies. A local Core Tools/Azurite run returned Ready after two attempts and measured 6.47 s between attempts for a four-second Retry-After. No Azure calls or deployment. T23 remains open: verify a single serialized Service Bus starter, durable state and managed identities on the production-shaped queue, including worker death and publication recovery. Do not start T24 as if those gates passed.

**Current handoff (T23 opt-in Blob checkpoint worker slice, 2026-12-18).** The existing immutable upload worker can reuse physical page ranges from create-only, version- and ETag-pinned artifacts in the private derived container. The namespace binds the tenant/source version, collection, policy, input ETag and pipeline. Local SDK wire tests verified the conditional headers; recovery after interrupted publication preserved the citation and did not extract again. The worker flag is off by default. No Azure calls. The local Durable probe and the Blob worker are still separate. T23 remains open pending production Durable dispatch, provider retry hints and publication coordination.

**Current handoff (T23 local checkpoint slice verified, 2026-12-18).** The opt-in [Durable Functions probe](../infra/t23-local/README.md) completed a 17-page synthetic run and extracted all 133 benchmark workbook pages under local Core Tools and Azurite. An injected worker-process exit and mocked provider throttle forced retries; completed earlier ranges ran once, the failed work resumed, and the timer honored the three-second hint. All 149 local tests passed. No Azure resources or data uploads. This verifies extraction and local recovery, not the production queue-to-publication path. Next T23 slice: immutable, authorized Blob-backed artifacts and integration with the existing ingest and publication stages, then T24.

**Current handoff (T22 synthetic live browser acceptance passed, 2026-12-18).** At relay commit a805973 (145 local tests and exact-commit CI green), a fresh Entra browser session uploaded the generated PDF to the private Azure API, followed queued ingestion to Ready, received the expected answer and opened its physical page-63 evidence. Revoking the exact synthetic reader grant denied the citation and cleared its preview; the grant was restored conditionally. An unrelated question visibly abstained. Eight redacted API request spans were captured. See [the acceptance record](evidence/T22_LIVE_ACCEPTANCE.md) for versions and limitations. This is synthetic operator acceptance; the private workbook, production browser route and hosted cross-encoder remain unverified.

**Earlier cleanup handoff (superseded).** Early deletion of the exact run-owned stack t22cfdee8 was requested after checking all 54 IDs against the pin. The completed verification and remaining non-Azure package limitation are recorded at the top. Settled cost remains unavailable due reporting delay.

**Current handoff (T22 live upload transport, 2026-12-18).** Run t22cfdee8 deployed all 54 exact pinned resources at dd5d885. Bootstrap created the synthetic Search index and two scoped grants. All data endpoints resolve privately, Entra sign-in passed, and an anonymous API request returned 401 with a redacted request span. The hosted terminal lost the initial large upload frames before they reached the API. A live anonymous PDF probe passed using small, paced input frames. The relay now uses those frames; the real PTY/verified-HTTPS regression also checks a 32 KiB upload through a bounded-input terminal. The authenticated upload and citation journey is still pending. Independent GitHub runner 50217716024 starts cleanup at 04:17:46 UTC / 09:47:46 IST, with hard deadline 05:02:46 UTC / 10:32:46 IST. Do not extend these times. The owner enabled Chrome's local-file permission for this test; ask them to restore it off afterward because its settings page is blocked from automation.

**Current handoff (T22 relay failure handling, 2026-12-18, macOS).** Connection creation failures now return a redacted 502. Transport close failures cannot replace a successful response or expose provider details. Two new regression tests passed with all 145 local tests and the syntax/format checks. T22 remains partially verified; these checks do not prove the Azure browser journey.

**Authorized next action.** The owner explicitly approved one synthetic-only Azure retry with a INR 1,000 cumulative T22 cap, 90-minute maximum, and independently hosted cleanup beginning at 45 minutes. The project cap remains INR 5,000. This overrides the provisioning restriction only for that bounded retry, without changing subscription or billing settings. Before creating resources, verify exact-commit CI, fresh costs, existing sign-in readiness and an independently armed exact inventory. Use the existing approved image and generated synthetic PDF. Verify upload, Ready, cited answer, page-63 preview and denial evidence, then verify resource absence. Hosted cross-encoder and private workbook acceptance remain separate and unverified.

**Current handoff (T22, 2026-12-18, prior Azure run closed).** Independent GitHub watchdog 50151122126 deleted the full disposable stack and verified all 54 pinned IDs absent at 2026-12-18T00:00:33Z, before the original 00:34 UTC hard deadline. A fresh Azure inventory found no run-tagged resources, and the provider-managed group ME_fdrt22-t22011312_rag_foundry_test_uksouth is gone. This proves cleanup operated while the Mac chat was inactive.

**T22 remains partially verified.** Infrastructure deployment and fresh localhost Entra sign-in succeeded. The initial bootstrap failed because ARM returned a Cosmos endpoint containing :443/, which the frozen runtime contract rejects. Commit 2be6df4 emits the canonical hostname and passed CI; its Azure application remains pending. Console startup framing was corrected in bdc6d9f. A real local terminal plus verified HTTPS test now checks response delivery and credential echo suppression. The exact approved image is still available. The protected Azure upload → Ready → answer → page-63 citation journey remains open.

**Next action.** The user resumed implementation after the previous window closed. Prepare a shorter retry with a 90-minute maximum and cleanup at 45 minutes. Preserve the original cumulative T22 test cap and project cap. Shorter timer records now validate and round-trip without increasing the original maxima. The watchdog recognizes lower-case deleting state. Verify exact-commit CI and a fresh independent arming artifact before provisioning. The latest full local suite has 143 passing tests. Keep using the approved image, synthetic PDF, same resource types, independent authenticated cleanup and exact inventory pinning. The cleanup identity and two temporary app registrations still exist, with no runtime resources from the closed run. Private operational files remain under /private/tmp/foundry-teardown-auth. Hosted cross-encoder and private workbook acceptance remain unverified.

**T22 request trace slice, verified locally.** The temporary API now emits a redacted W3C request span with stage, route digest, duration and outcome. The HTTP span names its route digest route_key to distinguish it from a published source version. HTTP bytes remain intact. Privacy and failure tests passed with the full 137-test suite. The runtime change is deployed; live trace capture follows the authenticated request test. It keeps the same reviewed resource IDs and original active-run deadlines.

**Earlier handoff (T22 operator console relay, 2026-12-18, offline).** The Mac has no VPN service and unattended administrator elevation is unavailable. An opt-in console relay now uses the operator's existing Azure CLI context to reach the API from the worker's private environment, with HTTPS verification and delegated API authorization. It waits for remote echo suppression before sending credentials. Local fixtures cover readiness, framing, bounded responses and run isolation. Actual console transport remains for live acceptance. The latest ARM preview resolves all 56 planned resource IDs. Next: verify CI, arm that exact inventory, deploy without the optional VPN, and run only the generated synthetic PDF flow under the approved timer and budget.

**Earlier handoff (T22 independent live teardown proof, 2026-12-18).** GitHub run 50149046391 authenticated with the dedicated cleanup identity, armed an empty reviewed scope, deleted its tagged empty stack and verified absence. The Mac independently confirmed the stack was gone. Repository federation uses GitHub's immutable subject. Fresh project month-to-date cost reported INR 22.34, subject to reporting delay. A fresh localhost Entra session signed in without manual input. No billable T22 runtime resources have been created. The ARM inventory preview identified one runtime-dependent queue role-assignment name; it now uses the deterministic worker identity resource ID. Next: verify CI, repeat inventory preview, arm the reviewed real inventory, then execute the synthetic browser test within the approved INR 750 / four-hour scope.

**Earlier handoff (T22 cleanup permission review, 2026-12-18).** The independent teardown runner was committed as f6e66b3 and passed both CI and its GitHub-hosted rehearsal. Provider validation identified child resource types that have no delete operation; the permission preflight now requires read on each pinned ID and delete on its pinned ancestor, with a regression test. The dedicated cleanup identity and read/delete role are configured under the owner's continuation instruction. All 129 local tests pass. Fresh cost evidence, live federation proof and the paid browser test remain pending.

**Earlier handoff (T22 independent teardown, 2026-12-18).** A GitHub-hosted watchdog implements pinned inventory validation, OIDC token renewal, effective permission checks, absolute cleanup timing, stack deletion, and per-resource absence verification. Local provider tests cover collisions, wrong ownership, partial deployment, failures and deadlines. The workflow rehearsal uses no Azure services. Live readiness requires an existing authorized federated identity, repository identity variables and an armed run using the actual reviewed inventory. The repository currently has no teardown identity variables. Azure runtime remains gated.

**Earlier handoff (T22 sign-in and deadline guards, offline).** The localhost browser uses Entra authorization-code PKCE and a synthetic-only HTTPS relay to the private API. The UTC deadline guard refuses missing wakes and mismatched cleanup ownership. Code and tests run locally; actual Entra consent/sign-in, a reachable VPN, and a verified independent Azure teardown wake remain before paid validation.

**Earlier handoff (T22 private browser VPN preflight, offline).** A separately gated, optional certificate-based VPN is prepared for the Mac; the Container Apps environment stays internal. Both gates stay off by default. No deployment. Pending VPN approval, private client connection, delegated sign-in, synthetic upload and verified teardown.

**Earlier handoff (T22 synthetic fixture bootstrap, offline).** A manual, bounded job creates the synthetic index and two exact-subject access records without overwriting conflicts. Mocked provider tests verify retry and scope denial; the template compiled offline. Next: private browser reachability, Entra test sign-in and teardown. No Azure deployment.

**Earlier handoff (T22 private runtime, offline).** A default-off Container Apps module pins the verified synthetic GHCR image and connects a private API and no-ingress worker to the test data and queue. Compile and local checks cover the image, network, and identity boundaries. Next: private browser reachability, Entra test sign-in, fixture bootstrap and teardown. No Azure deployment.

**Earlier handoff (T22 container image, offline).** CI builds the API and worker bundle as a non-root image and smoke-tests it with external networking disabled. Nothing publishes to a registry or deploys to Azure. Next: choose an approved image delivery path, wire the private Container Apps runtime, then verify Entra sign-in and teardown.

**Earlier handoff (T22 runtime packaging, offline).** A deterministic source bundle from an exact Git tree exposes the API and worker commands and loads the browser JavaScript from inside the package. Next: wire artifact delivery and runtime into the temporary deployment, then validate Entra sign-in and teardown. No Azure deployment.

**Earlier handoff (T22 private data + messaging preflight, offline).** The [default-off test template](../infra/t22-smoke/README.md) composes private versioned Blob, Basic Search, Cosmos and Event Grid/Service Bus for one synthetic run, with distinct, scoped API and worker identities. Compiled and validated locally; no Azure deployment. Next: package the API and worker, configure test sign-in and bootstrap, and verify teardown before starting the approved window.

**Earlier handoff (T22 live readiness, queued PDF worker).** The opt-in worker reads only the registered, immutable Blob version of a browser PDF, extracts it, and publishes the complete search manifest. The protected status endpoint derives Ready from a committed publication. Local tests cover exact ETag/version, duplicate delivery after commit, and scope denial. Next: preflight gated Azure infrastructure and real Entra sign-in with a synthetic fixture. Nothing has been provisioned.

**Earlier handoff (T22 live readiness, private PDF upload).** The loopback browser now sends PDFs to the protected API rather than requiring a direct route to private Blob Storage. Local tests cover bounded upload authorization, same-origin browser requests, and create-only Blob writes. Next: connect durable job references to bounded PDF processing and publish Ready only after the version is active. No Azure provisioning or workbook upload occurred.

**Earlier handoff (T22, local developer web checkpoint).** [Sources and Ask](local/LOCAL_DEVELOPMENT.md#t22-protected-developer-browser) exercise the protected upload, readiness, answer, and exact citation contracts through an opt-in loopback UI with a synthetic browser script fixture. Live Entra sign-in, real Blob CORS, queued ingestion and private workbook browser sign-off remain open. No Azure calls were made during this slice.

**Earlier handoff (T21, offline citation contract).** Protected answers carry server-derived locators and source versions alongside verified quotes. API tests cover page 63 and suppression of an answer and preview when the evidence leaves the publication manifest. Browser integration is next (T22); live workbook acceptance and free-form generation remain open.

**Earlier handoff (T20, offline API integration).** [The reranker boundary](local/LOCAL_RERANK.md) is wired into protected document queries when a scorer is supplied by the host. Tests use synthetic scores and verify published-only input, redacted timeout, and revocation before answering. An actual hosted scorer and live performance are unverified. Next: T21 grounded answer behavior, then the T22 browser flow.

**Earlier handoff (T19, local ranking checkpoint).** The [ranking report](local/LOCAL_RETRIEVAL.md#local-ranking-checkpoint) records BM25, dense, and fused IDs and first hit ranks through the Search adapter with synthetic transport. Exact identifier and paraphrase fixtures demonstrate complementary rankings; unauthorized and stale IDs never appear. No Azure calls. Live ranking quality and T20's hosted cross-encoder still need validation.

**Earlier handoff (T15, 2026-12-17, local acceptance passed).** The [upload API and ingestion worker](architecture/AZURE_MESSAGING.md#t15-upload-and-discovery) were exercised with HTTPS Azurite 3.38.0. A scoped delegated upload stored the expected bytes, the initial scan found a pre-existing file, and overlapping scans, four deliveries and restart after an interrupted Cosmos write yielded one job for each version. Unauthorized uploads were denied. Cosmos and Service Bus used local fixtures. The cloud deployment and live role assignments remain unverified. T16 through T18 already have implementation evidence; the next open task in sequence is T19 retrieval evaluation.

**Earlier T14/T22 handoff (2026-12-17, verified offline on macOS).** The [protected API host](architecture/ACCESS_POLICY.md#protected-api-host) now connects delegated Entra identity, Cosmos collection grants and source inventory, and the publication catalog to status, answer and citation routes. All 91 local tests passed. Signed synthetic integration tests exercised a page-63 answer and preview, denied unassigned readers, suppressed a preview on revocation during the read, and handled malformed inventory. Live Entra sign-in, real enrollment records and persistent Azure deployment remain unverified.

**Workbook milestone.** The T22 browser still needs to acquire a delegated token and call the protected API. Live acceptance requires an owner-approved environment with app registration, reader grants and the deployed services.

**Earlier T22 browser evidence.** The [local PDF upload demo](local/LOCAL_DEVELOPMENT.md#local-pdf-upload-and-citation) reached Ready in Mac Chrome and opened a cited extract from the same uploaded version. This used the local PDF flow. The successful paid synthetic T12 smoke and cleanup are recorded below.

**Scoped private T12 result (2026-12-17, UK South):** The one-off [synthetic smoke test](../infra/smoke/README.md) passed: a managed-identity worker read a versioned Blob, embedded and indexed the fixture, and published through Cosmos. The query path returned the page-63 quote and preview, a Search write from the reader returned HTTP 403, and one matching Application Insights trace was queried. Azure inventory confirmed the disposable stack, temporary resources and provider-managed resource group are gone. The full persistent dev deployment, queued ingestion, and authenticated browser flow remain open.

**Integrated PDF evidence slice (T18/T21, offline):** [Document flow](local/LOCAL_PUBLICATION.md) joins chunk ingestion, versioned previews, conditional publication, filtered retrieval and exact-quote citations. Synthetic adapter tests verify page 63 and deny unpublished and revoked evidence. This was the offline precursor to the scoped live smoke above.

**Durable publication acceptance slice (T18, offline):** [The Cosmos adapter](local/LOCAL_PUBLICATION.md) switches the active version, manifest and pinned previews in one conditional write. Synthetic tests exercise partial replay, concurrent revocation and stale workers. This was the offline precursor to the scoped live smoke above.

**Blob preview write acceptance slice (offline):** The worker writes bounded derived artifacts without overwriting, verifies integrity, and returns an exact versioned locator. The synthetic write/replay/read test keeps quotes bound to specific immutable previews. Next: integrate these locators with the transactional publication catalog. Live Blob storage remains unverified.

**Search publication adapter acceptance slice (T18, offline):** The worker stages deterministic chunk IDs with per-document acknowledgments and verifies the entire version against its manifest before calling the guarded activation store. Offline tests prove partial-batch replay, rejection of inconsistent rows and delayed visibility. Next: persist derived artifacts as versioned Blobs and integrate the real activation store. No live Search resources were used.

**Blob preview adapter acceptance slice (offline):** [Version-pinned preview reads](architecture/AZURE_MESSAGING.md) verify exact stored versions, ETags and ranges, and recheck citation authorization after fetching. Synthetic tests cover mismatched data and revoked access. Next: write and publish index records and create versioned derived preview artifacts; no storage resource is provisioned by this slice.

**Search query adapter acceptance slice (T19, offline):** [Azure AI Search adapter](architecture/AZURE_SEARCH.md) uses identical authorization and embedding-version filters for keyword and vector search. Synthetic tests cover vector prefiltering, stale and malformed hits, revocation and provider denials. Next: versioned Blob reads and index publication; live private Search infrastructure remains unprovisioned.

**Managed-identity runtime slice (2026-12-17):** The opt-in Azure command connects the public fixture to keyless model adapters without changing the default offline API. Synthetic transport tests verify all three calls and the page citation. The temporary Azure smoke job verified direct model access separately. Next: Search and versioned Blob adapters, then a private live dev deployment.

**Foundry connector acceptance slice (2026-12-17, macOS):** [Keyless model adapter](architecture/FOUNDRY_MODEL_ADAPTER.md) wires the provider interfaces into publication and evidence selection without shared keys. Synthetic tests verify embedding dimensions/order, endpoint restrictions, and rejection of invented quotes. Runtime wiring and real-data evaluation remain separate.

**Local API acceptance slice (2026-12-17, macOS):** The loopback API now runs the synthetic query pipeline and resolves the returned citation URL. Process-level tests validate answer, abstention, malformed requests and unknown citations. Next: integrate an authenticated Foundry adapter; no real documents are exposed by these local routes.

**Local text acceptance slice (T17, 2026-12-17, macOS):** [Exact-line probe](local/LOCAL_TEXT_PROBE.md) verified four private practice-note cases without publishing inputs or outputs. Synthetic tests cover blank lines, CRLF, duplicate matches, stable locators and revocation. Next: integrate retrieval and citations into an application entry point.

**Local structure acceptance slice (T16/T17, 2026-12-17, macOS):** [Structured PDF extraction](local/LOCAL_PDF_STRUCTURE.md) preserves heading context, aligned table rows, explicit figure captions and physical page locators. Scanned-page OCR was verified separately; the text-layer path validated all 133 workbook pages and preserved the table citation. Next: validate real text line citations and connect the extracted records to ingestion. Live Azure extraction and deployment remain pending.

**Local OCR acceptance slice (T16, 2026-12-17, macOS):** [Bounded PDF extraction](local/LOCAL_PDF_OCR.md) verifies local OCR and physical page citation on a separate generated image-only PDF. The embedded-text path preserves the real workbook citation. Next: normalized headings, tables and figure references across complete ranges. Azure ingestion remains pending.

**Local PDF acceptance slice (T16/T21, 2026-12-17, macOS):** [PDF probe](local/LOCAL_PDF_PROBE.md) verified the expected table value and physical page from the local benchmark PDF without preselecting a page. The probe uses a text-layer layout heuristic and shared citation gates, with synthetic CI tests. Next: scanned-page OCR and structured extraction coverage. Live Azure ingestion, model retrievers and the browser preview are still pending.

**T02 handoff (2026-12-17, Foundry checkout on macOS):** [Workload targets](WORKLOAD_TARGETS.md) inventories the development fixture and records 16 targets with units, proposed owners, and pending decisions across development, staging and production. Validated fixture sizes, WAV/MP4 durations, Git revision tags and evaluation row count; no production targets or capacity were assumed.

**T01 handoff (2026-12-17, Foundry checkout on macOS):** Verified Git exclusions for the workbook, video, answer key, code fixture, representative secrets and build artifacts; source, synthetic fixtures and configuration examples remain trackable. Reviewed all 10 candidate public paths; zero ignored files were tracked or staged. Re-ran 12 ignore and 9 trackability checks before the local commit. No push or private Azure storage upload was performed.

**T03 handoff (2026-12-17, Foundry checkout on macOS):** [Access policy](architecture/ACCESS_POLICY.md) defines seven action-level rules and revocation. Validated the paired fixture against its source ACL. Deployed checks and real Entra group mappings remain pending.

**T04 handoff (2026-12-17):** [Azure fit](architecture/AZURE_FIT.md) records management visibility, model quota, unresolved data-plane checks and next steps for Search, reranking and media. No Azure changes; local work can proceed independently.

**T05 handoff (2026-12-17, macOS):** [Local setup](local/LOCAL_DEVELOPMENT.md) starts API, worker and web processes without credentials or external packages. Verified real entry-point health responses, web landing page and unknown-route behavior from a clean staged export. No cloud calls.

**T06 handoff (2026-12-17):** [CI workflow](../.github/workflows/ci.yml) uses no Azure credentials, datasets or uploaded artifacts. Validated clean and deliberately failing checks in a staged export. Hosted clean run 49910326009 passed; the isolated synthetic negative run 49910371405 failed as expected.

**T07 handoff (2026-12-17):** [Source contracts](architecture/SOURCE_CONTRACTS.md) validate all six modalities, required policies, source/tenant isolation, deterministic replay, and revocation/deletion rules. Synthetic tests passed from a staged export.

**T08 handoff (2026-12-17):** [Compute and identity](architecture/AZURE_COMPUTE.md) defines offline Bicep templates and networking/identity gates. Compiled dev/staging/prod parameters and verified all leave deployment disabled. No Azure provisioning, billing choices, live DNS or provider deployment validation.

**T09 handoff (2026-12-17):** [Storage and messaging](architecture/AZURE_MESSAGING.md) defines input-only Event Grid routing, separate containers and queues, duplicate and dead-letter handling, scoped workload permissions and Cosmos operational records. Bicep and three disabled parameter profiles verified offline. No live network or data-plane validation.

**T10 handoff (2026-12-17):** [Azure Search and model draft](architecture/AZURE_SEARCH.md) defines hybrid-search fields, authorization filters, explicit dimensions and guarded model/extractor resources. Three parameter profiles compile; seven local tests passed. No endpoints or deployments were created. Live quota and model compatibility not validated.

**T11 handoff (2026-12-17):** [Telemetry](architecture/AZURE_TELEMETRY.md) ships synthetic trace/parent propagation and redaction checks, and a guarded workspace-backed monitoring template. No resources or cost alerts created.

**Independent local slice (T17, 2026-12-17):** [Document chunking](local/LOCAL_CHUNKING.md) preserves normalized PDF page/table evidence and streamed text line ranges. Synthetic replay, source-policy and oversized evidence tests passed. T17 end-to-end acceptance still depends on actual extraction and ingestion.

**Independent local slice (T18, 2026-12-17):** [Publication](local/LOCAL_PUBLICATION.md) verifies manifests, embeddings and per-document writes before a guarded version switch. Synthetic partial-failure replay, dimension check and revocation tests passed. Live adapters remain pending.

**Independent local slice (T19, 2026-12-17):** [Hybrid retrieval](local/LOCAL_RETRIEVAL.md) tests shared branch filters, deterministic fusion and rejection of stale, cross-tenant and revoked evidence with synthetic branches. Azure Search execution is still pending.

**Independent local slice (T20, 2026-12-17):** [Reranker boundary](local/LOCAL_RERANK.md) verifies authorized pair scoring, ordering and a redacted timeout. Hosted cross-encoder remains pending.

**Independent local slice (T21, 2026-12-17):** [Answer and citation guardrails](local/LOCAL_ANSWERING.md) test source isolation, exact quote validation, abstention and revocation on synthetic evidence. No real workbook, provider inference or authenticated preview endpoint verified.

**Local smoke test (2026-12-17):** `PYTHONPATH=src python3 -m foundry_rag.demo` exercises the synthetic chunk-to-preview path and returns 1.29 with page 63. Tests also cover unsupported queries and a revoked preview. This does not satisfy the live T22 browser/workbook milestone.

Record completed [task IDs](README.md) here with the environment, date and evidence. Check a phase item once its acceptance criteria have been demonstrated.

## Starting point

- [x] Connect the local Git repository to the public implementation repository `AniudhNegi/foundry-rag`.
- [x] Confirm Azure management access to `anirudhFoundryTest/rag_foundry_test-proj` in UK South.
- [x] Prepare private dataset v2.0 (`datasets/harbor-v1/README.md`, excluded from Git) with seven Blob inputs, two Git revisions, source hashes and permissions, and 29 private labeled cases (`datasets/harbor-v1/evaluation/questions.jsonl`, excluded from Git).

## 1. Establish scope and a safe development environment

- [ ] Record expected file sizes, page counts, media duration, repository size, daily ingest volume, query concurrency, permitted regions, retention, and budget.
- [ ] Agree on how users receive source access. Identify who can upload, connect GitHub repositories, change permissions, replay a job, and view evaluation samples.
- [ ] Define measurable targets for time to searchable, query latency, availability, recovery time, acceptable data loss, and quality by modality. Record who owns each target.
- [ ] Before the first public push, configure ignore rules for local data, answers, private fixtures, credentials, and build artifacts. Review the staged file list. Store the workbook and video in access-controlled storage.
- [ ] Set up the local application, worker and web entry points, pinned dependencies, example configuration, health checks and CI. Prove a clean checkout starts with documented commands.

**Exit check:** A second developer can start the service locally, and the public commit contains only intended files.

## 2. Build the Azure development foundation

- [ ] Inspect existing resources, model deployments, data-plane permissions, regional support and quota. Benchmark extraction, embedding, generation and cross-encoder candidates on representative samples.
- [ ] Define reproducible infrastructure as code with separate development, staging and production parameters. Include Azure Container Registry, Container Apps and Jobs, Durable Functions and its storage, and their managed identities.
- [ ] Define Blob containers for inputs, repository snapshots, derived artifacts and failed deliveries. Configure Event Grid filters, Service Bus queues and dead-letter handling, and Cosmos DB job and source-version records.
- [ ] Define Azure AI Search index schemas and Foundry model deployments. Record embedding dimensions, similarity settings, model versions and capacity. Provision the selected document, image, speech and video services.
- [ ] Configure Entra authentication, role assignments, Key Vault, TLS, network access and any required private DNS. Link Application Insights, Azure Monitor and Log Analytics. Set budget and quota alerts.
- [ ] Deploy the development environment. Verify that each workload identity can perform its required operations and that unauthorized operations fail.

**Exit check:** A development worker reads an authorized blob, obtains an embedding, writes a test record, and the query identity can retrieve it. The trace is visible in Application Insights.

## 3. Implement ingestion, chunking and recovery

- [ ] Support direct authorized Blob uploads, initial inventory, create/update/delete events, and scheduled reconciliation. Send source references through queues and isolate output containers from input triggers.
- [ ] Process large PDFs by page ranges, including OCR, tables and figures. Preserve original page numbers. Stream text and retain section and line boundaries.
- [ ] Process image OCR and descriptions, audio transcripts, and video scenes, keyframes and narration. Preserve pixel regions or timestamps and distinguish visual evidence from spoken evidence.
- [ ] Generate chunk metadata during extraction and chunking. Persist stable chunk/source IDs, version, hash, parent, modality, source locator, access policy, and extractor, chunker and embedding versions.
- [ ] Checkpoint by page range, file or media segment. Use bounded retries with jitter, service retry delays, timeouts and concurrency limits. Persist the failure reason and expose operator replay for exhausted work.
- [ ] Make duplicate events and partial index writes safe. Verify all required chunks before activating a version. Retire stale chunks, handle source deletion and permission revocation, and reconcile orphaned records.

**Exit check:** Interrupt the workbook mid-ingest, replay a duplicate event and verify one complete searchable version. Replace and delete a test blob, then confirm stale evidence disappears from retrieval and previews.

## 4. Implement GitHub codebase sync

- [ ] Register a read-only GitHub App. Restrict installation to selected repositories, protect its key and webhook secret, and verify webhook signatures before queueing events.
- [ ] Let an authorized user select a repository and branch. Fetch an exact commit using an installation token, persist the snapshot in Blob Storage, and expose both branch head and searchable commit.
- [ ] Parse source files by language and symbol, with a line-aware fallback. Apply exclusions and secret scanning. Preserve repository, commit SHA, path, symbol and line range in every code chunk.
- [ ] Process additions, modifications, renames, deletions, force-pushes and missed events. Deduplicate deliveries and prevent a late job from reactivating an older commit.
- [ ] Enforce repository access for each querying user. Handle disconnection, installation removal and access changes across search, cached answers and previews.

**Exit check:** Push the fixture’s baseline and updated commits to a dedicated test repository. Confirm the candidate limit changes from 8 to 12, the renamed file resolves at its new path, the deleted file disappears, and citations open the indexed commit.

## 5. Deliver the query API and web app

- [ ] Implement the Sources screen for uploads, GitHub connections, source permissions, processing progress, errors and authorized retries. Expose equivalent authenticated API operations.
- [ ] Implement Ask with optional collection or repository scope. Resolve permissions on the server and apply them to both retrieval branches. Reject stale versions and revoked sources before reranking.
- [ ] Run dense vector search and BM25 in Azure AI Search, fuse results with reciprocal rank fusion, and score query–chunk pairs with the Azure-hosted cross-encoder. Version the candidate counts and context budget.
- [ ] Select diverse evidence, generate a grounded answer and attach claim-level citations. Open PDFs at the page, code at commit and lines, and media at the evidence timestamp. Reauthorize each preview.
- [ ] Handle inadequate evidence, dependency timeouts, rate limits and unsupported inputs with explicit, testable outcomes. Treat instructions inside source content as untrusted.

**Exit check:** A user can upload a document, follow it to Ready, ask a question and open its citation. The restricted reviewer-note question yields different outcomes for the two fixture groups, with no restricted candidate in the unauthorized trace.

## 6. Instrument and evaluate

- [ ] Propagate trace IDs across event delivery, jobs, extraction, indexing, search, reranking and generation. Log stage, version, duration, attempts and outcome. Apply redaction, retention and telemetry access rules.
- [ ] Dashboard ingestion lag, GitHub sync lag, oldest queue item, retries, dead letters, service throttling, query latency by stage, token use and cost. Send a test alert and confirm the operator receives it.
- [ ] Run the baseline Git case before the second push and the remaining 28 cases afterward. Use the manifest’s permissions. Keep evaluation answers outside the search index.
- [ ] Compare BM25-only, dense-only, fused and reranked results at the same cutoff. Log Recall@K, MRR and NDCG where labels support them. Evaluate groundedness, relevance, citation support, completeness, abstention and authorization.
- [ ] Log dataset/rubric versions, thresholds, model/index versions, rankings, scores and trace IDs. Review failures by modality. Add representative held-out cases and larger stress files before choosing production thresholds.

**Exit check:** Produce a repeatable evaluation report with stage-by-stage comparisons, observed failures and release thresholds. Block release if unauthorized evidence reaches the model.

## 7. Deploy to staging and rehearse release

- [ ] Configure GitHub Actions with federated Azure identity, scoped environment permissions and protected production deployment. Build and scan images once, push to Azure Container Registry, and promote the same digests.
- [ ] Run CI for unit and integration coverage of authorization, citations, retries, sync ordering and index activation. Validate infrastructure changes and review the proposed resource and role changes.
- [ ] Deploy staging infrastructure, model endpoints, indexes, app revisions, workers and event subscriptions in dependency order. Verify identity, DNS, secrets, health probes and webhook delivery.
- [ ] Run end-to-end tests through the browser and API for every modality. Test concurrent queries during reindexing, interrupted media jobs, provider throttling, dead-letter replay and permission revocation.
- [ ] Load-test representative file sizes and query concurrency. Compare freshness, p95 latency, throughput, cost and answer quality against the agreed targets.
- [ ] Rehearse app rollback, index/version switching, queue draining and compatible worker upgrades. Restore job state and rebuild a test index from Blob snapshots. Record observed recovery time.

**Exit check:** The release candidate passes the agreed gates, and an operator demonstrates rollback and recovery with recorded timings.

## 8. Release and operate production

- [ ] Confirm production capacity, region, access assignments, secrets, retention, backup policies, budget alerts and on-call ownership. Record the previous working release and rollback triggers.
- [ ] Deploy the tested artifacts and infrastructure. Validate identity and connectivity, then ingest a small authorized collection and connect a pilot repository.
- [ ] Smoke-test a cited answer, a denied query, a blob update and a GitHub push. Check traces, source freshness, alerts and estimated cost before expanding traffic and backfilling existing sources.
- [ ] Monitor error rate, latency, backlog, citation quality and spend during rollout. Pause expansion or revert the application and index if release thresholds are breached.
- [ ] Publish runbooks covering failed ingestion, webhook reconciliation, quota exhaustion, access revocation, reindexing and recovery. Assign owners for dependency updates, credential rotation, restore drills and evaluation review.

**Release evidence:** Link the deployed commit and image digests, infrastructure deployment, index and model versions, evaluation report, monitoring dashboard, rollback record and on-call runbook.
