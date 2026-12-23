# Local structured PDF extraction

Use `foundry_rag.pdf_structure.layout_chunks` with a PDF reader (such as
`pypdf.PdfReader`), a versioned PDF source, and explicit extraction and
chunker versions. It streams layout text in bounded physical page ranges
through the normal chunker. To supply already-extracted layout text, pass
ordered `(physical_page, text)` pairs to `structured_blocks`.

- Header and body context follows explicit heading patterns across ranges.
- Aligned text-layer tables keep the header attached to each indivisible
  row. Tables do not extend across page boundaries without a new header.
- Explicitly numbered figure, chart and diagram captions become page-level
  references. The extractor does not recover image pixels or infer captions.
- Other lines are retained as text rather than assigned guessed columns.

The parser is a local layout heuristic, not a production PDF layout model.
Merged cells, wrapped rows, unlabelled figures, mixed text/image pages, and
complex reading order are not covered. The macOS OCR command remains a
separately tested fallback. No Azure resources or external model calls are
needed. Keep private workbook inputs and validation output off GitHub.
