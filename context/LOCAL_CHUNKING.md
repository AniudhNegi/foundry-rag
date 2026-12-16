# Local document chunking (T17 independent slice)

Normalized PDF blocks retain original page number, section, optional table header and figure reference. The chunker packs blocks within one page/section and repeats table headers with complete row text. Each call is bound to one source version and policy. Text streams physical lines and produces one-based inclusive citations. Oversized atomic blocks are reported, not truncated. Stable chunk digests and per-page ordinals allow identical replay across page ranges.

The cutoff is in characters at this offline layer, not a provider token limit. Real PDF extraction and OCR (T16), workbook validation, ingestion orchestration and Azure index writes are still pending; the table test uses a synthetic row.
