"""Synthetic fixtures for the T23 Functions/Service Bus integration probe only."""

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from time import time
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

from foundry_rag.azure_models import _post_json
from foundry_rag.providers.azure_pdf_checkpoints import AzurePdfCheckpointStore, job_scope
from foundry_rag.blob_ingress import CosmosIngressStore, Enrollment
from foundry_rag.pdf_ingestion import publish_uploaded_pdf
from foundry_rag.catalog.source_access import CosmosSourceAccess
from test_blob_ingress import LocalCosmos
from test_pdf_checkpoints import fixture

TENANT = "11111111-1111-1111-1111-111111111111"
ENTRY = Enrollment(TENANT, "guides", "fixture/", "reader")
NAME = ENTRY.prefix + "a" * 32 + ".pdf"
ETAG = '"fixture2026"'
VERSION = "2026-12-18T04:31:00.0000000Z"
URL = "https://fixture.blob.core.windows.net/inputs"


def root():
    return Path(os.environ["T23_FIXTURE_ROOT"])


def database():
    return sqlite3.connect(root() / "acceptance.db", timeout=5)


def setup():
    LocalCosmos(root() / "catalog.db")
    key = fixture(root() / "sample.pdf")
    (root() / "document-key").write_text(key)
    with database() as db:
        db.executescript("""
            CREATE TABLE ranges(name TEXT PRIMARY KEY, body BLOB NOT NULL);
            CREATE TABLE attempts(id INTEGER PRIMARY KEY, moment REAL NOT NULL);
            CREATE TABLE deliveries(id INTEGER PRIMARY KEY);
            CREATE TABLE publication(key TEXT PRIMARY KEY, pages INTEGER NOT NULL);
        """)


def event():
    return {"eventType": "Microsoft.Storage.BlobCreated",
            "subject": "/blobServices/default/containers/inputs/blobs/" + NAME,
            "data": {"url": URL + "/" + NAME, "eTag": ETAG}}


class TestBlobs:
    account_name = "fixture"

    def get_container_client(self, name):
        assert name == "inputs"
        item = SimpleNamespace(name=NAME, version_id=VERSION, etag=ETAG)
        return SimpleNamespace(url=URL, list_blobs=lambda **_: [item])

    def get_blob_client(self, container, name, *, version_id=None):
        if container == "inputs":
            assert name == NAME and version_id == VERSION
            key = (root() / "document-key").read_text()
            raw = (root() / (key + ".pdf")).read_bytes()
            return SimpleNamespace(
                get_blob_properties=lambda: SimpleNamespace(
                    etag=ETAG, version_id=VERSION, size=len(raw)),
                download_blob=lambda **_: SimpleNamespace(readall=lambda: raw),
            )
        assert container == "derived"

        def read():
            with database() as db:
                row = db.execute("SELECT body FROM ranges WHERE name=?", (name,)).fetchone()
            if row is None:
                raise ResourceNotFoundError()
            raw = row[0]
            props = SimpleNamespace(version_id=VERSION, etag=ETAG, size=len(raw),
                                    metadata={"sha256": sha256(raw).hexdigest()})
            return props, raw

        def write(data, *, overwrite, metadata, **kw):
            assert overwrite is False and metadata["sha256"] == sha256(data).hexdigest()
            try:
                with database() as db:
                    db.execute("INSERT INTO ranges VALUES (?, ?)", (name, data))
            except sqlite3.IntegrityError:
                raise ResourceExistsError() from None
            return {"version_id": VERSION, "etag": ETAG}

        def download(*, etag, length, **kw):
            props, data = read()
            assert version_id == VERSION and etag == ETAG and length == len(data) + 1
            return SimpleNamespace(properties=props, readall=lambda: data)

        return SimpleNamespace(get_blob_properties=lambda **_: read()[0],
                               upload_blob=write, download_blob=download)


@contextmanager
def services():
    catalog = LocalCosmos.__new__(LocalCosmos)
    catalog.path = root() / "catalog.db"
    catalog.fail_job = False
    access = CosmosSourceAccess("https://fixture.documents.azure.com", lambda: "fixture-token",
                               request=catalog.request)
    yield TestBlobs(), access, CosmosIngressStore(access), None, {"FOUNDRY_PIPELINE_VERSION": "v1"}, (ENTRY,)


def processor_factory(settings, blobs, access, **kw):
    def process(entry, job):
        def require_active(source):
            with database() as db:
                active = db.execute("SELECT key FROM publication WHERE key=?", (source.key,)).fetchone()
            return source if active else None

        def catalog_for(source):
            return SimpleNamespace(active_source=lambda: require_active(source))

        def publish(source, chunks, catalog):
            pages = {chunk.citation.page for chunk in chunks}
            assert pages == set(range(1, 18))
            assert any(c.citation.page == 9 and "Evidence page 9" in c.text for c in chunks)
            with database() as db:
                identifier = db.execute("INSERT INTO attempts(moment) VALUES (?)", (time(),)).lastrowid
            if identifier == 1:
                # Exit the isolated activity worker after artifacts exist, before activation.
                os._exit(79)
            if identifier == 2:
                def throttle(*args, **kwargs):
                    raise HTTPError("https://fixture.invalid", 429, "synthetic",
                                    {"Retry-After": "4"}, BytesIO(b"synthetic body"))
                with patch("foundry_rag.azure_models.build_opener",
                           return_value=SimpleNamespace(open=throttle)):
                    _post_json("https://fixture.invalid", {}, "synthetic", 1)
            if identifier != 3:
                raise AssertionError("unexpected duplicate activation")
            with database() as db:
                db.execute("INSERT INTO publication VALUES (?, ?)", (source.key, len(pages)))

        return publish_uploaded_pdf(job, entry, blobs=blobs, catalog_for=catalog_for,
                                    publish=publish, checkpoints_for=lambda source, task:
                                    AzurePdfCheckpointStore(blobs, job_scope(source, task)))
    return process


def record_delivery():
    with database() as db:
        db.execute("INSERT INTO deliveries DEFAULT VALUES")


def delivered():
    with database() as db:
        return db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]


def verify():
    with database() as db:
        attempts = db.execute("SELECT moment FROM attempts ORDER BY id").fetchall()
        ranges = db.execute("SELECT COUNT(*) FROM ranges").fetchone()[0]
        publication = db.execute("SELECT pages FROM publication").fetchall()
    assert len(attempts) == 3, attempts
    assert attempts[2][0] - attempts[1][0] >= 4, attempts
    assert ranges == 3, ranges
    assert publication == [(17,)], publication
