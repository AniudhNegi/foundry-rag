"""Synthetic-only exact D12 cost/approval regression; no actual approval, cloud or credentials."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from copy import deepcopy
from pathlib import Path
import sys,unittest,json
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from t41_launch_gate import verify_stage,verify_cost,D12_PROJECT_GROUPS,D12_RUN_GROUPS,D11_RUN_GROUPS,d12_budget_plan,d12_query_provenance
from t40_teardown import stage_stack
from t41_inventory import FiveModalityStagingRun,inventory,fingerprint,reviewed
from t43_dual_package import hash_json

class D12Budget(unittest.TestCase):
    def setUp(self):
        self.start=datetime(2099,1,1,tzinfo=timezone.utc)
        self.now=self.start+timedelta(minutes=5)
        self.run=FiveModalityStagingRun.new("c41f23d12",self.start,"a"*32,self.start+timedelta(hours=4,minutes=5))
        self.commit="b"*40;self.pin="c"*64
        self.budget_plan=d12_budget_plan(self.commit,self.start);self.plan_hash=hash_json(self.budget_plan)
        self.bound={"run":self.run.run_id,"commit":self.commit,"manifest_sha256":self.pin}
        self.pid="Sentinel_"+"1"*32;self.bid="Sentinel_"+"2"*32;self.lid="Sentinel_"+"3"*32
        self.b_at=(self.start-timedelta(hours=1)).isoformat()
        self.review_at=(self.start-timedelta(minutes=5)).isoformat()
        self.planning={"message_id":self.pid,"approved_by":69972736,"run":self.run.run_id,
            "project_cap_inr":"12500","planning_only":True,"delivery_timestamp_verified":True,
            "observed_at":(self.start-timedelta(days=1)).isoformat()}
        self.budget={"message_id":self.bid,"approved_by":69972736,"run":self.run.run_id,
            "source_commit":self.commit,"planned_start":self.start.isoformat(),"budget_action":"one-paid-run",
            "fresh_paid_run_approved":True,"project_cap_inr":"12500","maximum_total_inr":"2000",
            "delivery_timestamp_verified":True,"planning_cap_approval_message_id":self.pid,"observed_at":self.b_at,"budget_plan_sha256":self.plan_hash}
        self.approval={**self.bound,"approved_by":69972736,"synthetic_only":True,"single_run":True,
            "combined_tasks":["T41","T42","T43"],"release_profile":"five-modalities-video-parked",
            "project_cap_inr":"12500","maximum_total_inr":"2000","budget_action":"one-paid-run",
            "fresh_paid_run_approved":True,"planning_cap_approval_message_id":self.pid,
            "budget_approval_message_id":self.bid,"message_id":self.lid,
            "budget_approval_observed_at":self.b_at,"observed_at":(self.start+timedelta(minutes=1)).isoformat(),"budget_plan_sha256":self.plan_hash}
        # All numbers below are synthetic arithmetic test inputs, not actual liabilities.
        self.prior=dict.fromkeys(D12_PROJECT_GROUPS,"0")
        self.prior.update({"rag_foundry_test":"3221.40","fdrt40-c41f23d06-proof":"434.66",
            "fdrt40-c41f23d08-proof":"311.56","fdrt40-c41f23d11-proof":"300.00","fdrt40-c41f23d11-infra":"245.44"})
        self.groups=self.prior.copy()
        self.r={**self.bound,"project_cap_inr":"12500","planning_cap_approval_message_id":self.pid,
             "budget_approval_message_id":self.bid,"observed_at":self.review_at,"budget_plan_sha256":self.plan_hash,
             "d08_teardown_verified":True,"prior_admin_cleanup_verified":True,"current_credit_verified":True,
             "d08_liability_evidence_sha256":"4"*64,"d09_paid_launch_started":False,"d09_no_paid_stacks_verified":True,
             "d09_admin_cleanup_verified":True,"d09_cleanup_evidence_sha256":"5"*64,
             "d10_paid_launch_started":False,"d10_no_paid_stacks_verified":True,"d10_admin_cleanup_verified":True,
             "d10_attributed_posted_inr":"0","d10_cleanup_evidence_sha256":"6"*64,
             "d11_run_id":"c41f23d11","d11_paid_launch_started":True,"d11_source_commit":"3e619c4b959f35881541b1e3f0849cbffc390e7e",
             "d11_manifest_sha256":"7"*64,"d11_teardown_verified":True,"d11_admin_cleanup_verified":True,
             "d11_stacks_absent":True,"d11_roles_absent":True,"d11_resources_absent_count":134,
             "d11_liability_independently_reviewed":True,"d11_cleanup_evidence_sha256":"8"*64,
             "d11_admin_cleanup_evidence_sha256":"9"*64,"d11_liability_evidence_sha256":"a"*64,
             "d11_cleanup_observed_at":(self.start-timedelta(days=2)).isoformat(),
             "d11_admin_cleanup_observed_at":(self.start-timedelta(days=2)+timedelta(minutes=5)).isoformat(),
             "prior_unsettled_before_attribution_inr":"3500.00","d06_attributed_posted_inr":"434.66",
             "historical_posted_anchor_inr":"3656.06","remaining_old_unsettled_inr":"3065.34",
             "d08_gross_liability_upper_bound_inr":"1100","d08_attributed_posted_inr":"311.56","d08_unposted_inr":"788.44",
             "d11_gross_liability_upper_bound_inr":"2000","d11_attributed_posted_inr":"545.44","d11_unposted_inr":"1454.56",
             "credit_observed_at":(self.start-timedelta(minutes=6)).isoformat(),
             "remaining_credit_inr":"15000","credit_evidence_sha256":"d"*64}
        previous=self.start-timedelta(days=2)
        previous_run=FiveModalityStagingRun.new("c41f23d11",previous,"a"*32,previous+timedelta(hours=4,minutes=5))
        previous_manifest=inventory(previous_run,"5b55257f-3868-4b63-a7b0-e395df4dca09")
        previous_pin=fingerprint(previous_manifest)
        runtime_at=(previous+timedelta(hours=4,minutes=9)).isoformat()
        admin_at=(previous+timedelta(hours=4,minutes=14)).isoformat()
        runtime={"run":"c41f23d11","manifest_sha256":previous_pin,"at":runtime_at,"count":134,
            "independent_guard_preserved":True,"infra_absent":True,"roles_absent":True,"stacks_absent":True}
        admin={"run":"c41f23d11","manifest_sha256":previous_pin,"at":admin_at,"core_134_absent":True,
            "entra_cleanup_verified":True,"fixture_app_key_verified":True,"github_environments_absent":2,"github_variables_absent":16,
            "guard_conclusion":"success","persistent_group_and_repos_preserved":True,"proof_and_infra_groups_absent":True,
            "role_definitions_absent":3,"role_grants_absent":3}
        incurred={"run":"c41f23d11","manifest_sha256":previous_pin,"commit":self.r["d11_source_commit"],
            "first_write_at":(previous+timedelta(minutes=1)).isoformat(),"cleanup_at":previous_run.cleanup,
            "quote_total_with_tax":"1750.61","quote_reviewed_at":(previous-timedelta(minutes=5)).isoformat()}
        for key,val in (("D11_REVIEWED_MANIFEST_SHA256",previous_pin),("D11_REVIEWED_RUNTIME_SHA256",hash_json(runtime)),
                        ("D11_REVIEWED_ADMIN_SHA256",hash_json(admin)),("D11_REVIEWED_INCURRED_SHA256",hash_json(incurred))):
            patcher=patch("t41_launch_gate."+key,val);patcher.start();self.addCleanup(patcher.stop)
        self.r.update(d11_manifest_sha256=previous_pin,d11_manifest=previous_manifest,d11_runtime_cleanup_evidence=runtime,
             d11_admin_cleanup_evidence=admin,d11_incurred_evidence=incurred,
             d11_cleanup_evidence_sha256=hash_json(runtime),d11_admin_cleanup_evidence_sha256=hash_json(admin),
             d11_cleanup_observed_at=runtime_at,d11_admin_cleanup_observed_at=admin_at)
        self.cost={"run":self.run.run_id,"source_commit":self.commit,"manifest_sha256":self.pin,"currency":"INR",
            "observed_at":(self.start-timedelta(minutes=2)).isoformat(),"project_cap_inr":"12500","maximum_total_inr":"2000",
            "unsettled_reserve":"5308.34","prior_tax_reserve":"500","estimated_total_with_tax":"1750.61",
            "unposted_usage_accounted_for":True,"budget_approval_message_id":self.bid,"budget_approval_observed_at":self.b_at,
            "planning_cap_approval_evidence":self.planning,"budget_approval_evidence":self.budget,"liability_reconciliation":self.r,
            "budget_plan":self.budget_plan,"budget_plan_sha256":self.plan_hash}
        self.pin_prior();self.pin_query();self.repin()
    @staticmethod
    def total(groups):return str(sum((Decimal(x) for x in groups.values()),Decimal(0)))
    def query(self,groups,at):
        rows=[{"ResourceGroupName":k,"PreTaxCost":str(Decimal(v)),"Currency":"INR"} for k,v in sorted(groups.items()) if Decimal(v)!=0]
        raw=json.dumps({"columns":[{"name":k} for k in ("ResourceGroupName","PreTaxCost","Currency")],
            "rows":[[r[k] for k in ("ResourceGroupName","PreTaxCost","Currency")] for r in rows],"nextLink":None})
        return {"observed_at":at,"group_scope":sorted(D12_PROJECT_GROUPS),"nextLink":None,
            "rows":rows,"provenance":d12_query_provenance(raw)}
    def pin_prior(self):
        q=self.query(self.prior,self.review_at)
        self.r.update(reviewed_posted_query=q,posted_group_receipt_sha256=hash_json(q),posted_at_reconciliation_inr=self.total(self.prior))
        payload={"run":"c41f23d11","manifest_sha256":self.r["d11_manifest_sha256"],"incurred_evidence_sha256":hash_json(self.r["d11_incurred_evidence"]),
            "runtime_cleanup_sha256":self.r["d11_cleanup_evidence_sha256"],"admin_cleanup_sha256":self.r["d11_admin_cleanup_evidence_sha256"],
            "reviewed_at":self.review_at,"reviewed_group_query_sha256":hash_json(q),"independently_reviewed":True,
            "gross_reserve_inr":self.r["d11_gross_liability_upper_bound_inr"],"attributed_posted_inr":self.r["d11_attributed_posted_inr"],
            "unposted_reserve_inr":self.r["d11_unposted_inr"],"conservative_floor_not_guaranteed_upper_bound":True}
        self.r.update(d11_liability_evidence=payload,d11_liability_evidence_sha256=hash_json(payload))
    def pin_query(self):
        q=self.query(self.groups,self.cost["observed_at"])
        ledger={**self.bound,"currency":"INR","observed_at":self.cost["observed_at"],"query_complete":True,
            "group_scope_sha256":hash_json(sorted(D12_PROJECT_GROUPS)),"query_response_sha256":hash_json(q),
            "project_posted_inr":self.total(self.groups),"posted_by_group":self.groups.copy(),
            "d12_attributed_posted_inr":self.total({k:self.groups[k] for k in D12_RUN_GROUPS})}
        self.cost.update(posted=self.total(self.groups),posted_query=q,posted_query_sha256=hash_json(q),
            d12_cost_ledger=ledger,d12_cost_ledger_sha256=hash_json(ledger))
    def repin(self):
        for k,obj in (("planning_cap_approval_evidence_sha256",self.planning),("budget_approval_evidence_sha256",self.budget)):
            self.approval[k]=self.cost[k]=self.r[k]=hash_json(obj)
        self.approval["liability_reconciliation_sha256"]=hash_json(self.r)
    def gate(self):return verify_cost(self.cost,self.approval,self.now,self.run,self.pin,self.commit)
    def test_exact_44_groups_success_and_current_posting_not_double_counted(self):
        self.assertEqual(len(D12_PROJECT_GROUPS),44)
        self.assertEqual(str(self.gate()),"4513.06")
        self.groups["foundry-rag-stg-d12-proof"]="100.00"
        self.pin_query()
        with self.assertRaisesRegex(ValueError,"nonzero posting before verified first write"):self.gate()
        self.cost["observed_at"]=(self.start+timedelta(minutes=3)).isoformat()
        marker={**self.bound,"stage":"foundation","attempted_at":(self.start+timedelta(minutes=1)).isoformat()}
        scope=inventory(self.run,"00000000-0000-0000-0000-000000000000")["stages"]["foundation"]
        proof={"manifest_sha256":self.pin,"stack_id":stage_stack(self.run,"foundation"),"provisioning_state":"Succeeded","count":56,
            "resource_ids_sha256":hash_json(sorted(scope,key=lambda x:x["id"])),"at":(self.start+timedelta(minutes=2)).isoformat()}
        evidence={"submission":marker,"verified_foundation":proof,"submission_sha256":hash_json(marker),"verified_foundation_sha256":hash_json(proof)}
        self.cost.update(first_write_evidence=evidence,first_write_evidence_sha256=hash_json(evidence))
        self.pin_query()
        self.assertEqual(str(self.gate()),"4613.06")
        # Even a real-shaped verified first-write proof cannot authorize a
        # second "foundation" first write with nonzero current attribution.
        with patch("t41_launch_gate.reviewed",side_effect=lambda m,p:(self.run,{}) if m=={} else reviewed(m,p)),patch("t41_launch_gate.verify_ci"):
            with self.assertRaisesRegex(ValueError,"nonzero current-run posting before first write"):
                verify_stage({},self.pin,self.commit,"foundation",{"ci":{},"cost":self.cost,"approval":self.approval},self.now)
        proof["count"]=55;evidence["verified_foundation_sha256"]=hash_json(proof);self.cost["first_write_evidence_sha256"]=hash_json(evidence)
        with self.assertRaises(ValueError):self.gate()
        proof["count"]=56;evidence["verified_foundation_sha256"]=hash_json(proof);self.cost["first_write_evidence_sha256"]=hash_json(evidence)
        self.groups["fdrt40-c41f23d11-proof"]="500.00";self.pin_query()
        # Later prior posting is not allowed to release old liability without fresh review.
        with self.assertRaisesRegex(ValueError,"cumulative"):self.gate()
    def test_planning_only_and_wrong_distinct_approvals_rejected(self):
        for key,value in (("project_cap_inr","10500"),("project_cap_inr","12501"),("maximum_total_inr","1999"),
                          ("budget_action","planning-only"),("fresh_paid_run_approved",False),("budget_approval_message_id",self.pid),
                          ("message_id",self.bid),("planning_cap_approval_message_id",None),("manifest_sha256","e"*64),
                          ("commit","f"*40),("release_profile","video"),("approved_by",1)):
            old=self.approval[key];self.approval[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):self.gate()
            self.approval[key]=old
    def test_fresh_t0_scope_and_reviewed_evidence(self):
        for target,key,value in ((self.budget,"observed_at",(self.start-timedelta(hours=2,seconds=1)).isoformat()),
                    (self.budget,"planned_start",(self.start+timedelta(minutes=1)).isoformat()),
                    (self.budget,"source_commit","f"*40),(self.budget,"delivery_timestamp_verified",False),
                    (self.planning,"planning_only",False),(self.approval,"observed_at",(self.start+timedelta(minutes=11)).isoformat()),
                    (self.cost,"observed_at",(self.now-timedelta(minutes=31)).isoformat()),
                    (self.r,"credit_observed_at",(self.start-timedelta(minutes=31)).isoformat()),
                    (self.r,"remaining_credit_inr","2000")):
            old=target[key];target[key]=value;self.repin()
            with self.subTest(key=key),self.assertRaises(ValueError):self.gate()
            target[key]=old;self.repin()
    def test_prior_cleanup_gross_and_exact_attribution(self):
        for k,v in (("d11_teardown_verified",False),("d11_admin_cleanup_verified",False),
                    ("d11_stacks_absent",False),("d11_roles_absent",False),("d11_resources_absent_count",133),
                    ("d11_liability_independently_reviewed",False),("d11_liability_evidence_sha256",None),
                    ("d11_gross_liability_upper_bound_inr","1999"),("d11_attributed_posted_inr","545.45"),
                    ("d11_unposted_inr","0"),("d08_gross_liability_upper_bound_inr","1099"),
                    ("d08_attributed_posted_inr","311.57"),("remaining_old_unsettled_inr","3065.33"),
                    ("d09_no_paid_stacks_verified",False),("d10_admin_cleanup_verified",False)):
            old=self.r[k];self.r[k]=v;self.repin()
            with self.subTest(key=k),self.assertRaises(ValueError):self.gate()
            self.r[k]=old;self.repin()
        for k,v in (("unsettled_reserve","5308.33"),("prior_tax_reserve","499.99"),("estimated_total_with_tax","2000.01")):
            old=self.cost[k];self.cost[k]=v
            with self.assertRaises(ValueError):self.gate()
            self.cost[k]=old
    def test_foreign_duplicate_paginated_and_monotonic_queries(self):
        original=deepcopy(self.cost)
        for bad in ("foreign","fdrt40-c41f23d12-proof","rag_foundry_test"):
            self.cost["posted_query"]["rows"].append({"ResourceGroupName":bad,"PreTaxCost":"0","Currency":"INR"})
            with self.assertRaises(ValueError):self.gate()
            self.cost=deepcopy(original)
        self.cost["posted_query"]["nextLink"]="extra"
        with self.assertRaises(ValueError):self.gate()
        self.cost=deepcopy(original);del self.cost["d12_cost_ledger"]
        with self.assertRaises(ValueError):self.gate()
        self.cost=original
        self.groups["fdrt40-c41f23d11-proof"]="299.99";self.pin_query()
        with self.assertRaises(ValueError):self.gate()
        self.groups=self.prior.copy();self.groups["fdrt40-c41f23d10-proof"]="1";self.pin_query()
        with self.assertRaises(ValueError):self.gate()
        self.groups=self.prior.copy();self.groups["foundry-rag-stg-d12-proof"]="2000.01";self.pin_query()
        with self.assertRaisesRegex(ValueError,"attribution"):self.gate()

    def test_deterministic_plan_and_actual_history_mutations_rejected(self):
        original=deepcopy(self.cost["budget_plan"])
        self.cost["budget_plan"]["project_cap_inr"]="13000"
        bad=hash_json(self.cost["budget_plan"])
        self.cost["budget_plan_sha256"]=self.approval["budget_plan_sha256"]=self.budget["budget_plan_sha256"]=bad
        self.repin()
        with self.assertRaisesRegex(ValueError,"deterministic budget plan"):self.gate()
        self.cost["budget_plan"]=original
        self.cost["budget_plan_sha256"]=self.approval["budget_plan_sha256"]=self.budget["budget_plan_sha256"]=self.plan_hash
        self.repin()
        for field,subkey in (("d11_runtime_cleanup_evidence","count"),("d11_admin_cleanup_evidence","github_variables_absent"),
                             ("d11_incurred_evidence","quote_total_with_tax"),("d11_manifest","run")):
            original=deepcopy(self.r[field]);self.r[field][subkey]="forged"
            # Even re-pinning the forged object cannot match immutable prior evidence.
            self.r["d11_cleanup_evidence_sha256"]=hash_json(self.r["d11_runtime_cleanup_evidence"])
            self.r["d11_admin_cleanup_evidence_sha256"]=hash_json(self.r["d11_admin_cleanup_evidence"])
            self.repin()
            with self.subTest(field=field),self.assertRaises(ValueError):self.gate()
            self.r[field]=original
            self.r["d11_cleanup_evidence_sha256"]=hash_json(self.r["d11_runtime_cleanup_evidence"])
            self.r["d11_admin_cleanup_evidence_sha256"]=hash_json(self.r["d11_admin_cleanup_evidence"])
            self.repin()
        self.r["d11_liability_evidence"]["gross_reserve_inr"]="2100"
        self.r["d11_liability_evidence_sha256"]=hash_json(self.r["d11_liability_evidence"]);self.repin()
        with self.assertRaisesRegex(ValueError,"actual liability payload differs"):self.gate()
    def test_raw_grouped_provenance_cannot_be_replaced_by_normalized_claim(self):
        q=self.cost["posted_query"];q["provenance"]["request"]["dataset"]["filter"]["dimensions"]["values"].pop()
        q["provenance"]["request_sha256"]=hash_json(q["provenance"]["request"])
        with self.assertRaisesRegex(ValueError,"provenance"):self.gate()
        self.pin_query()
        q=self.cost["posted_query"];q["rows"][0]["PreTaxCost"]="999"
        with self.assertRaisesRegex(ValueError,"normalization"):self.gate()
        self.pin_query()
        q=self.cost["posted_query"];q["provenance"]["raw_response_sha256"]="a"*64
        with self.assertRaisesRegex(ValueError,"provenance"):self.gate()

if __name__=="__main__":unittest.main()
