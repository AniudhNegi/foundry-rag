# Azure compute and identity plan (T08)

The Bicep entry point is resource-group scoped. The dev, staging and prod parameter files are offline examples with deployment disabled. They deliberately contain no approved region, billing tiers, capacities, images, subscription selection or live subnet IDs. Never flip the deployment gate without the project owner's authorization. No deployment command is required for compilation.

| Component | Identity and boundary |
|---|---|
| Web, API, reranker, webhook | Separate user-assigned identities. The template grants AcrPull scoped to the registry. Each internal, TLS-only app has its own identity; T09/T10 supply explicitly scoped data-plane roles. No public reranker ingress. |
| Processing job | Separate identity and registry pull only at this step. Later grant bounded Blob access for the input and derived containers. Orchestrator starts a job using a job-scoped role; not Contributor at resource-group scope. |
| Durable Functions | Separate identity. Blob, queue and table data roles on its dedicated runtime storage, separate from the RAG corpus. Package deployment uses a private container and identity. Keep production task hub names distinct; application host configuration must consume the environment setting. |
| Key Vault | Private and RBAC-enabled. Templates do not define or read secret values. Later add only necessary per-workload secret authorization and secret references. |
| Storage, registry, DNS | Public access disabled. Approved network infrastructure must supply private endpoints and linked DNS for ACR and its data endpoints, Key Vault, and storage blob, queue and table. ACA and Functions require distinct correctly delegated subnets. Validate network reachability, role propagation and registry login before release. |
| User and webhook ingress | Internal app ingress only at this layer. An approved TLS gateway or relay is a later deployment prerequisite for public web or GitHub delivery. Validate Entra access and GitHub signature verification at the application boundary. |

One per-environment module accepts API, web, reranker and webhook image/port profiles and bounded processing-job configuration from the release plan. Use immutable image digests. Initial registry and private endpoint/DNS setup must precede workloads that pull private images; stage that bootstrap explicitly rather than weakening the network or embedding credentials. Compile-only validation does not prove provider availability, private DNS, data-plane access, or an authorized deployment.
