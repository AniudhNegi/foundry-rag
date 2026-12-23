# Foundry RAG

A multimodal RAG application with immutable source versions, scoped retrieval, cited answers, and controlled ingestion and release tooling. Implementation is separate from live Azure acceptance; consult [current progress](context/PROGRESS.md) instead of assuming that local tests certify a deployment.

## Repository map

| Location | Responsibility |
| --- | --- |
| [`src/foundry_rag/`](src/foundry_rag/) | Application runtime, stable entry points and compatibility import modules. |
| [`providers/`](src/foundry_rag/providers/) | Azure service adapters, checkpoints and provider retry handling. |
| [`extractors/`](src/foundry_rag/extractors/) | Modality parsing, chunking and local media adapters. |
| [`query/`](src/foundry_rag/query/) | Retrieval, reranking and answer assembly. |
| [`github/`](src/foundry_rag/github/) | GitHub App ingestion, snapshots and incremental sync. |
| [`evaluation/`](src/foundry_rag/evaluation/) | State, ranking and answer evaluation and release quality gates. |
| [`catalog/`](src/foundry_rag/catalog/) | Cosmos catalog and scoped source/access helpers. |
| [`recovery/`](src/foundry_rag/recovery/) | Failure handling, replay, reconciliation and recovery. |
| [`observability/`](src/foundry_rag/observability/) | Trace context and operations dashboard. |
| [`tests/`](tests/) | Recursively discovered domain unit tests; shared fixtures, service integration and release-gate tests remain at the root. |
| [`scripts/`](scripts/) | Local engineering tools and explicitly gated operator/release scripts. |
| [`infra/`](infra/) | Deployment/runtime infrastructure and pinned dependency locks. |
| [`tools/`](tools/) | Auxiliary transport tooling. |
| [`context/`](context/) | Current task/evidence records, grouped architecture and local guides, historical evidence. |

The top-level `.env.example` stays checked in; copy it only for your local configuration and never commit an actual `.env`, credentials or private evaluation corpus. Root modules used as external commands (`python -m foundry_rag.demo`, `protected_api`, `ingestion_worker`, etc.) retain their original entry points. Some worker behavior/contract modules intentionally stay at their original paths because the protected release proof binds those exact source bytes. Legacy `foundry_rag.<module>` imports resolve to the canonical implementation module (not a duplicate class or separate state).

## Local checks

Use Python 3.12 (including on `PATH` so spawned local terminals use the same interpreter). Install the existing pinned requirement sets in a dedicated virtual environment. No Azure access is needed for the following:

```sh
export PYTHONPATH=src
python scripts/check_ci.py
python -m unittest discover -s tests -v
python -m foundry_rag.demo
```

The full suite exercises local terminal TLS, Node browser fixtures and the local Blob emulator when available. A skipped optional local prerequisite is not live deployment evidence. The package builders preserve subpackage paths; do not change an existing public entry point or worker package pin casually. See [local development](context/local/LOCAL_DEVELOPMENT.md), [context index](context/README.md), [backlog](BACKLOG.md) and [contributor rules](AGENTS.md).

**Release safety:** No local command or restructuring branch authorizes Azure deployment, production publication or subscription/billing changes. A later integration must review and re-prove the protected release artifacts and current task gates.
