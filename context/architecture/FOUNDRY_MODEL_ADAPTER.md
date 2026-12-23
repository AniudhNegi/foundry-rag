# Foundry model adapter

The Python pipeline can use `FoundryModels.embed` with publication and
`FoundryModels.choose_quotes` with the extractive answer boundary. The
adapter is not enabled on the loopback demo routes.

Configure the `https://<resource>.openai.azure.com` endpoint, the embedding
and chat **deployment names**, and the expected embedding dimensions. Supply
a token callback that obtains a fresh Microsoft Entra token for
`https://ai.azure.com/.default` using the application's managed identity.
Do not put tokens, platform identity headers, or keys in configuration files.

The transport uses HTTPS, disables redirects, bounds timeout and response
size, and redacts request and response bodies from provider errors.
Embedding vectors are validated and restored to input order. The chat
adapter keeps evidence in the user payload rather than the system message;
the caller still checks verbatim quotes, source versions, and authorization.
Malformed or truncated chat output yields no quotes. Provider failures raise
a redacted error; the API layer should handle this separately from abstention.

Unit tests use synthetic transport responses. End-to-end workloads require
explicit identity setup and a permitted data-routing policy. Never direct a
private dataset at a cloud model just because the endpoint is reachable.

## Opt-in runtime smoke command

From an Azure Container Apps runtime with the dev identity attached, configure
`AZURE_CLIENT_ID`, `FOUNDRY_OPENAI_ENDPOINT`, `FOUNDRY_EMBEDDING_DEPLOYMENT`,
`FOUNDRY_ANSWER_DEPLOYMENT`, and optionally `FOUNDRY_EMBEDDING_DIMENSIONS`.
Container Apps provides `IDENTITY_ENDPOINT` and `IDENTITY_HEADER`; never
copy or log them.

Run `PYTHONPATH=src python3 -m foundry_rag.azure_demo --execute` to send a
synthetic corpus batch, a synthetic query embedding, and a synthetic chat
request. It accepts no private file, arbitrary question, or user content.
The dense branch uses the returned vectors in a local index; the keyword
ordering and reranker are fixtures. The citation still goes through the
same evidence and preview authorization checks. This does not exercise
Azure AI Search, Blob Storage, or an authenticated production API.
