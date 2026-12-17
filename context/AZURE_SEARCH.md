# Search and model configuration (T10, offline draft)

The Search schema uses a key, searchable text/title/identifiers for BM25, cosine HNSW vectors, and filterable tenant, access-policy, source version and modality fields. Locators are serialized separately from answer text. Repository paths and commit hashes are filterable. Both retrieval branches must apply server-derived authorization; recheck current publication and ACL before reranking. The Azure Search index definition is a data-plane object and is only generated offline here.

The embedding output dimension is an explicit input. Use the configured dimension of the chosen deployment and verify it against actual model output before creating an index. Do not mix dimensions or embedding versions in a single active index; build a replacement and publish after validation. Foundry deployment model, version, region/routing, SKU and capacity are inputs, not choices made in this work.

A cross-encoder stays separate from Search semantic ranking. The T08 template supports an internal Container App; images, sizing and endpoint remain unselected. The extraction template can describe Document Intelligence, but the Content Understanding versus Document Intelligence benchmark remains pending. Speech and video candidates remain unchanged.

No Search instance, index, model deployment, reranker or extractor was created. Until the owner explicitly approves Azure provisioning and deployment parameters, the regional quota/capacity, networking, authorized inference, dimension match with live output and deployment acceptance checks remain blocked. Standalone reproducible example: `PYTHONPATH=src python3 -m foundry_rag.search_schema chunks-local-v1 --dimensions 384` (synthetic dimensionality only).

## Keyless query adapter

`foundry_rag.azure_search.AzureSearch` sends separate keyword and dense
requests using the stable Azure AI Search REST API. Both requests are
restricted by the same server-supplied tenant, source version, access
policy and embedding version filters; the vector branch sets `preFilter`.
The adapter reconstructs citations from authorized source metadata,
validates chunk IDs and content hashes, and rechecks live authorization
before reciprocal rank fusion. It never retries a query without its filter.

Supply an Entra token for `https://search.azure.com/.default` to the query
identity (read-only Search data access), and an embedding provider matching
the active index version and dimensions. Synthetic tests exercise request
and result contracts. Index writes, Blob-backed previews, provisioning and
a live positive/negative permission test remain separate.
