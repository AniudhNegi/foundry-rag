import copy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t39_relay_watchdog import Run, check_inventory, fingerprint, managed_group_id


class RelayWatchdogTest(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 19, 8, tzinfo=timezone.utc)
        self.run = Run.new("synthetic01", start, "a" * 32, start + timedelta(minutes=75))
        stem = f"/subscriptions/{self.run.subscription}/resourceGroups/{self.run.resource_group}/providers/"
        n = self.run.stack
        relay = "Microsoft.Relay/namespaces/" + n
        self.manifest = {"run": asdict(self.run), "resources": [
            {"id": stem + code, "apiVersion": version} for code, version in (
                (relay, "2024-01-01"),
                (relay + "/hybridConnections/synthetic", "2024-01-01"),
                ("Microsoft.ManagedIdentity/userAssignedIdentities/" + n + "-listen", "2023-01-31"),
                ("Microsoft.Network/virtualNetworks/" + n, "2024-05-01"),
                ("Microsoft.App/managedEnvironments/" + n, "2025-01-01"),
                ("Microsoft.App/jobs/" + n, "2024-03-01"),
                (relay + "/hybridConnections/synthetic/providers/Microsoft.Authorization/"
                         "roleAssignments/00000000-0000-0000-0000-000000000001", "2022-04-01"),
                (relay + "/hybridConnections/synthetic/providers/Microsoft.Authorization/"
                         "roleAssignments/00000000-0000-0000-0000-000000000002", "2022-04-01"),
            )
        ]}

    def test_exact_manifest_and_generated_group(self):
        checked = check_inventory(self.manifest, fingerprint(self.manifest))
        self.assertEqual(checked, self.run)
        self.assertTrue(managed_group_id(self.run).endswith("/fdrt39r-synthetic01-infra"))

    def test_rejects_other_resources_even_with_matching_hash(self):
        bad = copy.deepcopy(self.manifest)
        bad["resources"][0]["id"] = bad["resources"][0]["id"].rsplit("/", 1)[0] + "/an-existing-relay"
        with self.assertRaisesRegex(ValueError, "proof resources"):
            check_inventory(bad, fingerprint(bad))

    def test_rejects_wrong_role_scope_and_unreviewed_hash(self):
        bad = copy.deepcopy(self.manifest)
        bad["resources"][-1]["id"] = bad["resources"][-1]["id"].replace("/hybridConnections/synthetic", "")
        with self.assertRaises(ValueError):
            check_inventory(bad, fingerprint(bad))
        with self.assertRaisesRegex(ValueError, "hash"):
            check_inventory(self.manifest, "0" * 64)

    def test_rejects_existing_foundry_group(self):
        bad = copy.deepcopy(self.manifest)
        bad["run"]["resource_group"] = "rag_foundry_test"
        for row in bad["resources"]:
            row["id"] = row["id"].replace(self.run.resource_group, "rag_foundry_test")
        with self.assertRaisesRegex(ValueError, "run scope"):
            check_inventory(bad, fingerprint(bad))

    def test_rejects_longer_window(self):
        start = datetime.fromisoformat(self.run.started)
        with self.assertRaisesRegex(ValueError, "approved Relay window"):
            Run.new("synthetic01", start, "a" * 32, start + timedelta(minutes=75),
                    expire_after=timedelta(hours=2, minutes=1))
