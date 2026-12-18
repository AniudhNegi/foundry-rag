# T31 image evidence and region citations

Local engineering acceptance. No source was uploaded and no live model,
Azure service, or new resource was used for this task.

- PNG inputs have byte, dimension, pixel and chunk limits. Framing and CRC
  are checked before provider use; animated or incomplete PNGs are refused.
- OCR and visual descriptions use separate adapters, extractor versions,
  parents and citation keys. Descriptions are labeled inferred, not OCR.
  All provider outputs must match the raw image dimensions and use normalized
  upper-left-origin rectangles. The browser identifies the exact pixel area.
- Regional evidence uses the existing manifest, staged publication and
  authorized preview contracts. No image content becomes instruction text
  for the answer model or executable content for the client.
- The local macOS Vision adapter transcribes without sending the source off
  the Mac. The optional Foundry chat vision adapter is tested with an
  injected transport only. Hosted visual inference, managed identity,
  provider latency/quality and deployment are separate release gates.

The actual local ranking-board fixture passed OCR for H015 (**P-08**, initial
left region) and H016 (**P-03**, reranked right region). The check verifies
the fixture digest and locates one OCR label inside each expected region
before scoring it. It does not claim a hosted model produced visual
descriptions. Generated local tests separately verify OCR/description
provenance, both exact regional citations, malformed image rejection and
the bounded vision request/response contract.

Reproduce locally with `python scripts/t31_board_local.py DATASET_ROOT` on
macOS; supply `--sdk` with an already-installed compatible SDK if the
default developer SDK does not match the selected compiler. No system
toolchain change is needed.
