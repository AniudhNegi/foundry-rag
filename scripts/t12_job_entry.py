"""Package and run the disposable T12 job, including a verified telemetry receipt."""

import argparse
import base64
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
from urllib.request import Request, build_opener
from uuid import UUID, uuid4
import zipfile

from foundry_rag.azure_models import _NoRedirect
from foundry_rag.azure_smoke import main as smoke_main

_INGESTION = re.compile(r"https://[a-z0-9-]+\.in\.applicationinsights\.azure\.com/?")
_RUN_ID = re.compile(r"[a-z0-9]{6,12}")


def _post(request):
    with build_opener(_NoRedirect()).open(request, timeout=10) as response:
        if response.status != 200:
            return {}
        return json.loads(response.read(8193))


def emit_trace(connection, run_id, *, send=_post):
    """Send a synthetic event only to the Azure ingestion host, with no private inputs."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ValueError("bad smoke run ID")
    config = dict(piece.split("=", 1) for piece in connection.split(";") if "=" in piece)
    endpoint = config.get("IngestionEndpoint", "")
    if not _INGESTION.fullmatch(endpoint):
        raise ValueError("invalid Application Insights endpoint")
    key = str(UUID(config["InstrumentationKey"]))
    message = [{
        "name": "Microsoft.ApplicationInsights.Message",
        "time": datetime.now(timezone.utc).isoformat(), "iKey": key,
        "tags": {"ai.operation.id": uuid4().hex},
        "data": {"baseType": "MessageData", "baseData": {
            "ver": 2, "message": "Foundry RAG synthetic T12 passed", "severityLevel": 1,
            "properties": {"smokeRunId": run_id, "fixture": "public-synthetic"},
        }},
    }]
    request = Request(endpoint.rstrip("/") + "/v2/track", method="POST",
                      headers={"Content-Type": "application/json"},
                      data=json.dumps(message).encode("utf-8"))
    receipt = send(request)
    if not isinstance(receipt, dict) or receipt.get("itemsAccepted") != 1:
        raise RuntimeError("Application Insights did not acknowledge the trace")


def run_job():
    run_id = os.environ.get("SMOKE_RUN_ID", "")
    if smoke_main(["--execute", "--run-id", run_id]):
        return 1
    try:
        emit_trace(os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING", ""), run_id)
    except (ValueError, RuntimeError, OSError, KeyError):
        print(json.dumps({"status": "trace_not_verified"}))
        return 1
    print(json.dumps({"status": "trace_accepted", "run_id": run_id}))
    return 0


# This historical inline smoke runner has a strict command-size limit. Bundle
# only the reviewed synthetic smoke dependency closure, not the entire growing
# application. The zip import is exercised by the offline regression test.
_SMOKE_SOURCE = (
    "__init__.py", "answering.py", "azure_demo.py", "azure_models.py",
    "azure_search.py", "azure_search_publication.py", "azure_smoke.py",
    "catalog/__init__.py", "catalog/cosmos_publication.py", "catalog/cosmos_scope.py",
    "contracts.py", "demo.py", "document_flow.py", "extractors/__init__.py",
    "extractors/audio_ingestion.py", "extractors/chunking.py", "extractors/image_ingestion.py",
    "image_ingestion.py", "observability/__init__.py", "observability/telemetry.py",
    "operations.py", "provider_retry.py", "providers/__init__.py", "providers/azure_blob.py",
    "providers/azure_blob_writer.py", "providers/azure_search.py", "providers/provider_retry.py",
    "publication.py", "query/__init__.py", "query/answering.py", "query/rerank.py",
    "query/retrieval.py", "retrieval.py", "search_schema.py", "telemetry.py",
)


def source_archive():
    root = Path(__file__).resolve().parents[1] / "src/foundry_rag"
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(_SMOKE_SOURCE):
            path = root / name
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError("unexpected source artifact")
            archive.write(path, "foundry_rag/" + name)
        archive.write(__file__, "t12_job_entry.py")
    return memory.getvalue()


def package():
    """Print one bounded entry command from locally reviewed source files, not dataset files."""
    encoded = base64.b64encode(source_archive()).decode("ascii")
    if len(encoded) > 96000:
        raise ValueError("smoke runner bundle exceeds command limits")
    print("import base64,sys,tempfile,pathlib\n"
          "with tempfile.TemporaryDirectory() as folder:\n"
          " path=pathlib.Path(folder)/'runner.zip'\n"
          f" path.write_bytes(base64.b64decode({encoded!r}))\n"
          " sys.path.insert(0,str(path))\n"
          " from t12_job_entry import run_job\n"
          " raise SystemExit(run_job())")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", action="store_true", required=True)
    parser.parse_args()
    package()
