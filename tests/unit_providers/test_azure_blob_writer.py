"""Synthetic versioned Blob write, conflict replay and reader compatibility."""

import base64
from dataclasses import replace
from email.utils import parsedate_to_datetime
import hashlib
import unittest

from foundry_rag.azure_blob import AzureBlob, BlobError, MAX_PREVIEW_BYTES
from foundry_rag.azure_blob_writer import AzureBlobWriter
from foundry_rag.contracts import Citation, Modality, SourceState, SourceVersion


class AzureBlobWriterTests(unittest.TestCase):
    endpoint = "https://devdemo.blob.core.windows.net"
    source = SourceVersion("tenant", "sample", "v2", "acl", Modality.PDF)
    citation = Citation(source, page=2)
    version = "2026-12-17T08:00:00.1234567Z"
    etag = '"0x123"'
    data = b"sample preview"

    def setUp(self):
        self.objects = {}
        self.writes = []

    def put(self, url, headers, data):
        self.writes.append(url)
        self.assertTrue(url.startswith(self.endpoint + "/derived/previews/"))
        self.assertNotIn("?", url)
        self.assertEqual(headers["Authorization"], "Bearer worker-token")
        self.assertEqual(headers["If-None-Match"], "*")
        self.assertEqual(headers["x-ms-blob-type"], "BlockBlob")
        self.assertEqual(parsedate_to_datetime(headers["x-ms-date"]).utcoffset().total_seconds(), 0)
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["Content-Length"], str(len(data)))
        checksum = base64.b64encode(hashlib.md5(data, usedforsecurity=False).digest()).decode()
        self.assertEqual(headers["Content-MD5"], checksum)
        if url in self.objects:
            return 412, {}
        self.objects[url] = data
        return 201, {"ETag": self.etag, "X-MS-Version-ID": self.version, "Content-MD5": checksum}

    def duplicate_get(self, url, headers, length):
        self.assertEqual(headers["Authorization"], "Bearer worker-token")
        self.assertEqual(length, len(self.data))
        return 200, {"etag": self.etag, "x-ms-version-id": self.version}, self.objects[url]

    def writer(self, **kwargs):
        return AzureBlobWriter(self.endpoint, "derived", lambda: "worker-token",
                               **{"put": self.put, "get": self.duplicate_get, **kwargs})

    def test_create_and_conflict_replay_return_the_same_pinned_locator(self):
        writer = self.writer()
        loc = writer.save(self.citation, self.data)
        self.assertEqual(writer.save(self.citation, self.data), loc)
        self.assertEqual(self.writes[0], self.writes[1])
        self.assertEqual(len(self.objects), 1)

        def read(url, headers, length):
            self.assertEqual(url, self.writes[0] + "?versionid=2026-12-17T08%3A00%3A00.1234567Z")
            self.assertEqual(headers["If-Match"], self.etag)
            self.assertEqual(headers["x-ms-range"], f"bytes=0-{length - 1}")
            return 206, {"Content-Range": f"bytes 0-{length - 1}/{length}",
                         "ETag": self.etag, "x-ms-version-id": self.version}, self.data

        reader = AzureBlob(self.endpoint, frozenset({"derived"}), lambda: "reader-token", get=read)
        self.assertEqual(reader.read(loc), self.data)

    def test_wrong_conflict_bytes_do_not_pin_or_overwrite_the_object(self):
        writer = self.writer()
        writer.save(self.citation, self.data)
        self.objects[self.writes[0]] = b"different data"
        with self.assertRaisesRegex(BlobError, "does not match"):
            writer.save(self.citation, self.data)
        self.assertEqual(self.objects[self.writes[0]], b"different data")

    def test_missing_version_or_invalid_checksum_cannot_produce_a_locator(self):
        def put_without_version(url, headers, data):
            return 201, {"Content-MD5": headers["Content-MD5"], "ETag": self.etag}

        with self.assertRaisesRegex(BlobError, "valid version"):
            self.writer(put=put_without_version).save(self.citation, self.data)
        with self.assertRaisesRegex(BlobError, "checksum"):
            self.writer(put=lambda *args: (201, {})).save(self.citation, self.data)

    def test_active_artifact_or_oversized_payload_does_not_request_a_token(self):
        writer = AzureBlobWriter(self.endpoint, "derived", lambda: self.fail("no access expected"))
        active = Citation(replace(self.source, state=SourceState.ACTIVE), page=2)
        with self.assertRaises(ValueError):
            writer.save(active, self.data)
        for payload in (b"", "unencoded", bytes(MAX_PREVIEW_BYTES + 1)):
            with self.subTest(payload_type=type(payload)), self.assertRaises(ValueError):
                writer.save(self.citation, payload)
