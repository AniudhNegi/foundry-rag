# Azure fit assessment (T04)

Read-only Azure CLI inventory, 2026-12-17. The existing UK South Foundry resource is AIServices/S0 and has a project plus telemetry resources. No model deployments are configured. The successful ARM queries verify management visibility, not model invocation, storage, search or workload-identity permissions.

| Area | Observed | Resolution / gate |
|---|---|---|
| Answer generation | The resource lists GPT-4o-mini Global Standard; the corresponding UK South usage entry reports zero limit. The read-only usage query returned no positive quota entries matching GPT-4.1 mini or GPT-5 mini. | Keep generation configurable. Use synthetic local fixtures until an invocation endpoint is available; no quota request or deployment. |
| Embeddings | The resource lists text-embedding-3-small Global Standard. Its usage entry reports 0 used / 1,000 limit (API unit Count). | Do not interpret the meter as guaranteed deployable throughput. Validate the endpoint, dimension and data-plane identity only after routing and deployment are authorized. |
| Azure AI Search / Storage | UK South appears in the Search provider locations; no Search or Storage resource was listed in the inspected project resource group. | Keep Azure AI Search and Blob as target services. Verify the intended instances, isolated identity scopes and reads/writes in an authorized environment. |
| Cross-encoder | Container Apps lists UK South. No reranker deployment or tested endpoint in the inspected group. | Retain cross-encoder design. Measure CPU and latency on synthetic pairs locally first; verify hosting, networking and identity before rollout. |
| Media | Video Indexer account resource type lists UK South; this does not establish account, feature or workload capacity. No media endpoint was verified. | Preserve timestamped speech and visual evidence contracts. Confirm feature fit, residency and identity before calling real media services. |

Cost drivers to measure later: ingestion pages and media minutes, inference tokens, reranker compute, Search capacity, storage/egress and telemetry retention. No pricing, subscription, capacity, or billing decisions were made.

Do not route project data through Global Standard or another region on these findings alone. No routing policy is inferred. No Azure writes, deployments, paid calls, or quota requests. Continue local implementation independently of cloud gaps.
