"""Offline contract and byte-identical legacy inventory regression."""
import sys
import unittest
import re
import json
import shutil
import subprocess
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from dataclasses import replace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from staging_names import names_for, D12_RUN, D12_GLOBAL_SUFFIX
from t22_watchdog import fingerprint
from t40_inventory import inventory as t40_inventory, guid
from t40_teardown import StagingRun, managed_group, stage_stack, prepared_runtime_ids
from t40_check_preview import check
from t41_inventory import FiveModalityStagingRun, CombinedStagingRun, inventory, reviewed
from t40_foundry_access import grants
from t41_vault_access import vault

class TestStagingNames(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2099, 1, 1, tzinfo=timezone.utc)
        self.watch = self.start + timedelta(hours=2)
        self.sender = "5b55257f-3868-4b63-a7b0-e395df4dca09"
    def run_for(self, run_id=D12_RUN, cls=FiveModalityStagingRun):
        return cls.new(run_id, self.start, "a"*32, self.watch)
    def test_exact_legacy_manifest_hashes_and_d11_from_record(self):
        for run_id, cls, make, expected in (
            ("c41f23d11",FiveModalityStagingRun,inventory,"4251714ed130623b14b9eb3c6461135a1d30c46bc46511fd53e87716d3c1da9d"),
            ("c41d23a01",CombinedStagingRun,inventory,"c97ee2e99e0dc324ffa44fbc54fd57961f0cd2dd8769f6dd0ad0e0f8192f7e00"),
            ("r22t40b1",StagingRun,t40_inventory,"a8eae2bba489c873da48dd6f1668401912e64ae70bdcd6e7a94bff8d5aabb485")):
            run=self.run_for(run_id,cls);m=make(run,self.sender)
            self.assertEqual(fingerprint(m),expected)
            self.assertEqual(cls.from_record(m["run"]),run)
        self.assertEqual(names_for("c41f23d13").profile,"legacy-v1") # no automatic profile expansion
    def test_exact_d12_names_and_conservative_lengths(self):
        n=names_for(D12_RUN);p="foundry-rag-stg-d12"
        self.assertEqual(n.profile,"meaningful-v1")
        self.assertEqual(D12_GLOBAL_SUFFIX,sha256(b"9c5ce900-1547-42c5-b5ad-a0cd9d5e13d9:c41f23d12:meaningful-v1").hexdigest()[:5])
        expected={"prefix":p,"resource_group":p+"-proof","managed_group":p+"-infra","vnet":p+"-vnet",
                  "registry":"fdragstgd12acr64010","storage":"fdragstgd12docs64010","host_storage":"fdragstgd12func64010",
                  "search":p+"-search-64010","cosmos":p+"-cosmos-64010","bus":p+"-bus-64010","relay":p+"-relay-64010",
                  "speech":p+"-speech-64010","ocr":p+"-ocr-64010","function_plan":p+"-fn-plan","function_app":p+"-worker-fn-64010",
                  "topic":p+"-blob-events","aca_env":p+"-apps","vault":"frg-stg-d12-kv-64010","dns_link":p+"-vnet-link"}
        for k,v in expected.items():self.assertEqual(getattr(n,k),v)
        self.assertEqual(n.identity("reader"),p+"-acr-reader-id")
        self.assertEqual(n.private_endpoint("github-vault"),p+"-pe-github-vault")
        for v in (n.storage,n.host_storage):self.assertRegex(v,r"^[a-z0-9]{3,24}$")
        self.assertRegex(n.registry,r"^[a-z0-9]{5,50}$")
        self.assertRegex(n.vault,r"^[a-z][a-z0-9-]{1,22}[a-z0-9]$")
        for v in (n.aca_env,n.app("api"),n.app("reranker"),*(n.job(x) for x in ("publish","readback","bootstrap","git-fixture"))):
            self.assertRegex(v,r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")
        for a in (lambda:n.identity("external"),lambda:n.app("prod"),lambda:n.job("other"),lambda:n.private_endpoint("vi"),lambda:n.stack("../x"),lambda:n.video,lambda:n.video_storage):
            with self.assertRaises(ValueError):a()
    def test_d12_manifest_exact_scope_and_role_assignments(self):
        run=self.run_for();n=names_for(run.run_id);m=inventory(run,self.sender)
        self.assertEqual(run.resource_group,n.resource_group);self.assertEqual(run.stack,n.prefix)
        _,stages=reviewed(m,fingerprint(m))
        ids=[r["id"] for rows in stages.values() for r in rows];root=f"/subscriptions/{run.subscription}/resourceGroups/{n.resource_group}/providers/"
        self.assertEqual(len(ids),134);self.assertEqual(len({x.casefold() for x in ids}),134)
        self.assertTrue(all(x.startswith(root) and "fdrt40" not in x and "fdrt41" not in x and "VideoIndexer" not in x for x in ids))
        self.assertEqual(managed_group(run),f"/subscriptions/{run.subscription}/resourceGroups/{n.managed_group}")
        self.assertEqual(stage_stack(run,"foundation"),root+"Microsoft.Resources/deploymentStacks/"+n.stack("foundation"))
        self.assertEqual(vault(run),root+"Microsoft.KeyVault/vaults/"+n.vault)
        relay=root+"Microsoft.Relay/namespaces/"+n.relay+"/hybridConnections/release"
        self.assertIn(relay+"/providers/Microsoft.Authorization/roleAssignments/"+guid(relay,self.sender,"relay-send"),ids)
        for account,definition,identity,assignment in grants(run):
            self.assertIn(identity,ids);self.assertIn(identity.casefold(),prepared_runtime_ids(run))
            self.assertTrue(assignment.startswith(account+"/providers/Microsoft.Authorization/roleAssignments/"))
        # Cross-profile resource substitution and run-record tampering fail even with a fresh pin.
        bad=deepcopy(m);bad["stages"]["foundation"][0]["id"]=root+"Microsoft.Network/virtualNetworks/fdrt40-c41f23d12"
        with self.assertRaises(ValueError):reviewed(bad,fingerprint(bad))
        bad=deepcopy(m);bad["run"]["stack"]="fdrt40-c41f23d12"
        with self.assertRaises(ValueError):reviewed(bad,fingerprint(bad))
        with self.assertRaises(ValueError):self.run_for(D12_RUN,StagingRun)
        with self.assertRaises(ValueError):self.run_for(D12_RUN,CombinedStagingRun)
    def test_d12_preview_exact_nochange_and_ignore_only(self):
        run=self.run_for();n=names_for(run.run_id);m=inventory(run,self.sender);pin=fingerprint(m)
        prepared=prepared_runtime_ids(run)
        root=f"/subscriptions/{run.subscription}/resourceGroups/{n.resource_group}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/"
        changes=[{"resourceId":r["id"],"changeType":"NoChange" if r["id"].casefold() in prepared else "Create"} for r in m["stages"]["foundation"]]
        changes += [{"resourceId":root+n.identity(x),"changeType":"Ignore"} for x in ("publish-gh","teardown-gh")]
        check(m,pin,"foundation",{"status":"Succeeded","changes":changes},validate_manifest=reviewed)
        changes[-1]["resourceId"]=root+"fdrt40-c41f23d12-teardown-gh"
        with self.assertRaises(ValueError):check(m,pin,"foundation",{"status":"Succeeded","changes":changes},validate_manifest=reviewed)

    def test_inline_bicep_names_match_python_profile(self):
        root=Path(__file__).resolve().parents[1]
        paths=[*sorted((root/"infra/t40-staging").glob("*.bicep")),
               *sorted((root/"infra/t41-staging").glob("*.bicep")),
               *[root/"infra/t22-smoke"/name for name in ("private-data.bicep","private-messaging.bicep")],
               *[root/"infra/release"/name for name in ("t39-private-acr.bicep","t39-private-proof.bicep")]]
        # Each deployed template has the same inline contract because Bicep
        # imports switch resources to a symbolic object, incompatible with the
        # reviewer's required resource-list shape. Non-deployed reference
        # naming.bicep is compared too, if retained.
        fields={"prefix":"prefix","network":"vnet","registry":"registry","inputs":"storage",
                "functionStorage":"host_storage","search":"search","cosmos":"cosmos","bus":"bus","relay":"relay",
                "speech":"speech","ocr":"ocr","functionApp":"function_app","functionPlan":"function_plan",
                "apps":"aca_env","topic":"topic","vault":"vault","dnsLink":"dns_link"}
        def expected(run_id):
            n=names_for(run_id);x={k:getattr(n,v) for k,v in fields.items()}
            x.update({"apiIdentity":n.identity("api"),"workerIdentity":n.identity("worker"),
                      "readerIdentity":n.identity("reader"),"writerIdentity":n.identity("writer"),
                      "publishIdentity":n.identity("publish-gh"),"teardownIdentity":n.identity("teardown-gh"),
                      "pePrefix":n.private_endpoint("registry").removesuffix("-registry")})
            return x
        parsed=0
        for path in paths:
            text=path.read_text()
            with self.subTest(path=path.name):
                match=re.search(r"(?:var names =|func stagingNames\(runId string\) object =>)\s*runId == 'c41f23d12' \? \{(.*?)\n\} : \{(.*?)\n\}",text,re.S)
                self.assertIsNotNone(match,"exact D12 profile selection and inline mapping required")
                self.assertNotIn("import { stagingNames }",text)
                for run_id,branch in ((D12_RUN,match[1]),("c41f23d11",match[2])):
                    pairs=re.findall(r"^\s*(\w+): '(.*?)'\s*$",branch,re.M)
                    self.assertEqual(len(pairs),len(dict(pairs)))
                    actual={k:v.replace("${runId}",run_id) for k,v in pairs}
                    self.assertEqual(actual,expected(run_id))
                parsed+=1
        self.assertGreaterEqual(parsed,19)

    def test_compiled_d12_templates_retain_resource_list_shape(self):
        root=Path(__file__).resolve().parents[1]
        bicep=shutil.which("bicep") or str(Path.home()/".azure/bin/bicep")
        if not Path(bicep).is_file():self.skipTest("standalone Bicep not installed")
        paths=("t40-staging/foundation","t40-staging/function-storage","t40-staging/publisher",
               "t40-staging/functions","t40-staging/runtime","t41-staging/providers-five",
               "t41-staging/github-network-combined","t41-staging/github-secret-combined",
               "t41-staging/recovery-data","t41-staging/access","t41-staging/activate-events")
        def check_shape(template):
            self.assertIsInstance(template["resources"],list)
            for row in template["resources"]:
                if row.get("type")=="Microsoft.Resources/deployments":
                    check_shape(row["properties"]["template"])
        for name in paths:
            with self.subTest(template=name):
                raw=subprocess.check_output([bicep,"build",str(root/"infra"/(name+".bicep")),"--stdout"])
                check_shape(json.loads(raw))

if __name__=="__main__":unittest.main()
