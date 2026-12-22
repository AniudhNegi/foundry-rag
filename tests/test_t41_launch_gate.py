from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint
from t40_teardown import StagingRun
from t41_inventory import inventory
from t41_launch_gate import ACCESS, verify_stage


class TestT41LaunchGate(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.run = StagingRun.new("localt41", start, "a"*32, start + timedelta(hours=2),
                                  cleanup_after=timedelta(hours=2, minutes=30))
        self.manifest = inventory(self.run, "5b55257f-3868-4b63-a7b0-e395df4dca09")
        self.pin = fingerprint(self.manifest)
        self.commit = "f"*40
        self.now = start + timedelta(minutes=10)
        binding = {"run": self.run.run_id, "commit": self.commit, "manifest_sha256": self.pin,
                   "observed_at": start.isoformat()}
        self.evidence = {
            "ci": {"head_sha": self.commit, "head_repository":{"id":1499772511},
                   "name":"Foundry CI", "status":"completed", "conclusion":"success"},
            "cost": {"currency":"INR", "observed_at": start.isoformat(), "posted":"2000",
                     "unsettled_reserve":"1000", "prior_tax_reserve":"500",
                     "estimated_total_with_tax":"950", "unposted_usage_accounted_for":True},
            "approval": {**binding, "approved_by":69972736, "synthetic_only":True,
                         "single_run":True, "maximum_total_inr":"1000"},
            "teardown":{"head_sha":self.commit, "head_branch":"main", "head_repository":{"id":1499772511},
                        "name":"T41 protected staging teardown", "status":"in_progress", "run_attempt":1,
                        "actor":{"login":"github-actions[bot]"}, "id":1234},
            "approvals":[{"state":"approved", "user":{"id":69972736},
                          "environments":[{"id":42, "name":"t41-private-teardown"}]}],
            "environment_id":42,
            "armed":{"manifest_sha256":self.pin, "run_id":self.run.run_id, "cleanup":self.run.cleanup,
                     "expires":self.run.expires, "runner":"1234"},
            "access":{k:{**binding,"passed":True,"receipt_sha256":"c"*64} for k in ACCESS},
            "preview":{**binding,"stage":"providers","result":{"status":"Succeeded","changes":[
                {"resourceId":r["id"],"changeType":"Create"} for r in self.manifest["stages"]["providers"]]}}
        }

    def check(self):
        return verify_stage(self.manifest, self.pin, self.commit, "providers", self.evidence, self.now)

    def test_accepts_bound_proof_only(self):
        self.assertEqual(self.check()["stage"], "providers")
        self.evidence["approval"]["single_run"]=False
        with self.assertRaisesRegex(ValueError, "one-time"):
            self.check()

    def test_budget_accounts_for_unposted_previous_work(self):
        self.evidence["cost"]["unsettled_reserve"]="2001"
        with self.assertRaisesRegex(ValueError, "budget"):
            self.check()

    def test_scope_and_unknown_resource_fail_closed(self):
        del self.evidence["access"]["exact_key_vault_access_cleanup_armed"]
        with self.assertRaisesRegex(ValueError, "scope"):
            self.check()
        # Restore valid evidence and then change inventory.
        self.setUp()
        self.evidence["preview"]["result"]["changes"].append({"resourceId":"/unknown", "changeType":"Create"})
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            self.check()
