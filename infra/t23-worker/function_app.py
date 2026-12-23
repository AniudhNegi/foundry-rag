"""Default-off internal T23 worker; no HTTP application routes."""

import asyncio
from contextlib import contextmanager
import os

import azure.durable_functions as df
import azure.functions as func
from azure.identity import ManagedIdentityCredential
from azure.storage.blob import BlobServiceClient

from foundry_rag.providers.azure_blob import _ENDPOINT
from foundry_rag.blob_ingress import CosmosIngressStore, enrollments
from foundry_rag.durable_pdf_worker import (
    PdfJobRef, dispatch, orchestrate_publication, queue_refs, run_publication,
)
from foundry_rag.pdf_ingestion import private_pdf_processor
from foundry_rag.extractors.private_formats import admitted, speech_configuration, image_configuration, video_configuration
from foundry_rag.catalog.source_access import CosmosSourceAccess

if os.environ.get("FOUNDRY_T25_RECONCILE") == "1" and os.environ.get("FOUNDRY_T24_FAILURES") != "1":
    raise ValueError("T25 reconciliation requires T24 failure recovery")

if os.environ.get("FOUNDRY_STAGE_OPERATION_LOGS") == "1":
    from foundry_rag.operations import enable_stage_operation_logs
    enable_stage_operation_logs()

app = df.DFApp()


@contextmanager
def services():
    settings = os.environ
    from foundry_rag.catalog.cosmos_scope import PRIMARY
    if settings.get("FOUNDRY_COSMOS_DATABASE", PRIMARY) != PRIMARY or settings.get("FOUNDRY_T43_RECOVERY_RUN"):
        raise ValueError("ordinary Functions consumer must not target recovery database")
    if (settings.get("FOUNDRY_T23_DURABLE_WORKER") != "1"
            or settings.get("FOUNDRY_CHECKPOINT_PRIVATE_PDF") != "1"):
        raise RuntimeError("T23 durable worker is disabled")
    speech_configuration(settings)  # Refuse admission before queue acknowledgement if provider config is missing.
    image_configuration(settings)
    video_configuration(settings)
    endpoint = settings["FOUNDRY_BLOB_ENDPOINT"]
    if not _ENDPOINT.fullmatch(endpoint):
        raise ValueError("expected Azure Blob resource endpoint")
    with ManagedIdentityCredential(client_id=settings["AZURE_CLIENT_ID"]) as identity:
        def token(resource):
            return lambda: identity.get_token(resource + "/.default").token

        access = CosmosSourceAccess(settings["FOUNDRY_COSMOS_ENDPOINT"],
                                   token("https://cosmos.azure.com"))
        query = None
        try:
            if settings.get("FOUNDRY_T24_FAILURES") == "1" or settings.get("FOUNDRY_T25_RECONCILE") == "1":
                from foundry_rag.recovery.job_failures import FailureQuery
                query = FailureQuery(access.endpoint, identity, database=access.database)
                access.failure_query = query
                access.reconcile_client = query.client
            with BlobServiceClient(endpoint, identity, retry_total=0) as blobs:
                yield (blobs, access, CosmosIngressStore(access), token, settings,
                       enrollments(settings["FOUNDRY_INPUT_ENROLLMENTS"]))
        finally:
            if query is not None:
                query.close()


def registrations(body):
    with services() as (blobs, access, store, token, settings, entries):
        if settings.get("FOUNDRY_T25_RECONCILE") == "1":
            return reconciliation_events(body, reconciler(blobs, access, store, token, settings, entries))
        return queue_refs(body, blobs=blobs, entries=entries, store=store,
                          pipeline=settings["FOUNDRY_PIPELINE_VERSION"], private_formats=admitted(settings))


@app.service_bus_queue_trigger(arg_name="msg", queue_name="blob-ingest",
                               connection="FoundryServiceBus", auto_complete_messages=True,
                               is_sessions_enabled=os.environ.get("FOUNDRY_T40_QUEUE_SESSIONS") == "1")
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
    if os.environ.get("FOUNDRY_T24_FAILURES") == "1":
        from foundry_rag.recovery.failure_worker import tracked_orchestration
        return (yield from tracked_orchestration(context))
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


