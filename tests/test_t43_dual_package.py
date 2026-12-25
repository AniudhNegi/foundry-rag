from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json
import sys
from hashlib import sha256

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"scripts"))
from t43_dual_package import (BASELINE,BEHAVIOR,checked_manifest,digest,hash_json,
                              inspected_package,packing,unpacking,verify_package,package_blob_name,submit_candidate_once,zip_content_manifest)
from foundry_rag.t43_worker_upgrade import package_pin,zip_content_manifest as runtime_zip_manifest


class TestDualFrame(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.d=Path(self.tmp.name);self.run="c41fmock1";self.commit="b"*40
        self.images=self.d/"images";self.images.write_bytes(b"fake-oci-frame")
        self.old=self.d/"old.zip";self.new=self.d/"new.zip"
        self.wire=self.d/"wire";self.receipt=self.d/"receipt"
        self.package(self.old,BASELINE)
        self.package(self.new,self.commit,change=True)

    def package(self,path,commit,change=False,host_change=False):
        names={"host.json":root/"infra/t23-worker/host.json",
               "function_app.py":root/"infra/t23-worker/function_app.py",
               "foundry_rag/durable_pdf_worker.py":root/"src/foundry_rag/durable_pdf_worker.py"}
        names.update({name:root/"src"/name for name in BEHAVIOR})
        with ZipFile(path,"w") as bundle:
            bundle.writestr("FOUNDRY_SOURCE_COMMIT",commit+"\n")
            for name,p in names.items():
                raw=p.read_bytes()
                if change and name==BEHAVIOR[0]:raw+=b"\n# actual worker adapter source delta\n"
                if host_change and name=="host.json":
                    host=json.loads(raw);host["extensions"]["serviceBus"]["maxConcurrentSessions"]=2;raw=json.dumps(host).encode()
                bundle.writestr(name,raw)

    def pack(self):
        return packing(self.run,self.commit,self.images,self.old,self.new,"c"*64,"d"*64,self.wire,self.receipt)

    def split(self,manifest,pin=None,wire_sha=None):
        paths=tuple(self.d/x for x in ("out-images","out-old","out-new"))
        unpacking(self.wire,wire_sha or digest(self.wire),manifest,pin or hash_json(manifest),
                  self.run,self.commit,*paths)
        return paths

    def test_roundtrip_exact_two_worker_packages_and_distinct_blob_names(self):
        manifest=self.pack();paths=self.split(manifest)
        self.assertEqual([p.read_bytes() for p in paths],[self.images.read_bytes(),self.old.read_bytes(),self.new.read_bytes()])
        for role,source,path in (("baseline",BASELINE,paths[1]),("candidate",self.commit,paths[2])):
            row=verify_package(path,manifest,hash_json(manifest),self.run,self.commit,role)
            self.assertEqual(row["commit"],source)
            pin=package_pin(path,source,digest(path))
            self.assertEqual((row["queue_contract"],row["host_contract"]),(pin.queue_contract,pin.host_contract))
            self.assertEqual((row["content_manifest_sha256"],row["file_count"]),(pin.content_manifest_sha256,pin.file_count))
            self.assertEqual(zip_content_manifest(path.read_bytes(),source),runtime_zip_manifest(path.read_bytes(),source))
            self.assertEqual(package_blob_name(row),"upgrade-"+digest(path)+".zip")
        self.assertNotEqual(package_blob_name(manifest["baseline"]),package_blob_name(manifest["candidate"]))

    def test_wrong_manifest_pin_or_corrupt_wire_exposes_no_output(self):
        manifest=self.pack()
        with self.assertRaises(ValueError):self.split(manifest,pin="f"*64)
        raw=bytearray(self.wire.read_bytes());raw[-1]^=1;self.wire.write_bytes(raw)
        with self.assertRaises(ValueError):self.split(manifest)
        self.assertFalse(any((self.d/name).exists() for name in ("out-images","out-old","out-new")))

    def test_same_worker_behavior_or_incompatible_host_fails_before_frame(self):
        self.package(self.new,self.commit,change=False)
        with self.assertRaisesRegex(ValueError,"materially compatible"):self.pack()
        self.package(self.new,self.commit,change=True,host_change=True)
        with self.assertRaisesRegex(ValueError,"host contract"):self.pack()
        self.assertFalse(self.wire.exists())

    def test_legacy_and_wrong_source_rejected(self):
        manifest=self.pack()
        for run,source in (("c41old99",self.commit),(self.run,"e"*40)):
            with self.assertRaises(ValueError):checked_manifest(manifest,hash_json(manifest),run,source)
        with self.assertRaises(ValueError):verify_package(self.old,manifest,hash_json(manifest),self.run,self.commit,"candidate")

    def test_candidate_submission_guard_one_attempt_no_ambiguous_retry(self):
        manifest=self.pack();pin=hash_json(manifest);old,new=manifest["baseline"],manifest["candidate"]
        authority={"run":self.run,"source":self.commit,"dual_manifest_sha256":pin,
                   "old_package_sha256":old["sha256"],"candidate_package_sha256":new["sha256"],
                   "worker_resource":f"/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/fdrt40-{self.run}-proof/providers/Microsoft.Web/sites/fdrt40-{self.run}-fn",
                   "observed_epoch":1000,"cutoff_epoch":1250,"cleanup_epoch":1400,
                   **dict.fromkeys(("one_execution_approved","old_worker_stopped","queue_drained","durable_drained",
                     "private_scm_verified","producer_writes_blocked","replay_dispatch_blocked",
                     "independent_cleanup_armed","budget_verified"),True)}
        inventory="7"*64;resource=authority["worker_resource"]; common={"run":self.run,"manifest_sha256":inventory,"worker_resource":resource}
        fence={**common,"api_resource":resource.split("/providers/")[0]+"/providers/Microsoft.App/containerApps/fdrt40-"+self.run+"-api",
            "api_state":"Stopped","api_replicas":0,"git_active_executions":0,"replay_timer_disabled":True,
            "reconcile_timer_disabled":True,"private_uploads_unavailable":True,"no_other_input_writer":True,"git_webhook_disabled":True,
            "observed_epoch_ms":999000,"owner_approval_id":"Sentinel_"+"1"*32,
            **dict.fromkeys(("api_readback_sha256","worker_settings_readback_sha256","git_execution_readback_sha256","input_writer_readback_sha256"),"9"*64)}
        drain={**common,"maintenance_fence_sha256":hash_json(fence),"worker_state":"Stopped","observed_epoch_ms":999900,
            "dead_letter":1,"baseline_dead_letter":1,**dict.fromkeys(("active","scheduled","transfer","transfer_dead_letter",
            "durable_inflight","durable_queue_count","replay_outbox","nonterminal_ingestion"),0),
            **dict.fromkeys(("worker_state_readback_sha256","broker_readback_sha256","durable_readback_sha256","outbox_readback_sha256"),"8"*64)}
        deploy="11111111-1111-1111-1111-111111111111";etag="0xAbC";quoted='"'+etag+'"'
        link={**common,"deployment_container":"fdrt40fn"+self.run+"/function-packages","active_verified":True,"complete":True,
             "deployment_status":4,"deployment_event_id":deploy,"active_blob_name":deploy+".zip","deployment_package_bytes":old["bytes"],
             "active_blob_etag":quoted,"etag_canonical_sha256":sha256(etag.encode()).hexdigest(),"etag_raw_sha256":sha256(quoted.encode()).hexdigest()}
        baseline={"run":self.run,"manifest_sha256":inventory,"active_link":link,"active_link_sha256":hash_json(link),
            "source_commit":old["commit"],"scanned_package_sha256":old["sha256"],"deployed_zip_sha256":"6"*64,
            "deployed_bytes":old["bytes"],"content_manifest_sha256":old["content_manifest_sha256"],"file_count":old["file_count"],
            "before_etag_raw":etag,"after_etag_raw":quoted,"before_etag_raw_sha256":sha256(etag.encode()).hexdigest(),
            "after_etag_raw_sha256":sha256(quoted.encode()).hexdigest(),"observed_epoch_ms":999900}
        authority.update(inventory_manifest_sha256=inventory,maintenance_fence=fence,maintenance_fence_sha256=hash_json(fence),
            post_fence_drain=drain,post_fence_drain_sha256=hash_json(drain),baseline_package_readback=baseline,baseline_package_readback_sha256=hash_json(baseline))
        receipt=self.d/"submit-once"; calls=[]
        def send(*args):
            calls.append(args)
            raise TimeoutError("ambiguous SCM")
        def execute(gate,clock=lambda:1050):
            return submit_candidate_once(self.new,manifest,pin,self.run,self.commit,gate,hash_json(gate),
                   receipt,submit=send,token_provider=lambda:"token",clock=clock)
        with self.assertRaisesRegex(ValueError,"gate"):
            execute({**authority,"queue_drained":False})
        with self.assertRaisesRegex(ValueError,"cutoff"):
            execute(authority,clock=lambda:1200)
        wrong={**baseline,"after_etag_raw":'"0xabc"',"after_etag_raw_sha256":sha256(b'"0xabc"').hexdigest()}
        with self.assertRaisesRegex(ValueError,"ETag changed"):
            execute({**authority,"baseline_package_readback":wrong,"baseline_package_readback_sha256":hash_json(wrong)})
        bad={**drain,"observed_epoch_ms":998999}
        with self.assertRaisesRegex(ValueError,"post-fence"):
            execute({**authority,"post_fence_drain":bad,"post_fence_drain_sha256":hash_json(bad)})
        with self.assertRaisesRegex(ValueError,"concrete"):
            execute({k:v for k,v in authority.items() if not k.startswith("baseline_package_readback")})
        legacy={**manifest,"schema":"t43-dual-worker-v1",
                **{k:{n:v for n,v in manifest[k].items() if n not in ("content_manifest_sha256","file_count")} for k in ("baseline","candidate")}}
        checked_manifest(legacy,hash_json(legacy),self.run,self.commit)
        with self.assertRaisesRegex(ValueError,"requires protected"):
            submit_candidate_once(self.new,legacy,hash_json(legacy),self.run,self.commit,authority,hash_json(authority),receipt,
                                  submit=send,token_provider=lambda:"token",clock=lambda:1050)
        self.assertFalse(receipt.exists());self.assertEqual(calls,[])
        with self.assertRaises(TimeoutError):execute(authority)
        self.assertTrue(receipt.exists())
        with self.assertRaisesRegex(ValueError,"already attempted"):execute(authority)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][:4],(self.new,new["sha256"],self.run,authority["cutoff_epoch"]))


