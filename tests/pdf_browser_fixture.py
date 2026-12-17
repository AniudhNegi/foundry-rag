"""Generate a minimal two-page text PDF without committing an input binary."""

from pathlib import Path
import sys


def make_pdf(line):
    lines = ["First page. Cover only.", line]

    def pdf_text(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("ascii")

    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [4 0 R 6 0 R] /Count 2 >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, line in enumerate(lines):
        content = b"BT /F1 14 Tf 36 720 Td (" + pdf_text(line) + b") Tj ET\n"
        ref = 5 + 2 * i
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
                       f"<< /Font << /F1 3 0 R >> >> /Contents {ref} 0 R >>".encode())
        objects.append(f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"endstream")
    buffer = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, content in enumerate(objects, 1):
        offsets.append(len(buffer))
        buffer.extend(f"{number} 0 obj\n".encode() + content + b"\nendobj\n")
    crossref = len(buffer)
    buffer.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        buffer.extend(f"{offset:010d} 00000 n \n".encode())
    buffer.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{crossref}\n%%EOF\n".encode())
    return bytes(buffer)


if __name__ == "__main__":
    Path(sys.argv[1]).write_bytes(make_pdf(sys.argv[2]))
