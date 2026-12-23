# Design decisions

These choices specify the intended system. Implementation and deployment status is recorded in [PROGRESS.md](PROGRESS.md).

## BL-002 branch-only repository organization

- Group real implementations by responsibility while keeping stable Python
  import aliases, public CLI entry points and protected worker behavior-pin
  sources. Do not duplicate classes or module state.
- Preserve package-relative source paths in artifacts and recursively
  discover unit tests. Do not package private datasets or local credentials.
- Group existing context files without discarding historical acceptance
  evidence. The context index and repository map describe what is tracked.
- Keep this refactor isolated from the current release until a separate
  authorized integration decision and repeatable release verification.

| Adopted choice | Reason or consequence |
|---|---|
| Blob Storage for documents and media; GitHub App sync for code | Existing blobs and direct uploads share one ingestion path. GitHub commits provide reproducible code snapshots and citations. |
| Azure AI Search for text, vectors and chunk metadata; Cosmos DB for operational state | Retrieval can combine semantic matches and exact identifiers. Jobs and active source versions can be tracked independently. |
| Dense search and BM25, reciprocal rank fusion, then an explicit cross-encoder | Evaluation can measure what each retrieval and ranking stage contributes on the same questions. |
| Entra-authenticated web app and API with source-level permissions | Installation access lets a worker fetch code. Each caller must also be authorized to retrieve or preview that code. |
| Publish complete, versioned indexes or source generations | A failed replacement must preserve access to the last complete, still-authorized version. |
| Evaluate the workbook flow first, then sync and media | The page-63 answer exercises the full path with verifiable evidence. The Git fixture and time-based citations add distinct failure modes. |
| Local development and private benchmark storage; public implementation repository | The supplied workbook, media and evaluation records require explicit handling before a public commit. |
| Temporary operator console relay for the bounded synthetic T22 test | The Mac cannot configure VPN unattended. Existing Azure console access transports requests from the worker's private environment. HTTPS verification and delegated API checks remain active. This test route uses the approved image and creates no extra service. |
| Redacted API request spans during T22 acceptance | Record trace IDs, hashed route identity, duration and outcome so acceptance requests can be located in console logs. Persistent monitoring and distributed propagation remain later tasks. |
| Service Bus selects the disposable private-services subnet and trusted Event Grid service | Azure rejects Enabled/Deny with no network rules. Configure the subnet service endpoint and one explicit rule, while worker traffic uses Private Link. General public clients stay denied. |

## T24 failure recovery choices

| Choice | Reason and scope |
|---|---|
| Strong point reads and conditional Jobs replay outbox | Reserve one bounded generation per immutable job before dispatch; retries reuse a deterministic Durable instance. Retain the T23 serialized-starter deployment gate. |
| Separate server-owned operator grant | Upload/write scope alone must not authorize job replay; current reader access, policy, enrollment and Blob version remain required. |
| Replay preserves input identity | Correcting document bytes creates a new registered version/job. Correcting provider configuration can replay the failed immutable job with its original trace and checkpoints. |
| Native Cosmos SDK for failure queries | Handle ordered cross-partition continuation for the bounded outbox scan and partition-scoped source history. Point reads/writes retain existing Strong/CAS semantics. |

## T25 reconciliation choices

| Choice | Reason and scope |
|---|---|
| Current Blob properties plus publication epoch | Events may be duplicated, late or missing. A pre-read publication ETag and conditional desired-state observation fence stale workers and preserve immutable job identities. |
| Keep a complete version only while its policy remains valid | Same-policy replacements preserve availability; absence, removed enrollment and policy changes clear active evidence. Reconciliation never reverses an administrative revoke. |
| Persistent reset before Search repair | Damaged active manifests are withdrawn before deletion/reindexing. A failed cleanup resumes with the same epoch instead of publishing over unknown rows. |
| Retain active/desired version namespaces; delete obsolete versions | Scope cleanup to registered source versions and job checkpoints. Keep idempotency records and honor storage retention; no answer cache is introduced. Serialized controllers remain a deployment requirement. |

## T26 GitHub App integration choices

| Choice | Reason and scope |
|---|---|
| Owner-selected `AniudhNegi/foundry-rag`, main, stable numeric repository/account IDs | The owner chose this existing public repository instead of the plan's dedicated fixture repository. The App remains private, selected-repository only and read-only. No installation is yet verified. |
| Separate signed webhook service | GitHub uses raw-body HMAC-SHA256; the document API remains private. Server-owned enrollment chooses tenant/collection/policy, never webhook fields. |
| One persistent delivery record doubles as the outbox job | Persist before HTTP acknowledgment; repeated delivery IDs cannot create another job. Stable broker IDs and consumer deduplication handle ambiguous acknowledgments without claiming exactly-once transport. |
| Version-pinned Key Vault App PEM/webhook secrets, narrowed ephemeral tokens | No PAT or plaintext-secret environment fallback. Verify the read-only App/installation/account and one selected repository before issuing a fetch token. Live Vault/installation acceptance remains pending authorization. |

## Bounded live T26 continuation

| Choice | Reason and scope |
|---|---|
| Persistent credential-only Vault, disposable hourly runtime | Preserve installation credentials for T27 without leaving a Premium namespace or compute running indefinitely. The exact runtime stack is independently deleted; the vault cannot be deleted by its cleanup identity. |
| Four-hour maximum with cleanup by +2h45m; INR 750 runtime reserve | The owner authorized INR 5,000 cumulatively. INR 331.8383 was reported, with INR 2,000 conservatively reserved for delayed prior usage. Independent deletion, not budget reports or a sleeping Mac, limits the run. |
| Loopback manifest conversion writes credentials directly to Vault | The browser handles owner registration; the one-use callback exchanges the code and stores PEM/webhook values without printing or persisting plaintext credentials. |

## Open decisions

| Question | Inputs and resolution task |
|---|---|
| Which Blob containers, regions, retention rules, and source-access mappings apply? | Confirm with the source owners in T02–T04. UK South is the existing project region. |
| What sizes, traffic, freshness, availability, p95 latency, recovery objectives and budget must production support? | Capture units and owners in T02. Validate through T38 and T42. |
| Which extractor, model deployments, cross-encoder and hosting sizes should be used? | Inspect data-plane access, availability and quotas in T04. Use development measurements in T13. |
| What chunk overlap, retrieval depth, reranking cutoff, context budget and release thresholds are justified? | Compare retrieval variants and measure answer quality, latency and cost in T34–T38. |
