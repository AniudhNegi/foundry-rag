# T19 permissions-first hybrid retrieval (offline slice)

The coordinator accepts server-derived authorized versions, sends one filter to both branches, then performs a fresh authorization check before merging results. Dense adapters must prefilter. Scope pairs the active version key with the authoritative policy ID; tenant and modality are checked again before fusion. An empty authorization scope never sends a query. Over-limit filters must fail closed or be split safely, not silently dropped.

Reciprocal rank fusion deduplicates candidates inside each approved branch and breaks ties deterministically. Recorded ranking IDs include authorized candidates only. Before generation and citation previews, reauthorize again against current policy. Provider adapters, actual BM25 and dense relevance, hosted reranking and production authorization checks are not claimed by the synthetic tests.
