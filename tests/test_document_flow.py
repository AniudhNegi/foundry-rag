"""Exercise the real adapters together with simulated Azure transports."""

from base64 import b64encode
from hashlib import md5
from types import SimpleNamespace
from unittest import TestCase

from foundry_rag.azure_blob import AzureBlob
from foundry_rag.azure_blob_writer import AzureBlobWriter
from foundry_rag.azure_search import AzureSearch, SearchConfig, SearchError
from foundry_rag.azure_search_publication import AzureSearchPublisher
from foundry_rag.chunking import PdfBlock, pdf_chunks
from foundry_rag.contracts import Modality, SourceVersion
from foundry_rag.cosmos_publication import CosmosPublicationCatalog
from foundry_rag.document_flow import DocumentQuery, ingest_document
from foundry_rag.publication import PublicationError
from test_cosmos_publication import FakeCosmos


class DocumentFlowTests(TestCase):
    def setUp(self):
        self.source = SourceVersion("tenant", "sample", "v1", "acl", Modality.PDF)
        self.chunks = tuple(pdf_chunks(self.source, [
            PdfBlock(63, "Scores", "Document D | 1.29", "Document | Score"),
        ], limit=200, extractor_version="fixture", chunker_version="v1"))
        self.key = self.chunks[0].key
        cosmos = FakeCosmos()
        self.catalog = CosmosPublicationCatalog("https://example.documents.azure.com", "tenant", "sample",
                                                lambda: "fixture", request=cosmos.request)
        self.allowed = True
        self.revoke_on_read = False
        self.blobs = {}
        self.rows = {}
        self.blob_reads = 0
        self.search_reads = 0
        self.model_calls = 0
        self.fail_write = False
        config = SearchConfig("https://demo.search.windows.net", "chunks-dev", 2, "fixture-v1")
        endpoint = "https://demostorage.blob.core.windows.net"
        self.blob_writer = AzureBlobWriter(endpoint, "derived", lambda: "write", put=self.put_blob)
        self.blob = AzureBlob(endpoint, frozenset({"derived"}), lambda: "read", get=self.get_blob)
        self.writer = AzureSearchPublisher(config, lambda: "write", post_json=self.post_search)
        self.reader = AzureSearch(config, lambda: "read", post_json=self.post_search)
        self.models = SimpleNamespace(config=SimpleNamespace(dimensions=2), embed=self.embed,
                                      choose_quotes=self.choose_quotes)
        self.query = DocumentQuery(self.catalog, self.reader, self.blob, self.models,
                                   lambda _: self.allowed)

    def put_blob(self, url, headers, data):
        self.assertEqual(headers["Authorization"], "Bearer write")
        self.blobs[url] = data
        return 201, {
            "Content-MD5": b64encode(md5(data, usedforsecurity=False).digest()).decode(),
            "ETag": '"v1"', "x-ms-version-id": "2026-12-17T08:00:00.1234567Z",
        }

    def get_blob(self, url, headers, length):
        self.blob_reads += 1
        self.assertEqual(headers["Authorization"], "Bearer read")
        self.assertEqual(headers["If-Match"], '"v1"')
        prefix, separator, version = url.partition("?versionid=")
        self.assertTrue(separator and version)
        if self.revoke_on_read:
            self.allowed = False
        return 206, {"Content-Range": f"bytes 0-{length - 1}/{length}", "ETag": '"v1"'}, self.blobs[prefix]

    def post_search(self, url, body, token, timeout):
        if "/search.index?" in url:
            if token != "write":
                raise SearchError("Search write denied", status=403)
            row, = body["value"]
            if not self.fail_write:
                self.rows[row["id"]] = row
            return {"value": [{"key": row["id"], "status": not self.fail_write,
                               "statusCode": 503 if self.fail_write else 201}]}
        if token == "read":
            self.search_reads += 1
            self.assertIn("tenant_id eq 'tenant'", body["filter"])
            self.assertIn("access_policy_id eq 'acl'", body["filter"])
            if body.get("search") == "*" and "vectorQueries" not in body:
                self.assertIn(f"id eq '{self.key}'", body["filter"])
        return {"value": list(self.rows.values())}

    def embed(self, texts):
        self.model_calls += 1
        return [[0.1, 0.2] for _ in texts]

    def choose_quotes(self, *, evidence, **kwargs):
        item, = evidence
        return [{"evidence_id": item["evidence_id"], "quote": "Document D | 1.29"}]

    def ingest(self):
        return ingest_document(self.source, self.chunks, catalog=self.catalog,
                               blob_writer=self.blob_writer, search_writer=self.writer,
                               embed=self.models.embed, expected_revision=self.catalog.revision())

    def test_ingest_ask_cite_and_revoke(self):
        self.assertEqual(self.ingest(), {self.key})
        result = self.query.query("What is the score for document D?")
        claim, = result.claims
        self.assertEqual(claim.quote, "Document D | 1.29")
        target = self.query.resolve(claim.evidence_id)
        self.assertEqual(target.citation.page, 63)
        self.assertIn(claim.quote.encode(), target.content)
        self.revoke_on_read = True
        self.assertIsNone(self.query.resolve(claim.evidence_id))
        search_reads, blob_reads, model_calls = self.search_reads, self.blob_reads, self.model_calls
        self.assertTrue(self.query.query("What is the score for document D?").abstained)
        self.assertIsNone(self.query.resolve(claim.evidence_id))
        self.assertEqual((self.search_reads, self.blob_reads, self.model_calls),
                         (search_reads, blob_reads, model_calls))

    def test_partial_index_failure_does_not_release_any_evidence(self):
        self.fail_write = True
        with self.assertRaises(PublicationError):
            self.ingest()
        self.assertTrue(self.query.query("What is the score?").abstained)
        self.assertIsNone(self.query.resolve(self.key))
        self.assertEqual((self.search_reads, self.blob_reads), (0, 0))

    def test_unpublished_evidence_id_does_not_reach_search_or_blob(self):
        self.ingest()
        self.assertIsNone(self.query.resolve("a" * 64))
        self.assertEqual((self.search_reads, self.blob_reads), (0, 0))
