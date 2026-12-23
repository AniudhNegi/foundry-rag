# T22 synthetic Azure browser acceptance

On 2026-12-18, the scoped synthetic browser checks finished before 04:14:45 UTC,
ahead of the fixed 04:17:46 UTC cleanup boundary. Teardown verification passed.

## Demonstrated behavior

- A fresh Entra session uploaded the generated 133-page PDF through the protected API.
- Blob/Event Grid/Service Bus ingestion reached Ready through the publication catalog.
- The browser question returned the synthetic BM25 quote for Document D, score 1.29.
- Opening its citation displayed the exact quote at physical page 63.
- Temporarily removing the exact synthetic reader grant blocked that citation and
  cleared its preview. A conditional write restored the grant afterward.
- An unrelated question displayed the insufficient-evidence state without claims.
- API console capture contained eight redacted request spans: one successful upload,
  four successful retrieval requests, two denied reads and one anonymous denied upload.

## Versions and cleanup

The deployed template and protected runtime source were `dd5d885`. The localhost
relay used `a805973`, whose [exact-commit CI passed](https://github.com/AniudhNegi/foundry-rag/actions/runs/50222602656).
Its real terminal/verified-HTTPS test also checks a 32 KiB upload through a terminal
with bounded input frames. All 145 local tests passed. The previously approved
container image digest was reused; no second image was published.

All 54 managed resource IDs matched the independently pinned inventory. Early
deletion of that exact stack was requested after the browser checks. The
[independent watchdog](https://github.com/AniudhNegi/foundry-rag/actions/runs/50217716024)
succeeded after deletion. The stack and managed group were absent by 04:58:27 UTC,
before the 05:02:46 UTC hard deadline. A fresh direct check returned 404 for all
108 unique IDs spanning both run inventories, stacks and managed groups. The
temporary Entra applications, cleanup identity, its dedicated role and assignment,
and GitHub identity variables were removed. Dependency conflicts required reviewed
retries; Azure removed the protected load balancer after direct deletion was denied.

## Limits

This verifies the synthetic operator acceptance route through localhost and an
authenticated worker console, with private API ingress and HTTPS verification.
It does not prove a production end-user access route, private workbook acceptance,
a hosted cross-encoder, persistent monitoring export or production performance.
No private workbook, local dataset or credential files were uploaded. Console spans
are request-level evidence, not a distributed Application Insights trace.

The owner subsequently chose to retain Chrome local-file access. No restoration
step is pending. The temporary GitHub container package is outside Azure and
remains unverified for removal because the CLI token lacks package permissions.
