"""Default-off internal T23 worker; no HTTP application routes."""

import asyncio
from contextlib import contextmanager
import os

import azure.durable_functions as df
import azure.functions as func
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from foundry_rag.azure_blob import _ENDPOINT
from foundry_rag.blob_ingress import CosmosIngressStore, enrollments
from foundry_rag.durable_pdf_worker import (
    PdfJobRef, dispatch, orchestrate_publication, queue_refs, run_publication,
)
from foundry_rag.pdf_ingestion import private_pdf_processor
from foundry_rag.source_access import CosmosSourceAccess

app = df.DFApp()


@contextmanager
def services():
    settings = os.environ
    if (settings.get("FOUNDRY_T23_DURABLE_WORKER") != "1"
            or settings.get("FOUNDRY_CHECKPOINT_PRIVATE_PDF") != "1"):
        raise RuntimeError("T23 durable worker is disabled")
    endpoint = settings["FOUNDRY_BLOB_ENDPOINT"]
    if not _ENDPOINT.fullmatch(endpoint):
        raise ValueError("expected Azure Blob resource endpoint")
    with ManagedIdentityCredential(client_id=settings["AZURE_CLIENT_ID"]) as identity:
        def token(resource):
            return lambda: identity.get_token(resource + "/.default").token

        access = CosmosSourceAccess(settings["FOUNDRY_COSMOS_ENDPOINT"],
                                   token("https://cosmos.azure.com"))
        with BlobServiceClient(endpoint, identity, retry_total=0) as blobs:
            yield (blobs, access, CosmosIngressStore(access), token, settings,
                   enrollments(settings["FOUNDRY_INPUT_ENROLLMENTS"]))


def registrations(body):
    with services() as (blobs, _, store, _, settings, entries):
        return queue_refs(body, blobs=blobs, entries=entries, store=store,
                          pipeline=settings["FOUNDRY_PIPELINE_VERSION"])


@app.service_bus_queue_trigger(arg_name="msg", queue_name="blob-ingest",
                               connection="FoundryServiceBus", auto_complete_messages=True)
@app.durable_client_input(client_name="client")
async def t23_queue(msg: func.ServiceBusMessage, client):
    try:
        refs = await asyncio.to_thread(registrations, msg.get_body())
        await dispatch(refs, client)
    except Exception:
        # Fail delivery without putting event contents, URIs or provider errors in host logs.
        raise RuntimeError("T23 durable dispatch not confirmed") from None


@app.orchestration_trigger(context_name="context")
def t23_durable_pdf(context):
    return (yield from orchestrate_publication(context))


@app.activity_trigger(input_name="reference")
def t23_publish_pdf(reference):
    try:
        ref = PdfJobRef(**reference)
        with services() as (blobs, access, store, token, settings, entries):
            def bound(job, entry):
                row = access.source_binding(entry.tenant, entry.collection, job["source"])
                return (row is not None and row.get("status") != "failed"
                        and all(row.get(key) == job.get(key) for key in (
                            "policy", "name", "account", "container", "sourceKey",
                        )))

            return run_publication(ref, store=store, entries=entries,
                                   pipeline=settings["FOUNDRY_PIPELINE_VERSION"],
                                   source_binding=bound,
                                   processor=private_pdf_processor(settings, blobs, access,
                                                                   token_for=token))
    except (ValueError, TypeError, KeyError):
        return {"state": "failed", "reason": "invalid_processing_scope"}
    except Exception:
        # Durable retries only the allowlisted transient failures defined by the worker.
        return {"state": "failed", "reason": "processing_failed"}
