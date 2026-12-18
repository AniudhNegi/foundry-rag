"""Offline replay, retry, checkpoint corruption and actual process interruption checks."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject, DictionaryObject, NameObject,
)

from foundry_rag.pdf_checkpoints import LocalArtifacts, orchestrate, retry_delay


def fixture(path, count=17):
    writer = PdfWriter()
    for number in range(1, count + 1):
        page = writer.add_blank_page(width=400, height=500)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        contents = DecodedStreamObject()
        contents.set_data(f"BT /F1 12 Tf 50 400 Td (Evidence page {number}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(contents)
    writer.write(path)
    key = sha256(path.read_bytes()).hexdigest()
    path.rename(path.with_name(key + ".pdf"))
    return key


class Clockwork:
    """Exercise the replayable generator without external calls or sleeping."""

    current_utc_datetime = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __init__(self, key):
        self.key = key

    def get_input(self):
        return {"document": self.key}

    def call_activity(self, name, payload):
        return name, payload

    def create_timer(self, time):
        return time

    def task_all(self, tasks):
        return tasks


class CheckpointTests(unittest.TestCase):
    def test_process_death_preserves_completed_ranges_and_physical_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = fixture(Path(tmp) / "sample.pdf")
            artifacts = LocalArtifacts(tmp)
            runner = """import os, sys
from foundry_rag.pdf_checkpoints import LocalArtifacts
store = LocalArtifacts(sys.argv[1])
key = sys.argv[2]
store.extract(key, 1, 8)
store.extract(key, 9, 16, extract_page=lambda page: os._exit(79))
"""
            result = subprocess.run([sys.executable, "-c", runner, tmp, key], timeout=10, check=False)
            self.assertEqual(result.returncode, 79)
            self.assertTrue(artifacts.path(key, 1, 8).exists())
            self.assertFalse(artifacts.path(key, 9, 16).exists())

            def should_not_extract(page):
                self.fail("restart must reuse the saved range")

            artifacts.extract(key, 1, 8, extract_page=should_not_extract)
            artifacts.extract(key, 9, 16)
            with self.assertRaises(FileNotFoundError):
                artifacts.verify(key, 17)
            artifacts.extract(key, 17, 17)
            verified = artifacts.verify(key, 17)
            self.assertEqual(verified["state"], "extracted")
            self.assertEqual(verified["pages"], 17)
            self.assertEqual(artifacts.read(key, 9, 16)[0], [9, "Evidence page 9"])
            self.assertEqual(artifacts.read(key, 17, 17)[0], [17, "Evidence page 17"])
            artifacts.path(key, 9, 16).write_text(
                artifacts.path(key, 9, 16).read_text().replace("Evidence page 9", "Other evidence")
            )
            with self.assertRaises(ValueError):
                artifacts.verify(key, 17)

    def test_retry_does_not_repeat_successful_ranges(self):
        key = "a" * 64
        ctx = Clockwork(key)
        run = orchestrate(ctx)
        self.assertEqual(next(run), ("t23_inspect", key))
        self.assertEqual(run.send(17), [
            ("t23_extract", [key, 1, 8]), ("t23_extract", [key, 9, 16]),
            ("t23_extract", [key, 17, 17]),
        ])
        wake = run.send([{"state": "saved"}, {"state": "transient", "retry_after": 15},
                         {"state": "saved"}])
        self.assertEqual((wake - ctx.current_utc_datetime).total_seconds(), 15)
        self.assertEqual(run.send(None), [("t23_extract", [key, 9, 16])])
        self.assertEqual(run.send([{"state": "saved"}]), ("t23_verify", [key, 17]))
        with self.assertRaises(StopIteration) as result:
            run.send({"state": "extracted"})
        self.assertEqual(result.exception.value, {"state": "extracted"})

    def test_retry_budget_and_replay_safe_jitter(self):
        key = "b" * 64
        self.assertEqual(retry_delay(key, 1, 2, 0), retry_delay(key, 1, 2, 0))
        self.assertNotEqual(retry_delay(key, 1, 2, 0), retry_delay(key, 9, 2, 0))
        self.assertIsNone(retry_delay(key, 1, 0, 61))
        run = orchestrate(Clockwork(key))
        next(run)
        run.send(8)
        for _ in range(3):
            self.assertIsInstance(run.send([{"state": "transient", "retry_after": 0}]), datetime)
            self.assertEqual(run.send(None), [("t23_extract", [key, 1, 8])])
        with self.assertRaises(StopIteration) as result:
            run.send([{"state": "transient", "retry_after": 0}])
        self.assertEqual(result.exception.value["reason"], "retry_budget")

    def test_worker_failure_retries_only_current_group(self):
        key = "c" * 64
        run = orchestrate(Clockwork(key))
        next(run)
        run.send(32)
        self.assertEqual(run.send([{"state": "saved"}] * 3),
                         [("t23_extract", [key, 25, 32])])
        self.assertIsInstance(run.throw(RuntimeError("worker exited")), datetime)
        self.assertEqual(run.send(None), [("t23_extract", [key, 25, 32])])
        self.assertEqual(run.send([{"state": "saved"}]), ("t23_verify", [key, 32]))
