# Local scanned-PDF extraction

On macOS with the Xcode command line tools, run:

```sh
swift scripts/extract_pdf_macos.swift /path/to/local.pdf FIRST_PAGE PAGE_COUNT
bash tests/smoke_macos_ocr.sh
```

If Swift and the default SDK do not match, set `SDKROOT` to a compatible
installed SDK and pass `-sdk "$SDKROOT"` to the direct Swift invocation.
The smoke script picks up `SDKROOT` automatically.

The command accepts one-based ranges of 1–64 physical pages. It emits a JSON
line per page with `page`, `method` (`text` or `ocr`), and `text`. It uses
the embedded text layer when nonempty, falling back to local Apple Vision OCR
for pages without one. If OCR recognizes nothing on a valid page, the record
has empty text. Check the exit code before using any output: a failure can
leave a partial range. Keep output on the local machine for private PDFs.

The macOS smoke test generates a disposable image-only PDF and checks range
bounds, recognized content, and the downstream physical page citation. The
portable CI suite does not run this macOS-specific check. This adapter is
not a production extractor: mixed pages with a partial text layer do not
trigger OCR, and OCR does not infer table structure, headings or figure
references. Azure ingestion and browser preview are unchanged.