# Default-off: deployment requires the additional, documented Jobs/control permissions.
if os.environ.get("FOUNDRY_T24_FAILURES") == "1":
    import json
    import logging
    from foundry_rag.recovery.failure_worker import (
        consume_dead_letter, drain_replays, traced_attempt, tracked_orchestration,
    )
    from foundry_rag.recovery.job_failures import eligible, worker_journal

    @app.orchestration_trigger(context_name="context")
    def t24_replay_pdf(context):
        payload = context.get_input()
        generation = payload["generation"]
        if type(generation) is not int or not 1 <= generation <= 3:
            raise ValueError("invalid replay generation")

        class ReferenceContext:
            def get_input(self):
                return {k: payload[k] for k in ("source_key", "job_id")}

            def __getattr__(self, name):
                return getattr(context, name)

        return (yield from tracked_orchestration(ReferenceContext(), generation))

    @app.activity_trigger(input_name="payload")
    def t24_publish_pdf(payload):
        try:
            ref = PdfJobRef(payload["source_key"], payload["job_id"])
            with services() as (blobs, access, store, token, settings, entries):
                journal = worker_journal(store, access)

                def process():
                    if not eligible(ref, store=store, access=access, blobs=blobs,
                                    entries=entries, pipeline=settings["FOUNDRY_PIPELINE_VERSION"], private_formats=admitted(settings)):
                        return {"state": "failed", "reason": "job_not_enrolled"}
                    return run_publication(
                        ref, store=store, entries=entries, pipeline=settings["FOUNDRY_PIPELINE_VERSION"],
                        source_binding=lambda job, entry: eligible(
                            ref, store=store, access=access, blobs=blobs, entries=entries,
                            pipeline=settings["FOUNDRY_PIPELINE_VERSION"], private_formats=admitted(settings)),
                        processor=private_pdf_processor(settings, blobs, access, token_for=token),
                    )

                return traced_attempt(ref, payload["generation"], payload["attempt"], journal,
                                      process, lambda row: logging.info(json.dumps(row)))
        except Exception:
            return {"state": "failed", "reason": "processing_failed"}

    @app.activity_trigger(input_name="payload")
    def t24_terminal(payload):
        try:
            ref = PdfJobRef(payload["source_key"], payload["job_id"])
            with services() as (_, access, store, _, _, _):
                row = worker_journal(store, access).finish(ref, payload["generation"], payload["outcome"])
                return {"state": row["phase"], "reason": row["reason"], "trace_id": row["trace_id"]}
        except Exception:
            raise RuntimeError("terminal outcome write not confirmed") from None

    @app.timer_trigger(arg_name="tick", schedule="*/30 * * * * *", use_monitor=True)
    @app.durable_client_input(client_name="client")
    async def t24_replay_outbox(tick, client):
        try:
            with services() as (blobs, access, store, _, settings, entries):
                def allowed(ref):
                    return eligible(ref, store=store, access=access, blobs=blobs,
                                    entries=entries, pipeline=settings["FOUNDRY_PIPELINE_VERSION"], private_formats=admitted(settings))
                await drain_replays(worker_journal(store, access), client, allowed)
        except Exception:
            raise RuntimeError("replay outbox scan not confirmed") from None

    @app.blob_trigger(arg_name="delivery", path="eventgrid-failed/{name}", connection="FoundryDeadLetters")
    def t24_dead_letter(delivery):
        try:
            if not 0 < delivery.length <= 1024 * 1024:
                raise ValueError("dead letter exceeds bound")
            raw = delivery.read(1024 * 1024 + 1)
            with services() as (blobs, access, store, token, settings, entries):
                def register(body):
                    if settings.get("FOUNDRY_T25_RECONCILE") == "1":
                        return reconciliation_events(body, reconciler(blobs, access, store, token, settings, entries))
                    return queue_refs(body, blobs=blobs, entries=entries, store=store,
                                      pipeline=settings["FOUNDRY_PIPELINE_VERSION"], private_formats=admitted(settings))
                consume_dead_letter(raw, register=register, journal=worker_journal(store, access), store=store)
        except Exception:
            raise RuntimeError("dead letter recording not confirmed") from None


def reconciler(blobs, access, store, token, settings, entries):
    from foundry_rag.recovery.reconciliation import BlobReconciler, ReconcileQueries
    from foundry_rag.recovery.reconcile_cleanup import ArtifactCleaner
    from foundry_rag.providers.azure_search import SearchConfig
    from foundry_rag.azure_search_publication import AzureSearchPublisher
    config = SearchConfig(settings["FOUNDRY_SEARCH_ENDPOINT"], settings["FOUNDRY_SEARCH_INDEX"],
                          int(settings.get("FOUNDRY_EMBEDDING_DIMENSIONS", "1536")),
                          settings["FOUNDRY_EMBEDDING_VERSION"])
    search = AzureSearchPublisher(config, token("https://search.azure.com"))
    return BlobReconciler(blobs, entries, store, settings["FOUNDRY_PIPELINE_VERSION"],
                          ReconcileQueries(access.reconcile_client, database=access.database),
                          cleaner=ArtifactCleaner(blobs, search, store), private_formats=admitted(settings))


def reconciliation_events(body, controller):
    import json
    if not isinstance(body, bytes) or not 0 < len(body) <= 1024 * 1024:
        raise ValueError("invalid reconciliation delivery size")
    events = json.loads(body)
    events = events if isinstance(events, list) else [events]
    if not 1 <= len(events) <= 64 or any(not isinstance(e, dict) for e in events):
        raise ValueError("invalid reconciliation deliveries")
    refs = {}
    for event in events:
        ref = controller.event(event)
        if ref:
            refs[ref.instance] = ref
    return tuple(refs.values())


if os.environ.get("FOUNDRY_T25_RECONCILE") == "1":
    @app.timer_trigger(arg_name="tick", schedule="0 */5 * * * *", use_monitor=True)
    @app.durable_client_input(client_name="client")
    async def t25_reconcile(tick, client):
        try:
            with services() as (blobs, access, store, token, settings, entries):
                controller = reconciler(blobs, access, store, token, settings, entries)
                refs = await asyncio.to_thread(controller.inventory)
            await dispatch(refs, client)
        except Exception:
            raise RuntimeError("source reconciliation not confirmed") from None