class TestProtectedDualPolicy(TestCase):
    def timing(self,run="c41fmock1",**changes):
        import os,subprocess,textwrap
        workflow=(root/".github/workflows/t40-private-publish.yml").read_text()
        # Execute the exact guarded shell prefix, excluding the external
        # GitHub approval read. Fixed clock; no CLI, network or resource writes.
        body=textwrap.dedent(workflow.split("      - name: Verify exact protected approval and run window before building")[1]
                  .split("        run: |\n",1)[1].split("          gh api",1)[0])
        body=body.replace("now=$(date -u +%s)","now=$TEST_NOW")
        now=1798000000
        env={**os.environ,"RELAY_ADDRESS":f"sb://fdrt40-{run}-relay.servicebus.windows.net/release",
             "TEST_NOW":str(now),"SEND_EPOCH":str(now+5100),"EXPIRES_EPOCH":str(now+6600),
             "APPROVAL_ENVIRONMENT_ID":"123","T43_RESOURCE_STARTED_EPOCH":str(now+300),
             "T43_RESOURCE_CLEANUP_EPOCH":str(now+15000),"T43_RESOURCE_HARD_EXPIRY_EPOCH":str(now+21000)}
        env.update({k:str(v) for k,v in changes.items()})
        return subprocess.run(["bash","-c",body],env=env,capture_output=True).returncode

    def test_five_sender_90min_bounded_legacy_unchanged(self):
        now=1798000000
        self.assertEqual(self.timing(),0)  # pre-metered 85min send
        self.assertNotEqual(self.timing(run="c41old99"),0)
        self.assertEqual(self.timing(run="c41old99",SEND_EPOCH=now+1800,EXPIRES_EPOCH=now+3600),0)
        self.assertNotEqual(self.timing(SEND_EPOCH=now+5401),0)
        self.assertNotEqual(self.timing(SEND_EPOCH=now),0)
        workflow=(root/".github/workflows/t40-private-publish.yml").read_text()
        self.assertIn("&& 120 || 45",workflow)
        self.assertIn("now + 480 < EXPIRES_EPOCH",workflow)

    def test_five_hard_expiry_and_cleanup_cutoffs_fail_closed(self):
        now=1798000000
        for changes in ({"T43_RESOURCE_HARD_EXPIRY_EPOCH":now+21001},
                        {"T43_RESOURCE_HARD_EXPIRY_EPOCH":now+20999},
                        {"T43_RESOURCE_CLEANUP_EPOCH":now+15001},
                        {"T43_RESOURCE_CLEANUP_EPOCH":now+6200},
                        {"T43_RESOURCE_STARTED_EPOCH":now+5400},
                        {"EXPIRES_EPOCH":now+7201},
                        {"T43_RESOURCE_STARTED_EPOCH":"invalid"}):
            with self.subTest(changes=changes):
                self.assertNotEqual(self.timing(**changes),0)

    def test_bicep_receiver_has_no_additional_resource_or_role_and_shell_compiles(self):
        import shutil,subprocess
        exe=shutil.which("bicep") or str(Path.home()/".azure/bin/bicep")
        if not Path(exe).is_file():self.skipTest("standalone Bicep not installed")
        template=json.loads(subprocess.check_output([exe,"build",str(root/"infra/t40-staging/publisher.bicep"),"--stdout"]))
        module=template["resources"][0]["properties"]["template"]
        from collections import Counter
        self.assertEqual(Counter(r["type"] for r in module["resources"]), {
            "Microsoft.Network/virtualNetworks":1,"Microsoft.Resources/deployments":1,
            "Microsoft.App/managedEnvironments":1,"Microsoft.Relay/namespaces":1,
            "Microsoft.Relay/namespaces/hybridConnections":1,"Microsoft.Authorization/roleAssignments":2,
            "Microsoft.App/jobs":1})
        self.assertNotIn("Microsoft.Authorization/roleDefinitions", {
            r["type"] for r in module["resources"]})
        code=module["variables"]["acrBoot"]
        subprocess.run(["bash","-n"],input=code,text=True,check=True)
        for text in ('[[ "$run" =~ ^c41f[a-z0-9]{4,8}$ ]]', "dual-package-manifest.json", "t43_dual_package.py split",
                     'for role in baseline candidate', "--overwrite false", "verified-baseline-package.zip",
                     "candidate-not-submitted", "released-package.zip"):
            self.assertIn(text,code)
        # Exact source-pinned name policy must be verified before resolving
        # the registry, host storage and dual-package target. Never infer a
        # run from an uncontrolled registry string.
        lookup='curl -fsS --max-time 45 "https://raw.githubusercontent.com/AniudhNegi/foundry-rag/$SOURCE/src/foundry_rag/staging_names.py" -o staging_names.py'
        pin=r"""printf '%s  %s\n' "$STAGING_NAMES_SHA" staging_names.py | sha256sum --check --strict"""
        registry='names_for(os.environ["FOUNDRY_STAGING_RUN"]).registry'
        storage='names_for(os.environ["FOUNDRY_STAGING_RUN"]).host_storage'
        self.assertTrue(code.index(lookup)<code.index(pin)<code.index(registry)<code.index(storage)<code.index("t43_dual_package.py split"))
        self.assertIn('[[ "$FOUNDRY_STAGING_RUN" =~ ^[a-z0-9]{8,12}$ && "$STAGING_NAMES_SHA" =~ ^[a-f0-9]{64}$ ]]',code)
        self.assertIn('run="$FOUNDRY_STAGING_RUN"',code)
        self.assertIn("submit-private verified-baseline-package.zip",code)
        self.assertNotIn("${REGISTRY#fdrt40}",code)
        self.assertNotIn("submit-private verified-candidate-package.zip",code)
        self.assertEqual(code.count("t43_dual_package.py split"),1)
        params=template["parameters"]
        self.assertEqual(params["dualPackageManifestBase64"]["defaultValue"],"")
        self.assertEqual(params["dualPackageManifestSha"]["defaultValue"],"")
