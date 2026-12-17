"""Exercise an immutable PDF job without Azure credentials."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from azure.core import MatchConditions
from foundry_rag.blob_ingress import Enrollment, source_id
from foundry_rag.contracts import SourceState, digest
from foundry_rag.pdf_ingestion import publish_uploaded_pdf
from pdf_browser_fixture import make_pdf


class PdfIngestionTests(TestCase):
    def setUp(self):
        self.data = make_pdf("Document D score: 1.29")
        self.name = "manuals/" + "a" * 32 + ".pdf"
        self.entry = Enrollment("tenant", "guides", "manuals/", "readers")
        source = source_id("fixture", self.name)
        self.job = dict(account="fixture", container="inputs", name=self.name, tenant="tenant",
                        collection="guides", source=source, policy="readers", version="version-one",
                        etag="etag123", pipeline="v1", sourceKey=digest("source", "tenant", source),
                        id=digest(digest("tenant", source, "version-one"), "v1"))
        self.active = None
        self.fetches = 0
        self.publishes = []
        self.properties = SimpleNamespace(etag='"etag123"', version_id="version-one", size=len(self.data))

    def client(self, container, name, *, version_id):
        self.fetches += 1
        self.assertEqual((container, name, version_id), ("inputs", self.name, "version-one"))
        return SimpleNamespace(get_blob_properties=lambda: self.properties, download_blob=self.download)

    def download(self, **kwargs):
        self.assertEqual(kwargs, dict(etag='"etag123"', match_condition=MatchConditions.IfNotModified,
                                      length=len(self.data), offset=0, max_concurrency=1))
        return SimpleNamespace(readall=lambda: self.data)

    def publish(self, source, chunks, catalog):
        self.publishes.append(chunks)
        self.active = replace(source, state=SourceState.ACTIVE)

    def run_job(self, **changes):
        return publish_uploaded_pdf({**self.job, **changes}, self.entry,
                                    blobs=SimpleNamespace(account_name="fixture", get_blob_client=self.client),
                                    catalog_for=lambda _: SimpleNamespace(active_source=lambda: self.active),
                                    publish=self.publish)

    def test_extracts_and_publishes_exact_blob_version_once(self):
        self.assertEqual(self.run_job(), "published")
        self.assertEqual(self.run_job(), "already_published")
        self.assertEqual((self.fetches, len(self.publishes)), (1, 1))
        self.assertTrue(any(chunk.citation.page == 2 and "1.29" in chunk.text
                            for chunk in self.publishes[0]))

    def test_forged_scope_or_wrong_blob_metadata_do_not_publish(self):
        with self.assertRaises(ValueError):
            self.run_job(collection="other")
        self.assertEqual(self.fetches, 0)
        self.properties.version_id = "other-version"
        with self.assertRaises(ValueError):
            self.run_job()
        self.assertFalse(self.publishes)
