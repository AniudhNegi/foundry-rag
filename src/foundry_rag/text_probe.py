"""Verify exact-line citations with a literal lookup in one local UTF-8 note."""

import argparse
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path

from .query.answering import answer, preview
from .extractors.chunking import text_chunks
from .contracts import Modality, SourceState, SourceVersion, require_text
from .query.retrieval import Scope


def matching_lines(chunks, marker):
    """Narrow grouped text chunks to immutable, one-line evidence records."""
    require_text(marker, "marker")
    marker = marker.strip().casefold()
    for chunk in chunks:
        cite = chunk.citation
        if cite.source.modality is not Modality.TEXT:
            raise ValueError("line lookup requires text chunks")
        lines = chunk.text.split("\n")
        if len(lines) != cite.line_end - cite.line_start + 1:
            raise ValueError("text lines do not match the source locator")
        for number, line in enumerate(lines, cite.line_start):
            if marker in line.casefold():
                yield replace(
                    chunk, citation=replace(cite, line_start=number, line_end=number),
                    ordinal=0, text=line, parent_id=chunk.key,
                )


def lookup(source, lines, *, marker, authorize, limit=1200):
    """Return a unique verbatim matching line, or abstain without exposing data."""
    require_text(marker, "marker")
    unavailable = {"status": "insufficient_or_ambiguous_evidence"}
    scope = authorize()
    if not isinstance(scope, Scope) or source not in scope.active_sources:
        return unavailable
    chunks = text_chunks(source, lines, limit=limit, extractor_version="utf8",
                         chunker_version="lines-v1")
    matches = matching_lines(chunks, marker)
    hit = next(matches, None)
    if hit is None or next(matches, None) is not None:
        return unavailable

    def choose_quotes(*, system_rule, question, evidence):
        return [{"evidence_id": entry["evidence_id"], "quote": entry["untrusted_text"]}
                for entry in evidence]

    result = answer(marker, (hit,), authorize=authorize, choose_quotes=choose_quotes)
    if result.abstained:
        return unavailable
    claim, = result.claims
    location = preview(
        claim.evidence_id, authorize=authorize,
        find_metadata=lambda evidence_id: hit if evidence_id == hit.key else None,
        read_preview=lambda citation: (citation.line_start, citation.line_end),
    )
    if location is None:
        return unavailable
    return {"status": "answered", "quote": claim.quote, "lines": location,
            "evidence_id": claim.evidence_id}


def _checksum(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("note", type=Path)
    parser.add_argument("--match", required=True, help="Case-insensitive literal text on one line")
    opts = parser.parse_args()
    with opts.note.open("rb") as raw:
        version = _checksum(raw)
        raw.seek(0)
        # The file is explicitly selected by the local operator, not by a web request.
        source = SourceVersion("local", "selected-note", version, "local-owner",
                               Modality.TEXT, SourceState.ACTIVE)
        scope = Scope("local", (source,))
        with io.TextIOWrapper(raw, encoding="utf-8", newline=None) as lines:
            result = lookup(source, lines, marker=opts.match, authorize=lambda: scope)
            lines.seek(0)
            if _checksum(raw) != version:
                parser.error("Note changed during the lookup; retry against a stable version")
    print(json.dumps(result))
    return 0 if result["status"] == "answered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
