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
routes are mountable but not deployed. The hosting process must supply the
authoritative policy and status/binding functions.

[Microsoft guidance on token claims](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation)
