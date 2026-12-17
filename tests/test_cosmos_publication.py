"""Synthetic publication with a strong Cosmos read and a conditional replacement."""

from dataclasses import replace
import json
import unittest
from urllib.parse import unquote

from foundry_rag.azure_blob import BlobSlice
from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.cosmos_publication import CatalogError, CosmosPublicationCatalog
from foundry_rag.publication import PublicationError, publish


class FakeCosmos:
    def __init__(self):
        self.records = {}
        self.generation = 0
        self.before_replace = None

    def request(self, method, url, headers, data):
        if unquote(headers["Authorization"]) != "type=aad&ver=1.0&sig=fixture":
            raise AssertionError("wrong authorization")
        key, = json.loads(headers["x-ms-documentdb-partitionkey"])
        target = "/dbs/foundry-operations/colls/publication/docs"
        path = target + (f"/{key}" if method != "POST" else "")
        if url != "https://example.documents.azure.com" + path:
            raise AssertionError("wrong publication route")
        if method == "GET":
            if headers["x-ms-consistency-level"] != "Strong":
                raise AssertionError("authorization requires a strong read")
            return (200, self.records[key].copy()) if key in self.records else (404, None)
        if method == "PUT" and self.before_replace is not None:
            before = self.before_replace
            self.before_replace = None
            before()
        if method == "PUT" and (key not in self.records or
                                headers.get("If-Match") != self.records[key]["_etag"]):
            return 412, None
        if method == "POST" and key in self.records:
            return 409, None
        row = json.loads(data)
        if row["id"] != key or row["sourceKey"] != key:
            raise AssertionError("wrong partition")
        self.generation += 1
        row["_etag"] = f'"v{self.generation}"'
        self.records[key] = row
        return (201 if method == "POST" else 200), row.copy()


class SyntheticIndex:
    def __init__(self):
        self.ids = set()
        self.fail = False

    def present_ids(self, source_key, embedding_version):
        return self.ids.copy()

    def upsert(self, rows):
        if self.fail:
            return {row.chunk.key: False for row in rows}
        self.ids.update(row.chunk.key for row in rows)
        return {row.chunk.key: True for row in rows}


class CosmosPublicationTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeCosmos()
        self.catalog = CosmosPublicationCatalog("https://example.documents.azure.com",
                                                "tenant", "source", lambda: "fixture",
                                                request=self.transport.request)
        self.source = SourceVersion("tenant", "source", "v1", "acl", Modality.PDF)

    def prepare(self, source):
        cite = Citation(source, page=2)
        chunk = Chunk(cite, 0, "fixture evidence", "e1", "c1")
        target = BlobSlice(cite.key, "derived", f"{source.version}/preview",
                           "2026-12-17T08:00:00.1234567Z", '"0x1"', 0, 10)
        return self.catalog.candidate(source, [chunk], [target]), chunk, target

    def publish(self, source, candidate, chunk, etag, index=None):
        return publish(source, [chunk], embed=lambda _: [[0.1, 0.2]], index=index or SyntheticIndex(),
                       publication=candidate, expected_revision=etag, dimensions=2, batch_size=2,
                       embedding_version="embedding-v1")

    def test_partial_write_preserves_active_version_and_preview_then_replay_switches_both(self):
        rev = self.catalog.stage(self.source, None)
        candidate, chunk, first = self.prepare(self.source)
        self.publish(self.source, candidate, chunk, rev)
        self.assertEqual(self.catalog.active_source(), replace(self.source, state=SourceState.ACTIVE))
        self.assertEqual(self.catalog.lookup_preview(chunk.citation), first)

        newer = replace(self.source, version="v2")
        rev = self.catalog.stage(newer, self.catalog.revision())
        cand2, chunk2, second = self.prepare(newer)
        index = SyntheticIndex()
        index.fail = True
        with self.assertRaises(PublicationError):
            self.publish(newer, cand2, chunk2, rev, index)
        self.assertEqual(self.catalog.lookup_preview(chunk.citation), first)
        self.assertIsNone(self.catalog.lookup_preview(chunk2.citation))
        index.fail = False
        self.publish(newer, cand2, chunk2, rev, index)
        self.assertIsNone(self.catalog.lookup_preview(chunk.citation))
        self.assertEqual(self.catalog.lookup_preview(chunk2.citation), second)

    def test_concurrent_revocation_rolls_back_activation(self):
        rev = self.catalog.stage(self.source, None)
        candidate, chunk, _ = self.prepare(self.source)
        self.transport.before_replace = lambda: self.assertTrue(self.catalog.revoke(rev))
        with self.assertRaises(PublicationError):
            self.publish(self.source, candidate, chunk, rev)
        self.assertIsNone(self.catalog.active_source())
        self.assertIsNone(self.catalog.lookup_preview(chunk.citation))
        self.assertIsNone(self.catalog.stage(self.source, self.catalog.revision()))

    def test_stale_worker_and_cross_tenant_are_rejected(self):
        rev = self.catalog.stage(self.source, None)
        candidate, chunk, target = self.prepare(self.source)
        new = replace(self.source, version="v2")
        self.assertIsNotNone(self.catalog.stage(new, rev))
        with self.assertRaises(PublicationError):
            self.publish(self.source, candidate, chunk, rev)
        with self.assertRaises(ValueError):
            self.catalog.stage(replace(self.source, tenant_id="elsewhere"), None)
        with self.assertRaises(ValueError):
            self.catalog.candidate(self.source, [chunk], [replace(target, citation_key="a" * 64)])

    def test_revocation_before_first_publish_prevents_deferred_staging(self):
        self.assertTrue(self.catalog.revoke(None))
        self.assertIsNone(self.catalog.stage(self.source, None))
        self.assertIsNone(self.catalog.stage(self.source, self.catalog.revision()))

    def test_corrupt_locator_is_never_returned(self):
        rev = self.catalog.stage(self.source, None)
        candidate, chunk, _ = self.prepare(self.source)
        self.publish(self.source, candidate, chunk, rev)
        target = self.transport.records[self.catalog.key]["active"]["previews"][chunk.citation.key]
        target["citation_key"] = "a" * 64
        with self.assertRaises(CatalogError):
            self.catalog.lookup_preview(chunk.citation)
