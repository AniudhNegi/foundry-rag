# T23: local Durable Functions PDF checkpoint probe

This app is deliberately separate from the T22 worker. It registers an
orchestrator and three activities but exposes no application starter endpoint.
Use only a loopback Azure Functions Core Tools host and Azurite while validating
it. Point `PYTHONPATH` to the repository's `src` and set
`FOUNDRY_T23_LOCAL_ARTIFACTS` to a private local directory. Seed an immutable
text-layer test PDF under its SHA-256 filename (`<digest>.pdf`), then invoke
`t23_pdf` with `{"document":"<digest>"}` via the local Durable management endpoint. Never
point this probe at an Azure storage account or deploy it as the worker.

A completed range is saved once to an immutable, digest-checked artifact.
Physical page numbers survive assembly and the manifest is checked for
completeness. Durable history records only the digest, range bounds and
allowlisted result codes. Work is scheduled in groups of three, with up to four
attempts and deterministic jitter; a retry hint beyond 60 seconds fails closed
rather than retrying sooner. The host enforces a one-minute activity timeout.
The retry envelope can be exercised without waiting by running
`PYTHONPATH=src python -m unittest discover -s tests -p 'test_pdf_checkpoints.py'`.

The local artifact adapter is not a multi-host store or a production ingestion
path. An independently opt-in worker path can write versioned artifacts in the existing
private derived container. It validates job enrollment and source version before
checkpoint access and leaves the default worker unchanged. The Durable app itself
still uses the local adapter: production Durable queue dispatch, provider retry hints
and publication coordination are not enabled or signed off.

With Core Tools and Azurite on loopback, a 17-page synthetic probe and a
133-page local workbook extraction both completed. A deliberately exited Python
worker retried its range, completed earlier ranges ran once, and a mocked
throttle waited for its three-second retry hint. This is not a cloud test.
