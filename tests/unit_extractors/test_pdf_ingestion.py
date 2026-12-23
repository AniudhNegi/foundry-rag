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

    def run_job(self, *, checkpoints_for=None, publish=None, **changes):
        return publish_uploaded_pdf({**self.job, **changes}, self.entry,
                                    blobs=SimpleNamespace(account_name="fixture", get_blob_client=self.client),
                                    catalog_for=lambda _: SimpleNamespace(active_source=lambda: self.active),
                                    publish=publish or self.publish, checkpoints_for=checkpoints_for)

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

    def test_retries_publication_using_previously_verified_pages(self):
        from foundry_rag.azure_pdf_checkpoints import AzurePdfCheckpointStore, job_scope
        from unit_providers.test_azure_pdf_checkpoints import MemoryBlobService

        derived = MemoryBlobService()

        def checkpoint(source, job):
            return AzurePdfCheckpointStore(derived, job_scope(source, job))

        def fail(*args):
            raise RuntimeError("publication interrupted")

        with self.assertRaises(ValueError):
            self.run_job(checkpoints_for=checkpoint, policy="wrong")
        self.assertFalse(derived.calls)
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.run_job(checkpoints_for=checkpoint, publish=fail)
        self.assertIsNone(self.active)
        self.assertEqual(len(derived.history), 1)

        from unittest.mock import patch
        with patch("pypdf._page.PageObject.extract_text", side_effect=AssertionError(
                   "replay must not extract saved pages")):
            self.assertEqual(self.run_job(checkpoints_for=checkpoint), "published")
        self.assertTrue(any(chunk.citation.page == 2 and "1.29" in chunk.text
                            for chunk in self.publishes[0]))

    def test_only_exact_recovery_target_opts_into_visibility_poll(self):
        from unittest.mock import patch
        from foundry_rag.pdf_ingestion import private_pdf_processor
        common = {
            "FOUNDRY_COSMOS_ENDPOINT": "https://fdrt40-c41local1.documents.azure.com",
            "FOUNDRY_SEARCH_ENDPOINT": "https://fdrt40-c41local1.search.windows.net",
            "FOUNDRY_BLOB_ENDPOINT": "https://fdrt40c41local1.blob.core.windows.net",
            "FOUNDRY_SEARCH_INDEX": "synthetic-t22",
            "FOUNDRY_EMBEDDING_VERSION": "text-embedding-3-small",
            "FOUNDRY_OPENAI_ENDPOINT": "https://fixture.openai.azure.com",
            "FOUNDRY_EMBEDDING_DEPLOYMENT": "foundry-rag-embedding-dev",
            "FOUNDRY_ANSWER_DEPLOYMENT": "foundry-rag-answer-dev",
        }
        def invoke(settings, database):
            access = SimpleNamespace(endpoint=common["FOUNDRY_COSMOS_ENDPOINT"], database=database)
            return private_pdf_processor(settings, object(), access, token_for=lambda _:lambda:"fixture-token")
        with patch("foundry_rag.pdf_ingestion.AzureSearchPublisher") as factory:
            self.assertTrue(callable(invoke(common, "foundry-operations")))
            self.assertEqual(factory.call_args.kwargs["visibility_delays"], ())
            scope = {**common, "FOUNDRY_COSMOS_DATABASE":"foundry-recovery-c41local1",
                     "FOUNDRY_T43_RECOVERY_RUN":"c41local1", "FOUNDRY_SEARCH_INDEX":"synthetic-t43-c41local1"}
            self.assertTrue(callable(invoke(scope, "foundry-recovery-c41local1")))
            self.assertEqual(factory.call_args.kwargs["visibility_delays"], (1,2,4,8,15))
            with self.assertRaises(ValueError):
                invoke(common, "foundry-recovery-c41local1")
