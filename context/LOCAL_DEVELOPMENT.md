# Local development (T05)

This bootstrap uses Python 3.9 or newer and only the standard library. There are no third-party dependencies to install or pin at this step. No credentials, private fixtures, account access or Azure provisioning are required.

From the project root, set `export PYTHONPATH="$PWD/src"` and optionally load the port settings with `set -a; . ./.env.example; set +a`. Run these in separate terminals with the same setup:

- API: `python3 -m foundry_rag api`, health at `http://127.0.0.1:8000/healthz`.
- Worker: `python3 -m foundry_rag worker`, health at `http://127.0.0.1:8001/healthz`.
- Web: `python3 -m foundry_rag web`, landing page at `http://127.0.0.1:8002/`, health at `http://127.0.0.1:8002/healthz`.

Check endpoints with `curl --fail http://127.0.0.1:8000/healthz` (repeat for 8001 and 8002). Run `python3 -m unittest discover -s tests -v` from the project root. The tests use temporary loopback ports.

These are local process entry points, not a production server or readiness check. The worker does not consume a queue yet, the API does not answer RAG requests, and the web page does not upload files. The Azure-first architecture and citation, security, retrieval and evaluation milestones are unchanged.

## Offline RAG smoke test

From the repository root, run `PYTHONPATH=src python3 -m foundry_rag.demo`. The synthetic path runs block chunking, staging and publication, shared authorization filters, rank fusion, an injected scorer, literal citation validation and a preview. It yields `Document D | 1.29` and page 63. Use `--question "Unrelated question"` to test abstention and `--revoke-preview` to test a fresh access check. All providers and data in this demo are fixtures. It does not ingest the workbook, query Azure, call an LLM or expose an authenticated browser flow.

## Synthetic query and citation API

Start the loopback API with `PYTHONPATH=src python3 -m foundry_rag api`. Then:

```sh
curl -fsS http://127.0.0.1:8000/v1/demo/query \
  -H 'Content-Type: application/json' \
  -d '{"question":"What is the BM25 score for document D?"}'
```

Follow the returned relative `citation` URL on the same API to resolve the
synthetic source and its physical page. Unsupported questions abstain.
The routes expose public synthetic fixtures only. They do not accept local
paths, identity claims, or real-source configuration. The hosted application
will use separate authenticated routes and service-backed adapters.

## Local PDF upload and citation

This local-only prototype accepts one text-layer PDF and returns exact matching
lines from the uploaded document. It binds to IPv4 loopback, writes no upload
files, and makes no Azure or model calls. For overview prompts starting with Explain, Compare, Describe, Summarize, or List, it can also show a few directly cited excerpts. This is extractive, not a generated explanation. It is not the authenticated or
Azure-backed workbook benchmark.

```sh
python3 -m pip install -r requirements-browser.txt
PYTHONPATH=src python3 -m foundry_rag.pdf_browser --port 8004
```

Open `http://127.0.0.1:8004/`, upload a PDF, wait for **Ready**, and ask for a
distinctive field using words from the document. The citation page shows the
physical page number, document SHA-256, and extracted page text. A replacement
invalidates links to the previous version. A direct lookup requires a unique matching line; overview prompts can return excerpts from up to four pages. This demo does not render the PDF layout or run OCR.

To generate a known fresh fixture outside the repository:

```sh
python3 tests/pdf_browser_fixture.py /tmp/foundry-pdf-browser.pdf 'Orion reserve capacity: 73 canisters.'
```

Upload it and ask **What is the Orion reserve capacity?** The result should
link to page 2, whose extracted text contains **73 canisters**.

## T22 protected developer browser

Opt in with \`FOUNDRY_LOCAL_BROWSER=1 python -m foundry_rag.protected_api\`
after supplying the protected API settings. The server binds to loopback.
The browser accepts short-lived delegated read and upload test tokens;
there is no production sign-in integration yet. The browser sends the PDF
to the authenticated API on the same origin. The API writes the bounded
PDF to a server-selected Blob key with its managed identity and returns
only the source ID. It does not send a storage token or URL to the browser.
Check status until Ready; Ask returns verified excerpts with clickable,
reauthorized citation previews. The UI distinguishes failed processing,
no evidence, and an unavailable or revoked citation.

The browser script test simulates storage and API responses and verifies
queued → Ready → page 63, denial after citation open, and failure and empty
answer states. The local PDF demo remains the way to try a real private
PDF without any cloud calls. Real Entra sign-in, private Blob network routing, deployed
ingestion and workbook sign-off are not covered by the developer UI tests.
