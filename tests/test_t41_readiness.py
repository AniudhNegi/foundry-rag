"""T41 expanded activation gate, all observations synthetic in unit tests."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t40_teardown import StagingRun
from t41_readiness import CHECKS, FUNCTIONS, verify


class TestT41Readiness(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.run = StagingRun.new("localt41", start, "a" * 32, start + timedelta(hours=2),
                                  cleanup_after=timedelta(hours=2, minutes=30))
        self.now = start + timedelta(minutes=40)
        self.pins = dict(manifest_pin="a" * 64, commit="b" * 40,
                         release_pin="c" * 64, fixture_pin="d" * 64)
        self.records = {name: dict(run=self.run.run_id, manifest_sha256="a" * 64,
                                  commit="b" * 40, release_sha256="c" * 64,
                                  fixture_sha256="d" * 64, passed=True,
                                  evidence_kind="authenticated-live-readback",
                                  observed_at=start.isoformat()) for name in CHECKS}
        self.records["function_names_verified"]["functions"] = sorted(FUNCTIONS)

    def check(self):
        return verify(run=self.run, observations=self.records, now=self.now, **self.pins)

    def test_exact_current_readbacks(self):
        self.assertTrue(self.check())
        self.records["private_video_indexer_verified"]["evidence_kind"] = "local-mock"
        with self.assertRaisesRegex(ValueError, "invalid T41 readiness"):
            self.check()

    def test_blocks_cross_run_and_missing_recovery(self):
        self.records["private_speech_verified"]["run"] = "different"
        with self.assertRaises(ValueError):
            self.check()
        self.records["private_speech_verified"]["run"] = self.run.run_id
        del self.records["recovery_network_verified"]
        with self.assertRaises(ValueError):
            self.check()

    def test_blocks_wrong_function_inventory_and_late_activation(self):
        self.records["function_names_verified"]["functions"] = ["t23_queue"]
        with self.assertRaisesRegex(ValueError, "function inventory"):
            self.check()
        self.records["function_names_verified"]["functions"] = sorted(FUNCTIONS)
        self.now = datetime.fromisoformat(self.run.cleanup) - timedelta(minutes=14)
        with self.assertRaisesRegex(ValueError, "insufficient time"):
            self.check()
