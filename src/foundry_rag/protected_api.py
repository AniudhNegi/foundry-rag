"""Compose the authenticated document API with managed-identity Azure readers."""

import os
from .bounded_wsgi import stage_server, trace_receipts_enabled

from .azure_blob import AzureBlob
from .azure_demo import container_apps_token_provider
from .azure_models import FoundryConfig, FoundryModels
from .azure_search import AzureSearch, SearchConfig
from .entra_api import EntraAccessTokens, document_app
from .cosmos_scope import PRIMARY, database_from_settings
from .source_access import CosmosSourceAccess
from .private_formats import admitted
from .staging_names import D12_RUN, names_for


def _d12_model_connections(settings, *, recovery, developer_ui):
    """Enable transport experiment only for exact D12 primary private staging."""
    if (recovery or developer_ui or settings.get("FOUNDRY_T43_RECOVERY_RUN")
            or settings.get("FOUNDRY_T42_QUERY_RUN") != D12_RUN):
        return False
    names = names_for(D12_RUN)
    return (trace_receipts_enabled(settings, settings.get("FOUNDRY_API_LISTEN", "127.0.0.1"))
            and settings.get("FOUNDRY_SEARCH_INDEX") == "synthetic-t22"
            and settings.get("FOUNDRY_BLOB_ENDPOINT") == f"https://{names.storage}.blob.core.windows.net")


