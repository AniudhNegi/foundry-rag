"""Synthetic-only exact D12 cost/approval regression; no actual approval, cloud or credentials."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from copy import deepcopy
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from t41_launch_gate import verify_cost,D12_PROJECT_GROUPS,D12_RUN_GROUPS,D11_RUN_GROUPS
from t41_inventory import FiveModalityStagingRun
from t43_dual_package import hash_json

class D12Budget(unittest.TestCase):
    def setUp(self):
        self.start=datetime(2099,1,1,tzinfo=timezone.utc)
        self.now=self.start+timedelta(minutes=5)
        self.run=FiveModalityStagingRun.new("c41f23d12",self.start,"a"*32,self.start+timedelta(hours=2))
        self.commit="b"*40;self.pin="c"*64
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
            "delivery_timestamp_verified":True,"planning_cap_approval_message_id":self.pid,"observed_at":self.b_at}
        self.approval={**self.bound,"approved_by":69972736,"synthetic_only":True,"single_run":True,
            "combined_tasks":["T41","T42","T43"],"release_profile":"five-modalities-video-parked",
            "project_cap_inr":"12500","maximum_total_inr":"2000","budget_action":"one-paid-run",
            "fresh_paid_run_approved":True,"planning_cap_approval_message_id":self.pid,
            "budget_approval_message_id":self.bid,"message_id":self.lid,
            "budget_approval_observed_at":self.b_at,"observed_at":(self.start+timedelta(minutes=1)).isoformat()}
        # All numbers below are synthetic arithmetic test inputs, not actual liabilities.
        self.prior=dict.fromkeys(D12_PROJECT_GROUPS,"0")
        self.prior.update({"rag_foundry_test":"3221.40","fdrt40-c41f23d06-proof":"434.66",
            "fdrt40-c41f23d08-proof":"311.56","fdrt40-c41f23d11-proof":"300.00","fdrt40-c41f23d11-infra":"245.44"})
        self.groups=self.prior.copy()
        self.r={**self.bound,"project_cap_inr":"12500","planning_cap_approval_message_id":self.pid,
             "budget_approval_message_id":self.bid,"observed_at":self.review_at,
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
        self.cost={"run":self.run.run_id,"source_commit":self.commit,"manifest_sha256":self.pin,"currency":"INR",
            "observed_at":(self.start-timedelta(minutes=2)).isoformat(),"project_cap_inr":"12500","maximum_total_inr":"2000",
            "unsettled_reserve":"5308.34","prior_tax_reserve":"500","estimated_total_with_tax":"1750.61",
            "unposted_usage_accounted_for":True,"budget_approval_message_id":self.bid,"budget_approval_observed_at":self.b_at,
            "planning_cap_approval_evidence":self.planning,"budget_approval_evidence":self.budget,"liability_reconciliation":self.r}
        self.pin_prior();self.pin_query();self.repin()
    @staticmethod
    def total(groups):return str(sum((Decimal(x) for x in groups.values()),Decimal(0)))
    def query(self,groups,at):
        return {"observed_at":at,"group_scope":sorted(D12_PROJECT_GROUPS),"nextLink":None,
            "rows":[{"ResourceGroupName":k,"PreTaxCost":v,"Currency":"INR"} for k,v in sorted(groups.items()) if Decimal(v)!=0]}
    def pin_prior(self):
        q=self.query(self.prior,self.review_at)
        self.r.update(reviewed_posted_query=q,posted_group_receipt_sha256=hash_json(q),posted_at_reconciliation_inr=self.total(self.prior))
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
        self.assertEqual(str(self.gate()),"4613.06")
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

if __name__=="__main__":unittest.main()
