from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint  # noqa: E402
from t40_inventory import inventory  # noqa: E402
from t40_readiness import PHASES, verify_phase  # noqa: E402
from t40_teardown import StagingRun  # noqa: E402


class TestT40Readiness(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 20, 4, tzinfo=timezone.utc)
        self.run = StagingRun.new("test2020", self.start, "a" * 32, self.start + timedelta(hours=2))
        self.manifest = inventory(self.run, "5b55257f-3868-4b63-a7b0-e395df4dca09")
        self.pin = fingerprint(self.manifest)
        self.commit = "f" * 40
        self.now = self.start + timedelta(minutes=30)
        self.release = {"commit": self.commit, "package_sha256": "sha256:" + "a" * 64,
                        "scan_receipt_sha256": "sha256:" + "b" * 64,
                        "images": {k: "sha256:" + c * 64 for k, c in
                                   (("api", "c"), ("worker", "d"), ("reranker", "e"))}}
        checks = set().union(*PHASES.values())
        self.records = {k: {"run": self.run.run_id, "manifest_sha256": self.pin,
                            "commit": self.commit, "passed": True,
                            "observed_at": self.start.isoformat(), "release": self.release} for k in checks}

    def verify(self, phase):
        return verify_phase(self.manifest, self.pin, self.commit, self.release, self.records, phase, self.now)

    def test_events_need_private_health_session_and_authorized_test(self):
        self.assertTrue(self.verify("events"))
        self.records.pop("broker_session_binding_verified")
        with self.assertRaisesRegex(ValueError, "missing staging readiness"):
            self.verify("events")

    def test_cannot_reuse_wrong_release_or_cleanup_receipt(self):
        self.assertTrue(self.verify("runtime"))
        self.records["pull_only_digests_match"]["release"] = {**self.release, "commit": "e" * 40}
        with self.assertRaisesRegex(ValueError, "different artifact pins"):
            self.verify("runtime")
        self.records["cleanup_armed"]["manifest_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "does not belong"):
            self.verify("foundation")

    def test_publisher_requires_private_scm_and_acceptance_is_not_deployment(self):
        self.assertTrue(self.verify("publisher"))
        scm = self.records.pop("private_scm_ready")
        with self.assertRaisesRegex(ValueError, "private_scm_ready"):
            self.verify("publisher")
        self.records["private_scm_ready"] = scm
        self.records.pop("function_scm_succeeded")
        with self.assertRaisesRegex(ValueError, "function_scm_succeeded"):
            self.verify("function-package")

    def test_never_starts_near_teardown(self):
        self.now = self.start + timedelta(hours=2, minutes=40)
        with self.assertRaisesRegex(ValueError, "not enough time"):
            self.verify("smoke")
