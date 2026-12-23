"""Verify a table lookup and physical page citation in a local, text-layer PDF."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from .query.answering import answer, preview
from .extractors.chunking import PdfBlock, pdf_chunks
from .contracts import Modality, SourceState, SourceVersion, require_text
from .query.retrieval import Scope


def layout_pages(reader, batch_size):
    """Read layout text in bounded ranges, retaining physical page numbers."""
    if type(batch_size) is not int or not 1 <= batch_size <= 64:
        raise ValueError("batch size must be between 1 and 64")
    total = len(reader.pages)
    for start in range(0, total, batch_size):
        for offset in range(start, min(start + batch_size, total)):
            page = reader.pages[offset]
            yield offset + 1, page.extract_text(extraction_mode="layout")


def matching_rows(pages, *, key_column, key, value_column):
    """Find rows under a matching header on the same page.

    This layout heuristic supports text-layer tables with columns separated
    by runs of spaces. It does not join wrapped cells or infer missing headers.
    """
    for label, item in (("key column", key_column), ("row key", key), ("value column", value_column)):
        require_text(item, label)
    field, target, wanted = (s.strip().casefold() for s in (key_column, key, value_column))
    if field == wanted:
        raise ValueError("key and value columns must differ")
    for one_based, text in pages:
        header = ()
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            cells = re.split(r"\s{2,}", line)
            labels = [cell.casefold() for cell in cells]
            if labels.count(field) == labels.count(wanted) == 1:
                header = tuple(cells)
                key_index = labels.index(field)
                value_index = labels.index(wanted)
                continue
            if len(cells) != len(header):
                header = ()
            if header and labels[key_index] == target:
                yield one_based, header, tuple(cells), cells[value_index]


def lookup(reader, *, source, extractor_version, key_column, key, value_column,
           batch_size=16, revoke_preview=False):
    """Run targeted row extraction through the shared chunk and citation gates."""
    hits = iter(matching_rows(layout_pages(reader, batch_size), key_column=key_column,
                              key=key, value_column=value_column))
    hit = next(hits, None)
    status = {"mode": "local-pdf-table", "pages_scanned": len(reader.pages)}
    if hit is None or next(hits, None) is not None:
        return {**status, "status": "insufficient_or_ambiguous_evidence"}

    page, header, row, value = hit
    quote = " | ".join(row)
    chunk, = pdf_chunks(
        source, (PdfBlock(page, "", quote, " | ".join(header)),),
        limit=4000, extractor_version=extractor_version, chunker_version="v1",
    )
    active = Scope(source.tenant_id, (source,))

    def choose_quotes(*, system_rule, question, evidence):
        return [{"evidence_id": record["evidence_id"], "quote": quote} for record in evidence]

    question = f"What is the {value_column} for {key_column} {key}?"
    grounded = answer(question, (chunk,), authorize=lambda: active, choose_quotes=choose_quotes)
    if grounded.abstained:
        return {**status, "status": "insufficient_or_ambiguous_evidence"}
    evidence_id = grounded.claims[0].evidence_id
    scope = Scope(source.tenant_id, ()) if revoke_preview else active
    resolved = preview(evidence_id, authorize=lambda: scope,
                       find_metadata=lambda candidate: chunk if candidate == chunk.key else None,
                       read_preview=lambda locator: locator.page)
    return {**status, "status": "answered", "value": value, "page": resolved,
            "preview_status": "ok" if resolved is not None else "denied",
            "evidence_id": evidence_id}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--key-column", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--value-column", required=True)
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()
    try:
        from pypdf import PdfReader, __version__
    except ImportError:
        parser.error("Install the optional local PDF dependency: pypdf==7.2.0")
    with args.pdf.open("rb") as stream:
        version = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            version.update(block)
        stream.seek(0)
        reader = PdfReader(stream)
        if reader.is_encrypted:
            parser.error("Encrypted PDFs are not supported by this local probe")
        source = SourceVersion("local", "pdf-probe", version.hexdigest(), "local-owner",
                               Modality.PDF, SourceState.ACTIVE)
        result = lookup(reader, source=source, extractor_version=f"pypdf-{__version__}",
                        key_column=args.key_column, key=args.key, value_column=args.value_column,
                        batch_size=args.batch_size)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "answered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
