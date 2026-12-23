# Foundry RAG — release backlog

## BL-001 — Video input and video-specific citation validation

- **Status:** Deferred / parked for a future release (owner decision, 2026-12-23).
- **Current release:** PDF, plain text, image, audio and GitHub source code are in scope. Video ingestion and its hosted infrastructure are not release acceptance requirements. Do not present video as supported in the current release, accept video uploads, or provision Video Indexer/video-specific storage in the current staging or production profile.
- **Existing implementation:** Video ingestion, scene/on-screen text and narration separation, source-timeline citations, and local regression coverage exist. Retain the implementation for a future release; do not remove code or rewrite historical evidence.
- **Known evidence:** The combined T41 staging trial validated five of six modalities. The video attempt recorded provider rejection before a submission receipt was captured; live video ingestion, index completion and cited preview were not demonstrated. Video-specific citation misses in the original 29-case evaluation remain historical failures; report scoped current-release evaluation separately rather than changing those results to passes.
- **Future release acceptance:** Confirm supported Video Indexer API and private network/identity configuration; submit one approved synthetic video with an immutable intent and verified provider receipt; validate extraction, narration, on-screen OCR, exact timestamp/frame citations, playable preview, duplicate handling, retry/recovery, access revocation and trace evidence. Run local and hosted quality/performance checks with a bounded cost estimate and independent teardown. Resume only after separate owner-approved scope and spend; keep subscription and billing settings unchanged.
- **Related tasks:** T33 (local video implementation), T36 (video-specific evaluation cases), T38 (future-release quality thresholds), T41 (video live acceptance). Parking video does not close other current-release T41–T43 fault, performance, access, or recovery gates.

## BL-002 — Improve repository and code structure

- **Status:** Backlog; schedule after current-release acceptance.
- **Goal:** Simplify module/package boundaries, reduce duplicate code and excessive Markdown files, and make source, infrastructure, tests, and documentation easier to navigate.
- **Acceptance:** Agree on a proposed folder structure; migrate incrementally without changing application behavior or losing historical evidence. Update imports, links, build paths and tests; verify regressions and CI before merging.

## BL-003 — Implement semantic caching

- **Status:** Backlog; schedule after current-release acceptance.
- **Goal:** Reuse semantically equivalent, grounded answers to reduce latency, model requests and cost.
- **Acceptance:** Scope cache keys to tenant, caller permissions, collection, active source/index/model versions and relevant generation settings. Reauthorize all cached citations and invalidate on document/version/permission changes. Avoid caching incomplete or unsupported answers. Compare hit rate, latency, cost and answer quality; test cross-tenant isolation, revocation and stale-result prevention.

## BL-004 — Implement continuous delivery via Azure Container Registry (ACR)

- **Status:** Backlog; schedule after current-release acceptance.
- **Goal:** On an approved release, CI builds and tests the application images, scans them, pushes immutable tagged/digest-pinned images to private ACR, and CD deploys from ACR to approved Azure Container Apps environments. Avoid reliance on local images.
- **Acceptance:** Use scoped workload identity, protected environment approvals, exact digest promotion and health checks, reproducible rollout, rollback to known-good image, and measured CI/CD duration improvements. Reuse the existing private publishing proof; never deploy or incur Azure spend without approval or modify subscription/billing settings.

## BL-005 — Improve the application UI

- **Status:** Backlog; schedule after current-release acceptance.
- **Goal:** Make the user-facing experience polished, responsive and intuitive for source upload, ingestion progress, queries, citations/previews, authorization feedback and errors.
- **Acceptance:** Review existing UI work (including preserved local design edits) and define user flows; support only enabled input types, provide accessible keyboard/navigation and loading/error states, and verify end-to-end flows on desktop and mobile. Preserve security controls and source-version citations.

## BL-006 — LLM-as-judge for offline and staging evaluation

- **Status:** Backlog; schedule after current-release acceptance.
- **Goal:** Evaluate representative RAG answers using a separate judge model and calibrated rubrics for correctness, completeness, answer relevance, faithfulness, citation validity, and abstention. Existing deterministic and required semantic-review release gates remain in force for the current release.
- **Acceptance:** Compare the judge with human-labelled examples; record model and rubric versions, evidence fingerprints, per-dimension scores, disagreement and failure cases, latency and cost. Blind the judge to the generating models identity where practical, treat retrieved content as untrusted data, and avoid sharing private or unauthorized evidence. Do not treat judge scores as ground truth or replace existing access/citation checks.

## BL-007 — Runtime post-generation answer verification

- **Status:** Backlog; schedule after current-release acceptance.
- **Goal:** Verify the generated answer against the original query and authorized retrieved evidence before returning it. Check factual support, completeness, relevance, faithfulness, and citation accuracy.
- **Acceptance:** Use bounded verification with structured verdicts; if unsupported or incomplete, allow a limited evidence-grounded repair or abstain. Fail closed on access/citation errors; never let the verifier bypass data permissions. Measure added latency, token usage, failure handling and judge agreement; support configurable risk-based verification and ceilings. Test prompt injection, conflicting evidence, partial and hallucinated answers, and unavailable verifier behavior.

## Planning estimates (2026-12-23)

These are approximate engineering effort ranges for future work after the current release, including implementation, review and local regression testing. They are not scheduled commitments. Azure provisioning, approval delays, provider-side waits and hosted acceptance are separate and require fresh scope/cost approval.

| Backlog item | Local engineering estimate | Additional validation / dependency |
| --- | ---: | --- |
| BL-001 — Video input | 6–10 hours | One separately approved 4–6-hour hosted video/fault/cleanup window, if prerequisites pass; provider availability may extend this. |
| BL-002 — Repository/code structure | 8–12 hours | Agree folder structure first; validate import paths, docs links, build and CI. |
| BL-003 — Semantic caching | 12–18 hours | Measure hit rate, quality, latency and cost; hosted validation only after approval. Tenant and ACL isolation are mandatory. |
| BL-004 — CD via private ACR | 8–12 hours | Approve exact deployment environments, credentials and budget. Allow a separately approved rollout/rollback rehearsal. |
| BL-005 — UI improvements | 8–16 hours | Define screens and review existing local design changes; validate desktop/mobile and accessibility. Larger redesign would require re-estimation. |
| BL-006 — Offline/staging LLM-as-judge | 8–12 hours | Calibrate against labelled examples; hosted evaluation and costs separately approved. |
| BL-007 — Runtime answer verification | 12–20 hours | Depends on calibrated rubrics; benchmark retries, latency, cost and failure behavior before hosted rollout. |
| **Total local engineering effort** | **62–100 hours** | Excludes approval, hosted tests and production rollout. Independent tracks may overlap in calendar time. |
