"""Synthetic-only D12 package/registry scope regressions; no provider actions."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from foundry_rag.staging_names import names_for
from t40_function_package import submit_private_push
from t43_dual_package import hash_json, checked_upgrade_evidence
from t41_inventory import FiveModalityStagingRun, inventory
from t22_watchdog import fingerprint
from t43_revision_stage import RevisionStage

RUN = "c41f23d12"
NAMES = names_for(RUN)
BASE = "/subscriptions/9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9/resourceGroups/"
WORKER = BASE + "foundry-rag-stg-d12-proof/providers/Microsoft.Web/sites/foundry-rag-stg-d12-worker-fn-64010"
API = BASE + "foundry-rag-stg-d12-proof/providers/Microsoft.App/containerApps/foundry-rag-stg-d12-api"


class D12PackageRuntimeNames(unittest.TestCase):
    def test_function_package_exact_scm_private_dns_and_legacy(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "package.zip"
            data = b"synthetic local fixture bytes"
            p.write_bytes(data)
            for run, host in ((RUN, "foundry-rag-stg-d12-worker-fn-64010.scm.azurewebsites.net"),
                              ("c41f23d11", "fdrt40-c41f23d11-fn.scm.azurewebsites.net")):
                token = Mock(return_value="synthetic-token")
                connect = Mock()
                connect.return_value.getresponse.return_value.status = 202
                resolve = Mock(return_value=[(None, None, None, None, ("10.53.0.84", 443))])
                submit_private_push(p, sha256(data).hexdigest(), run, 1600, token,
                                    connect=connect, resolve=resolve, clock=lambda: 1000)
                resolve.assert_called_once()
                self.assertEqual(resolve.call_args.args[:2], (host, 443))
                connect.assert_called_once_with(host, timeout=75)
                self.assertEqual(connect.return_value.request.call_count, 1)
                token.assert_called_once_with()

    def test_dual_active_package_evidence_exact_d12_names(self):
        inventory_pin = "7"*64
        old = {"commit":"a"*40, "sha256":"b"*64, "content_manifest_sha256":"c"*64,
               "file_count":1, "bytes":100}
        expected = {"run":RUN,"worker_resource":WORKER}
        common = {"run":RUN,"manifest_sha256":inventory_pin,"worker_resource":WORKER}
        fence = {**common,"api_resource":API,"api_state":"Stopped","api_replicas":0,
                 "git_active_executions":0,"observed_epoch_ms":999000,
                 "owner_approval_id":"Sentinel_"+"1"*32,
                 **dict.fromkeys(("replay_timer_disabled","reconcile_timer_disabled",
                    "private_uploads_unavailable","no_other_input_writer","git_webhook_disabled"),True),
                 **dict.fromkeys(("api_readback_sha256","worker_settings_readback_sha256",
                    "git_execution_readback_sha256","input_writer_readback_sha256"),"9"*64)}
        drain = {**common,"worker_state":"Stopped","observed_epoch_ms":999900,
                 "dead_letter":1,"baseline_dead_letter":1,
                 **dict.fromkeys(("active","scheduled","transfer","transfer_dead_letter","durable_inflight",
                    "durable_queue_count","replay_outbox","nonterminal_ingestion"),0),
                 **dict.fromkeys(("worker_state_readback_sha256","broker_readback_sha256",
                    "durable_readback_sha256","outbox_readback_sha256"),"8"*64)}
        deployment="11111111-1111-1111-1111-111111111111";etag="0xAbC";quoted='"'+etag+'"'
        link = {**common,"deployment_container":"fdragstgd12func64010/function-packages","active_verified":True,
                "complete":True,"deployment_status":4,"deployment_event_id":deployment,
                "active_blob_name":deployment+".zip","deployment_package_bytes":old["bytes"],"active_blob_etag":quoted,
                "etag_canonical_sha256":sha256(etag.encode()).hexdigest(),"etag_raw_sha256":sha256(quoted.encode()).hexdigest()}
        baseline = {"run":RUN,"manifest_sha256":inventory_pin,"source_commit":old["commit"],
                    "scanned_package_sha256":old["sha256"],"deployed_zip_sha256":"6"*64,
                    "deployed_bytes":old["bytes"],"content_manifest_sha256":old["content_manifest_sha256"],
                    "file_count":old["file_count"],"before_etag_raw":etag,"after_etag_raw":quoted,
                    "before_etag_raw_sha256":sha256(etag.encode()).hexdigest(),
                    "after_etag_raw_sha256":sha256(quoted.encode()).hexdigest(),"observed_epoch_ms":999900}
        def authority():
            baseline.update(active_link=link,active_link_sha256=hash_json(link))
            drain["maintenance_fence_sha256"] = hash_json(fence)
            a={"inventory_manifest_sha256":inventory_pin,"maintenance_fence":fence,
               "post_fence_drain":drain,"baseline_package_readback":baseline}
            a.update({k+"_sha256":hash_json(a[k]) for k in ("maintenance_fence","post_fence_drain","baseline_package_readback")})
            return a
        self.assertTrue(checked_upgrade_evidence(authority(),old,expected,1050))
        link["deployment_container"]="fdrt40fnc41f23d12/function-packages"
        with self.assertRaisesRegex(ValueError,"baseline"):
            checked_upgrade_evidence(authority(),old,expected,1050)
        link["deployment_container"]="fdragstgd12func64010/function-packages"
        fence["api_resource"]=BASE+"foundry-rag-stg-d12-proof/providers/Microsoft.App/containerApps/fdrt40-c41f23d12-api"
        with self.assertRaisesRegex(ValueError,"fence"):
            checked_upgrade_evidence(authority(),old,expected,1050)

    def test_revision_management_targets_exact_d12_names(self):
        start=datetime(2026,12,25,12,tzinfo=timezone.utc)
        run=FiveModalityStagingRun.new(RUN,start,"a"*32,start+timedelta(hours=2))
        manifest=inventory(run,"5b55257f-3868-4b63-a7b0-e395df4dca09")
        command=Mock(side_effect=AssertionError("no cloud access"))
        stage=RevisionStage(manifest,fingerprint(manifest),command=command,
                            cleanup_verified=lambda _:False,private_observe=lambda _:False)
        self.assertEqual(stage.app_id,API)
        self.assertEqual(stage.function_id,WORKER)
        self.assertEqual(stage.queue_id,BASE+"foundry-rag-stg-d12-proof/providers/Microsoft.ServiceBus/namespaces/foundry-rag-stg-d12-bus-64010/queues/blob-ingest")
        command.assert_not_called()

    def test_registry_old_alias_and_missing_run_rejected_before_any_cli(self):
        # Invalid expiry deliberately prevents even valid names from reaching
        # a credential command. Wrong aliases must fail earlier with exit 2.
        env={**os.environ,"FOUNDRY_STAGING_PROOF":"t40","T39_PRIVATE_REGISTRY_APPROVED":"yes",
             "FOUNDRY_STAGING_RUN":RUN}
        args=["bash",str(ROOT/"scripts/t39_registry_job.sh"),"readback",
              "11111111-1111-1111-1111-111111111111","fdragstgd12acr64010","1000000000",
              "unused","sha256:"+"a"*64]
        def run(env,args):
            return subprocess.run(args,env=env,capture_output=True,timeout=5)
        self.assertEqual(run(env,args).returncode,1)  # exact name reaches expired window
        old=args.copy();old[4]="fdrt40c41f23d12"
        self.assertEqual(run(env,old).returncode,2)
        blank={**env,"FOUNDRY_STAGING_RUN":""}
        self.assertEqual(run(blank,args).returncode,2)
        self.assertEqual(run(blank,old).returncode,2)
        wrong=args.copy();wrong[4]="fdragstgd12acr64011"
        self.assertEqual(run(env,wrong).returncode,2)
