"""Exact D12 naming route and fail-closed paid launch/teardown policy."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import os,subprocess,sys,textwrap
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from foundry_rag.staging_names import names_for,D12_RUN
from cd_private_publish_gate import protected_run
from t41_inventory import FiveModalityStagingRun
from t41_launch_gate import verify_cost
from t40_launch_gate import verify_cleanup
from t41_teardown import reviewed_cleanup

class D12Protected(TestCase):
    def setUp(self):
        self.now=datetime(2026,12,26,tzinfo=timezone.utc)
        self.run=FiveModalityStagingRun.new(D12_RUN,self.now,"1"*32,self.now+timedelta(minutes=10))
        self.names=names_for(D12_RUN)
        self.relay="sb://"+self.names.relay+".servicebus.windows.net/release"
    def timing(self,relay,**changes):
        workflow=(ROOT/".github/workflows/t40-private-publish.yml").read_text()
        body=textwrap.dedent(workflow.split("      - name: Verify exact protected approval and run window before building")[1]
                  .split("        run: |\n",1)[1].split("          gh api",1)[0])
        body=body.replace("now=$(date -u +%s)","now=$TEST_NOW")
        now=1798000000
        env={**os.environ,"RELAY_ADDRESS":relay,"TEST_NOW":str(now),"SEND_EPOCH":str(now+5100),
             "EXPIRES_EPOCH":str(now+6600),"APPROVAL_ENVIRONMENT_ID":"123",
             "T43_RESOURCE_STARTED_EPOCH":str(now+300),"T43_RESOURCE_CLEANUP_EPOCH":str(now+15000),
             "T43_RESOURCE_HARD_EXPIRY_EPOCH":str(now+21000)}
        env.update({k:str(v) for k,v in changes.items()})
        return subprocess.run(["bash","-c",body],env=env,capture_output=True).returncode
    def test_exact_d12_route_and_prior_d11_unchanged(self):
        d11="sb://fdrt40-c41f23d11-relay.servicebus.windows.net/release"
        old_alias="sb://fdrt40-c41f23d12-relay.servicebus.windows.net/release"
        wrong_suffix=self.relay.replace("64010","64011")
        self.assertEqual(self.timing(self.relay),0)
        self.assertEqual(self.timing(d11),0)
        self.assertEqual(protected_run(self.relay),D12_RUN)
        self.assertEqual(protected_run(d11),"c41f23d11")
        for bad in (old_alias,wrong_suffix,self.relay.replace("/release","/other")):
            self.assertNotEqual(self.timing(bad),0)
            with self.assertRaises(ValueError):protected_run(bad)
        self.assertNotEqual(self.timing(self.relay,EXPIRES_EPOCH=1798007201),0)
        self.assertNotEqual(self.timing(self.relay,T43_RESOURCE_CLEANUP_EPOCH=1798015001),0)
    def test_d12_naming_not_paid_run_approval(self):
        for evidence in ({},{"project_cap_inr":"10500","fresh_paid_run_approved":True},
                         {"project_cap_inr":"7000","fresh_paid_run_approved":True}):
            with self.assertRaisesRegex(ValueError,"D12 paid staging is not authorized"):
                verify_cost({},evidence,self.now,self.run,"a"*64,"b"*40)
    def test_legacy_cleanup_cannot_authorize_d12_and_scope_mismatch(self):
        with self.assertRaisesRegex(ValueError,"meaningful T41 teardown"):
            verify_cleanup(self.run,"a"*64,"b"*40,{},[],1,{},self.now)
        with patch("t41_teardown.reviewed",return_value=(self.run,{"foundation":[]})):
            self.assertEqual(reviewed_cleanup({},"a"*64)[0],self.run)
        old=SimpleNamespace(run_id=D12_RUN,stack="fdrt40-c41f23d12",resource_group="fdrt40-c41f23d12-proof")
        with patch("t41_teardown.reviewed",return_value=(old,{})):
            with self.assertRaisesRegex(ValueError,"meaningful namespace"):
                reviewed_cleanup({},"a"*64)
