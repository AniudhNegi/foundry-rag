from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint
from t40_teardown import StagingRun
from t41_inventory import CombinedStagingRun, FiveModalityStagingRun, inventory, reviewed
from t41_launch_gate import access_for, verify_cost, verify_stage


class TestT41LaunchGate(unittest.TestCase):
    def setUp(self):
        self.prepare()

    def prepare(self, *, combined=False, five=False, run_id="c41f00001"):
        start = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.run = (FiveModalityStagingRun.new(run_id, start, "a"*32, start + timedelta(hours=2)) if five else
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

    def test_five_revised_cap_does_not_expand_run_or_reduce_reserves(self):
        self.prepare(five=True)
        cost = self.evidence["cost"]
        approval = self.evidence["approval"]
        cost.update(posted="3115.10", unsettled_reserve="1500", prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000", project_cap_inr="7500",
                        combined_tasks=["T41", "T42", "T43"],
                        release_profile="five-modalities-video-parked")
        def budget():
            return verify_cost(cost, approval, self.now, self.run, self.pin, self.commit)
        self.assertEqual(str(budget()), "3115.10")
        for cap in ("7000", "7501", "8000"):
            approval["project_cap_inr"] = cap
            with self.assertRaises(ValueError):
                budget()
        approval["project_cap_inr"] = "7500"
        approval["maximum_total_inr"] = "2001"
        with self.assertRaises(ValueError):
            budget()
        approval["maximum_total_inr"] = "2000"
        for reserve, changed, restored in (("unsettled_reserve", "1499", "1500"),
                                          ("prior_tax_reserve", "499", "500")):
            cost[reserve] = changed
            with self.assertRaisesRegex(ValueError, "reserves"):
                budget()
            cost[reserve] = restored
        cost["posted"] = "3500.01"
        with self.assertRaisesRegex(ValueError, "cumulative"):
            budget()
        cost["posted"] = "3500.00"
        self.assertEqual(str(budget()), "3500.00")
        approval["release_profile"] = "six-modalities"
        with self.assertRaisesRegex(ValueError, "park video"):
            budget()

    def test_d08_exact_owner_budget_requires_all_prior_reserves(self):
        self.prepare(five=True, run_id="c41f23d08")
        cost, approval = self.evidence["cost"], self.evidence["approval"]
        cost.update(posted="3221.40", unsettled_reserve="3500", prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000", project_cap_inr="9500",
                        combined_tasks=["T41", "T42", "T43"],
                        release_profile="five-modalities-video-parked",
                        budget_approval_message_id="Sentinel_"+"1"*32,
                        message_id="Sentinel_"+"2"*32)
        def budget():
            return verify_cost(cost, approval, self.now, self.run, self.pin, self.commit)
        self.assertEqual(str(budget()), "3221.40")
        # ₹3,500 + ₹500 + ₹2,000 retained; exactly ₹9,500 is allowed.
        cost["posted"]="3500"
        self.assertEqual(str(budget()), "3500")
        cost["posted"]="3500.01"
        with self.assertRaisesRegex(ValueError, "cumulative"):
            budget()
        cost["posted"]="3221.40"
        for key,changed in (("unsettled_reserve","3499.99"),("prior_tax_reserve","499.99"),
                            ("unposted_usage_accounted_for",False),("estimated_total_with_tax","2000.01")):
            with self.subTest(cost_field=key):
                saved=cost[key];cost[key]=changed
                with self.assertRaises(ValueError): budget()
                cost[key]=saved
        for key in ("unsettled_reserve","prior_tax_reserve"):
            saved=cost.pop(key)
            with self.assertRaises((ValueError,KeyError)):budget()
            cost[key]=saved
        for key,changed in (("maximum_total_inr","1999"),("maximum_total_inr","2001"),
                            ("project_cap_inr","9501"),("budget_approval_message_id",None),
                            ("message_id",None),("approved_by",1234),("single_run",False),
                            ("manifest_sha256","0"*64),("combined_tasks",["T41","T42"]),
                            ("release_profile","six-modalities")):
            with self.subTest(approval_field=key,changed=changed):
                saved=approval[key];approval[key]=changed
                with self.assertRaises(ValueError):budget()
                approval[key]=saved
        saved=approval["budget_approval_message_id"];approval["budget_approval_message_id"]=approval["message_id"]
        with self.assertRaisesRegex(ValueError,"D08/D09 owner"):
            budget()
        approval["budget_approval_message_id"]=saved
        saved=cost["observed_at"];cost["observed_at"]=(self.now-timedelta(minutes=31)).isoformat()
        with self.assertRaisesRegex(ValueError,"refresh"):
            budget()
        cost["observed_at"]=saved
        saved=approval["observed_at"];approval["observed_at"]=(self.now-timedelta(hours=3)).isoformat()
        with self.assertRaisesRegex(ValueError,"one-time owner"):
            budget()
        approval["observed_at"]=saved
        # Even otherwise-valid evidence cannot silently expand this authorization to D09.
        other=FiveModalityStagingRun.new("c41f23d09",self.now,"a"*32,self.now+timedelta(hours=2))
        approval["run"]=other.run_id
        with self.assertRaisesRegex(ValueError,"D09 exact liability"):
            verify_cost(cost,approval,self.now,other,self.pin,self.commit)

    def test_d09_reconciled_cost_exact_scope_and_reserves(self):
        from t43_dual_package import hash_json
        self.prepare(five=True,run_id="c41f23d09")
        cost, approval = self.evidence["cost"],self.evidence["approval"]
        cost.update(posted="3656.06",unsettled_reserve="3343.94",prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000",project_cap_inr="9500",release_profile="five-modalities-video-parked",
                        combined_tasks=["T41","T42","T43"],budget_approval_message_id="Sentinel_"+"1"*32,
                        message_id="Sentinel_"+"2"*32,budget_approval_observed_at=approval["observed_at"])
        r={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,
           "budget_approval_message_id":approval["budget_approval_message_id"],
           "observed_at":approval["observed_at"],"d08_teardown_verified":True,"prior_admin_cleanup_verified":True,
           "current_credit_verified":True,"d08_liability_evidence_sha256":"3"*64,"posted_group_receipt_sha256":"4"*64,
           "prior_unsettled_before_attribution_inr":"3500.00","d06_attributed_posted_inr":"434.66",
           "historical_posted_anchor_inr":"3656.06","remaining_old_unsettled_inr":"3065.34",
           "d08_gross_liability_upper_bound_inr":"278.60","d08_attributed_posted_inr":"0.00",
           "d08_unposted_inr":"278.60","posted_at_reconciliation_inr":"3656.06"}
        cost["liability_reconciliation"]=r
        def repin():approval["liability_reconciliation_sha256"]=hash_json(r)
        def budget():return verify_cost(cost,approval,self.now,self.run,self.pin,self.commit)
        repin(); self.assertEqual(str(budget()),"3656.06")
        cost["posted"]="3656.07"
        with self.assertRaisesRegex(ValueError,"cumulative"):budget()
        cost["posted"]="3656.06"
        r["d08_gross_liability_upper_bound_inr"]="278.61"
        with self.assertRaisesRegex(ValueError,"pin mismatch"):budget()
        r["d08_gross_liability_upper_bound_inr"]="278.60"
        for k,v in (("remaining_old_unsettled_inr","3065.33"),("d06_attributed_posted_inr","435"),
                    ("d08_gross_liability_upper_bound_inr","0"),("d08_attributed_posted_inr","1"),
                    ("d08_unposted_inr","278.59"),("posted_at_reconciliation_inr","3656.07"),
                    ("d08_teardown_verified",False),("prior_admin_cleanup_verified",False),
                    ("current_credit_verified",False),("d08_liability_evidence_sha256",None),
                    ("manifest_sha256","0"*64),("budget_approval_message_id","Sentinel_"+"f"*32),
                    ("observed_at",(self.now-timedelta(minutes=45)).isoformat())):
            with self.subTest(field=k):
                saved=r[k];r[k]=v;repin()
                with self.assertRaises(ValueError):budget()
                r[k]=saved;repin()
        for k,v in (("unsettled_reserve","3343.93"),("prior_tax_reserve","499.99"),
                    ("observed_at",(self.now-timedelta(minutes=31)).isoformat())):
            saved=cost[k];cost[k]=v
            with self.assertRaises(ValueError):budget()
            cost[k]=saved
        for k,v in (("project_cap_inr","7500"),("maximum_total_inr","1999"),("message_id",approval["budget_approval_message_id"]),
                    ("budget_approval_observed_at",(self.now-timedelta(hours=3)).isoformat()),
                    ("budget_approval_message_id",None),("single_run",False),("liability_reconciliation_sha256",None)):
            saved=approval[k];approval[k]=v
            with self.assertRaises(ValueError):budget()
            approval[k]=saved
        # D08 posting certified after the anchor must not be counted twice:
        cost["posted"]="3706.06";cost["unsettled_reserve"]="3293.94"
        r.update(posted_at_reconciliation_inr="3706.06",d08_attributed_posted_inr="50.00",d08_unposted_inr="228.60")
        repin();self.assertEqual(str(budget()),"3706.06")
        # Later D09 postings are already included in total: only its exact
        # groups reduce remaining allowance. No ledger means full allowance.
        from t41_launch_gate import D09_PROJECT_GROUPS
        cost["posted"]="3781.06" # 3706.06 prior + 75 D09
        with self.assertRaisesRegex(ValueError,"cumulative"):budget()
        groups=dict.fromkeys(D09_PROJECT_GROUPS,"0")
        groups.update(rag_foundry_test="3656.06",**{"fdrt40-c41f23d08-proof":"50.00",
            "fdrt40-c41f23d09-proof":"50.00","fdrt40-c41f23d09-infra":"25.00"})
        ledger={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,
                "currency":"INR","observed_at":cost["observed_at"],"query_complete":True,
                "group_scope_sha256":hash_json(sorted(D09_PROJECT_GROUPS)),
                "query_response_sha256":"5"*64,"project_posted_inr":"3781.06",
                "d09_attributed_posted_inr":"75.00","posted_by_group":groups}
        cost["d09_cost_ledger"]=ledger
        def pin_ledger():cost["d09_cost_ledger_sha256"]=hash_json(ledger)
        def query_rows():
            result={"observed_at":cost["observed_at"],"group_scope":sorted(D09_PROJECT_GROUPS),
                    "nextLink":None,"rows":[{"ResourceGroupName":name,"PreTaxCost":value,"Currency":"INR"}
                                            for name,value in sorted(groups.items()) if value!="0"]}
            cost["posted_query"]=result
            cost["posted_query_sha256"]=ledger["query_response_sha256"]=hash_json(result)
            pin_ledger()
        query_rows();self.assertEqual(str(budget()),"3781.06")
        # A stale/missing hash, duplicate/missing/outside groups or unrelated
        # historical costs cannot reduce the D09 allowance.
        for k,v in (("run","c41f23d08"),("manifest_sha256","0"*64),("query_complete",False),
                    ("observed_at",(self.now-timedelta(minutes=1)).isoformat()),
                    ("query_response_sha256","0"*64),("project_posted_inr","3781.07"),
                    ("d09_attributed_posted_inr","76.00")):
            with self.subTest(ledger_field=k):
                prev=ledger[k];ledger[k]=v;pin_ledger()
                with self.assertRaises(ValueError):budget()
                ledger[k]=prev;pin_ledger()
        prev=groups.pop("fdrt40-c41f23d09-infra");pin_ledger()
        with self.assertRaisesRegex(ValueError,"exact complete"):
            budget()
        groups["fdrt40-c41f23d09-infra"]=prev
        groups["outside-project"]="0";pin_ledger()
        with self.assertRaisesRegex(ValueError,"exact complete"):
            budget()
        del groups["outside-project"];pin_ledger()
        # A complete query with a duplicate row remains invalid even when all
        # hashes and declared group ledger are recomputed.
        row=cost["posted_query"]["rows"][0];cost["posted_query"]["rows"].append(row)
        cost["posted_query_sha256"]=ledger["query_response_sha256"]=hash_json(cost["posted_query"]);pin_ledger()
        with self.assertRaisesRegex(ValueError,"duplicated"):
            budget()
        query_rows()
        groups["fdrt40-c41f23d09-infra"]="0";groups["rag_foundry_test"]="3681.06"
        ledger["d09_attributed_posted_inr"]="75.00";pin_ledger()
        with self.assertRaisesRegex(ValueError,"grouped cost query"):
            budget() # can't rewrite attribution without the grouped result
        query_rows()
        with self.assertRaisesRegex(ValueError,"attribution"):
            budget()
        ledger["d09_attributed_posted_inr"]="50.00";pin_ledger()
        with self.assertRaisesRegex(ValueError,"cumulative"):
            budget() # actual unrelated historical 25 consumes headroom
        groups["fdrt40-c41f23d09-infra"]="1950.01";groups["rag_foundry_test"]="3656.06"
        cost["posted"]="5706.07";ledger["project_posted_inr"]="5706.07"
        ledger["d09_attributed_posted_inr"]="2000.01";query_rows()
        with self.assertRaisesRegex(ValueError,"exceeds full allowance"):
            budget()
        # The exact prior reconciliation remains independently bounded; D09
        # postings cannot hide a decrease in the verified historical total.
        groups["fdrt40-c41f23d09-infra"]="25.00";groups["rag_foundry_test"]="3655.06"
        cost["posted"]="3780.06";ledger.update(project_posted_inr="3780.06",d09_attributed_posted_inr="75.00");query_rows()
        with self.assertRaisesRegex(ValueError,"attributed posting invalid"):
            budget()
        # Other arbitrary future run not authorized by this evidence.
        other=FiveModalityStagingRun.new("c41f23d12",self.now,"a"*32,self.now+timedelta(hours=2))
        approval["run"]=other.run_id
        with self.assertRaisesRegex(ValueError,"exact D08/D09"):
            verify_cost(cost,approval,self.now,other,self.pin,self.commit)

    def test_d09_10500_cap_requires_new_paid_approval_and_conservative_liability(self):
        from t43_dual_package import hash_json
        self.prepare(five=True,run_id="c41f23d09")
        cost, approval = self.evidence["cost"],self.evidence["approval"]
        cost.update(posted="3656.06",unsettled_reserve="3999.15",prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000",project_cap_inr="10500",
                        release_profile="five-modalities-video-parked",combined_tasks=["T41","T42","T43"],
                        budget_approval_message_id="Sentinel_"+"1"*32,message_id="Sentinel_"+"2"*32,
                        budget_approval_observed_at=approval["observed_at"],
                        budget_action="one-paid-run",fresh_paid_run_approved=True)
        r={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,
           "budget_approval_message_id":approval["budget_approval_message_id"],"project_cap_inr":"10500",
           "observed_at":approval["observed_at"],"d08_teardown_verified":True,"prior_admin_cleanup_verified":True,
           "current_credit_verified":True,"d08_liability_evidence_sha256":"3"*64,"posted_group_receipt_sha256":"4"*64,
           "prior_unsettled_before_attribution_inr":"3500.00","d06_attributed_posted_inr":"434.66",
           "historical_posted_anchor_inr":"3656.06","remaining_old_unsettled_inr":"3065.34",
           "d08_gross_liability_upper_bound_inr":"933.81","d08_attributed_posted_inr":"0.00",
           "d08_unposted_inr":"933.81","posted_at_reconciliation_inr":"3656.06"}
        cost["liability_reconciliation"]=r
        def repin():approval["liability_reconciliation_sha256"]=hash_json(r)
        def budget():return verify_cost(cost,approval,self.now,self.run,self.pin,self.commit)
        repin();self.assertEqual(str(budget()),"3656.06")
        for k,v in (("budget_action","planning-only"),("fresh_paid_run_approved",False),
                    ("project_cap_inr","10501"),("message_id",approval["budget_approval_message_id"])):
            old=approval[k];approval[k]=v
            with self.assertRaises(ValueError):budget()
            approval[k]=old
        for k,v in (("project_cap_inr","9500"),("d08_gross_liability_upper_bound_inr","933.80")):
            old=r[k];r[k]=v;repin()
            with self.assertRaises(ValueError):budget()
            r[k]=old;repin()
        cost["posted"]="4000.85"; self.assertEqual(str(budget()),"4000.85")
        cost["posted"]="4000.86"
        with self.assertRaisesRegex(ValueError,"cumulative"):budget()
        other=FiveModalityStagingRun.new("c41f23d08",self.now,"a"*32,self.now+timedelta(hours=2))
        approval["run"]=other.run_id
        with self.assertRaisesRegex(ValueError,"fresh paid-run approval"):
            verify_cost(cost,approval,self.now,other,self.pin,self.commit)

    def test_d10_exact_ledger_prior_cleanup_and_fresh_budget(self):
        from t41_launch_gate import D10_PROJECT_GROUPS, D10_RUN_GROUPS
        from t43_dual_package import hash_json
        self.prepare(five=True,run_id="c41f23d10")
        cost,approval=self.evidence["cost"],self.evidence["approval"]
        cost.update(posted="3756.06",unsettled_reserve="4343.94",prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000",project_cap_inr="10500",release_profile="five-modalities-video-parked",
            combined_tasks=["T41","T42","T43"],budget_action="one-paid-run",fresh_paid_run_approved=True,
            budget_approval_message_id="Sentinel_"+"1"*32,message_id="Sentinel_"+"2"*32,
            budget_approval_observed_at=approval["observed_at"])
        r={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,
           "budget_approval_message_id":approval["budget_approval_message_id"],"project_cap_inr":"10500",
           "observed_at":approval["observed_at"],"d08_teardown_verified":True,"prior_admin_cleanup_verified":True,
           "current_credit_verified":True,"d08_liability_evidence_sha256":"3"*64,"posted_group_receipt_sha256":"4"*64,
           "d09_paid_launch_started":False,"d09_no_paid_stacks_verified":True,"d09_admin_cleanup_verified":True,
           "d09_cleanup_evidence_sha256":"5"*64,"prior_unsettled_before_attribution_inr":"3500.00","d06_attributed_posted_inr":"434.66",
           "historical_posted_anchor_inr":"3656.06","remaining_old_unsettled_inr":"3065.34",
           "d08_gross_liability_upper_bound_inr":"1278.60","d08_attributed_posted_inr":"0.00",
           "d08_unposted_inr":"1278.60","posted_at_reconciliation_inr":"3656.06"}
        cost["liability_reconciliation"]=r
        def repin():approval["liability_reconciliation_sha256"]=hash_json(r)
        def budget():return verify_cost(cost,approval,self.now,self.run,self.pin,self.commit)
        repin()
        with self.assertRaisesRegex(ValueError,"cumulative"):budget()
        self.assertEqual(len(D10_PROJECT_GROUPS),40)
        groups=dict.fromkeys(D10_PROJECT_GROUPS,"0")
        groups.update(rag_foundry_test="3656.06",**{"fdrt40-c41f23d10-proof":"60.00","fdrt40-c41f23d10-infra":"40.00"})
        ledger={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,"currency":"INR",
                "observed_at":cost["observed_at"],"query_complete":True,
                "group_scope_sha256":hash_json(sorted(D10_PROJECT_GROUPS)),"project_posted_inr":"3756.06",
                "d10_attributed_posted_inr":"100.00","posted_by_group":groups}
        cost["d10_cost_ledger"]=ledger
        def query():
            q={"observed_at":cost["observed_at"],"group_scope":sorted(D10_PROJECT_GROUPS),"nextLink":None,
               "rows":[{"ResourceGroupName":k,"PreTaxCost":v,"Currency":"INR"} for k,v in sorted(groups.items()) if v!="0"]}
            cost["posted_query"]=q;cost["posted_query_sha256"]=ledger["query_response_sha256"]=hash_json(q)
            cost["d10_cost_ledger_sha256"]=hash_json(ledger)
        query();self.assertEqual(str(budget()),"3756.06")
        for k,v in (("d09_paid_launch_started",True),("d09_no_paid_stacks_verified",False),("d09_admin_cleanup_verified",False),
                    ("d09_cleanup_evidence_sha256",None),("remaining_old_unsettled_inr","3065.33"),
                    ("d08_gross_liability_upper_bound_inr","0"),("d08_unposted_inr","0")):
            saved=r[k];r[k]=v;repin()
            with self.subTest(key=k),self.assertRaises(ValueError):budget()
            r[k]=saved;repin()
        for k,v in (("project_cap_inr","9500"),("project_cap_inr","7500"),("maximum_total_inr","1999"),
                    ("fresh_paid_run_approved",False),("budget_action","planning-only"),
                    ("budget_approval_observed_at",(self.now-timedelta(hours=3)).isoformat())):
            saved=approval[k];approval[k]=v
            with self.subTest(key=k),self.assertRaises(ValueError):budget()
            approval[k]=saved
        # D09 group posts are historical, never D10 allowance credit.
        groups["fdrt40-c41f23d10-infra"]="0";groups["fdrt40-c41f23d09-proof"]="40.00";query()
        with self.assertRaisesRegex(ValueError,"attribution"):budget()
        ledger["d10_attributed_posted_inr"]="60.00";query()
        with self.assertRaisesRegex(ValueError,"cumulative"):budget()

    def test_d11_exact_ledger_prior_cleanup_and_fresh_budget(self):
        from t41_launch_gate import D11_PROJECT_GROUPS, D11_RUN_GROUPS
        from t43_dual_package import hash_json
        self.prepare(five=True,run_id="c41f23d11")
        cost,approval=self.evidence["cost"],self.evidence["approval"]
        cost.update(posted="3756.06",unsettled_reserve="4343.94",prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000",project_cap_inr="10500",release_profile="five-modalities-video-parked",
            combined_tasks=["T41","T42","T43"],budget_action="one-paid-run",fresh_paid_run_approved=True,
            budget_approval_message_id="Sentinel_"+"1"*32,message_id="Sentinel_"+"2"*32,
            budget_approval_observed_at=approval["observed_at"])
        r={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,
           "budget_approval_message_id":approval["budget_approval_message_id"],"project_cap_inr":"10500",
           "observed_at":approval["observed_at"],"d08_teardown_verified":True,"prior_admin_cleanup_verified":True,
           "current_credit_verified":True,"d08_liability_evidence_sha256":"3"*64,"posted_group_receipt_sha256":"4"*64,
           "d09_paid_launch_started":False,"d09_no_paid_stacks_verified":True,"d09_admin_cleanup_verified":True,
           "d09_cleanup_evidence_sha256":"5"*64,
           "d10_paid_launch_started":False,"d10_no_paid_stacks_verified":True,"d10_admin_cleanup_verified":True,
           "d10_cleanup_evidence_sha256":"6"*64,"d10_attributed_posted_inr":"0","prior_unsettled_before_attribution_inr":"3500.00","d06_attributed_posted_inr":"434.66",
           "historical_posted_anchor_inr":"3656.06","remaining_old_unsettled_inr":"3065.34",
           "d08_gross_liability_upper_bound_inr":"1278.60","d08_attributed_posted_inr":"0.00",
           "d08_unposted_inr":"1278.60","posted_at_reconciliation_inr":"3656.06"}
        cost["liability_reconciliation"]=r
        def repin():approval["liability_reconciliation_sha256"]=hash_json(r)
        def budget():return verify_cost(cost,approval,self.now,self.run,self.pin,self.commit)
        repin()
        with self.assertRaisesRegex(ValueError,"exact grouped ledger"):budget()
        self.assertEqual(len(D11_PROJECT_GROUPS),42)
        groups=dict.fromkeys(D11_PROJECT_GROUPS,"0")
        groups.update(rag_foundry_test="3656.06",**{"fdrt40-c41f23d11-proof":"60.00","fdrt40-c41f23d11-infra":"40.00"})
        ledger={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin,"currency":"INR",
                "observed_at":cost["observed_at"],"query_complete":True,
                "group_scope_sha256":hash_json(sorted(D11_PROJECT_GROUPS)),"project_posted_inr":"3756.06",
                "d11_attributed_posted_inr":"100.00","posted_by_group":groups}
        cost["d11_cost_ledger"]=ledger
        def query():
            q={"observed_at":cost["observed_at"],"group_scope":sorted(D11_PROJECT_GROUPS),"nextLink":None,
               "rows":[{"ResourceGroupName":k,"PreTaxCost":v,"Currency":"INR"} for k,v in sorted(groups.items()) if v!="0"]}
            cost["posted_query"]=q;cost["posted_query_sha256"]=ledger["query_response_sha256"]=hash_json(q)
            cost["d11_cost_ledger_sha256"]=hash_json(ledger)
        query();self.assertEqual(str(budget()),"3756.06")
        for k,v in (("d09_paid_launch_started",True),("d09_no_paid_stacks_verified",False),("d09_admin_cleanup_verified",False),
                    ("d09_cleanup_evidence_sha256",None),("d10_paid_launch_started",True),("d10_no_paid_stacks_verified",False),
                    ("d10_admin_cleanup_verified",False),("d10_cleanup_evidence_sha256",None),("d10_attributed_posted_inr","1"),("remaining_old_unsettled_inr","3065.33"),
                    ("d08_gross_liability_upper_bound_inr","0"),("d08_unposted_inr","0")):
            saved=r[k];r[k]=v;repin()
            with self.subTest(key=k),self.assertRaises(ValueError):budget()
            r[k]=saved;repin()
        for k,v in (("project_cap_inr","9500"),("project_cap_inr","7500"),("maximum_total_inr","1999"),
                    ("fresh_paid_run_approved",False),("budget_action","planning-only"),
                    ("budget_approval_observed_at",(self.now-timedelta(hours=3)).isoformat())):
            saved=approval[k];approval[k]=v
            with self.subTest(key=k),self.assertRaises(ValueError):budget()
            approval[k]=saved
        # D09 group posts are historical, never D11 allowance credit.
        groups["fdrt40-c41f23d11-infra"]="0";groups["fdrt40-c41f23d09-proof"]="40.00";query()
        with self.assertRaisesRegex(ValueError,"attribution"):budget()
        ledger["d11_attributed_posted_inr"]="60.00";query()
        with self.assertRaisesRegex(ValueError,"cumulative"):budget()

        groups["fdrt40-c41f23d09-proof"]="0";groups["fdrt40-c41f23d10-proof"]="40.00";query()
        with self.assertRaisesRegex(ValueError,"D10 nonzero charge"):budget()

    def test_revised_cap_cannot_be_used_for_six_input_run(self):
        self.prepare(combined=True)
        cost, approval = self.evidence["cost"], self.evidence["approval"]
        cost.update(posted="3115.10", unsettled_reserve="1500", prior_tax_reserve="500",
                    estimated_total_with_tax="1750.61")
        approval.update(maximum_total_inr="2000", project_cap_inr="7500",
                        combined_tasks=["T41", "T42", "T43"])
        with self.assertRaisesRegex(ValueError, "exact combined scope"):
            verify_cost(cost, approval, self.now, self.run, self.pin, self.commit)
        approval.update(project_cap_inr="9500", budget_approval_message_id="Sentinel_"+"1"*32,
                        message_id="Sentinel_"+"2"*32)
        cost["unsettled_reserve"]="3500"
        with self.assertRaisesRegex(ValueError, "exact combined scope"):
            verify_cost(cost, approval, self.now, self.run, self.pin, self.commit)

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
        with self.assertRaisesRegex(ValueError, "two-worker release approval"):
            self.check()
        from t43_dual_package import BASELINE, BEHAVIOR, hash_json
        old={"commit":BASELINE,"bytes":100,"sha256":"1"*64,"scan_sha256":"2"*64,
             "queue_contract":"3"*64,"host_contract":"4"*64,"worker_behavior":dict.fromkeys(BEHAVIOR,"5"*64)}
        candidate={**old,"commit":self.commit,"sha256":"6"*64,"worker_behavior":dict.fromkeys(BEHAVIOR,"7"*64)}
        dual={"schema":"t43-dual-worker-v1","run":self.run.run_id,"source":self.commit,
              "images":{"bytes":100,"sha256":"8"*64},"baseline":old,"candidate":candidate}
        self.evidence["dual_package_manifest"]=dual
        self.evidence["approval"].update(dual_package_manifest_sha256=hash_json(dual),
            baseline_worker_commit=old["commit"],baseline_worker_sha256=old["sha256"],
            candidate_worker_sha256=candidate["sha256"])
        from t22_deadline import utc
        started=int(utc(self.run.started).timestamp())
        self.evidence["dual_sender_window"]={"run":self.run.run_id,"manifest_sha256":self.pin,
            "commit":self.commit,"dual_manifest_sha256":hash_json(dual),"started_epoch":started,
            "cleanup_epoch":int(utc(self.run.cleanup).timestamp()),"hard_expiry_epoch":int(utc(self.run.expires).timestamp()),
            "sender_observed_epoch":started-600,"send_epoch":started+4200,"receiver_cutoff_epoch":started+5400}
        self.assertEqual(self.check()["stage"], "providers")
        self.evidence["dual_sender_window"]["cleanup_epoch"]+=1
        with self.assertRaisesRegex(ValueError,"protected resource deadlines"):
            self.check()
        self.evidence["dual_sender_window"]["cleanup_epoch"]-=1
        self.evidence["approval"]["candidate_worker_sha256"]="9"*64
        with self.assertRaisesRegex(ValueError, "two-worker package pins not approved"):
            self.check()
        self.evidence["approval"]["candidate_worker_sha256"]=candidate["sha256"]
        self.evidence["access"]["video_storage_exception_scope_approved"] = self.evidence["access"]["storage_exception_scope_approved"]
        with self.assertRaisesRegex(ValueError, "temporary access"):
            self.check()
