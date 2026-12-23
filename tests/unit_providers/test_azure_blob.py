from dataclasses import replace
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from foundry_rag.azure_blob import AzureBlob, BlobError, BlobSlice, resolve_blob_preview
from foundry_rag.contracts import Chunk, Citation, Modality, SourceState, SourceVersion
from foundry_rag.retrieval import Scope


class AzureBlobTests(TestCase):
    source = SourceVersion("tenant", "t", "v1", "owner", Modality.PDF, SourceState.ACTIVE)
    cite = Citation(source, page=3)
    chunk = Chunk(cite, 0, "example", "fixture", "v1")
    scope = Scope("tenant", (source,))
    slice = BlobSlice(cite.key, "derived", "page folder/view#3?.txt",
                      "2026-12-17T08:00:00.1234567Z", '"0x123"', 2, 5)
    endpoint = "https://devdemo.blob.core.windows.net"

    def test_pins_the_version_and_checks_shifted_ranges(self):
        def get(url, headers, length):
            parsed = urlsplit(url)
            self.assertEqual(parsed.hostname, "devdemo.blob.core.windows.net")
            self.assertEqual(parsed.path, "/derived/page%20folder/view%233%3F.txt")
            self.assertEqual(parse_qs(parsed.query), {"versionid": [self.slice.version_id]})
            self.assertEqual(headers["If-Match"], self.slice.etag)
            self.assertEqual(headers["x-ms-range"], "bytes=2-6")
            self.assertEqual(length, 5)
            return 206, {"ETag": self.slice.etag, "Content-Range": "bytes 2-6/12"}, b"quote"

        client = AzureBlob(self.endpoint, frozenset({"derived"}), lambda: "fake", get=get)
        result = resolve_blob_preview(self.chunk.key, authorize=lambda: self.scope,
                                      find_metadata=lambda key: self.chunk,
                                      lookup_blob=lambda citation: self.slice, blob=client)
        self.assertEqual(result, b"quote")

    def test_mismatched_response_rejected(self):
        good = {"ETag": self.slice.etag, "Content-Range": "bytes 2-6/12"}
        for status, headers, data in (
            (200, good, b"quote"),
            (206, dict(good, ETag='"new"'), b"quote"),
            (206, dict(good, **{"Content-Range": "bytes 3-7/12"}), b"quote"),
            (206, dict(good, **{"x-ms-version-id": "wrong"}), b"quote"),
            (206, good, b"shorter"),
        ):
            with self.subTest(headers=headers, status=status), self.assertRaises(BlobError):
                client = AzureBlob(self.endpoint, frozenset({"derived"}), lambda: "fake",
                                   get=lambda *a: (status, headers, data))
                client.read(self.slice)

    def test_deny_before_path_lookup_and_recheck_after_byte_read(self):
        client = AzureBlob(self.endpoint, frozenset({"derived"}), lambda: "fake",
                           get=lambda *a: (206, {"ETag": self.slice.etag,
                                                "Content-Range": "bytes 2-6/12"}, b"quote"))
        empty = Scope("tenant", ())
        opts = {"find_metadata": lambda key: self.chunk, "blob": client}
        denied = resolve_blob_preview(self.chunk.key, authorize=lambda: empty, **opts,
                                      lookup_blob=lambda cite: self.fail("should not look up bytes"))
        self.assertIsNone(denied)
        snapshots = iter((self.scope, empty))
        revoked = resolve_blob_preview(self.chunk.key, authorize=lambda: next(snapshots), **opts,
                                       lookup_blob=lambda cite: self.slice)
        self.assertIsNone(revoked)

    def test_citation_binding_and_container_allowlist(self):
        client = AzureBlob(self.endpoint, frozenset({"derived"}), lambda: self.fail("no token"))
        target = replace(self.slice, citation_key=Citation(self.source, page=4).key)
        self.assertIsNone(resolve_blob_preview(
            self.chunk.key, authorize=lambda: self.scope, find_metadata=lambda key: self.chunk,
            lookup_blob=lambda cite: target, blob=client,
        ))
        with self.assertRaises(BlobError):
            client.read(replace(self.slice, container="inputs"))
        with self.assertRaises(ValueError):
            replace(self.slice, name="folder/../somewhere")
        with self.assertRaises(ValueError):
            replace(self.slice, length=65537)
