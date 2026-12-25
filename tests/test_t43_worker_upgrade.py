from dataclasses import replace
from io import BytesIO
import json
from zipfile import ZIP_DEFLATED,ZipInfo
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from foundry_rag.staging_recovery import Scope,RecoveryError
from foundry_rag.t43_worker_upgrade import (PackagePin,DrainEvidence,WorkerReadback,
                                             PostUpgradeEvidence,canonical_etag,
                                             verify_blob_etag,verify_active_package_link,
                                             package_pin,run_upgrade,zip_content_manifest,verify_deployed_content,_hash)


class TestWorkerUpgrade(unittest.TestCase):
    def setUp(self):
        self.scope=Scope.synthetic("c41local1")
        self.subscription="9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9"
        self.manifest="a"*64
        self.old_raw=self.make_zip("b"*40)
        self.new_raw=self.make_zip("e"*40)
        self.raws={"b"*40:self.old_raw,"e"*40:self.new_raw}
        self.old=PackagePin("b"*40,"b"*64,"c"*64,"d"*64,*zip_content_manifest(self.old_raw,"b"*40))
        self.candidate=PackagePin("e"*40,"e"*64,"c"*64,"d"*64,*zip_content_manifest(self.new_raw,"e"*40))
        self.host="f"*64
        self.fence_epoch=1000
        self.source="1"*64
        self.version="2026-12-23T01:00:00Z"
        self.resource=f"/subscriptions/{self.subscription}/resourceGroups/{self.scope.resource_group}/providers/Microsoft.Web/sites/{self.scope.worker}"
        self.fence_row={"run":self.scope.run_id,"manifest_sha256":self.manifest,"worker_resource":self.resource,
            "api_resource":self.resource.split("/providers/")[0]+"/providers/Microsoft.App/containerApps/"+self.scope.app,
            "api_state":"Stopped","api_replicas":0,"git_active_executions":0,"replay_timer_disabled":True,
            "reconcile_timer_disabled":True,"private_uploads_unavailable":True,"no_other_input_writer":True,
            "git_webhook_disabled":True,"observed_epoch_ms":self.fence_epoch,"owner_approval_id":"Sentinel_"+"1"*32,
            **dict.fromkeys(("api_readback_sha256","worker_settings_readback_sha256","git_execution_readback_sha256",
                               "input_writer_readback_sha256"),"9"*64)}
        self.fence=_hash(self.fence_row)
        self.worker=WorkerReadback(self.resource,"Running",self.old.commit,sha256(self.old_raw).hexdigest(),self.host,0,True)
        self.queue=DrainEvidence(0,0,0,2,0,0,1001,self.fence,0,0,0)
        self.etag="0xAbC"
        self.changed_fence=False
        self.changed_etag=False
        self.calls=[]
        self.gate_ok=True
        self.fail_submit=False
        self.fail_readback=False
        self.result=PostUpgradeEvidence(self.source,self.version,"2"*64,1,1,1,
                                         self.candidate.commit,sha256(self.new_raw).hexdigest(),True,True,True)

    def gate(self,scope,manifest,old,candidate,source,version):
        self.assertEqual((scope,manifest,old,candidate,source,version),
                         (self.scope,self.manifest,self.old,self.candidate,self.source,self.version))
        return {"run":scope.run_id,"manifest_sha256":manifest,"old_sha256":old.sha256,
                "candidate_sha256":candidate.sha256,"worker_resource":self.resource,
                "fixture_source":source,"fixture_version":version,
                "maintenance_fence_sha256":self.fence,"fence_epoch_ms":self.fence_epoch,
                "maintenance_verified_epoch_ms":self.observed_epoch_ms(),"maintenance_recheck_sha256":"8"*64,
                "maintenance_fence":{**self.fence_row,"api_state":"Running"} if self.changed_fence and self.calls else self.fence_row,
                **{k:self.gate_ok for k in ("cleanup_armed","cost_approved","protected_package_pins_verified",
                      "private_scm_verified","producer_writes_blocked","replay_dispatch_blocked","one_run_approved")}}
    def make_zip(self,commit):
        data=BytesIO()
        with ZipFile(data,"w") as z:
            z.writestr("FOUNDRY_SOURCE_COMMIT",commit+"\n")
            z.writestr("test.txt","synthetic")
        return data.getvalue()
    def active_package_link(self,scope):
        deploy=("1"*8+"-1111-1111-1111-"+"1"*12) if self.worker.package_commit==self.old.commit else ("2"*8+"-2222-2222-2222-"+"2"*12)
        raw=self.raws[self.worker.package_commit]
        return {"run":scope.run_id,"manifest_sha256":self.manifest,"worker_resource":self.resource,
            "deployment_container":"fdrt40fn"+scope.run_id+"/function-packages","active_verified":True,
            "complete":True,"deployment_status":4,"deployment_event_id":deploy,"active_blob_name":deploy+".zip",
            "deployment_package_bytes":len(raw),"active_blob_etag":self.etag,
            "etag_raw_sha256":sha256(self.etag.encode()).hexdigest(),
            "etag_canonical_sha256":sha256(self.etag.encode()).hexdigest()}
    def package_blob_properties(self,scope,name):
        return {"size":len(self.raws[self.worker.package_commit]),"etag":'"'+self.etag+'"'}
    def read_package_blob(self,scope,name,raw_etag,size):
        self.assertEqual(raw_etag,'"'+self.etag+'"')
        return self.raws[self.worker.package_commit]
    def observed_epoch_ms(self):return 1001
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
            self.worker=WorkerReadback(self.resource,"Running",candidate.commit,sha256(self.new_raw).hexdigest(),self.host,0,True)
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
        self.queue=DrainEvidence(0,0,0,0,0,0,1001,self.fence,0,0,0)
        self.gate_ok=False
        with self.assertRaises(RecoveryError): self.run_stage()
        self.assertEqual(self.calls,[])

    def test_idle_snapshot_without_producer_replay_fence_is_rejected(self):
        self.queue=replace(self.queue,maintenance_fence_sha256="")
        with self.assertRaisesRegex(RecoveryError,"post-fence"):
            self.run_stage()
        self.queue=replace(self.queue,maintenance_fence_sha256=self.fence,observed_epoch_ms=999)
        with self.assertRaisesRegex(RecoveryError,"post-fence"):
            self.run_stage()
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

    def test_mid_fence_change_blocks_submission(self):
        self.changed_fence=True
        with self.assertRaisesRegex(RecoveryError,"fence"):
            self.run_stage()
        self.assertEqual(self.calls,["stop"])
    def test_conditional_package_content_or_active_link_mismatch_stops_before_mutation(self):
        old=self.old_raw
        self.raws[self.old.commit]=self.new_raw
        with self.assertRaises(RecoveryError):self.run_stage()
        self.raws[self.old.commit]=old
        self.assertEqual(self.calls,[])
        original=self.active_package_link
        self.active_package_link=lambda scope:{**original(scope),"active_blob_name":"unlinked.zip"}
        with self.assertRaisesRegex(RecoveryError,"link"):
            self.run_stage()
        self.assertEqual(self.calls,[])
    def test_post_conditional_read_etag_change_rejected(self):
        calls=[]
        original=self.package_blob_properties
        def props(scope,name):
            calls.append(name)
            row=original(scope,name)
            if len(calls)==2:row["etag"]='"0xabc"'
            return row
        self.package_blob_properties=props
        with self.assertRaisesRegex(RecoveryError,"ETag changed"):self.run_stage()
        self.assertEqual(self.calls,[])
    def test_cutoff_before_mutation(self):
        with self.assertRaisesRegex(RecoveryError,"cutoff"):
            self.run_stage(deadline=0)
        self.assertEqual(self.calls,[])


