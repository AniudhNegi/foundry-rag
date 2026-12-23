from hashlib import sha256
from threading import Lock
import tempfile
from pathlib import Path
import time
import unittest

from foundry_rag.t42_workload import reviewed_fixtures, run_ingestions, run_queries


class WorkloadTests(unittest.TestCase):
    def test_eight_in_flight_and_304_single_attempts(self):
        lock = Lock()
        active = peak = 0
        def request(case, timeout):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(active, peak)
            time.sleep(.01)
            with lock:
                active -= 1
            return "ok"
        rows = run_queries(request, ["synthetic answer"], deadline=time.time() + 10)
        self.assertEqual(len(rows), 304)
        self.assertEqual(peak, 8)
        self.assertEqual(len({r["ordinal"] for r in rows}), 304)
        self.assertNotIn("trace_id", rows[0])

    def test_stop_after_error_or_cutoff(self):
        rows = run_queries(lambda *_: "error", ["synthetic"], deadline=time.time() + 10)
        self.assertEqual(len(rows), 8)
        self.assertEqual(run_queries(lambda *_: self.fail(), ["synthetic"], deadline=0), [])

    def test_fixture_and_ingestion_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = []
            for i in range(30):
                path = Path(tmp) / f"fixture-{i}.txt"
                payload = f"Generated synthetic fixture {i}".encode()
                path.write_bytes(payload)
                rows.append({"file": path.name, "sha256": sha256(payload).hexdigest(),
                             "modality": "text", "bytes": len(payload), "media_ms": None,
                             "normal_size_reviewed": True})
            fixtures = reviewed_fixtures(tmp, rows)
            results = run_ingestions(fixtures, lambda item, *_: item["sha256"],
                                     lambda *_: "ready", deadline=time.time() + 10)
            self.assertEqual(len(results), 30)
            self.assertTrue(all(r["outcome"] == "ready" for r in results))
            results = run_ingestions(fixtures, lambda *_: None, lambda *_: self.fail(),
                                     deadline=time.time() + 10)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["outcome"], "error")
            rows[0]["normal_size_reviewed"] = False
            with self.assertRaises(ValueError):
                reviewed_fixtures(tmp, rows)
            rows[0]["normal_size_reviewed"] = True
            Path(tmp, rows[0]["file"]).write_bytes(b"not reviewed")
            with self.assertRaises(ValueError):
                reviewed_fixtures(tmp, rows)

    def test_structured_trace_receipts_and_duplicates(self):
        from itertools import count
        numbers = count(1)
        rows = run_queries(lambda *_: {"outcome": "ok", "trace_id": f"{next(numbers):032x}"},
                           ["synthetic"], deadline=time.time() + 10)
        self.assertEqual(len(rows), 304)
        self.assertEqual(len({r["trace_id"] for r in rows}), 304)
        duplicate = run_queries(lambda *_: {"outcome": "ok", "trace_id": "1" * 32},
                                ["synthetic"], deadline=time.time() + 10)
        self.assertEqual(len(duplicate), 8)
        self.assertGreater(sum(r["outcome"] == "error" for r in duplicate), 0)
        invalid = run_queries(lambda *_: {"outcome": "ok", "trace_id": "bad"},
                              ["synthetic"], deadline=time.time() + 10)
        self.assertTrue(all(r["outcome"] == "error" for r in invalid))
