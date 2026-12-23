"""T41 expanded activation gate, all observations synthetic in unit tests."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t40_teardown import StagingRun
from t41_readiness import CHECKS, FUNCTIONS, checks_for, verify
from t41_inventory import FiveModalityStagingRun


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

    def test_five_readiness_requires_negative_admission_and_no_video_scope(self):
        start = datetime.fromisoformat(self.run.started)
        self.run = FiveModalityStagingRun.new("c41f00001", start, "a"*32, start + timedelta(hours=4))
        self.records = {k: {**self.records["private_api_ready"], "run": self.run.run_id} for k in checks_for(self.run)}
        self.records["function_names_verified"]["functions"] = sorted(FUNCTIONS)
        row = self.records["video_parked_verified"]
        row.update(function_blob_formats="pdf,txt,wav,png", api_blob_formats="pdf,txt,wav,png",
                   video_provider_count=0, video_storage_count=0, video_provider_config_absent=True,
                   mp4_upload_http=415, mp4_error_code="unsupported_video", mp4_job_count=0, mp4_blob_count=0,
                   mp4_event_count=0)
        self.assertTrue(self.check())
        # Guard direct callers too: a forged 95-minute record is not ready.
        from dataclasses import replace
        original = self.run
        self.run = replace(original, cleanup=(datetime.fromisoformat(original.expires) - timedelta(minutes=95)).isoformat())
        with self.assertRaisesRegex(ValueError, "insufficient time"):
            self.check()
        self.run = original
        for field, value in (("function_blob_formats", "pdf,txt,wav,png,mp4"), ("mp4_upload_http", 200),
                             ("mp4_event_count", 1), ("mp4_error_code", "validation_error"),
                             ("video_provider_count", 1)):
            with self.subTest(field=field):
                old = row[field]; row[field] = value
                with self.assertRaisesRegex(ValueError, "video is disabled"):
                    self.check()
                row[field] = old
        self.records["private_video_indexer_verified"] = row
        with self.assertRaisesRegex(ValueError, "readiness checks"):
            self.check()
