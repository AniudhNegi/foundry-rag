#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
tmp="$(mktemp -d)"
trap 'rm -f "$tmp/scan.pdf" "$tmp/page.jsonl" "$tmp/extractor"; rmdir "$tmp"' EXIT

# Match older local toolchains with a compatible SDK when necessary.
sdk=()
if [[ -n "${SDKROOT:-}" ]]; then
    sdk=(-sdk "$SDKROOT")
fi
swift "${sdk[@]}" tests/fixtures/make_synthetic_scan.swift "$tmp/scan.pdf"
swiftc "${sdk[@]}" scripts/extract_pdf_macos.swift -o "$tmp/extractor"
"$tmp/extractor" "$tmp/scan.pdf" 2 1 > "$tmp/page.jsonl"
if "$tmp/extractor" "$tmp/scan.pdf" 2 2 > /dev/null 2>&1; then
    echo "Invalid page range was unexpectedly accepted" >&2
    exit 1
fi
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 - "$tmp/page.jsonl" <<'PY'
import json
import sys
from pathlib import Path
from foundry_rag.answering import answer, preview
from foundry_rag.chunking import PdfBlock, pdf_chunks
from foundry_rag.contracts import Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope

record, = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
quote = "INSPECTION RESULT GREEN"
assert record["page"] == 2 and record["method"] == "ocr", record
assert quote in record["text"] and "FIRST PAGE CONTROL" not in record["text"], record

source = SourceVersion("test", "scan", "v1", "test", Modality.PDF, SourceState.ACTIVE)
scope = Scope("test", (source,))
chunk, = pdf_chunks(source, (PdfBlock(record["page"], "", record["text"]),),
                    limit=500, extractor_version="vision-smoke", chunker_version="v1")
result = answer("What is the inspection result?", (chunk,), authorize=lambda: scope,
                choose_quotes=lambda **kwargs: [{"evidence_id": chunk.key, "quote": quote}])
claim, = result.claims
page = preview(claim.evidence_id, authorize=lambda: scope, find_metadata=lambda key: chunk,
               read_preview=lambda locator: locator.page)
assert page == 2, page
print("Image-only PDF: recognized evidence and resolved physical page 2.")
PY
