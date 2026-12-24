"""Offline compile/readback checks for exact provider and recovery cleanup scope."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint
from t40_teardown import StagingRun, reviewed as t40_reviewed, stage_stack, tick
from t41_inventory import inventory, reviewed, STAGES, CombinedStagingRun, FiveModalityStagingRun


class TestT41Inventory(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        run = StagingRun.new("localt41", start, "a" * 32, start + timedelta(hours=2),
                             cleanup_after=timedelta(hours=2, minutes=30))
        self.manifest = inventory(run, "5b55257f-3868-4b63-a7b0-e395df4dca09")

    def test_exact_stages_and_no_t40_scope_widening(self):
        _, stages = reviewed(self.manifest, fingerprint(self.manifest))
        self.assertEqual(list(stages), list(STAGES))
        self.assertEqual(len(stages["providers"]), 19)
        self.assertEqual(len(stages["access"]), 10)
        self.assertEqual(len(stages["github-network"]), 4)
        self.assertGreater(list(stages).index("functions"), list(stages).index("access"))
        with self.assertRaises(ValueError):
            t40_reviewed(self.manifest, fingerprint(self.manifest))

    def test_combined_recovery_inventory_fits_exact_dispatch_bound(self):
        start = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        run = CombinedStagingRun.new("c41d23a01", start, "a" * 32, start + timedelta(hours=4))
        manifest = inventory(run, "5b55257f-3868-4b63-a7b0-e395df4dca09")
        _, stages = reviewed(manifest, fingerprint(manifest))
        self.assertEqual(len(stages["recovery-data"]), 12)
        self.assertEqual(sum(map(len, stages.values())), 143)
        encoded = json.dumps(manifest, separators=(",", ":"))
        self.assertGreater(len(encoded), 30000)
        self.assertLessEqual(len(encoded), 40000)
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/t41-private-teardown.yml"
        self.assertIn('${#MANIFEST} -le 40000', workflow.read_text())

    def test_five_release_exact_exclusions_and_cleanup_reserve(self):
        start = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        run = FiveModalityStagingRun.new("c41f00001", start, "a" * 32, start + timedelta(hours=4))
        sender = "5b55257f-3868-4b63-a7b0-e395df4dca09"
        manifest = inventory(run, sender)
        _, stages = reviewed(manifest, fingerprint(manifest))
        self.assertEqual(len(stages["providers"]), 10)
        self.assertEqual(sum(map(len, stages.values())), 134)
        self.assertNotIn("VideoIndexer", json.dumps(manifest))
        self.assertNotIn("fdrt41vi", json.dumps(manifest))
        self.assertNotIn("videoindexer.ai", json.dumps(manifest))
        self.assertEqual(datetime.fromisoformat(run.expires)-datetime.fromisoformat(run.cleanup), timedelta(minutes=100))
        with self.assertRaisesRegex(ValueError, "100 minutes"):
            FiveModalityStagingRun.new("c41f00001", start, "a" * 32, start + timedelta(hours=4),
                                      cleanup_after=timedelta(hours=4, minutes=15))
        with self.assertRaises(ValueError):
            CombinedStagingRun.new("c41f00001", start, "a" * 32, start + timedelta(hours=4))
        manifest["stages"]["providers"].append({"id": stages["providers"][0]["id"].replace("speech", "video"), "apiVersion":"2023-05-01"})
        with self.assertRaisesRegex(ValueError, "exact inventory"):
            reviewed(manifest, fingerprint(manifest))
        manifest = inventory(run, sender)
        blob = next(r for r in manifest["stages"]["foundation"] if r["id"].endswith("storageAccounts/fdrt40"+run.run_id))
        blob["id"] = blob["id"].replace("fdrt40"+run.run_id, "fdrt41vi"+run.run_id)
        with self.assertRaisesRegex(ValueError, "exact five-modality inventory"):
            reviewed(manifest, fingerprint(manifest))

    def test_expanded_teardown_deletes_in_dependency_order(self):
        run, stages = reviewed(self.manifest, fingerprint(self.manifest))
        class Arm:
            def __init__(self):
                self.records = {}
                self.deletions = []
            def call(self, verb, resource, version, query=None):
                if verb == "DELETE":
                    self.deletions.append(resource)
                    self.records.pop(resource)
                    return {}
                return self.records.get(resource)
        arm = Arm()
        for stage, rows in stages.items():
            resource = stage_stack(run, stage)
            arm.records[resource] = {"id": resource,
                "tags": {"purpose": "foundry-rag-synthetic-t40", "smokeRun": run.run_id,
                         "expiresUtc": run.expires},
                "properties": {"resources": rows, "provisioningState": "Succeeded"}}
        now = datetime.fromisoformat(run.cleanup) + timedelta(seconds=1)
        pin = fingerprint(self.manifest)
        for stage in reversed(list(stages)):
            self.assertEqual(tick(self.manifest, pin, arm, now, validate_manifest=reviewed),
                             "deleting-" + stage)
        self.assertEqual(tick(self.manifest, pin, arm, now, validate_manifest=reviewed), "verified-absent")
        self.assertEqual(arm.deletions, [stage_stack(run, stage) for stage in reversed(list(stages))])

    def test_extra_or_missing_resources_refused_even_with_new_pin(self):
        self.manifest["stages"]["providers"].pop()
        with self.assertRaisesRegex(ValueError, "exact inventory"):
            reviewed(self.manifest, fingerprint(self.manifest))


class TestT41Providers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(exe).is_file():
            raise unittest.SkipTest("Bicep not installed")
        root = Path(__file__).resolve().parents[1]
        cls.template = json.loads(subprocess.check_output([exe, "build", str(root / "infra/t41-staging/providers.bicep"), "--stdout"]))
        cls.five_template = json.loads(subprocess.check_output([exe, "build", str(root / "infra/t41-staging/providers-five.bicep"), "--stdout"]))
        cls.github_network = json.loads(subprocess.check_output([exe, "build", str(root / "infra/t41-staging/github-network.bicep"), "--stdout"]))
        cls.foundation = json.loads(subprocess.check_output([exe, "build", str(root / "infra/t40-staging/foundation.bicep"), "--stdout"]))
        cls.combined_vault = json.loads(subprocess.check_output([exe, "build", str(root / "infra/t41-staging/github-network-combined.bicep"), "--stdout"]))
        cls.combined_secret = json.loads(subprocess.check_output([exe, "build", str(root / "infra/t41-staging/github-secret-combined.bicep"), "--stdout"]))

    def test_combined_vault_is_private_disposable_and_credential_parameter_secure(self):
        vaults = [x for x in self.combined_vault["resources"] if x["type"] == "Microsoft.KeyVault/vaults"]
        self.assertEqual(len(vaults), 1)
        props = vaults[0]["properties"]
        self.assertEqual(props["publicNetworkAccess"], "Disabled")
        self.assertEqual(props["networkAcls"]["defaultAction"], "Deny")
        self.assertEqual(props["networkAcls"]["bypass"], "None")
        self.assertTrue(props["enableRbacAuthorization"])
        self.assertTrue(props["enablePurgeProtection"])
        self.assertEqual(props["softDeleteRetentionInDays"], 7)
        self.assertEqual(props["accessPolicies"], [])
        self.assertFalse(self.combined_vault["parameters"]["deployApproved"]["defaultValue"])
        self.assertNotIn("fdr-github-9c5ce900", json.dumps(self.combined_vault))
        fixture = self.combined_secret["parameters"]["fixturePem"]
        self.assertEqual(fixture["type"].lower(), "securestring")
        self.assertEqual(fixture["minLength"], 1)
        self.assertNotIn("defaultValue", fixture)
        [secret] = self.combined_secret["resources"]
        condition = secret["condition"]
        if condition == "[variables('enabled')]":
            condition = self.combined_secret["variables"]["enabled"]
        self.assertNotIn("fixturePem", condition)
        for gate in ("importApproved", "runId", "secretExpiresEpoch", "expiresUtc"):
            self.assertIn(gate, condition)
        self.assertFalse(self.combined_secret["parameters"]["importApproved"]["defaultValue"])
        self.assertEqual(set(self.combined_secret["outputs"]), {"secretRef"})
        self.assertNotIn("fixturePem", json.dumps(self.combined_secret["outputs"]))

    def test_all_provider_resources_off_and_no_public_video_or_cognitive_api(self):
        for name in ("deployApproved", "videoStorageExceptionApproved"):
            self.assertFalse(self.template["parameters"][name]["defaultValue"])
        for row in self.template["resources"]:
            self.assertEqual(row["condition"], "[variables('enabled')]")
        vi = next(r for r in self.template["resources"] if r["type"] == "Microsoft.VideoIndexer/accounts")
        self.assertEqual(vi["properties"]["publicNetworkAccess"], "Disabled")
        cognitive = next(r for r in self.template["resources"] if r["type"] == "Microsoft.CognitiveServices/accounts")
        self.assertEqual(cognitive["properties"]["publicNetworkAccess"], "Disabled")
        self.assertTrue(cognitive["properties"]["disableLocalAuth"])
        storage = next(r for r in self.template["resources"] if r["type"] == "Microsoft.Storage/storageAccounts")
        self.assertEqual(storage["properties"]["networkAcls"]["defaultAction"], "Deny")
        self.assertFalse(storage["properties"]["allowSharedKeyAccess"])
        self.assertFalse(storage["properties"]["allowBlobPublicAccess"])

    def test_five_provider_template_has_no_video_or_storage_resources(self):
        self.assertFalse(self.five_template["parameters"]["deployApproved"]["defaultValue"])
        self.assertNotIn("videoStorageExceptionApproved", self.five_template["parameters"])
        self.assertNotIn("VideoIndexer", json.dumps(self.five_template))
        self.assertNotIn("Storage/storageAccounts", json.dumps(self.five_template))
        self.assertIn("startsWith(parameters('runId'), 'c41f')", self.five_template["variables"]["enabled"])
        self.assertIn("not(startsWith(parameters('runId'), 'c41f'))", self.template["variables"]["enabled"])
        self.assertTrue(all(row["condition"] == "[variables('enabled')]" for row in self.five_template["resources"]))

    def test_existing_vault_private_link_creates_only_network_resources(self):
        self.assertFalse(self.github_network["parameters"]["deployApproved"]["defaultValue"])
        self.assertFalse(self.github_network["parameters"]["vaultLinkApproved"]["defaultValue"])
        for row in self.github_network["resources"]:
            self.assertEqual(row["condition"], "[variables('enabled')]")
            self.assertTrue(row["type"].startswith("Microsoft.Network/"))
        endpoint = next(r for r in self.github_network["resources"] if r["type"] == "Microsoft.Network/privateEndpoints")
        destination = endpoint["properties"]["privateLinkServiceConnections"][0]["properties"]
        self.assertEqual(destination["groupIds"], ["vault"])
        self.assertIn("rag_foundry_test", destination["privateLinkServiceId"])
        self.assertIn("fdr-github-9c5ce900", destination["privateLinkServiceId"])

    def test_source_exception_default_off_and_deny_by_default(self):
        self.assertFalse(self.foundation["parameters"]["stagingDeadLetterExceptionApproved"]["defaultValue"])
        data = next(r for r in self.foundation["resources"] if "fdrt40-data-" in r["name"])
        child = data["properties"]["template"]
        storage = next(r for r in child["resources"] if r["type"] == "Microsoft.Storage/storageAccounts")
        self.assertEqual(storage["properties"]["networkAcls"]["defaultAction"], "Deny")
        self.assertFalse(storage["properties"]["allowSharedKeyAccess"])
        self.assertIn("allowDeadLetter", storage["properties"]["publicNetworkAccess"])
