"""Operator-only localhost synthetic T40 smoke browser; no public proxy."""
import argparse
import re
from datetime import datetime, timezone
from wsgiref.simple_server import make_server

from .t22_console import ConsoleConnection, socket_factory
from .t22_loopback import LocalServer, QuietHandler, app
from .staging_names import names_for


EXPECTED_TEXT = "Document D has a BM25 score of 1.29."
SUBSCRIPTION = "9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9"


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



def check_target(row, *, group, name, host, run):
    names = names_for(run)
    if ((group, name) != (names.resource_group, names.app("api"))
            or not isinstance(host, str) or not re.fullmatch(
                re.escape(name) + r"\.internal\.[a-z0-9.-]+\.uksouth\.azurecontainerapps\.io", host)):
        raise ValueError("expected the exact synthetic API name and resource group")
    expected = (f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{group}"
                f"/providers/Microsoft.App/containerApps/{name}")
    properties = row.get("properties") or {}
    ingress = (properties.get("configuration") or {}).get("ingress") or {}
    tags = row.get("tags") or {}
    environment_id = (f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{group}"
                   f"/providers/Microsoft.App/managedEnvironments/{names.aca_env}")
    expiry = datetime.fromisoformat(tags.get("expiresUtc", ""))
    if (row.get("id", "").casefold() != expected.casefold()
            or properties.get("environmentId", "").casefold() != environment_id.casefold()
            or str(row.get("location", "")).replace(" ", "").casefold() != "uksouth"
            or ingress.get("external") is not False or ingress.get("allowInsecure") is not False
            or ingress.get("fqdn") != host
            or tags.get("purpose") != "foundry-rag-synthetic-t40"
            or tags.get("smokeRun") != run or expiry.tzinfo is None
            or expiry <= datetime.now(timezone.utc)):
        raise ValueError("expected the exact live, private T40 synthetic API")


class StagingConsole(ConsoleConnection):
    def __init__(self, run, host, *, connect=socket_factory):
        if not re.fullmatch(r"[a-z0-9]{8,12}", run):
            raise ValueError("invalid T40 run ID")
        names = names_for(run)
        name = names.app("api")
        group = names.resource_group
        if not re.fullmatch(re.escape(name) + r"\.internal\.[a-z0-9.-]+\.uksouth\.azurecontainerapps\.io", host):
            raise ValueError("expected the exact private T40 Container Apps host")
        self.host, self.worker, self.socket = host, name, None
        self.connect = lambda host, name: connect(
            host, name, group=group, python_executable="python3",
            check_app=lambda row: check_target(row, group=group, name=name, host=host, run=run),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--run", "--api-host", "--tenant", "--client", "--audience", "--upload-cutoff", "--upload-receipt"):
        parser.add_argument(name, required=True)
    args = parser.parse_args()
    StagingConsole(args.run, args.api_host)
    connect = lambda: StagingConsole(args.run, args.api_host)
    with make_server("127.0.0.1", 8765, app(
        args.tenant, args.client, args.audience, connect, synthetic_fixture=make_pdf(EXPECTED_TEXT),
        synthetic_cutoff=datetime.fromisoformat(args.upload_cutoff), synthetic_receipt=args.upload_receipt,
    ), server_class=LocalServer, handler_class=QuietHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
