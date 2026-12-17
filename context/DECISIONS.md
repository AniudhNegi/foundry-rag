# Design decisions

These choices specify the intended system. Implementation and deployment status is recorded in [PROGRESS.md](PROGRESS.md).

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

## Open decisions

| Question | Inputs and resolution task |
|---|---|
| Which Blob containers, regions, retention rules, and source-access mappings apply? | Confirm with the source owners in T02–T04. UK South is the existing project region. |
| What sizes, traffic, freshness, availability, p95 latency, recovery objectives and budget must production support? | Capture units and owners in T02. Validate through T38 and T42. |
| Which extractor, model deployments, cross-encoder and hosting sizes should be used? | Inspect data-plane access, availability and quotas in T04. Use development measurements in T13. |
| What chunk overlap, retrieval depth, reranking cutoff, context budget and release thresholds are justified? | Compare retrieval variants and measure answer quality, latency and cost in T34–T38. |
