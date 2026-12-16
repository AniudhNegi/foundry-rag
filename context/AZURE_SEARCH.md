# Search and model configuration (T10, offline draft)

The Search schema uses a key, searchable text/title/identifiers for BM25, cosine HNSW vectors, and filterable tenant, access-policy, source version and modality fields. Locators are serialized separately from answer text. Repository paths and commit hashes are filterable. Both retrieval branches must apply server-derived authorization; recheck current publication and ACL before reranking. The Azure Search index definition is a data-plane object and is only generated offline here.

The embedding output dimension is an explicit input. Use the configured dimension of the chosen deployment and verify it against actual model output before creating an index. Do not mix dimensions or embedding versions in a single active index; build a replacement and publish after validation. Foundry deployment model, version, region/routing, SKU and capacity are inputs, not choices made in this work.

A cross-encoder stays separate from Search semantic ranking. The T08 template supports an internal Container App; images, sizing and endpoint remain unselected. The extraction template can describe Document Intelligence, but the Content Understanding versus Document Intelligence benchmark remains pending. Speech and video candidates remain unchanged.

No Search instance, index, model deployment, reranker or extractor was created. Until the owner explicitly approves Azure provisioning and deployment parameters, the regional quota/capacity, networking, authorized inference, dimension match with live output and deployment acceptance checks remain blocked. Standalone reproducible example: `PYTHONPATH=src python3 -m foundry_rag.search_schema chunks-local-v1 --dimensions 384` (synthetic dimensionality only).
