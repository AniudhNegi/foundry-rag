"""Durable bindings for the local-only T23 extraction probe."""

import os

import azure.durable_functions as df
from pypdf.errors import PdfReadError

from foundry_rag.extractors.pdf_checkpoints import LocalArtifacts, orchestrate

app = df.DFApp()


def artifacts():
    return LocalArtifacts(os.environ["FOUNDRY_T23_LOCAL_ARTIFACTS"])


@app.orchestration_trigger(context_name="context")
def t23_pdf(context):
    return (yield from orchestrate(context))


@app.activity_trigger(input_name="key")
def t23_inspect(key):
    try:
        return len(artifacts().reader(key).pages)
    except (OSError, ValueError, PdfReadError):
        return 0


@app.activity_trigger(input_name="segment")
def t23_extract(segment):
    try:
        artifacts().extract(*segment)
    except TimeoutError:
        return {"state": "transient", "retry_after": 0}
    except (OSError, ValueError, KeyError, TypeError, PdfReadError):
        return {"state": "failed"}
    return {"state": "saved"}


@app.activity_trigger(input_name="document")
def t23_verify(document):
    try:
        return artifacts().verify(*document)
    except (OSError, ValueError, KeyError, TypeError, PdfReadError):
        return {"state": "failed", "reason": "invalid_manifest"}
