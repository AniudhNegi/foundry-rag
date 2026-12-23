"""Deterministic chunking for normalized PDF blocks and streamed text lines."""

from dataclasses import dataclass

from ..contracts import Chunk, Citation, Modality, digest


@dataclass(frozen=True)
class PdfBlock:
    page: int
    section: str
    text: str
    table_header: str = ""
    figure_ref: str = ""


def _validate(source, modality, limit):
    if source.modality is not modality:
        raise ValueError("chunker expects one source and a matching modality")
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive character count")


def pdf_chunks(source, blocks, *, limit, extractor_version, chunker_version):
    """Pack structured blocks within one page/section, never splitting table rows.

    Extractors supply ordered blocks with original page coordinates and one
    complete row per table block. Oversized blocks fail explicitly rather than
    silently dropping evidence. The caller must refine extraction and retry.
    """
    _validate(source, Modality.PDF, limit)
    page = None
    section = None
    ordinal = 0
    current = ""

    def emit():
        cite = Citation(source, page=page)
        return Chunk(
            cite, ordinal, current, extractor_version, chunker_version,
            parent_id=digest(source.key, page, section),
        )

    for block in blocks:
        if not isinstance(block, PdfBlock):
            raise ValueError("expected a structured PDF block")
        Citation(source, page=block.page)
        if page is not None and block.page < page:
            raise ValueError("PDF blocks must be ordered by original page")
        parts = tuple(s.strip() for s in (
            block.section, block.table_header, block.text, block.figure_ref
        ) if s.strip())
        rendered = "\n".join(parts)
        if not rendered:
            continue
        if len(rendered) > limit:
            raise ValueError("PDF block exceeds budget; refine extraction without losing evidence")
        same_scope = (page, section) == (block.page, block.section)
        if current and (not same_scope or len(current) + 2 + len(rendered) > limit):
            yield emit()
            ordinal += 1
            current = ""
        if page != block.page:
            ordinal = 0
        page, section = block.page, block.section
        current = f"{current}\n\n{rendered}" if current else rendered
    if current:
        yield emit()


def text_chunks(source, lines, *, limit, extractor_version, chunker_version):
    """Stream physical lines into bounded chunks with inclusive line locators."""
    _validate(source, Modality.TEXT, limit)
    first = last = None
    ordinal = 0
    current = ""

    def emit():
        return Chunk(
            Citation(source, line_start=first, line_end=last), ordinal, current,
            extractor_version, chunker_version, parent_id=source.key,
        )

    for idx, value in enumerate(lines, 1):
        if not isinstance(value, str):
            raise ValueError("expected decoded text lines")
        value = value.rstrip("\r\n")
        if "\n" in value or "\r" in value:
            raise ValueError("each input must be exactly one physical line")
        if len(value) > limit:
            raise ValueError("text line exceeds budget; source must be resegmented")
        if current and len(current) + 1 + len(value) > limit:
            yield emit()
            ordinal += 1
            first, last, current = None, None, ""
        if not current and not value.strip():
            continue
        if first is None:
            first, current = idx, value
        else:
            current += "\n" + value
        last = idx
    if current:
        yield emit()
