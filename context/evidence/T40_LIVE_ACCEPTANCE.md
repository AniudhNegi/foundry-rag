# T40 bounded synthetic staging evidence

Status: live acceptance and exact teardown verification passed on 2026-12-22.
This is a single generated two-page PDF check, not production or multimodal release sign-off.

## Frozen source and deployment

- Source: `4a858a5a29e44c4505e5511a47dd19e2f54c1cf8`.
- [Standard CI](https://github.com/AniudhNegi/foundry-rag/actions/runs/51044177519) and [image checks](https://github.com/AniudhNegi/foundry-rag/actions/runs/51044177238) passed at that source.
- Final local validation: 357 tests passed without skips on macOS using Python 3.12 and pinned Azurite 3.38.0. Prepend the test virtual environment's `bin` to `PATH` so the terminal integration test's child `python3` uses the same interpreter; an initial run instead launched macOS Python 3.9 and failed its local TLS trust check. Syntax/format checks and diff checks passed; application TLS verification was not relaxed.
- [Protected publisher](https://github.com/AniudhNegi/foundry-rag/actions/runs/51061699732) passed after the owner's environment approval. The private receiver verified the exact transferred bytes and function ZIP; private SCM accepted that ZIP. A separate pull-only job verified all three published image digests, including their Linux/amd64 layers.
- The reviewed manifest contained 95 explicit resources. Actual stack inventories, role changes, private endpoints, DNS, TLS, private Container Apps ingress, and healthy pinned API/reranker revisions matched the reviewed scope.
- The Functions host was Running with exactly `t23_queue`, `t23_durable_pdf`, and `t23_publish_pdf` registered. The session queue and exact worker receive grant were verified before enabling the synthetic-only Blob-created subscription.
- No subscription, billing plan, quota, public API ingress, or production deployment changes.

## Observed user journey

1. Fresh Entra sign-in succeeded. The private API returned 401 without credentials and 404 for a signed-in request for a nonexistent source.
2. The browser uploaded the built-in 887-byte PDF once. The API returned 201 at 13:29:32 UTC. The exclusive local receipt prevented another upload attempt; no actual workbook or private dataset was uploaded.
3. The source progressed through the enabled Blob/Event Grid/Service Bus/Durable Functions ingestion path to Ready. Cosmos held an active version with no staged version. Search returned exactly two chunks; a separate read-only check verified their full expected source/version metadata, identifiers, locators, and text.
4. The signed-in browser asked, “What is the BM25 score of Document D?” and displayed “Document D has a BM25 score of 1.29.”
5. Open Page 2 displayed the expected physical page and text. The browser accepted the preview only after checking that its version matched the claim's version.
6. A scoped execution of the existing bootstrap job revoked only the synthetic reader grant with If-Match. Citation and answer requests then returned 404; the preview cleared and the denied query returned no claims.
7. A second scoped execution restored only that grant using the revocation ETag. The persistent job template stayed unchanged. The browser returned to Ready, and an independent read verified the same active source version and exact two-chunk manifest.

The PDF hash was `c82ea3f2a31cfb29b0b7e944e3ae70d4407bf243ccc1678090ed5913ccabde87`.

## Trace and evaluation record

The successful backend query had one linked trace spanning embedding, retrieval, reranking, generation, and query completion. Its measured query span was 5,859 ms; embedding was 1,120 ms, retrieval 2,500 ms, reranking 527 ms, and generation 2,007 ms. Parent and child durations overlap and must not be added as independent totals. Usage events reported 10 embedding input tokens and 222 generation input / 62 output tokens.

The deployment used the real configured Azure model endpoints and private MiniLM cross-encoder service. The answer, same-version citation, unauthorized access, revocation, and restoration checks passed for this one synthetic case. No aggregate accuracy, faithfulness, latency percentile, load, recovery, or six-modality quality threshold is established by this run. T36's open quality findings and T41's broader fault scenarios remain separate release gates.

## Cost and teardown

- Approved limits: INR 1,000 for this one retry, INR 5,000 cumulatively, at most four hours, independent cleanup starting by two hours. The provisional tax-inclusive run estimate was INR 950; this is an estimate, not a settled invoice.
- First write: 12:17 UTC. Fixed independent cleanup: 14:17 UTC. Hard expiry: 16:17 UTC. Deadlines and the pinned manifest were not extended or rewritten.
- [Independent cleanup](https://github.com/AniudhNegi/foundry-rag/actions/runs/51052127287) was owner-approved and authenticated before provisioning; the watcher remained active during the test and earlier manual cleanup.
- A fresh 13:36:33 UTC Cost Management response, prior unsettled usage and tax reserves, and the full retry allowance were included in a conservative total below the approved cumulative cap. Azure usage reports lag; the final settled retry charge remains unverified.
- All preceding run resources and temporary access had already been independently checked absent before this retry started.
- The localhost relay stopped after the final restored-access check. Early cleanup started at 13:36 UTC, with the exact two Foundry inference grants removed before dependent runtime identities. The independently protected cleanup workflow reported `verified-absent` at 14:56:47 UTC and succeeded at the frozen source.
- The subsequent access-closure gate verified all six stage stacks, both inference grants and dependent workflows absent. The two remaining temporary managed identities, two Entra app registrations and their service principals, three scoped role assignments and matching custom roles, temporary GitHub environment/variable settings, and the empty proof group were removed. An independent read-only check at 15:20:03 UTC confirmed all 95 reviewed ARM entries, both temporary resource groups, all ten Entra/role records and temporary GitHub settings absent. No persistent project resources were changed.

## Next gate

With verified teardown and exact-commit CI for the live source, T40 technical acceptance is passed. After publication and CI of this evidence, T41 covers six-modality staging and interruption, throttling, duplicate delivery, concurrent reindexing, permissions, and dead-letter replay scenarios. This T40 allowance does not authorize another paid run.