def from_settings(settings, *, reranker=None, developer_ui=False):
    if settings.get("FOUNDRY_T24_FAILURES") == "1" and "FOUNDRY_INPUT_ENROLLMENTS" not in settings:
        raise ValueError("failure control requires source enrollments")
    def token(resource):
        return container_apps_token_provider(settings, resource=resource)

    tokens = EntraAccessTokens(settings["ENTRA_TENANT_ID"], settings["ENTRA_API_CLIENT_ID"],
                               settings["ENTRA_ALLOWED_CLIENT_IDS"].split(","))
    database = database_from_settings(settings)
    recovery = database != PRIMARY
    if recovery and (developer_ui or settings.get("FOUNDRY_T24_FAILURES") == "1" or settings.get("FOUNDRY_T27_SNAPSHOTS") == "1"):
        raise ValueError("T43 recovery API is read-only and synthetic-only")
    access = CosmosSourceAccess(settings["FOUNDRY_COSMOS_ENDPOINT"], token("https://cosmos.azure.com"), database=database)
    dimensions = int(settings.get("FOUNDRY_EMBEDDING_DIMENSIONS", "1536"))
    search = AzureSearch(SearchConfig(settings["FOUNDRY_SEARCH_ENDPOINT"], settings["FOUNDRY_SEARCH_INDEX"],
                                      dimensions, settings["FOUNDRY_EMBEDDING_VERSION"]),
                         token("https://search.azure.com"))
    models = FoundryModels(FoundryConfig(settings["FOUNDRY_OPENAI_ENDPOINT"],
                                         settings["FOUNDRY_EMBEDDING_DEPLOYMENT"],
                                         settings["FOUNDRY_ANSWER_DEPLOYMENT"], dimensions),
                           token("https://ai.azure.com"),
                           reuse_connections=_d12_model_connections(settings, recovery=recovery, developer_ui=developer_ui))
    blob = AzureBlob(settings["FOUNDRY_BLOB_ENDPOINT"], frozenset({"derived-t43" if recovery else "derived"}), token("https://storage.azure.com/"))
    reader = document_app(tokens, allowed=access.allowed, load_status=access.status,
                        open_catalog=access.open_catalog, can_read=access.can_read,
                        search=search, blob=blob, models=models, reranker=reranker,
                        # The primary Cosmos adapter's can_read re-reads both
                        # current source grant and binding before policy checks.
                        # Keep the separately proven recovery route unchanged.
                        combined_version_authorize=access.can_read if not recovery else None,
                        trace_receipts=trace_receipts_enabled(settings, settings.get("FOUNDRY_API_LISTEN", "127.0.0.1")))

    private_formats = admitted(settings)
    if private_formats != frozenset({"pdf"}) and "FOUNDRY_INPUT_ENROLLMENTS" not in settings:
        raise ValueError("private text profile requires input enrollments")
    if not recovery and "FOUNDRY_INPUT_ENROLLMENTS" in settings:
        from .blob_ingress import enrollments, upload_routes
        from .ingestion_worker import blob_service

        writers = EntraAccessTokens(settings["ENTRA_TENANT_ID"], settings["ENTRA_API_CLIENT_ID"],
                                    settings["ENTRA_ALLOWED_CLIENT_IDS"].split(","), scope="Sources.Write")
        reader = upload_routes(reader, writers, access, blob_service(settings),
                               enrollments(settings["FOUNDRY_INPUT_ENROLLMENTS"]),
                               private_pdf=developer_ui or settings.get("FOUNDRY_PRIVATE_PDF_UPLOAD") == "1",
                               private_formats=private_formats)
        if settings.get("FOUNDRY_T24_FAILURES") == "1":
            from .blob_ingress import CosmosIngressStore
            from .failure_api import failure_routes
            from .job_failures import FailureJournal, FailureQuery, eligible
            from azure.identity import ManagedIdentityCredential

            service = blob_service(settings)
            access.failure_query = FailureQuery(access.endpoint,
                                                ManagedIdentityCredential(client_id=settings["AZURE_CLIENT_ID"]), database=database)
            store = CosmosIngressStore(access)
            def replay_allowed(ref):
                return eligible(ref, store=store, access=access, blobs=service,
                                entries=enrollments(settings["FOUNDRY_INPUT_ENROLLMENTS"]),
                                pipeline=settings["FOUNDRY_PIPELINE_VERSION"], private_formats=private_formats)
            reader = failure_routes(reader, readers=tokens, writers=writers, access=access,
                                    journal=FailureJournal(store), replay_allowed=replay_allowed)
    if settings.get("FOUNDRY_T27_SNAPSHOTS") == "1":
        from azure.identity import ManagedIdentityCredential
        from .github_snapshot import workflow_from_settings
        from .github_snapshot_api import snapshot_routes
        snapshot_identity = ManagedIdentityCredential(client_id=settings["AZURE_CLIENT_ID"])
        snapshot_writers = EntraAccessTokens(settings["ENTRA_TENANT_ID"], settings["ENTRA_API_CLIENT_ID"],
                                             settings["ENTRA_ALLOWED_CLIENT_IDS"].split(","), scope="Sources.Write")
        reader = snapshot_routes(reader, readers=tokens, writers=snapshot_writers, access=access,
                                 workflow=workflow_from_settings(settings, snapshot_identity))
    if developer_ui:
        from .browser_flow import browser_flow
        return browser_flow(reader, failures=settings.get("FOUNDRY_T24_FAILURES") == "1",
                            snapshots=settings.get("FOUNDRY_T27_SNAPSHOTS") == "1",
                            private_formats=private_formats)
    return reader


if __name__ == "__main__":
    if os.environ.get("FOUNDRY_STAGE_OPERATION_LOGS") == "1":
        from .operations import enable_stage_operation_logs
        enable_stage_operation_logs()
    origin = os.environ.get("FOUNDRY_RERANK_ORIGIN")
    credential = os.environ.get("FOUNDRY_RERANK_TOKEN")
    ranker = None
    if origin is not None or credential is not None:
        from .release_reranker import https_ranker
        if not origin:
            raise ValueError("reranker origin required")
        ranker = https_ranker(origin, credential)
    app = from_settings(os.environ, reranker=ranker,
                        developer_ui=os.environ.get("FOUNDRY_LOCAL_BROWSER") == "1")
    host = os.environ.get("FOUNDRY_API_LISTEN", "127.0.0.1")
    if host not in {"127.0.0.1", "0.0.0.0"}:
        raise ValueError("unsupported API bind address")
    if host != "127.0.0.1" and os.environ.get("FOUNDRY_LOCAL_BROWSER") == "1":
        raise ValueError("developer browser requires loopback binding")
    port = int(os.environ.get("FOUNDRY_API_PORT", "8000"))
    with stage_server(host, port, app, os.environ) as server:
        server.serve_forever()
