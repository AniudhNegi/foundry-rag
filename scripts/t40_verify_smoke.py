"""Verify sanitized response and operator evidence from the single synthetic T40 PDF."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re

from foundry_rag.t40_smoke import EXPECTED_TEXT, make_pdf


HEX64 = re.compile(r"[a-f0-9]{64}")
TRACE = re.compile(r"[a-f0-9]{32}")
PREFIX = "/v1/collections/synthetic-t22/sources/"


def verify(record, run, pin):
    """Receipts bind the report to the operator's protected run, not to a dataset."""
    if (not re.fullmatch(r"[a-z0-9]{8,12}", run) or not HEX64.fullmatch(pin)
            or record.get("run") != run or record.get("manifest_sha256") != pin
            or record.get("uploaded_pdf_sha256") != sha256(make_pdf(EXPECTED_TEXT)).hexdigest()):
        raise ValueError("wrong synthetic fixture or staging run")
    if record.get("upload_http") != 201 or record.get("status_http") != 200 or record.get("status") != "ready":
        raise ValueError("PDF did not become ready after upload")
    if record.get("unauthenticated_backend_http") != 401 or record.get("answer_http") != 200:
        raise ValueError("authorization and answer checks did not both pass")
    answer, citation = record.get("answer") or {}, record.get("citation") or {}
    source = record.get("source_id", "")
    if not HEX64.fullmatch(source) or answer.get("abstained") is not False:
        raise ValueError("missing authorized answer")
    prefix = PREFIX + source + "/citations/"
    active_version = record.get("source_version", "")
    if not re.fullmatch(r"[0-9A-Za-z:_.+\-]{1,128}", active_version):
        raise ValueError("missing recorded Blob source version")
    page2 = [
        claim for claim in answer.get("claims", [])
        if claim.get("locator", {}).get("page") == 2
        and re.search(r"\b1\.29\b", claim.get("quote", ""))
        and "Document D" in claim.get("quote", "")
        and claim.get("citation_url", "").startswith(prefix)
        and HEX64.fullmatch(claim["citation_url"][len(prefix):])
        and record.get("citation_path") == claim["citation_url"]
        and claim.get("version") == active_version
        and citation.get("version") == claim["version"]
    ]
    if (not page2 or record.get("citation_http") != 200 or citation.get("locator", {}).get("page") != 2
            or EXPECTED_TEXT not in citation.get("text", "")):
        raise ValueError("page-2 preview does not support the answer")
    trace_id = record.get("query_trace_id", "")
    if not TRACE.fullmatch(trace_id) or not int(trace_id, 16):
        raise ValueError("missing query trace")
    stages = set(record.get("successful_query_stages", []))
    if not {"query", "retrieve", "rerank", "generate"} <= stages:
        raise ValueError("query trace lacks a required successful stage")
    return {"run": run, "result": "synthetic-staging-smoke-passed", "citation_page": 2,
            "query_trace_id": trace_id}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("run")
    parser.add_argument("manifest_sha256")
    args = parser.parse_args()
    if args.receipt.stat().st_size > 65536:
        raise ValueError("expected a compact synthetic smoke receipt")
    print(json.dumps(verify(json.loads(args.receipt.read_text()), args.run, args.manifest_sha256)))


if __name__ == "__main__":
    main()
