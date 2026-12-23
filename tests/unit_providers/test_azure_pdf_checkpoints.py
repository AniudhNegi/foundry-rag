"""Offline Azure SDK contract checks for immutable PDF checkpoints."""

from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

from foundry_rag.azure_blob import BlobError
from foundry_rag.azure_pdf_checkpoints import AzurePdfCheckpointStore, job_scope
from foundry_rag.contracts import Modality, SourceVersion
from foundry_rag.pdf_ingestion import extract_pdf
from pdf_browser_fixture import make_pdf


class MemoryBlobService:
    def __init__(self):
        self.history = {}
        self.calls = []

    def get_blob_client(self, container, name, *, version_id):
        assert container == "derived"
        self.calls.append((name, version_id))
        history = self.history

        def get():
            try:
                versions = history[name]
                result = versions[version_id] if version_id else list(versions.values())[-1]
                return deepcopy(result)
            except KeyError:
                raise ResourceNotFoundError() from None

        def upload(data, *, overwrite, timeout, metadata):
            assert overwrite is False and timeout == 15
            if name in history:
                raise ResourceExistsError()
            version = "2026-12-18T04:31:00.0000000Z"
            etag = '"patch001"'
            props = SimpleNamespace(version_id=version, etag=etag, metadata=metadata, size=len(data))
            history[name] = {version: (props, data)}
            return {"version_id": version, "etag": etag}

        def download(*, offset, length, max_concurrency, timeout, etag, match_condition):
            assert offset == 0 and max_concurrency == 1 and timeout == 15
            assert version_id is not None and match_condition == MatchConditions.IfNotModified
            props, data = get()
            assert props.etag == etag and length == len(data) + 1
            return SimpleNamespace(properties=props, readall=lambda: data)

        return SimpleNamespace(get_blob_properties=lambda **kw: get()[0],
                               upload_blob=upload, download_blob=download)


class AzureCheckpointTests(TestCase):
    def setUp(self):
        self.blobs = MemoryBlobService()
        self.source = SourceVersion("t", "src", "v1", "p", Modality.PDF)
        self.job = dict(collection="c", account="fixture", name="a.pdf", etag="opaque",
                        pipeline="v1", id="a" * 64)
        self.scope = job_scope(self.source, self.job)
        self.store = AzurePdfCheckpointStore(self.blobs, self.scope)

    def test_exact_versions_and_first_writer_wins(self):
        pages = [[1, "a"], [2, "b"]]
        self.assertIsNone(self.store.find(1, 2))
        pin = self.store.save(1, 2, pages)
        self.assertEqual(self.store.find(1, 2), pin)
        self.assertEqual(self.store.save(1, 2, pages), pin)
        with self.assertRaises(BlobError):
            self.store.save(1, 2, [[1, "different"], [2, "b"]])

        path, versions = next(iter(self.blobs.history.items()))
        props, raw = versions[pin.version]
        bad_props = deepcopy(props)
        bad_props.version_id = "2026-12-18T04:31:01.0000000Z"
        bad_data = raw.replace(b'"a"', b'"z"')
        bad_props.metadata = {"sha256": sha256(bad_data).hexdigest()}
        versions[bad_props.version_id] = (bad_props, bad_data)
        self.assertEqual(self.store.read(pin), pages)
        self.assertEqual(self.blobs.calls[-1], (path, pin.version))
        versions[pin.version] = (props, bad_data)
        with self.assertRaises(BlobError):
            self.store.read(pin)

    def test_isolation_replay_and_equivalent_chunks(self):
        first = extract_pdf(make_pdf("PDF evidence"), self.source, checkpoint_store=self.store)
        self.assertEqual(first, extract_pdf(make_pdf("PDF evidence"), self.source))
        self.assertEqual(first, extract_pdf(make_pdf("PDF evidence"), self.source,
                                            checkpoint_store=self.store))
        self.assertEqual(len(self.blobs.history), 1)
        for override in (dict(collection="other"), dict(etag="changed"), dict(pipeline="v2")):
            other = AzurePdfCheckpointStore(self.blobs, job_scope(self.source, {**self.job, **override}))
            self.assertIsNone(other.find(1, 2))
            with self.assertRaises(BlobError):
                other.read(self.store.find(1, 2))
        with self.assertRaises(ValueError):
            self.store.save(1, 2, [[2, "wrong"], [1, "order"]])

    def test_pinned_azure_sdk_over_loopback_http(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread
        from urllib.parse import parse_qs, urlsplit

        from azure.storage.blob import BlobServiceClient

        saved = {}
        version = "2026-12-18T04:31:00.0000000Z"
        etag = '"test001"'

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def write_headers(self, status, size=0):
                self.send_response(status)
                self.send_header("Content-Length", str(size))
                self.send_header("x-ms-version-id", version)
                self.send_header("ETag", etag)

            def do_PUT(self):
                if self.headers.get("If-None-Match") != "*":
                    self.send_error(400)
                    return
                saved["data"] = self.rfile.read(int(self.headers["Content-Length"]))
                saved["sha256"] = self.headers["x-ms-meta-sha256"]
                self.write_headers(201)
                self.end_headers()

            def do_HEAD(self):
                if not saved:
                    self.send_error(404)
                    return
                self.write_headers(200, len(saved["data"]))
                self.send_header("x-ms-blob-type", "BlockBlob")
                self.send_header("x-ms-meta-sha256", saved["sha256"])
                self.end_headers()

            def do_GET(self):
                query = parse_qs(urlsplit(self.path).query)
                if query.get("versionid") != [version] or self.headers.get("If-Match") != etag:
                    self.send_error(412)
                    return
                raw = saved["data"]
                self.write_headers(206, len(raw))
                self.send_header("Content-Range", f"bytes 0-{len(raw) - 1}/{len(raw)}")
                self.send_header("x-ms-blob-type", "BlockBlob")
                self.end_headers()
                self.wfile.write(raw)

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with BlobServiceClient(f"http://127.0.0.1:{server.server_port}", retry_total=0) as sdk:
                    store = AzurePdfCheckpointStore(sdk, self.scope)
                    pages = [[1, "Evidence"], [2, "Other evidence"]]
                    self.assertIsNone(store.find(1, 2))
                    pin = store.save(1, 2, pages)
                    self.assertEqual(store.find(1, 2), pin)
                    self.assertEqual(store.read(pin), pages)
            finally:
                server.shutdown()
                thread.join(timeout=5)
