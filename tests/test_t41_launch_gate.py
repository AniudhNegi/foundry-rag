from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint
from t40_teardown import StagingRun
from t41_inventory import CombinedStagingRun, FiveModalityStagingRun, inventory, reviewed
from t41_launch_gate import access_for, verify_stage


class TestT41LaunchGate(unittest.TestCase):
    def setUp(self):
        self.prepare()

    def prepare(self, *, combined=False, five=False):
        start = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.run = (FiveModalityStagingRun.new("c41f00001", start, "a"*32, start + timedelta(hours=2)) if five else
                    CombinedStagingRun.new("c41local1", start, "a"*32, start + timedelta(hours=2))
                    if combined else StagingRun.new("localt41", start, "a"*32, start + timedelta(hours=2),
                                                    cleanup_after=timedelta(hours=2, minutes=30)))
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
            "access":{k:{**binding,"passed":True,"receipt_sha256":"c"*64} for k in access_for(self.run)},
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

    def test_combined_window_and_budget_need_exact_approval(self):
        self.prepare(combined=True)
        self.evidence["cost"].update(posted="2542.19", unsettled_reserve="1500", prior_tax_reserve="500",
                                     estimated_total_with_tax="1800")
        self.evidence["approval"].update(maximum_total_inr="2000", project_cap_inr="7000",
                                         combined_tasks=["T41", "T42", "T43"])
        self.assertEqual(self.check()["stage"], "providers")
        receipt = self.evidence["access"].pop("disposable_vault_scope_approved")
        self.evidence["access"]["external_vault_connection_cleanup_armed"] = receipt
        with self.assertRaisesRegex(ValueError, "temporary access"):
            self.check()
        del self.evidence["access"]["external_vault_connection_cleanup_armed"]
        self.evidence["access"]["disposable_vault_scope_approved"] = receipt
        self.evidence["approval"]["maximum_total_inr"] = "2001"
        with self.assertRaisesRegex(ValueError, "combined scope"):
            self.check()
        self.evidence["approval"]["maximum_total_inr"] = "2000"
        self.evidence["cost"]["unsettled_reserve"] = "2000"
        with self.assertRaisesRegex(ValueError, "budget"):
            self.check()
        self.evidence["cost"]["unsettled_reserve"] = "1500"
        self.evidence["approval"]["combined_tasks"] = ["T41", "T42"]
        with self.assertRaisesRegex(ValueError, "combined scope"):
            self.check()

    def test_combined_expiry_never_exceeds_watchdog_and_legacy_unchanged(self):
        start = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        watch = start + timedelta(hours=2)
        with self.assertRaises(ValueError):
            CombinedStagingRun.new("c41local1", start, "a"*32, watch, expire_after=timedelta(hours=6))
        with self.assertRaises(ValueError):
            CombinedStagingRun.new("c41local1", start, "a"*32, watch, expire_after=timedelta(hours=5))
        with self.assertRaises(ValueError):
            CombinedStagingRun.new("localt41", start, "a"*32, watch)
        with self.assertRaises(ValueError):
            StagingRun.new("localt41", start, "a"*32, watch, expire_after=timedelta(hours=5))
        self.prepare(combined=True)
        found, _ = reviewed(self.manifest, self.pin)
        self.assertIsInstance(found, CombinedStagingRun)

    def test_scope_and_unknown_resource_fail_closed(self):
        del self.evidence["access"]["exact_key_vault_access_cleanup_armed"]
        with self.assertRaisesRegex(ValueError, "scope"):
            self.check()
        # Restore valid evidence and then change inventory.
        self.setUp()
        self.evidence["preview"]["result"]["changes"].append({"resourceId":"/unknown", "changeType":"Create"})
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            self.check()

    def test_five_launch_requires_new_exact_profile_and_excludes_old_exception(self):
        self.prepare(five=True)
        self.evidence["approval"].update(project_cap_inr="7000", combined_tasks=["T41", "T42", "T43"])
        with self.assertRaisesRegex(ValueError, "explicitly park video"):
            self.check()
        self.evidence["approval"]["release_profile"] = "five-modalities-video-parked"
        self.assertEqual(self.check()["stage"], "providers")
        self.evidence["access"]["video_storage_exception_scope_approved"] = self.evidence["access"]["storage_exception_scope_approved"]
        with self.assertRaisesRegex(ValueError, "temporary access"):
            self.check()
