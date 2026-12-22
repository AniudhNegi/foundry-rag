"""Offline T23 queue, strong-read, provider and timer acceptance."""

import asyncio
from datetime import datetime, timezone
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from foundry_rag.azure_models import _post_json
from foundry_rag.blob_ingress import CosmosIngressStore, Enrollment
from foundry_rag.durable_pdf_worker import (
    PdfJobRef, dispatch, orchestrate_publication, queue_refs, run_publication,
)
from foundry_rag.provider_retry import retry_after_seconds
from test_pdf_checkpoints import Clockwork


class DurableWorkerTests(TestCase):
    def test_malformed_pdf_is_redacted_terminal_and_does_not_schedule_retry(self):
        from foundry_rag.contracts import Modality, SourceVersion
        from foundry_rag.pdf_ingestion import extract_pdf

        ref = PdfJobRef("a" * 64, "b" * 64)
        source = SourceVersion("tenant", "source", "version", "read", Modality.PDF)
        job = {"tenant": "tenant", "collection": "c", "policy": "read", "pipeline": "v1"}

        def malformed(*_):
            with self.assertLogs("pypdf", level="WARNING"):
                extract_pdf(b"%PDF-1.7\nsynthetic invalid document", source)

        def private_error(*_):
            raise ValueError("synthetic-private-filename and document contents")

        for processor in (malformed, private_error):
            with self.subTest(processor=processor.__name__):
                result = run_publication(
                    ref, store=SimpleNamespace(lookup_job=lambda *_: job),
                    entries=(Enrollment("tenant", "c", "fixture/", "read"),),
                    pipeline="v1", source_binding=lambda *_: True, processor=processor,
                )
                self.assertEqual(result, {"state": "failed", "reason": "invalid_document"})
                clock = Clockwork(ref.job_id)
                clock.get_input = ref.payload
                orchestration = orchestrate_publication(clock)
                self.assertEqual(next(orchestration), ("t23_publish_pdf", ref.payload()))
                with self.assertRaises(StopIteration) as stopped:
                    orchestration.send(result)
                self.assertEqual(stopped.exception.value, result)

    def test_queue_resolves_exact_blob_and_deduplicates_registered_job(self):
        name = "fixture/" + "b" * 32 + ".pdf"
        entry = Enrollment("tenant", "guide", "fixture/", "readers")
        base = "https://example.blob.core.windows.net/inputs"
        container = SimpleNamespace(url=base, list_blobs=lambda **_: [
            SimpleNamespace(name=name, etag='"other"', version_id="new"),
            SimpleNamespace(name=name, etag='"target"', version_id="v2"),
        ])
        blobs = SimpleNamespace(account_name="example", get_container_client=lambda _: container)
        rows = {}

        def request(method, url, headers, body):
            partition, = json.loads(headers["x-ms-documentdb-partitionkey"])
            if method == "POST":
                item = json.loads(body)
                key = url + "/" + item["id"], partition
                if key in rows:
                    return 409, None
                rows[key] = item
                return 201, item
            self.assertEqual(headers["x-ms-consistency-level"], "Strong")
            item = rows.get((url, partition))
            return (200, item) if item else (404, None)

        store = CosmosIngressStore(SimpleNamespace(endpoint="https://local",
                                                  get_token=lambda: "synthetic", request=request))
        event = {"eventType": "Microsoft.Storage.BlobCreated",
                 "subject": "/blobServices/default/containers/inputs/blobs/" + name,
                 "data": {"url": base + "/" + name, "eTag": '"target"'}}
        kwargs = {"blobs": blobs, "entries": (entry,), "store": store, "pipeline": "v1"}
        ref, = queue_refs(json.dumps([event, event]).encode(), **kwargs)
        self.assertEqual(set(ref.payload()), {"source_key", "job_id"})
        self.assertEqual(store.lookup_job(ref.source_key, ref.job_id)["version"], "v2")
        self.assertIsNone(store.lookup_job("f" * 64, ref.job_id))
        with self.assertRaises(ValueError):
            queue_refs(json.dumps({**event, "eventType": "Microsoft.Storage.BlobDeleted"}).encode(), **kwargs)

        starts = {}

        async def status(key):
            return starts.get(key)

        async def start(operation, key, payload):
            self.assertEqual(operation, "t23_durable_pdf")
            self.assertNotIn(key, starts)
            starts[key] = payload
            return key

        async def scenario():
            client = SimpleNamespace(get_status=status, start_new=start)
            await dispatch([ref, ref], client)
            await dispatch([ref], client)

        asyncio.run(scenario())
        self.assertEqual(starts, {ref.instance: ref.payload()})

    def test_real_provider_error_envelope_honors_wait_without_leaking_body(self):
        now = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
        self.assertEqual(retry_after_seconds({"Retry-After": "Fri, 18 Dec 2026 06:00:20 GMT"}, now=now), 20)
        self.assertEqual(retry_after_seconds({"Retry-After": "2", "retry-after-ms": "2100"}), 3)
        self.assertEqual(retry_after_seconds({"Retry-After": "3600"}), 61)
        self.assertEqual(retry_after_seconds({"Retry-After": "garbage"}), 0)
        entry = Enrollment("tenant", "c", "fixture/", "read")
        ref = PdfJobRef("a" * 64, "b" * 64)
        job = {"tenant": "tenant", "collection": "c", "policy": "read", "pipeline": "v1"}

        def process(*args):
            return _post_json("https://example.test", {}, "synthetic", 1)

        def provider(status, hint):
            response = HTTPError("https://example.test", status, "synthetic", {"Retry-After": hint},
                                 BytesIO(b"never persist this response"))
            return SimpleNamespace(open=lambda *args, **kwargs: (_ for _ in ()).throw(response))

        kwargs = {"store": SimpleNamespace(lookup_job=lambda *args: job),
                  "entries": (entry,), "pipeline": "v1",
                  "source_binding": lambda row, enrollment: True, "processor": process}
        with patch("foundry_rag.azure_models.build_opener", return_value=provider(429, "14")):
            transient = run_publication(ref, **kwargs)
        self.assertEqual({k: v for k, v in transient.items() if k != "not_before"},
                         {"state": "transient", "retry_after": 14})
        self.assertIsInstance(transient["not_before"], int)
        with patch("foundry_rag.azure_models.build_opener", return_value=provider(401, "14")):
            self.assertEqual(run_publication(ref, **kwargs)["reason"], "provider_rejected")
        self.assertEqual(run_publication(ref, **{**kwargs, "source_binding": lambda *_: False}),
                         {"state": "failed", "reason": "job_not_enrolled"})
        clock = Clockwork(ref.job_id)
        clock.get_input = ref.payload
        run = orchestrate_publication(clock)
        self.assertEqual(next(run), ("t23_publish_pdf", ref.payload()))
        clock.current_utc_datetime = datetime.fromtimestamp(transient["not_before"] - 15,
                                                           tz=timezone.utc)
        self.assertEqual((run.send(transient) - clock.current_utc_datetime).total_seconds(), 15)
        self.assertEqual(run.send(None), ("t23_publish_pdf", ref.payload()))
        with self.assertRaises(StopIteration) as result:
            run.send({"state": "ready"})
        self.assertEqual(result.exception.value, {"state": "ready"})


    def test_speech_throttling_obeys_the_same_durable_retry_contract(self):
        from foundry_rag.azure_speech import SpeechError
        entry = Enrollment("tenant", "c", "fixture/", "read")
        ref = PdfJobRef("a" * 64, "b" * 64)
        job = {"tenant": "tenant", "collection": "c", "policy": "read", "pipeline": "v1"}
        kwargs = {"store": SimpleNamespace(lookup_job=lambda *a: job), "entries": (entry,), "pipeline": "v1",
                  "source_binding": lambda *a: True}
        def retry(*_):
            raise SpeechError("synthetic provider throttle", status=429, retry_after=12)
        result = run_publication(ref, processor=retry, **kwargs)
        self.assertEqual((result["state"], result["retry_after"]), ("transient", 12))
        self.assertIn("not_before", result)
        def deny(*_):
            raise SpeechError("synthetic provider denied", status=403)
        self.assertEqual(run_publication(ref, processor=deny, **kwargs), {"state": "failed", "reason": "provider_rejected"})

    def test_video_poll_budget_is_separate_from_retries_and_bounded(self):
        from foundry_rag.azure_video_indexer import VideoIndexerPending
        entry = Enrollment("tenant", "c", "fixture/", "read")
        ref = PdfJobRef("a" * 64, "b" * 64)
        job = {"tenant": "tenant", "collection": "c", "policy": "read", "pipeline": "v1"}
        def pending(*_):
            raise VideoIndexerPending("poll", transient=True, retry_after=30)
        result = run_publication(ref, store=SimpleNamespace(lookup_job=lambda *a: job), entries=(entry,), pipeline="v1",
                                 source_binding=lambda *a: True, processor=pending)
        self.assertEqual(result, {"state": "provider_pending", "retry_after": 30})
        clock = Clockwork(ref.job_id)
        clock.get_input = ref.payload
        run = orchestrate_publication(clock)
        self.assertEqual(next(run), ("t23_publish_pdf", ref.payload()))
        for _ in range(12):
            self.assertEqual((run.send(result) - clock.current_utc_datetime).total_seconds(), 30)
            self.assertEqual(run.send(None), ("t23_publish_pdf", ref.payload()))
        with self.assertRaises(StopIteration) as done:
            run.send(result)
        self.assertEqual(done.exception.value, {"state": "failed", "reason": "retry_budget"})

    def test_verified_search_visibility_lag_uses_bounded_durable_retry(self):
        from foundry_rag.publication import PublicationError, PublicationNotVisible
        ref = PdfJobRef("a" * 64, "b" * 64)
        entry = Enrollment("tenant", "c", "fixture/", "read")
        job = {"tenant": "tenant", "collection": "c", "policy": "read", "pipeline": "v1"}
        args = {"store": SimpleNamespace(lookup_job=lambda *a: job),
                "entries": (entry,), "pipeline": "v1", "source_binding": lambda *a: True}

        def lag(*_):
            raise PublicationNotVisible("acknowledged but not queryable")

        hint = run_publication(ref, processor=lag, **args)
        self.assertEqual(hint["state"], "transient")
        self.assertEqual(hint["retry_after"], 3)
        self.assertIsInstance(hint["not_before"], int)

        clock = Clockwork(ref.job_id)
        clock.get_input = ref.payload
        clock.current_utc_datetime = datetime.fromtimestamp(hint["not_before"] - 3, tz=timezone.utc)
        run = orchestrate_publication(clock)
        self.assertEqual(next(run), ("t23_publish_pdf", ref.payload()))
        self.assertGreaterEqual((run.send(hint) - clock.current_utc_datetime).total_seconds(), 3)
        self.assertEqual(run.send(None), ("t23_publish_pdf", ref.payload()))

        def mismatch(*_):
            raise PublicationError("metadata mismatch")

        with self.assertRaises(PublicationError) as exc:
            run_publication(ref, processor=mismatch, **args)
        self.assertNotIsInstance(exc.exception, PublicationNotVisible)

    def test_retry_ceiling_bails_out_without_scheduling_early(self):
        ref = PdfJobRef("a" * 64, "b" * 64)
        clock = Clockwork(ref.job_id)
        clock.get_input = ref.payload
        run = orchestrate_publication(clock)
        next(run)
        with self.assertRaises(StopIteration) as result:
            run.send({"state": "transient", "retry_after": 61})
        self.assertEqual(result.exception.value["reason"], "retry_budget")
