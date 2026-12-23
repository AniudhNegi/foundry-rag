from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from foundry_rag.staging_recovery import Scope,RecoveryError
from foundry_rag.t43_worker_upgrade import (PackagePin,DrainEvidence,WorkerReadback,
                                             PostUpgradeEvidence,package_pin,run_upgrade)


class TestWorkerUpgrade(unittest.TestCase):
    def setUp(self):
        self.scope=Scope.synthetic("c41local1")
        self.subscription="9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9"
        self.manifest="a"*64
        self.old=PackagePin("b"*40,"b"*64,"c"*64,"d"*64)
        self.candidate=PackagePin("e"*40,"e"*64,"c"*64,"d"*64)
        self.host="f"*64
        self.source="1"*64
        self.version="2026-12-23T01:00:00Z"
        self.resource=f"/subscriptions/{self.subscription}/resourceGroups/{self.scope.resource_group}/providers/Microsoft.Web/sites/{self.scope.worker}"
        self.worker=WorkerReadback(self.resource,"Running",self.old.commit,self.old.sha256,self.host,0,True)
        self.queue=DrainEvidence(0,0,0,2,0,0)
        self.calls=[]
        self.gate_ok=True
        self.fail_submit=False
        self.fail_readback=False
        self.result=PostUpgradeEvidence(self.source,self.version,"2"*64,1,1,1,
                                         self.candidate.commit,self.candidate.sha256,True,True,True)

    def gate(self,scope,manifest,old,candidate,source,version):
        self.assertEqual((scope,manifest,old,candidate,source,version),
                         (self.scope,self.manifest,self.old,self.candidate,self.source,self.version))
        return {"run":scope.run_id,"manifest_sha256":manifest,"old_sha256":old.sha256,
                "candidate_sha256":candidate.sha256,"worker_resource":self.resource,
                "fixture_source":source,"fixture_version":version,
                **{k:self.gate_ok for k in ("cleanup_armed","cost_approved","protected_package_pins_verified",
                      "private_scm_verified","producer_writes_blocked","replay_dispatch_blocked","one_run_approved")}}
    def worker_readback(self,scope):
        self.assertEqual(scope,self.scope)
        return self.worker
    def drain_evidence(self,scope):
        self.assertEqual(scope,self.scope)
        return self.queue
    def stop_worker(self,scope):
        self.calls.append("stop")
        self.worker=replace(self.worker,state="Stopped",trigger_ready=False)
    def submit_package_once(self,scope,candidate):
        self.calls.append("submit")
        if self.fail_submit: raise TimeoutError("ambiguous SCM")
        return 202
    def wait_for_deployed_worker(self,scope,candidate,deadline):
        self.calls.append("observe")
        if not self.fail_readback:
            self.worker=WorkerReadback(self.resource,"Running",candidate.commit,candidate.sha256,self.host,0,True)
    def probe_one_fixture(self,scope,source,version,candidate,deadline):
        self.calls.append("probe")
        return self.result

    def run_stage(self,**changes):
        params=dict(expected_group=self.scope.resource_group,subscription=self.subscription,
                    manifest_sha256=self.manifest,old=self.old,candidate=self.candidate,
                    expected_host_scope_hash=self.host,fixture_source=self.source,fixture_version=self.version,
                    transport=self,deadline=10,clock=lambda:1)
        return run_upgrade(self.scope,**{**params,**changes})

    def test_distinct_package_and_drained_worker_one_submit(self):
        receipt=self.run_stage()
        self.assertEqual(self.calls,["stop","submit","observe","probe"])
        self.assertFalse(receipt["staging_validated"])
        self.assertTrue(receipt["one_probe_publication"])
        self.assertEqual(receipt["dead_letter_count"],2)

    def test_compatibility_and_distinct_package_required(self):
        for candidate in (self.old,replace(self.candidate,queue_contract="9"*64),
                          replace(self.candidate,host_contract="9"*64),replace(self.candidate,sha256=self.old.sha256)):
            with self.assertRaises(RecoveryError): self.run_stage(candidate=candidate)
        self.assertEqual(self.calls,[])

    def test_drain_or_gate_blocks_any_mutation(self):
        for queue in (replace(self.queue,active=1),replace(self.queue,scheduled=1),
                      replace(self.queue,durable_inflight=1),replace(self.queue,transfer=1),
                      replace(self.queue,transfer_dead_letter=1)):
            self.queue=queue
            with self.assertRaises(RecoveryError): self.run_stage()
        self.queue=DrainEvidence(0,0,0,0,0,0)
        self.gate_ok=False
        with self.assertRaises(RecoveryError): self.run_stage()
        self.assertEqual(self.calls,[])

    def test_ambiguous_submit_is_not_repeated(self):
        self.fail_submit=True
        with self.assertRaises(TimeoutError): self.run_stage()
        self.assertEqual(self.calls,["stop","submit"])

    def test_scm_accepted_not_running_package_proof(self):
        self.fail_readback=True
        with self.assertRaisesRegex(RecoveryError,"deployed worker"): self.run_stage()
        self.assertEqual(self.calls,["stop","submit","observe"])

    def test_duplicate_publication_fails_closed(self):
        self.result=replace(self.result,publication_count=2)
        with self.assertRaises(RecoveryError): self.run_stage()
        self.assertEqual(self.calls,["stop","submit","observe","probe"])

    def test_cutoff_before_mutation(self):
        with self.assertRaisesRegex(RecoveryError,"cutoff"):
            self.run_stage(deadline=0)
        self.assertEqual(self.calls,[])


class TestPackageContract(unittest.TestCase):
    def test_exact_commit_sha_and_queue_contract_from_source(self):
        root=Path(__file__).resolve().parents[1]
        files={"host.json":root/"infra/t23-worker/host.json",
               "function_app.py":root/"infra/t23-worker/function_app.py",
               "foundry_rag/durable_pdf_worker.py":root/"src/foundry_rag/durable_pdf_worker.py"}
        with TemporaryDirectory() as tmp:
            old,new=Path(tmp)/"old.zip",Path(tmp)/"new.zip"
            def make(path,commit,extra=""):
                with ZipFile(path,"w") as bundle:
                    bundle.writestr("FOUNDRY_SOURCE_COMMIT",commit+"\n")
                    for name,p in files.items(): bundle.writestr(name,p.read_text()+(extra if name=="foundry_rag/durable_pdf_worker.py" else ""))
                return package_pin(path,commit,sha256(path.read_bytes()).hexdigest())
            a,b=make(old,"a"*40),make(new,"b"*40,"\n# synthetic unrelated code marker\n")
            self.assertNotEqual(a.sha256,b.sha256)
            self.assertEqual(a.queue_contract,b.queue_contract)
            self.assertEqual(a.host_contract,b.host_contract)
            with self.assertRaises(RecoveryError): package_pin(new,"a"*40,b.sha256)
            with self.assertRaises(RecoveryError): package_pin(new,"b"*40,"f"*64)