class TestPackageContract(unittest.TestCase):
    def test_etag_allows_only_one_documented_quote_pair(self):
        expected="0x8DCAFE";pin=sha256(expected.encode()).hexdigest()
        self.assertEqual(canonical_etag('"0x8DCAFE"'),expected)
        self.assertEqual(verify_blob_etag('"0x8DCAFE"',expected,pin,pin),'"0x8DCAFE"')
        for value in (' W/"0x8DCAFE"','W/"0x8DCAFE"','""0x8DCAFE""',
                      '"0x8DCAFE','0x8DCAFE"','etag',''):
            with self.subTest(value=value),self.assertRaises(RecoveryError):
                canonical_etag(value)
    def test_changed_case_etag_and_active_link_fail_closed(self):
        expected='"0x8DCAFE"';pin=sha256(b"0x8DCAFE").hexdigest();raw_pin=sha256(expected.encode()).hexdigest()
        for changed in ('"0x8DCAFF"','"0x8dcafe"'):
            with self.assertRaisesRegex(RecoveryError,"changed"):
                verify_blob_etag(changed,expected,pin,raw_pin)
        with self.assertRaisesRegex(RecoveryError,"changed"):
            verify_blob_etag("0x8DCAFE",expected,pin,pin)
        deployment="11111111-1111-1111-1111-111111111111";name=deployment+".zip"
        link={"active_verified":True,"complete":True,"deployment_status":4,"deployment_event_id":deployment,
              "active_blob_name":name,"deployment_package_bytes":4096,"active_blob_etag":expected}
        digest=verify_active_package_link(link,deployment_id=deployment,blob_name=name,size=4096,
            etag_raw="0x8DCAFE",etag_canonical_sha256=pin,etag_raw_sha256=raw_pin)
        self.assertEqual(len(digest),64)
        with self.assertRaisesRegex(RecoveryError,"link differs"):
            verify_active_package_link({**link,"active_blob_name":"other.zip"},deployment_id=deployment,
                blob_name=name,size=4096,etag_raw=expected,etag_canonical_sha256=pin,etag_raw_sha256=raw_pin)
    def test_canonical_repack_aliases_and_unsafe_paths(self):
        commit="a"*40
        def raw(entries):
            data=BytesIO()
            with ZipFile(data,"w",compression=ZIP_DEFLATED) as z:
                for name,text in entries:z.writestr(name,text)
            return data.getvalue()
        original=raw([("FOUNDRY_SOURCE_COMMIT",commit+"\n"),("a.txt","same")])
        repacked=raw([("./",b""),("./a.txt","same"),("./FOUNDRY_SOURCE_COMMIT",commit+"\n")])
        self.assertNotEqual(original,repacked)
        self.assertEqual(zip_content_manifest(original,commit),zip_content_manifest(repacked,commit))
        for bad in ([("../bad","x")],[("a","x"),("./a","y")],[("a","x"),("a/b","y")],
                    [("C:/bad","x")],[("a/../x","y")],[("a\\bad","x")]):
            with self.assertRaises(RecoveryError):zip_content_manifest(raw([("FOUNDRY_SOURCE_COMMIT",commit+"\n"),*bad]),commit)
        data=BytesIO()
        with ZipFile(data,"w") as z:
            z.writestr("FOUNDRY_SOURCE_COMMIT",commit+"\n")
            item=ZipInfo("link");item.create_system=3;item.external_attr=0o120777<<16
            z.writestr(item,"target")
        with self.assertRaisesRegex(RecoveryError,"unsafe ZIP member type"):
            zip_content_manifest(data.getvalue(),commit)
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
