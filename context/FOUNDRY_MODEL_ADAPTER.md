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
