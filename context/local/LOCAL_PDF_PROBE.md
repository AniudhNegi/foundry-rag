# Local PDF table and citation probe

Use this command to check a text-layer PDF on your own computer. It reads the
PDF directly, searches for a uniquely matching table row without knowing the
answer or page, and sends the evidence through the existing answer and citation
gates. The resolved preview is a physical page number, not a browser endpoint.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install 'pypdf==7.2.0'
PYTHONPATH=src .venv/bin/python -m foundry_rag.pdf_probe /path/to/local.pdf \
  --key-column Item --key B --value-column Rating
```

The layout heuristic expects a header on the same page and columns separated
by multiple spaces in the extracted layout. Missing or ambiguous rows cause
abstention and a nonzero exit. The command has no OCR, embedding, hybrid search,
or model generation. It is not the full T16/T22 acceptance check. CI uses
synthetic layout data and does not install the optional dependency or access
the workbook. Do not commit private inputs or the command's benchmark output.
