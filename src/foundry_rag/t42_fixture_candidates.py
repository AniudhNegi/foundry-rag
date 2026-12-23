"""Deterministic, synthetic-only candidate load fixtures (not approved T02 workload)."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from pypdf import PdfReader
from .extractors.private_formats import validate_body


def lines_for(record, page):
    systems = ("Indexer", "Queue", "Catalog", "Preview", "Retriever", "Publisher")
    statuses = ("ready", "queued", "complete", "reviewed", "pending")
    lines = [
        f"SYNTHETIC OPERATIONS HANDBOOK - record {record:02d} - page {page:02d}",
        "Training-only generated information. No real account, person, or service.",
        "Section: document intake, validation, retrieval, and publication.",
        f"Calibration marker: SYNTHETIC-LOAD-{record:02d}-{page:02d}",
    ]
    for row in range(1, 28):
        system = systems[(record + page + row) % len(systems)]
        status = statuses[(record + row) % len(statuses)]
        lines.append(f"Check {row:02d} | {system:<9} | batch {page:02d}{row:02d} | "
                     f"{status:<8} | review token {record:02d}-{page:02d}-{row:02d}")
    lines.extend(("Recovery note: verify the matching synthetic record before retesting.",
                  "End of generated page. All identifiers are artificial fixture labels."))
    return lines


def _pdf(record, count):
    def literal(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("ascii")
    pages = " ".join(f"{4 + i * 2} 0 R" for i in range(count))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Kids [{pages}] /Count {count} >>".encode(),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    for i in range(count):
        content = b"BT /F1 10 Tf 14 TL 36 750 Td\n" + b"\n".join(
            (b"" if j == 0 else b"T* ") + b"(" + literal(line) + b") Tj"
            for j, line in enumerate(lines_for(record, i + 1))) + b"\nET"
        objects.extend((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
                        f"<< /Font << /F1 3 0 R >> >> /Contents {5 + i * 2} 0 R >>".encode(),
                        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"))
    buffer = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, content in enumerate(objects, 1):
        offsets.append(len(buffer))
        buffer.extend(f"{index} 0 obj\n".encode() + content + b"\nendobj\n")
    cross = len(buffer)
    buffer.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        buffer.extend(f"{offset:010d} 00000 n \n".encode())
    buffer.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{cross}\n%%EOF\n".encode())
    raw = bytes(buffer)
    # Validate real extraction from every page; do not trust the generated header alone.
    reader = PdfReader(BytesIO(raw), strict=True)
    if len(reader.pages) != count:
        raise ValueError("candidate PDF page count mismatch")
    for i, page in enumerate(reader.pages, 1):
        extracted = page.extract_text()
        if f"SYNTHETIC-LOAD-{record:02d}-{i:02d}" not in extracted or len(extracted) < 1500:
            raise ValueError("candidate page has invalid text density")
    return raw


def candidates(directory):
    directory = Path(directory).resolve()
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    rows = []
    for n in range(30):
        if n < 15:
            count = 20 + 2 * (n % 6)
            raw, ext, kind = _pdf(n, count), "pdf", "pdf"
        else:
            count = 16 + 3 * ((n - 15) % 10)
            raw = ("\n\n".join("\n".join(lines_for(n, section))
                               for section in range(1, count + 1)) + "\n").encode("ascii")
            ext, kind = "txt", "text"
            if not 32 * 1024 <= len(raw) <= 100 * 1024:
                raise ValueError("text candidate outside proposed size band")
        name = f"load-{n:02d}.{ext}"
        validate_body(ext, raw)
        (directory / name).write_bytes(raw)
        rows.append({"file": name, "sha256": sha256(raw).hexdigest(), "modality": kind,
                     "bytes": len(raw), "media_ms": None, "normal_size_reviewed": False})
    (directory / "manifest.json").write_text(json.dumps(rows, sort_keys=True, indent=2))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    result = candidates(parser.parse_args().directory)
    print(json.dumps({"candidates": len(result), "normal_size_reviewed": False,
                      "pdf_pages_per_file": "20–30", "total_bytes": sum(row["bytes"] for row in result)}))


if __name__ == "__main__":
    main()
