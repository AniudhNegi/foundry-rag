"""Run one fixed synthetic smoke test on a disposable private Azure environment."""

import argparse
import json
import os
import re
from time import sleep

from .providers.azure_blob import AzureBlob
from .providers.azure_blob_writer import AzureBlobWriter
from .azure_demo import container_apps_token_provider
from .azure_models import FoundryConfig, FoundryModels
from .providers.azure_search import SearchConfig, SearchError, AzureSearch, _API, _post_json
from .azure_search_publication import AzureSearchPublisher
from .extractors.chunking import PdfBlock, pdf_chunks
from .contracts import Modality, SourceVersion
from .catalog.cosmos_publication import CosmosPublicationCatalog
from .document_flow import DocumentQuery, ingest_document
from .publication import PublicationError
from .search_schema import index_schema

_QUESTION = "What is the BM25 score for Document D?"
_QUOTE = "Document D | 1.29"


def run_checks(*, catalog, query_catalog, blob_writer, fixture_writer, fixture_reader,
               blob_reader, search_writer, search_reader, models, role_probe, pause=sleep):
    """Exercise the worker and query paths without accepting or exposing arbitrary data."""
    source = SourceVersion("smoke", "synthetic-page", "v1", "smoke-only", Modality.PDF)
    chunks = tuple(pdf_chunks(source, [PdfBlock(63, "BM25 scores", _QUOTE, "Document | Score")],
                              limit=200, extractor_version="fixture", chunker_version="v1"))
    input_locator = fixture_writer.save(chunks[0].citation, _QUOTE.encode())
    if fixture_reader.read(input_locator) != _QUOTE.encode():
        raise RuntimeError("input")
    for attempt in range(3):
        try:
            committed = ingest_document(source, chunks, catalog=catalog, blob_writer=blob_writer,
                                        search_writer=search_writer, embed=models.embed,
                                        expected_revision=catalog.revision())
            break
        except PublicationError as error:
            if attempt == 2 or str(error) != "indexed IDs do not match staged manifest":
                raise
            pause(2 ** attempt)
    application = DocumentQuery(query_catalog, search_reader, blob_reader, models,
                                lambda current: current.access_policy_id == "smoke-only")
    for claim in application.query(_QUESTION).claims:
        if claim.evidence_id in committed and _QUOTE in claim.quote:
            result = application.resolve(claim.evidence_id)
            if result and result.citation.page == 63 and _QUOTE.encode() in result.content:
                break
    else:
        raise RuntimeError("citation")
    # On a nonexistent key, merge cannot create a document even if overprivileged.
    if role_probe() != 403:
        raise RuntimeError("query-role")
    return {"status": "passed", "page": 63, "query_write_denied": True}


def from_settings(settings, run_id):
    if not re.fullmatch(r"[a-z0-9]{6,12}", run_id):
        raise ValueError("expected a disposable smoke-test suffix")
    worker_id = settings.get("AZURE_CLIENT_ID", "")
    reader_id = settings.get("SMOKE_QUERY_CLIENT_ID", "")
    if not worker_id or reader_id == worker_id:
        raise ValueError("separate worker and query identities are required")

    def token(resource, *, reader=False):
        return container_apps_token_provider(
            dict(settings, AZURE_CLIENT_ID=reader_id if reader else worker_id), resource=resource,
        )

    models = FoundryModels(FoundryConfig(
        settings.get("FOUNDRY_OPENAI_ENDPOINT", ""),
        settings.get("FOUNDRY_EMBEDDING_DEPLOYMENT", ""),
        settings.get("FOUNDRY_ANSWER_DEPLOYMENT", ""), 1536,
    ), token("https://ai.azure.com"))
    config = SearchConfig(f"https://fdrsmk-{run_id}.search.windows.net", "t12-fixture", 1536, "t12-smoke-v1")
    worker_search = token("https://search.azure.com")
    reader = AzureSearch(config, token("https://search.azure.com", reader=True))
    blob_url = f"https://fdrsmk{run_id}.blob.core.windows.net"
    blob_worker = token("https://storage.azure.com/")
    cosmos_url = f"https://fdrsmk-{run_id}.documents.azure.com"

    _post_json(f"{config.endpoint}/indexes?api-version={_API}", index_schema(config.index, config.dimensions),
               worker_search(), 20)

    def role_probe():
        try:
            reader._request("search.index", {"value": [{"id": "smoke-nonexistent-role-check",
                                                         "@search.action": "merge"}]})
        except SearchError as error:
            return error.status
        return None

    return run_checks(
        catalog=CosmosPublicationCatalog(cosmos_url, "smoke", "synthetic-page", token("https://cosmos.azure.com")),
        query_catalog=CosmosPublicationCatalog(cosmos_url, "smoke", "synthetic-page",
                                               token("https://cosmos.azure.com", reader=True)),
        blob_writer=AzureBlobWriter(blob_url, "derived", blob_worker),
        fixture_writer=AzureBlobWriter(blob_url, "inputs", blob_worker),
        fixture_reader=AzureBlob(blob_url, frozenset({"inputs"}), blob_worker),
        blob_reader=AzureBlob(blob_url, frozenset({"derived"}), token("https://storage.azure.com/", reader=True)),
        search_writer=AzureSearchPublisher(config, worker_search), search_reader=reader,
        models=models, role_probe=role_probe,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    if not args.execute:
        parser.error("live data-plane calls require --execute")
    try:
        result = from_settings(os.environ, args.run_id)
    except (RuntimeError, ValueError) as error:
        print(json.dumps({"status": "failed", "error_type": type(error).__name__,
                          "http_status": getattr(error, "status", None)}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
