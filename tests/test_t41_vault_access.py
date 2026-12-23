from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from t22_watchdog import Unavailable
from t40_teardown import StagingRun
from t41_inventory import CombinedStagingRun
from t41_vault_access import ARM, endpoint, grants, preflight, remove, final_absence, secret_scope, vault


class Arm:
    def __init__(self, records):
        self.records = records
        self.deleted = []

    def call(self, method, resource, version, query=None):
        if method == "DELETE":
            self.deleted.append(resource)
            self.records.pop(resource, None)
            return {}
        assert method == "GET"
        return self.records.get(resource)


class TestT41VaultAccess(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 22, tzinfo=timezone.utc)
        self.run = StagingRun.new("localt41", start, "a"*32, start+timedelta(hours=2),
                                  cleanup_after=timedelta(hours=2, minutes=30))
        self.arm = Arm({
            vault(self.run): {"id":vault(self.run)},
            vault(self.run)+"/privateEndpointConnections":{"value":[]},
            secret_scope(self.run)+"/providers/Microsoft.Authorization/permissions": {
                "value":[{"actions":["Microsoft.Authorization/roleAssignments/read",
                                      "Microsoft.Authorization/roleAssignments/delete"],"notActions":[]}]}
        })

    def test_arms_only_empty_exact_secret_grants(self):
        preflight(self.run, self.arm)
        self.assertFalse(remove(self.run, self.arm))
        final_absence(self.run, self.arm)
        self.assertEqual(self.arm.deleted, [])

    def test_refuses_exact_scope_mismatch_and_only_deletes_owned(self):
        scope, role, identity, assignment = next(grants(self.run))
        principal = "5b55257f-3868-4b63-a7b0-e395df4dca09"
        self.arm.records[identity] = {"id":identity,"tags":{"smokeRun":self.run.run_id,
                                      "purpose":"foundry-rag-synthetic-t40"},"properties":{"principalId":principal}}
        self.arm.records[assignment] = {"id":assignment,"properties":{"scope":scope+"/other",
                                          "roleDefinitionId":role,"principalId":principal,"principalType":"ServicePrincipal"}}
        with self.assertRaises(ValueError): remove(self.run, self.arm)
        self.assertEqual(self.arm.deleted,[])
        self.arm.records[assignment]["properties"]["scope"]=scope
        self.assertTrue(remove(self.run,self.arm))
        self.assertEqual(self.arm.deleted,[assignment])

    def test_combined_vault_is_disposable_and_does_not_read_existing_vault(self):
        start = datetime(2026, 12, 23, tzinfo=timezone.utc)
        run = CombinedStagingRun.new("c41d23a01", start, "a" * 32, start + timedelta(hours=4))
        arm = Arm({})
        self.assertIn("/resourceGroups/fdrt40-c41d23a01-proof/", vault(run))
        self.assertTrue(vault(run).endswith("/fdrt41kvc41d23a01"))
        preflight(run, arm)
        self.assertFalse(remove(run, arm))
        final_absence(run, arm)
        arm.records[vault(run)] = {"id": vault(run)}
        with self.assertRaises(ValueError):
            preflight(run, arm)
        with self.assertRaises(Unavailable):
            final_absence(run, arm)
        self.assertEqual(arm.deleted, [])

    def test_connection_must_disappear_without_changing_vault(self):
        self.arm.records[vault(self.run)+"/privateEndpointConnections"]["value"]=[
            {"properties":{"privateEndpoint":{"id":endpoint(self.run)}}}]
        with self.assertRaises(Unavailable): final_absence(self.run,self.arm)
        self.assertEqual(self.arm.deleted,[])
