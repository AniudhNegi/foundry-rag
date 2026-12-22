from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint  # noqa: E402
from t40_inventory import inventory  # noqa: E402
from t40_launch_gate import foundation_ready  # noqa: E402
from t40_teardown import StagingRun, prepared_runtime_ids  # noqa: E402


class TestT40LaunchGate(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 20, 6, tzinfo=timezone.utc)
        self.now = start + timedelta(minutes=2)
        self.run = StagingRun.new("synthetic40", start, "a" * 32, start + timedelta(hours=2),
                                  cleanup_after=timedelta(hours=2))
        self.manifest = inventory(self.run, "5b55257f-3868-4b63-a7b0-e395df4dca09")
        self.pin = fingerprint(self.manifest)
        self.commit = "1" * 40
        prepared = prepared_runtime_ids(self.run)
        repo = {"id": 1499772511}
        self.evidence = {
            "ci": {"name": "Foundry CI", "head_sha": self.commit, "head_repository": repo,
                   "status": "completed", "conclusion": "success"},
            "cost": {"currency": "INR", "observed_at": start.isoformat(),
                     "posted": "909.51", "additional_reserve": "500",
                     "estimated_run_total": "950", "prior_tax_reserve": "300"},
            "preview": {"commit": self.commit, "manifest_sha256": self.pin,
                        "observed_at": start.isoformat(), "result": {"status": "Succeeded", "changes": [
                            {"resourceId": row["id"],
                             "changeType": "NoChange" if row["id"].casefold() in prepared else "Create"}
                            for row in self.manifest["stages"]["foundation"]
                        ]}},
            "teardown": {"name": "T40 protected staging teardown", "head_sha": self.commit,
                         "head_branch": "main", "head_repository": repo, "status": "in_progress",
                         "run_attempt": 1, "actor": {"login": "github-actions[bot]"}, "id": 123},
            "approvals": [{"state": "approved", "user": {"id": 69972736},
                           "environments": [{"id": 45, "name": "t40-private-teardown"}]}],
            "environment_id": 45,
            "armed": {"manifest_sha256": self.pin, "run_id": self.run.run_id,
                      "cleanup": self.run.cleanup, "expires": self.run.expires, "runner": "123"},
        }

    def gate(self):
        return foundation_ready(self.manifest, self.pin, self.commit, self.evidence, self.now)

    def test_accepts_the_exact_arm_receipt(self):
        self.assertEqual(self.gate()["cleanup_run"], 123)

    def test_rejects_budget_or_stale_posted_amount(self):
        self.evidence["cost"]["posted"] = "3200.01"
        with self.assertRaisesRegex(ValueError, "budget is insufficient"):
            self.gate()
        self.evidence["cost"]["observed_at"] = (self.now - timedelta(minutes=31)).isoformat()
        with self.assertRaisesRegex(ValueError, "refresh"):
            self.gate()

    def test_rejects_an_unarmed_or_different_run(self):
        self.evidence["armed"]["manifest_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "arming receipt"):
            self.gate()

    def test_prior_taxes_and_full_allowance_must_fit_project_cap(self):
        self.evidence["cost"].update(posted="2000", additional_reserve="1500",
                                     prior_tax_reserve="500")
        self.gate()
        self.evidence["cost"]["prior_tax_reserve"] = "500.01"
        with self.assertRaisesRegex(ValueError, "budget is insufficient"):
            self.gate()

    def test_rejects_estimate_above_new_allowance(self):
        self.evidence["cost"]["estimated_run_total"] = "1000.01"
        with self.assertRaisesRegex(ValueError, "approved allowance"):
            self.gate()

    def test_rejects_old_cleanup_window(self):
        self.manifest["run"]["cleanup"] = (
            datetime.fromisoformat(self.run.started) + timedelta(hours=2, minutes=1)
        ).isoformat()
        self.pin = fingerprint(self.manifest)
        with self.assertRaisesRegex(ValueError, "two hours"):
            self.gate()

    def test_rejects_a_human_started_teardown(self):
        self.evidence["teardown"]["actor"]["login"] = "AniudhNegi"
        with self.assertRaisesRegex(ValueError, "not running"):
            self.gate()

    def test_rejects_wrong_approval_or_ci(self):
        self.evidence["approvals"][0]["user"]["id"] = 999
        with self.assertRaisesRegex(ValueError, "owner"):
            self.gate()
        self.evidence["ci"]["head_sha"] = "2" * 40
        with self.assertRaisesRegex(ValueError, "Foundry CI"):
            self.gate()
