"""Convert bounded PDF layout text to page-addressable, structured blocks."""

import re

from .chunking import PdfBlock, pdf_chunks
from ..pdf_probe import layout_pages

_COLUMN_GAP = re.compile(r" {2,}")
_CAPTION = re.compile(r"^(?:fig(?:ure)?\.?|chart|diagram)\s+\d+[A-Za-z0-9.]*\s*[:.\-–—]\s*\S", re.I)
_NUMBERED = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+([A-Z].*)$")
_MARKDOWN = re.compile(r"^#{1,6}\s+(\S.*)$")


def _columns(line):
    """Return each visible cell and its horizontal text-grid position."""
    cells = []
    start = 0
    for gap in _COLUMN_GAP.finditer(line):
        cells.append((start, line[start:gap.start()]))
        start = gap.end()
    cells.append((start, line[start:]))
    return tuple(cells)


def _aligned(header, row):
    return len(header) == len(row) and all(
        abs(left - right) <= 2
        for (left, _), (right, _) in zip(header, row)
    )


def _heading(line):
    if marked := _MARKDOWN.match(line):
        return marked[1]
    if len(line) > 100 or len(line.split()) > 12 or len(_columns(line)) > 1:
        return None
    if line.endswith(":") and line[0].isalpha():
        return line
    if _NUMBERED.match(line) and not line.endswith((".", "!", "?")):
        return line
    return None


def structured_blocks(pages):
    """Stream normalized blocks while keeping heading context across ranges.

    Only explicit captions and aligned, same-page tables are tagged. Other
    content is kept as text; the heuristic does not infer figures or cells.
    """
    previous = 0
    section = ""
    for number, text in pages:
        if type(number) is not int or number <= previous or not isinstance(text, str):
            raise ValueError("expected strictly increasing physical pages with layout text")
        previous = number
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        index = 0
        while index < len(lines):
            line = lines[index]
            if _CAPTION.match(line):
                yield PdfBlock(number, section, "", figure_ref=line)
                index += 1
                continue
            if heading := _heading(line):
                section = heading
                yield PdfBlock(number, section, "")
                index += 1
                continue
            header = _columns(line)
            if (
                len(header) >= 2 and index + 1 < len(lines)
                and all(any(char.isalpha() for char in cell) for _, cell in header)
                and _aligned(header, _columns(lines[index + 1]))
            ):
                header_text = " | ".join(cell for _, cell in header)
                index += 1
                while index < len(lines):
                    row = _columns(lines[index])
                    if not _aligned(header, row):
                        break
                    yield PdfBlock(number, section, " | ".join(cell for _, cell in row),
                                   table_header=header_text)
                    index += 1
                continue
            yield PdfBlock(number, section, line)
            index += 1


def layout_chunks(source, reader, *, limit, extractor_version, chunker_version, batch_size=16):
    """Extract and chunk each text-layer PDF range without resetting page numbers."""
    return pdf_chunks(
        source, structured_blocks(layout_pages(reader, batch_size)),
        limit=limit, extractor_version=extractor_version, chunker_version=chunker_version,
    )
