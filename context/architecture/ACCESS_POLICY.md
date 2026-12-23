# Source access policy (T03)

Validate Entra issuer, audience, expiry and tenant. Resolve roles and group memberships on the server. Deny missing, unknown or stale memberships, roles and source policies. Role names below are logical. Live Entra group IDs and environment-specific assignments remain pending.

| Action | Principal | Scope | Enforcement point |
|---|---|---|---|
| Upload | Source uploader | Assigned tenant and collection | API authorizes before issuing object-scoped upload access; ingestion checks registered policy |
| Register source or edit ACL | Source administrator | Assigned tenant and collection | Source API gates writes, validates ACL and audits changes |
| Connect GitHub | Repository administrator | Authorized installation, repository and branch | Connection API authorizes the caller and installation; worker access does not grant reader access |
| Query | Reader | Authorized active versions in selected collection | Apply source filters to BM25 and dense search; recheck ACL and active version before reranking and model context |
| Preview citation | Reader | Exact permitted source, version and locator | Preview API reauthorizes each open; do not issue public links for restricted sources |
| Replay failed job | Operator | Authorized failed job and source in own tenant | Operations API checks role and job scope; worker checks active policy before indexing |
| View evaluation samples | Evaluation reviewer | Approved runs and authorized underlying sources | Evaluation API filters evidence and exports; diagnostics contain IDs, not restricted content |

## Revocation

Deny access on the authoritative policy change, invalidate scoped caches, and recheck the policy before returning an answer or preview. Do not wait for search deletion. Retire indexed chunks and staged artifacts per retention policy, and reconcile missed events. Deny replay against a revoked source. Unknown source, policy version, entitlement or tenant fails closed.

## Acceptance

The same sealed-card query must answer with restricted evidence for the supervisor and exclude that evidence from retrieval, model context and preview for the field user. Validate the paired fixture against its source ACL without publishing the question or answer. Runtime acceptance also covers unknown membership, cross-tenant lookups, revoked preview, and stale indexes. The fixture check does not verify a deployed access-control system.

## Offline API authentication slice

`foundry_rag.entra_api.status_app` is a mountable read-only WSGI entry point.
It validates single-tenant Entra v2 delegated access tokens (signature, issuer,
API audience, expiration, not-before, approved client, and required scope).
The entitlement callback must resolve the authenticated subject against a
server-owned, fresh policy. Client headers and token group claims do not grant
access. Unknown and unauthorized sources look the same, and authorization is
checked again after loading status. Synthetic RSA-signed fixtures cover the
boundary; production identity registration and live collection enrollment have
not been done. No Azure service is needed for these tests.

The offline `foundry_rag.entra_api.document_app` also serves
`POST /v1/collections/{collection}/sources/{source}/answer` with JSON
`{"question":"..."}` and `GET .../citations/{evidence_id}`. It requires a
server-owned tenant/collection/source binding and a current version ACL.
Answers expose exact verified quotes and relative citation URLs, not storage
URLs or arbitrary generated text. Citation opens reauthorize and return
the exact version and locator plus the derived text as JSON. The protected
routes are wired by the query host described below.

[Microsoft guidance on token claims](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation)

## Protected API host

`foundry_rag.protected_api.from_settings(os.environ)` constructs the WSGI
application for a query workload. For a loopback check, run
`PYTHONPATH=src python -m foundry_rag.protected_api` with the Entra requirements
installed. The module accepts the following server settings.

| Settings | Purpose |
|---|---|
| `ENTRA_TENANT_ID`, `ENTRA_API_CLIENT_ID`, `ENTRA_ALLOWED_CLIENT_IDS` | Tenant, API audience, and comma-separated delegated client application IDs. The access token requires the `Sources.Read` scope. |
| `AZURE_CLIENT_ID`, `IDENTITY_ENDPOINT`, `IDENTITY_HEADER` | Query identity and the Container Apps platform identity endpoint. Keep the platform header private. |
| `FOUNDRY_COSMOS_ENDPOINT`, `FOUNDRY_BLOB_ENDPOINT` | Account endpoints for the operational catalog and version-pinned previews in the derived container. |
| `FOUNDRY_SEARCH_ENDPOINT`, `FOUNDRY_SEARCH_INDEX`, `FOUNDRY_EMBEDDING_VERSION` | Search endpoint, index and indexed embedding version. |
| `FOUNDRY_OPENAI_ENDPOINT`, `FOUNDRY_EMBEDDING_DEPLOYMENT`, `FOUNDRY_ANSWER_DEPLOYMENT`, `FOUNDRY_EMBEDDING_DIMENSIONS` | Model deployments and index dimensions. Dimensions default to 1536. |

The API makes strongly consistent point reads in `foundry-operations/sources`.
In both record types, set `id` and `sourceKey` to the same digest using
`foundry_rag.contracts.digest` and the arguments below.

| Record | Digest arguments, in order | Fields owned by the control plane |
|---|---|---|
| Effective reader grant | `"reader", tenant, collection, subject` | `tenant`, `collection`, `subject` (Entra object ID), `policies` (list of explicit permitted source policy IDs) |
| Registered source | `"source", tenant, source` | `tenant`, `collection`, `source`, `policy`, `status` (current ingestion job state or revoked) |

The source ID belongs to one collection per tenant. A published version
must carry the current source policy ID. Removing a grant or recording a
revoked source denies access on the next authorization check. The query host
only reads these records. A trusted enrollment process must maintain grants
and propagate membership removals. T15 ingestion must maintain source records.
The offline tests use synthetic records and provider responses. Live identity
enrollment and the authenticated browser upload remain open.
