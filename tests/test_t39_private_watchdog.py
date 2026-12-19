from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import fingerprint
from t39_private_watchdog import Run, check_inventory, items


class PrivateProofWatchdogTests(unittest.TestCase):
    def setUp(self):
        start = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.run = Run.new("testrun01", start, "1" * 32, start + timedelta(minutes=75))
        fixed, scopes = items(self.run)
        roles = {f"{scope}00000000-0000-0000-0000-{i + 1:012d}": "2022-04-01"
                 for scope in scopes for i in range(2)}
        self.manifest = {"run": asdict(self.run), "resources": [
            {"id": key, "apiVersion": val} for key, val in (fixed | roles).items()
        ]}

    def test_exact_inventory(self):
        self.assertEqual(len(self.manifest["resources"]), 17)
        self.assertEqual(check_inventory(self.manifest, fingerprint(self.manifest)), self.run)

    def test_rejects_reassigned_role_outside_proof_scope(self):
        bad = deepcopy(self.manifest)
        bad["resources"][-1]["id"] = bad["resources"][-1]["id"].replace("/hybridConnections/release", "")
        with self.assertRaisesRegex(ValueError, "unreviewed"):
            check_inventory(bad, fingerprint(bad))

    def test_rejects_mixed_with_old_synthetic_or_live_scope(self):
        for replacement in ("rag_foundry_test", "fdrt39r-testrun01-proof"):
            bad = deepcopy(self.manifest)
            bad["run"]["resource_group"] = replacement
            with self.assertRaisesRegex(ValueError, "run scope"):
                check_inventory(bad, fingerprint(bad))

    def test_rejects_incomplete_inventory_even_if_approved_hash_matches(self):
        bad = deepcopy(self.manifest)
        bad["resources"].pop(0)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            check_inventory(bad, fingerprint(bad))
